# Core Desk: lessons (read this before changing the bot)

What went right and wrong while running coredesk live on Railway. Add a dated line when something new is learned. Facts only; no keys, no URLs with keys.

## Went wrong, and the fix
- **RPC URL without a scheme** crashed every check (UnsupportedProtocol). `normalize_rpc_url` in `desk/config.py` now accepts a bare Helius key, `api-key=...`, quotes or a missing `https://`.
- **Restarts emptied the waiting list.** Each deploy or variable change restarts the container. New pools never reached 15 minutes of age, so nothing matured. The list is now saved to the volume (`pending.json`) and restored at start.
- **GeckoTerminal 429s on Railway's shared IP.** The old retries waited up to 21 seconds inside the scout pass and stalled every other source. Now a 429 pauses GeckoTerminal for 60 seconds, doubling up to 5 minutes. DexScreener lists (profiles, latest boosts, top boosts) feed the scout meanwhile.
- **"Fout bij controle" (RPC 429) meant a 15-minute ban** on a coin that might have been fine. RPC and RugCheck now retry a 429 twice. A failed check comes back after 30 seconds and still fails closed.
- **Near-misses were dropped.** Coins just short on liquidity or volume, and coins that passed every safety check but got no agent majority, were never looked at again. Now they are rechecked: soft rejects after 5 minutes, no-buys after 90 seconds, for at most 2 hours. Every recheck runs the full guard.
- **The burner wallet was also used by hand** (0.1 SOL Jupiter trades). That muddies the desk balance against the wallet. Use a separate wallet for manual trades.
- **ALPHA and WHALE saw almost no swaps** ($RUMORS: 1 swap counted while it had 39k trades a day). Swaps paid in native SOL (PumpSwap, most bots) were skipped because only wSOL transfers counted. `helius._side` now also reads nativeTransfers and the payer's balance change (2026-12-09).
- **First live trades (2026-12-09 night): BITCAT was bought three times in 20 minutes**, once straight after a stop-loss. There was no re-entry block. Now a coin sold at a loss is left alone for 4 hours, one sold at a profit for 1 hour (`loop.recently_exited`).
- **A live sell came back "Failed"** (price moved past 3% slippage) and only retried a full risk cycle later, while the price kept falling. `executor.sell` now asks a fresh quote at once with up to 15% slippage (`EXIT_RETRY_SLIPPAGE_BPS`).
- **The -6% stop realised -9.3%** on BITCAT: prices come from DexScreener with some lag and the sell fills at whatever is left. Known gap, see SAFETY.md.
- **Empty token accounts kept rent locked** (2026-12-09: 14 accounts, about 0.028 SOL, roughly 6% of the stack). `desk/reclaim.py` now closes empty accounts every 30 minutes in live mode, never one that holds tokens, belongs to an open position or was bought in the last 10 minutes. It shares a lock with live buys.
- **Stops realised far below -6%** (BITCAT -9.3%, Cepsey -19.2%) partly because DexScreener's price lags a falling coin. The risk loop now also asks Jupiter Price API v3 (keyless, so it never eats the swap limit) and acts on the lower of the two prices (2026-12-09).
- **Logged results did not match the wallet** (2026-12-09): DUGE was logged at +13.8% from DexScreener's price while the wallet got 0.0896 SOL back for 0.1 SOL. A live exit now records the SOL that really came back (Jupiter's outputAmountResult, else the wallet's balance change), so the daily loss limit counts real results.
- **The sniper (`FASTCLIMB`, from the other session) ran live overnight on 2026-12-09:** 8 trades, net about -0.06 SOL, with its own -25% stop. Its trades are not in the `EXIT` log lines; read the wallet's transactions to see them.
- **COPY failed its buy check every 1-2 minutes with a bare RuntimeError.** It now logs the RPC's error text, and `_rpc` retries a rate limit that comes back as HTTP 200 with error -32429.
- **Most live losses were stops hit 1-5 minutes after the buy** (2026-12-09: BITCAT 00:12, 04:40; RUMORS 01:02): the bot bought the top of a 5-minute jump. The guard now waits when the price rose 20% or more in 5 minutes (`chasing_pump`, soft, back after 5 minutes; `MAX_CHASE_M5_PCT`). A coin with two losing exits in 24 hours is left alone for 24 hours (BITCAT lost three times).
- **Two Claude sessions push to the same branch.** Always `git fetch` and merge before pushing, run the tests, then pin Railway to the merged commit.

## Went right
- **The filters reject for real reasons.** Checked by hand on 2026-12-08:
  - "LP niet vast" coins such as $Poppy and $QTC had 100% of the pool's LP held by the creator, who can pull it at any time.
  - "Te weinig liquiditeit" coins sat just under the floor ($37.9k and $39.1k against $40k).
