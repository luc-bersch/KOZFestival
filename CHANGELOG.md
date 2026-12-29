# Changelog

## Apps voor de App Store en de Play Store — 2026-12-29

- **Twee apps klaargezet** in `apps/`: *KOZ Festival* voor bezoekers en
  *KOZ Crew* voor crew en Backstage. Omhulsels om de bestaande sites, dus
  nieuwe functies staan er meteen in. Zie docs/APPS.md voor wat er nog
  geregeld moet worden (Apple, Google, Firebase).
- **Pushmeldingen via Apple en Google** voor die apps: de server stuurt de
  titel en tekst mee via Firebase zodra `FCM_SERVICE_ACCOUNT` in Railway staat.
  De browsers houden gewoon webpush.
- De privacyteksten zeggen dat de meldingstekst in de app via Apple of
  Google gaat.


## Gebruik van de bezoekersapp meten — 2026-12-29

- Onder Bezoekersapp, **Gebruik**: hoeveel telefoons de app nu open hebben
  (ververst vanzelf), en per dag en per uur hoe vaak en hoe lang hij gebruikt
  werd, het drukste moment en welke schermen en acties het meest.
- Anoniem: alleen optellingen, geen toestel-id en geen internetadres. In de app
  staat het bij Privacy, met de knop *Niet meetellen*.


## Vormgeving: bestellijst drukwerk en ontwerpen — 2026-12-29

- **Nieuwe module Vormgeving** op Backstage (`/organisatie/vormgeving/`), voor
  de organisatie en voor de vormgever (een losse module onder Crew; die ziet
  verder niets van de organisatie).
- **De bestellijst voor drukwerk**: per regel formaat, aantal, materiaal,
  deadline, status en de bestandsnaam voor TVE. Een ingevulde naam blijft
  letterlijk staan; een lege maakt de app volgens het patroon van de lijst
  (`KOZ_DJ_Booth_5000x1000mm_FRONTLIT_4x.pdf`). Wat TVE zou weigeren staat als
  *Let op* bij de regel.
- **Importeren uit Excel** (de lijst Vormgeving), en de **bestellijst voor
  TVE** als Excel met hun kolommen, één regel per bestand.
- **Ontwerpen maken**: met het vinkje *ontwerp nodig* maakt de app drukklare
  pdf's in de huisstijl van 2026 voor de vaste borden (dranklijst, muntlijst,
  uitgang, nooduitgang, verboden te roken, de genummerde fietsenstalling, de
  DJ-booth, een timetable uit Bands). Volgens de aanleverspecificaties van
  TVE: CMYK, tekst als contouren, afloop per materiaal, TrimBox en BleedBox,
  en alles op 10% zodra één regel groter is dan 5 meter. Alles in één zip met
  *Ontwerpen*.
- Nieuwe pakketten: reportlab en fontTools.


## Onderbalk blijft in beeld op de iPhone — 2026-12-23

- In de geïnstalleerde app op een iPhone kon na het inloggen de onderbalk
  onder de rand van het scherm vallen, met de laatste regels van de pagina
  erbij. De app meet nu het zichtbare scherm en zet de onderbalk, meldingen,
  de plusknop en schuifpanelen daarop. Bij het inloggen gaat het toetsenbord
  eerst dicht. Niet op een echte iPhone kunnen testen; wel nagebootst.

## Werkplek verwijderen en een rondgang over alle schermen — 2026-12-23

- **Werkplek verwijderen** (Beheer › Klokpunten › Werkplekken): open de
  werkplek en kies *Verwijderen*. Hangt er nog een QR-scherm of NFC-sticker
  aan, dan haal je die eerst weg. Uren die op de werkplek zijn geklokt blijven
  bewaard; de naam komt vrij voor een nieuwe werkplek.
- De namen in de onderbalk zijn weer 12 px (waren op smalle telefoons kleiner).
- De keuzelijst *Wie* bij een taak is overal 44 px hoog en naast de knop even
  hoog als die knop.
- Sectiekoppen zijn op elke pagina even groot (ook Mijn account, een persoon
  onder Beheer en Controle starten).
- De browsertests (`make e2e`) werkten niet meer door een verouderde
  inlogstap; die is hersteld en de ontwerptest volgt weer het huidige ontwerp.
  `E2E_ARGS="-k design_system" bash scripts/test.sh e2e` draait één deel.

## Minder tikken in Backstage — 2026-12-23

- **Afvinken zonder wachten**: een vinkje in Bouw en breek, de rider, het
  draaiboek, de vrijkaarten of *Klaar* bij een taak ververst alleen die regel.
  Je blijft staan waar je was; de tellers erboven lopen mee.
- **Taken**: filter *Nog niemand* voor wat nog niemand heeft opgepakt.
- **Contact bij een taak**: kies op de taak wie van buiten erbij helpt of
  erover gaat (uit Contacten). Op de taak staan dan knoppen **WhatsApp**,
  **Bellen** en **Mailen**; het bericht begint al met de naam van de taak. Met
  *Naar iemand anders* kies je in WhatsApp zelf aan wie. De app verstuurt
  zelf niets: de knop opent je eigen WhatsApp of mail.
- **Vergadering**: een actie of besluit tik je in op de pagina van het
  overleg zelf; hij hangt er meteen aan.
- **Draaiboek**: potloodje bij een band om tijd en podium aan te passen; je
  komt terug in het draaiboek.
- **Bouw en breek**: een regel kun je aanpassen (potloodje) in plaats van
  weggooien en opnieuw typen.
- **Bezoekersapp-beheer**: knop *Tonen* / *Verbergen* per tekst in de lijst,
  een eigen titel per onderdeel, en wat je zelden nodig hebt staat achter
  *Meer onderdelen*.
- **Contacten**: een nieuw contact vraagt alleen naam, soort, contactpersoon,
  telefoon en e-mail; de rest staat achter *Meer velden*. Bij een contact
  staat *+ Gesprek*, met dat contact al ingevuld.
- **Eén naam per onderdeel**: Sponsoring, Vrijkaarten en Showdagen in de
  onderbalk; in de crew-app heet *Wanneer kun je?* nu Bouwdagen.
- **Scannen mislukt**: vaste kop *Scannen is niet gelukt* met de reden eronder.
- **Start van Backstage** laat zien wat er wacht: open taken voor jou, taken
  die nog niemand heeft, het volgende overleg en open meldingen bij gevonden
  voorwerpen.
- Opgelost: na aanpassen in een venster bleef soms de oude tekst staan tot je
  zelf ververste.

## Taken sneller toewijzen — 2026-12-23

- **Wie doet het** kies je nu in de takenlijst zelf: tik op de naam (of op
  *Nog niemand*) bij de taak en kies. Het is meteen opgeslagen en je blijft
  op dezelfde plek in de lijst. Op de pagina van een taak werkt het net zo.
- Bij **een nieuwe taak intikken** kies je er meteen bij voor wie hij is. De
  keuze blijft staan, zodat je de acties uit een overleg achter elkaar aan
  dezelfde persoon geeft.
- Vrijkaarten: na *Uitgegeven* blijf je bij dezelfde kaart in de lijst.
- Bouw en breek: na een regel toevoegen sta je weer bij het formulier, klaar
  voor de volgende.
- Mijn week: een besluit onder *Laatste besluiten* opent dat besluit.
- Zonder verbinding zegt de app nu dat een vinkje niet is bewaard, en de
  bezoekersapp heeft een knop *Opnieuw proberen* als de inhoud niet laadt.

## Bezoekersapp: menukaart, verloren en gevonden, nieuw welkomstscherm — 2026-12-22

- **Menukaart per kraam**: bij een punt op de plattegrond (*Plattegrond ›
  Menukaart*) zet je wat er te krijgen is, met de prijs in munten en een
  vinkje voor vegetarisch of alcoholvrij. Met de hand, of **upload de kaart**
  (pdf, foto, Excel of csv): de app leest hem uit en doet een voorstel dat je
  nakijkt voor er iets wordt opgeslagen. Bezoekers zien de kaart bij het punt
  op de plattegrond en onder *Eten en drinken*, met een filter en in de zoeker.
- **Iets verloren of gevonden?** Onder Hulp kan een bezoeker dat melden: wat,
  waar en wanneer ongeveer, en hoe we hem bereiken. Dat kan van een week voor
  de eerste dag tot twee weken na de laatste. De lijst staat in backstage bij
  *Bezoekersapp › Gevonden voorwerpen*: afhandelen met een notitie, zelf iets
  noteren, weghalen. Alleen de organisatie ziet de meldingen; dertig dagen na
  de laatste dag gaan ze vanzelf weg.
- Het **welkomstscherm** van de app is opgefrist: grote foto, de data van het
  festival, wat de app kan en de twee vragen naast elkaar. In stap twee kun je
  terug.
- Hersteld: *Tekst aanpassen* gaf een foutpagina, en het voorbeeld van de app
  bleef oude inhoud tonen.

## Bezoekersapp: je eigen line-up als affiche — 2026-12-22

- **Mijn line-up**: van je favorieten maakt de app een affiche in KOZ-stijl,
  met de foto's van je acts en de namen per dag. Bewaren of delen kan vanaf
  *Mijn schema*. Het plaatje ontstaat op de telefoon; er gaat niets naar KOZ.
- Tot de eerste dag begint staat bovenaan Nu de **foto van de slotdag**.
- Het **kind kwijt-kaartje** onder Hulp is weg. De tekst "Kind kwijt?" met wat
  je moet doen blijft staan.

## Bezoekersapp: foto's, kleur per dag en luisteren — 2026-12-22

- De bezoekersapp heeft een **nieuw uiterlijk**: een sfeerfoto bovenaan, de
  dagen als kaartjes met elk een eigen kleur, fotootjes van de acts in de
  lijsten en een grote foto op de pagina van de act.
- Per dag kun je een **sfeerfoto** instellen (*Bezoekersapp › dag aanpassen*).
- Bij een act kun je invullen **van wie het een tribute is** en een link om
  alvast te **luisteren** (Spotify of YouTube).

## Gesprekken, samenvatting en computergeluid — 2026-12-22

- *Laten uitlezen* stelt nu ook een **korte samenvatting** voor. Je past hem
  aan en neemt hem over; hij staat daarna bovenaan de vergadering.
- Een overleg kan een **gesprek** zijn met iemand van buiten, met het contact
  erbij. Filter op de lijst, en bij het contact zie je de gesprekken terug. De
  open punten van een gesprek komen bij het volgende gesprek met dat contact,
  niet op de agenda van de vergadering.
- Bij opnemen op een computer (Chrome of Edge) kun je **het geluid van Teams of
  Google Meet meenemen**, zodat ook de anderen goed op de opname staan.

## Shots toekennen aan fotografen — 2026-12-21

- Op het scherm *Shots* staat een regel **Meldingen op dit toestel** zolang de
  telefoon nog geen meldingen krijgt: één tik om ze aan te zetten, of *Niet nu*.
- Showdagen, tabblad *Shots en effecten*: een shot krijgt een **prioriteit**
  (Moet, Belangrijk of Leuk) en een **fotograaf**. Dat is iemand met een
  account, of alleen een naam als de fotograaf geen account heeft.
- Nieuwe module **Media** (onder Crew, bij de modules van een account), voor
  fotografen. Zij krijgen in de app het scherm *Shots*: wat er op hun naam
  staat, wat nog vrij is, zelf een shot oppakken of teruggeven en afvinken wat
  gelukt is. Van de rest van de organisatie zien zij niets.
- Een fotograaf met een account krijgt een melding als een shot op zijn naam
  komt, als de tijd, de dag, de plek of de titel verandert en als het shot
  vervalt.
- De deellink voor media toont bij elk shot de prioriteit en wie hem pakt,
  zodat ook fotografen zonder account weten wat van hen is.

## Showdagen delen met een link, tabbladen op onderliggende pagina's — 2026-12-21

- Showdagen: onderaan staat het blok **Delen**. Per groep maak je een geheime
  link voor mensen zonder account: *Media* (shots en effecten en het
  programma), *Beveiliging* (programma en draaiboek) en *Organisatie en crew*
  (programma). De pagina achter de link laat altijd de laatste stand zien.
  Wie een regel doet en wat er is afgevinkt staan er nooit op. Media en crew
  zien alleen optredens die ook in de bezoekersapp zichtbaar zijn. Met *Nieuwe link*
  werkt de oude niet meer; *Stoppen* haalt de link weg.
- Op een onderliggende pagina (een vergadering, een taak, een band, een
  bouwlijst, een deal) blijven de tabbladen van dat onderdeel bovenaan staan.

## Contacten: label en vanzelf bijwerken — 2026-12-20

- Contacten: een contact kan een vrij **label** krijgen (bijvoorbeeld Drank,
  Techniek of Vergunning). Het staat als kaartje achter de naam en je kunt
  erop zoeken. De soorten blijven zoals ze waren. In een Excel-lijst mag een
  kolom *Label* staan.
- Een leverancier uit een offerte, bevestiging of factuur die op de pc wordt
  verwerkt, komt vanzelf bij Contacten. Bestaat het contact al, dan wordt
  niets overschreven: een nieuw telefoonnummer of e-mailadres komt als regel
  in de notitie, zodat je het zelf kunt overnemen. Sponsoren blijven bij
  Sponsoring. Dit werkt met een eigen sleutel (`CONTACTEN_API_KEY`), waarmee
  niets te lezen of te verwijderen is (`docs/KOZ.md`).

## Vergadering opnemen en laten uitschrijven — 2026-12-20

- Overleg → een vergadering: nieuwe knop **Opname starten**. Het toestel neemt
  op met de microfoon; je ziet de tijd lopen en een balkje met het
  geluidsniveau. Pauzeren kan. Met *Stoppen en uitschrijven* gaat de opname
  naar een uitschrijfdienst in Europa (AssemblyAI); de tekst komt vanzelf
  onder de notulen, met per alinea wie er spreekt (Spreker A, B, ...). Daarna
  kun je hem zoals altijd laten uitlezen voor besluiten en acties.
- Het geluid wordt om de kwartminuut bewaard. Valt de verbinding weg, dan loopt
  de opname door en wordt alles bewaard zodra het weer kan. Stopt de microfoon
  (een telefoon die naar een andere app gaat), dan ga je verder met *Verder
  opnemen*. Vergeet je te stoppen, dan wordt na zes uur uitgeschreven wat er is.
- Opent iemand anders de vergadering terwijl er wordt opgenomen, dan staat
  daar wie opneemt; afsluiten of weggooien kan dan alleen op het toestel dat
  opneemt.
- Het geluid is nergens terug te luisteren en wordt na het uitschrijven
  verwijderd, hier en bij de dienst. De microfoon mag alleen op de pagina van een
  vergadering gebruikt worden.
- Notulen mogen nu 400.000 tekens zijn (was 200.000), genoeg voor een
  vergadering van zes uur.
- De knop verschijnt zodra `ASSEMBLYAI_API_KEY` in Railway staat
  (`docs/OPNAME.md`).

## Pakketten: lagere regels, sponsoren openklappen — 2026-12-20

- Sponsoring → Pakketten: de regels zijn lager. Wie het pakket heeft, de plek
  op de website en wat de sponsor krijgt staan achter één knop
  (*3 sponsoren en details*). Die knop was niet aan te klikken: een tik opende
  het pakket. Dat is hersteld.

## Rustiger startscherm van Backstage — 2026-12-20

- Het startscherm van Backstage volgt het korte menu: zeven regels in plaats
  van veertien. Wat bij een onderdeel hoort staat als knopje eronder
  (Activiteiten bij Taken, Vrijkaarten bij Sponsoring, Programma, Bands en
  Shots bij Showdagen, Besluiten bij Overleg, Inrichting en Bezoekersapp bij
  Beheer). Alles blijft met één tik bereikbaar.

## Stagepartner en tekst onder het logo — 2026-12-20

- Een pakket of deal kan op de website nu ook **Stagepartner** zijn, boven
  Hoofdsponsor. Onder het logo van een stagepartner of hoofdsponsor staat wat
  hij is; bij de deal vul je een eigen tekst in, zoals *Mainstage-partner*.
- De lijst voor de website (`/api/sponsoren.json`) heeft daardoor een
  categorie `stage` erbij en per sponsor een `label`. De code op de website
  (`[koz_sponsoren]`) toont beide met `categorie="stage,hoofd"`.
- De zes logo's die eerder niet landden omdat de relatie anders heet dan in
  de sponsormap (onder andere Robs menswear en Garage van de Weijer) staan er
  nu bij.

## Sponsorlogo's zichtbaar op de website — 2026-12-20

- De website (koz-festival.nl) mag de sponsorlogo's uit de app nu ook echt
  tonen. De app verbood andere sites om zijn plaatjes te laden; alleen voor
  het sponsorlogo zelf is dat opgeheven. De rest van de app blijft dicht.

## Korter menu, Showdagen en sponsoren per pakket — 2026-12-20

- Het menu van Backstage is korter. **Taken** heeft Activiteiten als tabblad
  erbij. **Overleg** bundelt Vergaderingen en Besluiten. **Showdagen** bundelt
  Draaiboek, Programma, Bands en Shots en effecten. **Bezoekersapp** staat voor
  een beheerder onder Beheer. Alle schermen en adressen blijven bestaan.
- Een regel in het draaiboek heeft een **soort**: draaiboek, programma of shot.
  Programma toont per dag de optredens en wat er verder op het terrein
  gebeurt; Shots en effecten toont de momenten voor fotografen en techniek en
  is af te drukken. Het draaiboek zelf blijft alles tonen.
- Sponsoring → Pakketten laat per pakket zien **welke sponsoren het hebben**,
  met een link naar de deal en of het nog een voorstel is.

## Sponsorlogo's vanzelf op de website — 2026-12-20

- Elk pakket heeft een **plek op de website**: Hoofdsponsor, Goud, Zilver, Brons
  of niet. De bestaande pakketten zijn ingevuld zoals de brochure het zegt.
  Een deal vanaf € 2.500 (zonder tickets) is altijd Hoofdsponsor; per deal kun
  je afwijken.
- Is een deal toegezegd en heeft de relatie een logo, dan staat het logo op
  koz-festival.nl/sponsors in die categorie. Valt de deal af, dan is het weg.
- De website haalt de lijst op bij `/api/sponsoren.json` op het bezoekersadres:
  alleen naam, website en logo.
- De logo's van 33 sponsoren van 2027 zijn ingeladen uit de sponsormappen van
  2027, 2026 en 2025 (migratie `sponsoring.0012`). Wie al een logo had, houdt
  het eigen logo.

## WeFact nagelopen met de documentatie ernaast — 2026-12-17

- **Geen tweede factuur door Loskoppelen.** Weigerde WeFact de toegang, dan zag
  de app het concept aan voor weggegooid. Nu moet vaststaan dat het weg is.
  Tikken twee mensen tegelijk op Loskoppelen en Versturen, dan blijft een
  verstuurde factuur aan de deal.
- Een factuur waarvan het antwoord verloren ging, vindt de app terug op het
  kenmerk.
- Een gecrediteerde of vervallen factuur kan los van de deal.
- "Verstuurd" staat er alleen nog als WeFact dat meldt.
- "Jansen B.V." vindt ook de bestaande klant "Jansen": geen tweede klant.
- Nieuwe klanten krijgen geen "de heer" meer en komen niet op de lijst voor
  mailings.
- De btw-berekening hangt niet meer af van de instellingen in WeFact.
- De uurlijkse controle blijft onder de limiet van WeFact.
- `scripts/wefact_proef.py`: een proef van begin tot eind, alleen voor een
  ontwikkelomgeving.

## Sponsoring: dubbelen herkennen en samenvoegen — 2026-12-17

- **Inlezen uit Excel vraagt bij dubbelen.** Zelfde naam of een naam die
  erop lijkt: per regel kies je overslaan, samenvoegen, vervangen, gegevens
  overnemen, of toch een andere sponsor. Voorstel is steeds het
  voorzichtigste; een deal met een factuur houdt zijn pakketten. Dubbel in
  hetzelfde bestand: overslaan of samenvoegen met de eerdere regel.
  *Vervangen* laat verkochte tickets staan; *Overnemen* zet de stand nooit
  terug.
