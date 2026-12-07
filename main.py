"""Entry point for the grokbot Solana memecoin desk.

Usage:
    python main.py run              # start the full loop (paper mode unless LIVE_TRADING=true)
    python main.py scan-once        # run one Scout+Filter+Analyst+Bear pass and exit (no orders)
    python main.py flatten          # ask the running bot to close every open position now
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from grokbot import db, orchestrator
from grokbot.config import CONFIG


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


async def scan_once() -> None:
    db.init_db()
    from grokbot.agents import scout

    candidates = await scout.poll_once()
    print(f"found {len(candidates)} in-window candidates this pass")
    for c in candidates:
        print(f"  {c.symbol:10s} {c.mint} mcap={c.market_cap_usd} liq={c.liquidity_usd} "
              f"age_h={((c.age_seconds or 0) / 3600):.1f}")


def flatten() -> None:
    Path(CONFIG.flatten_flag_path).parent.mkdir(parents=True, exist_ok=True)
    Path(CONFIG.flatten_flag_path).touch()
    print(f"wrote flatten flag to {CONFIG.flatten_flag_path}; the running bot's risk loop "
          f"will close all open positions and clear this flag within one risk_poll_seconds cycle.")


def main() -> None:
    setup_logging()
    parser = argparse.ArgumentParser(description="grokbot: Solana memecoin trading desk")
    parser.add_argument("command", choices=["run", "scan-once", "flatten"])
    args = parser.parse_args()

    if args.command == "run":
        print(f"live_trading={CONFIG.live_trading} stack_size_sol={CONFIG.stack_size_sol} "
              f"position_size_pct={CONFIG.position_size_pct}")
        if CONFIG.live_trading:
            missing = CONFIG.require_live_prerequisites()
            if missing:
                raise SystemExit(f"LIVE_TRADING=true but missing: {missing}")
            confirm = input(
                "LIVE_TRADING is enabled -- this will sign and send real transactions with real "
                "funds. Type 'yes' to continue: "
            )
            if confirm.strip().lower() != "yes":
                raise SystemExit("aborted")
        asyncio.run(orchestrator.run_forever())
    elif args.command == "scan-once":
        asyncio.run(scan_once())
    elif args.command == "flatten":
        flatten()


if __name__ == "__main__":
    main()
