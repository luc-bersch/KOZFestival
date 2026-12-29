# KOZ Festival-app

FeestBouwers is hierin de urenmodule (`uren/`). Alles wat de festival-app
daaraan toevoegt staat in de Django-app `festival/`.

## Modules

| Module | Wat | Wie |
|---|---|---|
| Uren | klokken, eigen uren, tegoeden (`uren/`, start op `/klokken/`) | het recht "eigen uren" |
| Organisatie | taken, besluiten, Mijn week, draaiboek, contacten, checklists en bands klaarzetten | module `organisatie` |
| Opbouw | checklists bekijken en afvinken | module `opbouw`, en de organisatie |
| Bands | per act de rider afvinken in twee stappen: vooraf geregeld, op de dag klaar. Een riderregel is een taak in de categorie Riders (`Task.act`) en staat dus ook bij Taken: geregeld = bezig, klaar = klaar. Een AI-dienst kan de rider uitlezen en de regels voorstellen (`docs/BANDS.md`) | module `bands`, en de organisatie |
| Vormgeving | de bestellijst drukwerk voor TVE met de juiste bestandsnamen, en drukklare ontwerpen in de huisstijl voor de vaste borden (`docs/VORMGEVING.md`) | module `vormgeving`, en de organisatie |
| Sponsoring en vrijkaarten | pakketten, relaties, sponsordeals met factuur in WeFact, vrijkaartenlijst (`sponsoring/`, `docs/SPONSORING.md`) | module `organisatie` |

Beheerders mogen alles. Modules stel je in onder Beheer, Crew, bij het account
of de uitnodiging (`festival/access.py`, tabel `ModuleAccess`). Een groepslink
kan alleen Uren en Opbouw uitdelen (bij Bands staan telefoonnummers van
artiesten). Iedereen komt binnen op het startscherm
(`/`, `festival/views_start.py`), dat per module een blok toont.

Een module toevoegen: een waarde in `ModuleAccess.Module`, een regel in
`MODULE_HINTS`, een decorator in `access.py`, een blok op het startscherm en de
routes in `festival/urls.py`. De vinkjes onder Crew verschijnen vanzelf.

Sponsoring en vrijkaarten staan in de Django-app `sponsoring/`, onder dezelfde
module Organisatie; zie `docs/SPONSORING.md`. 

**Drie soorten taken.** *Vooraf* is de actielijst van de organisatie (uit
vergaderingen), in te delen in eigen lijsten. *Bouw en breek* zijn de
checklists per plek, voor de opbouw of de afbraak (`BuildList.kind`), plus de
rider van elke band; de crew vinkt ze af in de crew-app. *Na afloop* is wat er
na het festival nog moet (bedanken, verantwoorden, facturen); die taken komen
elk jaar terug, en een taak zonder eigenaar herinnert de hele organisatie.
Vooraf en na afloop zijn `Task.phase`; `koz_na_het_festival` zet één keer de
taken voor ASML en Stichting Welzijnszorg klaar.

**Contact bij een taak.** Een taak kan naast *wie het doet* een contact van
buiten dragen (`Task.contact`, uit Contacten). Op de taak staan dan knoppen
WhatsApp, Bellen en Mailen (`festival/task_ask.py`): gewone links (`wa.me`, `tel:`,
`mailto:`) met de taak al in het bericht. De app verstuurt zelf niets en
bewaart niet dat er op getikt is.

**Afvinken ververst alleen de regel.** De vinkformulieren dragen `hx-post`,
`hx-select` en `hx-target="closest li"`: de view stuurt gewoon terug naar de
pagina, htmx haalt daar de eigen regel (en de tellers, `hx-select-oob`) uit.
Zonder JavaScript werkt het formulier als altijd. Komt er een andere pagina
terug (inloggen), dan gaat de browser daarheen (`static/uren/app.js`).

**Activiteiten** (`festival/activities.py`, `views_activities.py`): klussen
naast de bouwdagen met een aantal plekken. Klaarzetten op Backstage
(`/organisatie/activiteiten/`), inschrijven in de crew-app (`/activiteiten/`,
`festival/urls_crew.py`). Wie meegaat volgt uit de volgorde van inschrijven;
de rest staat op de wachtlijst en schuift vanzelf door.

