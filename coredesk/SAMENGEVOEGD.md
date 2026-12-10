# coredesk samengevoegd (10 dec 2026, 11:00 NL)

Gemaakt met de skill `coredesk-samenvoegen` (`.claude/skills/coredesk-samenvoegen/`).

## Bronnen
- Gelezen: alle 10 branches op GitHub.
- Gelezen: je 3 Claude Code-chats ("Grok Bot Solana memecoin desk", "Artifact code session", "Zapier MCP onboarding").
- Niet gelezen: je gewone claude.ai-chats en Projects. Daar heeft Claude geen toegang toe. Upload je data-export (claude.ai → Instellingen → Privacy → Gegevens exporteren), dan neemt de skill die mee.

## Code
- Live op Railway: `claude/coredesk-dashboard` @ `e24bab1` (deploy 10:50 NL, SUCCESS).
- `claude/grok-bot-solana-memecoin-fz8fah` staat gelijk.
- Sinds 07:55 bijgekomen:
  - dashboard "Klaar voor live?" en het Claude-agents-rapport;
  - de GitHub-knop is weg ("alles moet hier gestart worden daar te zien zijn");
  - het Focus-blok bovenaan: resultaat per trade per bron.
- Handelscode: niet veranderd. 327 tests geslaagd.
- Niet overgenomen (ongewijzigd sinds 07:55):
  - `chatgpt/coredesk-safe-resume`. Dit verandert `loop.py` en `main.py`:
    - de bot wacht op saldo voordat hij start;
    - flatten telt alle open posities.
  - `chatgpt/coredesk-compound-replay`. Dit zijn losse rekentools.
  - Reden: je zei "Claude geen ChatGPT", en de eerste verandert de handelscode. Zeg het als je ze toch wilt.
- Niet overgenomen: `main`, `copilot/tell`, `revert-25-...` en `add-managed-agents-skill`. Dat is het oude GitHub-lab, geen bot-code.

## Besluiten van jou
- 9 dec 23:25, Artifact-chat: "Claude geen ChatGPT", "niks via chat gpt alleen de beste plug ins en connectors".
- 10 dec 07:37, Artifact-chat: "Voeg alles van Claude toe aan Claude GitHub".
- 10 dec, deze chat:
  - ochtend: "pas de filters daar op aan": geen mayhem, sniper tot 6 SOL, kopieën max 3% kosten en $60k liquiditeit;
  - ochtend: "alles moet hier gestart worden daar te zien zijn": agents starten in de Claude-chat, resultaat op het dashboard;
  - 09:00: "Stuur pas weer een melding bij eerste transactie en zeg me wanneer ik er nog 1 tientje op kan zetten": het uurrapport is stil, behalve bij een transactie, een crash of "techniek klaar";
  - ±10:35: "Zet de bot aan via github/railway": de bodem-pauze is eraf (`CLEAR_PAUSE_BEFORE`);
  - ±10:45: "Zet dit op main focus": het Focus-blok bovenaan het dashboard.
- Alle oudere vaste regels staan in `CLAUDE.md`.

## Botsingen en open punten
- **Bodem-stop.** De vloer van 0,11 SOL is al geraakt en gaat daarom niet opnieuw af. De wallet staat op 0,109 SOL.
  - Vraag: wil je een nieuwe vloer, en zo ja op welk bedrag?
- **Helius.** De sleutel staat nog niet in Railway (`SOLANA_RPC_URL`), dus de sniper start niet. Die zet jij zelf in Railway.
- **Saldo.** 0,109 SOL is minder dan één trade (0,16), dus de bot koopt niets.
- **Resultaat.** De bot (agents) verliest ongeveer 1,8% per trade: 40% groen, winst gem. +14,7%, verlies gem. -12,8%.
  - Om quitte te spelen is ongeveer 47% groen nodig.
  - Dit staat nu bovenaan het dashboard.
