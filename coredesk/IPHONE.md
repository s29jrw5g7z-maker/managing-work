# Core Desk alleen met je iPhone

Alles hieronder doe je in Safari en de App Store. Je hebt geen computer of terminal nodig. Reken op ongeveer 20 minuten.

**Wat het kost:** Helius is gratis. Railway rekent ongeveer $5 per maand (je begint met gratis proeftegoed). ntfy is gratis.

**Wat waar komt te staan:**
- **Railway** draait de bot dag en nacht (de "computer die blijft aanstaan").
- **Helius** levert de Solana-verbinding, zodat de rug-checks niet geblokkeerd worden. Met dezelfde URL kijken WHALE en ALPHA naar de laatste swaps van een coin (10 credits per coin die door de guard komt).
- **Je iPhone** gebruik je om te kijken, op pauze te zetten, alles te verkopen en meldingen te krijgen.

Plak keys en wachtwoorden alleen in Railway, nooit in een chat.

---

## 1. Helius (de Solana-verbinding)

1. Open **helius.dev** in Safari en maak een gratis account aan (met e-mail, Google of GitHub).
2. Kies het gratis plan als dat gevraagd wordt.
3. Ga in het dashboard naar je **RPC-endpoints** en kopieer de **Mainnet**-URL. Die begint met `https://mainnet.helius-rpc.com/?api-key=`.
4. Hou hem op je klembord of in de Notities-app. Bij stap 3 plak je hem in Railway.

## 2. Railway (de bot laten draaien)

1. Open **railway.com** en log in met **GitHub**. Geef Railway toegang tot de repository `managing-work`.
2. Kies **New Project** en dan **Deploy from GitHub repo**, en selecteer `managing-work`.
3. Open de service die nu verschijnt en ga naar **Settings**:
   - **Branch:** `claude/grok-bot-solana-memecoin-fz8fah`
   - **Root Directory:** `/coredesk`

   Railway vindt dan zelf het `Dockerfile` en bouwt de bot.
4. **Volume (opslag voor je trades):** voeg een **Volume** toe aan deze service, met bijvoorbeeld `/data` als mount path. De bot gebruikt het volume vanzelf. Zonder volume ben je je trades en open posities kwijt bij elke herstart. Live is dat gevaarlijk: de bot vergeet dan munten die nog in je wallet staan.

## 3. Instellingen (Variables)

Open bij de service de tab **Variables**, kies **Raw Editor** en plak dit. Vul daarna je eigen waarden in:

```
SOLANA_RPC_URL=<je Helius-URL uit stap 1>
DASHBOARD_TOKEN=<je wachtwoord voor het dashboard>
STACK_SIZE_SOL=<je stapel in SOL>
NTFY_TOPIC=<optioneel, zie stap 6>
```

- **DASHBOARD_TOKEN:** minstens 16 tekens, alleen letters, cijfers, `-` en `_`. Het makkelijkst is een sterk wachtwoord uit de Wachtwoorden-app van je iPhone: die gebruikt precies die tekens.
- **STACK_SIZE_SOL:** de stapel waarmee de bot rekent, in SOL. Voor 20 euro reken je de SOL-koers van dat moment om. Elke trade is 8% daarvan.
- **LIVE_TRADING** zet je niet: de bot begint altijd op papier.

Sla op. Railway start de bot opnieuw.

## 4. Het dashboard openen

1. Ga in Railway naar **Settings**, dan **Networking**, en kies **Generate Domain**. Je krijgt een adres zoals `https://coredesk-production.up.railway.app`.
2. Open dat adres in Safari, vul je DASHBOARD_TOKEN in en tik op **Inloggen**.
3. Zie je een melding dat het wachtwoord ontbreekt, of start de bot niet? Kijk in Railway bij **Deployments** en dan **Logs**. De bot zegt daar in gewoon Nederlands wat er mist.

## 5. Als app op je beginscherm

