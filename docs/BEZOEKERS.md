# Bezoekersapp

De app voor het publiek van KOZ Festival: timetable, plattegrond en de
speurtocht van KOZ Kids. Zij draait in dezelfde installatie als de crew-app,
op een eigen adres. De code staat in de Django-app `bezoekers/`. Het ontwerp
en de planning staan in de map `Bezoekers app/` naast deze repo.

## Twee adressen, één installatie

| Adres | Wat | Routes |
|---|---|---|
| het crew-adres (Railway) | crew-app en beheer | `feestbouwers/urls.py` |
| `VISITOR_HOST`, bijvoorbeeld `app.koz-festival.nl` | bezoekersapp | `bezoekers/urls_public.py` |

`bezoekers/middleware.py` kiest op hostnaam. Op het bezoekersadres bestaan de
inlogpagina, het beheer en alle crew-routes niet (404); op het crew-adres
bestaan de publieke routes niet. Zonder `VISITOR_HOST` is de bezoekersapp niet
bereikbaar. De crew-app blijft op haar eigen adres: passkeys, pushabonnementen
en NFC-stickers hangen daaraan.

Alles op het bezoekersadres is openbaar en, op vier routes na, alleen-lezen.
De middleware dwingt dat af vóór de rest van de app een verzoek ziet:

- alleen GET en HEAD; al het andere krijgt een kale 405 en komt dus niet bij
  de CSRF-controle, de domeinlock of het inlezen van een upload. De
  uitzonderingen: `POST /api/telling` (zie Tellingen hieronder), `POST
  /api/push` en `/api/push/stop` (Pushmeldingen) en `POST /api/feedback`
  (Feedback na een dag), elk klein, zonder cookie en met een eigen limiet;
- cookies worden genegeerd, dus er is nooit een ingelogde gebruiker en er
  wordt geen sessie opgezocht of gezet;
- een antwoord mag alleen gedeeld worden (`Cache-Control: public`) als het
  van het bezoekersadres komt, geen cookie zet en een 200 of 304 is.

Een route toevoegen betekent ook een regel in `bezoekers/test_publiek.py`
(`PUBLIC_ROUTES`). `VISITOR_HOST` is een kale hostnaam; een `https://`, poort
of pad eromheen wordt weggehaald (met een regel in de log). Zet hem nooit
gelijk aan het crew-adres: dan is de crew-app onbereikbaar.

## De app

`/` is de app zelf (`bezoekers/static/bezoekers/app.js` en `app.css`): Nu,
Timetable met favorieten, Plattegrond, Info en Hulp. Gewone JavaScript zonder
bouwstap en zonder inline stijl of script (strikte CSP). De service worker
(`/sw.js`) bewaart de app, het pakket en de afbeeldingen, zodat zij na de
eerste keer zonder netwerk werkt. Op een traag netwerk toont de app na 3,5
seconde wat zij al had; komt het nieuwe pakket daarna toch binnen en is het
anders (een noodmelding), dan meldt de service worker dat en leest de app het
meteen in; `/manifest.webmanifest` maakt haar
installeerbaar. `?nu=2027-05-08T21:00` achter het adres laat de app doen alsof
het dan is, om het festival vooraf te bekijken.

Favorieten, naam en leeftijd staan alleen op het toestel (localStorage), net als
de ontmoetingsplek en de vinkjes van de paklijst.

**De Kids-tab** staat alleen onderin op de dag van KOZ Kids (een showdag met
"Kids" in de naam) en als je via een bord van de speurtocht binnenkomt.
Daarvoor staat de speurtocht als snelknop op Nu. Tab en snelknop verdwijnen
bij de start van het eerste onderdeel na KOZ Kids (KOZ-Cantus); de kaart onder
Info blijft, zodat wie nog bezig is de speurtocht kan afmaken.

**Wat de app verder kan** (stap 4, alles op het toestel):

| Onderdeel | Adres | Wat |
|---|---|---|
| Mijn schema | `#/schema` | favorieten over alle dagen met overlap; als .ics in de agenda (herinnering een kwartier vooraf); delen als `#/schema/12.15.20`, wie dat opent kan de acts overnemen |
| Per podium | `#/timetable` | op een dag met meer podia een blok per podium in de lijst, en podiumknoppen om één podium te zien (ook in het blokkenschema); volgorde zoals bij Podia in het beheer |
| Blokkenschema | `#/timetable` | een kolom per podium, streep op nu; keuze lijst of schema blijft bewaard |
| Onze plek | `#/plek/x/y` | ontmoetingsplek op de kaart in procenten, te delen als link; geen live-locatie |
| Zoeken | `#/zoek` | acts, plekken en teksten |
| Paklijst, vragen | `#/info/paklijst`, `#/info/vragen` | tekst van de soort Paklijst (elke regel met "- " is af te vinken) en Veelgestelde vragen (in te klappen) |
| Mijn line-up | `#/poster` | een affiche (1080×1920) van je favorieten, getekend op een canvas op het toestel, met hoogstens drie foto's van je acts en je voornaam als je die invulde; bewaren of delen als plaatje |

