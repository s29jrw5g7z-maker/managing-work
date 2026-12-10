# coredesk: de 8 agents als Claude-agents (Claude Console)

Deze map maakt van FEED, RANK, SURGE, ALPHA, COPY, HOLD, WHALE en DEV echte Claude-agents in je Claude Console (Managed Agents), plus een chef die ze aanstuurt.

## Wat ze wel en niet doen
- Ze kijken achteraf naar de trades van de burner-wallet, laten alle 8 agents per coin stemmen en schrijven een rapport in het Nederlands.
- Ze handelen nooit. Ze hebben geen sleutels en alleen openbare bronnen: Solana RPC, DexScreener, GeckoTerminal, RugCheck en CoinGecko.
- De bot op Railway blijft beslissen en handelen (Python: 0 nee-stemmen en minstens 4 ja). Claude-agents doen er seconden tot minuten over; de sniper heeft 12 seconden. Daarom stemmen ze niet live mee.

## Kosten
- Er gaat geen geld naar de trading-wallet. De Console rekent per gebruik af: elke ronde zijn 9 agents.
- De 8 agents draaien op Claude Haiku 5.5 (goedkoop), de chef op Claude Sonnet 5.5. Ruwe schatting: tientallen centen tot ruim een dollar per ronde, afhankelijk van het aantal trades. Kijk na de proefronde naar je verbruik in de Console.
- Daarom staat het schema op elke 4 uur, en uit tot je het zelf aanzet.

## Aanzetten (vanaf een computer, niet vanaf de iPhone)
1. Installeer de `ant`-CLI (versie 1.40 of nieuwer) en log in: `ant auth login` (browser, je Console-account).
2. Ga naar deze map: `cd coredesk/claude-agents`.
3. Bekijk eerst wat er gemaakt wordt: `ant apply --dry-run agents/chef/agent.md agents/chef/deployment-uurrapport.yaml`
4. Maak alles aan: `ant apply agents/chef/agent.md agents/chef/deployment-uurrapport.yaml` en typ `y`. Dit maakt de 8 agents, de chef, de omgeving en de deployment, en schrijft `claude-lock.json`. Commit dat bestand.
5. Eén proefronde: `ant beta:deployments run <depl_...-id uit claude-lock.json>`. Het rapport staat daarna bij de sessie in de Console.
6. Elke 4 uur automatisch: haal het `#` weg voor `schedule:` in `agents/chef/deployment-uurrapport.yaml` en draai stap 4 opnieuw.

## Nakijken
`evals/criteria.md` beschrijft wanneer een rapport goed is: alle coins genoemd, het resultaat per coin binnen 0,002 SOL van de blockchain, 8 stemmen per coin, geen advies voor meer risico, wallet in SOL en $, en hooguit 60 regels. `evals/check_report.py rapport.md trades.json` kijkt dat met code na.
