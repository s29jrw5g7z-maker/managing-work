"""Central configuration, loaded from environment / .env. Every limit here is a
safety rail, not a tuning knob to relax casually."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    val = os.getenv(name)
    return float(val) if val else default


def _int(name: str, default: int) -> int:
    val = os.getenv(name)
    return int(val) if val else default


@dataclass(frozen=True)
class Config:
    # --- Mode ---
    # LIVE_TRADING must be explicitly set to "true" to sign and send real
    # transactions. Everything defaults to paper/dry-run.
    live_trading: bool = field(default_factory=lambda: _bool("LIVE_TRADING", False))

    # --- Keys / endpoints ---
    anthropic_api_key: str | None = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY"))
    claude_model: str = field(default_factory=lambda: os.getenv("GROKBOT_CLAUDE_MODEL", "claude-opus-5-5"))
    claude_effort: str = field(default_factory=lambda: os.getenv("GROKBOT_CLAUDE_EFFORT", "medium"))
    solana_private_key: str | None = field(default_factory=lambda: os.getenv("SOLANA_PRIVATE_KEY"))
    solana_rpc_url: str = field(
        default_factory=lambda: os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
    )
    jupiter_api_key: str | None = field(default_factory=lambda: os.getenv("JUPITER_API_KEY"))
    pumpportal_api_key: str | None = field(default_factory=lambda: os.getenv("PUMPPORTAL_API_KEY"))
    rugcheck_api_key: str | None = field(default_factory=lambda: os.getenv("RUGCHECK_API_KEY"))
    slack_webhook_url: str | None = field(default_factory=lambda: os.getenv("SLACK_WEBHOOK_URL"))

    # --- Dashboard ---
    dashboard_host: str = field(default_factory=lambda: os.getenv("DASHBOARD_HOST", "127.0.0.1"))
    dashboard_port: int = field(default_factory=lambda: _int("PORT", _int("DASHBOARD_PORT", 8787)))

    # --- Scout window ---
    min_age_seconds: int = field(default_factory=lambda: _int("MIN_AGE_SECONDS", 30 * 60))
    max_age_seconds: int = field(default_factory=lambda: _int("MAX_AGE_SECONDS", 72 * 3600))
    min_market_cap_usd: float = field(default_factory=lambda: _float("MIN_MARKET_CAP_USD", 300_000))
    max_market_cap_usd: float = field(default_factory=lambda: _float("MAX_MARKET_CAP_USD", 20_000_000))

    # --- Hard kill rules (Filter agent) ---
    min_liquidity_usd: float = field(default_factory=lambda: _float("MIN_LIQUIDITY_USD", 40_000))
    max_mcap_liquidity_ratio: float = field(default_factory=lambda: _float("MAX_MCAP_LIQ_RATIO", 100.0))
    max_top10_holder_pct: float = field(default_factory=lambda: _float("MAX_TOP10_HOLDER_PCT", 25.0))
    max_dev_holder_pct: float = field(default_factory=lambda: _float("MAX_DEV_HOLDER_PCT", 3.0))
    max_price_impact_pct: float = field(default_factory=lambda: _float("MAX_PRICE_IMPACT_PCT", 3.0))
    # Added from the "GROKBOT+JEV"-style thresholds.py the user shared: these three are
    # strictly additive safety nets (a floor on real activity, a cap on any single
    # wallet) regardless of how the overlapping liquidity/mcap/age/top10 knobs are set.
    min_volume_h24_usd: float = field(default_factory=lambda: _float("MIN_VOLUME_H24_USD", 40_000))
    min_trades_h24: int = field(default_factory=lambda: _int("MIN_TRADES_H24", 150))
    max_single_holder_pct: float = field(default_factory=lambda: _float("MAX_SINGLE_HOLDER_PCT", 10.0))

    # --- Analyst ---
    analyst_pass_score: float = field(default_factory=lambda: _float("ANALYST_PASS_SCORE", 0.6))

    # --- Position sizing / risk ---
    stack_size_sol: float = field(default_factory=lambda: _float("STACK_SIZE_SOL", 1.0))
    position_size_pct: float = field(default_factory=lambda: _float("POSITION_SIZE_PCT", 8.0))
    stop_loss_pct: float = field(default_factory=lambda: _float("STOP_LOSS_PCT", -6.0))
    trailing_trigger_pct: float = field(default_factory=lambda: _float("TRAILING_TRIGGER_PCT", 12.0))
    trailing_stop_pct: float = field(default_factory=lambda: _float("TRAILING_STOP_PCT", 6.0))
    slippage_bps: int = field(default_factory=lambda: _int("SLIPPAGE_BPS", 300))

    # --- Paper-mode cost model (estimates; paper fills are otherwise free) ---
    # Rent for the token account a buy creates. The bot does not close token
    # accounts after selling, so this is counted as lost.
    token_account_rent_sol: float = field(
        default_factory=lambda: _float("PAPER_TOKEN_ACCOUNT_RENT_SOL", 0.00203928))
    # Network + priority fee per transaction (one for the buy, one for the sell).
    paper_tx_fee_sol: float = field(default_factory=lambda: _float("PAPER_TX_FEE_SOL", 0.0001))
    # Pool fee + spread + slippage per side, as % of the amount traded.
    paper_slippage_pct: float = field(default_factory=lambda: _float("PAPER_SLIPPAGE_PCT", 1.0))

    # --- Kill switches ---
    max_open_positions: int = field(default_factory=lambda: _int("MAX_OPEN_POSITIONS", 5))
    max_trades_per_hour: int = field(default_factory=lambda: _int("MAX_TRADES_PER_HOUR", 6))
    daily_loss_limit_pct: float = field(default_factory=lambda: _float("DAILY_LOSS_LIMIT_PCT", 20.0))

    # --- Loop timing ---
    # A token the filter already looked at is skipped for this long, so the
    # same coins do not burn RPC requests every scout pass.
    reject_cooldown_seconds: int = field(default_factory=lambda: _int("REJECT_COOLDOWN_SECONDS", 15 * 60))
    scout_poll_seconds: int = field(default_factory=lambda: _int("SCOUT_POLL_SECONDS", 20))
    risk_poll_seconds: int = field(default_factory=lambda: _int("RISK_POLL_SECONDS", 15))
    geckoterminal_min_interval_seconds: float = field(
        default_factory=lambda: _float("GECKOTERMINAL_MIN_INTERVAL_SECONDS", 6.5)
    )

    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", "data/grokbot.db"))
    flatten_flag_path: str = field(default_factory=lambda: os.getenv("FLATTEN_FLAG_PATH", "data/FLATTEN"))

    denylist_path: str = field(default_factory=lambda: os.getenv("DENYLIST_PATH", "config/deployer_denylist.txt"))

    def require_live_prerequisites(self) -> list[str]:
        """Returns a list of missing prerequisites for live trading. Empty = ok to go live."""
        missing = []
        if not self.solana_private_key:
            missing.append("SOLANA_PRIVATE_KEY is not set")
        if not self.jupiter_api_key:
            missing.append("JUPITER_API_KEY is not set (keyless tier is too slow/unreliable for live trading)")
        return missing


CONFIG = Config()
