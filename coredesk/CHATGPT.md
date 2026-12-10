# ChatGPT-pakket voor coredesk

Alles om ChatGPT (of een andere assistent) deze bot te laten lezen, analyseren en verbeteren.
Er staan geen sleutels in deze repository: die staan alleen in Railway en gaan nooit naar een chat.

## 1. Hoofdlinks

- Repository: https://github.com/s29jrw5g7z-maker/managing-work
- Branch met de bot: https://github.com/s29jrw5g7z-maker/managing-work/tree/claude/grok-bot-solana-memecoin-fz8fah
- Map van de bot: https://github.com/s29jrw5g7z-maker/managing-work/tree/claude/grok-bot-solana-memecoin-fz8fah/coredesk
- Alles in één zip: https://github.com/s29jrw5g7z-maker/managing-work/archive/refs/heads/claude/grok-bot-solana-memecoin-fz8fah.zip
- Pull request met alle wijzigingen: https://github.com/s29jrw5g7z-maker/managing-work/pull/25
- Dashboard (eigen login): https://coredesk-production.up.railway.app
- Data-export (eerst inloggen op het dashboard): https://coredesk-production.up.railway.app/api/export
- Burner-wallet op de blockchain: https://solscan.io/account/FVUyou5S4BBPRRK1f4TUUGgE2BKg3YHncFUXGDGgHnau

## 2. Eerst lezen

- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/OVERZICHT.md
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/LESSONS.md
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/CLAUDE.md
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/SAFETY.md
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/README.md
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/IPHONE.md

## 3. Alle code

- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/.dockerignore
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/.env.example
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/Dockerfile
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/config/copy_wallets.txt
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/config/deployer_denylist.txt
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/__init__.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/agents.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/alerts.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/callout.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/candidate.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/config.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/copytrade.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/copywallets.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/copywatch.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/core.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/costs.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/dashboard.html
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/dashboard.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/db.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/executor.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/fastclimb.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/guard.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/helius.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/infra/__init__.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/infra/health.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/infra/http.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/jupiter.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/learn.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/llm.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/loop.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/reclaim.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/report.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/risk.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/rpc.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/scout.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/shadow.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/solprice.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/sources/__init__.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/sources/dexscreener.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/sources/geckoterminal.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/sources/pumpportal.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/sources/rugcheck.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/tracing.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/wallet.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/walletbal.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk/wallethist.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/main.py
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/requirements-dev.txt
- https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/requirements.txt

Tests (35 bestanden): https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/tests

## 4. ChatGPT koppelen

1. ChatGPT → Instellingen → Apps (Connectors) → GitHub → Verbinden.
2. Log in bij GitHub en geef toegang tot `s29jrw5g7z-maker/managing-work`.
3. Kopieer de prompt hieronder in een nieuw ChatGPT-gesprek.
4. Upload erbij het bestand `coredesk-export.json` (dashboard → /api/export) voor de echte handelsdata.

## 5. Kopieerbare prompt

```
Je bent mijn analist en code-reviewer voor mijn Solana-memecoin-handelsbot "coredesk".
Hij draait live met echt geld op Railway vanuit een aparte burner-wallet.

Lees eerst, in deze volgorde:
1. https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/OVERZICHT.md
2. https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/coredesk/LESSONS.md
3. https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/CLAUDE.md (de vaste regels)
4. De code in https://github.com/s29jrw5g7z-maker/managing-work/tree/claude/grok-bot-solana-memecoin-fz8fah/coredesk/desk
   (begin bij loop.py, guard.py, core.py, risk.py, fastclimb.py, copytrade.py, config.py)
5. Het bijgevoegde bestand coredesk-export.json: alle trades (exits), posities, orders, events,
   beslissingen, afgewezen coins (shadow) en de instellingen.

Doe daarna:
A. Een analyse per bron (bot, kopie, sniper): aantal trades, winst/verlies in SOL en %, gemiddelde winnaar
   en verliezer, winstpercentage, en wat het verschil maakt tussen winnaars en verliezers.
B. Zoek in de shadow-tabel welke afgewezen coins daarna sterk stegen, en welke regel ze tegenhield.
C. Reken uit welke stop, take-profit en sniper-instelling op deze echte trades het beste resultaat had gegeven.
D. Geef maximaal 5 concrete verbeteringen, gerangschikt op verwachte winst, elk met: welk bestand, welke
   functie, wat er verandert, en welk risico het heeft.
E. Noem ook wat ik juist NIET moet veranderen en waarom.

Regels:
- Vraag nooit om mijn private key, API-sleutels, dashboard-code of Railway-toegang, en zet die nergens neer.
- Versoepel nooit de veiligheidsfilters (mint/freeze authority, rugcheck, liquiditeit, verkoopbaarheid).
- Raad geen kant-en-klare Telegram-bots of code van onbekende GitHub-links aan.
- Als je code wijzigt: alleen op een nieuwe branch "chatgpt/<onderwerp>" met een pull request, nooit
  rechtstreeks op claude/grok-bot-solana-memecoin-fz8fah en nooit zelf live zetten. Ik laat het eerst
  controleren voordat het live gaat.
- Antwoord in het Nederlands, kort en concreet, met getallen uit de data.
```

## 6. Afspraken als ChatGPT ook code wijzigt

- Eén bewerker tegelijk aan de live bot. ChatGPT werkt alleen via een eigen branch en een pull request.
- Railway staat vast op één commit: een push of merge zet niets vanzelf live.
- Laat een wijziging eerst testen (`cd coredesk && python -m pytest -q tests`) voordat je "zet live" zegt.
- Na het bijstorten: de totaalverlies-rem telt oude verliezen mee. Beslis eerst hoe die rem moet staan.

## 7. Claude Managed Agents (naslag)

Samenvatting van de Claude Managed Agents-docs (overzicht, quickstart en Google Cloud), als Claude-skill:
https://github.com/s29jrw5g7z-maker/managing-work/blob/claude/grok-bot-solana-memecoin-fz8fah/.claude/skills/managed-agents-quickstart/SKILL.md

Alleen naslag: de bot gebruikt Managed Agents niet, en dit verandert niets aan het handelen.
