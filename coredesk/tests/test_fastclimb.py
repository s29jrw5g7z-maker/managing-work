import base64
import struct

from solders.pubkey import Pubkey

from desk import fastclimb as fc
from desk.config import CONFIG


def _trade(mint, user, sol, is_buy, vsol, vtoken, rsol, tokens=1000):
    d = fc.TRADE_EVENT + bytes(mint) + struct.pack("<QQB", sol, tokens, int(is_buy)) + bytes(user) + \
        struct.pack("<qQQQQ", 1, vsol, vtoken, rsol, 0)
    return base64.b64encode(d).decode()


def _create(mint, creator, curve=None, name="N", sym="S", supply=1_000_000_000_000_000):
    def s(x):
        return struct.pack("<I", len(x)) + x.encode()
    d = fc.CREATE_EVENT + s(name) + s(sym) + s("u") + bytes(mint) + bytes(curve or fc.bonding_curve_pda(mint)) + \
        bytes(creator) + bytes(creator) + struct.pack("<qQQQQ", 1, 1, 30_000_000_000, 1, supply)
    return base64.b64encode(d).decode()


def k(i):
    return Pubkey.from_bytes(bytes([i]) * 32)


def test_global_pda():
    assert str(fc.GLOBAL) == "4wTV1YmiEkRvAtNtsSGPtUrqRYQMe5SKy2uB4Jjaxnjf"


def test_decode_trade_and_create():
    m, u = k(1), k(2)
    ev = fc.decode_event(_trade(m, u, 5, True, 10, 20, 30))
    assert ev["type"] == "trade" and ev["mint"] == m and ev["user"] == u and ev["is_buy"] and ev["rsol"] == 30
    ev = fc.decode_event(_create(m, u, sym="ABC"))
    assert ev["type"] == "create" and ev["symbol"] == "ABC" and ev["creator"] == u
    assert fc.decode_event("AAAA") is None and fc.decode_event("!!") is None


def _launch(engine, mint, creator, slot=1, now=0.0):
    ev = fc.decode_event(_create(mint, creator))
    return engine.on_create(ev, slot, now)


def _buy(engine, mint, user, sol_lamports, slot, now, rsol, is_buy=True):
    ev = fc.decode_event(_trade(mint, user, sol_lamports, is_buy, 40_000_000_000, 700_000_000_000_000, rsol))
    return engine.on_trade(ev, slot, now)


def test_trigger_on_clean_climb():
    e, m, dev = fc.MomentumEngine(), k(1), k(99)
    _launch(e, m, dev, slot=10)
    res = None
    for i in range(10):
        res = _buy(e, m, k(10 + i), 400_000_000, 11 + i, 2.6 + i * 0.1, 4_000_000_000) or res
    assert res and res[0] == "trigger" and e.passed == 1


def test_slot0_bundle_rejected():
    e, m, dev = fc.MomentumEngine(), k(1), k(99)
    _launch(e, m, dev, slot=10)
    out = None
    for i in range(3):
        out = _buy(e, m, k(10 + i), 100_000_000, 10, 0.1, 1_000_000_000) or out
    assert out[0] == "reject" and out[2] == "slot0_bundle"


def test_dev_dump_and_allocation():
    e, m, dev = fc.MomentumEngine(), k(1), k(99)
    _launch(e, m, dev)
    assert _buy(e, m, dev, 1, 5, 1.0, 1, is_buy=False)[2] == "dev_dump"
    e2, m2 = fc.MomentumEngine(), k(2)
    _launch(e2, m2, dev)
    ev = fc.decode_event(_trade(m2, dev, 1, True, 1, 1, 1, tokens=100_000_000_000_000))
    assert e2.on_trade(ev, 5, 1.0)[2] == "dev_allocation"


def test_sweep_rejects_with_reason():
    e, m = fc.MomentumEngine(), k(1)
    _launch(e, m, k(99))
    out = e.sweep(CONFIG.fc_hold_seconds + 1)
    assert out and out[0][2] == "low_buyers"