Alles achter het hekje komt nooit bij de server. Een gedeelde link bevat alleen
nummers van acts of een plek op de kaart.

**Noodmelding.** Onder App en tellingen zet de organisatie één bericht bovenaan
elk scherm (onweer, ontruiming); aan en uit komen in het auditlog
(`bezoekers.alert_on`, `bezoekers.alert_off`). Het pakket heeft dan `alert`
met een id per melding: wie de vorige wegtikte ziet een nieuwe toch. De app
haalt het pakket op als je haar opent en elke vier minuten zolang zij open
staat; voor wie de app niet open heeft is er de pushmelding.

**Drukte.** Onder Drukte tikt de organisatie per plek (eten en drinken,
voorzieningen, attracties, kids) rustig, druk of heel druk (`Poi.crowd`, audit
`bezoekers.crowd`). Het pakket geeft een drukte alleen mee als zij jonger is
dan 45 minuten (`CROWD_MINUTES`), en de app laat haar na die tijd zelf ook
los.

**De schakelaar.** Zolang de app dicht is (Organisatie, Bezoekersapp, App en
tellingen), ziet het publiek "komt eraan", geeft het pakket alleen
`{"open": false}` en bestaan de afbeeldingen niet. Openen en sluiten komt in
het auditlog (`bezoekers.app_opened`, `bezoekers.app_closed`). Op hetzelfde
scherm staat **Voorbeeld bekijken**: de app zoals het publiek haar ziet, op het
crew-adres, alleen voor de organisatie, zonder service worker en zonder
tellingen.

**Tellingen.** Bij de eerste start drie vragen die je mag overslaan: de cijfers
van de postcode (of "buitenland"), groepsgrootte en dagen; de leeftijd gaat
alleen als groep mee. De telefoon stuurt ze één keer naar `POST /api/telling`.
Die route: alleen JSON, hoogstens 1 KB, alleen waarden uit vaste lijsten
(`bezoekers/counts.py`), geen cookie, buiten de domeinlock, en een limiet per
IP-adres (`RATE_LIMIT_VISITOR_COUNT`, standaard 300 per uur: op 4G/5G delen
veel telefoons één adres). Per vraag wordt alleen opgeteld (`VisitorCount`);
welke antwoorden bij elkaar horen wordt niet bewaard. Wie wil, kan de tellers
opblazen; het zijn ruwe aantallen, geen administratie.

## Uiterlijk: foto's en een kleur per dag

De app is donker, met foto's en per dag een eigen kleur (roze, mint, geel,
lila, in de volgorde van het programma).

- **Sfeerfoto per dag**: *Bezoekersapp › dag aanpassen › Sfeerfoto*. Die staat
  groot bovenaan Nu, op het kaartje van de dag en achter het welkomstscherm.
  Kies een liggende foto zonder tekst erin en zonder bezoekers groot in beeld.
  Zonder foto is het vak een kleurvlak in de kleur van de dag.
- **Foto per act**: die stond er al; hij staat nu ook klein in de lijsten en
  groot bovenaan de pagina van de act. Zodra één act een foto heeft, krijgen
  acts zonder foto hun beginletter, zodat de lijst recht blijft.
- **Tribute van** en **Luisteren** bij een act: de app toont "Tribute: Bon
  Jovi" en een knop *Luister op Spotify* of *Bekijk op YouTube*. De link mag
  alleen naar Spotify of YouTube wijzen (`forms.LISTEN_HOSTS`); de app speelt
  zelf niets af en laadt niets van die diensten tot je op de knop tikt.

## Pushmeldingen

`bezoekers/push.py`. Een bezoeker zet ze aan onder Info; de telefoon stuurt zijn
pushadres, gekozen dagen en favoriete acts naar `POST /api/push` (en bij elke
nieuwe favoriet opnieuw). De organisatie zet berichten klaar onder Meldingen;
`manage.py bezoekers_meldingen` (op Railway elke halve minuut) verstuurt wat
aan de beurt is en de herinneringen een kwartier voor een favoriete act. Een
push is leeg en wekt alleen de service worker; die haalt
`/api/meldingen.json` op (berichten van de laatste zes uur en acts die zo
beginnen) en laat zien wat bij de dagen en favorieten van die telefoon hoort.
Op een iPhone werkt het alleen als de app op het beginscherm staat (iOS 16.4+).
Zolang de app dicht is, gaat er niets weg. Een abonnement dat 120 dagen niets
van zich liet horen, wordt opgeruimd; een pushdienst die zegt dat het adres
niet meer bestaat, ook.

