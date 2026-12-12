import asyncio
import dataclasses

import pytest

from conftest import SUPPLY, report, rows
from desk import guard


def run(c):
    return asyncio.run(guard.run(c))


def test_good_coin_passes_with_steps(fakes, good):
    ev, steps, why = run(good)
    assert why is None
    assert ev["dev_pct"] == 0 and ev["bundle_pct"] == 0
    assert ev["round_trip_loss_pct"] == pytest.approx(2.5)
    assert steps[0] == "Gevonden" and any(s.startswith("Rug check: dev") for s in steps)
    assert rows("SELECT outcome FROM decisions WHERE stage='guard'") == [("pass",)]


@pytest.mark.parametrize("change, rule", [
    ({"liquidity_usd": 10_000}, "min_liquidity"),
    ({"volume_h24_usd": None}, "min_volume_h24"),
    ({"buys_h24": 50, "sells_h24": 50}, "min_trades_h24"),
    ({"market_cap_usd": 20_000_000}, "mcap_liquidity_ratio"),
    ({"price_change_m5_pct": 35.0}, "chasing_pump"),
    ({"price_change_m5_pct": None}, "price_change_unknown"),
])
def test_market_rules(fakes, good, change, rule):
    ev, _, why = run(dataclasses.replace(good, **change))
    assert ev is None and why.startswith(rule)