def _pos(entry=1.0, **kw):
    base = dict(mint="m", symbol="S", creator="c", token_program=fc.TOKEN_LEGACY, entry_price=entry,
                entry_sol=0.08, tokens=1000, remaining=1000, peak_price=entry, last_price=entry, opened_at=0,
                last_buy_t=100.0)
    base.update(kw)
    return fc.Position(**base)


def test_exit_rules():
    p = _pos()
    assert fc.exit_decision(p, 0.74, 101) == ("HARD_SL", 1.0)
    assert fc.exit_decision(p, 1.65, 101) == ("TP1", 0.65)
    p.tp1_done, p.peak_price = True, 2.0
    assert fc.exit_decision(p, 1.59, 101) == ("TRAILING_STOP", 1.0)
    assert fc.exit_decision(p, 1.7, 101) is None
    q = _pos()
    assert fc.exit_decision(q, 1.1, 100 + CONFIG.fc_stagnation_seconds) == ("STAGNATION", 1.0)
    assert fc.exit_decision(q, 1.3, 100 + CONFIG.fc_stagnation_seconds) is None


def test_instruction_layout():
    user, mint, creator = k(3), k(4), k(5)
    b = fc.buy_instruction(user, mint, creator, fc.TOKEN_LEGACY, fc.FALLBACK_FEE_RECIPIENT, 80, 7,
                          buyback=[k(20 + i) for i in range(8)])
    assert bytes(b.data)[:8] == fc.BUY_EXACT_SOL_IN and len(b.accounts) == 25
    assert b.accounts[16].pubkey == fc.bonding_curve_v2_pda(mint) and b.accounts[17].pubkey == k(20)
    assert b.accounts[6].pubkey == user and b.accounts[6].is_signer
    assert b.accounts[3].pubkey == fc.bonding_curve_pda(mint)
    s = fc.sell_instruction(user, mint, creator, fc.TOKEN_LEGACY, fc.FALLBACK_FEE_RECIPIENT, 5, 1,
                            buyback=[k(20 + i) for i in range(8)])
    assert bytes(s.data)[:8] == fc.SELL and len(s.accounts) == 23 and s.accounts[6].pubkey == user


def test_curve_math():
    assert fc.curve_tokens_out(30_000_000_000, 1_000_000_000_000_000, 80_000_000) > 0
    assert fc.curve_sol_out(30_000_000_000, 1_000_000_000_000_000, 1_000_000_000) >= 0


# ---- mayhem launches (2026-12-09: about half of all launches; verified by a mainnet simulation)
def _create_v2(mint, creator, mayhem, cashback):
    d = base64.b64decode(_create(mint, creator)) + bytes(fc.TOKEN_2022) + bytes([int(mayhem), int(cashback)])
    return base64.b64encode(d).decode()


def test_mayhem_launch_is_watched_not_rejected():
    e, m = fc.MomentumEngine(), k(5)
    ev = fc.decode_event(_create_v2(m, k(99), mayhem=True, cashback=False))
    assert ev["mayhem"] and not ev["cashback"]
    assert e.on_create(ev, 1, 0.0) is None
    assert e.active[str(m)].mayhem is True and e.rejections["unsupported_mode"] == 0


def test_cashback_launch_still_rejected():
    e, m = fc.MomentumEngine(), k(6)
    ev = fc.decode_event(_create_v2(m, k(99), mayhem=False, cashback=True))
    res = e.on_create(ev, 1, 0.0)
    assert res and res[0] == "reject" and res[2] == "unsupported_mode"


def test_mayhem_uses_the_mayhem_fee_recipient():
    ex = fc.LiveExecutor()
    ex.fee_recipient, ex.mayhem_fee_recipient = k(41), k(48)
    assert ex.fee_recipient_for(False) == k(41)
    assert ex.fee_recipient_for(True) == k(48)
    ex.mayhem_fee_recipient = None
    try:
        ex.fee_recipient_for(True)
        raise AssertionError("must refuse a mayhem trade without the mayhem fee recipient")
    except RuntimeError:
        pass


