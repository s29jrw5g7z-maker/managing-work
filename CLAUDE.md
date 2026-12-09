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
- Paper mode is the default. `LIVE_TRADING=true` only after the user explicitly says "go live". The user dropped the 50-100 paper-trade bar on 2026-12-08 ("Schrap de 50-tradesregel, ik wil nu live"); the report still shows the paper result, as information only. On 2026-12-08 the user asked Claude to switch live mode on ("Neee jij"): Claude may set `LIVE_TRADING`, `STACK_SIZE_SOL` (the amount the user names) and the start command through the Railway connector, only after the user has entered the secrets. Keys (`SOLANA_PRIVATE_KEY`, Helius, Jupiter) are entered by the user in Railway only, never through Claude or chat.
- Position size 8% of `STACK_SIZE_SOL`, except coredesk on Railway: on 2026-12-08 the user asked for 0.08 SOL per trade ("Meer elke trade 0,08 sol"), later that night for 0.1 SOL ("Verhoog de inzet van elke trade", chose 0,1 SOL), so there `POSITION_SIZE_PCT=20` with `STACK_SIZE_SOL=0.5`. On 2026-12-09 the user deposited 0.2 SOL and agreed to `STACK_SIZE_SOL=0.7` ("Ja graag"), so a trade is 0.14 SOL and the total-loss limit is 50% of 0.7. The sniper (FASTCLIMB) uses a fixed 0.10 SOL per snipe (`FC_SIZE_SOL`; user agreed "Ja doe maar" on 2026-12-09). Since 2026-12-09 it also buys mayhem launches ("gloednieuwe coins", user chose "Ja, eerst testen"; `FC_MAYHEM`), after a mainnet simulation of buy and sell passed; cashback launches stay rejected. Stop at -6%. Trailing stop 6% below the peak once a position is +12%. In coredesk, on 2026-12-09 the user asked to let winners run ("sommige trades laten doorlopen voor meer winst"): the trail widens to 10% from a +30% peak (keeping at least +20%) and to 15% from a +60% peak (keeping at least +40%); the next morning ("Veel dikke winsten niet zo snel eruit") the trail from a +12% peak became 10% as well (keeping at least +4%); see `TRAIL_TIERS` in `coredesk/desk/risk.py`. On 2026-12-09 the user asked to copy how the sniper's +104% was made ("Gebruik deze winst hoe je dat hebt gedaan"): at +30% coredesk sells half the position and the other half keeps the trail (`TP1_PCT` in `risk.py`). At 08:55 that day the user asked to exit only around +150% ("stap pas uit bij 150 procent winst ... niet met 2 euro winst"): coredesk now sells half at +150%, the trail arms only from a +100% peak (25% trail, floor +50%; from +150% 20% trail, floor +100%), and below that only the -6% stop sells (`TP1_PCT`, `ARM_PCT`, `TRAIL_TIERS` in `coredesk/desk/risk.py`). At 09:05 the user asked for "meer groen minder rood" and chose "Helft +30%, rest laat lopen": half is sold at +30%, the other half's stop moves to the entry price (`break_even`) and it keeps the +100%/+150% trail (`TP1_PCT`, `BREAK_EVEN_PCT`).
- Entry rules in coredesk (2026-12-09, after the user asked for "nieuwe filters, liquiditeitseisen, kostenlimieten" and chose to build them before going live): no buy after +100% in 1 hour or more than 40% above the 1-hour low, buy+sell cost at most 3% measured twice 20 s apart, no rebuy within 6 hours of an exit nor above the last entry, liquidity at least $60k (`desk/guard.py`). The user wants one push message when the burner wallet is worth $500 (`WALLET_GOAL_USD`), then the bot keeps running.
- Copy-mirror in coredesk (2026-12-09, user: "Ook gloednieuwe coins en alles wat die wallets ook doen + je eigen", chose "Direct na, kleine inzet"): a followed wallet's fresh buy is copied at a fixed 0.05 SOL, from 15:15 that day 0.08 SOL at the user's request ("0,08 per trade of 0.10") (`COPY_MIRROR_SOL`) with only the basic check (authorities revoked, sellable with at most 10% round trip, a price for the stop) and the kill switches; the vote, the $60k floor and the age window do not apply to it (`coredesk/desk/copytrade.py`).
- Kill switches: max 5 open positions, max 6 buys per hour, daily loss limit -20%. In coredesk, on 2026-12-09 the user asked to switch the bot off at half the stake lost ("bij helft van inzet de bot uitzetten"): `TOTAL_LOSS_LIMIT_PCT=50` of `STACK_SIZE_SOL` over all closed trades pauses the desk and sells everything (`total_loss_hit` in `coredesk/desk/loop.py`; also gates the sniper). On 2026-12-09 at 11:40 NL, with the -20% daily limit hit, the user asked to keep trading live until 15:00 ("Handel gwn tot 15:00 verder op live"): `DAILY_LOSS_LIMIT_PCT=30` on Railway. At 14:40 NL the user said "Hou 24/7 aan", so the daily limit stayed (no revert at 15:00). Later that afternoon the user asked for -80% ("Daglimiet moet -80% worden niet -30%"): `DAILY_LOSS_LIMIT_PCT=80` (0.56 SOL of 0.7); the total-loss limit (50%, 0.35 SOL) still stops the bot first. Do not raise either without the user's own words.
- Filters fail closed: any API error, 429 or missing field means reject. Keep every kill rule in `grokbot/agents/filter.py`, including the 24h volume, 24h trade count and single-holder checks.
- The Bear veto is decided by Python in `grokbot/agents/bear.py`, never by the LLM's own say-so.
- Do not apply rules from other sessions or dashboards (for example the night-dashboard artifact) unless the user asks.

## coredesk/ (second, separate bot)
- `coredesk/` is a clean 8-agent bot (FEED, RANK, SURGE, ALPHA, COPY, HOLD, WHALE, DEV -> core -> execute) built from the user's videos. It shares no code or database with `grokbot/`; keep it that way. Run its commands from `coredesk/`; tests: `python -m pytest -q tests`.
- The fixed rules above apply to it as well. Its core decides in Python (0 no-votes and at least MIN_AGREE yes-votes); Claude may only veto, and a Claude failure while a key is set means no buy.
- Hosting is Railway from the user's iPhone (`coredesk/IPHONE.md`, `coredesk/Dockerfile`). The dashboard needs `DASHBOARD_TOKEN` off-localhost; pause and flatten are dashboard buttons (`/api/pause`, `/api/flatten`, cookie + `X-Desk` header).
- Read `coredesk/LESSONS.md` before changing coredesk, and add a dated line to it when something new is learned.
- RPC error messages must never include the RPC URL (a Helius URL carries the API key); see `RPCError` in `coredesk/desk/rpc.py` and `HeliusError` in `coredesk/desk/helius.py` (WHALE and ALPHA, Parsed Events).

## Secrets
- Never read, print, log or commit `.env`, `SOLANA_PRIVATE_KEY` or any API key. Never ask the user to paste a key into chat.
- Signing happens only in `grokbot/wallet.py` with a local burner keypair. Phantom and Ledger cannot sign unattended; do not route trades through them.
- Never install or run third-party trading bots or packages from raw GitHub URLs (see the SlowMist warning in SAFETY.md).

## Conventions
- Default branch for this work: `claude/grok-bot-solana-memecoin-fz8fah`, PR #25. The repo itself is an unrelated GitHub Issues lab; keep bot files out of the lab's own files.
- The dashboard inserts token names as text only (`textContent`), never as HTML, because names come from untrusted on-chain data.
- Talk to the user in Dutch.
