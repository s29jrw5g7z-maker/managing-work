# Core Desk

Een schone, losse bot (los van `grokbot/`) naar het model uit de video's: 8 agents (FEED, RANK, SURGE, ALPHA, COPY, HOLD, WHALE, DEV) stemmen per coin, een core telt de stemmen, en pas dan volgt EXECUTE. Daarbij hoort een donker telefoon-dashboard met saldo en multiplier, een equity-grafiek, agent-kaarten met live load, het netwerk "8 agents → core", de coin die nu bekeken wordt met zijn stappen, en een nachtrapport.

Papiermodus is de standaard. Dit is geen financieel advies. De bedragen in de video's zijn marketing: niemand kan verdubbelen beloven, en een eerdere letterlijke nabouw verloor 23,8% op papier.

**Alles vanaf je iPhone (Railway + Helius, geen computer nodig): zie [IPHONE.md](IPHONE.md).**

## Wat er per coin gebeurt

1. **Vinden**: PumpPortal (migraties), GeckoTerminal (nieuw en trending) en DexScreener (cijfers). Alleen coins van 15 min tot 72 uur oud en met een market cap van $60k tot $20M.
2. **Guard** (harde regels, fail closed: elke API-fout, 429 of ontbrekend veld betekent afwijzen):
   - liquiditeit, 24-uursvolume, aantal trades in 24 uur, verhouding market cap/liquiditeit;
   - mint en freeze authority uit, alleen veilige Token-2022-extensies;
   - RugCheck: niet gerugd, LP van de pool minstens 50% gelockt;
   - grootste holder ≤ 10%, top-10 ≤ 25% (pools uitgesloten), creator-split-check;
   - dev bekend, niet op de denylist, ≤ 3%;
   - bundles (gelinkte insider-wallets) ≤ 15%;
   - een Jupiter-quote voor kopen en terugverkopen bestaat en kost ≤ 6%.
3. **8 agents** stemmen ja, nee of onthouden zich:

   | Agent | Kijkt naar | Bron |
   |---|---|---|
   | FEED | koopdruk in het afgelopen uur | DexScreener |
   | RANK | trending-plek (top 20) | GeckoTerminal |
   | SURGE | volume in 5 min tegen het uurgemiddelde | DexScreener |
   | ALPHA | veel verschillende kopers, niet 3 wallets die alles kopen | Helius Parsed Events |
   | COPY | jouw eigen wallets in `config/copy_wallets.txt` | jouw RPC |
   | HOLD | spreiding van holders | RPC |
   | WHALE | wallets die ≥ 5 SOL kopen of verkopen | Helius Parsed Events |
   | DEV | dev-% en bundles-% | RPC + RugCheck |

4. **Core**: kopen alleen bij 0 keer nee en minstens 4 keer ja (`MIN_AGREE`). Dat beslist Python. Met een Anthropic-key leest Claude daarna mee, maar Claude kan alleen blokkeren. Faalt Claude terwijl er een key is, dan wordt er niet gekocht.
5. **Kill switches**: max 5 open posities, max 6 buys per uur, daglimiet -20% (na kosten).
6. **Risk**: 8% van de stapel per trade, stop op -6%, en een trailing stop 6% onder de top zodra een trade +12% staat.

## Starten (op je eigen computer of een VPS)

```bash
cd coredesk
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && chmod 600 .env     # vul je eigen RPC-URL in
python main.py scan-once                   # één ronde, koopt niets
python main.py run --dashboard             # bot + dashboard op http://127.0.0.1:8788
python main.py report                      # nachtrapport na kosten
python main.py flatten                     # alles verkopen
```

**Op je iPhone kijken (VPS):** zet in `.env` `DASHBOARD_HOST=0.0.0.0` en een `DASHBOARD_TOKEN` (maak er een met `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`). Open dan één keer `http://<server>:8788/?key=<token>`; je telefoon onthoudt het. Zonder token weigert de bot het dashboard naar buiten open te zetten. Nog veiliger is Tailscale, zodat het dashboard helemaal niet op internet staat.

Tests (geen netwerk, geen keys): `pip install -r requirements-dev.txt && python -m pytest -q tests`

## Wat er gekoppeld moet worden

| Wat | Waarvoor | Nodig? |
|---|---|---|
| Eigen Solana RPC (Helius, gratis plan) in `SOLANA_RPC_URL` | holder-, dev- en mint-checks | **ja**: de publieke RPC geeft 429, dan wijst de guard alles af |
| Een computer of VPS die blijft aanstaan | 's nachts draaien | ja |
| Anthropic API key (`ANTHROPIC_API_KEY`) | Claude als extra veto | nee |
| Jupiter API key (`JUPITER_API_KEY`) | live handelen, sneller quoten | pas bij live |
| Burner wallet (`SOLANA_PRIVATE_KEY`) | live tekenen | pas bij live, nooit in chat |
| Wallets om te volgen (`config/copy_wallets.txt`) | COPY-agent | optioneel |
| `DASHBOARD_TOKEN` | dashboard op je telefoon via een VPS | ja, als je het van buitenaf opent |
| Helius (zelfde URL als de RPC, of `HELIUS_API_KEY`) | ALPHA en WHALE: de laatste 100 swaps in de pool, 10 credits per coin die door de guard komt | ja, anders onthouden ze zich |

Phantom kan niet zonder jou tekenen. De bot tekent alleen lokaal in `desk/wallet.py` met een burner. Gebruik geen custodial bots en geen code van onbekende GitHub-links.

## Live gaan

Jij zet de bot zelf live: `LIVE_TRADING=true`, een burner in `SOLANA_PRIVATE_KEY`, een `JUPITER_API_KEY` en een kleine `STACK_SIZE_SOL`. De 50-papieren-tradesregel is op 8 december 2026 op jouw verzoek geschrapt; het rapport toont het papieren resultaat nog wel. De bot start live alleen als de burner minstens één positie plus `LIVE_SOL_RESERVE` (0,02 SOL voor fees en verkopen) heeft, en koopt nooit als dat saldo eronder zou zakken. Stappen vanaf je iPhone: [IPHONE.md](IPHONE.md#live-gaan). Een stop vult tegen de prijs die er op dat moment nog is: bij een crash kan het verlies veel groter zijn dan 6%.