def _climb(buyers, lamports_each):
    e, m = fc.MomentumEngine(), k(1)
    _launch(e, m, k(99), slot=10)
    res = None
    for i in range(buyers):
        res = _buy(e, m, k(10 + i), lamports_each, 11 + i, 2.6 + i * 0.1, 4_000_000_000) or res
    return e, res


def test_six_buyers_only_on_high_volume():
    # 6 buyers with 0.4 SOL each (2.4 SOL): too little volume, no trigger
    e, res = _climb(6, 400_000_000)
    assert res is None and e.passed == 0
    # 6 buyers with 0.9 SOL each (5.4 SOL >= FC_VOLUME_SOL): trigger, marked as a volume pass
    e, res = _climb(6, 900_000_000)
    assert res and res[0] == "trigger" and res[2] == "volume" and e.passed_volume == 1
    # 5 buyers never pass, however much volume
    e, res = _climb(5, 2_000_000_000)
    assert res is None


def test_curve_state_reads_creator_and_mayhem():
    raw = bytes(49) + bytes(k(7)) + b"\x01" + bytes(10)
    assert fc.curve_state(raw) == (k(7), True)
    assert fc.curve_state(bytes(49) + bytes(k(7))) == (k(7), False)


def _snipe(monkeypatch, curve_reply):
    import asyncio
    from solders.hash import Hash
    from desk import rpc as rpcmod
    eng = fc.FastClimbSniperEngine()
    eng.status, eng.exec.payer, eng.exec.blockhash = "RUNNING", k(3), Hash.default()
    built = []

    async def bal(_):
        return 10 * fc.LAMPORTS

    async def fake_rpc(method, params):
        if isinstance(curve_reply, Exception):
            raise curve_reply
        return curve_reply

    def capture(payer, ixs, *a, **kw):
        built.append(ixs)
        raise RuntimeError("stop before sending")
    monkeypatch.setattr(rpcmod, "get_sol_balance", bal)
    monkeypatch.setattr(eng.exec, "rpc", fake_rpc)
    monkeypatch.setattr(fc, "build_unsigned", capture)
    ln = fc.Launch(mint=str(k(1)), curve=str(fc.bonding_curve_pda(k(1))), creator=str(k(99)), symbol="S",
                   token_program=fc.TOKEN_LEGACY, supply=10**15, create_slot=1, created_at=0.0,
                   vsol=30_000_000_000, vtoken=10**15)
    asyncio.run(eng._buy(ln, 0.0))
    return built


def test_snipe_pays_the_curves_creator_vault(monkeypatch):
    # 2026-12-09: the create event named one creator, the curve another; pump.fun checks the curve's
    raw = bytes(49) + bytes(k(7)) + b"\x00" + bytes(100)
    reply = {"value": {"data": [base64.b64encode(raw).decode(), "base64"]}}
    built = _snipe(monkeypatch, reply)
    keys = [a.pubkey for a in built[0][1].accounts]
    assert fc.creator_vault_pda(k(7)) in keys and fc.creator_vault_pda(k(99)) not in keys


def test_snipe_without_curve_data_does_not_buy(monkeypatch):
    assert _snipe(monkeypatch, RuntimeError("429")) == []
    assert _snipe(monkeypatch, {"value": None}) == []


