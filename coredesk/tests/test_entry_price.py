import asyncio

from desk import risk

MINT = "Entry11111111111111111111111111111111pump"


def test_current_price_is_the_risk_loops_yardstick(monkeypatch):
    async def prices(mints):
        return [{"baseToken": {"address": MINT}, "priceUsd": "1.00", "liquidity": {"usd": 50000}}], {MINT: 0.94}
    monkeypatch.setattr(risk, "_fetch_prices", prices)
    # the lower of the two, exactly what check_all compares against
    assert asyncio.run(risk.current_price(MINT)) == 0.94