**Vergaderingen** (`festival/views_meetings.py`, `/organisatie/vergaderingen/`,
Backstage): per vergadering de notulen of een geplakte transcriptie. Met
*Laten uitlezen* stelt de AI-dienst besluiten, acties en open punten voor
(`ai.read_minutes`); namen koppelt hij alleen aan accounts van de organisatie
(hij krijgt een genummerde lijst en mag alleen een nummer kiezen). Wat je
aanvinkt wordt een besluit (`Decision.meeting`) of een taak onder Vooraf
(`Task.meeting`, met melding aan wie hem krijgt); open punten komen bij de
vergadering en staan op het overzicht bij de volgende keer, samen met de
acties uit vergaderingen die nog niet klaar zijn. De tekst blijft bewaard tot
iemand *Notulen verwijderen* kiest, of tot hij bij het opruimen onder
Inrichting › Bewaren meegaat (2 jaar na de editie); besluiten en taken
blijven dan staan.

Een overleg is een *vergadering* of een *gesprek* met iemand van buiten, zoals
de stagebouwer (`Meeting.kind`, `Meeting.contact`; met een contact erbij is het
altijd een gesprek). De open punten en acties van een gesprek staan niet op het
overzicht en de agenda van de vergadering: de open punten komen bij het volgende
gesprek met hetzelfde contact, en het contact toont zijn gesprekken. *Laten
uitlezen* stelt ook een korte samenvatting voor (`Meeting.summary`, hoogstens
2000 tekens); die staat bovenaan het overleg en is aan te passen onder *Notulen
en gegevens*.

**Shots voor fotografen** (`festival/shots.py`, `festival/views_media.py`):
een regel van de soort *shot* heeft een prioriteit (Moet, Belangrijk, Leuk) en
een fotograaf: een account met de module **Media** (`RunItem.photographer`) of
een losse naam (`photographer_name`). De organisatie kent toe in het formulier
van de regel. Wie de module Media heeft, ziet onder `/organisatie/media/`
(op beide adressen, net als Bouw en breek) de shots van de editie, pakt een
vrij shot op, geeft een eigen shot terug en vinkt af; meer van de organisatie
ziet zo'n account niet. Op het scherm staat een geheugensteun voor push
(`data-push-hint`, `initPush` in `app.js`): alleen zichtbaar als het toestel
push kan, nog niet is aangemeld en niet *Niet nu* koos. Meldingen (`shots.after_save`, `before_delete`) gaan
alleen naar een fotograaf met een account en nooit naar wie de wijziging zelf
deed: toegekend, niet meer van jou, gewijzigd (dag, tijd, plek, titel) en
vervallen. Een groepslink kan de module Media niet uitdelen.
`festival/test_media.py` bewaakt dit.

**Showdagen delen** (`festival/sharing.py`, `GET /delen/<token>/` op de
crew-host): onderaan Showdagen maakt de organisatie per groep een deellink.
Geen login; het token in het adres is het slot (43 tekens, leesbaar bewaard
zodat de link later opnieuw te kopiëren is). Wat een groep ziet staat in
`PARTS`: media de shots en het programma, beveiliging het programma en het
draaiboek, organisatie en crew het programma. Media en crew zien alleen
optredens die ook in de bezoekersapp zichtbaar zijn. Een link van een vorige
editie werkt niet meer. Per regel gaan alleen tijd, wat,
waar en toelichting naar buiten (`_line`): niet wie van de organisatie het
doet, niet of iets is afgevinkt. Alleen media zien bij een shot de prioriteit
en de naam van de fotograaf. De pagina wordt niet bewaard door de browser en niet geïndexeerd;
met *Vernieuwen* haal je de laatste stand op. Hoogstens 3000 keer per uur per
adres (een festivalnetwerk deelt adressen).
`festival/test_delen.py` bewaakt dit, met dezelfde regel als
`test_beveiliging.py`. Let op: de toelichting van een draaiboekregel is voor
beveiliging zichtbaar; zet daar geen telefoonnummers of namen in.

