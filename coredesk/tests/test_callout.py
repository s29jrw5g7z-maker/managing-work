import json

from desk import callout, db
from test_hardening import _req, _server  # noqa: E402

MINT = "9FqpY62e1HqSqDvXXnx4DhTqErS27ngrvXsJVzhtpump"


def _coin(status="open"):
    db.init_db()
    db.log_scan(MINT, "FORE", "gecko", 600, 250_000, 33_000, {})
    db.log_decision(MINT, "guard", "pass", detail={"lp_locked_pct": 100, "top10_pct": 18.4, "dev_pct": 0.4,
                                                   "liquidity_usd": 33_000})
    db.log_votes(MINT, "FORE", [{"agent": "SURGE", "vote": "yes", "note": "volume x3 in 5 min"},
                                {"agent": "COPY", "vote": "yes", "note": "Snelle trader kocht 1.1 SOL"},
                                {"agent": "DEV", "vote": "abstain", "note": "x"}])
    db.open_position(MINT, "FORE", 0.0002, 0.1, mode="live")
    if status != "open":
        db.log_exit(MINT, "FORE", "stop_loss", 0.00016, -19.4, mode="live")
        db.close_position(MINT)


def test_open_coin_gets_a_callout_with_reasons_checks_and_disclosure():
    _coin()
    d = callout.draft(MINT)
    assert d["kind"] == "callout"
    assert d["text"].startswith("$FORE bij $250k market cap")
    assert "SURGE: volume x3 in 5 min" in d["text"] and "COPY: Snelle trader" in d["text"]
    assert "DEV" not in d["text"]                                   # only yes-votes are reasons
    assert "LP 100% gelockt" in d["text"] and "top-10 houders 18%" in d["text"]
    assert callout.DISCLOSURE in d["text"]
    assert callout.recent()[0] == {"mint": MINT, "symbol": "FORE", "ts": callout.recent()[0]["ts"], "open": True}


def test_sold_coin_gets_an_honest_recap_not_a_call():
    _coin("closed")
    d = callout.draft(MINT)
    assert d["kind"] == "recap" and "-19.4%" in d["text"] and "niet meer in" in d["text"]
    assert "post dit niet als call" in d["warning"]


def test_unknown_or_malformed_mint_gives_nothing():
    db.init_db()
    assert callout.draft("x' OR 1=1 --") is None
    assert callout.draft("So11111111111111111111111111111111111111112") is None


def test_dashboard_serves_the_draft_only_when_logged_in(monkeypatch):
    _coin()
    server, base = _server(monkeypatch, "geheim-token-1234567890")
    try:
        _, headers, _ = _req(base + "/login", data=b"key=geheim-token-1234567890")
        cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}
        code, _, body = _req(base + f"/api/callout?mint={MINT}", headers=cookie)
        assert code == 200 and json.loads(body)["kind"] == "callout"
        assert _req(base + "/api/callout?mint=nope", headers=cookie)[0] == 404
        assert _req(base + f"/api/callout?mint={MINT}")[0] == 401
        state = json.loads(_req(base + "/api/state", headers=cookie)[2])
        assert state["callouts"][0]["mint"] == MINT
    finally:
        server.shutdown()
