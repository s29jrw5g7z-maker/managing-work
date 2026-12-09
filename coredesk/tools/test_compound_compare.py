import unittest

from compound_compare import compare


def buy(ts):
    return {"ts": ts, "sell": {"a": 1}, "signals": [
        {"mint": "a", "guard_ok": True, "dev_ok": True, "buy_price": 1}
    ]}


class CompareTests(unittest.TestCase):
    def test_smaller_loss_and_cost_stress(self):
        rows = [buy(1), {"ts": 2, "sell": {"a": "0.6"}}, buy(3),
                {"ts": 4, "sell": {"a": "0.6"}}]
        result = compare(rows, 3, 20, 2400, 0, 100)["scenarios"]
        big, small = result["screenshot"], result["smaller_size"]
        self.assertLess(big["later"]["equity_net_pct"], small["later"]["equity_net_pct"])
        self.assertLess(small["later_cost_stress"]["equity_net_pct"], small["later"]["equity_net_pct"])

    def test_no_carry_from_earlier_window(self):
        result = compare([buy(1), {"ts": 2, "sell": {"a": "0.5"}}], 2,
                         20, 2400, 0, 0)["scenarios"]["screenshot"]
        self.assertEqual(result["earlier"]["open_at_end"], 1)
        self.assertEqual(result["later"]["closed"], 0)

    def test_missing_prices_and_invalid_split(self):
        rows = [buy(1), buy(2), {"ts": 3, "sell": {}}]
        result = compare(rows, 2, 20, 2400, 0, 0)["scenarios"]["screenshot"]
        self.assertIsNone(result["later"]["equity_net_pct"])
        self.assertEqual(result["later"]["unpriced_snapshots"], 1)
        with self.assertRaises(ValueError):
            compare(rows, 10, 20, 2400, 0, 0)