- **Fail-closed held.** No buy happened on missing data.

## Settings changed with the user's go-ahead
- 2026-12-08: `MIN_LIQUIDITY_USD` 40000 → 25000 on Railway, after the user asked to "fix it as discussed" (more coins pass; small pools crash more often).
- 2026-12-09: `POSITION_SIZE_PCT` 16 → 20 (0.1 SOL per trade) at the user's request. With 0.509 SOL and 0.02 reserve, four trades fit at once; a fifth buy fails for lack of SOL (fail closed).
- 2026-12-09: after "Zet alle bots aan het werk": HOLD says yes up to 75% of the top-10 cap (was 60%), `WHALE_MIN_SOL` 5 → 3. Guard caps and the core rule (4 yes, 0 no) unchanged.
- 2026-12-09: winners may run, at the user's request. The trailing stop stays 6% under the peak up to a +30% peak, then 10% (never below +20%), and from a +60% peak 15% (never below +40%). BITCAT's first exit at +19.9% would be unchanged; only bigger runners get more room. Stop -6% and the +12% trigger are unchanged.
- 2026-12-09 morning: "Veel dikke winsten niet zo snel eruit". Winners left at +7% to +14% (UEI, RWA, RUMORS, DUGE) because the 6% trail sold on the first normal dip. From a +12% peak the trail is now 10%, and never below +4%. The -6% stop and the +12% trigger are unchanged.
- 2026-12-09: the user wants to choose which wallets COPY copies. The dashboard has a "Wallets die COPY kopieert" list with add and remove (cookie + X-Desk). The edited list lives on the volume (`copy_wallets_user.txt`) and wins over `config/copy_wallets.txt`; at most 30, every one is checked.
- 2026-12-09: the user wants wallets copied "like the videos" (buy right after them, sell when they sell). `copywatch.py` reads every followed wallet's newest transactions every 20 s. A buy (wallet paid SOL, got exactly one coin) queues the coin at once, and COPY votes yes without asking the RPC again. The guard and the core rule (4 yes, 0 no) still decide. A sell (SOL back, at most half the coin left) of a coin the desk holds because that wallet bought it up to 1 h earlier closes the position with `copy_exit` ("same exit"). A transfer brings no SOL back and is ignored. The TikTok videos the user sends are promotional (one shows "SIM"), so their numbers are no benchmark.
- 2026-12-09: wallet check overnight: the biggest win (+104%, "I made it up") and the -26% to -33% losses were all the fastclimb sniper (its own exits). The sniper's net over 7 trades was about -0.03 SOL. The user said to leave it on.
- 2026-12-09: Solana now has version-1 transactions. `getTransaction` with `maxSupportedTransactionVersion: 0` fails with -32015 for them, which was the "COPY: buy check failed: RuntimeError" in the logs and made the wallet watcher skip some wallets. `rpc.py` asks for version 1 everywhere.
- 2026-12-09: a copied coin joined the back of a 1752-coin waiting list, and a coin already waiting never became a "copy" coin. Copied coins now go first. A copied coin outside the window (younger than 15 min, or a market cap outside $60k-$20M) is not bought; the dashboard log says why, and a too-young coin is checked again every 5 minutes. The window itself is unchanged.
- 2026-12-09: real wallet results for the 15 desk trades of the night: 6 wins averaging about +8%, 9 losses averaging about -16%, although the stop is -6%. The screen prices (DexScreener, Jupiter price API) lag a falling coin. Each risk cycle in live mode now asks Jupiter for a real sell quote for the weakest position the screen shows under +3%, and stops when a sale now would return -6% or worse. That is one quote per cycle, because the Jupiter rate is shared with the guard. The token amount is read once per position. If the quote fails, the screen price still applies. The stop level is unchanged.
- 2026-12-09 hourly check: Yenni topped up the same coin 6 times, down to 0.001 SOL, and each top-up queued and logged it again. Copy buys under 0.05 SOL now trigger nothing, and one wallet and coin is logged once per 15 minutes. The sniper lost -41% and -20% on its two trades that hour.
- 2026-12-08: `NTFY_TOPIC` emptied, because the user wants alerts in the Core Desk dashboard, not ntfy. The dashboard shows a large card for every buy or sell, and "Eerste transactie!" for the first.

## How the bots learn
- **What `shadow.py` measures.** It records the price of every rejected or not-bought coin and reads it again about 2 hours later.
- **`learn.py` scores each agent:** how often its yes was followed by a rise, or its no by a fall or a vanished coin. The dashboard shows this under "Wat de agents leren".
- **The scores are information only.** They never change a vote, a filter or the core rule by themselves. Change a threshold only with the user's go-ahead, and only after at least about 20 measured coins for that agent.
