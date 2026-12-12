import asyncio

import httpx
import pytest

from desk.infra import http
from desk.sources import geckoterminal as gt


def test_429_pauses_instead_of_blocking(monkeypatch):
    calls = []
    real_client = httpx.AsyncClient

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(429)

    monkeypatch.setattr(http, "_factory", lambda: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(gt, "_last_call", -1e9)
    gt._backoff.update(until=0.0, seconds=0.0)
    with pytest.raises(gt.Backoff):
        asyncio.run(gt.new_pools())
    assert len(calls) == 1 and gt._backoff["seconds"] == 60
    with pytest.raises(gt.Backoff):  # paused: no second request
        asyncio.run(gt.trending_pools())
    assert len(calls) == 1
    gt._backoff.update(until=0.0, seconds=0.0)


def test_a_success_halves_the_pause_and_the_scout_skips_while_paused(monkeypatch):
    import time as _t

    from desk import scout
    real_client = httpx.AsyncClient
    monkeypatch.setattr(http, "_factory", lambda: real_client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []}))))
    monkeypatch.setattr(gt, "_last_call", -1e9)
    gt._backoff.update(until=0.0, seconds=240.0)
    asyncio.run(gt.new_pools())
    assert gt._backoff["seconds"] == 120          # one success does not forget the 429s
    gt._backoff.update(until=_t.monotonic() + 60, seconds=120.0)
    calls = []

    async def boom(*a, **k):
        calls.append(1)
        raise AssertionError("called while paused")
    monkeypatch.setattr(gt, "new_pools", boom)
    monkeypatch.setattr(gt, "trending_pools", boom)
    scout._new_pools_state["last"] = scout._trending_state["last"] = 0.0
    assert asyncio.run(scout.poll_once()) == [] and calls == []
    gt._backoff.update(until=0.0, seconds=0.0)
