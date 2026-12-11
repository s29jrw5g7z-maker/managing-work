import asyncio
import time

import httpx

from desk import db, loop, rpc, scout


class _cand:  # evaluate only needs the mint here
    def __init__(self, mint):
        self.mint = mint


def test_cooldown_depends_on_why():
    assert loop.cooldown_for("error", "") == 30
    assert loop.cooldown_for("pass", "") == 90
    assert loop.cooldown_for("reject", "min_liquidity") == 300
    assert loop.cooldown_for("reject", "rugged") == 3600
    assert loop.cooldown_for("reject", "lp_not_locked") == loop.CONFIG.reject_cooldown_seconds


def test_skip_uses_the_last_guard_decision():
    db.init_db()
    db.log_decision("ErrMint", "guard", "error", reason="RPCError")
    db.log_decision("RugMint", "guard", "reject", reason="rugged")
    assert loop.skip("ErrMint") and loop.skip("RugMint") and not loop.skip("NewMint")
    with db.connect() as conn:  # 40 seconds later
        conn.execute("UPDATE decisions SET ts = ts - 40 WHERE mint IN ('ErrMint','RugMint')")
    assert not loop.skip("ErrMint") and loop.skip("RugMint")


def test_soft_reject_comes_back_hard_reject_does_not():
    db.init_db()
    scout.PENDING.clear(); scout.PENDING_SOURCE.clear(); scout._retry_since.clear()
    db.log_decision("SoftMint", "guard", "reject", reason="min_liquidity")
    db.log_decision("HardMint", "guard", "reject", reason="lp_not_locked")
    loop._retry_later(_cand("SoftMint"))
    loop._retry_later(_cand("HardMint"))
    assert scout.PENDING_SOURCE.get("SoftMint") == scout.RETRY and "HardMint" not in scout.PENDING
    now = time.time()
    assert "SoftMint" not in scout.due_migrations(now + 200)
    assert "SoftMint" in scout.due_migrations(now + 310)


def test_retry_stops_after_two_hours():
    scout.PENDING.clear(); scout.PENDING_SOURCE.clear(); scout._retry_since.clear()
    assert scout.requeue("M", 30, now=1000.0)
    scout.PENDING.clear()
    assert not scout.requeue("M", 30, now=1000.0 + scout.RETRY_GIVE_UP_SECONDS + 1)


def test_rpc_asks_again_after_a_429(monkeypatch):
    monkeypatch.setattr(rpc, "RATE_LIMIT_WAITS", (0, 0))
    answers = iter([429, 429, 200])

    def handler(request):
        code = next(answers)
        return httpx.Response(code, json={"result": 7} if code == 200 else {})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await rpc._rpc(client, "getSlot", [])

    assert asyncio.run(go()) == 7


def test_rpc_still_fails_closed_when_429_persists(monkeypatch):
    monkeypatch.setattr(rpc, "RATE_LIMIT_WAITS", (0, 0))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(429))) as client:
            return await rpc._rpc(client, "getSlot", [])

    try:
        asyncio.run(go())
    except rpc.RPCError as exc:
        assert "429" in str(exc) and "http" not in str(exc).lower().replace("http 429", "")
    else:
        raise AssertionError("expected RPCError")


def test_rpc_retries_a_rate_limit_sent_as_http_200(monkeypatch):
    calls = []

    class Client:
        async def post(self, url, json, timeout):
            calls.append(1)
            body = {"jsonrpc": "2.0", "error": {"code": -32429, "message": "rate limited"}} if len(calls) == 1 \
                else {"jsonrpc": "2.0", "result": 42}
            return httpx.Response(200, json=body, request=httpx.Request("POST", "http://x"))

    async def no_wait(s):
        return None
    monkeypatch.setattr(rpc.asyncio, "sleep", no_wait)
    assert asyncio.run(rpc._rpc(Client(), "getSlot", [])) == 42 and len(calls) == 2


def test_holder_read_refused_everywhere_waits_five_minutes():
    reason = "RPCError: RPC getTokenLargestAccounts error: {'code': -32010}"
    assert loop.cooldown_for("error", reason) == 300
    assert loop.cooldown_for("error", "RPCError: RPC getAccountInfo HTTP 429") == 30