def test_three_losing_snipes_in_a_row_pause_the_sniper_for_an_hour():
    import time as _t
    from desk import db, fastclimb
    db.init_db()
    with db.connect() as conn:
        conn.execute("DELETE FROM exits")
    now = _t.time()
    for i, pnl in enumerate((-35.0, -11.0, -39.0)):
        db.log_exit(f"L{i}", "L", "hard_stop", 1.0, pnl, mode="pump", source="sniper")
    assert fastclimb.loss_streak_pause(now) and "verliezers op rij" in fastclimb.loss_streak_pause(now)
    assert fastclimb.loss_streak_pause(now + 3601) is None          # an hour after the last loss: snipe again
    db.log_exit("W", "W", "take_profit", 1.0, 72.0, mode="pump", source="sniper")
    assert fastclimb.loss_streak_pause(now) is None                 # a win breaks the streak
    db.log_exit("B", "B", "stop_loss", 1.0, -6.0, source="bot")     # the desk's trades do not count
    assert fastclimb.loss_streak_pause(now) is None


def test_profit_lock_keeps_todays_sniper_profit():
    """2026-12-11: +0.081 on E7em, then three losers gave most of it back. With the lock
    the sniper stops once half of the day's peak is gone, and starts again after midnight."""
    import time as _t
    from desk import db, fastclimb
    db.init_db()
    with db.connect() as conn:
        conn.execute("DELETE FROM exits")
    start, tomorrow = fastclimb._amsterdam_midnight(_t.time())
    seq = [("2cbU", 16.0, 0.023), ("Aaog", -24.0, -0.034), ("E7em", 58.0, 0.081), ("41pG", -25.0, -0.036)]
    for i, (sym, pct, sol) in enumerate(seq):
        db.log_exit(sym, sym, "x", 1.0, pct, mode="pump", size_sol=0.14, net_pnl_sol=sol, source="sniper")
        with db.connect() as conn:
            conn.execute("UPDATE exits SET ts=? WHERE mint=?", (start + 60 * (i + 1), sym))
    now = start + 600
    assert fastclimb.profit_lock(start + 60 * 3 + 1) is None        # right after the +0.081 win: keep sniping
    msg = fastclimb.profit_lock(now)                                # peak +0.070, now +0.034: half given back
    assert msg and "winst vastgezet" in msg
    assert fastclimb.profit_lock(tomorrow + 60) is None             # a new day starts fresh
    db.log_exit("B", "B", "stop_loss", 1.0, -50.0, net_pnl_sol=-0.5, source="bot")   # desk trades do not count
    assert fastclimb.profit_lock(start + 60 * 3 + 1) is None


def test_profit_lock_needs_a_real_peak_and_can_be_switched_off(monkeypatch):
    import time as _t
    from desk import db, fastclimb
    from desk.config import CONFIG
    db.init_db()
    with db.connect() as conn:
        conn.execute("DELETE FROM exits")
    start, _ = fastclimb._amsterdam_midnight(_t.time())
    for i, sol in enumerate((0.02, -0.015)):                       # small win, then a loss: below the 0.05 floor
        db.log_exit(f"S{i}", "S", "x", 1.0, 0.0, mode="pump", net_pnl_sol=sol, source="sniper")
        with db.connect() as conn:
            conn.execute("UPDATE exits SET ts=? WHERE mint=?", (start + 60 * (i + 1), f"S{i}"))
    assert fastclimb.profit_lock(start + 600) is None
    db.log_exit("W", "W", "x", 1.0, 0.0, mode="pump", net_pnl_sol=0.1, source="sniper")
    db.log_exit("L", "L", "x", 1.0, 0.0, mode="pump", net_pnl_sol=-0.08, source="sniper")
    with db.connect() as conn:
        conn.execute("UPDATE exits SET ts=? WHERE mint='W'", (start + 300,))
        conn.execute("UPDATE exits SET ts=? WHERE mint='L'", (start + 400,))
    assert fastclimb.profit_lock(start + 600)
    import dataclasses
    monkeypatch.setattr(fastclimb, "CONFIG", dataclasses.replace(CONFIG, fc_profit_lock_sol=0.0))
    assert fastclimb.profit_lock(start + 600) is None


