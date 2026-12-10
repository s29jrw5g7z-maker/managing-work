"""Core Desk: a clean 8-agent Solana memecoin desk. Paper mode by default.

    python main.py scan-once        # one pass through guard, agents and core, no orders
    python main.py run --dashboard  # the bot plus the dashboard (http://127.0.0.1:8788)
    python main.py dashboard        # dashboard only
    python main.py flatten          # the running bot sells every open position
    python main.py report           # night report after estimated costs + go-live bar
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from desk import db
from desk.config import CONFIG


async def scan_once() -> None:
    from desk import loop, scout

    db.init_db()
    found = await scout.poll_once()
    print(f"{len(found)} coins in het venster (leeftijd en market cap)")
    for c in found:
        r = await loop.evaluate(c, dry_run=True)
        line = f"  ${c.symbol:<10} {r['outcome']:<10} {r.get('why') or ''}"
        if r.get("votes"):
            line += "  " + " ".join(f"{v['agent']}={v['vote']}" for v in r["votes"])
        print(line)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx logs every request URL at INFO; a Helius URL carries the API key, so keep those out of the logs.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # Tracing: a no-op unless Railway has injected the OTLP variables. Set up
    # before any httpx client or sqlite connection so their spans are captured.
    from desk import tracing
    tracing.setup()
    p = argparse.ArgumentParser(description="Core Desk")
    p.add_argument("command", choices=["run", "scan-once", "flatten", "dashboard", "report"])
    p.add_argument("--dashboard", action="store_true", help="with run: also serve the dashboard")
    p.add_argument("--yes", action="store_true", help="with run: skip the live confirmation (hosts without keyboard)")
    a = p.parse_args()

    if a.command == "run":
        print(f"live_trading={CONFIG.live_trading} stack={CONFIG.stack_size_sol} SOL "
              f"positie={CONFIG.position_size_pct}%")
        if CONFIG.live_trading:
            missing = CONFIG.require_live_prerequisites()
            if missing:
                raise SystemExit(f"LIVE_TRADING=true maar dit ontbreekt: {missing}")
            if not a.yes:
                try:
                    answer = input("LIVE: echte transacties met echt geld. Typ 'yes': ")
                except EOFError:  # no keyboard (Railway): live needs an explicit --yes in the start command
                    raise SystemExit("LIVE_TRADING=true zonder toetsenbord: zet --yes in het startcommando "
                                     "als je echt live wilt. Gestopt.") from None
                if answer.strip().lower() != "yes":
                    raise SystemExit("gestopt")
            from desk import rpc, wallet
            from desk.guard import LAMPORTS_PER_SOL, position_size_lamports
            pub = wallet.public_key()
            try:
                bal = asyncio.run(rpc.get_sol_balance(pub)) / LAMPORTS_PER_SOL
            except Exception as exc:  # noqa: BLE001  no balance, no live start
                # The message (e.g. "RPC getBalance: HTTP 401") never carries the
                # URL -- RPCError strips it -- so it is safe to surface here.
                raise SystemExit(f"LIVE: saldo van de burner niet op te halen ({exc}). Gestopt.") from None
            need = position_size_lamports() / LAMPORTS_PER_SOL + CONFIG.live_sol_reserve
            print(f"LIVE: burner {pub} heeft {bal:.4f} SOL; per trade {need - CONFIG.live_sol_reserve:.4f} SOL "
                  f"+ {CONFIG.live_sol_reserve} SOL reserve")
            # Open positions need the bot running to be stopped out, so a wallet that can pay the
            # sell fees starts; each buy checks its own size + reserve again (executor.buy).
            if bal < CONFIG.live_sol_reserve:
                raise SystemExit(f"LIVE: te weinig SOL op {pub} ({bal:.4f}, nodig minstens "
                                 f"{CONFIG.live_sol_reserve} voor de fees). Gestopt.")
            if CONFIG.compounder_pct > 0:
                from desk.executor import compounder_size
                desk_buy = compounder_size(int((bal - CONFIG.live_sol_reserve) * LAMPORTS_PER_SOL)) / LAMPORTS_PER_SOL
                print(f"LIVE: desk koopt {CONFIG.compounder_pct:g}% van de vrije SOL: nu {desk_buy:.4f} SOL per koop"
                      + ("" if desk_buy else " (te weinig vrij)") + "; kopie en sniper gebruiken hun eigen vaste inzet.")
            elif bal < need:
                print(f"LIVE: {bal:.4f} SOL is minder dan een trade ({need:.4f}); de bot bewaakt de open "
                      f"posities en koopt pas weer als er genoeg SOL vrij is.")
        if a.dashboard:
            import threading

            from desk import dashboard

            if dashboard.bind_problem():
                raise SystemExit(dashboard.bind_problem())
            threading.Thread(target=dashboard.serve, daemon=True).start()
        from desk import loop

        asyncio.run(loop.run_forever())
    elif a.command == "dashboard":
        from desk import dashboard

        dashboard.serve()
    elif a.command == "scan-once":
        asyncio.run(scan_once())
    elif a.command == "flatten":
        Path(CONFIG.flatten_flag_path).parent.mkdir(parents=True, exist_ok=True)
        Path(CONFIG.flatten_flag_path).touch()
        print("Flatten-vlag gezet; de draaiende bot verkoopt alles binnen een risk-cyclus.")
    elif a.command == "report":
        from desk import report

        print(report.format_text(report.build("live" if CONFIG.live_trading else "paper")))


if __name__ == "__main__":
    main()
