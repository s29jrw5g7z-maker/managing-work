# grokbot: Solana memecoin desk

Python bot in `grokbot/`, entry point `main.py`. Runbook and go-live checklist: @SAFETY.md

## Commands
- Setup: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt && cp .env.example .env`
- Discovery only, no orders: `python main.py scan-once`
- Bot plus dashboard (http://127.0.0.1:8787): `python main.py run --dashboard`
- Close every position: `python main.py flatten`
- Paper result after estimated costs and the go-live bar: `python main.py report`
- Tests (no network, no keys): `pip install -r requirements-dev.txt && python -m pytest -q tests`
- Before committing: run the tests and `python -m py_compile main.py grokbot/*.py grokbot/agents/*.py grokbot/sources/*.py`

## Fixed rules (agreed with the user; do not change unless the user asks in their own words)
- Paper mode is the default. Never set `LIVE_TRADING=true` until the user explicitly says "go live", and only after 50-100 paper trades that are positive after fees.
- Position size 8% of `STACK_SIZE_SOL`. Stop at -6%. Trailing stop 6% below the peak once a position is +12%.
- Kill switches: max 5 open positions, max 6 buys per hour, daily loss limit -20%.
- Filters fail closed: any API error, 429 or missing field means reject. Keep every kill rule in `grokbot/agents/filter.py`, including the 24h volume, 24h trade count and single-holder checks.
- The Bear veto is decided by Python in `grokbot/agents/bear.py`, never by the LLM's own say-so.
- Do not apply rules from other sessions or dashboards (for example the night-dashboard artifact) unless the user asks.

## Secrets
- Never read, print, log or commit `.env`, `SOLANA_PRIVATE_KEY` or any API key. Never ask the user to paste a key into chat.
- Signing happens only in `grokbot/wallet.py` with a local burner keypair. Phantom and Ledger cannot sign unattended; do not route trades through them.
- Never install or run third-party trading bots or packages from raw GitHub URLs (see the SlowMist warning in SAFETY.md).

## Conventions
- Default branch for this work: `claude/grok-bot-solana-memecoin-fz8fah`, PR #25. The repo itself is an unrelated GitHub Issues lab; keep bot files out of the lab's own files.
- The dashboard inserts token names as text only (`textContent`), never as HTML, because names come from untrusted on-chain data.
- Talk to the user in Dutch.