def test_silent_log_stream_reconnects_to_the_next_rpc(monkeypatch):
    """2026-12-11: PublicNode kept the socket open but sent nothing for 50 minutes."""
    import asyncio

    hosts, got = [], []

    class FakeWS:
        def __init__(self, url):
            self.url = url

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def send(self, _):
            pass

        async def recv(self):
            if len(hosts) == 1:          # the first stream goes silent
                await asyncio.sleep(3600)
            return "{}"

    def fake_connect(url, **_):
        hosts.append(url)
        return FakeWS(url)

    async def on_message(msg):
        got.append(msg)
        if len(got) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(fc, "STREAM_IDLE_SECONDS", 0.05)
    monkeypatch.setattr(fc.websockets, "connect", fake_connect)
    monkeypatch.setattr(fc.rpc, "reserve_urls", lambda: ["https://reserve.example"])
    eng = fc.FastClimbSniperEngine()
    monkeypatch.setattr(eng, "_on_message", on_message)
    try:
        asyncio.run(eng._stream_loop())
    except asyncio.CancelledError:
        pass
    assert len(hosts) == 2 and hosts[1] == "wss://reserve.example" and got == ["{}", "{}"]


def test_a_stream_that_subscribes_but_stays_silent_is_passed_over(monkeypatch):
    """2026-12-11 13:00: PublicNode confirmed logsSubscribe and then sent nothing; the bot
    reconnected to it every minute instead of moving on to mainnet-beta."""
    import asyncio

    hosts, got = [], []
    note = '{"jsonrpc":"2.0","method":"logsNotification","params":{}}'

    class FakeWS:
        def __init__(self, url):
            self.url, self.sent_ack = url, False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def send(self, _):
            pass

        async def recv(self):
            if not self.sent_ack:
                self.sent_ack = True
                return '{"jsonrpc":"2.0","result":7,"id":1}'
            if "live" not in self.url:
                await asyncio.sleep(3600)
            return note

    def fake_connect(url, **_):
        hosts.append(url)
        return FakeWS(url)

    async def on_message(msg):
        got.append(msg)
        if got.count(note) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(fc, "STREAM_IDLE_SECONDS", 0.05)
    monkeypatch.setattr(fc.websockets, "connect", fake_connect)
    monkeypatch.setattr(fc.rpc, "reserve_urls", lambda: ["https://silent.example", "https://live.example"])
    eng = fc.FastClimbSniperEngine()
    monkeypatch.setattr(eng, "_on_message", on_message)
    try:
        asyncio.run(eng._stream_loop())
    except asyncio.CancelledError:
        pass
    assert hosts[1:] == ["wss://silent.example", "wss://live.example"]


def test_a_stream_that_delivered_and_dropped_is_reconnected_first(monkeypatch):
    """2026-12-11 14:50: mainnet-beta streamed, closed after ~30 s, and the bot then went back
    through the silent PublicNode (60 s lost) instead of reconnecting to mainnet-beta."""
    import asyncio

    hosts, got = [], []
    note = '{"jsonrpc":"2.0","method":"logsNotification","params":{}}'

    class Closed(Exception):
        pass

    class FakeWS:
        def __init__(self, url):
            self.url, self.n = url, 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def send(self, _):
            pass

        async def recv(self):
            self.n += 1
            if "live" not in self.url:
                await asyncio.sleep(3600)
            if self.n > 1:
                raise Closed()
            return note

    def fake_connect(url, **_):
        hosts.append(url)
        return FakeWS(url)

    async def on_message(msg):
        got.append(msg)
        if len(got) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(fc, "STREAM_IDLE_SECONDS", 0.05)
    monkeypatch.setattr(fc.websockets, "connect", fake_connect)
    monkeypatch.setattr(fc.rpc, "reserve_urls", lambda: ["https://live.example", "https://silent.example"])
    eng = fc.FastClimbSniperEngine()
    monkeypatch.setattr(eng, "_on_message", on_message)
    try:
        asyncio.run(eng._stream_loop())
    except asyncio.CancelledError:
        pass
    assert hosts[1:] == ["wss://live.example", "wss://live.example"]