**Contacten vanzelf bijwerken** (`festival/contact_api.py`,
`POST /koppeling/contacten/` op de crew-host): het verwerken van offertes en
facturen op de pc (skill koz-offerte-verwerken, `scripts/koz_contact.ps1`)
stuurt de leverancier hierheen. Geen login maar een sleutel in de kop
`Authorization: Bearer ...` (`CONTACTEN_API_KEY`, minstens 32 tekens; zonder
sleutel bestaat het adres niet). Met de sleutel kan alleen een contact worden
toegevoegd of aangevuld; lezen, overschrijven en verwijderen kan niet.
Bestaat het contact al (zelfde naam), dan worden alleen een leeg label en een
leeg *waarvoor* ingevuld. Een contactpersoon, telefoonnummer, e-mailadres of
website die er nog niet stond, komt als regel in de notitie ("Uit een verwerkt
document (datum): ..."); de organisatie neemt dat zelf over. Staat alleen het
e-mailadres al bij een contact met een andere naam, dan gebeurt er niets
("mogelijk dubbel"). Een bedrijf dat bij Sponsoring als relatie staat, wordt
overgeslagen. *Op de dag* en het aanspreekpunt zet de koppeling nooit. Een
nieuw contact krijgt in de notitie "Toegevoegd bij het verwerken van een
document". Hoogstens 120 verzoeken per uur per adres en 60 nieuwe contacten
per dag. Op de pc staat de sleutel in `%USERPROFILE%\.koz\contacten.key`;
`scripts/koz_contact.ps1 -NieuweSleutel` maakt er een en zet hem op het
klembord om in Railway te plakken. `festival/test_contact_koppeling.py`
bewaakt dit, met dezelfde regel als `test_beveiliging.py`.

**Opnemen**: met `ASSEMBLYAI_API_KEY` in Railway staat er bij een vergadering
een opnameknop; de uitgeschreven tekst komt onder de notulen. Zie
`docs/OPNAME.md`.

**Agenda maken** (`/organisatie/vergaderingen/agenda/`,
`festival/meeting_agenda.py`): zet de agenda voor de volgende vergadering
klaar uit de open punten van de vorige keer, de acties uit vergaderingen die
nog niet klaar zijn en de deadlines van de komende twee weken. Je vult hem vrij
aan; *Laten ordenen* (`ai.tidy_agenda`) stelt een volgorde met tijden voor,
die je eerst ziet. *Opslaan* maakt de nieuwe vergadering met de agenda erbij
(`Meeting.agenda`, af te drukken op de vergaderpagina).

**Vraag het de app** (`/organisatie/vraag/`, `festival/ask.py`, Backstage):
zoekt in besluiten, vergaderingen (notulen, agenda, open punten) en taken van
alle edities (de editie staat erbij), met Nederlandse woordstammen in
PostgreSQL en een GIN-index op dezelfde uitdrukking (`festival.0022_zoekindex`;
de uitdrukkingen staan in `festival/models.py`). Vindt dat niets, dan zoekt hij
letterlijk in de titels. Riderregels van Bands doen niet mee. *Vraag het de AI* (`ai.answer_question`) geeft een kort
antwoord dat alleen steunt op de gevonden stukken (om en om per soort, hoogstens
twaalf), met de bronnen erbij; alleen die stukken gaan naar de AI-dienst. In het auditlog staan alleen aantallen,
niet de vraag. Ook als zoekveld bovenaan Backstage › Start.

**Weekoverzicht** (`festival/weekly.py`): *Mijn week* toont naast je eigen
taken ook de deadlines van anderen deze week en nieuwe inschrijvingen voor
klussen. Op maandag vanaf acht uur krijgt iedereen van de organisatie één keer
een melding "Je week" (met push), en per mail als er mail is ingesteld en de
schakelaar onderaan *Mijn week* aan staat (`WeeklyMail`; standaard aan, de
schakelaar staat er alleen als er mail is). Mislukt het bij iemand, dan
probeert het volgende uur het opnieuw; ligt de server de hele maandag stil,
dan vervalt die week. Het uurcommando
`festival_herinneringen` verstuurt het; wie de week als eerste op
`WeeklyMail.last_week` zet, verstuurt, dus ook met meer servers gaat het één
keer.

De bezoekersapp (voor het publiek, op een eigen adres) en het beheer daarvan
staan in de Django-app `bezoekers/`; zie `docs/BEZOEKERS.md`.

Met de variabele `BACKSTAGE_HOST` staan de schermen van de organisatie
(sponsoring, vrijkaarten, contacten, draaiboek, bands, het beheer van de
bezoekersapp, besluiten, Inrichting) op een eigen adres, Backstage, en houdt
de crew-app alleen uren en taken; zie `docs/BACKSTAGE.md`.

## Wat waar staat

| Bestand | Inhoud |
|---|---|
| `festival/views_tasks.py` | taken, stappen, bijlagen, reacties, Mijn week; het takenscherm met lijsten, categoriefilter en snel toevoegen |
| `festival/views_lists.py` | takenlijsten (`TaskList`) en hun categorieën (`Category.task_list`) beheren; lijsten horen niet bij een editie; een categorie zonder lijst is algemeen en wordt onder Inrichting beheerd |
| `festival/views_build.py` | checklists |
| `festival/views_bands.py` | bands en riders |
| `festival/views_runsheet.py` | Showdagen: draaiboek per dag (tabel `RunItem`, met `kind`: draaiboek, programma of shot; `?soort=programma` en `?soort=shots` zijn de tabbladen Programma en Shots en effecten); optredens en aankomsten komen uit Bands; een festivaldag loopt tot 05:00 |
| `festival/views_contacts.py`, `contact_import.py` | contacten en leveranciers (tabel `Contact`) en de import uit Excel of CSV; horen niet bij een editie en gaan elk jaar mee; persoonsgegevens, dus alleen de organisatie |
| `festival/allowance.py`, `views_allowance.py` | vrijwilligersvergoeding, wettelijke bedragen |
| `festival/views_meetings.py` | vergaderingen, het voorstel uit de notulen en overnemen |
| `festival/views.py` | besluiten en Inrichting (edities, dagen, categorieën) |
| `festival/files.py` | foto's en pdf's inlezen, verkleinen, serveren |
| `festival/limits.py` | grenzen en snelheidslimieten |
| `festival/notify.py` | meldingen en herinneringen |
| `festival/rollover.py` | jaarlijkse taken en lijsten naar een nieuwe editie |

## Uren en vergoedingen

De urenmodule rekent tegoeden uit (`uren/credits_engine.py`); de festival-app
richt die in voor KOZ (`festival/allowance.py`, Beheer › Tegoeden ›
Vergoedingen, alleen beheerders).

- **Twee groepen**, afgeleid van de modules (`access.crew_group`): wie
  Organisatie heeft of beheerder is, hoort bij de KOZ-organisatie en
  registreert alleen uren. Wie alleen Opbouw heeft, is opbouwploeg en krijgt de
  vrijwilligersvergoeding. Een tegoedregel kan voor één groep gelden
  (`CreditRule.audience`, veld *Geldt voor*).
- **Regels**: het wettelijke uurbedrag voor alle uren, en per afbraakdag van de
  editie een vast bedrag van € 100 in plaats van het uurbedrag (vanaf één uur
  op die dag). *Inrichten* zet ze klaar; aanpassen kan onder Tegoeden, Regels.
- **Wettelijke bedragen** staan per jaar in `AllowanceLimits`. De
  herinneringstaak haalt ze in een nieuw jaar op bij de Belastingdienst en zet
  ze als voorstel neer; ze gelden pas na bevestiging door een beheerder. Lukt
  ophalen niet (of noemt de pagina het jaar nog niet), dan staat het vorige
  jaar als voorstel klaar en probeert de app het dagelijks opnieuw. Verandert
  de Belastingdienst de opzet van de pagina, pas dan `_PATTERNS` aan.
- **Maandmaximum**: er wordt gewoon uitgekeerd; het scherm toont wie in een
  kalendermaand boven het maximum komt. Het jaarmaximum begrenst wel.
- **Vast bedrag voor de organisatie**: een gelijke correctie op ieders saldo;
  het bankbestand komt daarna uit Tegoeden, Uitbetalen.

## Crew: bericht, seizoen en foto's

- **Bericht aan crew** (S6, Beheer › Planning › Bericht, alleen beheerders met
  toestelbevestiging): aan iedereen of aan wie er op een bouwdag komt (ook via
  *Bericht* bij een dag onder *Wie komt*). Iedereen krijgt een melding in de
  app (met push). Met *Ook per mail* zet de app per ontvanger een mail in de
  rij (`CrewMessageRecipient`); de worker (`runworker`) verstuurt ze in
  porties via Brevo (`uren/crew_messages.py`). Rijen worden eerst geclaimd
  (`bezig`) en daarna één voor één bijgewerkt, zodat een omvallende worker
  hoogstens één dubbele mail geeft. Een storing bij de mailserver telt niet
  als poging; een geweigerd adres na drie keer wel (*mislukt*).
- **Jouw seizoen** (C10, Mijn uren): goedgekeurde uren (zonder oefenuren) en
  het aantal dagen met uren, met een deelplaatje van 1080 × 1350
  (`uren/season_card.py`, Pillow met de lettertypen uit `static/uren/fonts`).
  Geen naam op het plaatje. Delen gaat met de deelknop van de telefoon
  (`static/uren/season.js`), anders met *Bewaren*.
- **Foto's van de opbouw** (C12, tabblad *Foto's* onder Mijn uren en
  Planning): vrijwilligers en beheerders zetten foto's en filmpjes bij een
  bouwdag van de afgelopen 60 dagen. De bestanden staan in een Railway-bucket
  (`uren/media_store.py`, variabelen in `docs/RAILWAY.md`); zonder bucket
  staat het tabblad uit. De telefoon stuurt het bestand rechtstreeks naar de
  bucket met een ondertekend formulier (type en grootte vast, een kwartier
  geldig); daarna controleert de server of het er is en bewaart een klein
  voorbeeld (`uren/photos.py`, alleen JPEG tot 2048 px). Foto's worden op de
  telefoon eerst opnieuw opgeslagen, zodat de locatie (EXIF) er niet mee gaat;
  bij filmpjes en heic buiten Safari lukt dat niet. Grenzen: foto 30 MB,
  filmpje 300 MB, 5 GB per account per etmaal. Eigen foto's kun je
  verwijderen, beheerders alles; lukt weghalen uit de bucket niet, dan probeert
  de worker het opnieuw. Er is nog geen bewaartermijn: foto's blijven staan
  tot iemand ze verwijdert.

