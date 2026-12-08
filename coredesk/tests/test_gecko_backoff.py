import asyncio

import httpx
import pytest

from desk.sources import geckoterminal as gt


def test_429_pauses_instead_of_blocking(monkeypatch):
    calls = []
    real_client = httpx.AsyncClient

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(429)

    monkeypatch.setattr(gt.httpx, "AsyncClient", lambda: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(gt, "_last_call", -1e9)
    gt._backoff.update(until=0.0, seconds=0.0)
    with pytest.raises(gt.Backoff):
        asyncio.run(gt.new_pools())
    assert len(calls) == 1 and gt._backoff["seconds"] == 60
    with pytest.raises(gt.Backoff):  # paused: no second request
        asyncio.run(gt.trending_pools())
    assert len(calls) == 1
    gt._backoff.update(until=0.0, seconds=0.0)
