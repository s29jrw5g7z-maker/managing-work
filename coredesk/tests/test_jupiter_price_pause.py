import asyncio

import httpx
import pytest

from desk import jupiter
from desk.infra import http

_real_get_prices = jupiter.get_prices   # conftest stubs it out for every test; this file tests the real one


class _Client:
    calls = 0
    status = 429

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, **k):
        _Client.calls += 1
        return httpx.Response(_Client.status, json={"m": {"usdPrice": 2.0}}, request=httpx.Request("GET", url))


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(http, "_factory", _Client)
    jupiter._price_pause.update(until=0.0, wait=0.0)
    _Client.calls, _Client.status = 0, 429
    yield
    jupiter._price_pause.update(until=0.0, wait=0.0)


def test_an_http_error_rests_the_price_api_and_names_only_the_code():
    with pytest.raises(jupiter.PricePaused) as e:
        asyncio.run(_real_get_prices(["m"]))
    assert str(e.value) == "HTTP 429, resting 30s" and "jup.ag" not in str(e.value)
    with pytest.raises(jupiter.PricePaused, match="^resting"):
        asyncio.run(_real_get_prices(["m"]))
    assert _Client.calls == 1                       # no call while resting


def test_the_rest_doubles_and_a_success_resets_it():
    jupiter._price_pause.update(until=0.0, wait=30.0)
    with pytest.raises(jupiter.PricePaused, match="resting 60s"):
        asyncio.run(_real_get_prices(["m"]))
    jupiter._price_pause.update(until=0.0, wait=200.0)
    with pytest.raises(jupiter.PricePaused, match="resting 300s"):
        asyncio.run(_real_get_prices(["m"]))
    jupiter._price_pause["until"] = 0.0
    _Client.status = 200
    assert asyncio.run(_real_get_prices(["m"])) == {"m": 2.0}
    assert jupiter._price_pause["wait"] == 0.0