## Testen en uitrollen

```powershell
.\scripts\koz_check.ps1            # tests, migraties, proefuitrol met rooktest
.\scripts\koz_check.ps1 -Volledig  # idem met de hele urensuite (ruim 20 minuten)
git push github koz:main           # uitrollen (Railway bouwt en start)
.\scripts\koz_check.ps1 -Live      # rooktest op het echte adres, controleert de commit
```

De poort stopt de uitrol niet vanzelf: draai hem vóór elke push en rol niet uit
als hij faalt. `scripts/smoke.py` leest alleen en is veilig tegen productie.

Tests staan naast de code: `festival/test_*.py`. `test_beveiliging.py` bewaakt
de toegang op elke route en elk punt uit de beveiligingsreview; faalt daar
iets, los dan de oorzaak op en pas niet de test aan.

## Beveiliging in het kort

- Elke route vraagt een ingelogd, geactiveerd account met de juiste module;
  klaarzetten en aanpassen van checklists en bands alleen de organisatie, Inrichting
  alleen beheerders. Wijzigen gaat alleen via POST met CSRF-token.
- Eén open route zonder login: `GET /agenda/<token>.ics`, de agendalink van een
  vrijwilliger (`festival/agenda.py`, `festival/views_agenda.py`). Hij staat
  bewust in `feestbouwers/urls.py` en niet in `festival/urls*.py`. Het token
  (32 willekeurige bytes) is het slot: in de database staat alleen de SHA-256
  (`CalendarFeed.token_hash`), de vrijwilliger ziet het één keer (via de
  sessie, nooit in een query of logregel) en *Nieuwe link* maakt het oude
  ongeldig. Een onbekend token of een account dat geen actieve vrijwilliger
  is, krijgt 404. Limiet per IP-adres per uur (`RATE_LIMIT_FESTIVAL_AGENDA`,
  standaard 120). Alleen eigen bouwdagen en klussen waarvoor je meegaat, geen
  namen van anderen; `Cache-Control: private, max-age=900` en `noindex`.