1. Tik in Safari op het **deelknopje** en kies **Zet op beginscherm**.
2. Open Core Desk voortaan vanaf je beginscherm. De eerste keer log je daar nog één keer in, want een beginscherm-app bewaart zijn eigen login. Daarna onthoudt hij je 30 dagen.

## 6. Meldingen op je iPhone (optioneel)

1. Installeer de gratis app **ntfy** uit de App Store.
2. Tik op **+** en abonneer je op een lange, willekeurige naam, bijvoorbeeld `coredesk-` gevolgd door 12 willekeurige letters. Iedereen die de naam weet kan de meldingen lezen, dus maak hem niet te raden.
3. Zet precies dezelfde naam bij Railway in `NTFY_TOPIC`.

Je krijgt dan een melding bij elke koop, elke verkoop, een kill switch, en een verkoop die niet lukt.

## Bediening vanaf je telefoon

- **Pauze:** geen nieuwe buys en geen scans meer, zodat je ook geen Helius-tegoed verbruikt. Open posities worden wel bewaakt (stop en trailing stop blijven werken). Tik op **Hervat** om weer te beginnen.
- **Alles verkopen:** verkoopt alle open posities binnen een paar seconden.
- **Nachtrapport:** het resultaat na geschatte kosten.
- **Koppelingen:** een overzicht van wat gekoppeld is en wat nog mist.
- **Stoppen:** zet in Railway de service op pauze of verwijder de deployment.

## Live gaan

Je hebt zelf besloten zonder de 50 papieren trades live te gaan. Dat betekent echte transacties met echt geld. Er is geen weg terug als een coin wegvalt: een stop van -6% kan bij een crash -50% of erger worden. Zet er alleen geld op dat je kwijt mag.

**1. Burner wallet (in Phantom)**
- Maak in Phantom een **nieuw account** aan, alleen voor de bot. Gebruik nooit je gewone account.
- Exporteer de **privésleutel van dat nieuwe account** (bij de instellingen van dat account). Dat is een lange reeks letters en cijfers. Deel nooit je herstelzin (de 12 woorden).
- Stuur er SOL naartoe: je stapel plus ongeveer 0,03 SOL extra voor fees en tokenaccounts.

**2. Jupiter API-key**
- Maak een gratis key aan op **portal.jup.ag** en kopieer hem.

**3. Railway, tab Variables** (Raw Editor, voeg toe):
```
LIVE_TRADING=true
SOLANA_PRIVATE_KEY=<privésleutel van het burner-account>
JUPITER_API_KEY=<je Jupiter-key>
STACK_SIZE_SOL=<je stapel in SOL>
```
Elke trade is 8% van `STACK_SIZE_SOL`. Hou de stapel klein, maar niet té klein: elke nieuwe coin kost ongeveer 0,002 SOL huur voor een tokenaccount, en die krijg je niet terug. Bij een stapel van 0,5 SOL is dat 5% van elke trade, bij 0,25 SOL al 10%.

**4. Railway, Settings → Deploy → Custom Start Command:**
```
python main.py run --dashboard --yes
```
Zonder `--yes` weigert de bot live te starten. Zo kan het nooit per ongeluk gebeuren.

**5. Controleren**
- In **Deployments → Logs** staat dan: `LIVE: burner <adres> heeft X SOL`. Klopt het adres met je burner in Phantom?
- Staat er "te weinig SOL" of "niet op te halen", dan stopt de bot. Stuur meer SOL of controleer je Helius-URL.
- Op het dashboard staat rechtsboven **LIVE** in plaats van papier.

**Terug naar papier of stoppen**
- **Pauze**: geen nieuwe buys meer; stops blijven werken.
- **Alles verkopen**: verkoopt alle open posities.
- **Helemaal terug naar papier**: zet `LIVE_TRADING=false` in Variables (of verwijder de regel). Verkoop eerst alles, anders bewaakt de bot in papiermodus geen echte munten meer.
- Je echte saldo zie je in Phantom. De cijfers op het dashboard zijn schattingen.
