# Een vergadering opnemen

Bij Overleg → Vergaderingen kun je een vergadering opnemen. De app schrijft de
opname uit en zet de tekst onder de notulen. Daarna werkt alles zoals met
geplakte notulen: *Laten uitlezen* stelt besluiten, acties en open punten voor.

## Aanzetten

| Variabele | Waarvoor | Standaard |
|---|---|---|
| `ASSEMBLYAI_API_KEY` | de sleutel van AssemblyAI; geheim, alleen als variabele in Railway | leeg = geen opnameknop |
| `ASSEMBLYAI_API_URL` | het adres van de dienst | `https://api.eu.assemblyai.com` (Europa) |

De sleutel staat bij AssemblyAI onder Workspace → Manage → API Keys. Hij komt
nooit in een melding, logregel of auditgebeurtenis.

## Zo werkt het

1. **Opnemen** (`festival/static/festival/opname.js`): de browser neemt de
   microfoon op (mono, ongeveer 15 MB per uur) en stuurt om de 15 seconden een
   deel naar de app. Zonder verbinding wachten de delen in de browser.
2. **Bewaren** (`festival/views_recording.py`): elk deel is een rij in
   `RecordingPart`. Een `Recording` is één doorlopend stuk; na een onderbreking
   begint een nieuw stuk.
3. **Uitschrijven** (`festival/recordings.py`, lus `festival_opnames` in
   `scripts/railway_start.sh`, elke 20 seconden): een afgesloten stuk gaat naar
   de dienst (`festival/transcribe.py`), Nederlands met sprekers. Is de dienst
   klaar, dan gaan de delen weg. Zijn alle stukken van een vergadering klaar,
   dan komt de tekst onder de notulen en wordt hij bij de dienst verwijderd.

## Grenzen en opruimen

- Hoogstens 600 MB en 30 stukken per vergadering; een deel is hoogstens 900 kB.
- Een opname die niet is afgesloten, wordt na zes uur zonder teken van leven
  vanzelf uitgeschreven. De browser geeft elke minuut een seintje, ook in een
  pauze; wie de pagina intussen opent, ziet dat er wordt opgenomen en kan de
  opname dan niet afsluiten of weggooien.
- Mislukt één stuk, dan komt de tekst van de andere stukken toch bij de
  notulen. *Weggooien* haalt alleen weg wat nog geen tekst is.
- Past de tekst niet meer bij de notulen (400.000 tekens), dan komt de rest in
  een vergadering *(vervolg 2)* op dezelfde datum.
- Het geluid staat tot het uitschrijven in de database en dus ook in de
  back-up van die dag, tot die back-up verloopt.
- Raakt iemand tijdens het opnemen uitgelogd, dan loopt de opname door; na
  opnieuw inloggen in een ander tabblad wordt alles alsnog bewaard.
- Een mislukt stuk blijft 14 dagen staan voor *Opnieuw proberen* en gaat dan weg.
- De vergadering verwijderen haalt ook de opname weg, hier en bij de dienst.
- Het auditlog krijgt alleen aantallen (stukken, minuten, tekens).

## Praktisch

- Zeg vooraf dat je opneemt.
- Gebruik liefst een laptop midden op tafel. Op een telefoon: scherm aan en aan
  de lader. Een iPhone stopt de opname als je naar een andere app gaat of het
  scherm vergrendelt; daarna ga je verder met *Verder opnemen*.
- De dienst herkent sprekers als Spreker A, B, ...; namen vul je zelf in.

## Een gesprek via Teams of Meet

Op een computer met Chrome of Edge staat boven *Opname starten* het vinkje *Ook
het geluid van de computer*. De browser vraagt dan wat je deelt: het tabblad
van het gesprek met *Tabbladaudio ook delen*, of bij de Teams-app het volledige
scherm met *Systeemaudio ook delen* (alleen op Windows). De app mengt dat geluid
met de microfoon (`mix` in `opname.js`); er wordt geen beeld bewaard. Stopt het
delen, dan stopt dat stuk en ga je verder met *Verder opnemen*. Op een telefoon
en in Safari of Firefox staat het vinkje er niet.

## Tests

`festival/test_opname.py`. De dienst is in tests altijd nagemaakt;
`festival/conftest.py` laat een test die de echte dienst probeert te bereiken
falen.
