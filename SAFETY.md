# SAFETY.md: grokbot runbook

Paper mode is the default. Nothing here is financial advice. The research brief this project started from found that automated pump.fun trading has negative expected value for retail bots (a word-for-word rebuild lost 23.8% on paper). Treat live trading as a small, capped experiment.

## 1. Order of operations

1. `python main.py scan-once` (no orders) until discovery and filters look sane.
2. `python main.py run` in paper mode (`LIVE_TRADING=false`). Collect at least 50-100 simulated trades.
3. Run `python main.py report`. It shows the paper result after estimated costs (token-account rent, transaction fees, slippage per side; see `PAPER_*` in `.env.example`) and says whether the bar is met: at least 50 closed paper trades, positive after costs. Only continue if it is. The raw data is in `data/grokbot.db` (tables: scans, decisions, debates, orders, positions, exits).
4. Go live only with a paid RPC, a Jupiter API key and a burner wallet (section 4).

## 2. Manual anti-rug checklist (do this by hand before trusting any coin)

These are heuristics you check yourself in the chat or on a token page. The bot does not enforce them unless noted.

1. **Bundled wallets.** If the developer holds more than 15-20% of supply spread over several hidden wallets, stay away. Bot coverage: partial. `max_single_holder_pct`, `max_top10_holder_pct`, `max_dev_holder_pct` and the creator-split heuristic catch many cases, but linked-wallet clustering is not implemented.
2. **Bonding curve progress.** Prefer coins roughly 10-40% along the curve. Coins stuck near 1% tend to die; coins around 30-40% are likelier to migrate to Raydium/PumpSwap. Bot coverage: none, because the Scout targets already-graduated tokens (30m-72h, $300k-$20M market cap). This item only applies if you trade pre-migration coins by hand.
3. **Telegram / live stream.** A developer who paid the ~0.5 SOL launch fee and immediately has a working Telegram link or live stream open rarely does a one-minute rug. Bot coverage: none. Treat this as a weak signal only: it is easy to fake and rugs can happen hours or days later. It must never override a failed kill rule.

None of these three rules is verified by data in the research brief. Use them to say no, never as a reason to say yes.

## 3. What the bot enforces (fails closed)

Any API error, 429 or missing field means reject.

- Mint authority and freeze authority revoked (RPC ground truth)
- Token program is SPL Token or Token-2022, and Token-2022 coins carry only metadata/group extensions (a transfer fee, transfer hook, permanent delegate, pausable or any other extension means reject)
- Liquidity floor, 24h volume floor, 24h trade-count floor
- Market cap / liquidity ratio cap
- Largest single holder cap, top-10 cap (every pool and its vaults excluded by owner), creator-split heuristic
- RugCheck full report: `rugged` flag, LP of the traded pool at least 50% locked (pool missing from the report means reject)
- Creator known, not on the deployer denylist (`config/deployer_denylist.txt`, add rug deployers yourself), and holding at most `MAX_DEV_HOLDER_PCT` (3%) of supply (RPC balance)
- Sell check: a Jupiter quote to buy the position size and sell it back must exist, and the round trip may lose at most twice `MAX_PRICE_IMPACT_PCT`; paper trades use that measured cost when it is above the estimate
- Bear veto: any unrebutted objection blocks the trade, decided by Python, not the LLM
- Kill switches: max open positions, max trades per hour, daily loss limit
- No second buy of a token that is already open; a token the filter checked is skipped for `REJECT_COOLDOWN_SECONDS` (15 minutes) to save RPC credits
- Risk: -6% stop, trailing stop 6% below the peak after +12%

Known gap: the paper costs are estimates, and the daily loss limit still counts results before costs. Small stacks suffer most: at 8% of 20 euro, the token-account rent alone (about 0.002 SOL per new token, not refunded because the bot does not close token accounts) can be 10-20% of a position.

Known gap: a stop fills at whatever price is left. One coin in the brief's rebuild fell 99.99% inside a minute, so a -6% stop can realise far more than -6%.

## 4. Going live checklist

- Burner wallet only. Fund it with only what you can lose. Never your main Phantom seed.
- Export the burner key and set it as `SOLANA_PRIVATE_KEY` in your shell or `.env` (chmod 600, gitignored). Never paste it into chat, commits or logs.
- Phantom cannot sign unattended; the bot signs locally with that keypair.
- Paid RPC (the public one returned 429 in testing and would drop sells).
- `JUPITER_API_KEY` set. `SLIPPAGE_BPS` and `MAX_PRICE_IMPACT_PCT` reviewed.
- `STACK_SIZE_SOL` set to a small amount. Position size is `POSITION_SIZE_PCT` of it.
- Start with `LIVE_TRADING=true python main.py run` and type `yes` at the prompt.

## 5. Kill switch

`python main.py flatten` writes `data/FLATTEN`. The running bot's risk loop sells every open position within one `RISK_POLL_SECONDS` cycle and clears the flag. To stop everything, also stop the process.

## 6. Connectors and accounts still needed

| What | Needed for | Status |
|---|---|---|
| GitHub (Claude GitHub App on `s29jrw5g7z-maker/managing-work`) | pushing the branch | working again |
| Anthropic API key (`ANTHROPIC_API_KEY`) | Claude Analyst and Bear (heuristic fallback without it) | not set |
| Paid Solana RPC, e.g. Helius (`SOLANA_RPC_URL`) | reliable filter checks and live sells | not set; public RPC rate-limits |
| Jupiter API key (`JUPITER_API_KEY`) | live execution via Swap API v2 | not set |
| Burner wallet key (`SOLANA_PRIVATE_KEY`) | live signing only | not set; never in chat |
| Remote Control on your laptop (Claude desktop app) | letting a session use your machine | not connected |
| Always-on host (VPS) | true 24/7 running; a Claude session container is reclaimed when idle | not set up |
| Telegram/Discord alerts | trade and kill-switch notifications | not built |
| PumpPortal key, RugCheck key | per-token trade streams, bulk lookups | optional |

Phantom is not a connector the bot can use; it is only where you create or hold the wallet.
