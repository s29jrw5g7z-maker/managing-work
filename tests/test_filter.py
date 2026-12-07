import asyncio
import dataclasses

import pytest

from grokbot import rpc
from grokbot.agents import filter as filter_agent
from grokbot.sources import rugcheck

from conftest import rows

SUPPLY = 1_000_000_000


def install_fakes(monkeypatch, authorities=None, holders=None, report=None, rpc_error=None):
    async def fake_authorities(mint):
        if rpc_error:
            raise rpc_error
        return authorities or {"mint_authority": None, "freeze_authority": None,
                               "supply": str(SUPPLY), "decimals": 6}

    async def fake_holders(mint, exclude_owners=None):
        default = [{"address": f"H{i}", "amount": str(SUPPLY // 100)} for i in range(10)]
        return [h for h in (holders or default) if h["address"] not in (exclude_owners or set())]

    async def fake_report(mint):
        return report if report is not None else {"rugged": False, "lpLockedPct": 100, "creator": "DEV1"}

    monkeypatch.setattr(rpc, "get_mint_authorities", fake_authorities)
    monkeypatch.setattr(rpc, "get_largest_holders", fake_holders)
    monkeypatch.setattr(rugcheck, "get_report_summary", fake_report)


def run(candidate):
    return asyncio.run(filter_agent.run_safe(candidate))


def last_reason():
    return rows("SELECT outcome, reason FROM decisions WHERE stage='filter' ORDER BY id DESC LIMIT 1")[0]


def test_good_candidate_passes(monkeypatch, good_candidate):
    install_fakes(monkeypatch)
    evidence = run(good_candidate)
    assert evidence is not None
    assert evidence["top10_pct"] == pytest.approx(10.0)
    assert last_reason()[0] == "pass"


@pytest.mark.parametrize("field,value,rule", [
    ("liquidity_usd", 10_000, "min_liquidity"),
    ("liquidity_usd", None, "min_liquidity"),
    ("volume_h24_usd", 1_000, "min_volume_h24"),
    ("volume_h24_usd", None, "min_volume_h24"),
    ("buys_h24", 10, "min_trades_h24"),
    ("market_cap_usd", 50_000_000, "mcap_liquidity_ratio"),
])
def test_arithmetic_kill_rules(monkeypatch, good_candidate, field, value, rule):
    install_fakes(monkeypatch)
    cand = dataclasses.replace(good_candidate, **{field: value})
    if field == "buys_h24":
        cand = dataclasses.replace(cand, sells_h24=10)
    assert run(cand) is None
    assert last_reason() == ("reject", rule)


def test_live_mint_authority_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, authorities={"mint_authority": "EVIL", "freeze_authority": None,
                                            "supply": str(SUPPLY), "decimals": 6})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "mint_authority_live")


def test_live_freeze_authority_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, authorities={"mint_authority": None, "freeze_authority": "EVIL",
                                            "supply": str(SUPPLY), "decimals": 6})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "freeze_authority_live")


def test_rpc_error_fails_closed(monkeypatch, good_candidate):
    install_fakes(monkeypatch, rpc_error=RuntimeError("429 Too Many Requests"))
    assert run(good_candidate) is None
    assert last_reason()[0] == "error"


def test_rugged_flag_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, report={"rugged": True})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "rugcheck_rugged_flag")


def test_unlocked_lp_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, report={"rugged": False, "lpLockedPct": 10})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "lp_not_locked")


def test_single_whale_rejected(monkeypatch, good_candidate):
    holders = [{"address": "WHALE", "amount": str(SUPPLY // 5)}]
    install_fakes(monkeypatch, holders=holders)
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "single_holder_concentration")


def test_top10_concentration_rejected(monkeypatch, good_candidate):
    holders = [{"address": f"H{i}", "amount": str(SUPPLY // 25)} for i in range(10)]  # 4% each, 40% total
    install_fakes(monkeypatch, holders=holders)
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "top10_concentration")


def test_pool_vault_excluded_from_concentration(monkeypatch, good_candidate):
    holders = [{"address": "POOL1", "amount": str(SUPPLY // 2)}] + \
              [{"address": f"H{i}", "amount": str(SUPPLY // 100)} for i in range(10)]
    install_fakes(monkeypatch, holders=holders)
    assert run(good_candidate) is not None


def test_denylisted_deployer_rejected(monkeypatch, good_candidate, tmp_path):
    from grokbot.config import CONFIG
    with open(CONFIG.denylist_path, "w") as f:
        f.write("# comment\nDEV1\n")
    try:
        install_fakes(monkeypatch)
        assert run(good_candidate) is None
        assert last_reason() == ("reject", "known_rug_deployer")
    finally:
        open(CONFIG.denylist_path, "w").close()
