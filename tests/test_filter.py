import asyncio
import dataclasses

import pytest

from grokbot import jupiter, rpc
from grokbot.agents import filter as filter_agent
from grokbot.sources import rugcheck

from conftest import rows

SUPPLY = 1_000_000_000


TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
MARKETS = [{"pubkey": "POOL1", "lp": {"lpLockedPct": 100}}, {"pubkey": "OTHERPOOL", "lp": {"lpLockedPct": 0}}]


def install_fakes(monkeypatch, authorities=None, holders=None, report=None, rpc_error=None,
                  dev_balance=0, quotes=None, quote_error=None):
    async def fake_authorities(mint):
        if rpc_error:
            raise rpc_error
        base = {"mint_authority": None, "freeze_authority": None, "supply": str(SUPPLY), "decimals": 6,
                "program": TOKEN_2022, "extensions": ["metadataPointer", "tokenMetadata"]}
        return {**base, **(authorities or {})}

    async def fake_holders(mint, exclude_owners=None):
        default = [{"address": f"A{i}", "owner": f"H{i}", "amount": str(SUPPLY // 100)} for i in range(10)]
        excl = exclude_owners or set()
        return [h for h in (holders or default) if h["owner"] not in excl and h["address"] not in excl]

    async def fake_report(mint):
        return report if report is not None else {"rugged": False, "creator": "DEV1", "markets": MARKETS}

    async def fake_balance(owner, mint):
        return dev_balance

    # default round trip: 0.08 SOL in, 0.078 SOL back = 2.5% loss
    replies = list(quotes or [{"outAmount": "5000000", "routePlan": [{}]},
                              {"outAmount": "78000000", "routePlan": [{}]}])

    async def fake_quote(input_mint, output_mint, amount):
        if quote_error:
            raise quote_error
        return replies.pop(0)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(rpc, "get_mint_authorities", fake_authorities)
    monkeypatch.setattr(rpc, "get_largest_holders", fake_holders)
    monkeypatch.setattr(rpc, "get_token_balance_raw", fake_balance)
    monkeypatch.setattr(rugcheck, "get_report", fake_report)
    monkeypatch.setattr(jupiter, "get_quote", fake_quote)
    monkeypatch.setattr(filter_agent.asyncio, "sleep", no_sleep)


def run(candidate):
    return asyncio.run(filter_agent.run_safe(candidate))


def last_reason():
    return rows("SELECT outcome, reason FROM decisions WHERE stage='filter' ORDER BY id DESC LIMIT 1")[0]


def test_good_candidate_passes(monkeypatch, good_candidate):
    install_fakes(monkeypatch)
    evidence = run(good_candidate)
    assert evidence is not None
    assert evidence["top10_pct"] == pytest.approx(10.0)
    assert evidence["round_trip_loss_pct"] == pytest.approx(2.5)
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
    install_fakes(monkeypatch, authorities={"mint_authority": "EVIL"})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "mint_authority_live")


def test_live_freeze_authority_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, authorities={"freeze_authority": "EVIL"})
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
    install_fakes(monkeypatch, report={"rugged": False, "creator": "DEV1",
                                       "markets": [{"pubkey": "POOL1", "lp": {"lpLockedPct": 10}}]})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "lp_not_locked")


def test_single_whale_rejected(monkeypatch, good_candidate):
    holders = [{"address": "A0", "owner": "WHALE", "amount": str(SUPPLY // 5)}]
    install_fakes(monkeypatch, holders=holders)
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "single_holder_concentration")


def test_top10_concentration_rejected(monkeypatch, good_candidate):
    holders = [{"address": f"A{i}", "owner": f"H{i}", "amount": str(SUPPLY // 25)} for i in range(10)]  # 40%
    install_fakes(monkeypatch, holders=holders)
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "top10_concentration")


def test_pool_vault_excluded_from_concentration(monkeypatch, good_candidate):
    # Vault token accounts have their own address; their owner is the pool.
    holders = [{"address": "VAULT1", "owner": "POOL1", "amount": str(SUPPLY // 2)},
               {"address": "VAULT2", "owner": "OTHERPOOL", "amount": str(SUPPLY // 5)}] + \
              [{"address": f"A{i}", "owner": f"H{i}", "amount": str(SUPPLY // 100)} for i in range(10)]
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


def test_unsafe_token2022_extension_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, authorities={"extensions": ["metadataPointer", "permanentDelegate"]})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "token2022_extension")


def test_unknown_token_program_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, authorities={"program": "SomeOtherProgram111"})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "unknown_token_program")


def test_pool_missing_from_rugcheck_fails_closed(monkeypatch, good_candidate):
    install_fakes(monkeypatch, report={"rugged": False, "creator": "DEV1", "markets": []})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "lp_lock_unknown")


def test_dev_holding_over_3_percent_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, dev_balance=SUPPLY * 4 // 100)
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "dev_holder_pct")


def test_missing_creator_fails_closed(monkeypatch, good_candidate):
    install_fakes(monkeypatch, report={"rugged": False, "markets": MARKETS})
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "creator_unknown")


def test_no_sell_route_rejected(monkeypatch, good_candidate):
    install_fakes(monkeypatch, quotes=[{"outAmount": "5000000", "routePlan": [{}]},
                                       {"outAmount": "0", "routePlan": []}])
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "no_sell_route")


def test_jupiter_error_fails_closed(monkeypatch, good_candidate):
    install_fakes(monkeypatch, quote_error=RuntimeError("429"))
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "no_sell_route")


def test_expensive_round_trip_rejected(monkeypatch, good_candidate):
    # 0.08 SOL in, 0.07 back = 12.5% loss > 2 x 3% cap
    install_fakes(monkeypatch, quotes=[{"outAmount": "5000000", "routePlan": [{}]},
                                       {"outAmount": "70000000", "routePlan": [{}]}])
    assert run(good_candidate) is None
    assert last_reason() == ("reject", "round_trip_loss")
