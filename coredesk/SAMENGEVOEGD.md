# coredesk samengevoegd (10 dec 2026, 07:55 NL)

Gemaakt met de skill `coredesk-samenvoegen` (`.claude/skills/coredesk-samenvoegen/`).

## Bronnen
- Gelezen: alle 10 branches op GitHub.
- Gelezen: je 3 Claude Code-chats ("Grok Bot Solana memecoin desk", "Artifact code session", "Zapier MCP onboarding").
- Niet gelezen: je gewone claude.ai-chats en Projects. Daar heeft Claude geen toegang toe. Upload je data-export (claude.ai → Instellingen → Privacy → Gegevens exporteren), dan neemt de skill die mee.

## Code
- Live branch: `claude/coredesk-dashboard`. Daar staat nu alles samen.
- Overgenomen van `claude/grok-bot-solana-memecoin-fz8fah`:
  - het nachtdashboard (`coredesk/nachtdashboard/`);
  - de skill `managed-agents-quickstart`;
  - "alles van Claude samen" uit de Artifact-chat.
- Al aanwezig: alle Claude-werk van vannacht, inclusief de strengere filters, de 8 Claude-agents en de bodem-stop.
- Niet overgenomen:
  - `chatgpt/coredesk-safe-resume` (verandert `loop.py` en `main.py`);
  - `chatgpt/coredesk-compound-replay` (losse rekentools).
  - Reden: je zei "Claude geen ChatGPT", en de eerste verandert de handelscode. Zeg het als je ze toch wilt.
- Niet overgenomen: `main`, `copilot/tell` en `revert-25-...`. Dat is het oude GitHub-lab, geen bot-code.
- Handelscode: niet veranderd door het samenvoegen. 317 tests geslaagd.

## Besluiten van jou (uit de chats)
- 10 dec, Artifact-chat: "Claude geen ChatGPT". Railway draait vanaf `claude/coredesk-dashboard`.
- 10 dec 07:37, Artifact-chat: "Voeg alles van Claude toe aan Claude GitHub".
- 10 dec, deze chat:
  - "pas de filters daar op aan": geen mayhem, sniper tot 6 SOL, kopieën max 3% kosten en $60k liquiditeit;
  - "Zet alles weer aan";
  - "Zet de bot door".
- Alle oudere vaste regels staan in `CLAUDE.md`.

## Botsingen
- Geen gevonden tussen de chats.
- Open punt: de nieuwe Helius-sleutel staat nog niet in Railway, dus de sniper kan niet starten.
