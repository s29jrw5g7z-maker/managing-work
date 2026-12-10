"""Opt-in, read-only provider routing. No transaction submission or paid fallback."""
import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Any

READ_METHODS = frozenset({"getBalance", "getAccountInfo", "getMultipleAccounts",
    "getTokenAccountsByOwner", "getTokenLargestAccounts", "getSignatureStatuses",
    "getSignaturesForAddress", "getTransaction", "getSlot"})

@dataclass
class Provider:
    name: str
    call: Callable[[str, list], Awaitable[Any]]
    budget: int
    window_seconds: float
    costs: dict[str, int]
    used: int = 0
    started: float = field(default_factory=time.monotonic)
    blocked_until: float = 0
    failures: int = 0

    def reserve(self, method: str, now: float) -> bool:
        if now - self.started >= self.window_seconds:
            self.started, self.used = now, 0
        cost = self.costs.get(method)
        if cost is None or cost <= 0 or now < self.blocked_until:
            return False
        if self.used + cost > self.budget:
            return False
        self.used += cost
        return True

class FreeReadRouter:
    def __init__(self, providers: list[Provider], timeout: float = 8):
        self.providers = providers
        self.timeout = timeout
        self.lock = asyncio.Lock()

    async def read(self, method: str, params: list) -> Any:
        if method not in READ_METHODS:
            raise ValueError("Method not allowed in read-only router")
        for provider in self.providers:
            async with self.lock:
                if not provider.reserve(method, time.monotonic()):
                    continue
            try:
                result = await asyncio.wait_for(provider.call(method, params), self.timeout)
                if result is None or (isinstance(result, dict) and "error" in result):
                    raise RuntimeError("Unavailable RPC result")
            except Exception:
                async with self.lock:
                    provider.failures += 1
                    provider.blocked_until = time.monotonic() + min(300, 2 ** min(provider.failures, 8))
                continue
            async with self.lock:
                provider.failures = 0
            return result
        raise RuntimeError("No healthy provider within configured budget")

    def status(self) -> list[dict]:
        return [{"name": p.name, "used": p.used, "budget": p.budget,
                 "failures": p.failures, "cooldown_seconds": max(0, p.blocked_until-time.monotonic())}
                for p in self.providers]
