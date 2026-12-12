# coredesk: alles in één bestand

Stand van 10 december 2026, 07:00 NL. Dit bestand vat alles van 8, 9 en 10 december samen: wat de bot is, waar hij draait, elke instelling, elk besluit van de eigenaar, wat er geleerd is en hoe je hem start. De code zelf staat in deze map (`coredesk/`). Er staan hier geen sleutels in en er komen er ook nooit in.

## 1. Wat het is

- Een Solana-memecoinbot die **live** handelt met een burner-wallet: `FVUyou5S4BBPRRK1f4TUUGgE2BKg3YHncFUXGDGgHnau`.
- Acht agents stemmen in Python: FEED, RANK, SURGE, ALPHA, COPY, HOLD, WHALE en DEV. Een koop gaat alleen door bij 0 nee-stemmen en minstens `MIN_AGREE` ja-stemmen. Claude mag alleen vetoën; faalt Claude terwijl er een sleutel staat, dan wordt er niet gekocht.
- Daarnaast:
  - een sniper (FASTCLIMB) voor gloednieuwe pump.fun-launches;
  - copy-mirror: kopieert de aankopen van 18 gevolgde wallets.
- Het enige dashboard: https://coredesk-production.up.railway.app/ (status, pauze, alles verkopen).

## 2. Waar het draait

| Wat | Waar |
|---|---|
| Hosting | Railway, project `2e124c6f-…`, service `coredesk`, met een volume voor de database |
| Deploy-branch | `claude/coredesk-dashboard` in `s29jrw5g7z-maker/managing-work` (publiek) |
| Privé-kopie | `s29jrw5g7z-maker/grok-memecoin-copybot` (privé), map `coredesk/` |
| Start | `Dockerfile` → `python main.py run --dashboard` |
| 8 agents als Claude Managed Agents | `coredesk/claude-agents/` (adviseurs, handelen niet) |

Een push alleen zet niets live. Railway moet de nieuwe commit deployen (via de Railway-connector of het Railway-dashboard).

## 3. Sleutels: alleen in Railway, nooit hier

Deze zet de eigenaar zelf in Railway → service → Variables. Nooit in GitHub, nooit in een chat.

| Variabele | Wat erin |
|---|---|
| `SOLANA_RPC_URL` | de volledige Helius-link (`https://mainnet.helius-rpc.com/?api-key=…`) |
| `HELIUS_API_KEY` | alleen het sleutelgedeelte van diezelfde Helius-link (voor ALPHA en WHALE) |
| `JUPITER_API_KEY` | Jupiter-sleutel (kopen en verkopen) |
| `SOLANA_PRIVATE_KEY` | privésleutel van de burner-wallet |
| `DASHBOARD_TOKEN` | wachtwoord van het dashboard |
| `ANTHROPIC_API_KEY` | optioneel: Claude-veto |

Railway herstart de bot vanzelf na een wijziging. De Helius-link bevat de sleutel, dus foutmeldingen tonen nooit de RPC-URL (`RPCError` in `desk/rpc.py`, `HeliusError` in `desk/helius.py`).

## 4. Live-instellingen (Railway, geen geheimen)

