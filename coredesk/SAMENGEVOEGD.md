# coredesk samengevoegd (12 dec 2026, 03:00 NL)

Gemaakt met de skill `coredesk-samenvoegen` (`.claude/skills/coredesk-samenvoegen/`).

## Bronnen
- Gelezen: alle 11 branches op GitHub.
- Gelezen: je berichten in je 4 Claude Code-chats:
  - "Claude Bot Solana dashboad" (deze chat);
  - "Artifact code session";
  - "Zapier MCP onboarding";
  - "Claude for Manufacturing plugin customization".
- Bij de lange chats heb ik alleen de berichten sinds 11 dec 23:30 UTC gelezen. Oudere besluiten staan al in `CLAUDE.md` en `LESSONS.md`.
- Niet gelezen: je gewone claude.ai-chats en Projects. Daar heeft Claude geen toegang toe. Upload je data-export (claude.ai → Instellingen → Privacy → Gegevens exporteren), dan neemt de skill die mee.

## Code
- Live op Railway (production): `claude/coredesk-dashboard`. Tot nu was dat `317c2fb`, deploy 01:21 NL.
- Nieuw samengevoegd: `854fc51` uit `claude/zapier-mcp-onboarding-ysis14`, gemaakt in de Zapier-chat.
  - Wat het doet: de houdercheck (HOLD) en het tokensaldo werken zonder betaalde RPC.
  - Weigert elke gratis RPC de houderlijst, dan beslist de top-20-houderlijst van RugCheck.
  - De grenzen blijven gelijk: grootste houder, top-10 en creator-split.
  - Zonder beide lijsten blijft het "nee" (fail closed).
  - Het tokensaldo leest bij een weigering direct de token-accounts van de wallet.
- Waarom samengevoegd: dit was jouw wens.
  - Zapier-chat, 12 dec 00:01 UTC: "En nu zonder helius dus bedenk Andere websites of derden".
  - Zapier-chat, 00:04 UTC: "Maar voor bouwen we hem hier gewoon af".
  - Artifact-chat, 11 dec 23:33 UTC: "Nee vervang helius gewoon".
- Op `claude/grok-bot-solana-memecoin-fz8fah` staat ook PR #29 (`chatgpt/coredesk-compound-replay`).
  - Die is op 12 dec 02:01 UTC via GitHub samengevoegd.
  - Het zijn losse rekentools (`coredesk/tools/`), geen handelscode. Railway gebruikt ze niet.
- Niet overgenomen:
  - `chatgpt/coredesk-safe-resume`: verandert `loop.py` en `main.py`.
  - `chatgpt/coredesk-v2-zero-cost`: een RPC-prototype.
  - Reden: je zei "Claude geen ChatGPT", en de eerste verandert de handelscode. Zeg het als je ze toch wilt.
- Niet overgenomen: `main`, `copilot/tell` en `revert-25-...`. Dat is het oude GitHub-lab, geen bot-code.

## Besluiten van jou (sinds 11 dec 23:30 UTC)
- 11 dec 23:33, Artifact-chat: "Nee vervang helius gewoon". Daarom lezen WHALE en ALPHA nu GeckoTerminal.
- 11 dec 23:45, deze chat: "Nee alles en zet aan". Desk, sniper en kopieën blijven live.
- 12 dec 00:01 en 00:04, Zapier-chat: zonder Helius verder, "hier gewoon af" bouwen. Daaruit komt de houdercheck-fix hierboven.
- 12 dec 00:10, Manufacturing-chat: "MCP-adres voor de Solana-bot". Dit ging over QuickNode en veranderde niets aan de bot.
- 12 dec, deze chat: "Ga live" en "Zorg dat ik live kan gaan". De bot was al live. Jij zet zelf een gratis QuickNode-link in `SOLANA_RPC_URL`.
- 12 dec 03:00 NL, deze chat: "En live gaan". Daarom is de samengevoegde versie live gezet.

## Botsingen
- Geen. De houdercheck-fix maakt geen grens ruimer en houdt "nee bij geen data" aan.
