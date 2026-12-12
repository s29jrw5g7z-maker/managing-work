---
name: run-coredesk
description: Run, start, test, screenshot or drive the Core Desk bot (coredesk/) and its phone dashboard in paper mode. Use to launch the bot with demo data or on live coins, click Pauze / Koppelingen / Nachtrapport / Alles verkopen like an iPhone user, or check a dashboard or bot change in the real app.
---

# Run Core Desk

Core Desk is a paper-trading bot with a phone dashboard served by stdlib `http.server`. The agent harness is
`.claude/skills/run-coredesk/smoke.sh`: it starts the bot or dashboard in the background on port 18788, waits
for `/healthz`, then drives the dashboard with Playwright as an iPhone 15 Pro (`drive.cjs`). All paths below are
relative to `coredesk/`. Nothing here ever trades live: the script forces `LIVE_TRADING=false`, an empty
`ANTHROPIC_API_KEY` and an empty `NTFY_TOPIC`, and puts the database and flag files in `/tmp/coredesk-run`.

## Prerequisites

The venv lives at the repo root (`../.venv`). Chromium and Playwright are preinstalled in the cloud container;
`node` picks up `require('playwright')` from anywhere.

```bash
source ../.venv/bin/activate
```

## Run (agent path)

```bash
.claude/skills/run-coredesk/smoke.sh demo   # offline: seeded demo trades, dashboard only, then the phone drive
.claude/skills/run-coredesk/smoke.sh live   # paper bot on live coins via the RPC stand-in, then the phone drive
.claude/skills/run-coredesk/smoke.sh stop   # kill everything it started
```

- Success prints `DRIVE OK -> screenshots in /tmp/coredesk-run/shots`; any failed check exits 1 with `FAIL ...`.
- Screenshots: `1-login`, `2-dashboard` (full page), `3-paused`, `4-koppelingen`, `5-nachtrapport` (.png).
  Look at them; they are the evidence.
- The drive logs in with the form, counts the 8 agent cards, reads the balance, toggles Pauze → Hervat → Pauze,
  and opens both sheets. `FLATTEN=1` before the command also presses "Alles verkopen" and accepts the dialog.
  In `demo` only the dashboard runs, so that just writes `/tmp/coredesk-run/FLATTEN`; in `live` the risk loop
  then sells the open paper positions.
- `demo` takes ~10 s. `live` needs internet (GeckoTerminal, DexScreener, RugCheck, Jupiter, PumpPortal) and
  waits until a coin has gone through the guard (usually 10-60 s). It leaves the paper bot running: call `stop`.
- Logs: `/tmp/coredesk-run/bot.log`, `/tmp/coredesk-run/rpc.log`. DB: `/tmp/coredesk-run/coredesk.db`.

## Direct invocation

One discovery round without buying, against the RPC stand-in (see Gotchas for why):

```bash
mkdir -p /tmp/coredesk-scan && (python .claude/skills/run-coredesk/rpc_standin.py 18899 >/tmp/coredesk-scan/rpc.log 2>&1 &) && sleep 1
DB_PATH=/tmp/coredesk-scan/scan.db SOLANA_RPC_URL=http://127.0.0.1:18899 ANTHROPIC_API_KEY= python main.py scan-once
pkill -f rpc_standin.py
```

Prints one line per coin in the window: `would_buy` with every agent's vote, or `reject <rule>: <detail>`.

Night report of any run's database:

```bash
DB_PATH=/tmp/coredesk-run/coredesk.db python main.py report
```

## Test

```bash
python -m pytest -q tests                 # 70 pass, no network, no keys
python -m py_compile main.py desk/*.py .claude/skills/run-coredesk/*.py
```

## Run (human path)

`python main.py run --dashboard` with a `.env`, then http://127.0.0.1:8788. On Railway see `IPHONE.md`.
Do not use this path here: it reads the real `.env` and the public RPC.

## Gotchas

- **The public Solana RPC answers 429 from this container**, so the guard (fail closed) rejects every coin with
  `holders_unknown` or an RPC error. `rpc_standin.py` serves exactly the RPC methods the guard and agents use,
  built from live RugCheck data. Its numbers are a stand-in, not chain truth: a paper buy in `live` mode proves
  the pipeline, not the coin.
- `seed_demo.py` refuses unless `DB_PATH` is a **new** file under `/tmp/` or `/var/tmp/`, so it can never write
  into a real database. `smoke.sh demo` wipes `/tmp/coredesk-run` first for that reason.
- `drive.cjs` needs `NODE_PATH` and `PLAYWRIGHT_BROWSERS_PATH` from the session environment. In a stripped
  shell (`env -i`) node says `Cannot find module 'playwright'` and then `Executable doesn't exist at
  /root/.cache/ms-playwright/...`; `smoke.sh` now falls back to `/usr/local/lib/node_modules_global` and
  `/opt/pw-browsers`. Never run `npx playwright install`.
- The driver must be CommonJS (`drive.cjs`): as `.mjs`, `require('playwright')` throws
  `require is not defined in ES module scope`, and an ESM `import` does not find the global Playwright.
- The full-page screenshot shows the fixed bottom dock (Koppelingen / Nachtrapport) painted over the second row
  of agent cards. That is the screenshot, not a layout bug: on the phone the dock stays at the bottom.
- The dashboard refuses to bind to `0.0.0.0` without a `DASHBOARD_TOKEN` of at least 16 characters `[A-Za-z0-9_-]`
  and exits with a Dutch message; the script uses `127.0.0.1` and `smoke-token-0123456789`.
- Every API needs the `desk_key` cookie **and** the `X-Desk: 1` header for POSTs (`/api/pause`, `/api/flatten`).
  A `curl -X POST` with only the cookie gets 401; with the header too it returns e.g. `{"paused": false}`.
- Before the drive logs in, the browser console shows 401s from the state poll. Expected.
- Pausing during `live` blocks buys immediately: the feed shows `Koop $X geblokkeerd: gepauzeerd vanaf het
  dashboard`. Pause flag and FLATTEN flag live in `/tmp/coredesk-run/` (`PAUSE_FLAG_PATH`, `FLATTEN_FLAG_PATH`),
  never in `data/`.
- In the "8 agents → core" network the coin shown is the last one the agents **voted** on, which can differ from
  the "Nu bezig" coin that is still in the guard.

## Troubleshooting

- `dashboard did not come up; log:` → read the tail it prints. Port 18788 in use: `smoke.sh stop`, or run with
  `PORT=18790 .claude/skills/run-coredesk/smoke.sh demo`.
- `run this from coredesk/` → the script checks for `main.py` and `desk/` in the current directory.
- `live` hangs at "waiting for the first coin" for 3 min → no coin in the window (15 min-72 h, $60k-$20M) or a
  source is down; check `bot.log`. The drive still runs afterwards.
