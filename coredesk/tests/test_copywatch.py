import asyncio
import time
from pathlib import Path

import pytest

from desk import agents, copywatch, db, rpc, scout
from desk.config import CONFIG

W = "Wallet1111111111111111111111111111111111111"
MEME = "Meme1111111111111111111111111111111111pump"
WSOL = "So11111111111111111111111111111111111111112"


def tx(payer=W, sol_spent=500_000_000, gained=MEME, err=None, fee=5000):
    return {"meta": {"err": err, "fee": fee, "preBalances": [1_000_000_000_000], "postBalances": [1_000_000_000_000 - sol_spent - fee],
                     "preTokenBalances": [], "postTokenBalances": [
                         {"owner": payer, "mint": gained, "uiTokenAmount": {"amount": "1000"}}] if gained else []},
            "transaction": {"message": {"accountKeys": [{"pubkey": payer}]}}}


def test_buy_detection():
    assert rpc.buys_in_tx(tx(), W) == [(MEME, 500_000_000)]
    assert rpc.buys_in_tx(tx(payer="Someone"), W) == []            # an airdrop sent by someone else
    assert rpc.buys_in_tx(tx(sol_spent=0), W) == []                 # got tokens without paying: not a buy
    assert rpc.buys_in_tx(tx(err={"x": 1}), W) == []                # failed transaction
    assert rpc.buys_in_tx(tx(gained=WSOL), W) == []                 # wrapping SOL is not a coin buy


@pytest.fixture
def watched(monkeypatch):
    copywatch.STATE.clear(); copywatch._last["poll"] = 0; copywatch._last.pop("told", None)
    scout.PENDING.clear(); scout.PENDING_SOURCE.clear()
    Path(CONFIG.copy_wallets_user_path).write_text(f"{W}  # slingoor\n")
    monkeypatch.setattr(copywatch, "save", lambda force=False: None)

    async def no_mirror(*a, **k):  # copy-mirror buys are tested in test_copytrade.py; no network here
        return {"outcome": "off", "why": ""}
    monkeypatch.setattr(copywatch.copytrade, "mirror", no_mirror)
    yield
    Path(CONFIG.copy_wallets_user_path).unlink(missing_ok=True)
    copywatch.STATE.clear()


def test_a_fresh_buy_is_queued_and_copy_votes_yes(monkeypatch, watched):
    db.init_db()
    now = time.time()
    sigs = [{"signature": "new", "blockTime": now - 30, "err": None},
            {"signature": "old", "blockTime": now - 3600, "err": None}]
    fetched = []

    async def signatures(address, limit):
        return sigs

    async def get_tx(sig):
        fetched.append(sig)
        return tx()

    async def pairs(mints):
        return [{"baseToken": {"address": MEME, "symbol": "MEME"}}]
    monkeypatch.setattr(rpc, "recent_signatures", signatures)
    monkeypatch.setattr(rpc, "get_parsed_transaction", get_tx)
    monkeypatch.setattr(copywatch.dexscreener, "get_pairs_for_mints", pairs)
    hits = asyncio.run(copywatch.poll_once(now))
    assert [b["mint"] for _, b in hits] == [MEME] and fetched == ["new"]   # an hour-old buy is history
    assert scout.PENDING_SOURCE[MEME] == copywatch.COPY and scout.PENDING[MEME][0] <= now - CONFIG.min_age_seconds
    with db.connect() as conn:
        assert "slingoor kocht $MEME" in conn.execute("SELECT text FROM events WHERE kind='copy'").fetchone()[0]

    class C:
        mint = MEME
    v = asyncio.run(agents.copy(C()))
    assert v["vote"] == "yes" and "slingoor" in v["note"]
    assert copywatch.summary(W, now)["last"]["symbol"] == "MEME"
    # the same transactions again: nothing new
    copywatch._last["poll"] = 0
    assert asyncio.run(copywatch.poll_once(now + 25)) == []


def test_a_failing_wallet_does_not_stop_the_watch(monkeypatch, watched):
    async def boom(address, limit):
        raise RuntimeError("rate limited")
    monkeypatch.setattr(rpc, "recent_signatures", boom)
    assert asyncio.run(copywatch.poll_once(time.time())) == []


def sell_tx(payer=W, sol_got=300_000_000, mint=MEME, pre="1000", post="0", fee=5000):
    return {"meta": {"err": None, "fee": fee, "preBalances": [1_000_000_000], "postBalances": [1_000_000_000 + sol_got - fee],
                     "preTokenBalances": [{"owner": payer, "mint": mint, "uiTokenAmount": {"amount": pre}}],
                     "postTokenBalances": [{"owner": payer, "mint": mint, "uiTokenAmount": {"amount": post}}]},
            "transaction": {"message": {"accountKeys": [{"pubkey": payer}]}}}


def test_sell_detection():
    assert rpc.sells_in_tx(sell_tx(), W) == [MEME]
    assert rpc.sells_in_tx(sell_tx(post="400"), W) == [MEME]          # sold most of it
    assert rpc.sells_in_tx(sell_tx(post="900"), W) == []              # took a little profit: still in
    assert rpc.sells_in_tx(sell_tx(sol_got=0), W) == []               # sent to another wallet: no SOL back
    assert rpc.sells_in_tx(sell_tx(payer="Someone"), W) == []