| Instelling | Waarde | Sinds / waarom |
|---|---|---|
| `LIVE_TRADING` | true | 8 dec, "Neee jij" |
| `STACK_SIZE_SOL` | 0.7 | 9 dec, storting 0,2 SOL, "Ja graag" |
| `POSITION_SIZE_PCT` | 20 | 0,14 SOL per trade |
| `COMPOUNDER_PCT` | 60 | 9 dec 23:40, "Precies als de video": 60% van de vrije SOL per trade |
| `RISK_PROFILE` | video | stop −18%, trailing 12% vanaf +12% piek, geen halve verkoop |
| `STOP_LOSS_PCT` | −18 | idem |
| `TRAILING_TRIGGER_PCT` / `TRAILING_STOP_PCT` | 12 / 12 | idem |
| `MAX_OPEN_POSITIONS` | 2 | idem |
| `GOAL_STOP_SOL` | 0.56 | verdubbeldoel: alles verkopen en pauzeren |
| `FLOOR_STOP_SOL` | 0.11 | 10 dec 01:50, "Helft van balans is gelijk stoppen" |
| `TOTAL_LOSS_LIMIT_PCT` | 0 | 9 dec 23:08, "Geen rem" |
| `DAILY_LOSS_LIMIT_PCT` | 80 | 9 dec, "Daglimiet moet -80% worden" |
| `FASTCLIMB` | true | 10 dec 01:45, "Sniper wel aan" |
| `FC_SIZE_SOL` | 0.14 | minimaal ~$8 per positie |
| `FC_VOLUME_MIN_BUYERS` | 8 | altijd 8 kopers nodig |
| `FC_LOSS_STREAK` / `FC_LOSS_PAUSE_SECONDS` | 3 / 3600 | 1 uur pauze na 3 verliezen op rij |
| `FC_MAYHEM` | false | 10 dec verliesonderzoek: 4 van 4 mayhem-snipes verloren |
| `FC_MAX_SOL` | 6 | 10 dec: launches met >6 SOL in de curve: 2 van 18 groen |
| `COPY_MIRROR_SOL` | 0.14 | 9 dec 16:15, "minimaal 8 usd" |
| `COPY_MIN_*` | $100k vol 1u, $10k 5m | 9 dec 16:10, "veel volume" |
| `COPY_MIN_LIQUIDITY_USD` | 60000 | 10 dec verliesonderzoek |
| `COPY_MAX_ROUND_TRIP_PCT` | 3 | 10 dec verliesonderzoek |

Een trade heeft 0,14 SOL plus 0,02 SOL reserve nodig, dus **0,16 SOL**.

## 5. Vaste regels

Wijzig deze alleen op de eigen woorden van de eigenaar:

- Filters falen dicht: een API-fout, 429 of ontbrekend veld betekent niet kopen.
- Mint- en freeze-autoriteit moeten weg zijn. RugCheck en LP-lock moeten kloppen. De coin moet verkoopbaar zijn (Jupiter heen en terug).
- Instap: niet na +100% in 1 uur, niet meer dan 40% boven het 1-uurs-laag, kosten maximaal 3% (twee keer gemeten, 20 s ertussen), liquiditeit minstens $60k, niet opnieuw kopen binnen 6 uur na een verkoop of boven de vorige instap.
- Kill switches: dagverlies −80%, vloer 0,11 SOL (alles verkopen en pauzeren), doel 0,56 SOL.
- De sniper gaat niet uit zonder de eigen woorden van de eigenaar. Een hogere inzet ook niet.
- Geen ChatGPT ("Claude geen ChatGPT"): alleen Claude en zijn connectors (GitHub, Railway, Nansen).
- Tokennamen komen op het dashboard alleen als tekst (`textContent`), nooit als HTML.
- Nooit de database, walletgegevens of sleutels naar een publieke repo.

## 6. Tijdlijn van de besluiten

**8 december**
- Live aan.
- 0,08 en daarna 0,1 SOL per trade.

**9 december**
- Nieuwe instapfilters.
- Copy-mirror (0,05 → 0,08 → 0,14 SOL, alleen bij veel volume).
- Sniper op 0,10 en daarna 0,14 SOL, eerst met mayhem.
- Winnaars laten doorlopen: half verkopen op +30%, de rest met break-even-stop.
- Totaalrem op 50%, daarna uit ("Geen rem").
- Daglimiet naar 30% en daarna 80%.
- 18:40: handelscode terug naar commit b17e994.
- 21:00: sniper even uit, daarna weer aan ("exact zoals toen").
- 23:20: 8 kopers verplicht en 1 uur pauze na 3 verliezen.
- 23:40: "video"-profiel, sniper uit.

