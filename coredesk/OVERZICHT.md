# coredesk: het totale plaatje

Stand: 9 december 2026, 22:00 NL. Geschreven voor de eigenaar en om aan ChatGPT (of een andere assistent) te geven.
Geen sleutels in dit bestand: die staan alleen in Railway.

## 1. Wat je hebt gebouwd

Een eigen Solana-memecoin-handelsbot die 24/7 draait op Railway. Hij handelt met echt geld vanuit een aparte burner-wallet.
Hij bestaat uit drie delen die naast elkaar draaien:

1. **De desk (8 agents + core).** Zoekt coins die al een markt hebben (DexScreener, pump.fun-migraties).
   Elke coin gaat eerst door een strenge veiligheidscheck (`desk/guard.py`); daarna stemmen 8 agents:
   - FEED: nieuwe pairs, koopdruk
   - RANK: trending / volume-rang
   - SURGE: volumepiek in 5 minuten
   - ALPHA: brede groep kopers (Helius)
   - COPY: wallets die je volgt
   - HOLD: verdeling holders
   - WHALE: grote kopers (Helius)
   - DEV: maker en bundels

   De core beslist in Python: 0 nee-stemmen en genoeg ja-stemmen. Claude mag alleen een veto geven, nooit zelf kopen.
2. **Kopie (copy-mirror).** Volgt 12 wallets (5 uit Nansen). Koopt een verse koop van zo'n wallet na, alleen bij veel volume
   ($100k per uur, $10k per 5 min, $30k liquiditeit).
3. **Sniper (fastclimb).** Kijkt live naar elke nieuwe pump.fun-lancering (±30 per minuut) en koopt in de eerste seconden
   als er genoeg echte kopers zijn (8, of 6-7 met minstens 5 SOL volume). Verkoopt snel: harde stop −25%, winst nemen vanaf +65%.

Daaromheen:
- **Risk-loop:** stop −6%, de helft verkopen op +30%, de rest laten lopen met trailing stop (`desk/risk.py`).
- **Remmen:** max 5 open posities, max 6 aankopen per uur, daglimiet −80%, en de bot gaat uit bij de helft van de inzet verloren.
- **Dashboard:** remmen, resultaat per bron, elke verkoop, sniper-trechter, pauze- en alles-verkopen-knop.
- **Opruimen:** lege token-accounts sluiten (huur terug), spamtokens verbranden.

## 2. Alles wat gekoppeld is

| Wat | Waarvoor | Waar |
|---|---|---|
| GitHub `s29jrw5g7z-maker/managing-work` (openbaar) | alle code, map `coredesk/` | https://github.com/s29jrw5g7z-maker/managing-work/tree/claude/grok-bot-solana-memecoin-fz8fah/coredesk |
| Railway (project coredesk) | draait de bot 24/7, database op een volume | railway.com, je account |
| Dashboard | volgen, pauze, alles verkopen | https://coredesk-production.up.railway.app (met je eigen code) |
| Burner-wallet | handelt, alleen dit geld loopt risico | FVUyou5S4BBPRRK1f4TUUGgE2BKg3YHncFUXGDGgHnau (bekijk in Phantom of solscan.io) |
| Helius | betaalde Solana-RPC, koop- en walletdata | sleutel in Railway |
| Jupiter | koop en verkoop, prijzen | sleutel in Railway |
| Jito | snelle sniper-aankopen (fooi per koop) | geen account nodig |
| pump.fun / PumpPortal | live feed van nieuwe lanceringen | gratis websocket |
| DexScreener | prijzen, volume, liquiditeit | gratis |
| GeckoTerminal | koersgrafiek (1-uurs-laag) | gratis |
| RugCheck | rug-rapport, LP-lock | gratis |
| Nansen | slimme wallets om te volgen | via Claude-connector |
| Anthropic (Claude) | veto op aankopen | sleutel in Railway |
| ntfy | pushberichten op je iPhone (stop, $500-doel) | app ntfy; werkt alleen als NTFY_TOPIC in Railway staat |
| Phantom | waar je de wallet bekijkt | kan niet zelf tekenen voor de bot |

Aan de Claude-kant (deze chat) zijn ook gekoppeld: Railway, GitHub, Nansen, Slack, Vercel, Zapier, Make, TinyFish.
JupiterOne vraagt om opnieuw verbinden. Elk uur draait een controle die elke trade meldt.

De tweede bot `grokbot/` staat in dezelfde repository, maar draait nergens; hij deelt niets met coredesk.

## 3. Hoe het tot nu toe ging (eerlijk)

