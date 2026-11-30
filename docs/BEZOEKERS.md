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

Alles op het bezoekersadres is openbaar en, op één route na, alleen-lezen.
De middleware dwingt dat af vóór de rest van de app een verzoek ziet:

- alleen GET en HEAD; al het andere krijgt een kale 405 en komt dus niet bij
  de CSRF-controle, de domeinlock of het inlezen van een upload. De enige
  uitzondering is `POST /api/telling` (zie Tellingen hieronder);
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
eerste keer zonder netwerk werkt; `/manifest.webmanifest` maakt haar
installeerbaar. `?nu=2027-05-08T21:00` achter het adres laat de app doen alsof
het dan is, om het festival vooraf te bekijken.

Favorieten, naam en leeftijd staan alleen op het toestel (localStorage).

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

## Pushmeldingen

`bezoekers/push.py`. Een bezoeker zet ze aan onder Info; de telefoon stuurt zijn
pushadres, gekozen dagen en favoriete acts naar `POST /api/push` (en bij elke
nieuwe favoriet opnieuw). De organisatie zet berichten klaar onder Meldingen;
`manage.py bezoekers_meldingen` (op Railway elke halve minuut) verstuurt wat
aan de beurt is en de herinneringen tien minuten voor een favoriete act. Een
push is leeg en wekt alleen de service worker; die haalt
`/api/meldingen.json` op (berichten van de laatste zes uur en acts die zo
beginnen) en laat zien wat bij de dagen en favorieten van die telefoon hoort.
Op een iPhone werkt het alleen als de app op het beginscherm staat (iOS 16.4+).
Zolang de app dicht is, gaat er niets weg. Een abonnement dat 120 dagen niets
van zich liet horen, wordt opgeruimd; een pushdienst die zegt dat het adres
niet meer bestaat, ook.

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
| plattegrond en punten | de kaart zichtbaar is gemaakt; een nieuwe upload begint weer verborgen |
| tekst (info, hulp) | `InfoBlock` met het vinkje aan |
| alles hierboven | bovendien alleen als de app open is |
| foto van een act, kaartbeeld | hetzelfde als hierboven (`visible_listings`, `visible_map`) |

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
| Plattegrond | kaart uploaden, punten erop zetten door op de kaart te tikken, of een lijst punten importeren |
| Teksten | praktische info en hulp en nood; een opzet klaarzetten (verborgen, met [haken] waar nog iets moet) |
| Meldingen | pushberichten klaarzetten, inplannen of tegenhouden; hoeveel telefoons meldingen aan hebben |
| App en tellingen | de schakelaar, wat er zichtbaar staat, het voorbeeld en de tellingen |

**De kaart van 2027** is getekend uit de terreintekening (DWG). De bestanden
staan in `Bezoekers app/plattegrond/` naast deze repo: `parse.js` leest de
objectenlijst uit DWG TrueView (`LIST`, `ALL`), `kaart.js` tekent de kaart en
schrijft `punten.json`, `render.sh` maakt er `kaart.png` van. Verandert de
tekening: opnieuw draaien, `kaart.png` uploaden en `punten.json` importeren
(bestaande punten worden overgeslagen; verplaatste punten haal je eerst weg).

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
- **Afbeeldingen inlezen gebeurt binnen de domeinlock** (`uren/locking.py`),
  net als de bijlagen van de crew-app: een kaart uploaden houdt het klokken
  even op. Niet op een festivaldag doen.
- **Geen snelheidslimiet op de publieke routes.** Ze zijn goedkoop (pakket uit
  het geheugen, een verkeerd afbeeldingsadres raakt de bytes niet), maar een
  CDN is de echte bescherming.
- **Beheer over edities heen.** Een organisator kan via een nummer in het
  adres ook een act, podium of punt van een eerdere editie aanpassen, net als
  bij Bands.
- **Oplopende nummers** in het pakket verraden hoeveel acts er nog niet zijn
  aangekondigd.
- De koppen `Cross-Origin-Resource-Policy: same-origin` en
  `Permissions-Policy: geolocation=()` gelden ook hier: act-foto's zijn niet
  in te sluiten op de website, en "waar ben ik" op de kaart kan pas als die
  kop voor het bezoekersadres wordt verruimd.

## Nog te bouwen

1. De speurtocht "Bouw de robot" met beheer, QR-borden en stempelkaart.
4. Vóór er bezoekersdata in komt: back-ups op Railway en de VAPID-sleutels
   (`docs/RAILWAY.md`).
