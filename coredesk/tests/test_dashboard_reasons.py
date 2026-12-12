"""Why-no-buy labels on the dashboard."""
from desk.dashboard import reason_key


def test_guard_rule_gets_dutch_label():
    assert reason_key(["Gevonden", "Afgewezen: single_holder: largest holder 34.0%"]) == "één houder te groot"


def test_unknown_rule_falls_back_to_code():
    assert reason_key(["Afgewezen: something_new: x"]) == "something_new"


def test_no_buy_reasons():
    assert reason_key(["Agents: 2/8 ja", "Geen koop: 2/8 eens, minimaal 4"]) == "te weinig agents ja"
    assert reason_key(["Geen koop: nee van WHALE, DEV"]) == "nee van WHALE"


def test_bought_has_no_reason():
    assert reason_key(["Agents: 5/8 ja", "Gekocht 0.0800 SOL (live)"]) is None


def test_state_lists_trades_for_the_alert_even_when_many_other_events_follow():
    from desk import dashboard, db
    db.init_db()
    db.log_event("buy", "Gekocht $AAA: 4/8 agents eens", "MintA", "AAA")
    for _ in range(60):  # cards and checks push the buy out of the last-40 events
        db.log_event("checking", "Bezig", "MintX", "X")
    st = dashboard.build_state()
    assert st["ticker"] and st["ticker"][0]["symbol"] == "AAA" and st["ticker"][0]["id"] > 0
    assert st["buys_total"] >= 1
