"""The one HTTP layer every module goes through (2026-12-09 audit: 23 places
opened a fresh httpx client per call, so every request paid a new TLS
handshake and no source knew about another's rate limit).

- `session()`: the shared keep-alive client (one per event loop).
- `limit(name, interval)`: callers of one API take turns, at most one call per
  `interval` seconds; a 429 pauses that API for everyone (`backoff`).
- `cached(key, ttl, factory)`: a TTL cache with single-flight, so two agents
  asking the same thing at the same moment cause one request.
Errors raised here never contain a URL (an RPC URL can carry an API key)."""
from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any, Awaitable, Callable

import httpx

_factory: Callable[..., httpx.AsyncClient] = httpx.AsyncClient   # tests swap this for a MockTransport client
_clients: dict[int, httpx.AsyncClient] = {}
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
LIMITS = httpx.Limits(max_connections=40, max_keepalive_connections=20, keepalive_expiry=30)


def _loop_id() -> int:
    return id(asyncio.get_running_loop())


def client() -> httpx.AsyncClient:
    """The shared client of the running event loop (a client cannot cross loops)."""
    lid = _loop_id()
    c = _clients.get(lid)
    if c is None or c.is_closed:
        for other in [k for k in _clients if k != lid]:
            _clients.pop(other, None)   # a finished loop's client: its sockets went with the loop
        try:
            c = _factory(timeout=TIMEOUT, limits=LIMITS)
        except TypeError:               # a test factory that takes no arguments
            c = _factory()
        _clients[lid] = c
    return c


@contextlib.asynccontextmanager
async def session():
    """`async with session() as c:` drop-in for `async with httpx.AsyncClient() as c:`,
    except that the client stays open for the next caller."""
    yield client()


async def close() -> None:
    c = _clients.pop(_loop_id(), None)
    if c is not None and not c.is_closed:
        await c.aclose()


# ------------------------------------------------------------- rate limits
class Paused(RuntimeError):
    """The API answered 429 recently; the call is skipped until the pause ends."""


_turn: dict[str, float] = {}
_locks: dict[tuple[str, int], asyncio.Lock] = {}
_pause: dict[str, dict] = {}


def _lock(name: str) -> asyncio.Lock:
    key = (name, _loop_id())
    if key not in _locks:
        _locks[key] = asyncio.Lock()
    return _locks[key]


@contextlib.asynccontextmanager
async def limit(name: str, interval: float):
    """Callers of API `name` go one at a time, `interval` seconds apart."""
    async with _lock(name):
        wait = interval - (time.monotonic() - _turn.get(name, 0.0))
        if wait > 0:
            await asyncio.sleep(wait)
        _turn[name] = time.monotonic()
    yield


def paused(name: str) -> float:
    """Seconds left of a 429 pause for `name` (0 when it may be called)."""
    p = _pause.get(name)
    return max(0.0, p["until"] - time.monotonic()) if p else 0.0


def backoff(name: str, min_s: float, max_s: float) -> float:
    """A 429 from `name`: pause it for everyone, doubling from min_s up to max_s."""
    p = _pause.setdefault(name, {"until": 0.0, "seconds": 0.0})
    p["seconds"] = min(max_s, max(min_s, p["seconds"] * 2))
    p["until"] = time.monotonic() + p["seconds"]
    return p["seconds"]


def recovered(name: str, min_s: float) -> None:
    """A success: halve a long pause instead of forgetting it (a shared IP is
    rate-limited again soon after a pause)."""
    p = _pause.get(name)
    if p:
        p["seconds"] = p["seconds"] / 2 if p["seconds"] >= 2 * min_s else 0.0


# ------------------------------------------------------------------ cache
_cache: dict[str, tuple[float, Any]] = {}
_inflight: dict[tuple[str, int], asyncio.Future] = {}
MAX_ENTRIES = 5000


async def cached(key: str, ttl: float, factory: Callable[[], Awaitable[Any]]) -> Any:
    """factory()'s result, reused for `ttl` seconds. Errors are never cached.
    Concurrent callers with the same key share one call."""
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < ttl:
        return hit[1]
    fkey = (key, _loop_id())
    running = _inflight.get(fkey)
    if running is not None:
        return await asyncio.shield(running)
    fut = asyncio.get_running_loop().create_future()
    _inflight[fkey] = fut
    try:
        value = await factory()
    except BaseException as exc:
        if not fut.done():
            fut.set_exception(exc)
            fut.exception()   # mark retrieved: waiters re-raise it themselves
        raise
    else:
        if len(_cache) >= MAX_ENTRIES:
            for k, _ in sorted(_cache.items(), key=lambda kv: kv[1][0])[: MAX_ENTRIES // 5]:
                _cache.pop(k, None)
        _cache[key] = (time.monotonic(), value)
        fut.set_result(value)
        return value
    finally:
        _inflight.pop(fkey, None)


def reset() -> None:
    """Tests: forget cache, pauses and turns."""
    _cache.clear()
    _inflight.clear()
    _pause.clear()
    _turn.clear()
    _locks.clear()
    _clients.clear()
