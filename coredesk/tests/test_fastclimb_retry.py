import asyncio
import dataclasses

from desk import fastclimb, rpc
from desk.config import CONFIG


def test_sniper_retries_after_a_429_at_start(monkeypatch):
    calls = {"n": 0, "stopped": 0}

    class Fake:
        def __init__(self, **kw):
            self.status = "INIT"

        async def run(self):
            calls["n"] += 1
            if calls["n"] < 3:
                raise rpc.RPCError("RPC getAccountInfo: HTTP 429")

        async def stop(self):
            calls["stopped"] += 1

    monkeypatch.setattr(fastclimb, "CONFIG", dataclasses.replace(CONFIG, fastclimb=True, live_trading=True))
    monkeypatch.setattr(fastclimb, "FastClimbSniperEngine", Fake)
    monkeypatch.setattr(fastclimb, "START_RETRY_FIRST_S", 0)
    monkeypatch.setattr(fastclimb.alerts, "notify", lambda *a, **k: None)
    events = []
    monkeypatch.setattr(fastclimb.db, "log_event", lambda kind, text: events.append(text))
    asyncio.run(asyncio.wait_for(fastclimb.fastclimb_loop(lambda: None, asyncio.Lock()), 5))
    assert calls["n"] == 3 and calls["stopped"] == 2
    assert len(events) == 1 and "HTTP 429" in events[0]      # one event, not one per retry
