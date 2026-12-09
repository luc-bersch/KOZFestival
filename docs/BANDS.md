# Bands en riders

Per band een afvinklijst in twee stappen: vooraf *geregeld*, op de dag zelf
*klaar*. Een riderregel is een taak in de categorie Riders
(`festival/views_bands.py`). De organisatie zet de bands en de regels klaar;
iedereen met de module Bands vinkt af.

## Rider uitlezen (AI)

Voeg de rider toe onder **Rider en bijlagen** (pdf of foto, ook een scan) en
kies **Rider uitlezen**. Claude leest de bestanden en stelt de regels voor,
per soort:

- eten en drinken (het belangrijkste: met aantallen, merken en allergieën);
- kleedkamer en backstage;
- techniek en podium (samengevat in een paar regels);
- overig.

Je ziet het voorstel met een vinkje per regel. Wat er al staat, is niet
aangevinkt. Pas na **Overnemen** worden de aangevinkte regels riderregels; elke
regel gaat door hetzelfde formulier als een regel die je zelf intikt.

## De koppeling

| Variabele | Betekenis | Standaard |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | de sleutel van Anthropic; geheim, alleen als variabele in Railway | leeg = uit |
| `ANTHROPIC_MODEL` | welk model | `claude-opus-5-5` |
| `RATE_LIMIT_AI_CALL` | verzoeken per account per uur | 20 |

- De sleutel maak je aan op platform.claude.com (API keys) en zet je bij de
  service in Railway. Hij komt nooit in een bericht, logregel of het auditlog.
- Voor *Gegevens opzoeken* (`docs/SPONSORING.md`) moet **web search** aan staan
  bij de organisatie in de Claude Console.
- Elk verzoek kost geld: een rider van een paar pagina's ongeveer tien tot
  twintig cent, een bedrijf opzoeken ongeveer hetzelfde.
- De bestanden van de rider (met de namen en nummers die erin staan) gaan naar
  Anthropic. De eigenaar heeft daarmee ingestemd (december 2026).
- Notulen uitlezen (`docs/KOZ.md`, Vergaderingen) stuurt de tekst en de namen
  van de organisatieleden mee; ook daarmee stemde de eigenaar in (december
  2026). Een vergadering van een paar uur kost een paar tientjes cent.
- Wat terugkomt is een voorstel. Het model kan niets in de app veranderen; een
  mens bevestigt elke regel. In het auditlog staan alleen aantallen.
- Een verzoek duurt tot een minuut en houdt de centrale vergrendeling niet
  vast (`uren/locking.py`, `UNLOCKED_VIEWS`).
- Geen test bereikt de echte dienst (`festival/conftest.py`, `_no_real_ai`).