- **Dubbele relaties samenvoegen.** Nieuw scherm *Dubbele relaties* (melding
  op Relaties): kies welke relatie blijft; deals verhuizen mee en twee deals
  in één editie worden één deal (hetzelfde pakket telt één keer, uitgegeven
  vrijkaarten blijven uitgegeven). Twee verschillende WeFact-klanten worden
  niet samengevoegd; bij namen die alleen op elkaar lijken staat niets
  vooraf aangevinkt.
- Samenvoegen vanaf een relatie werkt nu ook als beide een deal in dezelfde
  editie hebben (eerst weigerde de app dat).

## Blok 7: databaserol, controle op GitHub, opruimen — 2026-12-16

- **Beperkte databaserol (S13).** Na de migraties verbindt de app op Railway
  als `koz_app`: het auditlog alleen lezen en aanvullen, de sleuteltabel
  dicht. Eerst een inlogtest; lukt die niet, dan start de app als eigenaar
  met een waarschuwing in het log. Noodknop `KOZ_APP_ROL=0`. De
  achtergrondtaken zijn eigen processen en zien de URL van de eigenaar niet
  meer.
- **Ankerpunt in de bucket (S13).** Het ankerpunt van de auditketen staat in
  de bucket en overleeft een herstart. Een onbereikbare bucket is geen breuk,
  en twee workers tijdens een uitrol geven geen vals alarm.
- **Controle op GitHub (S11).** Elke push: lint, migraties, tests. Elke
  maandag: bekende lekken in de onderdelen.
- **Eén startstap (S14).** De eenmalige stappen draaien in één proces
  (`koz_eenmalig`); een mislukte stap houdt de rest niet tegen. De
  documentatie van de eigen server staat in `docs/archief/`.
- **Urenschermen opgesplitst (C8).** `uren/views.py` (7100 regels) is het
  pakket `uren/views/`, per onderwerp; niets aan de werking veranderd.
- **Drukte (S12).** Eén service blijft; meting en plan voor de proef in april
  in `docs/RAILWAY.md`, met `scripts/belasting_bezoekers.py`.

## Uitloop en podiumcode eruit, geheime code STROOM — 2026-12-16

- De uitloop per podium (Drukte, "Loopt een podium uit?") is weer weg: die
  wordt niet gebruikt. Ook het label "15 min later" in de app. "Over 12 min"
  bij wat straks begint blijft.
  Een verschoven act geeft weer bij elke tijdwijziging een tweede herinnering,
  zoals vóór 13 december.
- De podiumcode van de speurtocht is weer weg: er wordt niets omgeroepen. De
  gouden kroon krijg je nu als je robot af is.
- De geheime code van het voorbeeld is STROOM (zes letters, één per bord) in
  plaats van ROBOT. Een speurtocht met nog het onveranderde voorbeeld gaat
  vanzelf mee.
- Migratie: ja (`bezoekers.0012_zonder_uitloop_en_podiumcode`). Terug naar
  een eerdere versie: eerst `migrate bezoekers 0011`.

## Speurtocht uitgebreid en podium loopt uit — 2026-12-13

- **C17 Speurtocht "Bouw de robot".** Per bord een *Tip voor de ouder*
  (ingeklapt onder de opdracht). Kinderen kleden hun robot aan zodra de kop er
  is: kleur plus pet, zonnebril of strik. Met de nieuwe *Podiumcode*, die het
  kinderpodium omroept, verdient een kind een gouden kroon (voor elk niveau,
  geen voorwaarde voor het diploma). Het diploma kan als plaatje worden
  bewaard of gedeeld, zonder de code voor de beloning. De robot zegt iets bij
  de kroon (ingesproken).
- **C18 Wat speelt er nu.** Loopt een podium uit, tik dan op Drukte hoeveel
  minuten in totaal (*Op tijd* tot 60). De tijden in de app schuiven mee met
  een label "15 min later", de act die al speelt blijft op Nu staan, en de
  herinnering komt op de nieuwe tijd. De volgende dag staat alles vanzelf weer
  op tijd. Op Nu staat bij wat straks begint ook hoe lang het nog duurt.
- Migratie: ja (`bezoekers.0011_uitloop_oudertip_podiumcode`).

## Bericht aan crew, jouw seizoen en foto's van de opbouw — 2026-12-13

- **S6 Bericht aan crew.** Onder Planning › *Bericht* stuurt een beheerder een
  bericht aan de hele crew of aan wie er op een bouwdag komt (ook via
  *Bericht* bij een dag onder *Wie komt*). Het staat meteen in de app, met een
  pushmelding; met *Ook per mail* gaat het binnen een paar minuten ook per
  mail. Onder het formulier staat wat er verstuurd is en hoeveel mails er weg
  zijn.
- **C10 Jouw seizoen.** Onder *Mijn uren*: hoeveel uur je dit seizoen
  meebouwde en op hoeveel dagen, met een plaatje om te delen of te bewaren.
- **C12 Foto's van de opbouw.** Tabblad *Foto's*: zet foto's en filmpjes bij
  een bouwdag. Ze gaan rechtstreeks naar de opslag; de locatie gaat uit
  foto's. Je eigen foto's kun je verwijderen, beheerders alles. Staat pas aan
  als de opslag (Railway-bucket) is gekoppeld.
- Pushmeldingen gaan sneller weg (30 per minuut in plaats van 10).
- Nieuwe afhankelijkheid: `boto3` (opslag).
- Migratie: ja (`uren.0066_crewbericht_fotos`).

## Weekoverzicht, vergaderagenda en vraag het de app — 2026-12-13

- **C13 Weekoverzicht.** *Mijn week* toont ook de deadlines van anderen deze
  week en nieuwe inschrijvingen voor klussen. Elke maandagochtend krijgt de
  organisatie een melding "Je week", en per mail als er mail is ingesteld
  (staat standaard aan; uitzetten onderaan *Mijn week*).
- **C14 Agenda maken.** Onder *Vergaderingen* zet *Agenda maken* de agenda
  voor de volgende keer klaar: open punten, acties en deadlines. Vul hem zelf
  aan; *Laten ordenen* laat de AI er een volgorde met tijden van maken. Opslaan
  maakt de nieuwe vergadering, met de agenda om af te drukken.
- **C16 Vraag het de app.** Zoek in gewone taal in besluiten, vergaderingen en
  taken van alle edities ("wat hebben we besloten over het vuurwerk?"). Met
  *Vraag het de AI* komt er een kort antwoord met de bronnen erbij. Ook als
  zoekveld op Start van Backstage.
- Migratie: ja (`festival.0021_weekoverzicht_agenda`: agenda bij een
  vergadering, instelling voor de weekmail; `festival.0022_zoekindex`:
  zoekindexen op besluiten, vergaderingen en taken).

## Wanneer kun je, klussen op Start, agenda en podium — 2026-12-12

- **Wanneer kun je** is rustiger: per week één kaart met een regel per
  bouwdag. *Hele week* zet de hele week op de hele dag, *Wissen* maakt hem
  leeg. *Eet je mee?* verschijnt
  pas bij een dagdeel waar het bij past: lunch bij de ochtend of de middag,
  avondeten bij de middag of de avond. Het veld voor een opmerking of
  dieetwens is weg (bestaande opmerkingen worden bij de volgende wijziging
  leeg); *Wie komt* toont alleen nog de namen.
- **S9** Klussen met plek staan bovenaan Start (hoogstens drie), met
  *Inschrijven* in één tik; wie al ingeschreven is, ziet ze daar niet meer.
- **C1** Agenda: onder *Wanneer kun je* maakt een vrijwilliger een eigen
  agendalink. Zijn bouwdagen en de klussen waarvoor hij is ingeschreven komen
  dan vanzelf in zijn telefoonagenda. *Nieuwe link* maakt de oude ongeldig,
  *Ontkoppelen* stopt hem. De link (`/agenda/<code>.ics`) werkt zonder
  inloggen; we bewaren alleen een hash van de code.
- **S10** Het podium van een optreden staat op één plek: bij Bands kies je
  uit de podia van de bezoekersapp, en een wijziging komt ook in de
  timetable (en andersom).
- Migratie: ja (`festival.0020_agenda`: tabel voor de agendalinks).

## Bouwdagen: wie komt en wie eet mee — 2026-12-12

Uit de review van december 2026 (keuzes van de eigenaar, S1 en C2).

- **S1** De dienstplanner is weg: geen rooster, geen CSV-import, geen dag
  kopiëren, geen dienstoverzicht om af te drukken en geen *Inplannen* meer.
  De beheerder zet bouwdagen klaar en ziet wie er komt. Planning heeft nu twee
  tabbladen: **Wie komt** en **Bouwdagen**; het menu Planning en het
  beheeroverzicht gaan naar *Wie komt*. *Komende week* op het beheeroverzicht
  toont de bouwdagen met hoeveel mensen komen en mee-eten. Op het startscherm
  van een vrijwilliger staan zijn eerstvolgende bouwdagen in plaats van *Je
  diensten*; *Mijn rooster* onder Mijn uren is weg. Oude diensten blijven als
  geschiedenis in de database staan; diensten die nog moesten komen zijn bij
  de migratie geannuleerd, zodat ze de werkplek bij het klokken niet meer
  sturen. Het signaal *buiten het rooster* (en `RISK_UNPLANNED_MIN_COUNT`) is
  vervallen. Een oude bladwijzer naar het rooster komt bij *Wie komt*.
- **C2** Mee-eten: lunch is er op elke bouwdag, avondeten alleen als de
  bouwdag *Er is avondeten* heeft (in het auditlog van de bouwdag). Een
  vrijwilliger kiest per bouwdag onder *Ik eet mee* lunch en, op zo'n dag,
  avondeten; dat kan pas als hij een dagdeel heeft gekozen en verdwijnt als
  hij de dag wist. Zet de beheerder het avondeten uit, dan vervallen die
  keuzes. De opmerking is ook voor een dieetwens. *Wie komt* toont per
  bouwdag in grote cijfers hoeveel mensen komen, lunchen en blijven eten,
  daaronder voor de kok wie mee-eet met de dieetwens erbij, en per dagdeel
  wie er komt. Geblokkeerde accounts tellen nergens mee.
- Migratie: ja (`0065_bouwdag_maaltijden`: `BuildDay.dinner`,
  `Availability.lunch` en `Availability.dinner`, alle drie standaard uit; diensten na het moment van migreren krijgen
  `cancelled_at`).

## Pushsleutel als variabele herkend — 2026-12-12

- Bij het opstarten op Railway telt een VAPID-sleutel die als variabele is
  gezet als dezelfde sleutel als de kopie in de database, ook als Railway de
  laatste regelovergang weghaalt. De kopie in de database wordt dan
  verwijderd. Andere sleutels moeten letterlijk gelijk blijven.
  Migratie: geen.

## Opruimen, privacy en bevestiging bij berichten aan bezoekers — 2026-12-12

Uit de review van december 2026 (keuzes van de eigenaar per nummer).

- **S8** "Rekeningnummer verplicht" stuurt een vrijwilliger niet meer van
  elke pagina weg. Alleen de eigen tegoeden en downloads wachten erop; Start
  en Klokken tonen een melding om het in te vullen.
- **S3** Eén woord per ding: het auditlog onder Instellingen heet **Logboek**,
  een opbouwlijst heet overal **checklist**.
- **S5** **Vergoedingen** staat als tabblad onder Beheer › Tegoeden (niet meer
  onder Inrichting). Het adres blijft hetzelfde.
- **M3** Een pushbericht aan bezoekers, de noodmelding en de app open of dicht
  zetten vragen de schermvergrendeling van je toestel als je er een hebt
  gekoppeld. De vraag vooraf noemt het aantal telefoons.
- **M4** Privacy: de bezoekersapp heeft onder Info › Jouw gegevens een
  privacytekst. De crewpagina noemt de diensten die we gebruiken (Railway,
  Anthropic, WeFact, de pushdiensten) en de vergaderingen.
- **M5** Bewaren: artiestengegevens, riders, notulen, reacties, bijlagen bij
  taken en vrijkaarten met een naam blijven 2 jaar na de laatste editie
  (`PRIVACY_ORG_RETENTION_YEARS`); contacten en sponsorrelaties zonder deal 2
  jaar na de laatste aanpassing. Onder Inrichting › Bewaren staat wat ouder
  is, met de namen van de contacten (Bewaren per stuk) en een knop Opruimen.
  Deals blijven (boekhouding). Migratie: geen.
- **C6** Het auditlog bewaart geen ingetypte gebruikersnaam bij een mislukte
  login meer (wel het account als dat bestaat) en geen besluitteksten (wel de
  titel en een vingerafdruk). Oudere gebeurtenissen houden hun tekst.
- **C9** `/healthz` noemt de auditketen en tijdstippen niet meer; een
  externe monitor ziet alleen status, database en worker. De Backstage-app op
  het beginscherm opent `/`, zodat ieder op zijn eigen startscherm komt.
- Back-ups: Railway maakt nu elke dag, week en maand een back-up van de
  database (ingesteld in het dashboard, geen code).

## Vergaderingen met notulen en AI-voorstel — 2026-12-09

Op verzoek van de eigenaar. Migratie: `festival` 0019.

- **Vergaderingen** op Backstage: per vergadering datum, onderwerp en de
  notulen of een geplakte transcriptie (Teams, Zoom, telefoon). Zichtbaar voor
  de hele organisatie; de tekst blijft bewaard tot je hem verwijdert.
- **Laten uitlezen**: de AI-dienst stelt besluiten, acties en open punten voor.
  Bij een actie vult hij de persoon (alleen iemand uit de organisatie) en de
  deadline in als die genoemd worden. Je past aan, vinkt af en kiest
  Overnemen; daarvoor wordt niets opgeslagen.
- Acties worden taken onder Vooraf (met melding), besluiten komen bij
  Besluiten; beide verwijzen naar de vergadering.
- Het overzicht begint met **Van de vorige keer**: de open punten van de
  laatste vergadering en de acties uit vergaderingen die nog niet klaar zijn.
  Op een vergadering zelf staan de open punten van de vorige.
- Twee keer overnemen maakt geen dubbele besluiten, taken of meldingen; wat
  niet overgenomen kon worden, meldt de app.
- Deadlines ver voor of na de vergadering neemt de app niet over (leesfout).
- Besluiten tonen uit welke vergadering ze komen (zonder extra
  databasevragen).

## Beheer naar Backstage — 2026-12-09

Op verzoek van de eigenaar (passkeys optie A). Migratie: `uren` 0064.

- **Beheer** (Overzicht, Planning, Crew, Tegoeden, Uitbetalen, Instellingen,
  Apparaten), **Vergoedingen** en de **controlerondes** staan op Backstage.
  Oude links gaan vanzelf door. In de crew-app blijven klokken, uren,
  activiteiten, checklists afvinken, inloggen en toestel koppelen.
- **Passkeys** gelden voor het gedeelde domein (`PASSKEY_RP_ID` =
  `koz-festival.nl`), zodat de bevestiging ook op Backstage werkt. Bij de
  overstap worden de oude passkeys ingetrokken; iedereen koppelt één keer
  opnieuw. Tot dan vragen beheeracties (bij optioneel beleid) geen
  bevestiging, dus beheerders koppelen direct opnieuw.
- Op het startscherm van Backstage staat Controle voor wie controleert.
- Na een adreswissel tellen oude passkeys niet meer als "eerder gekoppeld":
  koppelen kan direct, zonder herstel via een beheerder.
- Zolang `PASSKEY_RP_ID` Backstage niet dekt, blijft beheer op het
  crew-adres; uitrollen en de variabele zetten kan in elke volgorde.
- Wie alleen aanwezigheid controleert, komt op Backstage alleen bij de
  rondes.
- Links voor buiten de app (uitnodiging, wachtwoordlink, kiosk, poster,
  NFC-sticker) wijzen altijd naar het crew-adres.
- Backstage-menu: kopje Beheer en Controle; in de onderbalk staat voor een
  beheerder Beheer op de plek van Kaarten.

## Activiteiten met inschrijven — 2026-12-09

Op verzoek van de eigenaar. Migratie: `festival` 0018.

- **Activiteiten**: naast de bouwdagen zet de organisatie op Backstage een
  klus open met datum, tijd, plek en hoeveel mensen er nodig zijn
  (bijvoorbeeld: 5 januari panelen maken, 5 mensen).
- Vrijwilligers schrijven zich in de crew-app in (Mijn uren, Activiteiten)
  en zien wie er nog meer komt. Is het vol, dan komen ze op de wachtlijst en
  schuiven ze vanzelf door als er plek vrijkomt; ze krijgen dan bericht.
- Afmelden kan altijd. De organisatie kan iemand afmelden of de activiteit
  weghalen; wie zich inschreef, hoort het.
- Bij openzetten kun je het aan alle vrijwilligers melden (staat aan).
- Verandert de dag, tijd of plek, dan hoort iedereen die zich inschreef het.
- Wie stopt (account geblokkeerd of verwijderd), houdt geen plek bezet.
- De avond ervoor (vanaf 17:00) een herinnering aan wie meegaat.
- Herinneringen (ook die van taken) gaan niet meer 's nachts: tussen 22:00 en
  08:00 wacht `festival_herinneringen` tot de ochtend.
- Taken: "zonder verantwoordelijke" op Mijn week telt alleen Vooraf.

## Taken in drie fases — 2026-12-09

Op verzoek van de eigenaar. Migraties: `festival` 0016 (fase bij een taak,
soort bij een checklist) en 0017 (de lijst Na het festival wordt de fase Na
afloop).

- **Vooraf, Bouw en breek, Na afloop.** De taken van de organisatie staan in
  drie tabbladen naast Mijn week. Vooraf is de actielijst (met eigen lijsten
  en categorieën), Na afloop wat er na het festival nog moet.
- **Taken staan op Backstage.** Mijn week, Vooraf en Na afloop zijn verhuisd
  van de crew-app naar Backstage; een oude link gaat vanzelf mee.
- **Bouw en breek: checklists in de crew-app.** Opbouwlijsten heten nu
  checklists en zijn er voor de opbouw of de afbraak. De rider van elke band
  staat erbij als checklist (voor wie de bands mag zien). Klaarzetten gebeurt
  op Backstage; in de crew-app vink je af.
- **Na afloop**: taken komen elk jaar terug, met de deadline twee weken na
  de laatste showdag. Heeft niemand een taak opgepakt, dan krijgt de hele
  organisatie de herinnering. Nieuw klaargezet: Stichting Welzijnszorg (foto
  en artikel van de KOZ Kids-middag delen en de factuur van € 7.500 sturen).
- Riderregels staan niet meer tussen de gewone taken.

## Riders uitlezen, bedrijfsgegevens opzoeken, gebruiksgemak — 2026-12-08

Op verzoek van de eigenaar. Migraties: `sponsoring` 0009 (telefoon bij een
relatie) en 0010 (logo in de bezoekersapp bij elk pakket uit).

**AI-koppeling (Claude, `festival/ai.py`).** Staat uit tot de variabele
`ANTHROPIC_API_KEY` in Railway is gezet. Nieuwe afhankelijkheid: `anthropic`.

- **Rider uitlezen**: bij een band, onder Rider en bijlagen. De dienst leest
  de pdf's en foto's (ook gescande) en stelt de riderregels voor per soort:
  eten en drinken, kleedkamer, techniek, overig. De organisatie vinkt aan wat
  klopt; pas na Overnemen worden het riderregels.
- **Gegevens opzoeken**: bij een relatie. De dienst zoekt op internet adres,
  KvK- en btw-nummer, website, mailadres en telefoon en zet die in de lege
  velden. Er wordt niets opgeslagen voordat iemand Opslaan kiest.
- Hoogstens twintig verzoeken per account per uur (`RATE_LIMIT_AI_CALL`); het
  model is in te stellen met `ANTHROPIC_MODEL`.

**Gebruiksgemak.**

- Backstage heeft een **startscherm** met alle onderdelen; Start staat in de
  onderbalk en het menu. De tweede rij tabbladen is daar weg.
- De onderbalk van de crew-app noemt de klokknop **Klokken** in plaats van Uren.
- Sponsoring: de knop Facturen heet **Instellingen**, en elk scherm heeft zijn
  eigen titel (Deals, Pakketten, Ticketsoorten, Relaties, Instellingen).
