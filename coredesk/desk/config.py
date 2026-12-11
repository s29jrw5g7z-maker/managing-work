"""Settings for Grok Bot (coredesk), read once from the environment (and .env). Paper
mode is the default; LIVE_TRADING must be set to "true" explicitly. Secrets
are read here and only passed to the module that needs them."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw not in (None, "") else default


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw not in (None, "") else default


_UUID_CHARS = set("0123456789abcdefABCDEF-")


def normalize_rpc_url(raw: str | None) -> str:
    """Repair common paste mistakes in SOLANA_RPC_URL (typed on a phone):
    surrounding spaces or quotes, a leading "SOLANA_RPC_URL=", a bare Helius
    API key instead of the URL, or a URL without https://. The value is never
    logged here or anywhere else (a Helius URL carries the API key)."""
    default = "https://api.mainnet-beta.solana.com"
    if raw is None:
        return default
    s = raw.strip().strip("'\"").strip()
    for name in ("SOLANA_RPC_URL_2=", "SOLANA_RPC_URL="):
        if s.upper().startswith(name):
            s = s.split("=", 1)[1].strip().strip("'\"").strip()
            break
    if not s:
        return default
    if len(s) == 36 and s.count("-") == 4 and set(s) <= _UUID_CHARS:
        return f"https://mainnet.helius-rpc.com/?api-key={s}"
    if s.startswith("api-key="):
        return f"https://mainnet.helius-rpc.com/?{s}"
    if "://" not in s:
        s = "https://" + s.lstrip("/")
    return s


PUBLIC_RPC = "https://api.mainnet-beta.solana.com"


def fallback_rpc_url(primary: str, raw: str | None) -> str:
    """Reserve RPCs for reads when the first one is rate limited or drops
    (SOLANA_RPC_URL_2, e.g. a free Alchemy, Chainstack or OrbitFlare link).
    Several may be given, comma-separated; they are asked in that order.
    Unset: the public mainnet RPC, unless that already is the first one.
    "off" means none. Returned comma-joined, without the first RPC or doubles."""
    if raw is not None and raw.strip().strip("'\"").strip().lower() in ("off", "none", "0"):
        return ""
    parts = [p for p in (raw or "").split(",") if p.strip().strip("'\"").strip()]
    urls = [normalize_rpc_url(p) for p in parts] if parts else [PUBLIC_RPC]
    out: list[str] = []
    for url in urls:
        if url and url != primary and url not in out:
            out.append(url)
    return ",".join(out)


def on_railway() -> bool:
    return bool(os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_ENVIRONMENT_NAME"))


def _data_path(name: str) -> str:
    """Files live on the Railway volume when one is attached, else in data/."""
    base = os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or "data"
    return os.path.join(base, name)


@dataclass(frozen=True)
class Config:
    # --- Mode ---
    live_trading: bool = field(default_factory=lambda: _bool("LIVE_TRADING", False))

    # --- Keys / endpoints (never logged, never shown on the dashboard) ---
    anthropic_api_key: str | None = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY"))
    claude_model: str = field(default_factory=lambda: os.getenv("DESK_CLAUDE_MODEL", "claude-opus-5-5"))
    claude_effort: str = field(default_factory=lambda: os.getenv("DESK_CLAUDE_EFFORT", "medium"))
    solana_private_key: str | None = field(default_factory=lambda: os.getenv("SOLANA_PRIVATE_KEY"))
    solana_rpc_url: str = field(
        default_factory=lambda: normalize_rpc_url(os.getenv("SOLANA_RPC_URL")))
    solana_rpc_url_2: str = field(default_factory=lambda: fallback_rpc_url(
        normalize_rpc_url(os.getenv("SOLANA_RPC_URL")), os.getenv("SOLANA_RPC_URL_2")))
    jupiter_api_key: str | None = field(default_factory=lambda: os.getenv("JUPITER_API_KEY"))
    pumpportal_api_key: str | None = field(default_factory=lambda: os.getenv("PUMPPORTAL_API_KEY"))
    rugcheck_api_key: str | None = field(default_factory=lambda: os.getenv("RUGCHECK_API_KEY"))

    # --- Dashboard ---
    # On Railway the dashboard must listen on all interfaces; DASHBOARD_TOKEN then guards it.
    dashboard_host: str = field(default_factory=lambda: os.getenv(
        "DASHBOARD_HOST", "0.0.0.0" if on_railway() else "127.0.0.1"))
    dashboard_port: int = field(default_factory=lambda: _int("PORT", _int("DASHBOARD_PORT", 8788)))
    # Required when the dashboard listens beyond this machine (VPS, phone). Never shown on the page.
    dashboard_token: str | None = field(default_factory=lambda: os.getenv("DASHBOARD_TOKEN") or None)

    # --- STREAM window (which pairs are looked at at all) ---
    min_age_seconds: int = field(default_factory=lambda: _int("MIN_AGE_SECONDS", 15 * 60))
    max_age_seconds: int = field(default_factory=lambda: _int("MAX_AGE_SECONDS", 72 * 3600))
    min_market_cap_usd: float = field(default_factory=lambda: _float("MIN_MARKET_CAP_USD", 60_000))
    max_market_cap_usd: float = field(default_factory=lambda: _float("MAX_MARKET_CAP_USD", 20_000_000))

    # --- Guard: hard kill rules (fail closed) ---
    min_liquidity_usd: float = field(default_factory=lambda: _float("MIN_LIQUIDITY_USD", 60_000))
    min_volume_h24_usd: float = field(default_factory=lambda: _float("MIN_VOLUME_H24_USD", 40_000))
    min_trades_h24: int = field(default_factory=lambda: _int("MIN_TRADES_H24", 150))
    max_mcap_liquidity_ratio: float = field(default_factory=lambda: _float("MAX_MCAP_LIQ_RATIO", 100.0))
    max_chase_m5_pct: float = field(default_factory=lambda: _float("MAX_CHASE_M5_PCT", 20.0))
    max_single_holder_pct: float = field(default_factory=lambda: _float("MAX_SINGLE_HOLDER_PCT", 10.0))
    max_top10_holder_pct: float = field(default_factory=lambda: _float("MAX_TOP10_HOLDER_PCT", 25.0))
    max_dev_holder_pct: float = field(default_factory=lambda: _float("MAX_DEV_HOLDER_PCT", 3.0))
    max_bundle_pct: float = field(default_factory=lambda: _float("MAX_BUNDLE_PCT", 15.0))
    min_lp_locked_pct: float = field(default_factory=lambda: _float("MIN_LP_LOCKED_PCT", 50.0))
    max_price_impact_pct: float = field(default_factory=lambda: _float("MAX_PRICE_IMPACT_PCT", 3.0))
    # 2026-12-09 analysis of 11 live core trades: the losers were bought after the run-up
    # (+46% to +479% above the hour's low), the winners close to it (+8% to +17%).
    max_rise_h1_pct: float = field(default_factory=lambda: _float("MAX_RISE_H1_PCT", 100.0))
    max_above_1h_low_pct: float = field(default_factory=lambda: _float("MAX_ABOVE_1H_LOW_PCT", 40.0))
    # Buy + sell straight back may cost at most this much, measured twice, RECHECK seconds apart.
    max_round_trip_pct: float = field(default_factory=lambda: _float("MAX_ROUND_TRIP_PCT", 3.0))
    round_trip_recheck_seconds: float = field(default_factory=lambda: _float("ROUND_TRIP_RECHECK_SECONDS", 20.0))
    # After any exit: leave the coin alone this long, and afterwards never buy it above the last entry.
    rebuy_wait_hours: float = field(default_factory=lambda: _float("REBUY_WAIT_HOURS", 6.0))

    # --- Agents and core ---
    # Buy only when no agent says no and at least this many say yes.
    min_agree: int = field(default_factory=lambda: _int("MIN_AGREE", 4))
    volume_spike_x: float = field(default_factory=lambda: _float("VOLUME_SPIKE_X", 2.0))
    volume_fade_x: float = field(default_factory=lambda: _float("VOLUME_FADE_X", 0.5))
    trend_top_n: int = field(default_factory=lambda: _int("TREND_TOP_N", 20))
    # WHALE and ALPHA read the latest swaps in the pool (GeckoTerminal trades, free; was Helius until 2026-12-11).
    swaps_sample: int = field(default_factory=lambda: _int("SWAPS_SAMPLE", 100))
    whale_min_sol: float = field(default_factory=lambda: _float("WHALE_MIN_SOL", 3.0))
    whale_min_buyers: int = field(default_factory=lambda: _int("WHALE_MIN_BUYERS", 2))
    alpha_min_swaps: int = field(default_factory=lambda: _int("ALPHA_MIN_SWAPS", 20))
    alpha_yes_buyers: int = field(default_factory=lambda: _int("ALPHA_YES_BUYERS", 20))
    alpha_yes_top3_pct: float = field(default_factory=lambda: _float("ALPHA_YES_TOP3_PCT", 50.0))
    alpha_no_buyers: int = field(default_factory=lambda: _int("ALPHA_NO_BUYERS", 5))
    alpha_no_top3_pct: float = field(default_factory=lambda: _float("ALPHA_NO_TOP3_PCT", 80.0))

    # --- Size and exits ---
    stack_size_sol: float = field(default_factory=lambda: _float("STACK_SIZE_SOL", 1.0))
    position_size_pct: float = field(default_factory=lambda: _float("POSITION_SIZE_PCT", 8.0))
    # Compounding: position size grows with realized profit (never shrinks below the base size),
    # capped at COMPOUND_MAX_MULTIPLE x the base stack. Off by default; set COMPOUND=true to turn it on.
    compound: bool = field(default_factory=lambda: _bool("COMPOUND", False))
    compound_max_multiple: float = field(default_factory=lambda: _float("COMPOUND_MAX_MULTIPLE", 3.0))
    # Compounder (2026-12-09, user chose "Precies als de video"): every buy is this % of the
    # free SOL (wallet minus reserve), so wins roll into the next buy. 0 = off (fixed size).
    compounder_pct: float = field(default_factory=lambda: _float("COMPOUNDER_PCT", 0.0))
    compounder_min_sol: float = field(default_factory=lambda: _float("COMPOUNDER_MIN_SOL", 0.02))
    # "video": no half-sale at +30%, no break-even; the trail arms at TRAILING_TRIGGER_PCT and
    # sells TRAILING_STOP_PCT below the peak. Empty = the desk's own tiers (risk.py).
    risk_profile: str = field(default_factory=lambda: os.getenv("RISK_PROFILE", "").strip().lower())
    # The desk sells everything and pauses itself once the wallet (SOL + open positions) is
    # worth this many SOL. 0 = off.
    goal_stop_sol: float = field(default_factory=lambda: _float("GOAL_STOP_SOL", 0.0))
    # Floor: the desk sells everything and pauses itself once the wallet (SOL + open positions)
    # is worth this many SOL or less (user 2026-12-10: "Helft van balans is gelijk stoppen"). 0 = off.
    floor_stop_sol: float = field(default_factory=lambda: _float("FLOOR_STOP_SOL", 0.0))
    stop_loss_pct: float = field(default_factory=lambda: _float("STOP_LOSS_PCT", -6.0))
    trailing_trigger_pct: float = field(default_factory=lambda: _float("TRAILING_TRIGGER_PCT", 12.0))
    trailing_stop_pct: float = field(default_factory=lambda: _float("TRAILING_STOP_PCT", 6.0))
    slippage_bps: int = field(default_factory=lambda: _int("SLIPPAGE_BPS", 300))
    # Live: SOL kept back for fees, token-account rent and sells. No buy that would dip below it.
    live_sol_reserve: float = field(default_factory=lambda: _float("LIVE_SOL_RESERVE", 0.02))

    # --- Pump.fun fast-climb sniper (fresh launches, real orders; needs LIVE_TRADING and a burner key) ---
    fastclimb: bool = field(default_factory=lambda: _bool("FASTCLIMB", False))
    # Fixed sniper stake (2026-12-09, user: "Ja doe maar" to 0.10 SOL per snipe); 0 = core position size.
    fc_size_sol: float = field(default_factory=lambda: _float("FC_SIZE_SOL", 0.10))
    # Copy-mirror (user 2026-12-09: "Direct na, kleine inzet"): buy right after a followed wallet,
    # fixed stake, only the basic check (sellable, no live mint/freeze authority). 0 switches it off.
    copy_mirror_sol: float = field(default_factory=lambda: _float("COPY_MIRROR_SOL", 0.05))
    copy_mirror_max_age_s: float = field(default_factory=lambda: _float("COPY_MIRROR_MAX_AGE_S", 120.0))
    # 2026-12-09 16:10, user: "Moet altijd gewoon veel volume hebben en anders er niet in". All 13 copies
    # that day had $7k-35k liquidity and $5k-170k volume per hour; 12 lost. A copy now needs real volume.
    copy_min_volume_h1_usd: float = field(default_factory=lambda: _float("COPY_MIN_VOLUME_H1_USD", 100_000.0))
    copy_min_volume_m5_usd: float = field(default_factory=lambda: _float("COPY_MIN_VOLUME_M5_USD", 10_000.0))
    copy_min_liquidity_usd: float = field(default_factory=lambda: _float("COPY_MIN_LIQUIDITY_USD", 30_000.0))
    copy_max_round_trip_pct: float = field(default_factory=lambda: _float("COPY_MAX_ROUND_TRIP_PCT", 10.0))
    fc_mayhem: bool = field(default_factory=lambda: os.getenv("FC_MAYHEM", "true").lower() == "true")
    fc_max_positions: int = field(default_factory=lambda: _int("FC_MAX_POSITIONS", 3))
    fc_hold_seconds: float = field(default_factory=lambda: _float("FC_HOLD_SECONDS", 12.0))
    fc_min_age_seconds: float = field(default_factory=lambda: _float("FC_MIN_AGE_SECONDS", 2.5))
    fc_min_buyers: int = field(default_factory=lambda: _int("FC_MIN_BUYERS", 8))
    # 2026-12-09, user: "doe maar wel optie 2 alleen bij genoeg volume": 6 or 7 buyers is
    # enough only when those buyers put at least FC_VOLUME_SOL into the curve (twice FC_MIN_SOL).
    fc_volume_min_buyers: int = field(default_factory=lambda: _int("FC_VOLUME_MIN_BUYERS", 6))
    fc_volume_sol: float = field(default_factory=lambda: _float("FC_VOLUME_SOL", 5.0))
    # 2026-12-09 23:20, user: after this many losing snipes in a row the sniper
    # waits FC_LOSS_PAUSE_SECONDS from the last loss (0 = off).
    fc_loss_streak: int = field(default_factory=lambda: _int("FC_LOSS_STREAK", 3))
    fc_loss_pause_seconds: float = field(default_factory=lambda: _float("FC_LOSS_PAUSE_SECONDS", 3600.0))
    # profit lock (user 2026-12-11: "Dat zijn dan dus momenten om uit te stappen"): once the sniper's
    # result today reached FC_PROFIT_LOCK_SOL and has given back FC_PROFIT_GIVEBACK_PCT of that peak,
    # it stops until midnight (Amsterdam). 0 switches it off.
    fc_profit_lock_sol: float = field(default_factory=lambda: _float("FC_PROFIT_LOCK_SOL", 0.05))
    fc_profit_giveback_pct: float = field(default_factory=lambda: _float("FC_PROFIT_GIVEBACK_PCT", 50.0))
    fc_min_sol: float = field(default_factory=lambda: _float("FC_MIN_SOL", 2.5))
    fc_max_sol: float = field(default_factory=lambda: _float("FC_MAX_SOL", 12.0))
    fc_min_ratio: float = field(default_factory=lambda: _float("FC_MIN_RATIO", 3.5))
    fc_tp1_pct: float = field(default_factory=lambda: _float("FC_TP1_PCT", 65.0))
    fc_tp1_sell_pct: float = field(default_factory=lambda: _float("FC_TP1_SELL_PCT", 65.0))
    fc_trail_pct: float = field(default_factory=lambda: _float("FC_TRAIL_PCT", 20.0))
    fc_hard_sl_pct: float = field(default_factory=lambda: _float("FC_HARD_SL_PCT", 25.0))
    fc_hard_sl_slippage_pct: float = field(default_factory=lambda: _float("FC_HARD_SL_SLIPPAGE_PCT", 30.0))
    fc_stagnation_seconds: float = field(default_factory=lambda: _float("FC_STAGNATION_SECONDS", 15.0))
    fc_stagnation_below_pct: float = field(default_factory=lambda: _float("FC_STAGNATION_BELOW_PCT", 20.0))
    fc_buy_slippage_pct: float = field(default_factory=lambda: _float("FC_BUY_SLIPPAGE_PCT", 20.0))
    fc_sell_slippage_pct: float = field(default_factory=lambda: _float("FC_SELL_SLIPPAGE_PCT", 15.0))
    fc_priority_microlamports: int = field(default_factory=lambda: _int("FC_PRIORITY_MICROLAMPORTS", 300000))
    fc_jito_tip_lamports: int = field(default_factory=lambda: _int("FC_JITO_TIP_LAMPORTS", 100000))
    fc_jito_url: str = field(default_factory=lambda: os.getenv("FC_JITO_URL", "https://mainnet.block-engine.jito.wtf"))
    fc_eval_db_path: str = field(default_factory=lambda: os.getenv("FC_EVAL_DB_PATH", _data_path("fast_climb_eval.db")))

    # --- Kill switches ---
    max_open_positions: int = field(default_factory=lambda: _int("MAX_OPEN_POSITIONS", 5))
    max_trades_per_hour: int = field(default_factory=lambda: _int("MAX_TRADES_PER_HOUR", 6))
    total_loss_limit_pct: float = field(default_factory=lambda: _float("TOTAL_LOSS_LIMIT_PCT", 50.0))
    daily_loss_limit_pct: float = field(default_factory=lambda: _float("DAILY_LOSS_LIMIT_PCT", 20.0))

    # --- Paper-mode costs (estimates) ---
    token_account_rent_sol: float = field(
        default_factory=lambda: _float("PAPER_TOKEN_ACCOUNT_RENT_SOL", 0.00203928))
    paper_tx_fee_sol: float = field(default_factory=lambda: _float("PAPER_TX_FEE_SOL", 0.0001))
    paper_slippage_pct: float = field(default_factory=lambda: _float("PAPER_SLIPPAGE_PCT", 1.0))

    # --- Loop timing ---
    scout_poll_seconds: int = field(default_factory=lambda: _int("SCOUT_POLL_SECONDS", 5))
    risk_poll_seconds: int = field(default_factory=lambda: _int("RISK_POLL_SECONDS", 3))
    reject_cooldown_seconds: int = field(default_factory=lambda: _int("REJECT_COOLDOWN_SECONDS", 15 * 60))
    geckoterminal_min_interval_seconds: float = field(
        default_factory=lambda: _float("GECKOTERMINAL_MIN_INTERVAL_SECONDS", 6.5))

    # --- Files ---
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", _data_path("coredesk.db")))
    # Push message once when the burner wallet (on-chain SOL plus open positions) is worth this much.
    wallet_goal_usd: float = field(default_factory=lambda: _float("WALLET_GOAL_USD", 500.0))
    wallet_goal_flag_path: str = field(default_factory=lambda: os.getenv("WALLET_GOAL_FLAG_PATH",
                                                                        _data_path("GOAL_SENT")))
    goal_stop_flag_path: str = field(default_factory=lambda: os.getenv("GOAL_STOP_FLAG_PATH",
                                                                      _data_path("GOAL_STOP")))
    floor_stop_flag_path: str = field(default_factory=lambda: os.getenv("FLOOR_STOP_FLAG_PATH",
                                                                      _data_path("FLOOR_STOP")))
    flatten_flag_path: str = field(default_factory=lambda: os.getenv("FLATTEN_FLAG_PATH", _data_path("FLATTEN")))
    pause_flag_path: str = field(default_factory=lambda: os.getenv("PAUSE_FLAG_PATH", _data_path("PAUSE")))
    # Unix time: a pause flag older than this is removed at startup (a restart
    # chosen by the user to trade again after an automatic stop). 0 = never.
    clear_pause_before: float = field(default_factory=lambda: _float("CLEAR_PAUSE_BEFORE", 0.0))
    # Goal flags (GOAL_STOP_SOL, WALLET_GOAL_USD) written before this Unix time are removed at
    # startup, so a goal that tripped by mistake is armed again (2026-12-11 price glitch).
    reset_goal_flags_before: float = field(default_factory=lambda: _float("RESET_GOAL_FLAGS_BEFORE", 0.0))

    # --- Push notifications to the phone via the ntfy app (optional) ---
    ntfy_topic: str | None = field(default_factory=lambda: os.getenv("NTFY_TOPIC") or None)
    ntfy_server: str = field(default_factory=lambda: os.getenv("NTFY_SERVER", "https://ntfy.sh"))
    denylist_path: str = field(default_factory=lambda: os.getenv("DENYLIST_PATH", "config/deployer_denylist.txt"))
    copy_wallets_path: str = field(default_factory=lambda: os.getenv("COPY_WALLETS_PATH", "config/copy_wallets.txt"))
    copy_wallets_user_path: str = field(default_factory=lambda: os.getenv(
        "COPY_WALLETS_USER_PATH", _data_path("copy_wallets_user.txt")))

    def require_live_prerequisites(self) -> list[str]:
        missing = []
        if not self.solana_private_key:
            missing.append("SOLANA_PRIVATE_KEY is not set")
        if not self.jupiter_api_key:
            missing.append("JUPITER_API_KEY is not set")
        return missing


CONFIG = Config()
