import asyncio
import dataclasses
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import rows
from desk import dashboard, db, executor, jupiter, loop, risk, scout
from desk.config import CONFIG


# --- discovery -------------------------------------------------------------

def test_migrations_wait_until_old_enough(monkeypatch):
    seen = []

    async def fake_enrich(mints, source):
        seen.append(list(mints))
        return []

    monkeypatch.setattr(scout, "enrich", fake_enrich)
    scout.PENDING.clear()
    q = asyncio.Queue()
    q.put_nowait({"mint": "NEW"})
    asyncio.run(scout.drain_migrations(q))
    assert seen == [] and "NEW" in scout.PENDING            # too young: not looked up yet

    scout.PENDING["NEW"][0] -= CONFIG.min_age_seconds + 1      # 15 minutes later
    asyncio.run(scout.drain_migrations(asyncio.Queue()))
    assert seen[-1] == ["NEW"]
    asyncio.run(scout.drain_migrations(asyncio.Queue()))
    assert len(seen) == 1                                      # re-checked at most every 5 minutes

    scout.PENDING["NEW"][0] -= scout.PENDING_GIVE_UP_SECONDS
    asyncio.run(scout.drain_migrations(asyncio.Queue()))
    assert "NEW" not in scout.PENDING                          # gave up after 6 hours


def test_migration_in_window_is_handed_over_once(monkeypatch, good):
    async def fake_enrich(mints, source):
        return [dataclasses.replace(good, mint=m) for m in mints]

    monkeypatch.setattr(scout, "enrich", fake_enrich)
    scout.PENDING.clear()
    scout.PENDING["MINT1"] = [time.time() - 3600, 0.0]
    assert [c.mint for c in asyncio.run(scout.drain_migrations(asyncio.Queue()))] == ["MINT1"]
    assert "MINT1" not in scout.PENDING


# --- guard -----------------------------------------------------------------

def test_guard_rejects_unknown_price_and_holders(fakes, good):
    from desk import guard

    assert asyncio.run(guard.run(dataclasses.replace(good, price_usd=None)))[2].startswith("price_unknown")
    fakes["holders"] = []
    assert asyncio.run(guard.run(good))[2].startswith("holders_unknown")


# --- risk and kill switches --------------------------------------------------

def _price(monkeypatch, value):
    async def price(mints):
        return [{"baseToken": {"address": m}, "priceUsd": str(value), "liquidity": {"usd": 1}} for m in mints]

    monkeypatch.setattr(risk.dexscreener, "get_pairs_for_mints", price)


def test_failed_sell_keeps_position_open(monkeypatch):
    db.open_position("M1", "ONE", 1.0, 0.08, mode="live")
    _price(monkeypatch, 0.5)

    async def failed_sell(*a):
        return {"status": "Failed"}

    monkeypatch.setattr(executor, "sell", failed_sell)
    assert asyncio.run(risk.check_all()) == []
    assert len(db.open_positions()) == 1 and rows("SELECT * FROM exits") == []
    assert "mislukt" in rows("SELECT text FROM events WHERE kind='kill'")[0][0]

    async def raising_sell(*a):
        raise TimeoutError()

    monkeypatch.setattr(executor, "sell", raising_sell)
    assert asyncio.run(risk.check_all()) == [] and len(db.open_positions()) == 1


def test_flatten_keeps_flag_until_everything_is_sold(monkeypatch):
    db.open_position("M1", "ONE", 1.0, 0.08, mode="live")
    Path(CONFIG.flatten_flag_path).touch()
    _price(monkeypatch, 1.1)

    async def failed_sell(*a):
        return {"status": "Failed"}

    monkeypatch.setattr(executor, "sell", failed_sell)
    closed, left = asyncio.run(risk.flatten_all())
    assert closed == [] and left == 1