@pytest.mark.parametrize("state_change, rule", [
    ({"auth": {"mint_authority": "X"}}, "mint_authority_live"),
    ({"auth": {"freeze_authority": "X"}}, "freeze_authority_live"),
    ({"auth": {"extensions": ["metadataPointer", "transferHook"]}}, "token2022_extension"),
    ({"auth": {"program": "Other"}}, "unknown_token_program"),
    ({"report": report(rugged=True)}, "rugged"),
    ({"report": report(markets=[])}, "lp_lock_unknown"),
    ({"report": report(markets=[{"pubkey": "POOL1", "lp": {"lpLockedPct": 10}}])}, "lp_not_locked"),
    ({"report": report(creator=None)}, "creator_unknown"),
    ({"dev_balance": SUPPLY * 5 // 100}, "dev_holder_pct"),
    ({"holders": [{"address": "A", "owner": "W", "amount": str(SUPPLY // 5)}]}, "single_holder"),
    ({"report": RuntimeError("429")}, "rugcheck_unavailable"),
    ({"quotes": [{"outAmount": "0", "routePlan": []}, {}]}, "no_buy_route"),
    ({"quotes": [{"outAmount": "5", "routePlan": [{}]}, {"outAmount": "70000000", "routePlan": [{}]}]},
     "round_trip_loss"),
])
def test_kill_rules_reject(fakes, good, state_change, rule):
    fakes.update(state_change)
    ev, steps, why = run(good)
    assert ev is None and why.startswith(rule), why


def test_bundles_over_cap_reject(fakes, good):
    fakes["report"] = report(graphInsidersDetected=30, insiderNetworks=[
        {"id": "a", "currentHolding": SUPPLY * 10 // 100}, {"id": "b", "currentHolding": SUPPLY * 6 // 100}])
    ev, _, why = run(good)
    assert ev is None and why.startswith("bundles:")


def test_bundles_under_cap_pass(fakes, good):
    fakes["report"] = report(graphInsidersDetected=5, insiderNetworks=[{"id": "a", "currentHolding": SUPPLY // 100}])
    ev, _, why = run(good)
    assert why is None and ev["bundle_pct"] == pytest.approx(1.0)


@pytest.mark.parametrize("rep", [
    {k: v for k, v in report().items() if k != "graphInsidersDetected"},   # field missing
    report(graphInsidersDetected=3, insiderNetworks=None),                 # detected but not listed
    report(graphInsidersDetected=3, insiderNetworks=[{"id": "a"}]),         # no holding
])
def test_unknown_bundles_fail_closed(fakes, good, rep):
    fakes["report"] = rep
    ev, _, why = run(good)
    assert ev is None and why.startswith("bundles_unknown")


def test_rpc_error_fails_closed_with_reason(fakes, good):
    fakes["rpc_error"] = TimeoutError()
    ev, _, why = run(good)
    assert ev is None and why == "error: TimeoutError"
    assert rows("SELECT outcome, reason FROM decisions") == [("error", "TimeoutError")]


def test_pool_vault_excluded_from_holders(fakes, good):
    fakes["holders"] = [{"address": "V", "owner": "POOL1", "amount": str(SUPPLY // 2)}] + [
        {"address": f"A{i}", "owner": f"H{i}", "amount": str(SUPPLY // 100)} for i in range(10)]
    ev, _, why = run(good)
    assert why is None and ev["largest_holder_pct"] == pytest.approx(1.0)


def test_rpc_errors_never_contain_the_rpc_url(monkeypatch):
    import dataclasses as dc

    import httpx

    from desk import rpc

    secret_url = "https://mainnet.helius-rpc.com/?api-key=SECRETKEY"
    monkeypatch.setattr(rpc, "CONFIG", dc.replace(rpc.CONFIG, solana_rpc_url=secret_url))

    def handler(request):
        return httpx.Response(429, text="slow down")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await rpc._rpc(client, "getAccountInfo", [])

    with pytest.raises(rpc.RPCError) as info:
        asyncio.run(go())
    assert str(info.value) == "RPC getAccountInfo: HTTP 429"
    assert "SECRET" not in str(info.value) and info.value.__cause__ is None


def test_compound_grows_with_profit_only(monkeypatch):
    import dataclasses
    from desk import guard, db
    from desk.config import CONFIG
    base = dataclasses.replace(CONFIG, stack_size_sol=0.5, position_size_pct=16.0,
                               compound=True, compound_max_multiple=3.0)
    monkeypatch.setattr(guard, "CONFIG", base)
    for pnl, want in [(-0.2, 0.5), (0.0, 0.5), (0.25, 0.75), (5.0, 1.5)]:
        monkeypatch.setattr(db, "net_pnl_total_sol", lambda p=pnl: p)
        assert abs(guard.effective_stack_sol() - want) < 1e-9
    off = dataclasses.replace(base, compound=False)
    monkeypatch.setattr(guard, "CONFIG", off)
    monkeypatch.setattr(db, "net_pnl_total_sol", lambda: 5.0)
    assert guard.effective_stack_sol() == 0.5


def test_total_loss_switches_desk_off(monkeypatch):
    from desk import loop
    import dataclasses
    monkeypatch.setattr(loop, "CONFIG", dataclasses.replace(loop.CONFIG, stack_size_sol=0.5, total_loss_limit_pct=50.0))
    monkeypatch.setattr(loop.db, "net_pnl_total_sol", lambda: -0.26)
    assert loop.total_loss_hit() and "totaalverlies" in loop.kill_switch()
    monkeypatch.setattr(loop.db, "net_pnl_total_sol", lambda: -0.20)
    assert not loop.total_loss_hit()


def test_known_amm_and_vault_accounts_are_not_holders(fakes, good):
    # 2026-12-09: VCITY and Blip had a known AMM account as "top holder" (5.6% and 18.2%).
    fakes["report"] = report(markets=[{"pubkey": "POOL1", "liquidityA": "VAULT_A", "lp": {"lpLockedPct": 100}}],
                             knownAccounts={"AMM2": {"type": "AMM"}, "LOCK": {"type": "LOCKER"}})
    fakes["holders"] = ([{"address": "VAULT_A", "owner": "X", "amount": str(SUPPLY // 3)},
                         {"address": "B", "owner": "AMM2", "amount": str(SUPPLY // 5)}]
                        + [{"address": f"A{i}", "owner": f"H{i}", "amount": str(SUPPLY // 100)} for i in range(10)])
    ev, _, why = run(good)
    assert why is None and ev["largest_holder_pct"] == pytest.approx(1.0)


def test_rugcheck_holder_list_is_the_stricter_cross_check(fakes, good):
    # The RPC list looks spread out, RugCheck sees one wallet with 12%: the stricter view counts.
    fakes["report"] = report(topHolders=[{"address": "T1", "owner": "BIG", "pct": 12.0},
                                         {"address": "T0", "owner": "POOL1", "pct": 40.0}])
    ev, _, why = run(good)
    assert ev is None and why.startswith("single_holder")


def test_rugcheck_creator_balance_counts_for_dev(fakes, good):
    fakes["report"] = report(creatorBalance=SUPPLY // 20)   # 5% while the RPC balance says 0
    ev, _, why = run(good)
    assert ev is None and why.startswith("dev_holder_pct")


def _rpc_refuses_holders(fakes):
    from desk import rpc
    fakes["holders_error"] = rpc.RPCError("RPC getTokenLargestAccounts error: {'code': -32010}")


def test_rpc_refusal_uses_rugcheck_holder_list(fakes, good):
    # 2026-12-11: free RPCs refuse getTokenLargestAccounts for Token-2022 mints; RugCheck's list decides.
    _rpc_refuses_holders(fakes)
    fakes["report"] = report(topHolders=[{"address": "T0", "owner": "POOL1", "pct": 40.0}]
                             + [{"address": f"T{i}", "owner": f"H{i}", "pct": 3.0 - i * 0.2} for i in range(1, 12)])
    ev, _, why = run(good)
    assert why is None
    assert ev["holders_checked"] == "RugCheck" and ev["largest_holder_pct"] == pytest.approx(2.8)
    assert ev["holder_count"] == 11


def test_rpc_refusal_rugcheck_list_still_rejects(fakes, good):
    _rpc_refuses_holders(fakes)
    fakes["report"] = report(topHolders=[{"address": "T1", "owner": "BIG", "pct": 12.0}])
    ev, _, why = run(good)
    assert ev is None and why.startswith("single_holder")


def test_rpc_refusal_without_rugcheck_list_fails_closed(fakes, good):
    _rpc_refuses_holders(fakes)
    ev, _, why = run(good)
    assert ev is None and why.startswith("error: ")


def test_rpc_refusal_rugcheck_creator_split(fakes, good):
    _rpc_refuses_holders(fakes)
    fakes["report"] = report(topHolders=[{"address": f"T{i}", "owner": f"H{i}", "pct": 2.0} for i in range(12)])
    ev, _, why = run(dataclasses.replace(good, pair_created_ts=good.discovered_ts - 600))
    assert ev is None and why.startswith("creator_split")
