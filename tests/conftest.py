import os
import tempfile

# Must be set before grokbot.config is imported: CONFIG is built at import time,
# and load_dotenv never overrides variables that are already set.
_tmp = tempfile.mkdtemp(prefix="grokbot-test-")
os.environ["DB_PATH"] = os.path.join(_tmp, "test.db")
os.environ["FLATTEN_FLAG_PATH"] = os.path.join(_tmp, "FLATTEN")
os.environ["DENYLIST_PATH"] = os.path.join(_tmp, "denylist.txt")
os.environ["LIVE_TRADING"] = "false"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["SLACK_WEBHOOK_URL"] = ""

import sqlite3  # noqa: E402

import pytest  # noqa: E402

from grokbot import db  # noqa: E402
from grokbot.candidate import Candidate  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    if os.path.exists(os.environ["DB_PATH"]):
        os.remove(os.environ["DB_PATH"])
    db.init_db()
    yield


@pytest.fixture
def good_candidate():
    return Candidate(
        mint="MINT1", symbol="GOOD", discovered_ts=10_000, pair_created_ts=10_000 - 5 * 3600,
        market_cap_usd=1_000_000, liquidity_usd=100_000, volume_h1_usd=60_000, volume_m5_usd=5_000,
        volume_h24_usd=500_000, price_usd=0.01, buys_h1=80, sells_h1=40, buys_h24=900, sells_h24=700,
        pool_address="POOL1",
    )


def rows(sql):
    conn = sqlite3.connect(os.environ["DB_PATH"])
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()