- Modules wijzigen gebeurt onder Crew, met toestelbevestiging, en komt in het
  auditlog (`account.modules_updated`). Verwijderen van taken, besluiten en
  lijsten en het herschrijven van een besluit ook (`festival.*`).
- Uploads: alleen JPG, PNG, WebP en pdf, herkend aan de inhoud. Foto's worden
  opnieuw als JPEG opgeslagen (zonder locatiegegevens), een pdf gaat altijd als
  download met de extensie `.pdf`. Grenzen: 12 MB per foto, 5 MB per pdf, 26
  megapixel, 10 per keer, 40 per taak of lijst, en een limiet per account per
  vijf minuten.
- Op Railway weigert de app te starten met de ontwikkelsleutel
  (`feestbouwers/settings.py`).

- Elke schrijfactie (POST) op een festivalscherm telt mee voor een limiet per
  account; dat zit in de toegangscontrole zelf (`festival/access.py`), zodat
  een nieuwe view hem niet kan vergeten. Uploads hebben een eigen, strengere
  limiet. Daarnaast plafonds per editie (taken, besluiten, lijsten, bands) en
  2 GB voor alle bijlagen samen (`festival/limits.py`).
- Een verzoek groter dan 2 MB wordt geweigerd vóór het wordt ingelezen, ook
  zonder account; alleen de routes voor foto's en pdf's mogen groter
  (`festival/middleware.py`).