def test_flatten_uses_last_known_price(monkeypatch):
    db.open_position("M1", "ONE", 1.0, 0.08)
    db.update_position("M1", 1.0, 0.8, False)

    async def no_price(mints):
        raise TimeoutError()

    monkeypatch.setattr(risk.dexscreener, "get_pairs_for_mints", no_price)
    closed, left = asyncio.run(risk.flatten_all())
    assert left == 0 and closed[0]["pnl_pct"] == pytest.approx(-20)


def test_live_buys_count_toward_hourly_limit():
    for i in range(CONFIG.max_trades_per_hour):
        db.log_order(f"M{i}", "buy", "live", 0.08, 1.0, 300, "sig", "Success")
    assert "buys per uur" in loop.kill_switch()


def test_prune_keeps_trades():
    db.log_event("info", "old")
    db.log_exit("X", "X", "stop_loss", 1.0, -6)
    with db.connect() as conn:
        conn.execute("UPDATE events SET ts = 0")
        conn.execute("UPDATE exits SET ts = 0")
    db.prune()
    assert rows("SELECT * FROM events") == [] and len(rows("SELECT * FROM exits")) == 1


# --- jupiter ---------------------------------------------------------------

def test_jupiter_calls_are_spaced(monkeypatch):
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    from desk.infra import http
    monkeypatch.setattr(http.asyncio, "sleep", fake_sleep)   # the shared limiter does the waiting

    async def two():
        await jupiter._throttle()
        await jupiter._throttle()

    asyncio.run(two())
    assert len(slept) == 1 and slept[0] > 2.0     # keyless: ~2.1 s between calls


# --- dashboard access --------------------------------------------------------

def test_public_bind_needs_token():
    assert dashboard.bind_problem(dataclasses.replace(CONFIG, dashboard_host="127.0.0.1")) is None
    assert "DASHBOARD_TOKEN" in dashboard.bind_problem(dataclasses.replace(CONFIG, dashboard_host="0.0.0.0"))
    assert "DASHBOARD_TOKEN" in dashboard.bind_problem(
        dataclasses.replace(CONFIG, dashboard_host="0.0.0.0", dashboard_token="short"))
    assert dashboard.bind_problem(
        dataclasses.replace(CONFIG, dashboard_host="0.0.0.0", dashboard_token="x" * 24)) is None


def test_token_protects_dashboard(monkeypatch):
    token = "t0ken-" + "x" * 20
    monkeypatch.setattr(dashboard, "CONFIG", dataclasses.replace(CONFIG, dashboard_token=token))
    server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    try:
        for path in ("/", "/api/state", "/?key=wrong"):
            with pytest.raises(urllib.error.HTTPError) as e:
                opener.open(base + path)
            assert e.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as e:
            opener.open(base + "/?key=" + token)
        assert e.value.code == 303 and e.value.headers["Location"] == "/"
        cookie = e.value.headers["Set-Cookie"].split(";")[0]
        assert "HttpOnly" in e.value.headers["Set-Cookie"]
        req = urllib.request.Request(base + "/api/state", headers={"Cookie": cookie})
        state = json.loads(opener.open(req).read())
        assert token not in json.dumps(state)
    finally:
        server.shutdown()


# --- phone / Railway -----------------------------------------------------------

def test_railway_defaults(monkeypatch, tmp_path):
    import importlib

    import desk.config as cfgmod

    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path))
    for k in ("DASHBOARD_HOST", "DB_PATH", "FLATTEN_FLAG_PATH", "PAUSE_FLAG_PATH"):
        monkeypatch.delenv(k, raising=False)
    c = cfgmod.Config()
    assert c.dashboard_host == "0.0.0.0"
    assert c.db_path == str(tmp_path / "coredesk.db") and c.pause_flag_path == str(tmp_path / "PAUSE")
    assert "DASHBOARD_TOKEN" in dashboard.bind_problem(c)
    monkeypatch.delenv("RAILWAY_ENVIRONMENT")
    assert cfgmod.Config().dashboard_host == "127.0.0.1"


def test_token_characters_are_checked():
    assert "letters" in dashboard.bind_problem(dataclasses.replace(CONFIG, dashboard_token="abc;def ghi jkl mno"))


