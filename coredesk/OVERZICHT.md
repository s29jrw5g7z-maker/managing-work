# coredesk: het totale plaatje

Stand: 10 december 2026, 12:30 NL. Geschreven voor de eigenaar.

Er staan geen sleutels in dit bestand. Die horen alleen in Railway.

## 1. Wat je hebt gebouwd

Een eigen handelsbot voor Solana-memecoins:
- Hij draait 24/7 op Railway, een server in de cloud.
- Hij handelt met echt geld vanuit één aparte burner-wallet. Alleen het geld in die wallet loopt risico.
- Je volgt alles op één dashboard: https://coredesk-production.up.railway.app/

### De drie manieren waarop hij koopt

**1. De desk: 8 agents en een core**
- Zoekt coins die al een markt hebben (DexScreener, GeckoTerminal, pump.fun-migraties).
- Elke coin gaat eerst door de veiligheidscheck (`desk/guard.py`). Die controleert:
  - mint en freeze afgezet;
  - RugCheck en LP-lock;
  - minstens $60k liquiditeit;
  - verkoopbaar met maximaal 3% kosten heen en terug;
  - niet te laat instappen na een pomp.
- Daarna stemmen 8 agents:
  - FEED: nieuwe pairs;
  - RANK: trending;
  - SURGE: volumepiek;
  - ALPHA: brede koperskring;
  - COPY: je gevolgde wallets;
  - HOLD: verdeling van de houders;
  - WHALE: grote kopers;
  - DEV: maker en bundels.
- De core beslist in Python: 0 nee-stemmen en genoeg ja-stemmen. Claude mag alleen "nee" zeggen, nooit zelf kopen.

**2. Kopie**
- Volgt 12 wallets, waarvan 5 uit Nansen.
- Koopt een verse koop van zo'n wallet na, maar alleen bij veel volume:
  - $100k per uur;
  - $10k per 5 minuten;
  - $60k liquiditeit;
  - maximaal 3% kosten.

**3. Sniper (fastclimb)**
- Kijkt live naar elke nieuwe pump.fun-lancering.
- Koopt in de eerste seconden als er 8 echte kopers zijn en er maximaal 6 SOL in de curve zit.
- Mayhem-lanceringen slaat hij over.

### Daaromheen
- **Verkopen** (`desk/risk.py`): stop -18%, trailing stop, de helft verkopen bij winst.
- **Remmen:**
  - maximaal 2 open posities;
  - maximaal 6 aankopen per uur;
  - daglimiet -80%;
  - bodem-stop op de walletwaarde.
- **Opruimen:** lege token-accounts sluiten (de huur komt terug) en spamtokens verbranden.
- **Elk uur:** Claude kijkt in de logs en de wallet, en meldt elke transactie.

### Omvang
- Ongeveer 7.400 regels Python.
- 42 testbestanden met 328 tests.
- De tests draaien zonder internet en zonder sleutels.

## 2. Hoe het ging (eerlijk)

**Geld**
- Ingelegd: 0,7 SOL.
- Nu in de wallet: 0,109 SOL (ongeveer €6).
- Bot-boekhouding: 70 verkopen, 17 met winst en 53 met verlies, samen -0,54 SOL.

**Per bron**
- **Desk (agents):** 40% groen.
  - Winst gemiddeld +14,7%, verlies gemiddeld -12,8%.
  - Dat is ongeveer -1,8% per trade, nog vóór kosten.
  - Om quitte te spelen is ongeveer 47% groen nodig.
- **Sniper:** 30 trades, 6 groen, -0,41 SOL.
  - Mayhem-lanceringen: 4 van de 4 verloren.
  - Lanceringen met meer dan 6 SOL in de curve: 2 van de 18 groen.
- **Kopie:** 10 van de 10 verloren, met -2% tot -18%. Dat kwam vooral door de kosten van kopen en verkopen.

**Conclusie:** zoals hij nu staat, verliest hij geld per trade. Dat ligt niet aan één pechdag. Daarom staat "Focus" nu bovenaan het dashboard.

## 3. Wat er nu kapot is

1. **Helius geeft op elke vraag HTTP 429** (te veel vragen of credits op). Al de eerste vraag bij het opstarten krijgt 429. Gevolgen:
   - de sniper start niet;
   - de holder-check (HOLD) wijst elke coin af;
   - een transactie kan mislukken, dus mogelijk ook een verkoop.

   **Oplossing:** kijk in het Helius-dashboard bij Usage. Neem een plan of maak een nieuwe sleutel, en zet die zelf in Railway.
2. **Saldo te laag:** 0,109 SOL, terwijl een trade 0,16 SOL nodig heeft.
3. **Sleutels in de chat:** op 10 december stonden de Helius- en de Jupiter-sleutel in de chat. Maak van allebei een nieuwe en verwijder de oude:
   - Helius: dashboard → API Keys;
   - Jupiter: portal.jup.ag.

   Zet de nieuwe sleutels alleen in Railway.

## 4. Alles wat gekoppeld is

**De bot (Railway)**

