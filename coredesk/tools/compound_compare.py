"""Offline scenario comparison with a strictly later validation slice."""
import argparse
import json

from compound_replay import D, Replay, money

# Fixed before replay; no searching on the validation slice.
SCENARIOS = {
    "screenshot": ("0.60", "0.18", "0.12"),
    "smaller_size": ("0.20", "0.18", "0.12"),
    "smaller_size_tighter_exit": ("0.20", "0.12", "0.10"),
}


def one_window(rows, cash, goal, fee_bps, rules):
    fraction, stop, trail = rules
    replay = Replay(cash, goal, fee_bps, fraction=fraction, stop=stop, trail=trail)
    peak, drawdown = replay.cash, D(0)
    missing = 0
    for row in rows:
        replay.step(row)
        equity = replay.report()["marked_equity"]
        if equity is None:
            missing += 1
            continue
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
    report = replay.report()
    proceeds = report["marked_equity"]
    trades = report["trades"]
    return {
        "start": rows[0]["ts"], "end": rows[-1]["ts"],
        "equity_net_pct": None if proceeds is None else 100 * (proceeds / money(cash) - 1),
        "closed": sum(t["action"] == "sell" for t in trades),
        "open_at_end": len(report["open_positions"]),
        "observed_max_drawdown_pct": 100 * drawdown,
        "unpriced_snapshots": missing,
        "goal_reached": report["goal_reached"],
    }


def compare(rows, split, cash, goal, fee_bps, stress_bps):
    ts = [money(row["ts"]) for row in rows]
    if any(b <= a for a, b in zip(ts, ts[1:])):
        raise ValueError("timestamps must strictly increase across the input")
    split = money(split)
    early = [row for row, t in zip(rows, ts) if t < split]
    late = [row for row, t in zip(rows, ts) if t >= split]
    if not early or not late:
        raise ValueError("both chronological windows must contain data")
    fee_bps, stress_bps = map(money, (fee_bps, stress_bps))
    if stress_bps < fee_bps:
        raise ValueError("stress fee must not be less than the base fee")
    return {
        "mode": "paper_comparison",
        "qualification": "illustrative; report is not an automatic strategy recommendation",
        "scenarios": {
            name: {
                "fraction": rules[0], "stop": rules[1], "trail": rules[2],
                "earlier": one_window(early, cash, goal, fee_bps, rules),
                "later": one_window(late, cash, goal, fee_bps, rules),
                "later_cost_stress": one_window(late, cash, goal, stress_bps, rules),
            } for name, rules in SCENARIOS.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots")
    parser.add_argument("--split-ts", required=True, help="first timestamp of later period")
    parser.add_argument("--fee-bps", required=True)
    parser.add_argument("--stress-fee-bps", required=True)
    parser.add_argument("--cash", default="20")
    parser.add_argument("--goal", default="2400")
    args = parser.parse_args()
    try:
        with open(args.snapshots, encoding="utf-8") as file:
            rows = [json.loads(line, parse_float=D) for line in file if line.strip()]
        report = compare(rows, args.split_ts, args.cash, args.goal, args.fee_bps, args.stress_fee_bps)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        parser.exit(2, f"invalid comparison input: {exc}\n")
    print(json.dumps(report, default=str, indent=2))


if __name__ == "__main__":
    main()