def test_pause_blocks_buys_but_not_exits(fakes, good, monkeypatch):
    Path(CONFIG.pause_flag_path).touch()
    try:
        assert asyncio.run(loop.evaluate(good))["outcome"] == "blocked"
        assert db.open_positions() == []
        db.open_position("M1", "ONE", 1.0, 0.08)
        _price(monkeypatch, 0.5)
        assert asyncio.run(risk.check_all())[0]["reason"] == "stop_loss"   # exits still run
    finally:
        Path(CONFIG.pause_flag_path).unlink(missing_ok=True)


def test_alerts_are_optional_and_throttled(monkeypatch):
    from desk import alerts

    sent = []

    async def fake_send(text, title="Core Desk"):
        sent.append(text)

    monkeypatch.setattr(alerts, "send", fake_send)

    async def go():
        alerts.notify("a")                                   # no topic: nothing
        monkeypatch.setattr(alerts, "CONFIG", dataclasses.replace(CONFIG, ntfy_topic="t" * 20))
        alerts.notify("b")
        alerts.notify("c", key="k", every_seconds=60)
        alerts.notify("d", key="k", every_seconds=60)        # same key within a minute: dropped
        await asyncio.sleep(0)

    alerts._last_sent.clear()
    asyncio.run(go())
    assert sent == ["b", "c"]


def _server(monkeypatch, token):
    monkeypatch.setattr(dashboard, "CONFIG", dataclasses.replace(CONFIG, dashboard_token=token))
    server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _req(url, data=None, headers=None):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    try:
        r = urllib.request.build_opener(NoRedirect).open(urllib.request.Request(url, data=data, headers=headers or {}))
        return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def test_login_form_and_controls(monkeypatch):
    token = "phone_" + "y" * 20
    server, base = _server(monkeypatch, token)
    try:
        for path in ("/healthz", "/manifest.webmanifest", "/icon.png"):     # no data, no login needed
            assert _req(base + path)[0] == 200
        code, _, body = _req(base + "/")
        assert code == 401 and b'name="key"' in body
        monkeypatch.setattr(dashboard.time, "sleep", lambda s: None)
        assert _req(base + "/login", data=b"key=wrong")[0] == 401
        code, headers, _ = _req(base + "/login", data=f"key={token}".encode())
        assert code == 303 and headers["Location"] == "/"
        cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}

        # Controls need the cookie AND the X-Desk header.
        assert _req(base + "/api/pause", data=b'{"on": true}', headers=cookie)[0] == 401
        assert _req(base + f"/api/pause?key={token}", data=b'{"on": true}', headers={"X-Desk": "1"})[0] == 401
        code, _, body = _req(base + "/api/pause", data=b'{"on": true}', headers={**cookie, "X-Desk": "1"})
        assert code == 200 and json.loads(body) == {"paused": True} and loop.paused()
        _req(base + "/api/pause", data=b'{"on": false}', headers={**cookie, "X-Desk": "1"})
        assert not loop.paused()
        assert _req(base + "/api/flatten", data=b"{}", headers={**cookie, "X-Desk": "1"})[0] == 200
        assert loop.flatten_requested()
        state = json.loads(_req(base + "/api/state", headers=cookie)[2])
        assert state["flatten_pending"] is True and token not in json.dumps(state)
    finally:
        server.shutdown()
        Path(CONFIG.flatten_flag_path).unlink(missing_ok=True)


def test_safe_reason_never_leaks_url_or_key():
    from desk import rpc
    assert rpc.safe_reason(rpc.RPCError("RPC getAccountInfo: HTTP 401")) == "RPC getAccountInfo: HTTP 401"
    leak = rpc.RPCError("RPC x: https://mainnet.helius-rpc.com/?api-key=abcd1234 and " + "k" * 40)
    out = rpc.safe_reason(leak)
    assert "helius-rpc.com" not in out and "abcd1234" not in out and "k" * 40 not in out
    assert rpc.safe_reason(KeyError("https://secret.example/?api-key=zzz")) == "KeyError"
