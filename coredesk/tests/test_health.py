from desk import dashboard
from desk.infra import health


def setup_function():
    health.reset()


def test_failures_show_under_koppelingen_with_the_reason():
    health.ok("RugCheck (HOLD, DEV)")
    health.fail("Helius swaps (ALPHA, WHALE)", "Helius parsed-events: HTTP 429")
    rows = {c["name"]: c for c in dashboard.connections()}
    bad = rows["Live: Helius swaps (ALPHA, WHALE)"]
    assert bad["ok"] is False and "HTTP 429" in bad["note"] and "1 fouten" in bad["note"]
    assert rows["Live: RugCheck (HOLD, DEV)"]["ok"] is True


def test_a_later_success_marks_the_source_healthy_again():
    health.fail("RPC houders (HOLD)", "RPC getTokenLargestAccounts: HTTP 429")
    health.ok("RPC houders (HOLD)")
    (v,) = health.view()
    assert v["healthy"] and v["fail_n"] == 1 and v["ok_n"] == 1