## Feedback na een dag

`bezoekers/feedback.py`. Voor elke zichtbare showdag zet de meldingenronde één
bericht klaar voor een kwartier na sluiten: "Hoe vond je <dag>?", voor wie die
dag koos (`VisitorMessage.feedback_day`). Het staat bij Meldingen en is daar
tegen te houden; een tegengehouden vraag komt niet terug. Een tik op de melding
opent `#/feedback/<dag>`: een cijfer van 1 tot 10 en twee korte teksten (wat
was er vet, wat kan beter, elk hoogstens 500 tekens). Wie geen meldingen heeft,
ziet de vraag drie dagen op Nu als hij die dag koos of er een favoriet had.
`POST /api/feedback` neemt alleen een zichtbare dag aan, vanaf het openen tot
zeven dagen na sluiten; er wordt niets over het toestel of het adres bewaard
(het adres telt alleen mee voor `RATE_LIMIT_VISITOR_FEEDBACK`). Het beheer
(Bezoekersapp, Feedback) toont per dag het gemiddelde, hoe vaak elk cijfer en
de teksten, en kan een antwoord weghalen (audit
`bezoekers.feedback_deleted`). Na 400 dagen gaat een antwoord vanzelf weg.

## Menukaart per kraam

`MenuItem` hangt aan een punt op de kaart (`Poi`): naam, prijs in munten (mag
leeg, één decimaal), een korte toelichting en twee vinkjes (vegetarisch,
alcoholvrij). Hoogstens 80 regels per punt. Beheer: *Plattegrond › punt ›
Menukaart* (`bezoekers/views_menu.py`). Vullen kan met de hand of met een
upload: `bezoekers/menu.py` maakt van Excel, csv of tekst platte tekst en laat
een pdf of foto zoals hij is; `festival.ai.read_menu` (Claude) maakt er
regels van. Dat is een voorstel op een eigen scherm: er wordt pas iets
opgeslagen als iemand de aangevinkte regels overneemt, naar keuze in plaats van
de huidige kaart. Zonder `ANTHROPIC_API_KEY` is het uploadvak er niet. De kaart
gaat mee in het inhoudspakket als `menu` bij het punt en is dus pas zichtbaar
als de plattegrond dat is. In de app: `#/menu` (alle kramen, filter) en
`#/menu/<punt>`.

## Verloren en gevonden

`bezoekers/lost.py`. Onder Hulp staat *Iets verloren of gevonden?*
(`#/gevonden`): soort, wat, waar ongeveer, wanneer ongeveer, naam en telefoon
of e-mail. Wie iets kwijt is moet bereikbaar zijn; wie iets vond mag anoniem
blijven. `POST /api/gevonden` neemt alleen die velden aan (hoogstens 2 kB),
alleen als de app open is en van zeven dagen voor de eerste showdag tot
veertien dagen na de laatste (anders 410), met `RATE_LIMIT_VISITOR_LOST` per
adres (standaard 100 per uur, IPv6 per /48, en alleen een geldige melding telt mee) en een plafond op het aantal open meldingen. Er
wordt niets over het toestel of het adres bewaard, en er gaat nooit iets van
terug naar het publiek: de lijst staat alleen in het beheer (*Gevonden
voorwerpen*, `bezoekers/views_lost.py`), waar je een notitie bewaart, afhandelt,
weer openzet, weghaalt of zelf iets noteert. De auditregels
(`bezoekers.lost_added`, `_handled`, `_deleted`) noemen alleen de soort. De
meldingenronde ruimt op (`lost.tidy`): dertig dagen na de laatste showdag is
alles van die editie weg; zonder showdagen na negentig dagen.

## Liedboek

Een tekst van de soort Liedboek (Bezoekersapp, Teksten) is een lied: de kop
de titel met het nummer uit de codex ervoor, de tekst het lied met een witregel
tussen de coupletten. In de app staat het onder Info en, op een dag met
"cantus" in de naam, als snelknop op Nu (`#/liedboek`, zoeken op titel,
nummer of tekst). Een lied staat in grote letters, in vier standen; zolang het
open is blijft het scherm aan (Wake Lock). Alleen liederen die KOZ mag
publiceren: traditionele, of met toestemming.

## Na het festival

`bezoekers/survey.py`, scherm **Na afloop** (`Farewell`). Na het sluiten van de
laatste zichtbare dag laat Nu (en `#/bedankt`) het bedankscherm zien: een foto,
een kop en tekst, knoppen voor voorverkoop, vrijwilliger worden en de
nieuwsbrief (alleen die met een adres; alleen `https://` of `http://` gaat naar
buiten), en het aftellen naar de eerste dag van de volgende editie (ver weg in
dagen, binnen een maand tot op de minuut).

