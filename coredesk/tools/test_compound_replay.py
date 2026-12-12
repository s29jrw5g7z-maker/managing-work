import unittest
from compound_replay import D, Replay


def signal(mint, **kw):
    return dict(mint=mint, guard_ok=True, dev_ok=True, buy_price=1) | kw


class TestReplay(unittest.TestCase):
    def test_sizing_cap_and_guard(self):
        r = Replay(20, 2400, 0)
        r.step(dict(ts=1, sell=dict(a=1, b=1, c=1, bad=1),
                    signals=[signal("bad", guard_ok=False), signal("a"), signal("b"), signal("c")]))
        self.assertEqual(list(r.positions), ["a", "b"])
        self.assertEqual([x["cash_spent"] for x in r.trades], [D("12"), D("4.8")])

    def test_stop_models_fill_and_trailing(self):
        r = Replay(20, 2400, 0)
        r.step(dict(ts=1, sell=dict(a=1, b=1), signals=[signal("a"), signal("b")]))
        r.step(dict(ts=2, sell=dict(a="0.70", b=2)))
        r.step(dict(ts=3, sell=dict(b="1.75")))
        exits = [x for x in r.trades if x["action"] == "sell"]
        self.assertEqual([x["reason"] for x in exits], ["stop", "trail"])
        self.assertEqual(exits[0]["cash_received"], D("8.40"))

    def test_goal_requires_fresh_quotes_and_latches(self):
        r = Replay(20, 30, 0)
        r.step(dict(ts=1, sell=dict(a=1, b=1), signals=[signal("a"), signal("b")]))
        r.step(dict(ts=2, sell=dict(a=3)))
        self.assertFalse(r.stopped)
        self.assertIsNone(r.report()["marked_equity"])
        r.step(dict(ts=3, sell=dict(a=3, b=1)))
        r.step(dict(ts=4, sell=dict(c=1), signals=[signal("c")]))
        self.assertTrue(r.stopped)
        self.assertEqual(r.positions, {})
        self.assertEqual([x["reason"] for x in r.trades if x["action"] == "sell"], ["goal", "goal"])

    def test_dev_alert_and_no_instant_reentry(self):
        r = Replay(20, 2400, 0)
        r.step(dict(ts=1, sell=dict(a=1), signals=[signal("a")]))
        r.step(dict(ts=2, sell=dict(a="0.99"), dev_alerts=["a"], signals=[signal("a")]))
        self.assertEqual(r.trades[-1]["reason"], "dev_alert")
        self.assertFalse(r.positions)

    def test_fee_and_timestamp_order(self):
        r = Replay(20, 2400, 100)
        r.step(dict(ts=1, sell=dict(a=1), signals=[signal("a")]))
        self.assertEqual(r.report()["marked_equity"], D("19.7612"))
        with self.assertRaises(ValueError):
            r.step(dict(ts=1))


if __name__ == "__main__":
    unittest.main()
