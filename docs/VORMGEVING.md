# Vormgeving

De bestellijst voor drukwerk (banners, borden, stickers) en de ontwerpen die de
app zelf maakt. Op Backstage onder `/organisatie/vormgeving/`, voor de
organisatie en voor wie de module **Vormgeving** heeft (de vormgever; die ziet
verder niets van de organisatie).

Code: `festival/views_design.py` (schermen), `festival/drukwerk/naming.py`
(bestandsnamen), `festival/drukwerk/orders.py` (inlezen, bestellijst, welke
bestanden een regel oplevert), `festival/drukwerk/render.py` (de pdf's).
Tests: `festival/test_vormgeving.py`.

## De drukker: TVE Reclameproducties

TVE verwerkt bestellingen grotendeels automatisch. Daar volgt alles uit:

- **De bestandsnaam is de sleutel.** Hun systeem koppelt een pdf op de naam,
  letter voor letter, aan een regel van hun Google Sheet. De naam eindigt op
  `.pdf`, begint niet met een cijfer, bevat geen `( , $ # ^ % < > " ' ? ! ~ ` *
  @ + =` en liever `_` dan een spatie.
- **Het materiaal staat in de naam**, exact zoals zij het schrijven: FRONTLIT,
  MESH, MULTIPLEX, WIT_GEGROND, FOREX, ACRYLAAT, OPAAL, VLAGGENDOEK, DISPRO,
  POLARIS, BACKLITE, BLOCKOUTPVC, PVCBLACKBACK, DIBOND. Andere materialen
  (stickers) gaan niet door hun automatische verwerking.
- **Formaat en aantal staan in de naam.** Het patroon van de lijst:
  `KOZ_DJ_Booth_5000x1000mm_FRONTLIT_4x.pdf`.
- **Pdf in CMYK, tekst als contouren, geen snijtekens.** TrimBox = netto,
  BleedBox = bruto. Afloop: 3 mm bij plaatmateriaal (forex, dibond,
  multiplex, acrylaat, opaal, wit gegrond), 1 cm bij doek en PVC.
- **Tot 5 meter op ware grootte; daarboven op 10%,** en dan de hele bestelling
  op 10%. De app doet dat vanzelf zodra één regel groter is dan 5 meter, en
  zegt het bovenaan de lijst. Zeg het erbij als je bestelt.
- Bij een gezoomde banner kan een **area** mee: die drukt TVE in een rood vlak
  achter op de zoom.

## De bestellijst

Een regel heeft de kolommen van de Excel van de organisatie (naam, onderdeel,
bestandsnaam, deadline, status, controle, opmerking, formaat, aantal,
materiaal, bestelling) plus area en het vinkje *ontwerp nodig*.

- **Bestandsnaam leeg:** de app maakt hem uit naam, formaat, materiaal en
  aantal. **Ingevuld:** hij blijft letterlijk staan; wat eraan schort voor TVE
  staat als *Let op* bij de regel.
- **Importeren uit Excel** leest de lijst in (zelfde kolomkoppen). Wat er al
  staat (zelfde naam) blijft zoals het is. Bij bekende borden stelt de app een
  soort ontwerp voor.
- **Bestellijst voor TVE** geeft een Excel met hun kolommen (bestandsnaam,
  area, materiaal, breedte, hoogte, aantal, leverdatum), één regel per bestand,
  om over te nemen in hun Google Sheet. Regels zonder materiaal van TVE staan
  er niet in.

## De ontwerpen

Met *ontwerp nodig* en een soort ontwerp maakt de app de pdf zelf, op het
moment dat je hem opvraagt (bekijken, downloaden, of alles als zip met
*Ontwerpen*). Er wordt niets bewaard: een aangepaste regel geeft meteen een
aangepast bestand. Zonder soort ontwerp is het werk voor de vormgever.

| Soort | Voor | Inhoud |
|---|---|---|
| Bord met regels | dranklijst, huisregels, recycle, merchandise | één regel per regel; `Bier \| 1` zet de 1 rechts met puntjes; een lege regel begint een nieuwe kaart |
| Grote tekst met pictogram | uitgang, nooduitgang, verboden te roken | de grote tekst, eventueel een kleinere regel eronder; pictogram uitgang links/rechts, pijl, niet roken, fiets |
| Muntlijst | de muntprijzen | de aantallen (`5 10 15 …`) en de prijs per munt (`1,99`); leeg geeft de lijst van 2026 |
| Genummerde reeks | fietsenstalling | de nummers (`1-35`); één bestand per nummer, de bovenste helft gedraaid voor over het dranghek |
| KOZ herhaald | DJ-booth | geen |
| Timetable | een showdag | de dag; de bands met hun tijd komen uit Bands (na middernacht hoort bij de dag ervoor) |

De huisstijl komt uit de werkbestanden van 2026 (`KOZ 2026 DESIGN/DRUKWERK`):
de achtergrond (in CMYK, zonder tekst, als staande, liggende en vierkante
versie in `festival/drukwerk/assets/`), de golflijnen, het kleine logo en de
pictogrammen (als vector in `assets/vormen.json`), de kleuren in CMYK en het
lettertype Space Grotesk (SIL Open Font License, `assets/fonts/OFL.txt`).
`assets/` opnieuw maken: zie het script in de geschiedenis van deze map; het
haalt met PyMuPDF de vormen en de achtergrond uit de pdf's van 2026 (alleen
nodig als de huisstijl verandert).

## Wat de app niet doet

- Ontwerpen die echt vormgeving zijn (bandjes, tickets, de hoofdingang, de
  contourgesneden logo's, de kaft van het cantusboek, stickers): die doet de
  vormgever. Een contourlijn (`Cutcontour`) maakt de app niet.
- Bijlagen (voorbeelden, sponsorlogo's) bij een regel: die staan in Dropbox.
- Zelf bestellen of bestanden naar TVE sturen: de organisatie vult hun Google
  Sheet (de Excel helpt daarbij) en stuurt de bestanden met WeTransfer.