Daaronder de **mini-enquête**: een cijfer voor het hele festival en tikken wat
er top was en wat je miste, uit hooguit twaalf keuzes per vraag (in te stellen
op Na afloop). Geen vrije tekst, dus de uitkomst is alleen cijfers en aantallen
(`FestivalRating`: cijfer en keuzes, geen toestel of adres). `POST /api/enquete`
neemt alleen keuzes uit de lijst aan, vanaf het sluiten van de laatste dag tot
30 dagen daarna, met `RATE_LIMIT_VISITOR_SURVEY` per adres en een plafond van
20.000 antwoorden. De dag na de laatste dag om 12:00 zet de meldingenronde één
vraag klaar (`VisitorMessage.survey`); een tik opent `#/bedankt`. Hij staat bij
Meldingen en is daar tegen te houden. De uitkomst staat onder Feedback, *Het
hele festival*: gemiddelde, hoe vaak elk cijfer en per keuze hoe vaak. Na 400
dagen gaat een antwoord vanzelf weg.

## Partners, routeknop, fiets of auto

- **Partners** (tegel *Mede mogelijk gemaakt door*): de sponsoren met hun
  logo, op Nu, onderaan Info en op het bedankscherm; de grote bovenaan. De
  bezoekersapp heeft hiervoor geen eigen lijst: het komt uit Sponsoring
  (`sponsoring.services.app_partners`, zie `docs/SPONSORING.md`). Het scherm
  Partners laat alleen zien wat er staat. Naar buiten gaan alleen naam,
  website en logo. Het logo van een sponsor zonder toegezegde deal of zonder
  recht erop bestaat niet voor het publiek.
- **Routeknop** (Teksten, onderaan): het adres achter de knop Route bij
  Bereikbaarheid (Apple Kaarten op een iPhone of Mac, anders Google Maps), met
  een knop naar 9292. Leeg: geen knop. Standaard Walsbergseweg, Deurne.
- **Fiets of auto**: de parkeerplaatsen liggen buiten de plattegrond, dus de
  app gebruikt de gps. Bij Bereikbaarheid (Info) en onder de kaart tik je op
  "Mijn fiets staat hier" of "Mijn auto staat hier"; de plek (en een notitie
  zoals "rij C") blijft op de telefoon (`koz.parkeer`). "Loop erheen" opent de
  looproute in Apple Kaarten of Google Maps; pas dan gaat de plek naar hen.
  Zonder toestemming voor de locatie blijft alleen de notitie. Tot vier uur na
  het sluiten van een dag staat op Nu een kaartje met de looproute.

## De speurtocht "Bouw de robot"

Het ontwerp staat in `Bezoekers app/02-KOZ-Kids-game.md`. Op het terrein
hangen borden met een QR-code; elk bord is een onderdeel van de robot. Per bord
is er een opdracht voor drie niveaus (Robotje, Uitvinder, Meester-uitvinder).

- **Waar:** de tab Kids in de app (`bezoekers/static/bezoekers/kids.js` en
  `kids.css`), alleen als de speurtocht zichtbaar staat. kids.js laadt vóór
  app.js en krijgt van app.js zijn hulpjes (`window.KOZRobot`).
- **Geen server, geen account.** Spelers (bijnaam en niveau), voortgang en
  diploma staan in localStorage; meerdere kinderen op één telefoon kan. Er is
  geen publieke route bij gekomen: alles werkt zonder netwerk.
- **De QR-code** bevat `https://<VISITOR_HOST>/#/robot/bord/<code>`. Het deel
  achter het hekje komt nooit bij de server, en de app opent er ook offline op.
  Onder de QR staat de code om in te typen. In de app scant de camera met de
  scanner van de crew-app (`static/uren/qr-scanner.umd.min.js`, MIT): die
  gebruikt `BarcodeDetector` waar die bestaat (Android) en anders zijn eigen
  decoder in een worker (iPhone). Alleen op de app-pagina staat daarvoor
  `worker-src 'self' blob:` in de CSP; scanner en worker werken offline.
- **Meenemen:** op een iPhone bewaren Safari en de app op het beginscherm de
  robot apart. Onder Spelers kopieer je je robots als code (`KOZ1…`) of deel je
  een link `#/robot/mee/<code>`; plakken of openen voegt ze toe, er gaat niets
  verloren. Alles wordt gecontroleerd; een diploma telt alleen mee met een
  geldige code en alle borden af. In Safari staat een tip om eerst de app op
  het beginscherm te zetten. De app vraagt `navigator.storage.persist()`.