- **Zoeken** in Vrijkaarten (met de knop Nog niet uitgegeven) en in Bands.
- Na het toevoegen van een riderregel sta je weer bij het formulier.
- De **sponsoren van de editie staan vanzelf in Contacten** (uit Sponsoring,
  Relaties); een relatie heeft daarvoor een telefoonnummer gekregen.
- Het logo in de bezoekersapp staat bij elk pakket **uit**, tot je het aanzet.

## Deal: tickets in een eigen blok, sponsor zoeken — 2026-12-08

Op verzoek van de eigenaar. Geen migraties.

- Op de dealpagina staan **Tickets** in een eigen blok onder wat de sponsor
  doet: de vrijkaarten die de pakketten geven (daar aan te passen) en de
  tickets die erbij komen. Vrijkaarten staan niet meer als subregel bij een
  pakket en niet meer bij Gegevens. Gratis toegevoegde tickets komen bovenop
  het aantal van de pakketten.
- **Nieuwe deal**: Sponsor is een eigen zoeklijst (typen filtert, tikken
  kiest). Staat de naam er niet bij, dan kies je *Nieuwe sponsor aanmaken* en
  verschijnen pas dan contactpersoon en e-mail.

## Review: beveiliging en snelheid — 2026-12-08

Uit een kritische review van de drie apps. Geen migraties.

- Een sessie van Backstage geldt alleen op Backstage. Haar cookie op het
  crew-adres aanbieden logt niemand in en levert geen nieuw kaartje op.
- Versturen van facturen aanzetten vraagt het wachtwoord; raden wordt nu
  geremd zoals bij inloggen (tien pogingen per kwartier).
- Een nieuwe klant in WeFact wordt alleen gekoppeld op exact dezelfde naam;
  een factuur voor een net gekoppelde of aangemaakte klant gaat nooit in
  hetzelfde verzoek de deur uit.
- Op Railway staat HSTS standaard op een jaar, ook zonder de variabele.
- Een status zetten leest de deal eerst opnieuw (vergrendeld), zodat wat
  WeFact intussen zette niet ongezien wordt overschreven.
- De Excel-import zoekt relaties in één keer op in plaats van per regel.
- Bij een deal *gegevens aanvullen* voor de factuur brengt je terug naar de
  deal.

## Sponsoring: tickets per soort, klant vanzelf in WeFact — 2026-12-08

Migraties `sponsoring.0006` tot en met `0008`. Op verzoek van de eigenaar.

- **Ticketsoorten** (Sponsoring, Tickets): KOZ Kids kind en ouder, KOZ Cantus,
  KOZ Tribute, KOZ Festival en KOZ Weekender met hun gewone prijs inclusief
  btw. De early-birdprijzen van de website zijn één keer ingelezen; KOZ Kids
  staat op nul tot iemand de prijs invult.
- **Tickets bij een deal**: kies een soort en het aantal, tegen de gewone
  prijs, met een kortingspercentage of gratis. Gratis tickets zijn
  vrijkaarten en staan meteen bij hun soort op de lijst.
- **Vrijkaarten** verdeel je over ticketsoorten in plaats van showdagen; wat
  er stond is omgezet.
- **Nieuwe deal**: Sponsor is een zoekveld; een naam die er nog niet is wordt
  een nieuwe sponsor. Het overzicht begint met de grote knop *Nieuwe deal*;
  de lijst met pakketten staat alleen nog bij Pakketten.
- **Klant in WeFact**: een sponsor die daar nog niet staat, wordt bij de
  eerste factuur vanzelf aangemaakt. De app vraagt daarvoor adres, postcode,
  plaats en e-mail bij de relatie.
- Nieuwe status **Factuur in concept**, vanzelf zodra het concept in WeFact
  staat. Verstuurd en betaald haalde de app al elk uur op.
- Pakketten tonen *2 vrij · 0 van 2 verkocht* of *Uitverkocht*.

## Partnerlogo's uit Sponsoring — 2026-12-07

Migraties `sponsoring.0004` en `0005`, `bezoekers.0010`. Op verzoek van de
eigenaar: logo's op één plek bijhouden.

- De bezoekersapp heeft een tegel **Mede mogelijk gemaakt door** op Nu,
  onderaan Info en op het bedankscherm. Hoofdsponsors staan groot bovenaan;
  een tik opent de website.
- Het logo en de website staan bij de **relatie** in Sponsoring. Per
  **pakket** kies je of het recht geeft op een logo in de app (nee, ja, groot);
  per deal kun je afwijken. Een toegezegde deal staat er vanzelf in, een
  afgevallen deal is er vanzelf uit. Zonder logo staat een sponsor er nog
  niet.
- Een logo uploaden zet *logo ontvangen* bij de deal aan.
- De losse lijst Partners onder Bezoekersapp is nu een overzicht van wat er
  in de app staat. Wat erin stond is overgenomen als relatie; zo'n partner
  staat pas weer in de app met een toegezegde deal.
- Begin: pakketten in de groep Hoofdsponsor staan op groot, pakketten met
  "logo" in de tegenprestaties op ja. Pas het aan bij Pakketten.

## Riders zijn taken — 2026-12-07

Migraties `festival.0013` tot en met `0015`. Op verzoek van de eigenaar.

- Een riderregel is nu een taak bij de act, in de algemene categorie
  **Riders**. Hij staat dus ook bij Taken, met toewijzen, deadline, reacties
  en bijlagen. Bij de band blijft de afvinklijst zoals hij was: *geregeld* zet
  de taak op bezig, *klaar* rondt hem af.
- Bestaande riderregels zijn omgezet: de hoeveelheid staat achter de titel
  ("Bier · 2 kratten"), de opmerking is de toelichting, en geregeld/klaar is
  de status geworden. Wie een regel als geregeld afvinkte wordt niet meer
  apart bewaard; wie hem afrondde wel.
- Verandert de dag van een band, dan schuiven de riderregels mee. Verdwijnt
  de band, dan ook zijn riderregels.

## Review van de drie apps: fouten, snelheid en beveiliging — 2026-12-06

Migratie `sponsoring.0003`. Een kritische review van de crew-app, de
bezoekersapp en Backstage/Sponsoring; hieronder wat is aangepast. Wat bewust
is blijven liggen staat in `docs/KOZ.md` (Nog open, review van 6 december).

**Klokken wacht nergens meer op**

- Verzoeken aan WeFact (factuur maken, versturen, stand ophalen, relaties
  ophalen) lopen niet meer binnen de centrale vergrendeling. Een trage
  boekhouding hield daarvoor al het klokken en elk formulier op.
- Hetzelfde voor foto's en pdf's bij taken, lijsten en bands (het verkleinen
  gebeurt vooraf, de grenzen worden daarna opnieuw geteld), voor feedback en
  de enquête van de bezoekersapp, en voor het lezen van een tegoed.
- Het beheeroverzicht rekent alleen nog op het tabblad Overzicht; de
  startschermen verversen minder vaak en niet als het scherm uit staat.

**Sponsoring en facturen**

- Vóór elk verzoek aan WeFact legt de app vast dat er een verzoek loopt. Een
  dubbele tik, een tweede tabblad of de uurlijkse taak maakt of verstuurt
  daardoor nooit een tweede factuur, ook niet als het antwoord verloren ging.
  Bij een onbekende afloop zegt de deal dat en gebeurt er niets vanzelf; na
  nakijken in WeFact kies je *Opnieuw mogelijk maken*.
- *Loskoppelen* van een conceptfactuur die in WeFact is verwijderd; een
  verstuurde factuur wordt nooit losgekoppeld. Met een factuur of een lopend
  verzoek liggen de regels vast en kan de deal niet weg.
- Alle debiteuren worden opgehaald, ook als WeFact minder per pagina geeft dan
  gevraagd. Een antwoord zonder factuur telt als onbekende afloop.
- Omzet per pakket telt aantal × prijs; vrijkaarten waar al iets op is
  ingevuld verdwijnen niet meer als een deal even terug naar voorgesteld gaat.
- Excel inlezen: namen worden vergeleken zonder leestekens en rechtsvorm, een
  pakketnummer telt alleen als de naam ook klopt, rare getallen geven geen
  foutpagina meer.

**Crew-app**

- Rekeningnummer: een beheerder die zelf een nummer invulde en het daarna
  afkeurde, kon het bij een tweede poging zelf goedkeuren. Dat kan niet meer.
- Een verwijderd account kan niet meer worden geactiveerd of een nieuw
  wachtwoord krijgen. Het bankbestand wordt niet meer geleverd aan een andere
  website die ernaar verwijst. IBAN's met controlegetal 00, 01 of 99 worden
  geweigerd. Vreemde cijfertekens in formulieren geven geen foutpagina meer.
- Op Railway staan beveiligde cookies en de doorverwijzing naar https aan, ook
  als de variabelen ontbreken.
- Een groot verzoek zonder geldige inlog wordt geweigerd vóór het wordt
  ingelezen, ook op de routes voor foto's.
- `koz_passkeybeleid` met een vertypt adres trekt geen toestellen meer in.
- Vergoedingen: opnieuw ophalen van de bedragen gooit een bevestiging niet
  meer weg; een afbouwdag die terugkomt, telt weer mee.
- Herinneringen voor taken: alleen afgevinkt als er echt iets is verstuurd, en
  opnieuw voor wie de taak overneemt. Bij het verwijderen van een account
  wordt de naam alleen als heel woord uit het logboek gehaald.
- Formulieren in een venster sturen hun knop weer mee; een foutmelding van de
  server komt bij het formulier te staan in plaats van te verdwijnen.

**Bezoekersapp**

- Kwam het nieuwe pakket op een traag netwerk te laat, dan zag de app een
  noodmelding pas bij de volgende ronde (tot vier minuten). Nu meteen.
- Logo's van partners en de foto na afloop blijven bewaard voor gebruik zonder
  netwerk; `push.js` ook.
- Een telefoon die nog een net verborgen dag meestuurt, kan zich weer
  aanmelden voor meldingen.
- Een act die na middernacht begint en na 05:00 eindigt, eindigt niet meer
  vóór hij begint; een dag die 's ochtends sluit, sluit de ochtend erna.
- De foto na afloop en een partnerlogo mogen even groot zijn als elke andere
  foto (12 MB); een half teken in feedback geeft een nette weigering.

## Backstage: de organisatie op een eigen adres — 2026-12-06

Migratie `festival.0012`. Zie `docs/BACKSTAGE.md`. Staat uit tot de variabele
`BACKSTAGE_HOST` is gezet; tot dan verandert er niets.

- **Twee adressen.** De crew-app houdt uren en taken (Start, Klokken, Mijn
  uren, Taken, Opbouw, Beheer). Sponsoring, Vrijkaarten, Contacten, Draaiboek,
  Bands, Bezoekersapp, Besluiten en Inrichting staan op Backstage, met een
  eigen menu. Oude links gaan vanzelf naar het goede adres.
- **Eén keer inloggen**, op het crew-adres. De overstap naar Backstage gaat
  met een ondertekend kaartje: één minuut geldig, één keer te gebruiken, alleen
  in de browser die de overstap begon, alleen voor een actief organisatielid.
  Geen gedeeld cookie. Afmelden op het ene adres meldt ook het andere af.
- De sessie op Backstage leeft zolang de sessie op het crew-adres bestaat
  waarmee ze is gemaakt: een ander die daar inlogt, neemt Backstage niet over.
- **Sessiecookie alleen van het eigen adres** (`__Host-sessionid`, in
  productie). Na deze uitrol logt iedereen één keer opnieuw in.
- **Versturen van facturen aanzetten vraagt het wachtwoord** van de beheerder;
  een sessie die open is blijven staan is niet genoeg. De koppeling met WeFact
  volgt geen doorverwijzingen.
- De rooktest (`scripts/smoke.py`) ziet zelf of Backstage aan staat en loopt
  dat adres dan mee na.

## Sponsoring: versturen standaard uit — 2026-12-06

Migratie `sponsoring.0002`.

- **Versturen vanuit de app staat uit** tot een beheerder het aanzet
  (Sponsoring, Facturen). Tot dan maakt de app alleen conceptfacturen in
  WeFact; versturen doe je daar. Geen knop, en een nagemaakt verzoek wordt
  geweigerd. De instelling voor facturen is alleen nog door een beheerder te
  wijzigen; de organisatie ziet haar wel.
- De sleutel van WeFact gaat alleen naar een adres van WeFact zelf.

## Sponsoring en vrijkaarten, lijst Na het festival — 2026-12-06

Op verzoek van de eigenaar: de sponsoradministratie uit Excel de app in.
Nieuwe Django-app `sponsoring/`, migratie `sponsoring.0001`; zie
`docs/SPONSORING.md`. Alleen voor de organisatie (module Organisatie).

- **Pakketten** per editie (nummer, groep, bedrag, tegenprestaties,
  vrijkaarten, aantal beschikbaar), over te nemen van een vorige editie. De
  twintig pakketten uit de brochure van 2027 staan klaar
  (`koz_sponsorpakketten_2027`, één keer).
- **Relaties** uit WeFact (alle debiteuren); een relatie uit de Excel wordt op
  naam gekoppeld als dat eenduidig is, anders met de hand.
- **Sponsordeals**: een sponsor met een of meer pakketten, maatwerk en
  bijgekochte tickets. Bedrag en vrijkaarten komen uit het pakket en zijn per
  regel aan te passen. Exclusief btw: 21%, tickets 9%. Status voorgesteld,
  toegezegd, factuur verstuurd, betaald of afgevallen.
- **Factuur in WeFact** vanaf toegezegd: met de knop (concept, of maken en
  versturen) of vanzelf bij de toezegging (instelling onder Facturen,
  standaard handmatig). Elk uur haalt `sponsoring_facturen` op of een factuur
  verstuurd of betaald is. Sleutel in `WEFACT_API_KEY`; zonder sleutel werkt
  de rest gewoon. Nog niet tegen het echte WeFact gedraaid.
- **Overzicht**: toegezegd, betaald, openstaand, nog te factureren,
  voorgesteld, en per pakket verkocht, in voorstel en nog vrij.
- **Vrijkaarten** (eigen tab): lijst per categorie (algemeen, sponsoring,
  vrijwilligers), te verdelen over de showdagen en af te vinken. Een
  toegezegde deal met vrijkaarten staat er vanzelf op. Alleen registratie.
- **Inlezen uit Excel**: het oude sponsoroverzicht in twee stappen (bekijken,
  bevestigen); twee keer inlezen geeft geen dubbelen, er komt geen factuur.
- **Takenlijst Na het festival** met als eerste punt foto's delen met ASML
  (`koz_na_het_festival`, één keer); deadline twee weken na de laatste showdag.
- **Review vóór de uitrol** (zie `docs/SPONSORING.md`, Veilig factureren): een
  verloren antwoord van WeFact verstuurt een factuur niet twee keer; vanzelf
  versturen alleen als het totaal in WeFact klopt met de deal; geen factuur
  voor een deal die afviel of die je nieuw aanmaakt; de uurlijkse controle
  draait een handmatige status niet terug en stopt na vijf fouten; minder
  vrijkaarten dan verdeeld zet de verdeling terug; een pakket van € 0 in de
  Excel blijft € 0.
- Rooktest en poort kennen de nieuwe routes en tests.

## Bezoekersapp: fiets of auto met gps, robotstem — 2026-12-02

- **Fiets of auto met de gps** in plaats van een pin op de plattegrond (de
  parkeerplaatsen liggen erbuiten): "Mijn fiets staat hier" bij
  Bereikbaarheid en onder de kaart, met een notitie en "Loop erheen" naar
  Apple Kaarten of Google Maps. De plek blijft op de telefoon.
  `Permissions-Policy` staat de locatie alleen op de app-pagina toe. De tip
  in de tekst Bereikbaarheid is mee veranderd (alleen waar hij nog letterlijk
  stond).
- **Fix**: met een bewaarde fiets of auto startte de app niet meer
  (`VEHICLES` werd gebruikt voor het bestond). Een oude kaartpin vervalt.
- **Robotstem**: de zinnen van de speurtocht zijn opnieuw ingesproken door een
  vocoder (mix "vocoder-dik", `scripts/stem_piper.py`); nieuwe sleutel
  `koz-stem2:` zodat telefoons de nieuwe bestanden halen.

## Bezoekersapp: na afloop, partners, route, fiets of auto — 2026-12-02

Op verzoek van de eigenaar. Migratie `bezoekers.0009`.

- **Bedankscherm na het festival** (Nu en `#/bedankt`, scherm *Na afloop*):
  een foto, tekst, knoppen voor voorverkoop, vrijwilliger worden en de
  nieuwsbrief (alleen die met een adres) en aftellen naar de volgende editie.
- **Mini-enquête over het hele festival**: een cijfer en tikken wat er top
  was en wat je miste; geen vrije tekst, dus alleen cijfers. Anoniem via
  `POST /api/enquete` (nieuwe schrijfroute, met limiet en plafond), 30 dagen
  open. De dag na de laatste dag om 12:00 één pushvraag, tegen te houden bij
  Meldingen. Uitkomst onder Feedback, *Het hele festival*.
- **Partners**: logo en website, klein onderaan Info en op het bedankscherm.
- **Bereikbaarheid**: knoppen Route (kaartenapp, adres in te stellen onder
  Teksten) en 9292; de tekst kreeg fiets en trein erbij
  (`koz_bezoekersapp_bereikbaarheid`, één keer, alleen als hij nog de oude
  opzet was).
- **Fiets of auto op de kaart**: tik aan waar hij staat (alleen op de
  telefoon); na sluiten wijst Nu ernaar.

## Klokknop-uren: alleen uitzonderingen beoordelen — 2026-12-02

Met de grote klokknop klokt straks bijna iedereen; elke registratie langs een
beheerder sturen werd bij honderd vrijwilligers een dagtaak. Migratie `0063`.

- **Vanzelf goedgekeurd**: uren die met de klokknop in én uit zijn geklokt,
  keurt de app bij het uitklokken goed (`services.manual_clock_approval`).
  Goedkeurder is geen mens: `approved_by` blijft leeg en het auditlog krijgt
  `entry.auto_approved` met regel `handmatig_zonder_uitzondering`. FB-002
  (niemand keurt zijn eigen uren goed) blijft dus gelden.
- **Uitzonderingen blijven staan**, met het aandachtspunt erbij in *Te
  beoordelen*: een dienst boven 12 uur of een dag boven 16 uur, veel meer uren
  dan de rest van de crew die dag (boven 2× de mediaan én mediaan + 3 u) of
  die week (2× én + 12 u), en wie de afgelopen 30 dagen afgewezen uren had.
  Een vergelijking telt pas vanaf vijf anderen. Een bestaand aandachtspunt
  (bijvoorbeeld niet aangetroffen) gaat altijd naar beoordeling. Drempels in
  `RISK_PEER_*` en `RISK_REJECTED_LOOKBACK_DAYS`.
- **Instelling** *Klokknop-uren automatisch goedkeuren* onder Tegoeden →
  Seizoensinstellingen. Standaard uit; de migratie zet haar aan voor de
  bestaande installatie (KOZ).
- **Meldingen**: na inklokken alleen *Je bent ingeklokt.*; na uitklokken
  *… staat erbij.* als het is goedgekeurd, anders *klaar voor beoordeling*. De
  uitleg achter de ? op Klokken volgt de instelling.
- Nieuwe tests in `uren/tests/test_klokknop_uitzonderingen.py`; die en twee
  bestaande klok-tests draaien nu mee in `scripts\koz_check.ps1`.

## Start: klokken in één tik, taken direct bij de hand — 2026-12-01

Inklokken vanaf Start ging via vijf stappen (Start, Inklokken, Klokken,
Scannen, camera, Bevestigen). Geen migratie.

- **Grote klokknop op Start**: één tik klokt in of uit, je blijft op Start.
  Ingeklokt wordt het blok donker met de lopende teller. Het gaat via
  `manual_clock_action`, dus de uren zijn handmatig en gaan zoals altijd naar
  beoordeling; scannen bij een klokpunt kan nog via *Liever scannen bij een
  klokpunt*. Zonder vingerafdruk (KOZ: passkeys optioneel) is het een gewone
  POST zonder omweg; vraagt het beleid er wel een, dan blijft die vraag.
  `manual_clock_action` gaat terug naar een meegestuurde `next` op deze site.
