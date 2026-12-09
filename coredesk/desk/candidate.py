"""The frozen snapshot passed between agents. Scout/Filter/Analyst/Bear all
read from the same dict so the debate and the Logger refer to identical
numbers -- no agent is allowed to re-fetch its own view of the data."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Candidate:
    mint: str
    symbol: str = ""
    name: str = ""
    source: str = ""
    discovered_ts: float = 0.0
    pair_created_ts: float | None = None
    market_cap_usd: float | None = None
    liquidity_usd: float | None = None
    volume_h1_usd: float | None = None
    volume_m5_usd: float | None = None
    price_change_m5_pct: float | None = None
    price_change_h1_pct: float | None = None
    price_usd: float | None = None
    buys_h1: int | None = None
    sells_h1: int | None = None
    volume_h24_usd: float | None = None
    buys_h24: int | None = None
    sells_h24: int | None = None
    pool_address: str | None = None
    dex: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def age_seconds(self) -> float | None:
        if self.pair_created_ts is None:
            return None
        return self.discovered_ts - self.pair_created_ts

    @property
    def turnover_ratio(self) -> float | None:
        """h1 volume / liquidity -- the brief's proxy for 'abnormal volume'."""
        if not self.liquidity_usd:
            return None
        return (self.volume_h1_usd or 0.0) / self.liquidity_usd

    @property
    def trades_h24(self) -> int | None:
        if self.buys_h24 is None and self.sells_h24 is None:
            return None
        return (self.buys_h24 or 0) + (self.sells_h24 or 0)

    def to_snapshot(self) -> dict:
        """The exact JSON every downstream agent sees -- include only data
        actually known, since missing fields must be treated as 'unverified',
        not zero."""
        return {
            "mint": self.mint,
            "symbol": self.symbol,
            "name": self.name,
            "age_seconds": self.age_seconds,
            "market_cap_usd": self.market_cap_usd,
            "liquidity_usd": self.liquidity_usd,
            "volume_h1_usd": self.volume_h1_usd,
            "volume_m5_usd": self.volume_m5_usd,
            "volume_h24_usd": self.volume_h24_usd,
            "turnover_ratio": self.turnover_ratio,
            "price_usd": self.price_usd,
            "buys_h1": self.buys_h1,
            "sells_h1": self.sells_h1,
            "trades_h24": self.trades_h24,
            "pool_address": self.pool_address,
            "dex": self.dex,
        }