**10 december**
- 01:45: sniper weer aan.
- 01:50: vloer op 0,11 SOL.
- 06:30: verliesonderzoek en strengere filters (sectie 7).
- 06:37: deploy-branch wordt `claude/coredesk-dashboard`.
- Daarna: 8 Managed Agents-bestanden en de samenvoeg-skill.

## 7. Wat het verliesonderzoek liet zien (10 dec, alle 284 transacties)

**Sniper:** 30 trades, 6 groen, −0,414 SOL.
- Mayhem-coins: 4 van 4 verloren (−0,186 SOL), elk −24% tot −42% binnen 2-4 s.
- Normale coins met meer dan 6 SOL in de curve: 2 van 18 groen (−0,358 SOL).
- Normale coins met 6 SOL of minder: 4 van 8 groen (+0,129 SOL). De piekwinnaars zaten op 5,3-5,8 SOL.

**DEX-trades (bot en copies):** 30 trades, 4 groen, −0,32 SOL.
- Eén rug (XDC NET): −0,145 SOL.
- Alle 10 copies op 0,05-0,08 SOL verloren 2-18%.

Meer lessen staan per datum in `LESSONS.md`.

## 8. Stand nu (10 dec 07:00 NL)

- De bot draait live op Railway, maar **koopt niet**, om twee redenen:
  1. De wallet heeft 0,1123 SOL. Een trade heeft 0,16 nodig.
  2. De RPC geeft HTTP 429 (te veel verzoeken), dus de HOLD-check faalt en de sniper start niet ("global lookup failed").
- Oplossing:
  - de nieuwe Helius-link in Railway zetten (`SOLANA_RPC_URL` en `HELIUS_API_KEY`, zie sectie 3);
  - minstens ~0,05 SOL naar de wallet sturen.
- Let op: bij 0,11 SOL of minder grijpt de vloer in (alles verkopen en pauzeren). Met 0,1123 SOL zit de wallet daar vlak boven.

## 9. Opstarten op een nieuwe plek

```
cd coredesk
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q tests          # zonder netwerk en sleutels
python main.py run --dashboard     # papier, tenzij LIVE_TRADING=true
```

Op Railway: koppel de repo, zet Root Directory op `coredesk`, voeg een volume toe en vul de variabelen uit sectie 3 en 4 in (zie `IPHONE.md`).

## 10. De 8 agents in Claude (Managed Agents)

- `claude-agents/agents/<naam>/agent.md`: 8 adviseurs op Haiku 5.5 en een chef op Sonnet 5.5.
- De chef laat de 8 stemmen en schrijft een rapport in het Nederlands.
- Starten gebeurt hier, in de Claude-chat (2026-12-10: "alles moet hier gestart worden daar te zien zijn"). Claude draait de review van de 8 agents en zet het rapport op het dashboard (vak "Claude-agents") via `/api/claude-report` met `CLAUDE_REPORT_TOKEN`. Die sleutel kan alleen dat ene rapport vervangen: niet handelen, niets lezen, niets instellen. Er is geen GitHub-knop.
- Het dashboard toont bovenaan "Klaar voor live?": eigen RPC, databronnen, sniper, remmen, live-stand en of er genoeg SOL is voor een trade. "Bijstorten kan nu" betekent alleen dat de bot het meteen kan gebruiken, geen advies.
- Met een laptop: `ant auth login`, dan `ant apply` (zie `claude-agents/README.md`).
- Elke 4 uur automatisch (2026-12-12, gekozen: "Geplande taak hier", "Elke 4 uur"): een geplande Claude-taak doet de review en zet het rapport in de branch `claude/coredesk-reports` (`coredesk/reports/latest.json`). De bot haalt dat elke 10 minuten op (`remote_loop` in `desk/claudereport.py`) en toont het in het vak "Claude-agents". Geen sleutel of token nodig; Railway deployt niet van die branch. Uitzetten: `CLAUDE_REPORT_URL=` (leeg) op Railway, of de geplande taak pauzeren.
- De Managed Agents-route (`ant apply` hieronder) staat uit; die heeft je Console-login op een computer nodig.
