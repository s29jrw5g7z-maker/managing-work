# Compounder: offline replay voor Coredesk

Deze replay bouwt de zichtbare regels uit de screenshots na: 60% van vrije kas per koop, maximaal twee open posities, stop op −18%, trailing stop op 12% onder de piek nadat die boven de instap kwam, en alles sluiten bij het doel. Standaard startkas 20, doel 2400. Zodra alle posities tegen gelijktijdige verkoopquotes netto kunnen worden gesloten op of boven het doel, stopt de replay permanent. Dit is geen belofte van rendement. De verborgen selectie- en Dev Watch-logica zijn niet af te leiden uit screenshots.

## Uitvoeren in Claude Code of lokaal

```sh
cd coredesk/tools
python -m unittest -v test_compound_replay
python compound_replay.py snapshots.jsonl --cash 20 --goal 2400 --fee-bps 100
```

Gebruik één valuta voor kas, doelen en quotes. De 100 basispunten zijn alleen een rekenvoorbeeld. Invoer per regel:

```json
{"ts":1,"sell":{"demo":"1.00"},"signals":[{"mint":"demo","buy_price":"1.01","guard_ok":true,"dev_ok":true}]}
{"ts":2,"sell":{"demo":"0.80"},"dev_alerts":[]}
```

- Gebruik chronologische snapshots. `sell` bevat verse uitvoerbare quotes per token bij de relevante ordergrootte; geen candle-maximum of chartprijs. Ontbrekende quotes geven geen fictieve fill. Bij verspringende prijzen kan een stop slechter vullen dan −18%.
- `guard_ok` en `dev_ok` komen uit de gescheiden invoer. Ze ontbreken standaard, dus zonder expliciete goedkeuring wordt er niets gesimuleerd. Dit bestand voert de echte filters niet zelf uit. `dev_alerts` is de expliciete exit-invoer, niet een gok over de verborgen Dev Watch.
- Quotes en kosten zijn simulatie-aannames. De replay modelleert geen wachtrij, geblokkeerde transacties, historische beschikbaarheid of liquiditeitsverandering door de simulatie zelf.
- Geen API, wallet, signing, orderplaatsing, uitbetaling, dashboardwijziging of Railway-koppeling. Phantom blijft buiten de replay; live resultaten horen uit bevestigde transacties te komen. Voeg aan Railway geen tweede handelsproces toe. De optie uit een ander screenshot om eerst inleg veilig te stellen is geen automatische uitbetaling en is niet geïmplementeerd.

## Eerst vergelijken, daarna pas iets kiezen

```sh
python -m unittest -v test_compound_replay test_compound_compare
python compound_compare.py snapshots.jsonl --split-ts 1730000000 --fee-bps 100 --stress-fee-bps 200
```

Kies de splitsing vooraf. Elke periode begint zelfstandig met lege posities.
De vergelijking toont netto gesimuleerd rendement inclusief gequoteerde open posities, gesloten trades,
geobserveerde maximale drawdown, missende quotes en een herhaling van de latere periode met hogere kosten.
Een drawdown met missende quotes is onvolledig. Dit is geen optimalisatieadvies, bewijst geen rendement en
is geen replay van de volledige live Coredesk-logica. De standaardexport bevat geen chronologische
uitvoerbare quotes en kan dit script daarom niet rechtstreeks voeden.
