"""Readiness verdict and the Claude-agents report endpoint (2026-12-10)."""
import dataclasses
import json

from desk import claudereport, dashboard, ready
from desk.config import CONFIG
from test_hardening import _req, _server

OK_ROWS = [{"name": "Helius RPC", "healthy": True}, {"name": "DexScreener", "healthy": True}]


def _r(monkeypatch, rpc="https://mainnet.helius-rpc.com/", **kw):
    monkeypatch.setattr(ready, "CONFIG", dataclasses.replace(CONFIG, solana_rpc_url=rpc, fastclimb=True,
                                                              floor_stop_sol=0.11))
    args = dict(live=True, free_sol=0.5, next_buy=0.14, wallet_value=0.5, health_rows=OK_ROWS,
                sniper_status="RUNNING", kill=None, paused=False, goal_hit=False, floor_hit=False)
    args.update(kw)
    return ready.readiness(**args)


def test_ready_when_everything_works(monkeypatch):
    r = _r(monkeypatch)
    assert r["verdict"] == "klaar" and r["deposit_ok"]


def test_waits_for_money(monkeypatch):
    r = _r(monkeypatch, free_sol=0.11, wallet_value=0.11)
    assert r["verdict"] == "geld" and r["deposit_ok"] and "vloer" in r["deposit"]


def test_public_rpc_is_not_ready(monkeypatch):
    r = _r(monkeypatch, rpc="https://api.mainnet-beta.solana.com")
    assert r["verdict"] == "nee" and not r["deposit_ok"] and "Eigen RPC" in r["short"]
    assert "Nog niet bijstorten" in r["deposit"]


def test_fails_closed(monkeypatch):
    assert _r(monkeypatch, sniper_status=None)["verdict"] == "nee"
    assert _r(monkeypatch, paused=True)["verdict"] == "nee"
    assert _r(monkeypatch, health_rows=[{"name": "Helius RPC", "healthy": False, "last_error": "429"}])["verdict"] == "nee"
    assert _r(monkeypatch, free_sol=None)["verdict"] == "geld"


def test_rpc_url_never_in_output(monkeypatch):
    secret = "https://mainnet.helius-rpc.com/?api-key=SECRETKEY123"
    assert "SECRETKEY123" not in json.dumps(_r(monkeypatch, rpc=secret))


def test_token_ok(monkeypatch):
    monkeypatch.setenv("CLAUDE_REPORT_TOKEN", "short")
    assert not claudereport.token_ok("Bearer short")
    monkeypatch.setenv("CLAUDE_REPORT_TOKEN", "r" * 30)
    assert claudereport.token_ok("Bearer " + "r" * 30)
    assert not claudereport.token_ok("r" * 30) and not claudereport.token_ok(None)
    assert not claudereport.token_ok("Bearer " + "x" * 30)


def test_token_hash(monkeypatch):
    import hashlib
    monkeypatch.delenv("CLAUDE_REPORT_TOKEN", raising=False)
    tok = "h" * 40
    monkeypatch.setenv("CLAUDE_REPORT_TOKEN_SHA256", hashlib.sha256(tok.encode()).hexdigest())
    assert claudereport.token_ok("Bearer " + tok)
    assert not claudereport.token_ok("Bearer " + "h" * 39)
    assert not claudereport.token_ok("Bearer " + hashlib.sha256(tok.encode()).hexdigest())


def test_save_and_load(monkeypatch, tmp_path):
    monkeypatch.setattr(claudereport, "PATH", tmp_path / "rep.json")
    assert claudereport.load() is None
    claudereport.save("t", "x" * 30000, "klaar", now=1.0)
    rep = claudereport.load()
    assert rep["at"] == 1.0 and len(rep["text"]) == claudereport.MAX_CHARS and rep["verdict"] == "klaar"