- **De robot leeft:** elk onderdeel laat hem iets doen (antenne knippert, ogen
  knipperen, hart klopt, armen zwaaien, met benen danst hij; klaar: hij danst
  en glimt). Hij praat in een tekstballon: bij de start, bij elk onderdeel, bij
  fout (hij schudt zijn hoofd), hint en oplossing, en hij stelt de opdracht.
  Woordantwoorden van vijf letters of meer mogen één tikfout hebben.
- **De stem:** de zinnen van de robot, de uitleg en de opdrachten zijn
  ingesproken met Piper (stem "pim", nl_NL, CC0) door een vocoder (`scripts/stem_piper.py`, mix "vocoder-dik") en staan als mp3 in
  `bezoekers/static/bezoekers/stem/` (`bezoekers/voice.py`). Het pakket noemt ze
  onder `hunt.voice`; de app zoekt bij een tekst het bestand op
  (sha256 van "koz-stem2:" en de tekst). Een tekst zonder bestand leest de
  telefoon zelf voor. **Na het wijzigen van opdrachten** of de zinnen in
  kids.js: `node scripts/stem.mjs` (Docker), committen en uitrollen. De
  robotstem staat aan; onder de robot zet je hem uit.
- **Wat in het pakket staat** (`bezoekers/hunt.py`, elk veld bij naam): posten,
  opdrachten en hun antwoorden (de app moet zonder netwerk nakijken en na drie
  keer fout de oplossing tonen). De codes van de borden, van de verenigingen en
  het geheime woord staan er alleen als SHA-256-hash in. Dat is geen echte
  beveiliging (de codes zijn kort), wel genoeg om ze niet zomaar uit het pakket
  te lezen.
- **Opdrachten:** scannen, doe-opdracht (de ouder bevestigt), getal,
  meerkeuze, woord, schuifpuzzel, memory en vereniging-code. Na twee keer fout
  de hint, na drie keer de oplossing en toch het onderdeel; een
  verenigingscode moet je echt bij de workshop halen.
- **Beloning:** een complete robot geeft een diploma met een willekeurige code
  van zes tekens. De infostand typt die in (Speurtocht, Beloning uitgeven); een
  code krijgt maar één beloning (`HuntReward`, met audit
  `bezoekers.hunt_reward`). Er wordt niets over het kind bewaard.
- **Zonder telefoon:** de stempelkaart om af te drukken, uit dezelfde posten.
- **Tip voor de ouder** (per bord, veld *Tip voor de ouder*): staat ingeklapt
  onder de opdracht en al bij het zoeken van het bord, en kan worden
  voorgelezen. Waar je het samen over kunt hebben, of hoe je helpt
  zonder het antwoord te verklappen.
- **Aankleden:** zodra de kop er is kiest een kind een kleur en iets om aan te
  trekken (pet, zonnebril, strik; de kroon zodra de robot af is). Het staat bij de speler in localStorage en
  gaat mee in de code van Meenemen.
- **Gouden kroon:** is de robot af, dan kan hij ook een gouden kroon op (bij
  Kleed je robot aan op het diploma). De robot zegt er iets bij.
- **Geheime code (Meester-uitvinder):** het voorbeeld gebruikt STROOM, één
  letter per bord: de letters zetten de robot aan. Een speurtocht die nog
  precies het oude voorbeeld met ROBOT had, is bij migratie 0012 omgezet.
- **Diploma als plaatje:** *Bewaar of deel je diploma* tekent het diploma op
  een canvas (1080 × 1350, bijnaam, robot met kleur en kleding, niveau) en
  deelt het met de deelknop van de telefoon, anders als download. Zonder de
  code voor de beloning: het plaatje gaat de groepsapp in.

## Gebruik van de app meten

Onder Bezoekersapp, **Gebruik** (`bezoekers/usage.py`, `views_usage.py`) ziet
de organisatie hoeveel telefoons de app nu open hebben (ververst elke halve
minuut), en per dag en per uur: toestellen, keer geopend, minuten, het drukste
moment en welke schermen en acties het meest gebruikt werden.

Alles is een optelling (`VisitorUsage`): per vijf minuten (open), per uur of per
dag. Een open app stuurt elke twee minuten en bij wegklikken wat er sinds de
vorige keer gebeurde (`POST /api/gebruik`): schermen en acties uit een vaste
lijst, seconden in beeld, en of het het begin van een sessie, de eerste keer
vandaag of de allereerste keer is. Die laatste twee onthoudt de telefoon zelf
als datum. De sessiecode is willekeurig, leeft alleen in het geheugen van de
app en staat hier alleen als hash, een uur lang, om een telefoon binnen vijf
minuten niet dubbel te tellen (`VisitorPresence`). Geen toestel-id, geen
internetadres, geen combinatie van gegevens.

Onder Info, Jouw gegevens, Privacy staat het in de app, met de knop *Niet
meetellen*. De limiet per adres is ruim (`RATE_LIMIT_VISITOR_USAGE`, 20.000
per uur): op het terrein delen veel telefoons één adres van de provider.