| Dienst | Waarvoor | Wat jij nodig hebt |
|---|---|---|
| GitHub `s29jrw5g7z-maker/managing-work` (openbaar) | alle code, map `coredesk/` | branch `claude/coredesk-dashboard` (live) en `claude/grok-bot-solana-memecoin-fz8fah` (kopie, PR #25) |
| GitHub `s29jrw5g7z-maker/grok-memecoin-copybot` (privé) | reservekopie | - |
| Railway | draait de bot, met een database op een volume | je account op railway.com |
| Dashboard | status, Pauze, Alles verkopen, export | https://coredesk-production.up.railway.app/ (met je eigen code) |
| Burner-wallet | handelt | FVUyou5S4BBPRRK1f4TUUGgE2BKg3YHncFUXGDGgHnau (bekijken op solscan.io) |
| Helius | Solana-RPC, kopers- en walletdata | sleutel in Railway; geeft nu 429 |
| Solana publieke RPC | reserve voor het lezen | gratis |
| Jupiter | kopen, verkopen, prijzen | sleutel in Railway |
| Jito | snelle sniper-aankopen | geen account |
| PumpPortal | live feed van nieuwe lanceringen | gratis |
| DexScreener, GeckoTerminal | prijs, volume, liquiditeit, grafiek | gratis |
| RugCheck | rug-rapport, LP-lock | gratis |
| Anthropic (Claude) | veto op aankopen | sleutel in Railway (optioneel) |
| ntfy | pushberichten op je iPhone | werkt alleen als `NTFY_TOPIC` in Railway staat |
| Phantom | wallet bekijken | kan niet zelf tekenen voor de bot |

**In de Claude-chat**
- Werkt: Railway, GitHub, Nansen, Slack, Vercel, Zapier, Make en TinyFish.
- JupiterOne moet je opnieuw verbinden.
- Een taak die elk uur draait, meldt transacties.

## 5. Wat ik zou veranderen (in volgorde)

1. **Helius werkend krijgen.** Zonder werkende RPC werkt niets goed.
2. **Eerst een paar dagen op papier draaien** (`LIVE_TRADING=false`), met dezelfde regels.
   - Pas weer live als de Focus-regel op het dashboard positief is na kosten.
   - Dat kost niets en laat zien of de regels echt werken.
3. **Kopie uitzetten of de inzet verlagen.** 10 van de 10 verloren door de kosten. Dit doe ik alleen als jij het zegt.
4. **Sniper met de nieuwe filters minstens 20 snipes laten meten** voordat je iets verandert.
5. **Een nieuwe bodem-stop instellen.** De vloer van 0,11 SOL is al geraakt en gaat niet opnieuw af.
6. **ntfy aanzetten.** Zet `NTFY_TOPIC` in Railway, dan krijg je een melding bij een stop of het doel.

**Wat beter niet**
- Een grotere inzet, of filters loslaten om meer te kopen.
- Een kant-en-klare Telegram-bot je private key geven (Trojan, BonkBot, Maestro en dergelijke).
- Bots of code van onbekende GitHub-links draaien.
- Sleutels in een chat, notitie of gedeelde link zetten.

**Wat nog zou kunnen helpen**

| Tool | Waarvoor |
|---|---|
| Birdeye API | betere prijs- en holderdata dan DexScreener (betaald) |
| Een tweede betaalde RPC (QuickNode of Shyft) | reserve als Helius hapert |
| Cielo / GMGN (alleen kijken) | wallets vinden om te volgen; geef ze niet je key |
| Backtest op de eigen database | regels testen op oude data voordat ze live gaan |

## 6. ChatGPT erbij (jouw vraag van 10 december)

Eerder zei je "Claude geen ChatGPT". Daarom gebruikt Claude zelf geen ChatGPT en stuurt het er ook niets naartoe. Wil je ChatGPT zelf laten meekijken, dan kan dat zo, zonder risico voor je geld:

1. **Code laten lezen**
   - ChatGPT → Instellingen → Connectors (Apps) → GitHub → verbinden.
   - Kies alleen de repo `s29jrw5g7z-maker/managing-work`.
   - Vraag: "Lees de map coredesk op branch claude/coredesk-dashboard en leg uit hoe hij werkt."
2. **Handelsdata laten lezen**
   - Log in op je dashboard en open daarna in dezelfde browser `/api/export`.
   - Sla die pagina op als bestand en upload het in ChatGPT.
   - Er staan geen sleutels in, wel al je trades.
3. **Dit overzicht** (`coredesk/OVERZICHT.md`) kun je ook uploaden.

Geef ChatGPT nooit:
- je sleutels;
- je dashboard-code;
- toegang tot Railway;
- de wallet-key.

Laat ChatGPT ook geen code in de live bot veranderen. Dat houdt één plek verantwoordelijk.

## 7. Bijstorten

**Technisch** kan het pas als Helius weer werkt. Daarvoor heeft de bot nu minstens 0,16 SOL nodig; met €15 erbij kom je op ongeveer 0,38 SOL.

**Of het verstandig is:** met -1,8% per trade verwacht ik dat het geld langzaam weglekt. Mijn advies:
1. Eerst Helius werkend.
2. Dan een paar dagen op papier draaien.
3. Pas bijstorten als het papierresultaat na kosten positief is.

Het blijft jouw keuze. Memecoins kunnen naar nul.