def test_same_exit_only_for_the_wallet_we_copied(watched):
    entry = 1_000_000.0
    copywatch.STATE[W] = {"seen": [], "buys": [{"ts": entry - 40, "mint": MEME, "sol": 1.0}],
                          "sells": [{"ts": entry + 300, "mint": MEME}]}
    assert copywatch.copied_sellers(MEME, entry) == [W]
    assert copywatch.copied_sellers(MEME, entry + 400) == []           # its sell came before our buy
    copywatch.STATE[W]["buys"][0]["ts"] = entry - 3 * 3600             # an old buy is not why we hold it
    assert copywatch.copied_sellers(MEME, entry) == []
    s = copywatch.summary(W, entry + 301)
    assert s["last"]["side"] == "sell" and s["sells_today"] == 1


def test_risk_sells_when_the_copied_wallet_sells(monkeypatch, watched):
    from desk import risk
    db.init_db()
    now = time.time()
    with db.connect() as conn:
        conn.execute("DELETE FROM positions")
        conn.execute("INSERT INTO positions (mint, symbol, entry_ts, entry_price_usd, size_sol, peak_price_usd, "
                     "last_price_usd, status, mode) VALUES (?,?,?,?,?,?,?,?,?)",
                     (MEME, "MEME", now - 120, 1.0, 0.1, 1.05, 1.05, "open", "paper"))
    copywatch.STATE[W] = {"seen": [], "buys": [{"ts": now - 150, "mint": MEME, "sol": 1.0}],
                          "sells": [{"ts": now - 10, "mint": MEME}]}

    async def prices(mints):
        return None, {MEME: 1.04}
    monkeypatch.setattr(risk, "_fetch_prices", prices)
    actions = asyncio.run(risk.check_all())
    assert [a["reason"] for a in actions] == ["copy_exit"]


def test_copied_coins_jump_the_queue(watched):
    now = time.time()
    old = now - 2 * CONFIG.min_age_seconds
    for i in range(5):
        scout.add_pending(f"Other{i}", "new_pool", old)
    scout.add_pending("Already", "new_pool", old)
    scout.PENDING["Already"][1] = now - 400            # checked before, due again
    scout.add_pending(MEME, copywatch.COPY, now - CONFIG.min_age_seconds)
    scout.add_pending("Already", copywatch.COPY, now - CONFIG.min_age_seconds)  # a wallet bought a waiting coin
    due = scout.due_migrations(now, max_items=3)
    assert set(due[:2]) == {MEME, "Already"}


def test_dust_buys_and_repeats_trigger_nothing(monkeypatch, watched):
    db.init_db()
    now = time.time()
    txs = {"a": tx(sol_spent=1_000_000), "b": tx(), "c": tx()}
    sigs = [{"signature": k, "blockTime": now - 10, "err": None} for k in txs]

    async def signatures(address, limit):
        return sigs

    async def get_tx(sig):
        return txs[sig]

    async def pairs(mints):
        return []
    monkeypatch.setattr(rpc, "recent_signatures", signatures)
    monkeypatch.setattr(rpc, "get_parsed_transaction", get_tx)
    monkeypatch.setattr(copywatch.dexscreener, "get_pairs_for_mints", pairs)
    with db.connect() as conn:
        conn.execute("DELETE FROM events WHERE kind='copy'")
    hits = asyncio.run(copywatch.poll_once(now))
    assert len(hits) == 2                     # the 0.001 SOL buy is not a signal
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind='copy'").fetchone()[0] == 1


def test_a_failed_read_is_retried_and_reads_are_capped(monkeypatch, watched):
    db.init_db()
    now = time.time()
    sigs = [{"signature": f"s{i}", "blockTime": now - 5, "err": None} for i in range(8)]
    served = {"ok": False}
    reads = []

    async def signatures(address, limit):
        return sigs

    async def get_tx(sig):
        reads.append(sig)
        return tx(payer="Spammer") if served["ok"] else None

    monkeypatch.setattr(rpc, "recent_signatures", signatures)
    monkeypatch.setattr(rpc, "get_parsed_transaction", get_tx)
    asyncio.run(copywatch._wallet_moves(W, now))
    assert reads == ["s0"] and "s0" not in copywatch.STATE[W]["seen"]     # not served yet: kept for later
    served["ok"] = True
    reads.clear()
    asyncio.run(copywatch._wallet_moves(W, now))
    assert reads == ["s0", "s1", "s2", "s3"]                              # at most 4 reads per pass
    for _ in range(10):
        sigs[:] = [{"signature": f"x{_}{i}", "blockTime": now - 5, "err": None} for i in range(8)]
        asyncio.run(copywatch._wallet_moves(W, now))
    s = copywatch.summary(W, now)
    assert s["own_pct"] == 0 and s["flooded"]                            # only other people's transactions