## Wat naar buiten gaat

Eén bestand, het inhoudspakket: `GET /api/inhoud.json`. De telefoon bewaart het
en werkt daarna zonder netwerk. `bezoekers/content.py` bouwt het en is de enige
plek waar gegevens naar het publiek gaan; elk veld staat daar bij naam.

**Niets is zichtbaar tot iemand het zichtbaar maakt.**

| Wat | Zichtbaar als |
|---|---|
| showdag | er een `DayInfo` is met het vinkje aan (een dag uit Inrichting begint dus verborgen) |
| act | `ActListing` met het vinkje aan, op een zichtbare showdag, met een begintijd |
| podium | er een zichtbare act op staat |
| plattegrond en punten, met de menukaart per punt | de kaart zichtbaar is gemaakt; een nieuwe upload begint weer verborgen |
| tekst (info, hulp) | `InfoBlock` met het vinkje aan |
| sponsor en logo | een toegezegde deal (of verder) met recht op een logo in de app |
| sponsoren voor de website (`/api/sponsoren.json`) | een toegezegde deal (of verder) met een plek op de website en een logo; ook als de app dicht is |
| bedankscherm, foto, keuzes van de enquête | altijd (de app toont het pas na de laatste dag) |
| alles hierboven | bovendien alleen als de app open is |
| foto van een act, kaartbeeld | hetzelfde als hierboven (`visible_listings`, `visible_map`) |
| sfeerfoto van een dag (`/media/dag/…`) | de dag zichtbaar is (`visible_days`) |

- Een act staat ook bij Bands (`festival.Act`), met rider, contactpersoon en
  telefoonnummer. Wat het publiek ziet staat apart in `ActListing`.
- Wat vóór 05:00 begint hoort bij de nacht van de festivaldag (zelfde regel
  als het draaiboek).
- Zichtbaar maken en verbergen komt in het auditlog (`bezoekers.*`), net als
  elke wijziging aan iets wat het publiek al ziet (`bezoekers.public_changed`,
  met de namen van de gewijzigde velden, niet de tekst).
- Een dag openen om alleen de openingstijden in te vullen maakt hem niet
  zichtbaar: het vinkje staat standaard uit.

**Iets terughalen.** Het pakket wordt een minuut bewaard (`max-age=60`, met
`ETag`), afbeeldingen een uur. Verberg je een act of haal je een foto weg, dan
is die na hoogstens een uur overal weg bij wie online is. Een telefoon zonder
netwerk houdt zijn oude kopie tot hij weer verbinding heeft. Staat er later
een CDN voor, leeg dan na het verbergen ook de cache daarvan.

Afbeeldingen worden opnieuw als JPEG opgeslagen, zonder EXIF (locatie),
commentaar of kleurprofiel. De hash in het adres is geen geheim, alleen een
versie.

De test `test_only_named_fields_of_an_act_leave_the_building` bewaakt dat er
geen contactgegevens lekken. Faalt hij, los dan de oorzaak op.

## Beheer

Onder Organisatie, tab **Bezoekersapp** (`/organisatie/bezoekers/`), voor
iedereen met de module Organisatie.

| Scherm | Wat |
|---|---|
| Timetable | per showdag de acts, podia met kleur, openingstijden per dag, alles in één keer zichtbaar maken |
| Plattegrond | kaart uploaden, punten erop zetten door op de kaart te tikken, of een lijst punten importeren; per punt een menukaart, met de hand of uitgelezen uit een upload |
| Teksten | praktische info, veelgestelde vragen, paklijst, liedboek en hulp en nood; het adres van de routeknop; de opzet klaarzetten (alleen wat er nog niet is, verborgen, met [haken] waar nog iets moet; `bezoekers/texts.py`) |
| Drukte | per plek met één tik rustig, druk of heel druk; voor op de telefoon tijdens het festival |
| Meldingen | pushberichten klaarzetten, inplannen of tegenhouden; hoeveel telefoons meldingen aan hebben |
| Gevonden voorwerpen | wat bezoekers als verloren of gevonden meldden; afhandelen met een notitie, zelf noteren, weghalen |
| Feedback | per dag het gemiddelde cijfer, hoe vaak elk cijfer en de teksten; een antwoord weghalen; de uitkomst van de mini-enquête |
| Na afloop | het bedankscherm (foto, tekst, knoppen, volgende editie) en de keuzes van de mini-enquête |
| Partners | wat er op de tegel Mede mogelijk gemaakt door staat (alleen kijken; bijhouden bij Sponsoring) |
| Speurtocht | posten en opdrachten per niveau, het voorbeeld uit het ontwerp klaarzetten, borden en stempelkaart afdrukken, beloning uitgeven |
| App en tellingen | de schakelaar, de noodmelding, wat er zichtbaar staat, het voorbeeld en de tellingen |