- **Klokken**: dezelfde grote knop bovenaan in plaats van de uitklapper *Geen
  QR-scherm in de buurt?* met een bevestigingsvenster; *Scan om in te klokken*
  staat eronder, *Uren achteraf doorgeven* ernaast, uitleg achter de ?.
- **NFC-sticker en QR-code**: zonder vingerafdruk verstuurt de bevestigpagina
  zichzelf, dus tikken of scannen is genoeg. De knop blijft staan als
  terugval zonder JavaScript; met vingerafdruk blijft de tik nodig.
- **Mijn taken op Start**: tellers *te laat*, *deze week* en *mee bezig*,
  afvinken met een duidelijke knop, een rode streep bij wat te laat is, en een
  veld *Nieuwe taak voor mij*. Snel toevoegen meldt nu *Toegevoegd: …*, ook
  op het takenscherm.
- **Snel naar**: de losse linklijsten op Start zijn tegels geworden (Mijn
  week, Alle taken, Draaiboek, Contacten, Besluiten, Mijn uren,
  Beschikbaarheid, Tegoeden, Check, Beheer). De kop is lager, zodat de
  klokknop zonder scrollen in beeld staat.
- **Takenscherm**: *Van mij / Iedereen / Klaar* staat bovenaan; in de
  algemene weergave staan de categorieën in het menu naast *Indelen* (binnen
  een lijst houden ze hun eigen rij). De taken beginnen een rij hoger.

## Bezoekersapp: review en security — 2026-12-01

Drie reviews naast elkaar (security, app, server); alles wat klopte is
opgelost. Migratie `bezoekers.0008`.

- **Pushbericht kwam als "Er is nieuws in de app"**: de feed werd per proces
  onthouden, en het versturen gebeurt in een ander proces dan de webserver.
  `/api/meldingen.json` wordt nu nergens meer onthouden (`no-store`).
- **Abonnementen verdwenen na 120 dagen**, ook als de telefoon net nog
  bijwerkte (`update()` zet `auto_now` niet). Wie nu meldingen aanzet, was
  ze eind maart kwijt geweest.
- **Nep-aanmeldingen**: naast het plafond voor iedereen samen nu ook een
  plafond per adres (100 nieuwe telefoons per uur); beide tellers staan in de
  database en gelden voor alle processen samen
  (`RATE_LIMIT_VISITOR_PUSH_NEW`, `RATE_LIMIT_VISITOR_PUSH_NEW_TOTAL`).
- **Feedback**: een plafond van 10.000 antwoorden per dag voor alle adressen
  samen; een antwoord weghalen kan alleen binnen de huidige editie.
- **Berichten**: een bericht dat meer dan een half uur over tijd is (app dicht,
  geen sleutel) gaat niet alsnog uit; alleen berichten van de huidige editie;
  tegenhouden terwijl de verzender net bezig is geeft "te laat" in plaats van
  een verkeerde status.
- **Herinneringen**: een verschoven act krijgt voor de nieuwe tijd nog één
  herinnering; het venster is 10 minuten, zodat een groot bericht ervoor ze
  niet laat vervallen.
- **Offline**: kaart, act-foto's en de stem van de robot staan in een eigen
  cache die een nieuwe versie van de app overleeft.
- **Speurtocht**: de camera blijft niet meer hangen na de app even weg te
  hebben gehad, en gaat uit bij opnieuw tekenen; de app tekent de speurtocht
  niet opnieuw bij nieuwe inhoud; de robot praat niet door op andere schermen
  en valt op een iPhone buiten een tik terug op de stem van de telefoon.
- **Verder**: een kapotte waarde in de opslag laat de app niet meer leeg; het
  agendabestand vouwt op bytes (emoji en é blijven heel); het liedboek blijft
  na middernacht tijdens de cantus; een onbekend lied houdt het scherm niet
  aan; een melding opent ook het goede scherm in een venster dat de service
  worker nog niet bedient; een act met een podium dat niet meer bestaat staat
  onder Overig.

## Bezoekersapp: speurtocht leeft, liedboek, per podium, feedback — 2026-12-01

- **Scannen op de iPhone**: de app gebruikt de scanner van de crew-app
  (qr-scanner, MIT), met een eigen decoder in een worker waar Safari geen
  BarcodeDetector heeft. Alleen de app-pagina krijgt `worker-src 'self' blob:`;
  scanner en worker staan offline klaar.
- **Robots meenemen**: Safari en de app op het beginscherm bewaren apart. Onder
  Spelers kopieer of deel je je robots als code of link (`#/robot/mee/…`);
  overnemen voegt alleen toe en controleert alles. Tip in Safari om eerst de
  app op het beginscherm te zetten; `navigator.storage.persist()`.
- **De robot komt tot leven**: per onderdeel een animatie (antenne, ogen, hart,
  zwaaiende armen, dansen), een tekstballon bij start, onderdeel, fout, hint en
  oplossing, en hij stelt zelf de opdracht. Ingesproken met Piper (stem "pim",
  CC0) als mp3 in `bezoekers/static/bezoekers/stem/`, gemaakt met
  `scripts/stem.mjs`; zonder bestand de stem van de telefoon. Stem aan/uit.
  Woordantwoorden mogen één tikfout hebben.
- **Liedboek**: nieuwe soort tekst onder Teksten; in de app onder Info en op
  een cantusdag als snelknop, met zoeken, grote letters en het scherm aan
  (Wake Lock). Migratie `bezoekers/0006`. Maximaal 150 teksten.
- **Per podium op Nu**: op een dag met meer podia per podium wat nu speelt en
  wat erna komt.
- **Feedback na een dag**: een kwartier na sluiten een pushmelding "Hoe vond je
  …?" (staat bij Meldingen, tegen te houden), en drie dagen een kaartje op Nu.
  Cijfer en twee korte teksten, anoniem naar de nieuwe route
  `POST /api/feedback` (limiet `RATE_LIMIT_VISITOR_FEEDBACK`). Beheer onder
  Bezoekersapp, Feedback. Na 400 dagen weg. Migratie `bezoekers/0007`.
- **Ontwikkelserver**: de logfilter liep vast op runserver (socket in plaats
  van request).

## Bezoekersapp: hulpteksten ingevuld — 2026-12-01

- **Geen [haken] meer**: EHBO, Hulp nodig?, Kind kwijt? en Is er een garderobe?
  noemen alleen wat zeker is (EHBO en garderobe staan op de kaart, bij nood een
  medewerker of beveiliger, 112 bij levensgevaar, lockers via de ticketshop).
  Een infostand of garderobeprijs staat nergens en wordt dus niet genoemd.
  `koz_bezoekersapp_hulpteksten` (startscript, één keer: auditregel
  `bezoekers.auto_help_texts_2027`) vult ze in productie in en maakt ze
  zichtbaar, alleen waar nog haken stonden.

## Bezoekersapp: timetable per podium, kaart — 2026-12-01

- **Timetable per podium**: op een dag met meer podia (vrijdag twee, zaterdag
  vier) staat de lijst per podium in een eigen blok, niet door elkaar. Een rij
  podiumknoppen laat één podium zien, ook in het blokkenschema.
- **Mainstage vooraan**: `koz_bezoekersapp_podia` (startscript, één keer:
  auditregel `bezoekers.auto_stages_2027`) zet de volgorde Mainstage, KOZ
  Harder, KOZ Groove; daarna geldt wat het beheer instelt. Nieuwe podia uit
  `koz_bezoekersapp_teksten` krijgen meteen die volgorde.
- **Kaart**: het kaartje van een aangetikte plek ligt nu onderin óp de kaart,
  met een sluitknop. Eerst stond het onder de kaart en viel het op een telefoon
  buiten beeld.

## Bezoekersapp, stap 4: meer te doen en te weten — 2026-11-30

Uitgebreid op basis van wat festival-apps het vaakst tonen (timetable met
favorieten en overlap, kaart met eigen pin, nu/straks, praktische info). Alles
blijft op het toestel; er is geen publieke route bijgekomen. Migratie
`bezoekers.0005`.

- **Mijn schema**: al je favorieten over alle dagen, met overlap. In je agenda
  zetten (een .ics-bestand met een herinnering een kwartier vooraf) en delen
  met je groep via een link; wie hem opent kan de acts overnemen.
- **Blokkenschema** in de timetable: een kolom per podium, met een streep op
  het moment van nu. Lijst of schema, de keuze blijft bewaard.
- **Nu**: een voortgangsbalk bij wat er speelt, je volgende favoriet, aftellen
  tot het festival (dagen, uren, minuten) en meer snelknoppen.
- **Act**: in je agenda, delen, wat daarna op hetzelfde podium speelt en wat
  er tegelijk elders is. In de lijst zijn voorbije acts gedimd en staat bij
  lopende acts "Nu".
- **Onze plek**: zet jullie ontmoetingsplek op de kaart en deel hem via een
  link. Geen live-locatie.
- **Drukte**: onder Bezoekersapp, Drukte tikt de organisatie per bar, toilet
  of attractie rustig, druk of heel druk. Bezoekers zien het 45 minuten lang
  op de kaart.
- **Noodmelding**: onder App en tellingen één bericht bovenaan elk scherm van
  de app (onweer, ontruiming), aan en uit in het auditlog. De app haalt elke
  vier minuten het pakket op zolang zij open staat.
- **Veelgestelde vragen** (in te klappen) en een **paklijst** om af te vinken:
  twee nieuwe soorten teksten. De opzet is aangevuld met de feiten van
  www.koz-festival.nl (munten, huisregels, wat niet mee mag, line-up, parkeren,
  lockers, het adres aan de Walsbergseweg). `koz_bezoekersapp_teksten` zet ze
  één keer klaar en maakt zichtbaar wat af is; wat tussen [haken] staat blijft
  verborgen.
- **Speeltijden** van KOZ-Cantus en KOZ-Tribute (www.koz-festival.nl) staan in
  de timetable: hetzelfde commando maakt de acts aan, zichtbaar, met podium
  (Mainstage, KOZ Groove). Een act die bij Bands al op die dag stond, blijft
  zoals hij was.
- **Zoeken** in acts, plekken en info.
- **Kind kwijt-kaartje** onder Hulp: naam en telefoonnummer, groot in beeld.
  Alleen op de telefoon.
- **Het echte KOZ-logo** in de kop, op het welkomstscherm, bij het laden en
  op de pagina "komt eraan".
- **Herinnering een kwartier** voor een favoriete act (was tien minuten), in
  de pushmelding en in het agendabestand.
- **Kids-tab alleen op de dag van KOZ Kids** (en als je via een bord
  binnenkomt). Daarvoor staat de speurtocht als snelknop op Nu; tab en
  snelknop verdwijnen bij de start van KOZ-Cantus. De kaart onder Info blijft,
  zodat wie nog bezig is de speurtocht kan afmaken.
- Verbeterd: twee onderdelen op één datum (KOZ Kids en KOZ-Cantus) staan nu
  in de volgorde waarin ze openen; de Kids-tab heeft een eigen icoon.
- **Plattegrond**: aparte iconen voor bars en food (en munten, toiletten,
  garderobe, ingang, EHBO, fotowand, reuzenrad, hangmatten), op naam van de
  plek; de podia staan met hun naam op de kaart.
- **Security-review**: een plafond op nieuwe pushaanmeldingen (per uur en in
  totaal), de limiet per adres telt een IPv6-aansluiting als één /64-blok,
  herinneringen gaan vóór berichten, `/api/meldingen.json` komt uit het
  onthouden pakket en wordt 15 seconden onthouden (een net verstuurd bericht
  staat er meteen in), en diep geneste JSON geeft een 400 in plaats van een
  serverfout.
- Na een review: de app tekent bij een nieuw pakket niet opnieuw terwijl je
  typt, de kaart houdt haar zoom, het blokkenschema zijn scrollpositie, open
  vragen blijven open en de paklijst springt niet terug; de veelgestelde vraag
  over privacy noemt nu ook wat er met meldingen aan naar KOZ gaat.

## Bezoekersapp, stap 3: de speurtocht — 2026-11-30

De speurtocht van KOZ Kids, "Bouw de robot" (`docs/BEZOEKERS.md`).

- Beheer onder Organisatie, Bezoekersapp, Speurtocht: posten met per niveau een
  opdracht (scannen, doen, getal, meerkeuze, woord, schuifpuzzel, memory,
  vereniging-code), een hint en een letter voor de geheime code. Met één knop
  het voorbeeld uit het ontwerp klaarzetten (zes posten, ROBOT). Migratie
  `bezoekers.0003`.
- Borden met QR-code en een stempelkaart om af te drukken.
- Beloning uitgeven bij de infostand op de code van het diploma: elke code
  krijgt er één.
- In de app een tab Kids: spelers per telefoon, scannen of de code intypen,
  de opdrachten, de robot die zich vult, de geheime code voor
  Meester-uitvinders en het diploma. Alles op het toestel en zonder netwerk;
  geen nieuwe publieke route.
- Codes van borden en verenigingen en het geheime woord staan alleen als hash
  in het inhoudspakket.

## Bezoekersapp: pushmeldingen en lettertypen — 2026-11-29

- **Pushmeldingen voor bezoekers.** In de app onder Info: "Meldingen aan".
  Een telefoon meldt zich aan met zijn pushadres, de gekozen dagen en de
  favoriete acts (migratie `bezoekers.0004`). Onder Bezoekersapp, Meldingen
  zet de organisatie een bericht klaar voor iedereen of voor één dag, meteen of
  op een tijdstip; favorieten krijgen vanzelf tien minuten vooraf een seintje.
  De push zelf is leeg: de service worker haalt de tekst op uit
  `/api/meldingen.json`, dus er gaat niets over Google of Apple. Aan- en
  afmelden (`POST /api/push`, `/api/push/stop`) zijn, naast de tellingen, de
  enige schrijfroutes op het bezoekersadres: alleen bekende pushdiensten, JSON,
  hoogstens 2 KB, limiet per adres (`RATE_LIMIT_VISITOR_PUSH`), buiten de
  domeinlock. Versturen doet `manage.py bezoekers_meldingen --lus 30` in het
  startscript, met 24 draden tegelijk.
- De pushsleutel (`VAPID_PRIVATE_KEY`) maakt `railway_secrets.py` bij de
  start zelf aan, zoals de andere sleutels. Daarmee werken ook de meldingen van
  de crew-app. `VAPID_CONTACT` is standaard het crew-adres.
- De lettertypen uit het ontwerp, Bricolage Grotesque en Inter, staan nu zelf
  gehost in de app (OFL, `bezoekers/static/bezoekers/fonts/`).

## Bezoekersapp, stap 2 — 2026-11-29

De app voor het publiek zelf, het crew-adres op een eigen domein, en passkeys
optioneel.

**Bezoekersapp** (`docs/BEZOEKERS.md`)

- De schermen Nu, Timetable (met favorieten en een waarschuwing bij overlap),
  Plattegrond (zoomen, slepen, filteren, punten aantikken), Info en Hulp.
  Offline met een service worker, installeerbaar met een manifest.
- Een schakelaar: zolang de app dicht is, ziet het publiek "komt eraan" en is
  het pakket leeg. De organisatie bekijkt intussen een voorbeeld in het beheer.
- Teksten voor Info en Hulp, te beheren onder Teksten, met een opzet om mee te
  beginnen (verborgen tot iemand ze zichtbaar maakt).
- Bij de eerste start drie vragen die je mag overslaan (postcode, groep,
  dagen) plus de leeftijdsgroep, als losse tellingen; naam en leeftijd blijven
  op het toestel. `POST /api/telling` is de enige route op het bezoekersadres
  die iets opslaat: JSON, hoogstens 1 KB, vaste waarden, limiet per adres.
- Migratie `bezoekers.0002`; nieuwe audit-acties `bezoekers.app_*` en
  `bezoekers.info_*`.
- Na de review: de voorpagina en het pakket gebruiken dezelfde onthouden
  stand (geen herlaadlus net na het openen); de service worker bewaart alleen
  de app als startpagina, wacht hoogstens 3,5 s op het netwerk, ruimt foto's
  op die niet meer in het pakket staan en wist alles als de app dicht gaat.
  Tijden zonder openingstijd en `?nu=` gaan in Nederlandse tijd.

**Crew-adres** (`docs/RAILWAY.md`)

- `CREW_HOST` en `CREW_OLD_HOSTS`: het oude Railway-adres stuurt door naar
  crew.koz-festival.nl, met pad en zoekparameters (stickers en QR's blijven
  werken). Inrichting, Beveiliging controleert de passkey-instellingen.

**Passkeys optioneel**

- Wie een passkey heeft, gebruikt hem nog voor het beleid en zijn toestellen,
  rekeningnummer en e-mailadres, en als beheerder of controleur voor
  beheeracties. Klokken blijft zonder. Wie geen passkey heeft, doet alles met
  zijn wachtwoord.
- Een nieuw wachtwoord (ook via een herstellink) of pasjeshouder worden laat
  alle passkeys van dat account vervallen: een passkey is ook een manier om in
  te loggen. Bij een nieuwe gekoppelde telefoon krijgt de eigenaar een melding.
- Verandert het adres van de app (`PASSKEY_RP_ID`), dan trekt
  `koz_passkeybeleid` de oude passkeys in (migratie `uren.0062`): ze werken
  daar toch niet meer, en anders kon niemand opnieuw koppelen.

- Nieuwe stand van het passkeybeleid, "Optioneel" (migratie `uren.0061`).
  Crew uitnodigen, klokken en beheren kan met alleen een wachtwoord; wie een
  passkey heeft, bevestigt er het beleid en zijn toestellen nog mee.
- `koz_passkeybeleid` zet productie bij de start één keer op optioneel, alleen
  als het beleid nooit is aangepast, met een regel in het auditlog.
- De welkomststap "Koppel je telefoon" blijft, maar als keuze: het mag, het
  hoeft niet, en wie het doet logt voortaan makkelijker in.
- **Inloggen met je telefoon**: op het inlogscherm, zonder gebruikersnaam of
  wachtwoord, met een gekoppelde passkey. Alleen voor actieve accounts met een
  niet-ingetrokken passkey; elke weigering geeft dezelfde melding, er is een
  limiet per adres en het komt in het auditlog (`account.passkey_login`).

## Bezoekersapp, stap 1 — 2026-11-29

De basis voor de app voor het publiek, op een eigen adres in dezelfde
installatie (`docs/BEZOEKERS.md`).

- Nieuwe Django-app `bezoekers/`: podia, publieke vermelding per act,
  openingstijden per showdag, plattegrond met punten (migratie
  `bezoekers.0001`).
- Tweede adres via `VISITOR_HOST`: daar alleen de publieke routes
  (`/`, `/api/inhoud.json`, kaart- en actafbeeldingen), alleen GET en HEAD,
  zonder cookies. Zonder `VISITOR_HOST` is de bezoekersapp niet bereikbaar.
- Beheer onder Organisatie, tab Bezoekersapp: timetable, podia, dagen,
  plattegrond, punten importeren, en een knop voor het programma van 2027.
  Niets is zichtbaar voor het publiek tot iemand het zichtbaar maakt; dat komt
  in het auditlog (`bezoekers.*`).
- Uploads: de plattegrond en de actfoto vallen onder de verzoekgrens van
  `festival/middleware.py` (één foto, 13 MB). Foto's verliezen ook hun
  commentaarveld, ook die van taken, opbouwlijsten en bands.
- De plattegrond van 2027 is getekend uit de terreintekening; de scripts staan
  in `Bezoekers app/plattegrond/` naast de repo.

Samengevoegd met koz (contacten, takenlijsten), en daarna uit de review:

- **Beveiliging:** een verzoek met een (leeg) bestand omzeilde de limiet per
  account op elke route van de organisatie die geen upload verwacht. De
  toegangscontrole telt nu bij een bestand de uploadlimiet en anders de
  schrijflimiet; de losse uploadtellingen in de views zijn vervallen.
- **Beveiliging:** zonder sessie geldt overal de verzoekgrens van 2 MB; alleen
  ingelogde accounts mogen grote uploads sturen.
