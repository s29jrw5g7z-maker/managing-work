from desk.dashboard import performance


def ex(net=None, gross=None):
    return {"net_pnl_sol": net, "gross_pnl_sol": gross}


def test_empty():
    p = performance([], 0.7)
    assert p["win_rate"] is None and p["profit_factor"] is None
    assert p["peak_sol"] == 0.7 and p["drawdown_pct"] == 0.0


def test_figures():
    p = performance([ex(0.1), ex(-0.05), ex(None, 0.02), ex(-0.15)], 1.0)
    assert p["win_rate"] == 50
    assert p["profit_factor"] == round(0.12 / 0.20, 2)
    assert p["peak_sol"] == 1.1
    assert p["drawdown_pct"] == round((1.1 - 0.92) / 1.1 * 100, 1)


def test_only_wins_has_no_factor():
    p = performance([ex(0.1)], 0.5)
    assert p["profit_factor"] is None and p["win_rate"] == 100