def test_report_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(claudereport, "PATH", tmp_path / "rep.json")
    monkeypatch.setattr(dashboard.time, "sleep", lambda s: None)
    rtoken = "rep_" + "z" * 28
    monkeypatch.setenv("CLAUDE_REPORT_TOKEN", rtoken)
    dtoken = "dash_" + "y" * 20
    server, base = _server(monkeypatch, dtoken)
    body = json.dumps({"title": "Agents", "text": "<b>Hallo</b>", "verdict": "geld"}).encode()
    try:
        assert _req(base + "/api/claude-report", data=body)[0] == 401
        assert _req(base + "/api/claude-report", data=body, headers={"Authorization": "Bearer " + dtoken})[0] == 401
        auth = {"Authorization": "Bearer " + rtoken}
        assert _req(base + "/api/claude-report", data=b"{nope", headers=auth)[0] == 400
        assert _req(base + "/api/claude-report", data=b"x" * 70000, headers=auth)[0] == 413
        assert _req(base + "/api/claude-report", data=body, headers=auth)[0] == 200
        assert claudereport.load()["text"] == "<b>Hallo</b>"
        # The report token is no dashboard login.
        assert _req(base + "/api/state", headers=auth)[0] == 401
        assert _req(base + "/api/pause", data=b'{"on": true}', headers={**auth, "X-Desk": "1"})[0] == 401
    finally:
        server.shutdown()


def test_spent_floor_is_not_mentioned(monkeypatch):
    # 2026-12-10: the 0.11 floor was hit and the user lifted the pause; it no longer guards,
    # so "0.001 SOL onder de vloer" on the dashboard was wrong.
    from desk import status
    monkeypatch.setattr(status, "floor_spent", lambda: True)
    r = _r(monkeypatch, free_sol=0.105, wallet_value=0.109, next_buy=0.063)
    assert "vloer" not in r["deposit"]


def test_main_rpc_that_answers_429_is_not_ok(monkeypatch):
    """2026-12-11: Helius gave 429 to everything while the dashboard said "Eigen RPC: ok"."""
    r = _r(monkeypatch, main_rpc={"state": "fout"})
    rpc_check = next(c for c in r["checks"] if c["name"].startswith("Eigen RPC"))
    assert not rpc_check["ok"] and "SOLANA_RPC_URL" in rpc_check["detail"] and r["verdict"] == "nee"
    assert _r(monkeypatch, main_rpc={"state": "vers"})["verdict"] == "klaar"


# ---- report fetched from GitHub (2026-12-12, scheduled Claude task every 4 hours)
def test_accept_remote():
    now = 1_000_000.0
    ok = {"at": now - 60, "title": "Review", "text": "rapport", "verdict": "ok"}
    assert claudereport.accept_remote(ok, None, now=now)["text"] == "rapport"
    assert claudereport.accept_remote(ok, {"at": now - 60}, now=now) is None        # not newer
    assert claudereport.accept_remote(ok, {"at": now - 120}, now=now) is not None
    for bad in (None, [], {"at": "1", "text": "x"}, {"at": True, "text": "x"}, {"at": now, "text": " "},
                {"at": now + 7200, "text": "x"}, {"at": now - 40 * 86400, "text": "x"}, {"at": now}):
        assert claudereport.accept_remote(bad, None, now=now) is None


def _mock(monkeypatch, status, body):
    import httpx
    from desk.infra import http
    real = httpx.AsyncClient

    def handler(request):
        return httpx.Response(status, content=body)

    monkeypatch.setattr(http, "_factory", lambda **k: real(transport=httpx.MockTransport(handler)))


def test_fetch_once_saves_new_report(monkeypatch, tmp_path):
    import asyncio
    import time as _t
    monkeypatch.setattr(claudereport, "PATH", tmp_path / "rep.json")
    body = json.dumps({"at": _t.time() - 10, "title": "Review 4 uur", "text": "8 agents", "verdict": "ok"}).encode()
    _mock(monkeypatch, 200, body)
    rep = asyncio.run(claudereport.fetch_once("https://example.test/latest.json"))
    assert rep and claudereport.load()["title"] == "Review 4 uur"
    assert asyncio.run(claudereport.fetch_once("https://example.test/latest.json")) is None  # same one again


def test_fetch_once_keeps_old_report_on_errors(monkeypatch, tmp_path):
    import asyncio
    monkeypatch.setattr(claudereport, "PATH", tmp_path / "rep.json")
    claudereport.save("oud", "blijft", now=5.0)
    for status, body in ((404, b"nope"), (200, b"{nope"), (200, b"x" * (70 * 1024))):
        _mock(monkeypatch, status, body)
        assert asyncio.run(claudereport.fetch_once("https://example.test/latest.json")) is None
    assert claudereport.load()["text"] == "blijft"
    assert asyncio.run(claudereport.fetch_once("")) is None