- De kale 405 van het bezoekersadres krijgt nu ook de beveiligingskoppen, en
  de verzoekgrens kent de routes van het juiste adres.
- Inrichting, Beveiliging meldt of de bezoekersapp aan staat en waarschuwt bij
  een verkeerde `VISITOR_HOST`.
- De rooktest (`scripts/smoke.py`) loopt ook het beheer van de bezoekersapp na,
  en met `--bezoekers <adres>` het bezoekersadres.

## [2.1.0] — 2026-11-07

Beveiliging en onderhoud: de laatste open punten uit de audit van 2 november
die "na go-live" stonden, en alles om de app zelf te kunnen onderhouden.

### Beveiliging

- **S-4:** urencorrecties, presentiecontroles en grootboekregels zijn niet
  meer te wissen met alleen de sessievlag `feestbouwers.retention_cleanup`.
  Die vlag kon ook de applicatierol zetten. De database laat nu per regel
  alleen los wat zelf minstens 364 dagen oud is of bij een oefenregistratie
  hoort, en `practice` ligt vast zodra een registratie bestaat (migratie
  `0059`). De retentie laat een registratie met een recente correctie of
  controle staan tot ook die verlopen is; een uitbetaalronde wacht op haar
  jongste boeking.
- **S-13:** mislukte inlogpogingen tellen per account én IP-adres. Wie
  andermans wachtwoord raadt, blokkeert alleen het eigen adres, niet de
  eigenaar. Een ruimere totaalgrens per account
  (`RATE_LIMIT_LOGIN_ACCOUNT_TOTAL`, standaard 50 per kwartier) vangt raden
  vanaf veel adressen op.
- Django 5.2.19 (securityrelease van 3 november 2026, onder meer
  geheugenuitputting via een base64-upload). Daarnaast cryptography 50.0.2 en
  gunicorn 26.2.0; voor de tests pytest 9.2.0, pytest-django 4.14.0 en
  Playwright 1.64.1.

### Onderhoud

- **O-13:** de twee SEPA-schema's staan in de repo (`uren/schemas`). Een build
  hangt niet meer af van iso20022.org; `scripts/fetch_sepa_schemas.py`
  controleert alleen de vastgezette checksums. `--download` haalt ze opnieuw.
- `make e2e` (`scripts/test.sh e2e`) draait de Playwright-suite in een
  wegwerpcontainer, zonder iets op de host te installeren.
- Nieuw: `docs/ONDERHOUD.md` (wat wanneer, updates, als iets rood wordt,
  hersteltest van de off-site kopie) en `CLAUDE.md` voor AI-assistenten.

### Uitrol

- Migratie `0059` wijzigt alleen triggers; er wordt geen regel aangeraakt.
  Terugdraaien kan met `migrate uren 0058`.
- Nieuwe optionele instelling `RATE_LIMIT_LOGIN_ACCOUNT_TOTAL`; zonder waarde
  geldt 50.

## [2.0.3] — 2026-11-03

### Nieuw

- `BACKUP_OFFSITE_EXTERNAL_CONFIRMED=1`: de off-site kopie gebeurt buiten de
  app (bijvoorbeeld een nachtelijke job naar Backblaze). De productiecontrole
  meldt dan niet meer dat een off-site kopie ontbreekt.

## [2.0.2] — 2026-11-03

### Nieuw

- De tekst op de poster is aan te passen (Crew → Poster → potlood): kop,
  intro, stappen en de regel onderaan, met een knop voor de standaardtekst.

### Opgelost

- Bij *Wanneer kun je?* waren *Middag* en *Avond* hoger dan *Ochtend*: de
  eerste chip kreeg een marge en de andere rekten mee. Chips rekken nu nooit
  mee met een buur.
- De knop *Toepassen* naast het linkveld op de poster was lager dan het veld.
- De UI-test controleert nu op elke pagina, ook in open sheets, dat knoppen,
  chips en velden naast elkaar even hoog zijn.

## [2.0.1] — 2026-11-03

Na een volledige screenshot- en functionele audit op productie (OnePlus Open
dicht en open, laptop, licht en donker; alle schermen en overlays, met echte
handelingen op een verse instantie).

### Nieuw

- **Uitklokken door een beheerder**: Beheer → Aan het werk → ⋯ → Nu uitklokken,
  met een reden. De uren gaan ter beoordeling. Zonder dit kon een beheerder
  iemand die vergat uit te klokken niet blokkeren en de oefenmodus niet starten.
- **Iemand zonder smartphone toevoegen**: Crew → ⋯. Maakt een account dat alleen
  met een pasje klokt, en opent daarna meteen het uitgeven van het pasje.
