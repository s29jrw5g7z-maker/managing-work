import os
import sys
import tempfile

# Set before desk.config is imported: CONFIG is built at import time and
# load_dotenv never overrides variables that are already set.
_tmp = tempfile.mkdtemp(prefix="coredesk-test-")
os.environ.update({
    "DB_PATH": os.path.join(_tmp, "test.db"),
    "FLATTEN_FLAG_PATH": os.path.join(_tmp, "FLATTEN"),
    "PAUSE_FLAG_PATH": os.path.join(_tmp, "PAUSE"),
    "NTFY_TOPIC": "",
    "DASHBOARD_TOKEN": "",
    "DASHBOARD_HOST": "127.0.0.1",
    "DENYLIST_PATH": os.path.join(_tmp, "denylist.txt"),
    "COPY_WALLETS_PATH": os.path.join(_tmp, "copy_wallets.txt"),
    "COPY_WALLETS_USER_PATH": os.path.join(_tmp, "copy_wallets_user.txt"),
    "LIVE_TRADING": "false",
    "ANTHROPIC_API_KEY": "",
    "JUPITER_API_KEY": "",
    "SOLANA_PRIVATE_KEY": "",
    "SOLANA_RPC_URL": "https://api.mainnet-beta.solana.com",
    "HELIUS_API_KEY": "",
    "STACK_SIZE_SOL": "1.0",
})
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sqlite3  # noqa: E402

import pytest  # noqa: E402

from desk import db, scout  # noqa: E402
from desk.candidate import Candidate  # noqa: E402

SUPPLY = 1_000_000_000
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
MARKETS = [{"pubkey": "POOL1", "lp": {"lpLockedPct": 100}}]


@pytest.fixture(autouse=True)
def fresh_http():
    from desk.infra import http
    from desk.sources import dexscreener
    from desk import agents, rpc
    rpc._HEALTH.clear()
    rpc._DECLINED.clear()
    http.reset()
    dexscreener.reset()
    agents.BOUGHT.clear()
    yield
    http.reset()


@pytest.fixture(autouse=True)
def fresh_db():
    for k in ("DB_PATH", "COPY_WALLETS_PATH", "FLATTEN_FLAG_PATH", "PAUSE_FLAG_PATH", "DENYLIST_PATH"):
        if os.path.exists(os.environ[k]):
            os.remove(os.environ[k])
    db.init_db()
    scout.TRENDING_RANK.clear()
    scout.VOLUME_SEEN.clear()
    yield


@pytest.fixture
def good():
    return Candidate(
        mint="MINT1", symbol="GOOD", discovered_ts=10_000, pair_created_ts=10_000 - 5 * 3600,
        market_cap_usd=1_000_000, liquidity_usd=100_000, volume_h1_usd=60_000, volume_m5_usd=15_000,
        volume_h24_usd=500_000, price_usd=0.01, price_change_m5_pct=2.0, price_change_h1_pct=10.0, buys_h1=80, sells_h1=40, buys_h24=900, sells_h24=700,
        pool_address="POOL1",
    )


def report(**over):
    base = {"rugged": False, "creator": "DEV1", "markets": MARKETS, "graphInsidersDetected": 0,
            "insiderNetworks": None, "score": 1}
    return {**base, **over}


@pytest.fixture
def fakes(monkeypatch):
    """Installs network fakes for RPC, RugCheck and Jupiter. Returns a dict
    the test can change before calling the guard."""
    from desk import guard, jupiter, rpc
    from desk.sources import geckoterminal, rugcheck

    state = {
        "auth": {}, "holders": None, "report": report(), "rpc_error": None, "dev_balance": 0,
        "copy_balance": 0, "quotes": None,
        # an hour of 1-minute candles: low 0.009, last close 0.01 (+11% above the low)
        "candles": [[1000 + 60 * i, 0.0095, 0.0101, 0.009, 0.0095 if i < 59 else 0.01, 1.0] for i in range(60)],
    }

    async def fake_auth(mint):
        if state["rpc_error"]:
            raise state["rpc_error"]
        return {"mint_authority": None, "freeze_authority": None, "supply": str(SUPPLY), "decimals": 6,
                "program": TOKEN_2022, "extensions": ["metadataPointer", "tokenMetadata"], **state["auth"]}

    async def fake_holders(mint, exclude_owners=None):
        if state.get("holders_error"):
            raise state["holders_error"]
        default = [{"address": f"A{i}", "owner": f"H{i}", "amount": str(SUPPLY // 100)} for i in range(10)]
        excl = exclude_owners or set()
        hs = state["holders"] if state["holders"] is not None else default
        return [h for h in hs if h["owner"] not in excl and h["address"] not in excl]

    async def fake_report(mint):
        if isinstance(state["report"], Exception):
            raise state["report"]
        return state["report"]

    async def fake_balance(owner, mint):
        return state["dev_balance"] if owner == "DEV1" else state["copy_balance"]

    async def fake_quote(i, o, amount):
        q = state["quotes"] or [{"outAmount": "5000000", "routePlan": [{}]},
                                {"outAmount": str(int(amount * 0 + 78_000_000)), "routePlan": [{}]}]
        return q[0] if i == jupiter.SOL_MINT else q[1]

    monkeypatch.setattr(rpc, "get_mint_authorities", fake_auth)
    monkeypatch.setattr(rpc, "get_largest_holders", fake_holders)
    monkeypatch.setattr(rpc, "get_token_balance_raw", fake_balance)

    async def fake_accounts(owner):
        if state["rpc_error"]:
            raise state["rpc_error"]
        return [{"address": f"ATA-{owner}", "mint": "MINT1", "amount": state["copy_balance"], "program": TOKEN_2022,
                 "ui": 0.0}]
    monkeypatch.setattr(rpc, "get_token_accounts", fake_accounts)
    monkeypatch.setattr(rugcheck, "get_report", fake_report)
    monkeypatch.setattr(jupiter, "get_quote", fake_quote)

    async def fake_ohlcv(pool, timeframe="minute", aggregate=1, limit=60, token=None):
        if isinstance(state["candles"], Exception):
            raise state["candles"]
        return {"attributes": {"ohlcv_list": state["candles"]}}

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(geckoterminal, "ohlcv", fake_ohlcv)
    monkeypatch.setattr(guard, "_sleep", no_sleep)
    return state


def rows(sql, params=()):
    conn = sqlite3.connect(os.environ["DB_PATH"])
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def no_jupiter_prices(monkeypatch):
    """The risk loop also asks Jupiter for prices; tests stay offline."""
    from desk import jupiter

    async def none(mints):
        return {}
    monkeypatch.setattr(jupiter, "get_prices", none)


@pytest.fixture(autouse=True)
def no_gecko_trades(monkeypatch):
    """WHALE and ALPHA read GeckoTerminal trades (since 2026-12-11); tests stay
    offline: no data unless a test supplies its own trades."""
    from desk.sources import geckoterminal

    async def none(pool):
        raise RuntimeError("offline")
    monkeypatch.setattr(geckoterminal, "trades", none)