- Inleg: 0,5 SOL + 0,2 SOL = 0,7 SOL. Nu: 0,28 SOL. Verlies ongeveer 0,42 SOL.
- **Sniper:** grote winnaars (Auction House +73%, GIFERATOR +78%), maar verliezers kosten −33% tot −39% omdat de koers
  in seconden instort en de stop pas daarna verkoopt. Vandaag ongeveer 3 winnaars op 11: dat is net te weinig.
  Tussen 19:00 en 19:19 verloor hij 5 keer op rij (−0,22 SOL).
- **Desk (8 agents):** koopt weinig, want de filters zijn streng (liquiditeit $60k). Verliezers meestal −6% tot −13%,
  kleine schade per trade. Weinig grote winst.
- **Kopie:** sinds de volume-eis (16:10) koopt hij zelden; er is nog te weinig data om te zeggen of hij wint.
- **Kosten:** elke trade kost huur (0,002 SOL, komt terug bij opruimen), fees en slippage. Bij posities van ±$8 eet dat
  een paar procent per trade op.

Wat het best werkte: de grote sniper-winnaars en de strenge veiligheidschecks (kleine verliezen bij de desk).
Wat het slechtst werkte: snel opeenvolgende sniper-verliezers.

## 4. Wat je beter wel kunt veranderen

1. **Afkoelrem voor de sniper:** na 3 verliezers op rij een uur niet snipen. Had om 19:00 ±0,1 SOL gescheeld.
2. **Sniper weer alleen bij 8+ kopers** (volume-uitzondering uit). Meten welke van de twee vaker wint.
3. **Rem op echte walletwaarde** in plaats van alleen geregistreerde trades: dan klopt "stop bij de helft" altijd.
4. **Data-export naar ChatGPT** (gebouwd, nog niet live: `/api/export`).
5. **Logboek van alle trades per bron, met de echte SOL uit de wallet** (deels al: kolom `source`).

## 5. Wat je beter niet kunt doen

- Grotere inzet zolang de sniper per saldo verliest: groter verlies, niet meer kans.
- Filters loslaten (liquiditeit, authorities, rugcheck): dat zijn de regels die rug-pulls tegenhouden.
- Een kant-en-klare Telegram-bot (Trojan, BonkBot, Maestro, Photon, BullX, GMGN, Axiom) je private key geven:
  veel mensen gebruiken ze, maar je geeft je geld uit handen, en er zijn bekende hacks en neppe kopieën.
- Code of bots van onbekende GitHub-links draaien (oplichting via "gratis sniper bots" komt veel voor).
- ChatGPT én Claude tegelijk code laten wijzigen in de live bot.

## 6. Wat andere bouwers vaak gebruiken (en jij nog niet)

| Tool | Waarvoor | Nut voor jou |
|---|---|---|
| GMGN / Axiom / Photon (websites) | handmatig traden, smart-money lijsten | goed om wallets te vinden om te volgen; niet je key geven |
| Birdeye API | prijzen, holders, trades in één API | betere data dan DexScreener, betaald |
| Cielo Finance | wallet-tracking met meldingen | handmatig meekijken met je gevolgde wallets |
| Solscan / SolanaFM | transacties bekijken | gratis, controle van elke trade |
| Bitquery / Shyft / QuickNode | data- en RPC-alternatieven | backup als Helius hapert |
| Telegram-meldingen | trades in een chat | alternatief voor ntfy |
| Backtesting (eigen database) | regels testen op oude data | je hebt de data al (`shadow`-tabel) |

## 7. ChatGPT koppelen en alle data doorsturen

1. **Code:** de repository is openbaar. Geef ChatGPT deze link, of koppel GitHub in ChatGPT:
   Instellingen → Apps (Connectors) → GitHub → Verbinden → kies `managing-work`. Geef alleen leesrechten.
2. **Uitleg:** laat ChatGPT dit bestand lezen (`coredesk/OVERZICHT.md`), plus `coredesk/LESSONS.md` (alles wat geleerd is)
   en `CLAUDE.md` (de vaste regels).
3. **Handelsdata:** zodra `/api/export` live staat: open op je iPhone
   https://coredesk-production.up.railway.app/api/export (ingelogd op het dashboard), bewaar het bestand
   `coredesk-export.json` en upload het in ChatGPT. Daarin: elke trade, elke positie, elke beslissing, de remmen
   en alle instellingen, zonder sleutels.
4. **Niet doen:** je dashboard-code, Railway-toegang, Helius- of Jupiter-sleutel of wallet-key aan ChatGPT geven.
   Met de dashboard-code kan iemand ook op Pauze of Alles verkopen drukken.

Goede vragen voor ChatGPT: "Welke bron (bot, kopie, sniper) verliest het meest en waarom?", "Bij welke
sniper-afwijzingen (`shadow`) steeg de coin daarna toch?", "Welke stop-instelling had op deze trades het minst verloren?"