- **Toestelherstel**: een beheerder kan een nieuwe herstellink maken zolang de
  vorige niet gebruikt is; de vrijwilliger ziet wat te doen ("open de link die
  je van de beheerder krijgt") en kan na verlopen opnieuw hulp vragen. Iemand
  kon eerder blijvend vastlopen.
- Downloaden: één knop voor het hele seizoen in Excel; de filters staan onder
  *Zelf kiezen*. Een groepsuitnodiging is direct op de poster te zetten.

### Opgelost

- Een open ⋯-menu lag onder de knoppen van de volgende rij: een tik in het
  menu kon de uren van een ander goedkeuren.
- De kiosk was in de lichte stand van het toestel nauwelijks leesbaar; staand
  viel de QR-code buiten beeld.
- Uitleg (?) in de paginakop op een laptop liep buiten beeld.
- Een tweede scan van dezelfde code gaf een foutpagina; nu een gewone melding.
- Het signaal "tenaamstelling wijkt af" verscheen bij rekeningen die een
  beheerder had ingevuld; het zegt nu dat een tweede beheerder moet kijken.
- Een door beheer gecorrigeerde en goedgekeurde registratie werd niet gemeld.
- Een ongeldig IBAN in de welkomstwizard gooide je uit de wizard.
- Een geblokkeerd account kreeg bij inloggen de gewone foutmelding.
- Engelse browsermeldingen (passkey, push) zijn vervangen door Nederlandse.
- Tegoedsoort: enkelvoud en meervoud vult de app zelf in bij ticket, munt en
  geld; een onbekende placeholder zien alleen beheerders.
- Kleinere punten: "10 munten munten", decimale uren ("28,07 u"), bedragen
  zonder €, de knop *Check afronden* terwijl er nog mensen open staan, het
  rooster zonder lege staat, de standaardnaam van het volgende seizoen, een
  werkplek die standaard op "Bar" stond bij inplannen, meldingen op de
  inlogpagina die na vijf seconden verdwenen, en de vervaagde rand bij
  doorlopende tabbladen.
- Op een telefoon lag een geopende sheet in een lijst (zoals *Toestel
  toevoegen*) onder de navigatiebalk; de onderste knop was niet te bereiken.
- Een ⋯-menu in een lijst met één regel werd afgesneden.
- De downloadknop bij *Seizoen afsluiten* was op het smalle scherm breder dan
  het scherm.

- Een verse installatie startte niet: het init-script van Postgres gaf de
  applicatierol een leeg wachtwoord, omdat het als gebruiker `postgres` het
  secret van de app niet kan lezen. De `migrate`-service maakt de rol nu aan en
  zet het wachtwoord bij elke start gelijk; het init-script slaat een
  onleesbaar secret over. Gevonden bij het opnieuw opbouwen van productie.

## [2.0.0] — 2026-11-03

Een nieuwe interface en een app die past bij een opbouwseizoen van drie à vier
maanden in plaats van één festivalweekend. Vooraf getest met een
screenshotaudit op de OnePlus Open (335 en 680 px) en de laptop, en een
functionele doortest als vrijwilliger, controleur en beheerder.

### Interface

- Nieuw ontwerpsysteem naar Material 3 in de KOZ-kleuren (`docs/UI.md`): één
  typografieschaal met drie letterdiktes, kleuren als rollen voor licht en
  donker, lijsten, kaarten, chips, tabs, statuslabels, sheets en dialogen.
  Koppen in Rubik; Bebas alleen nog voor het merk en grote getallen.
- Navigatie per schermklasse: balk onderin (< 640 px), smalle balk links
  (640–900 px), zijbalk met beheeronderdelen (> 900 px). Een bovenbalk met
  terugpijl op elke pagina.
- Beheer per taak: Overzicht ("sinds je laatste bezoek"), Planning, Crew,
  Tegoeden en Instellingen, in plaats van de fases Voorbereiden/Tijdens/Afronden.
- Aanmaken met een zwevende knop en een sheet; aanpassen in een dialoog;
  bevestigen in een eigen dialoog met een duidelijke knop; meldingen onderin.
- Uitleg staat achter ?-knoppen in plaats van in de pagina.
- Crew: zoeken en filteren op rol, per persoon één scherm met rechten, toegang,
  uren en verwijderen. Uitnodigen via één sheet voor één persoon of een groep.
- Startscherm vrijwilliger: grote scanknop als je werkt of je dienst begint,
  anders je seizoen, je voortgang naar de volgende beloning en je komende
  bouwdagen. Mijn uren met tabbladen Uren, Tegoeden en Wanneer kun je?
- Aanwezigheidscheck: per persoon ✓ of ✗ met een tik, voortgangsbalk en
  afronden onderaan.
- Nieuwe UI-test `test_ui_consistentie.py`: elke pagina, elke rol, drie breedtes.
- *Pasjes beschrijven* gaf een JavaScript-fout (de dialoog bestond alleen op
  Klokpunten); de dialoog wordt nu door het script gemaakt.
- Na goedkeuren via de lijst verversen de tellers direct (B4).
- Uitnodigingslinks heten niet langer allemaal "Eenmalige link" (B7).


### Planning

- Bouwdagen: de beheerder zet open bouwdagen klaar, los of als reeks ("elke
  za en zo van 5 sep t/m 29 nov"), met een omschrijving en eventueel eigen
  tijden per dagdeel (standaard ochtend 09:00–13:00, middag 13:00–18:00, avond
  18:00–23:00). Eén dag aanpassen of verwijderen kan apart; alles staat in het
  auditlog onder *Bouwdagen*.
- Beschikbaarheid (optioneel): vrijwilligers kiezen per bouwdag van de komende
  acht weken ochtend, middag, avond of hele dag, met een korte opmerking. Elke
  wijziging slaat direct op (htmx), zonder JavaScript via *Opslaan*.
- Planning per week: per bouwdag en dagdeel wie beschikbaar is, wie al is
  ingepland en de bezetting. *Inplannen* maakt een dienst met de tijden van
  het dagdeel en dezelfde controles als het rooster; de vrijwilliger krijgt de
  melding "Je bent ingepland op …" (nieuw meldingtype *Ingepland*).
- Rooster per week (`?week=2026-W45`, standaard de huidige week, of *Alles*),
  gegroepeerd per dag met het aantal diensten en mensen per werkplek.
- Nieuwe dienst: *Herhaal wekelijks tot en met*; botsende weken worden
  overgeslagen en gemeld.
- Dag kopiëren met datumvelden in plaats van een tekstveld met komma's. Een
  herhaalde kopie toont niet langer een groene "0 diensten gekopieerd." naast
  de waarschuwing.
- Een dienst in het verleden aanmaken geeft een waarschuwing.
- Startscherm: de komende diensten (tot tien) en een samenvatting van de
  ingevulde beschikbaarheid zijn beschikbaar voor *Mijn rooster*.
- Bij het verwijderen van een account verdwijnt ook de opgegeven
  beschikbaarheid.

### Uren en seizoen

- **Bewezen uren keuren vanzelf goed.** In én uit bij een klokpunt (kiosk-QR,
  pasje of NFC) zonder aandachtspunt: goedgekeurd bij het uitklokken, met een
  auditregel `entry.auto_approved` zonder actor. Langer dan
  `AUTO_APPROVE_MAX_HOURS` (12 u) of boven het dagmaximum krijgt het
  aandachtspunt *langer dan een normale dienst*; een QR-venster met meer
  accounts dan één scherm aankan krijgt *meerdere accounts op dezelfde
  QR-code*. Uit te zetten onder Beheer → Seizoen. Goedgekeurde uren kunnen
  achteraf worden afgewezen.
- **Urenperiode heet seizoen.** Start en Mijn uren tonen standaard het
  seizoenstotaal in plaats van *deze maand*; vorige seizoenen blijven
  alleen-lezen te kiezen onder Mijn uren (na een reset leek de geschiedenis
  leeg). Afgesloten seizoenen krijgen een naam (`HoursSeason`).
- **Seizoen afsluiten** (`/beheer/seizoen/`): checklist met lopende en te
  beoordelen uren, niet uitgereikte of uitbetaalde tegoeden en de laatste
  export; afsluiten met bevestiging en passkey via dezelfde reset als
  *Alle urentellers op nul*. Daar ook naam en einddatum van het seizoen.
- **Start voor vrijwilligers**: seizoenstotaal, voortgang naar de volgende munt
  of het volgende ticket ("Nog 12 u tot Weekendticket"), de komende vijf
  diensten en `scan_prominent` (ingeklokt of een dienst binnen ±1 uur). Geld
  staat alleen op Tegoeden.
- **Beheeroverzicht "sinds je laatste bezoek"** (`uren/overview.py`): te
  beoordelen, signalen, aanmeldingen en herstelverzoeken met wat er nieuw is,
  plus aan het werk, lopende checks, bouwdagen van de komende week en het
  seizoenstotaal. `User.admin_overview_seen_at` houdt het bezoek bij.
- **Uitnodigingslinks**: een algemene link loopt tot een gekozen datum (hoogstens
  zes maanden, standaard het einde van het seizoen of 120 dagen) in plaats van
  vast dertig dagen; een persoonlijke link blijft 48 uur, met hoogstens
  veertien dagen.
- **Correctie door beheer** kiest de uitkomst: goedkeuren, beoordeling open
  laten of afwijzen.
- Beoordelen toont per registratie de opmerking van de vrijwilliger, de tijden
  vóór en ná de laatste wijziging en de aandachtspunten.
- Een zelf ingevoerde registratie van meer dan twaalf uur vraagt eerst om
  bevestiging.
- Migratie `0056_uren_seizoen`.

### Opgelost

- B5: afwijzen gaf geen bevestiging.
- B6: een aanwezigheidscheck afronden gaf geen bevestiging.
- B8: de tegel *niet aangetroffen* telde elke waarneming ooit; nu alleen
  registraties die nog lopen of op beoordeling wachten.
- B9: een ongeldig IBAN gaf twee meldingen ("klopt niet" en "Vul een
  rekeningnummer in").
- B10: het activiteitenlog toonde ruwe sleutels zoals *platform · branding
  updated*; elke actie heeft nu een Nederlands label, bewaakt door een test.
- B11: zelf ingevoerde uren sloegen de automatische pauzeregel over.
- B12: een export met *vanaf* na *tot en met* sprong naar /beheer/ en verloor
  de filters; nu blijft het downloadpaneel open met de fout bij het veld.
- B13: een controleur zonder vrijwilligersrol kreeg een leeg startscherm; Start
  en Mijn uren gaan nu naar de check.
- Een dubbele scan binnen een minuut maakte een goedgekeurde registratie van
  0 minuten; de registratie blijft nu lopen en de scan wordt gelogd.
- Na het uitklokken stond er "Je bent nog niet ingeklokt" onder *Je dienst nu*;
  nu "Uitgeklokt om 17:02".
- *Annuleren* bij het aanpassen van uren ging naar Klokken in plaats van naar
  Mijn uren.
- Beoordelen toonde bij uren over middernacht geen einddatum.
- De uitnodigingspagina zei "Na activatie kun je…" terwijl het account meteen
  actief is.
- Wachtwoordherstel sprak de lezer aan met "Uw"; nu overal "je", met een eigen
  onderwerpregel en de platformnaam in de e-mail.
- De oefenmodus startte zonder bevestiging en de tekst sprak van "een kleine
  groep", terwijl hij voor het hele platform geldt.

### Tegoeden

- Uitreiken kan nooit meer dan er openstaat. 999 munten uitreiken bij 60
  verdiend gaf een negatief saldo; nu zegt de app "Er staat nog 60 munten
  open; meer uitreiken kan niet." De controle zit onder de domeinlock in
  `payouts.record_handout`, niet alleen in het formulier.
- Geld kan niet meer worden uitgereikt; dat gaat alleen via een
  uitbetaalronde. De keuzelijst bij uitreiken toont alleen munten, tickets en
  eigen eenheden.
- Een nieuwe tegoedregel staat uit tot je hem aanzet, zodat eerst de
  voorwaarden erbij kunnen. Bestaande regels blijven zoals ze zijn. Nieuw:
  *Aanzetten*/*Uitzetten* in het menu van een regel.
- Nieuwe uitkering: *per gewerkte dag met minstens X uur*. Telt per lokale
  kalenderdag (een dienst over middernacht voor beide dagen met zijn eigen
  deel), met afronding per dag, *Hoogstens*, geldigheid en verbruik zoals bij
  de andere uitkeringen. Uitleg: "3 gewerkte dagen van ≥ 4 uur × 2 munten".
- Jaarmaximum per persoon per kalenderjaar voor een tegoedsoort in geld,
  bijvoorbeeld de belastingvrije vrijwilligersvergoeding. Wat erboven uitkomt
  wordt niet verdiend ("begrensd op jaarmaximum"), en een uitbetaalronde
  betaalt nooit meer dan het maximum min wat er in het jaar van de
  uitvoerdatum al is uitbetaald.
- Speciale dagen kunnen een reeks zijn: weekdagen, van/tot en dagelijkse
  tijden, ook over middernacht. Voorwaarden over uren gelden per keer;
  regels binnen een reeks rekenen per keer. Losse speciale dagen werken als
  voorheen.
- De omschrijving op het afschrift is standaard "Vrijwilligersvergoeding
  {platform} {jaar}" (bijvoorbeeld *Vrijwilligersvergoeding KOZ Crew 2026*) in
  plaats van "Vrijwilligersvergoeding periode 1 - naam". `{periode}` betekent
  nu platform en jaar; langer dan 140 tekens wordt op een woordgrens
  ingekort. Een omschrijving die nog op de oude standaard stond, wordt bij de
  migratie omgezet.
- Mislukt het vastleggen van een uitbetaalronde door één rekening, dan noemt
  de melding de persoon.
- Migratie `0055_credits_seizoen`.

## [1.14.1] — 2026-11-03

Gemeten op de OnePlus Open: 335 px breed dichtgevouwen, 680 px opengevouwen.

### Indeling

- De grens tussen telefoon en tablet ligt op 640 px in plaats van 720 px.
  Opengevouwen (680 px) krijgt daarmee echte tabellen en twee kolommen;
  dichtgevouwen (335 px) houdt kaarten en de tabbalk.
- Beheer → Afronden → Per persoon scrolde tussen 640 en 720 px 16 px zijwaarts
  door vaste minimale kolombreedtes; de kolommen zijn nu flexibel.
- Saldo per soort: vier getalkolommen met een lange eenheid
  ("0,0 consumptiebonnen") passen op 680 px door iets kleinere getalcellen
  tussen 640 en 900 px.

### Tests

- 335×746 en 680×732 doen mee in de tests voor zijwaarts scrollen en
  tabelbreedte.

## [1.14.0] — 2026-11-02

Screenshotaudit op de OnePlus Open (dicht 372–412 px, open 840 px) en de
desktop, in licht en donker, met de UI-afspraken van Burrow en Stemspel als
maat. De afspraken staan nu in `docs/UI.md`.

### Indeling

- Drie schermklassen: telefoon (< 720 px) met tabbalk en kaarten; opengevouwen
  of tablet (720–900 px) met tabbalk, echte tabellen en twee kolommen; laptop
  (> 900 px) met een zijbalk links.
- Klokken en Mijn uren in twee kolommen vanaf 720 px.
- Paginakop met `‹ Ouder` boven de titel in plaats van "Terug naar …"-knoppen.

### Lijsten en knoppen

- Per rij één actie plus een `⋯`-menu: uren beoordelen, herstelverzoeken,
  Mensen & toegang (rechten in het menu), rooster, klokpunten, pasjes,
  tegoedsoorten, -regels en speciale dagen, aanwezigheidschecks.
- Eerst de lijst, aanmaken achter een kleine `+`-knop; bij een fout staat het
  formulier open.
- Verwijderen en intrekken rood omlijnd; uitgeschakeld overal grijs.
- Op de telefoon compacte lijsten (naam, één metaregel, actie) in plaats van
  een label/waarde-kaart per kolom.
- Beheer: één rij tellers, menu *Alle onderdelen*; tabbladen met korte namen
  die zijwaarts schuiven in plaats van af te breken.

### Tekst en details

- Uitleg van meer dan één zin achter een `i`; lange uitlegkaarten inklapbaar.
- Labels zonder dubbele punt, geen kapitalenlabels, titels zonder punt.
- Grote getallen met de eenheid in gewone letters ("6 u" in plaats van "6 U").
- Keuzelijsten tonen de naam in plaats van de gebruikersnaam.
- Afdrukknop op poster en dienstoverzicht; kleur- en bestandsveld in de
  huisstijl; kiosk in het merkroze.
- Op de telefoon stond het actiepaneel van een account achter de tabbalk
  zonder dat verder scrollen hielp; het staat nu in de pagina.
- Tabellen passen weer op 820 en 1024 px (lange eenheden mogen afbreken).

### Functionaliteit

Niets is weggevallen: `test_ui_inventory` vergelijkt per rol elke link, elk
formulier, veld en elke knop met gedrag met de vastgelegde lijst.

## [1.13.0] — 2026-11-02

Nieuwe huisstijl en telefoonindeling, de verbeterpunten uit de beoordeling van
2 november en de code-audit van dezelfde dag (`docs/AUDIT_20261102.md`).

### Huisstijl en indeling

- KOZ-huisstijl: crème en dieppaars uit het logo, roze-rood als actiekleur,
  Bebas Neue en Rubik (zelf gehost, OFL). Donker volgt nog steeds het systeem.
- Op de telefoon een menubalk onderin (Klokken, Mijn uren, Check, Beheer, Ik)
  in plaats van het uitklapmenu; de scanknop staat binnen bereik van de duim.
- **Klokken** toont alleen dienst, status en de scanknop; **Mijn uren** is een
  eigen pagina met totalen, registraties, speciale dagen en downloads.
- Welkomststappen voor de eerste keer: beginscherm, passkey, rekeningnummer.
- Beheer ingedeeld naar fase: Voorbereiden (checklist, oefenmodus, poster),
  Tijdens, Afronden. Alle oude panelen en links (`?deel=`) werken nog.
- Kiosk: "Open de app, tik op Scan, richt op deze code".
- Een A4-poster "Eerste keer crew?" met QR-code naar een uitnodiging.
- Eigen logo en app-pictogram uploaden onder Platform.
- Eén datumnotatie ("za 14 jun, 18:00") in schermen, signalen en meldingen.
- `uren/tests/test_ui_inventory.py` bewaakt dat elke link, elk formulier, elk
  veld en elke knop met gedrag uit de oude interface bereikbaar blijft per rol.
  Bewust verplaatst: het periodefilter (van Klokken naar Mijn uren).

### Nieuwe functies

- Rooster importeren uit CSV (eerst controleren, dan alles of niets), een dag
  kopiëren naar andere dagen, en een printbaar dienstoverzicht per persoon.
- Oefenmodus: een generale repetitie met de echte kiosk die niet meetelt en
  na afloop wordt gewist.
- Melding aan de vrijwilliger bij automatisch uitklokken, met link om de
  eindtijd aan te passen.
- QR-respijt van 3 s (`QR_GRACE_SECONDS`) en een compacte QR-code (58 in plaats
  van ~240 tekens) die grover is en sneller scant.

### Audit 2 november 2026

- Functiescheiding bij geld: geen correctie, uitreiking of rekeningakkoord op
  het eigen account zolang er een andere beheerder is; een rekeningnummer dat
  een beheerder voor een ander invult, wacht op een tweede beheerder.
- Een controleur controleert zichzelf niet meer in een aanwezigheidscheck.
- Andere beheerders krijgen een melding bij wijzigingen in beheertoegang; wie
  een herstellink maakte, keurt het passkeyherstel van dat account niet goed.
- Een tenaamstelling buiten het Latijnse schrift blokkeert niet langer de hele
  uitbetaalronde; correcties met meer decimalen dan de soort worden geweigerd;
  "uitgevoerd" kan pas na het downloaden van het bankbestand.
- `EMAIL_TIMEOUT` (10 s), tmpfs voor `/tmp` in de back-upcontainer.
- Pillow 13.0.0 en pyasn1 0.6.5 (bekende kwetsbaarheden in 12.3.0 en 0.6.4).
- QR-code: alleen de canonieke base64-spelling wordt geaccepteerd.
- Op de telefoon staat het actiepaneel van een account in de pagina; onderaan
  de lijst viel het achter de tabbalk.
- `make disaster-restore`: noodherstel naast de bestaande database, met
  omwisselen; getest tegen een wegwerpdatabase.
- `deploy.sh` weigert een werkboom met niet-gecommitte wijzigingen en bewaart
  het vorige image als `:vorige`.

### Migraties

`0053` (oefenmodus, meldingssoorten) en `0054` (logo) voegen alleen kolommen
met een databasestandaard toe. De oude code draait er tijdens de uitrol op door.
Terug naar 0052 alleen na het beëindigen van de oefenmodus.

## [1.12.0] — 2026-10-10

Afhandeling van de UI-audit (UI-FB-01 t/m 36) en de werkingsbeoordeling
(W-FB-01 t/m 20) van 9 oktober 2026. De status per bevinding staat onderaan
beide rapporten in `docs/`.

### Zomer- en wintertijd (W-FB-01)

- Handmatig ingevoerde of gecorrigeerde uren over een klokwissel kregen de
  duur op de wandklok: 29 maart 00:30–04:30 telde vier uur (werkelijk drie),
  25 oktober 00:30–04:30 ook vier (werkelijk vijf). Dat liep door in totalen,
  tegoeden en exports. Alle duren gaan nu via UTC, formulieren leveren hun
  tijden in UTC aan, en de tegoedenmotor rekent zijn vensters in UTC.
- Een tijdstip in het overgangsuur zelf blijft geweigerd, nu met een melding
  die zegt waarom.
- Migratie `0052` herberekent de opgeslagen duur van bestaande registraties
  waar die afwijkt. Afgesloten urenperioden rekenen met hun vastgelegde
  momentopname en schuiven niet mee.

### Mijn account (UI-FB-01, -02, -10, -23)

- Het uitbetaalformulier klapte vanaf 581 px in tot een veld van 31 px met
  het label over de knop. Eén kolom, knop over de volle breedte.
- Formulieren werden bij openen als lege POST getoond: in Mijn account een
  leeg e-mailveld (opslaan wiste het adres), op Platform en bij *Regel
  aanpassen* lege velden met "Dit veld is verplicht". Alleen een POST bindt
  nog een formulier.
- De melding van *Dit toestel toevoegen* staat bij die knop; actieve
  toestellen vóór ingetrokken; zonder passkey staat het koppelen bovenaan
  (W-FB-08).

### Tabellen en overige schermen

- Brede tabellen kappen niet meer af: tekst breekt af, kaartweergave tot
  900 px, en een tabel die toch scrolt toont een schaduwrand en is met het
  toetsenbord bereikbaar (UI-FB-03, -04).
- Foutpagina-icoon leesbaar, toastmeldingen boven de kop, klokpunten in één
  kolom, pasjesveld in de huisstijl, downloadknoppen binnen het paneel,
  platformformulieren in de brede kolom, één melding tegelijk op de
  telefoon, raakvlakken van 44 px ook op detailpagina's en tablet, en een
  reeks kleinere punten (UI-FB-05 t/m 36, behalve wat in de rapporten als
  *niet* staat).
- Een offlinepagina in de geïnstalleerde app, zonder persoonsgegevens
  (UI-FB-15). Manifest: achtergrondkleur gelijk aan de pagina, oriëntatie
  vrij (UI-FB-36).
- Klokken bevestigen: de knop staat op een telefoon boven de vouw (W-FB-07).

### Werking

- Naamcontrole: "S. Stal", "S.M. Stal" en "STAL S" passen bij "Sanne Stal";
  een tweede rekeninghouder valt nog steeds op (W-FB-02).
- Inklokken via de kiosk-QR krijgt de werkplek uit het rooster, net als bij
  pasjes, zodat de presentieronde op de echte werkplek de vrijwilliger ziet
  (W-FB-03).
- Een beheerder krijgt na handmatige uren niet meer "direct goedgekeurd"
  (W-FB-04).
- De QR-deadline wordt beoordeeld bij aankomst, vóór het wachten op de
  domeinlock; de kiosk haalt op trage wifi een code uit beeld die niet meer
  op tijd te scannen is; het uitbetaaloverzicht wordt buiten de lock
  opgebouwd. Het venster van 20 s is niet verruimd (W-FB-05, -06).
- Het QR-signaal is bij een aankomstpiek *aandacht* in plaats van *hoog*;
  het eerste invullen van een rekeningnummer telt niet als wijziging
  (W-FB-09).
- De worker logt elke ketencontrole en overleeft een database-uitval
  (W-FB-10, technisch deel).
- Back-ups: retentie op leeftijd én aantal (`BACKUP_RETENTION_DAYS`, 30),
  opruimen ook vóór een nieuwe back-up, en dump–compressie–versleuteling in
  één stroom zonder onversleuteld tussenbestand (W-FB-11, -12).
- Excel-export bij een volle `/tmp`: een melding in plaats van een 500;
  Gunicorn-heartbeats in `/dev/shm` (W-FB-13).
- `verify_audit` in `web` verwijst naar het ankerpunt in de worker; DEPLOY.md
  gebruikt de worker (W-FB-14).
- Lichte containerhealthcheck zonder Django (W-FB-15).
- `scripts/run_load_test.sh` draait op een wegwerp-Postgres en raakt de
  productiestack niet meer (W-FB-16).
- `CONN_HEALTH_CHECKS` aan (W-FB-18).

### Testen

- pytest 946 → 1013, Playwright 67 → 90.
- pytest: zomer-/wintertijd in maart en oktober (formulier, view,
  tegoeden, speciale dag, geldigheid, export, rooster, automatisch
  afsluiten, presentieronde, migratie), gebonden formulieren, naamcontrole,
  QR-roosterwerkplek, signalen, back-upretentie en schijfruimte,
  healthprobe, worker, QR-aankomsttijd en meldingen.
- Playwright: Mijn account op 390, 844×390, 820 en 1440 px; tabellen op
  820/1024/1440 zonder overloop; touch-targets ook op 820 px en detailpagina's;
  foutpagina-icoon, tablettabs, platformkolommen, inloglinks, voettekst,
  rondekop, klokknop, toestelblok, offlinepagina en een trage kiosk.

### Uitrollen

Gewoon `make up`: migratie `0052` (alleen data, achterwaarts een no-op) draait
mee in de `migrate`-service. Nieuw in `.env` (optioneel):
`BACKUP_RETENTION_DAYS` (standaard 30). De back-upcontainer wordt opnieuw
gebouwd (nieuw script `backup_prune.py`), en de webhealthcheck en het
Gunicorn-commando in `compose.yaml` zijn gewijzigd; `make up` haalt dat mee.
Controleer na de uitrol `docker compose ps` (web *healthy* met de nieuwe
check) en `docker compose exec worker python manage.py verify_audit`.

## [1.11.1] — 2026-10-09

### Negatieve bedragen in de CSV-export blijven getallen

- De bescherming tegen formule-injectie (FB-007) zette ook een apostrof voor een
  kaal negatief bedrag (`'-5,00`), waardoor Excel het als tekst las. Een kaal
  getal (`-?cijfers` met hooguit één decimale komma) kan geen formule dragen en
  blijft nu ongemoeid; `-1+1`, `-A1` en dergelijke krijgen nog steeds een
  apostrof.

### Halve centen ronden overal naar boven af

- De placeholder `%factor*AANTAL_UREN_GOEDGEKEURD` zonder achtervoegsel rondde
  half-naar-even af: 45 minuten × 0,3 = 0,225 werd 0,22 in de tekst, terwijl het
  saldo en `|2dec` 0,23 tonen. Nu ook 0,23.

### Een kapotte passkeyrespons is geen serverfout meer

- Afronden van een passkeyregistratie of -bevestiging met een lijst, getal of
  tekst waar een object hoort, of met een `rawId` die geen base64url is, gaf
  een 500. Het is nu een 400 met een nette melding; er wordt niets
  geregistreerd of bevestigd.

### Het auditlog noemt bij een wijziging de oude waarde

- Bij het aanpassen van een tegoedsoort, tegoedregel, speciale dag, dienst,
  QR-scherm, NFC-sticker, het passkeybeleid of een passkeyuitzondering legde
  het auditlog als ‘oud’ de nieuwe waarde vast: het formulier had die al op
  het object gezet. De oude waarde wordt nu vóór de controle vastgelegd.
  Bestaande auditregels blijven zoals ze zijn.

### Testen

- 202 tests erbij (744 → 946) op de zwakke plekken: worker en
  beheercommando's, randen van de auditketen, weigerpaden van sticker,
  kiosk-QR, pasje en passkey, een rolmatrix over alle beheer- en
  controleroutes, afronding en weigeringen bij uitbetalen en het bankbestand,
  exports en rate limits. Dekking van de app (zonder migraties) 91% → 96%;
  geen module meer onder 80%.

## [1.11.0] — 2026-10-08

Afhandeling van de code-audit van 8 oktober 2026 (FB-001 t/m FB-020). Details
per bevinding en de tests staan in [docs/AUDIT_FIXES.md](docs/AUDIT_FIXES.md).
Deze release vraagt productie-ingrepen; zie *Uitrollen* onderaan.

### Geen dubbele uitbetaling na terugdraaien

- Een teruggedraaide uitbetaalronde levert geen pain.001 meer op, ook niet
  via de URL; de poging komt in het auditlog. Als bewijs is er een
  CSV-overzicht dat bij geen bank in te dienen is (alleen de laatste cijfers
  van elk rekeningnummer).
- Het eerste ophalen van het bankbestand wordt op de ronde vastgelegd. Is het
  bestand al opgehaald, dan vraagt terugdraaien de bevestiging dat de bank het
  heeft geweigerd. Migratie `0049` vult dat moment aan uit het auditlog.

### Niemand keurt zijn eigen uren goed

- Ook een beheerder niet: uren met een aandachtspunt en alle handmatige uren
  van een beheerder gaan naar beoordeling. Goedkeuren, de bulkactie en
  *Aanpassen* weigeren eigen uren zolang er een andere actieve beheerder is.
- De enige actieve beheerder kan het met een verplichte reden; dat komt in het
  auditlog en als hoog signaal *Eigen uren zelf goedgekeurd*.

### Auditketen

- Hashversie 2 neemt ketenpositie en tijdstip mee. Bestaande regels worden niet
  herschreven; migratie `0050` verzegelt hun tijdstippen in één gebeurtenis.
- Web en worker verbinden als eigen databaserol zonder superuser; op de
  audittabel alleen lezen en toevoegen. Migraties draaien als eigenaar in de
  nieuwe eenmalige service `migrate`.
- Snoeien kan alleen nog via een databasefunctie die minstens een jaar oude
  prefixen weghaalt; de oude sessievlag werkt voor de audittabel niet meer.
- De worker controleert de keten elk uur tegen een extern ankerpunt en meldt
  een ingekorte of herschreven keten via de webhook, de logs, `/healthz` en een
  rode balk in beheer.

### NFC-stickers

- Lag een sticker langer dan `NFC_TAP_FRESH_MINUTES` (120) stil, dan krijgt de
  registratie het aandachtspunt *NFC-tap na een lange stilte*: een uitgelezen
  URL kan zo lang hebben klaargelegen.
- In én uit via een sticker keurt alleen nog automatisch goed met een
  presentieronde ertussen; anders wacht hij zonder aandachtspunt op de
  bulkactie.
- Twee nieuwe signalen. Het restrisico staat in DESIGN.md.

### Afhankelijkheden en build

- Django 5.2.18 (securityrelease van 6 oktober). De poort meldt voortaan ook
  een nieuwere Django-patch die nog niet in de advisorydatabase staat.
- Android: Kotlin-plugin 2.4.21 (CVE-2026-53914), AGP 9.4.1, Gradle 9.8.0,
  core-ktx 1.19.1 (compileSdk 37, targetSdk blijft 35), een Gradle-wrapper met
  checksum, afhankelijkhedenverificatie en een gecontroleerde
  commandline-tools-zip. Geen nieuwe gesigneerde APK; versionCode blijft 3.
- Containers hebben geheugen-, CPU- en procesgrenzen; web, worker en migrate
  draaien alleen-lezen; de back-upcontainer heeft geen capabilities. Gunicorn
  start zonder beheersocket.
- Een optionele off-site kopie van de back-up met rclone, uit tot er een
  bestemming is gekozen.

### Kleinere punten

- Exports beschermen ook tegen tab, CR en volle-breedtetekens als
  formulevoorvoegsel.
- De CSP staat geen inline stijlen meer toe; tekstkleuren zijn classes met een
  eigen variant in het donkere thema.
- Bevestigingsvragen tonen namen als "Anne-Marie van 't Hof" gewoon.
- Uitklokken met een pasje na handmatig inklokken heet "Pasje", niet
  "QR-scherm".
- Elk bedienbaar element haalt 44×44 op een telefoon; contrast op de kiosk en
  in de badge *Lopend* haalt AA; het rooster heeft geen dubbele id's meer; de
  merklink heet zoals hij eruitziet.
- Datums als "7 okt 2026"; geen meldingenstrook boven de klokactie en op
  foutpagina's.
- Twee timingafhankelijke browsertests en een test die `gunicorn` op PATH
  verwachtte, zijn stabiel.

### Uitrollen

Niet alleen `make up`. In deze volgorde, met de stappen uit DEPLOY.md:
databaserol aanmaken en rechten zetten (*Databaserollen*), de map voor het
ankerpunt van de auditketen maken (*Auditketen*), `POSTGRES_APP_USER`,
`POSTGRES_APP_PASSWORD_PATH` en `AUDIT_CHECKPOINT_DIR` in `.env` zetten en
`WEB_BIND_IP`/`WEB_PORT` eruit halen. Migraties `0049`–`0051` zijn
achterwaarts te draaien.

## [1.10.1] — 2026-09-27

### Autorisaties blijven ingetrokken

- Uitnodigingen, beheerresetlinks en NFC-insteltokens verliezen blijvend hun
  geldigheid als hun uitgever wordt geblokkeerd, gedegradeerd of verwijderd.
  Deblokkeren of opnieuw promoveren laat oude links niet herleven.
- Alle wachtwoordwijzigingen trekken losse resetgrants atomair in. E-mailherstel
  hercontroleert het token onder dezelfde transactievergrendeling als
  beheerherstel, zodat gelijktijdige resets elkaar niet kunnen overschrijven.

### Alleen deelnemers aan een bankronde krijgen een snapshot

- Een lege of mislukte uitbetaalronde zet geen waarderingsbeleid vast. Bij een
  geslaagde ronde worden alleen werkelijk betaalde accounts vastgezet.
- Geblokkeerde accounts worden niet uitbetaald. Hun aanspraken blijven bestaan,
  en niet-betaalde accounts blijven actuele waarderingsregels volgen.

### Tokens uit logs en gevoelige downloads uit caches

- Gunicorn en Django loggen vaste route-identiteiten in plaats van token-URL's.
  Ook parserfouten en Gunicorns eigen foutafhandeling worden geredigeerd.
- De SWAG-profielen bewaren routegroep, status en duur voor HTTP en HTTPS,
  zonder querystrings, tokens of bezoekersheaders. `make swag` installeert nu
  ook het logprofiel; dit hoort bij de uitrol van deze release.
- Bankbestanden, uren-/tegoedexports en overige dynamische responses krijgen
  `private, no-store`, inclusief redirects en foutresponses.

## [1.10.0] — 2026-08-23

### De verantwoordelijkheid voor een rekeningnummer ligt bij de vrijwilliger

Een beheerder kan de combinatie naam en rekeningnummer niet vaststellen — daar
is een bank voor nodig, of een document dat hij niet heeft. Dat hij er toch voor
moest tekenen was schijnzekerheid, en het legde een verantwoordelijkheid bij
iemand die er niets aan kon doen.

- **Zelf opgegeven gegevens zijn meteen bruikbaar** voor een uitbetaling. De
  vrijwilliger bevestigt bij het invullen dat de rekening op die naam staat en
  is daar zelf verantwoordelijk voor.
- **Eén geval wacht nog op een beheerder:** een tenaamstelling die afwijkt van
  de accountnaam. Dat is geen controle van het nummer maar een besluit — maken
  we geld over naar een ander dan de vrijwilliger? Zo'n rekening blijft buiten
  elke uitbetaalronde tot iemand akkoord geeft.
- **Blokkeren blijft mogelijk** als een beheerder daar reden toe heeft.
- Vult een beheerder de gegevens namens iemand in, dan verschuift de
  verantwoordelijkheid wél. Dat blijft zichtbaar bij de status en in het
  auditlog.
- Bestaande rijen die op controle stonden te wachten zijn omgezet naar zelf
  opgegeven; ze tegenhouden had alleen tot gevolg dat er niets werd uitbetaald.

## [1.9.1] — 2026-08-23

### Een rekeningnummer verplicht stellen

- **Nieuwe schakelaar onder Beheer → Platform.** Klokken en uren indienen
  blijven altijd werken; de tegoedenpagina en de eigen downloads wachten tot
  het is ingevuld, en op het dashboard staat een melding die pas verdwijnt als
  het er staat. Uren zijn het enige wat je echt niet kwijt wilt.
- **Wie is uitgesloten van tegoeden valt automatisch buiten de verplichting.**
  Dat vinkje bestond al en is precies de ontsnapping voor wie geen geld
  aanneemt of geen rekening heeft.
- **Beheerders worden nooit weggeleid**, anders zouden ze niet meer bij de
  schakelaar kunnen die ze zelf hebben omgezet.
- **Een beheerder kan de gegevens namens iemand vastleggen.** Nodig voor
  pasje-accounts: die kunnen niet inloggen en zouden anders nooit aan de
  verplichting kunnen voldoen. De bevestiging van de beheerder telt daar als de
  controle, en dat het door beheer is ingevuld blijft zichtbaar bij de status en
  in het auditlog.

## [1.9.0] — 2026-08-23

### Klokken met een pasje

Voor vrijwilligers zonder smartphone, die anders geen enkele klokroute hebben.

- **Een pasje is dezelfde chip als de stickers aan de muur** — NTAG 424 DNA met
  SUN/SDM — maar in kaartformaat en met een omgekeerde betekenis: de sticker
  bewijst een plek, het pasje bewijst een persoon. Daarmee is het een
  toonbewijs: wie het in handen heeft, klokt als die persoon. Dat is de prijs,
  en de presentieronde is het tegenwicht. Instrueer de controleurs daarop: zij
  tellen mensen, geen kaarten.
- **Dezelfde beheerapp beschrijft een pasje.** De app krijgt een token en een
  SDM-URL en schrijft wat hem gegeven wordt; wat er aan de andere kant van dat
  token hangt hoeft hij niet te weten. Geen nieuwe APK, geen
  handtekeningcontrole, geen App Links-uitrol. Een chip kan maar één ding zijn:
  de uid-controle kijkt in beide tabellen.
- **Eén geldig pasje per persoon**, afgedwongen in de database. Een vervanger
  vraagt eerst om het oude in te trekken; een tweede werkende kaart is een
  reservesleutel waar niemand van weet.
- **Het leesstation is een bestaand QR-scherm** met een vinkje erbij. Hetzelfde
  apparaat bedient beide publieken: een QR voor wie een telefoon heeft, een
  leesveld voor wie een pasje heeft.
- **Web NFC werkt alleen in Chrome op Android.** Waar het ontbreekt valt het
  scherm niet stil: de QR-kant werkt door en het leesstation zegt dat het geen
  pasjes leest. De uitnodiging om een pasje aan te bieden blijft dan verborgen.
- **De werkplek komt uit het rooster.** Eén paal bij de ingang weet niet waar
  iemand gaat werken, en zou elke registratie de ingang als werkplek geven —
  waarna een presentieronde bij de bar die mensen niet ziet staan. Is er geen
  dienst en meer dan één werkplek, dan vraagt het scherm één tik. Uitklokken
  vraagt nooit iets.
- **Pasje-uren keuren direct goed**, met een eigen bevestigingsniveau *Met pasje
  bevestigd*. Geen uitzondering maar dezelfde regel die al gold: beide
  tijdstippen komen van een apparaat op locatie en niemand heeft ze kunnen
  typen. Een presentieronde kan die goedkeuring alsnog terugdraaien.
- **Bij het uitklokken toont het scherm** de duur, het urentotaal van deze
  periode en het tegoedensaldo, en is het na acht seconden weer leeg. Voor wie
  geen telefoon heeft is dat de enige plek waar hij die getallen ziet.
- **Een koeltijd van dertig seconden op de tap.** Een NFC-lezer vuurt bij één
  kaart vaak twee keer; zonder grens klokt de tweede puls meteen weer uit.
- **Accounts die alleen met een pasje werken** hebben geen bruikbaar wachtwoord
  en kunnen dus niet inloggen. Een controleur of beheerder kan dat niet zijn.
- **Alle weigeringen geven dezelfde tekst.** Wie een gevonden pasje probeert,
  hoort niet te leren of het onbekend is, ingetrokken, herhaald of verkeerd
  ondertekend; het auditlog kent het verschil wel. Om dezelfde reden verraadt de
  pagina achter de SUN-URL niets.
- **Nieuw risicosignaal**: één pasje dat binnen enkele minuten op twee
  werkplekken klokt. Het tweede bedachte signaal is bewust niet gebouwd — de
  grendel van één open registratie maakt dat geval structureel onmogelijk.
- **Verwijderen van een account maakt het pasje onbruikbaar**; de rij blijft
  staan omdat registraties ernaar terugwijzen.

## [1.8.0] — 2026-08-18

### Tegoeden

Van één tekstpagina met drie placeholders naar een rekenmotor met eigen
soorten, regels, speciale dagen, een grootboek en een bankbestand.

- **Tegoedsoorten zijn rijen, geen keuzelijst in code.** Tickets, munten, geld
  of iets eigens; welke tickets er bestaan verschilt per evenement en een nieuw
  soort tegoed hoort geen migratie te vragen. De sleutel ligt na het aanmaken
  vast omdat hij letterlijk in placeholders terechtkomt.
- **Regels keren een vast bedrag of een bedrag per uur uit**, onder nul of meer
  voorwaarden: een aantal uren in de periode, een aantal uren op een speciale
  dag, ingeklokt vóór of uitgeklokt ná een tijdstip. Alle voorwaarden of
  minstens één; een vast bedrag kan zich herhalen per drempel.
- **Een speciale dag is een venster en geen kalenderdatum.** Een opbouwdag loopt
  van donderdag 20:00 tot vrijdag 04:00; met een datum zou de helft van die uren
  op de verkeerde dag vallen. Uren tellen als overlap, met de pauze naar rato
  eraf — zonder die verhouding betaalt een dagregel meer uren uit dan er gewerkt
  zijn.
- **Verbruik lost de dubbeltelling op.** Een regel kan de uren die hij meetelde
  weghalen bij de regels eronder, zodat een dag met een vaste vergoeding niet
  óók nog het uurtarief oplevert. Alleen bij een daadwerkelijke uitkering, want
  wie de voorwaarde net niet haalt hoort niet ook zijn uurtarief kwijt te raken.
  En per tegoedsoort: uren die voor geld zijn opgegaan leveren nog gewoon munten
  op.
- **Voorwaarden kijken naar de werkelijkheid.** "Minimaal vijftien uur gehaald"
  blijft waar, ook als een dagvergoeding acht van die uren al heeft verbruikt.
- **Zestien placeholders** in plaats van drie, met afronding per placeholder
  (`|omlaag`, `|omhoog`, `|exact`, `|2dec`) en een keuzemenu in de werkbalk dat
  de bestaande sleutels aanbiedt. Onbekende placeholders blijven letterlijk
  staan; een lege plek waar een beheerder een getal verwacht valt niemand op.
  Elke ingevulde waarde wordt ge-escaped voordat hij in de gesaneerde HTML komt.
- **Een tegoedentabel op de pagina**, waarvan de beheerder per kolom bepaalt of
  hij zichtbaar is.

### Grootboek en urenreset

- **Eén append-only tabel voor bevriezen, corrigeren en uitkeren.** Die drie
  zijn hetzelfde: een ondertekend bedrag op een moment, met een reden en een
  auteur. Regels worden nooit gewijzigd; een fout gaat er als tegenboeking bij.
- **Het op nul zetten van de urenteller bevriest het openstaande tegoed.** De
  motor rekent alleen over de huidige periode, dus zonder die stap zou een reset
  ieders verdiende tegoed laten verdampen. Het gebeurt vóór de ophoging en in
  dezelfde transactie; twee resets achter elkaar tellen niet dubbel.
- **Een saldo mag negatief worden.** Wordt een registratie afgekeurd nadat het
  tegoed al is uitgekeerd, dan blijft die schuld zichtbaar in plaats van stil te
  verdwijnen.
- **Uitsluiting van tegoeden per account**, altijd met een reden.

### Uitbetalen

- **Uitbetaalgegevens per account**, zelf ingevuld en door een beheerder
  gecontroleerd. Het rekeningnummer wordt gecontroleerd op lengte per land en
  mod-97 volgens ISO 13616, zonder extra pakket — dertig regels rekenwerk wegen
  niet op tegen een lockfile en een advisorycontrole. De hele SEPA-zone mag;
  daarbuiten wordt een nummer wél bewaard maar niet in een batch gezet.
- **De naam bij een nummer is offline niet te verifiëren.** Een genormaliseerde
  vergelijking met de accountnaam levert een signaal op; de beheerder tekent.
  Elke wijziging zet de status terug op ongecontroleerd. Het auditlog krijgt
  nooit een volledig rekeningnummer te zien, alleen de laatste vier tekens.
- **Uitbetaalrondes met een SEPA-bestand** (`pain.001.001.03`, met `.09` als
  keuze). Er is geen conceptstatus: het overzicht vóór het aanmaken ís het
  concept, en zodra een ronde bestaat zijn de bedragen van het saldo af. Regels,
  grootboekboekingen en de ronde ontstaan in één transactie, zodat een volgende
  ronde dezelfde mensen niet opnieuw meeneemt.
- **Terugdraaien verwijdert niets.** De bank kan een bestand weigeren; de
  bedragen komen als tegenboeking terug en het bestand blijft ophaalbaar als
  bewijs van wat er is aangeboden.
- **Het bestand staat nooit op schijf** en wordt bij elke download opnieuw
  opgebouwd uit de vastgelegde regels — die als momentopname zijn bewaard, zodat
  een latere bankwissel de geschiedenis niet herschrijft.
- **Namen worden getranslitereerd naar de SEPA-tekenset** in plaats van
  geweigerd: iemand met een accent in zijn naam hoort gewoon uitbetaald te
  kunnen worden.

### Onderhoud

- **`sqlparse` naar 0.6.0.** Vier advisories op 0.5.5. Het pakket komt via
  Django binnen en staat dus in geen van de drie invoerbestanden; `uv` houdt bij
  het hercompileren de bestaande versie aan zolang die nog voldoet, dus zonder
  `--upgrade-package` bleef het staan. Dat staat nu in DEV.md.
- **De gepinde image-digests bijgewerkt.** `python:3.13-slim` van 3.13.14 naar
  3.13.15 (Debian 13.6 ongewijzigd) en `postgres:17-alpine` van 17.10 naar
  17.11. Beide patchreleases; de eerstvolgende uitrol herstart de database op
  17.11.
- **Een browsertest met een houdbaarheidsdatum gerepareerd.**
  `test_manual_hours_use_their_own_device_confirmation` voerde uren in op een
  vaste datum in juli en controleerde daarna of het dashboard ze toonde. Dat
  dashboard toont standaard alleen de huidige maand, dus de test slaagde in de
  maand waarin hij geschreven werd en daarna nooit meer — hij stond al rood
  vóór het tegoedenwerk. De tijden komen nu uit de klok, met een uitzondering
  voor de eerste uren van een nieuwe maand.

### Export, dashboard en signalen

- **Excel krijgt een tabblad Tegoeden**; CSV krijgt een eigen bestand, want een
  CSV kent geen tweede tabblad. Getallen worden per formaat anders geschreven:
  in een werkblad als getal, in CSV met een komma omdat Excel die op een
  Nederlandse installatie wél als getal leest.
- **De eigen download van een vrijwilliger krijgt dezelfde gegevens.** Het recht
  op inzage gaat over alles wat we van iemand vastleggen.
- **Speciale dagen op het dashboard**, met toelichting, wat ze opleveren en —
  voor een dag die geweest is — of het gehaald is.
- **Meldingen bij een gehaalde mijlpaal**, per regel aan te zetten en hoogstens
  één keer per urenperiode.
- **Drie nieuwe risicosignalen**: accounts die een rekeningnummer delen, een
  tenaamstelling die afwijkt van de accountnaam, en een rekening die vlak vóór
  een uitbetaalronde is aangepast.
- **De bewaartermijn ruimt grootboekregels en uitbetaalrondes op** met dezelfde
  termijn als de uren waar ze uit voortkomen. Verwijderen van een account wist
  de uitbetaalgegevens en ook de naam en het rekeningnummer in eerdere rondes;
  alleen de bedragen blijven staan, want de boekhouding moet kloppen.
- **Het vastleggen van een ronde loopt achter een advisory lock**, zoals de
  auditketen dat ook doet. Twee beheerders die tegelijk op vastleggen drukken
  zagen anders allebei hetzelfde saldo en maakten allebei een overboeking aan.

## [1.7.1] — 2026-08-07

### De productiecontrole draait nu vanzelf mee

- **`scripts/deploy.sh` draait `production_preflight.py` aan het eind van elke
  uitrol**, als losse waarschuwing die de deploy niet tegenhoudt. Niets riep dat
  script ooit automatisch aan — het stond alleen in de checklist in
  `docs/DEPLOY.md` — waardoor de eis "bewijs dat een back-up terug te zetten is"
  maandenlang onvervuld kon blijven terwijl élke geautomatiseerde controle groen
  stond. De 90-dagengrens op de hersteltest was een struikeldraad waar niemand
  overheen liep. Niet blokkerend: een hersteltest van 91 dagen oud is geen reden
  om een uitrol tegen te houden.
- **`make preflight` en `make verify-restore`.** Beide draaien in de
  back-upcontainer, want `backups/` is `0700` van uid 10001. `verify-restore`
  zoekt zelf de nieuwste back-up op, zodat er geen datum overgetypt hoeft te
  worden.
- **Nieuwe kwartaalrubriek in het draaiboek**, met daarin hardop wat er gebeurt
  als je hem overslaat: niets. De dagelijkse back-up blijft draaien en de
  healthcheck blijft groen, want die kijkt alleen of `.last-success` jonger is
  dan 26 uur. Een checksum bewijst dat de bytes overleven, niet dat er een
  werkende database uit komt — de sleutel kan vervangen zijn, of het schema kan
  bij het terugladen alsnog op een constraint stuklopen.

## [1.7.0] — 2026-08-07

Uitkomst van een volledige audit over de hele repo. Onderstaande punten zijn
allemaal geverifieerd tegen de draaiende stack, niet alleen gelezen.

### Auditketen

- **De bewaartermijn snoeide op tijd en ankerde op ketenpositie.** Dat gaat goed
  zolang die twee volgordes gelijk lopen. Doen ze dat één keer niet — een klok
  die terugstapt, of twee gebeurtenissen in dezelfde microseconde — dan haalt
  het snoeien geen prefix van de keten af maar slaat het er een gat in. De
  eerste overlevende gebeurtenis houdt dan een `previous_hash` die nergens meer
  op slaat, `verify_audit` faalt voorgoed en er is geen weg terug. Er wordt nu
  op `sequence` verwijderd, met de grens nog steeds op tijd bepaald. Dat kan een
  gebeurtenis een microseconde te vroeg meenemen; een verifieerbare keten is
  meer waard dan een exacte grens per regel.
- **`retention_preview` telde met de oude, andere logica.** Aankondiging en
  uitvoering delen nu één functie, zodat het aangekondigde en het verwijderde
  aantal niet uiteen kunnen lopen.
- **`AuditEvent.sequence` is uniek in de database.** De volgorde van de hele
  keten hangt aan die kolom, maar de serialisatie zat alleen in de advisory lock
  in `record_event` — een afspraak binnen de applicatie. Twee gelijke posities
  zouden `verify_audit` een willekeurige volgorde geven en de controle stil
  onbetrouwbaar maken. De losse index op de kolom verdwijnt; de unieke
  constraint levert hem al.

### Grendels en gelijktijdigheid

- **De bulkgoedkeuring vergrendelde de accounts van alle betrokken
  vrijwilligers.** `select_for_update()` zonder `of=` vergrendelt in PostgreSQL
  élke tabel in de query, en dat waren er twee: de vergelijking met
  `volunteer__current_hours_cycle` en de `select_related`. Juist die accountrij
  vergrendelen `clock_with_proof` en `clock_manually` bij iedere klokactie, dus
  op een festivaldag stond het klokken stil zolang de goedkeuring liep. Nu
  `of=("self",)`, net als elders al gebeurde.

### Uren

- **Een correctie in een afgesloten urenperiode zocht overlap in de verkeerde
  periode.** De controle keek altijd binnen de *huidige* periode, terwijl de
  registratie daar niet in zat; elke botsing met haar eigen buren bleef
  onzichtbaar. De overlapcontrole volgt nu de periode van de registratie zelf.
- **De tijdvakregels stonden twee keer uitgeschreven**, in `forms.py` en in
  `services.py`. Twee kopieën van dezelfde vier regels lopen vroeg of laat
  uiteen, en dan bepaalt het pad welke controle je krijgt in plaats van de regel.
  Beide gebruiken nu `services.manual_interval_issues`.

### Toegang

- **Een algemene uitnodigingslink had geen bovengrens.** Zo'n link maakt
  accounts die meteen actief zijn — er komt geen beheerder meer aan te pas —
  terwijl openbare zelfregistratie juist bewust uitstaat. Eén gelekte link was
  dertig dagen lang goed voor onbeperkt werkende accounts. Een maximum (1 tot en
  met 500) is nu verplicht; de link sluit zichzelf zodra hij dat haalt en
  verdwijnt uit *Open uitnodigingen*. Bestaande links houden `max_uses = NULL`
  en blijven onbegrensd, zoals ze waren.

### Kleiner

- **De openbare QR-afbeelding telde zijn limiet per kiosk.** Wie de code scande
  had twintig seconden een geldig token en kon daarmee de emmer van het scherm
  zélf leegtrekken, waarna de kiosk de rest van de minuut 429 kreeg. De grens
  geldt nu per client: een misbruiker sluit alleen zichzelf buiten.
- **`EMAIL_BACKEND=smtp` met een lege `EMAIL_HOST`** viel terug op een
  verbinding naar `localhost:587`. De herstel-URL's worden bij een lege host
  toch al niet geregistreerd; de backend valt nu mee terug op de dummy-backend
  in plaats van te blijven staan alsof er mail verstuurd wordt.
- **`production_preflight.py` crashte met een kale `PermissionError`** wanneer
  je hem vanaf de host draaide: `backups/` is 0700 van uid 10001. Dat leest als
  een kapot script terwijl er alleen een verkeerde gebruiker aan het werk is. Er
  volgt nu een melding die zegt welk commando wél werkt.
- **`_end_user_sessions` leest nog maar twee kolommen** en verwijdert in één
  query. De scan blijft lineair — de sessietabel heeft geen kolom met de
  gebruiker — maar de toelichting zegt nu ook dat Django zelf al lui
  invalideert; deze scan is er voor de onmiddellijkheid.

### De poort en de afhankelijkheden

- **Nieuwe stap 9: `pip-audit` over de drie lockbestanden.** Stap 2 bewaakte de
  image-digests, maar niets bewaakte de Python-kant. Drie advisories op
  `cryptography` stonden maandenlang in `requirements.lock` zonder dat iets
  erover riep; ze kwamen bij een handmatige audit boven. Geen netwerk betekent
  overslaan, net als bij de digeststap: offline is geen defect.
- **Alle lockbestanden opnieuw gecompileerd**, waarmee die advisories weg zijn:
  `cryptography` 48.0.1 → 50.0.0, Django 5.2.16 → 5.2.17, `webauthn` 2.6.0 →
  2.8.0, `psycopg` 3.2.9 → 3.3.4, `gunicorn` 23.0.0 → 26.0.0, `whitenoise`
  6.9.0 → 6.12.0, `pytest` 8.4.1 → 9.1.1 (de tmpdir-advisory is pas in 9.0.3
  verholpen). De drie `cryptography`-advisories zaten in PKCS#7-EnvelopedData en
  X.509-padvalidatie; deze codebase gebruikt AESGCM, CMAC, EC-ondertekening en
  PBKDF2 en raakte er dus geen van, maar dat wist niemand omdat niets het vroeg.
- **Het base-image opnieuw gepind.** Stap 2 meldde dat de tag `python:3.13-slim`
  was verschoven; de nieuwe digest is Python 3.13.14 op Debian 13.6. Bijgewerkt
  in `Dockerfile`, `Dockerfile.backup`, `scripts/gate.sh` en `scripts/test.sh`.
- **`deploy.sh` controleert of het IP van SWAG in `TRUSTED_PROXY_IPS` staat.**
  Klopt dat niet, dan gooit de middleware `X-Forwarded-Proto` weg, ziet Django
  een http-verzoek en stuurt `SECURE_SSL_REDIRECT` een 301 naar https die SWAG
  weer over http doorzet: een redirect-lus over de hele site. `/healthz` staat in
  `SECURE_REDIRECT_EXEMPT`, dus de healthcheck blijft groen en de storing is
  nergens aan te zien. Het adres staat in de SWAG-stack én hier in `.env` zonder
  dat iets die twee aan elkaar bond.

### Bedrijfsvoering

- **De eerste vastgelegde hersteltest op deze instantie.** `production_preflight`
  eist bewijs van een geslaagd herstel en had dat nog nooit gezien: gate stap 7
  zet wel een back-up terug, maar in een synthetische database met met de hand
  nagebouwde tabellen. Dat bewijst de back-upketen, niet dat dit échte dump
  laadt. Dat is nu gedaan met `container_verify_restore.sh` tegen de back-up van
  6 augustus (47 migraties, 1 account) en de preflight is groen.

## [1.6.1] — 2026-08-04

### Back-up-remote

- **De pre-push hook slaat de poort over voor een back-upremote.** Git geeft de
  remote-naam mee als `$1`; de hook negeerde die en draaide `gate.sh` bij élke
  push. Voor een nachtelijke kopie is dat onwerkbaar — de gate van Stemspel is
  elf stappen inclusief de volledige Playwright-suite. Het gevolg zou zijn dat
  niemand meer pusht, de kopie stil veroudert en de back-up er alleen op papier
  is: precies de storing die de off-host back-up hierboven wekenlang dood hield.
  De namen staan in `BACKUP_REMOTES` (standaard `hdd backup bundle offsite`).
  De poort bewaakt wat je publiceert; een kopie van je eigen commits heeft niets
  te bewaken.
- **Nieuw: een bare repo per project in `/mnt/hdd/git`**, bereikbaar als remote
  `hdd`, met een nachtelijke cron die pusht. Dat is een andere fysieke schijf dan
  `/data`, dus een overleden NVMe of een misgelopen `rm -rf` kost de historie
  niet meer.
- **Dit is nadrukkelijk géén off-host back-up.** Dezelfde machine, dezelfde kast.
  Het dekt schijfuitval, niet brand of diefstal. De kopie van deze machine áf
  moet er nog komen.

### De poort

- **Nieuwe stap 8: de tweede kopie.** Stap 7 draait met `BACKUP_REMOTE_ENABLED`
  uit en raakte de off-host kopie dus nooit aan. Daarom stond de gate groen
  terwijl die kopie in productie dood was. Deze stap draait met de kopie áán.
- **Drie paden, want alleen het geslaagde pad testen houdt dezelfde blinde
  vlek.** De storing zat juist in een weigering: (a) de kopie wordt gemaakt en de
  checksum klopt, (b) een niet-beschrijfbare doelmap wordt geweigerd **mét een
  leesbare melding**, (c) een doelmap op hetzelfde apparaat wordt geweigerd — een
  "tweede kopie" op dezelfde schijf is er geen. Pad (b) is de eigenlijke
  regressietest: draai je de fix in `container_backup.sh` terug naar de kale
  `test -w`, dan valt deze stap om op lege uitvoer.
- **`/remote-backups` is een tmpfs, `/backups` staat op schijf.** `df -P` draait
  binnen de container en geeft voor élke tmpfs de naam `tmpfs` terug. Stonden
  beide op `/tmp` — hier zelf een tmpfs — dan zouden ze niet uit elkaar te houden
  zijn en zou pad (a) stuklopen op de controle van (c). De werkmap komt daarom
  uit `GATE_DISK_TMP` (standaard `/var/tmp`), en de stap controleert die aanname
  hardop vóór hij begint, zodat een verkeerde opstelling niet als een kapotte
  back-up leest.
- **Stap 6 en 7 waren rood en niemand riep erover.** Ze zijn nu allebei groen; de
  gate haalt voor het eerst sinds langere tijd alle acht stappen. Dat ze konden
  blijven staan is dezelfde stille-storing-klasse als de off-host back-up: het
  gaat pas opvallen als je de poort nodig hebt.
- **Stap 6 viel om op `[Errno 30] Read-only file system: '/src/staticfiles'`.**
  `scripts/test.sh` mount de broncode read-only — terecht, een testrun hoort de
  repo niet te wijzigen — maar `STATIC_ROOT` stond hardgecodeerd op
  `BASE_DIR / "staticfiles"`, en whitenoise' manifest-storage schrijft daarheen
  bij het opzetten van een test. Álle tests faalden dus bij setup, niet op hun
  eigen inhoud. `STATIC_ROOT` is nu instelbaar via de omgeving met een
  ongewijzigde default; de testrun wijst hem naar een tmpfs buiten de mount.
  Productie en `collectstatic` bij het bouwen merken er niets van. Een tmpfs
  óver `/src/staticfiles` kan niet — die mountpoint valt binnen de read-only bind
  mount en is dus niet aan te maken. De pytest-cache staat uit
  (`-p no:cacheprovider`), anders blijft er een waarschuwing staan die echte
  waarschuwingen verstopt.
- **Stap 7 viel om op `relation "django_migrations" does not exist`.**
  `container_verify_restore.sh` bevraagt `django_migrations`, `uren_user` en
  `uren_timeentry` — het is geschreven voor een écht Django-dump — terwijl de
  gate een synthetische database met alleen `gate_rijen` opzette. De opzet maakt
  die drie tabellen nu ook aan, met rijen. Bewust nagebouwd in plaats van
  `manage.py migrate` te draaien: dat vraagt een tweede container met een
  pip-install en dat werk doet stap 6 al. Verandert de lijst met controles in de
  verifier, dan moet deze opzet mee.

## [1.6.0] — 2026-08-03

Een verse instantie in één commando, met dezelfde vorm in alle vier de repo's op
deze host.

### Verse instantie

- **Nieuw: `make reset` (`scripts/reset.sh`)** wist de instance data —
  `./data/postgres`, de complete database — en laat je met een lege installatie
  achter. Met `ARGS=--with-backups` gaat de lokale `./backups` mee. Tot nu toe
  was dit handwerk met `rm -rf`, en dat handwerk kón niet eens slagen: de
  datadirectory van Postgres is van uid 70 en staat op `0700`, en op deze host
  is er geen sudo zonder wachtwoord.
- **De off-host kopie in `BACKUP_REMOTE_PATH` blijft altijd staan**, ook met
  `--with-backups`. Dat is de laatste kopie die een vergissing hier nog kan
  repareren; die weggooien hoort een bewuste handeling met de hand te blijven.
- **`secrets/` valt nooit onder een reset.** `backup_encryption_key` weggooien
  maakt élke bestaande back-up definitief onleesbaar — een reset die de data
  wist die hij níét aanraakt, is geen reset maar dataverlies met een
  omweg. `django_secret_key`, `postgres_password` en `certs/` blijven om de
  praktische reden dat de stack er anders niet meer mee opkomt.
- **Bevestigen gaat door de projectnaam te typen, niet met `[j/N]`.** Eén
  verkeerde toets op een `[j/N]` is te goedkoop voor iets dat niet terug te
  draaien is. Het script laat eerst zien wat er weggaat, mét groottes; kan het
  een grootte niet lezen (0700), dan zegt het "onbekend" in plaats van een
  getal dat over de inhoud liegt. `--yes` slaat de vraag over voor scripts.
- **`./backups` wordt leeggemaakt, niet verwijderd.** Was de map weg, dan maakt
  Docker hem bij de volgende start opnieuw aan als root en kan de
  back-upcontainer (uid 10001) er niet meer in schrijven. De back-ups zouden dan
  stil stoppen — precies het soort storing dat je pas ontdekt als je een back-up
  nodig hebt.
- **Root-eigen paden gaan weg via een wegwerpcontainer als root**, met een image
  dat de stack zelf al gebruikt. Dus geen pull en geen internet nodig, en geen
  sudo-rechten op de host. De container ziet bewust alleen de oudermap en
  verwijdert daarbinnen één naam: een `rm -rf` met root-rechten verdient die
  grens, ook als een variabele ooit leeg blijkt. `RESET_HELPER_IMAGE=<image>`
  overschrijft de keuze.
- **Staat er geen enkel image van de stack lokaal**, dan volgt `alpine:3` als
  laatste redmiddel, en pas als ook dát niet te halen is stopt het script — met
  een melding die zegt wat je kunt doen. De eerste versie gaf die melding dóór
  als imagenaam aan `docker run` (`invalid reference format: repository name
  (library/FOUT) must be lowercase`): de foutafhandeling zat in een
  `$(...)`-aanroep, waar `exit` alleen de subshell stopt en de uitvoer gewoon
  als argument verderging. Fouten horen te stoppen, niet mee te stromen.
- **Na het stoppen wordt gecontroleerd of er nog een container `./data`
  openhoudt.** `docker compose down` geeft alleen een waarschuwing ("No resource
  found to remove for project ...") wanneer de stack onder een andere
  projectnaam draait — gestart vanuit een kopie van de repo, of met `-p`. Dat is
  geen fout, dus zonder deze controle zou het wissen daarna onder een draaiende
  Postgres gebeuren: stille corruptie in plaats van een melding. Gecontroleerd
  wordt niet de projectnaam maar wie de map openhoudt; dat is naam-onafhankelijk
  en de melding noemt de containers die eerst weg moeten.
- **Aan het eind vraagt het script of de stack meteen weer omhoog moet.**
  Bij ja bouwt `manage.py migrate` het schema opnieuw op en maakt
  `ensure_initial_admin` de beheerder aan.

### Reverse proxy

- **SWAG staat op 172.30.1.10.** Het gedeelde netwerk `data_default` is verhuisd
  van `172.10.0.0/16` naar `172.30.0.0/16`. `TRUSTED_PROXY_IPS` is bijgewerkt in
  `.env.example` en op beide plekken in `docs/DEPLOY.md`. Bleef het oude adres
  staan, dan telde Django het proxy-IP als client-IP en viel iedere bezoeker in
  dezelfde rate-limit-bucket.

### Back-up

- **`deploy.sh` maakte geen back-up bij een stilstaande stack.** Stap 2 deed
  `docker compose exec -T backup`, en dat vereist een draaiende container. Bij
  een koude start bestaat die niet en stierf de deploy op `service "backup" is
  not running` — precies waar een back-up vóór de migratie het hardst telt. Nu
  `run --rm`, dat de db meestart via `depends_on` en zichzelf opruimt. Stemspel
  deed het al zo.
- **De off-host kopie had nog nooit gedraaid.** [1.5.0] hieronder meldt dat
  `./backups` én de externe kopie zijn omgezet naar 10001:10001, maar
  `/mnt/hdd/FeestBouwers_backup` bleef van uid 1000 met `0775`. De
  back-upcontainer draait als 10001, dus daarvoor golden alleen de other-bits
  (`r-x`) en ontbrak schrijfrecht. De map was leeg en `/backups/.last-success`
  bestond niet. Inmiddels omgezet; er staan twee geverifieerde kopieën en de
  healthcheck van de back-upcontainer is voor het eerst groen.
- **Die storing was onzichtbaar, en dat was het echte probleem.**
  `.last-success` wordt pas ná de remote-stap aangeraakt, dus de healthcheck kon
  nooit groen worden — er was geen verschil te zien tussen "nooit gelukt" en
  "nog niet gelukt". De lokale versleutelde back-ups werden wél geschreven; die
  stap zit vóór de kopie.
- **`container_backup.sh` brak stil af op die rechtencontrole.** De twee
  controles op `/remote-backups` stonden er als kale `test`. Faalt zo'n test,
  dan schrijft hij niets en breekt `set -e` het script af met exit 1 — de
  aanroeper meldt enkel dat de back-up mislukt is en je zoekt de oorzaak in de
  database. Beide melden nu wat er mis is; de tweede drukt uid, eigenaar en
  modus af en noemt de twee uitwegen.
- **Het comment in `compose.yaml` noemt nu ook `BACKUP_REMOTE_PATH`.** De
  eenmalige `sudo chown 10001:10001` stond er alleen voor `./backups`. Dat het
  externe pad dezelfde behandeling nodig heeft stond nergens, en dat is precies
  waarom het is overgeslagen.

## [1.5.0] — 2026-08-01

Opschoning en gelijktrekken met de andere drie projecten op deze host.

### Back-ups

- **De back-upcontainer draait niet meer als root**, maar als uid 10001 — de
  `app`-gebruiker uit de Dockerfile, dezelfde die de secrets bezit. De andere
  projecten doen dit al.
  De back-upmappen zijn mee omgezet naar 10001:10001 — zowel `./backups` als de
  externe kopie, die allebei van root waren. Op een andere host is dat eenmalig
  `sudo chown -R 10001:10001 ./backups` vóór de eerste `make deploy`.
- **`backup_retention.py` neemt de naamprefix als argument**, zodat het bestand
  gedeeld kan worden met Stemspel. De regex dekt nu ook `.tar.gz` en `.db.gz`.
  Er is een test bij die bewijst dat back-ups van een ánder project in dezelfde
  map met rust worden gelaten.
- **`backup_crypto.py` is gedeeld met Stemspel** en byte-identiek. Het
  formaatmerk `FBACKUP1` is bewust ongewijzigd gebleven: bestaande back-ups
  moeten terug te zetten blijven.

### Testen

- **`scripts/test.sh`** bevat de wegwerp-Postgres-opstelling die eerst alleen in
  de gate stond. `make test` en de gate draaien nu gegarandeerd hetzelfde, zodat
  er maar één plek is die kan afwijken van "raak nooit de productiedatabase".
- **De gate heeft er twee stappen bij**: de digestcontrole en een volledige
  back-up-met-herstelronde op een wegwerpdatabase.
- **De wachtlussen op een wegwerp-Postgres gebruiken geen `pg_isready` meer.**
  Die slaagt ook tegen de tijdelijke server die Postgres tijdens het
  initialiseren opzet; de echte herstart daarna gooit de eerste verbinding weg,
  waarna de gate faalt op een race in plaats van op de code.

### Externe back-upkopie verhuisd

`BACKUP_REMOTE_PATH` wijst van `/mnt/hdd/Data_backups/FeestBouwers` naar
`/mnt/hdd/FeestBouwers_backup`. De bestaande 18 back-ups zijn meeverhuisd en hun
checksums zijn op de nieuwe plek nagelopen; de oude map is daarna verwijderd. De
nieuwe map staat op 10001:10001 met modus 0700, gelijk aan de lokale back-upmap.

Nog steeds een ander opslagapparaat dan `./backups` (sda1 tegenover nvme0n1p2),
wat `container_backup.sh` ook afdwingt: een tweede kopie op dezelfde schijf
beschermt nergens tegen.

### Let op bij de volgende Postgres-upgrade

De back-upcontainer haalt `postgresql-client` uit Debian en dat is nu versie 17,
gelijk aan de server. Zodra die twee uiteenlopen schrijft `pg_dump` regels die de
server niet kent (`SET transaction_timeout = 0;` bij een client 17 tegen een
server 16), en dan weigert de restore. Stemspel liep hier tegenaan; daar draait
het back-upimage daarom op hetzelfde Postgres-image als de database. Overweeg
diezelfde stap hier bij de volgende versiesprong.

### Gedeeld met de andere drie projecten op deze host

- **CI verwijderd.** De GitHub-workflows en de Renovate-configuratie draaiden
  nergens: geen van de vier repo's heeft een remote. Ze wekten wel de indruk dat
  er ergens gecontroleerd werd. `scripts/gate.sh` is nu de enige poort — inclusief
  de controle of de gepinde image-digests nog bij hun tag horen, het werk dat
  Renovate zou doen.
- **De gate heeft overal dezelfde vorm.** Stap 1 is `compose-config`, stap 2
  `image-digests`, stap 3 `gedeelde bestanden`, daarna de eigen controles van het
  project, en als laatste altijd back-up mét herstel. Het slotoordeel is overal
  hetzelfde blok.
- **De digestcontrole kijkt naar álle images**, niet alleen naar de eerste
  `FROM`. De lijst komt uit `git ls-files`, zodat een Dockerfile in een submap
  (zoals `server/Dockerfile`) niet meer buiten beeld valt. Een image dat helemaal
  niet op digest gepind is, valt nu ook op.
- **Nieuwe stap: gedeelde bestanden.** Bestanden die bewust identiek zijn aan die
  in een buurrepo worden byte-voor-byte vergeleken. Een kopie die stilletjes
  uiteenloopt is erger dan geen kopie: de ene repo krijgt een fix, de andere niet,
  en dat merk je pas als een herstel faalt. Staan de buurrepo's er niet naast, dan
  slaat de stap over.
- **`make test`, `make lint` en `make clean` bestaan nu in alle vier**, naast de
  bestaande targets. `make down` ruimt overal wezen op (`--remove-orphans`).
- **De `.gitignore` heeft overal dezelfde kop** met de gedeelde regels; daaronder
  staat alleen nog wat echt bij dit project hoort.

---

## [1.4.0] — 2026-07-28

Alle vier de projecten op deze host zijn gelijkgetrokken in bediening en
deployment. Wat er in dit project veranderde:

- **Ingress via SWAG.** De app publiceert geen hostpoort meer en hangt aan het
  gedeelde netwerk `data_default`. De proxy-conf in `deploy/swag/` is leidend;
  het label staat op `swag=disable` omdat swag-auto-proxy anders een eigen conf
  genereert die nginx eerder laadt, waardoor de handgeschreven versie stil
  genegeerd wordt. Plaatsen met `make swag`.
- **Eigen TLS-profiel** naast de proxy-conf, zodat de security-headers van de
  applicatie niet door SWAGs algemene profiel worden overschreven.
- **`/healthz`** als uniform health-pad in alle vier de projecten, met een 404
  op de proxy zodat de probe niet vanaf internet te bevragen is.
- **Databases op een eigen netwerk**, niet op `data_default`: daar draaien
  tientallen andere containers.
- **`make`-targets** met overal dezelfde namen: `up`, `down`, `ps`, `logs`,
  `gate`, `hooks`, `backup`, `restore`, `swag`, `deploy`.
- **`scripts/gate.sh` + pre-push hook.** Deze repo heeft geen remote, dus de
  GitHub-workflows draaien nergens; de hook is de enige plek waar de poort
  daadwerkelijk afgaat.
- **Logrotatie** via de `local`-driver met dezelfde grenzen als de andere
  projecten, en base-images op digest gepind.

- **`TRUSTED_PROXY_IPS`** wijst nu naar het adres van SWAG op het gedeelde
  netwerk in plaats van de gateway van de eigen bridge; anders telde Django het
  proxy-IP als client-IP en viel iedereen in dezelfde rate-limit-bucket.