- Afvinken stuurt de bedoelde stand mee (`shortcuts.wanted`), zodat twee
  mensen of een dubbele tik een vinkje niet terugklappen.
- Contacten importeren (`festival/contact_import.py`): Excel of CSV, begrensd
  in grootte en regels, elke regel door de controle van het gewone formulier,
  bevestiging met een ondertekende lijst die alleen voor dat account geldt.
- Wordt een account verwijderd, dan vervallen modules, lopende taken en
  koppelingen, en verdwijnt de naam uit het takenlogboek (`festival/privacy.py`).
- In het auditlog staan van contacten geen namen, nummers of adressen.
- Nieuwe wachtwoorden: minstens 12 tekens (`PASSWORD_MIN_LENGTH`).
- Op Railway weigert de app te starten met `DEBUG` aan. Een sleutel die als
  variabele is gezet met dezelfde waarde als in de database, wordt daar
  verwijderd (`scripts/railway_secrets.py`).
- Inrichting toont beheerders onder Beveiliging wat de eigenaar nog moet
  regelen (`festival/security_status.py`): variabelen die weg moeten, sleutels
  die nog in de database staan, en het adres waarmee de app je ziet.

Nog open, uit de review van 6 december 2026 (alle drie de apps; wat is
opgelost staat in `CHANGELOG.md`). Bewust niet aangepast:

- **WeFact is nog niet tegen de echte dienst gedraaid.** Vorm van het verzoek,
  btw-codes, of versturen een concept definitief maakt, paginagrootte en wat
  WeFact antwoordt op een verwijderde factuur zijn aannames. Een gecrediteerde
  of vervallen factuur (status 8 en 9) wordt daarom nog niet apart behandeld.
- **Bedragen van de Belastingdienst ophalen** gebeurt nog binnen de centrale
  vergrendeling (één keer per jaar, alleen een beheerder; wachttijd nu 8 s).
- **Een beheerder die de andere beheerder verwijdert**, kan daarna zijn eigen
  invoer van een rekeningnummer goedkeuren. Dat vraagt al de rechten om
  accounts te beheren; alleen een derde beheerder of een vaste tweede lost dat op.
- **Jaarmaximum na het samenvouwen van het grootboek** (speelt vanaf 2033) en
  de teller van inlogpogingen (eerst kijken, dan tellen: bij veel gelijktijdige
  pogingen een paar te veel).
- **Geen extra indexen en geen tussenopslag van rechten of risicosignalen.** De
  tabellen zijn klein; rechten onthouden zou een ingetrokken module even
  laten doorwerken.
- **Bezoekersapp:** het pakket wordt niet gecomprimeerd door de app zelf en
  drukte/noodmelding zitten in hetzelfde pakket; de speurtocht is na te maken
  door wie de code leest (zo bedoeld, er is geen prijs van waarde); pushen
  naar duizenden telefoons duurt minuten. Hoort bij de belastingtest.
- **Bij het opstarten lopen elf beheercommando's**; dat kost tijd bij elke
  uitrol maar is nu geen probleem.

Nog open, uit de review van 28 november 2026 (tweede ronde):

- **Back-ups.** Op Railway zijn er geen. Alles, ook foto's, staat in één
  database. Vraagt een bucket en een sleutelpaar van de eigenaar.
- **Bewaartermijnen** voor contacten, artiestencontacten, foto's en reacties
  zijn niet vastgesteld en dus niet ingebouwd; er wordt niets automatisch
  gewist. Wel: opruimen bij accountverwijdering (zie boven).
- **Databaserol.** De app verbindt op Railway als eigenaar van de database;
  de auditketen is daardoor niet afdwingbaar onwisbaar.
- `/healthz` en `/status/versie/` zijn openbaar, maar zeggen alleen of de app
  draait en welke commit (sinds december 2026 niets meer over de auditketen).
- Het auditlog bewaart sinds december 2026 geen ingetypte gebruikersnaam bij
  een mislukte login en geen besluitteksten meer (wel de titel en een
  vingerafdruk). Oudere gebeurtenissen houden hun tekst: het log is
  onveranderbaar.
- Vergoedingen: het overzicht rekent per persoon per maand en wordt traag bij
  een grote ploeg; het uurbedrag voor jongeren onder 21 wordt niet toegepast.