**De kaart van 2027** is getekend uit de terreintekening (DWG). De bestanden
staan in `Bezoekers app/plattegrond/` naast deze repo: `parse.js` leest de
objectenlijst uit DWG TrueView (`LIST`, `ALL`), `kaart.js` tekent de kaart en
schrijft `punten.json`, `render.sh` maakt er `kaart.png` van. Verandert de
tekening: opnieuw draaien, `kaart.png` uploaden en `punten.json` importeren
(bestaande punten worden overgeslagen; verplaatste punten haal je eerst weg).

**De teksten van 2027** komen uit het ontwerp, de plattegrond en
www.koz-festival.nl (gelezen op 30 november 2026). `koz_bezoekersapp_teksten`
(in het startscript, één keer: auditregel `bezoekers.auto_texts_2027`) zette
klaar wat er nog niet was, maakte zichtbaar wat af is en zette de speeltijden
van KOZ-Cantus en KOZ-Tribute als acts in de timetable (een act die er bij
Bands al stond, bleef zoals hij was). Het adres is Walsbergseweg, Deurne
(besluit van de eigenaar); zaterdag sluit om 01:00 (ook op de website, sinds 1 december 2026).
`koz_bezoekersapp_hulpteksten` (startscript, één keer: auditregel
`bezoekers.auto_help_texts_2027`) vulde de laatste teksten met [haken] in: EHBO,
hulp, kind kwijt en garderobe noemen alleen wat zeker is. De plek en tijden van
de EHBO, een infostand en de garderobeprijs staan nergens; vult de organisatie
die later in, dan in het beheer.

`koz_bezoekersapp_podia` (ook in het startscript, één keer: auditregel
`bezoekers.auto_stages_2027`) zette Mainstage vooraan, dan KOZ Harder en KOZ
Groove (besluit van de eigenaar, 1 december 2026).

`koz_bezoekersapp_bereikbaarheid` (startscript, één keer: auditregel
`bezoekers.auto_travel_text_2027`) vulde de tekst Bereikbaarheid aan met fiets en
trein (station Deurne), alleen als hij nog de oude opzet was. Een buslijn naar
het terrein noemen we niet: die is niet zeker.

Naam, dag en tijden van een act zijn hier en bij Bands dezelfde. Een beheerder
zet het programma van de editie (de vier onderdelen van 2027 met hun
openingstijden) met één knop klaar, zolang er nog geen showdagen zijn
(`bezoekers/programme.py`).

## Uitrollen

| Variabele | Waarde |
|---|---|
| `VISITOR_HOST` | `app.koz-festival.nl` |
| `CSRF_TRUSTED_ORIGINS` | ongewijzigd; het bezoekersadres heeft geen formulieren |

`ALLOWED_HOSTS` krijgt het bezoekersadres vanzelf erbij. In Railway: het
domein toevoegen onder Settings, Networking (poort 3000, net als het
crew-adres) en bij de DNS-beheerder de CNAME zetten die Railway opgeeft.

## Afspraken

- **Geen koppeling met het ticketsysteem.** De app is anoniem: geen account,
  geen ticketcode.
- **Bezoekersgegevens op hoofdlijnen.** Bij de eerste start drie vragen die je
  mag overslaan: postcode (vier cijfers), groepsgrootte en welke dagen. Ze
  worden als tellingen opgeslagen, los van het toestel.
- **Naam en leeftijd** maken de app persoonlijker (begroeting, diploma, advies
  voor het niveau van de speurtocht). Ze blijven op het toestel; naar de
  server gaat hoogstens een leeftijdsgroep als telling. Van kinderen wordt
  niets opgeslagen dat naar een persoon leidt.
- **Cloudflare** kan er later voor. De publieke inhoud heeft daarom nu al de
  juiste cache-koppen en geen `Vary: Cookie`. De beslissing valt bij de
  belastingtest in april (12.000 bezoekers op zaterdag, alleen 4G/5G). Achter
  Cloudflare moet het afzenderadres voor de snelheidslimieten uit de kop van
  Cloudflare komen; dat is dan nog te bouwen.

## Bekende grenzen

Uit de beveiligingsreview van 28 november 2026; bewust nog niet opgelost.

- **Eén proces voor crew en publiek.** De bezoekersapp deelt de webworkers
  (nu 2 × 2) en de databaserol met de crew-app. Op een festivaldag kan druk
  bezoekersverkeer het klokken vertragen, en een fout aan de publieke kant
  kan bij crewgegevens. Vóór het festival: de bezoekersapp als eigen
  Railway-service uit dezelfde image draaien (met een databaserol die alleen
  de tabellen van `bezoekers` en de showdagen mag lezen), of een CDN ervoor.
  Beslissen bij de belastingtest.
