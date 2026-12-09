import asyncio
import time

import httpx
import pytest

from desk.infra import http
from desk.sources import dexscreener, rugcheck


def test_one_client_per_loop_is_reused():
    async def two():
        return http.client() is http.client()
    assert asyncio.run(two())


def test_cache_shares_one_call_between_concurrent_callers_and_never_caches_errors():
    calls = []

    async def work():
        calls.append(1)
        await asyncio.sleep(0.01)
        return 42

    async def boom():
        calls.append("x")
        raise RuntimeError("down")

    async def run():
        got = await asyncio.gather(*[http.cached("k", 5, work) for _ in range(5)])
        assert got == [42] * 5 and calls == [1]
        assert await http.cached("k", 5, work) == 42 and calls == [1]       # within the ttl
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await http.cached("e", 5, boom)
        assert calls == [1, "x", "x"]                                        # an error is tried again
    asyncio.run(run())


def test_limit_spaces_callers_and_backoff_doubles_then_halves():
    async def run():
        t0 = time.monotonic()
        for _ in range(3):
            async with http.limit("api", 0.05):
                pass
        return time.monotonic() - t0
    assert asyncio.run(run()) >= 0.09
    assert http.backoff("api", 60, 300) == 60 and http.backoff("api", 60, 300) == 120
    assert 119 < http.paused("api") <= 120
    http.recovered("api", 60)
    assert http._pause["api"]["seconds"] == 60


def test_dexscreener_serves_repeat_mints_from_memory(monkeypatch):
    hits = []

    def handler(request):
        hits.append(request.url.path)
        mints = request.url.path.rsplit("/", 1)[1].split(",")
        return httpx.Response(200, json={"pairs": [{"pairAddress": "P" + m, "baseToken": {"address": m},
                                                    "quoteToken": {"address": "SOL"}} for m in mints]})
    real = httpx.AsyncClient
    monkeypatch.setattr(http, "_factory", lambda **k: real(transport=httpx.MockTransport(handler)))

    async def run():
        a = await dexscreener.get_pairs_for_mints(["A", "B"])
        b = await dexscreener.get_pairs_for_mints(["B", "A"])          # risk loop and scout ask the same
        c = await dexscreener.get_pairs_for_mints(["A", "C"])          # only C is new
        return a, b, c
    a, b, c = asyncio.run(run())
    assert [p["pairAddress"] for p in a] == ["PA", "PB"] and len(b) == 2
    assert [p["pairAddress"] for p in c] == ["PA", "PC"]
    assert hits == ["/latest/dex/tokens/A,B", "/latest/dex/tokens/C"]


def test_rugcheck_report_is_reused_but_an_error_is_not(monkeypatch):
    codes = iter([500, 200, 200])
    hits = []

    def handler(request):
        hits.append(1)
        return httpx.Response(next(codes), json={"rugged": False})
    real = httpx.AsyncClient
    monkeypatch.setattr(http, "_factory", lambda **k: real(transport=httpx.MockTransport(handler)))

    async def run():
        with pytest.raises(httpx.HTTPStatusError):
            await rugcheck.get_report("MINT")
        assert await rugcheck.get_report("MINT") == {"rugged": False}
        assert await rugcheck.get_report("MINT") == {"rugged": False}
    asyncio.run(run())
    assert len(hits) == 2
