"""Offline replay of the visible compounder rules. No network, signer or orders."""
import argparse
from dataclasses import dataclass
from decimal import Decimal
import json
import sys

D = Decimal
FRACTION = D("0.60")
STOP = D("0.18")
TRAIL = D("0.12")
MAX_OPEN = 2


def money(value):
    value = D(str(value))
    if not value.is_finite() or value < 0:
        raise ValueError("amounts must be finite and nonnegative")
    return value


@dataclass
class Position:
    units: Decimal
    entry: Decimal
    peak: Decimal
    quote: Decimal | None = None


class Replay:
    def __init__(self, cash, goal, fee_bps, *, fraction=FRACTION, stop=STOP, trail=TRAIL):
        self.cash, self.goal = money(cash), money(goal)
        self.fee = money(fee_bps) / 10000
        if not (0 < self.cash < self.goal and self.fee < 1):
            raise ValueError("require 0 < cash < goal and fee_bps < 10000")
        self.fraction, self.stop, self.trail = map(money, (fraction, stop, trail))
        if not (0 < self.fraction <= 1 and 0 < self.stop < 1 and 0 < self.trail < 1):
            raise ValueError("invalid risk parameters")
        self.positions = {}
        self.last_ts = None
        self.stopped = False
        self.trades = []

    def step(self, row):
        # A step is one timestamped snapshot. Quotes expire at every step.
        ts = money(row["ts"])
        if self.last_ts is not None and ts <= self.last_ts:
            raise ValueError("snapshot timestamps must increase strictly")
        self.last_ts = ts
        if self.stopped:
            return

        quotes = {mint: money(price) for mint, price in row.get("sell", {}).items()}
        dev_alerts = set(row.get("dev_alerts", []))
        for mint, pos in self.positions.items():
            pos.quote = quotes.get(mint)

        # No optimistic marks: goal requires an exit quote for every open position.
        if self.positions and all(p.quote is not None for p in self.positions.values()):
            liquidatable = self.cash + sum(
                p.units * p.quote * (1 - self.fee) for p in self.positions.values()
            )
            if liquidatable >= self.goal:
                for mint in list(self.positions):
                    self._sell(mint, ts, "goal")
                self.stopped = True
                return

        for mint, pos in list(self.positions.items()):
            if pos.quote is None:
                continue
            pos.peak = max(pos.peak, pos.quote)
            if mint in dev_alerts:
                self._sell(mint, ts, "dev_alert")
            elif pos.quote <= pos.entry * (1 - self.stop):
                self._sell(mint, ts, "stop")
            elif pos.peak > pos.entry and pos.quote <= pos.peak * (1 - self.trail):
                self._sell(mint, ts, "trail")

        # Input order breaks simultaneous signal ties; never use future snapshots.
        for signal in row.get("signals", []):
            mint = signal["mint"]
            if len(self.positions) >= MAX_OPEN:
                break
            if (signal.get("guard_ok") is not True or signal.get("dev_ok") is not True
                    or mint in dev_alerts or mint in self.positions or self.cash <= 0):
                continue
            if any(t["mint"] == mint and t["ts"] == ts for t in self.trades):
                continue  # no instant re-entry after an exit
            price = money(signal["buy_price"])
            if not price or mint not in quotes or not quotes[mint]:
                continue  # do not enter without an observed exit quote
            spend = self.cash * self.fraction
            units = spend * (1 - self.fee) / price
            self.cash -= spend
            self.positions[mint] = Position(units, price, price, quotes[mint])
            self.trades.append(dict(ts=ts, mint=mint, action="buy", cash_spent=spend))

    def _sell(self, mint, ts, reason):
        pos = self.positions.pop(mint)
        proceeds = pos.units * pos.quote * (1 - self.fee)
        self.cash += proceeds
        self.trades.append(dict(ts=ts, mint=mint, action="sell", reason=reason,
                                cash_received=proceeds))

    def report(self):
        equity = self.cash
        if any(p.quote is None for p in self.positions.values()):
            equity = None
        else:
            equity += sum(p.units * p.quote * (1 - self.fee)
                          for p in self.positions.values())
        return dict(mode="paper_replay", cash=self.cash,
                    marked_equity=equity, open_positions=list(self.positions),
                    goal_reached=self.stopped, trades=self.trades)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", help="NDJSON file with timestamped quote snapshots")
    parser.add_argument("--cash", default="20")
    parser.add_argument("--goal", default="2400")
    parser.add_argument("--fee-bps", required=True, help="assumption per simulated fill")
    args = parser.parse_args()
    try:
        replay = Replay(args.cash, args.goal, args.fee_bps)
        with open(args.snapshots, encoding="utf-8") as file:
            for line in file:
                if line.strip():
                    replay.step(json.loads(line, parse_float=Decimal))
    except (OSError, ValueError, KeyError, ArithmeticError, TypeError) as exc:
        parser.exit(2, f"invalid replay input: {exc}\n")
    json.dump(replay.report(), sys.stdout, default=str, indent=2)
    print()


if __name__ == "__main__":
    main()