- **Afbeeldingen inlezen gebeurt binnen de domeinlock** (`uren/locking.py`):
  een kaart, foto of logo uploaden in het beheer houdt het klokken even op.
  Niet op een festivaldag doen. (De bijlagen van de crew-app en de publieke
  routes voor feedback en de enquête wachten sinds december 2026 niet meer op
  die lock, zie `UNLOCKED_VIEWS`.)
- **Geen snelheidslimiet op de publieke routes.** Ze zijn goedkoop (pakket uit
  het geheugen, een verkeerd afbeeldingsadres raakt de bytes niet), maar een
  CDN is de echte bescherming.
- **Beheer over edities heen.** Een organisator kan via een nummer in het
  adres ook een act, podium of punt van een eerdere editie aanpassen, net als
  bij Bands.
- **Oplopende nummers** in het pakket verraden hoeveel acts er nog niet zijn
  aangekondigd.
- De kop `Cross-Origin-Resource-Policy: same-origin` geldt ook hier: act-foto's
  zijn niet in te sluiten op de website. Camera en locatie mogen alleen op de
  app-pagina zelf (`camera=(self)`, `geolocation=(self)`): de camera voor het
  scannen van de speurtocht, de locatie voor "Mijn fiets staat hier"
  (`uren/middleware.py`). Elders op beide adressen staan ze uit.

- **Een diploma is na te maken.** Het spel kijkt offline na, dus de antwoorden
  en de (korte) codes zitten in het pakket en de diplomacode wordt op de
  telefoon gemaakt. Wie localStorage aanpast of een nieuwe speler maakt, kan
  een nieuw diploma halen. De infostand geeft per code één beloning; kijk bij
  twijfel naar de robot op de telefoon of vraag de stempelkaart.
- **Nep-aanmeldingen voor pushmeldingen.** Een verzonnen pushadres van Apple
  komt door de controle en blijft staan tot het 120 dagen stil is. Daarom
  hoogstens 100 nieuwe telefoons per adres per uur, 3000 voor alle adressen
  samen en 30.000 in totaal (`RATE_LIMIT_VISITOR_PUSH_NEW`,
  `RATE_LIMIT_VISITOR_PUSH_NEW_TOTAL`, `VISITOR_PUSH_MAX`; tellers in de
  database; een bestaande telefoon mag altijd bijwerken), de limiet per adres
  telt een IPv6-aansluiting als één /64-blok, en herinneringen gaan in een
  ronde vóór berichten. Wie veel adressen heeft, kan het uurplafond nog steeds
  vullen; dan komen echte bezoekers er dat uur niet bij.
- **Feedback** heeft een plafond van 10.000 antwoorden per dag
  (`VISITOR_FEEDBACK_MAX_PER_DAY`). Wie veel adressen heeft, kan dat vullen;
  het beheer toont per dag de nieuwste 200 teksten.
- **Codes van de speurtocht** staan als hash zonder sleutel in het pakket en
  zijn kort, dus in seconden terug te rekenen; een woord- of keuzeantwoord
  staat er gewoon in (offline nakijken en hints). Dat is bewust: het is een
  kinderspel.
- **Eenmalige startcommando's** kijken eerst naar hun auditregel en hebben
  geen slot. Met meer dan één Railway-replica die tegelijk start kunnen ze
  dubbel werk doen; zet dan een `pg_advisory_lock` om elk commando.
- **De limieten per adres** kloppen alleen met `TRUST_PROXY_HEADERS=1` en
  `TRUSTED_PROXY_IPS` op Railway (`docs/RAILWAY.md`); zonder die twee delen
  alle bezoekers één adres. Abonnementen
  waar Apple "onbekend apparaat" (400) op zegt worden nog niet opgeruimd: dat
  zit in de gedeelde code van de crew-app, waar een 403 ook "verkeerde sleutel"
  kan betekenen.

## Nog te bouwen

1. Speurtocht, later: stickers per onderdeel bij de verenigingen, plaatjes bij
   opdrachten, en tellingen van hoeveel kinderen meedoen en klaar zijn.
2. Drukte vanuit de crew-app: nu kan alleen wie de module Organisatie heeft
   het scherm Drukte gebruiken. Het ontwerp wil dat barcrew het met één tik
   doet.
3. Een sponsor per speurtochtbord, partners als punt op de kaart, en de
   aftermovie op het bedankscherm zodra die er is (ontwerp, Plus).
4. Vóór er bezoekersdata in komt: back-ups op Railway (`docs/RAILWAY.md`).
5. Een verzender voor pushmeldingen die duizenden toestellen aankan blijft
   een punt voor de belastingtest in april.
