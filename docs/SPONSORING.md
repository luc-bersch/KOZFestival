# Sponsoring en vrijkaarten

De sponsoradministratie van KOZ Festival: pakketten per editie, relaties,
sponsordeals met hun factuur in WeFact, en de vrijkaartenlijst. Tot 2027 stond
dit in een Excel-bestand. De code staat in de Django-app `sponsoring/`; de
schermen hangen onder `/organisatie/sponsoring/` en `/organisatie/vrijkaarten/`.

Alles is alleen voor de organisatie (module Organisatie of beheerder,
`festival.access.org_required`). Wie alleen Bands of Opbouw heeft, ziet de
tabs niet en krijgt de routes niet. `sponsoring/test_beveiliging.py` bewaakt
dat op elke route.

## De onderdelen

| Onderdeel | Scherm | Wat |
|---|---|---|
| Overzicht | Sponsoring | toegezegd, betaald, factuur verstuurd, nog te versturen, voorgesteld; de grote knop *Nieuwe deal* |
| Deals | Sponsoring, Deals | een sponsor met een of meer pakketten, maatwerk en tickets; status en factuur |
| Pakketten | Sponsoring, Pakketten | per editie: nummer, naam, groep, bedrag, tegenprestaties, vrijkaarten, aantal beschikbaar |
| Tickets | Sponsoring, Tickets | de ticketsoorten van de editie met hun gewone prijs, inclusief btw |
| Relaties | Sponsoring, Relaties | de sponsoren: uit WeFact (alle debiteuren) of aangemaakt bij een nieuwe deal |
| Instellingen | Sponsoring, Instellingen | de koppeling met WeFact en wat er bij een toezegging vanzelf gebeurt |
| Vrijkaarten | Vrijkaarten | de lijst per categorie: algemeen, sponsoring, vrijwilligers |

**Pakketten** horen bij een editie. *Overnemen van vorig jaar* zet de
pakketten van een andere editie erbij als basis voor het nieuwe jaar; nummers
die er al staan blijven zoals ze zijn. De twintig pakketten uit de brochure van
2027 zijn één keer klaargezet door `koz_sponsorpakketten_2027` (marker
`sponsoring.auto_packages_2027` in het auditlog; wie ze daarna aanpast houdt
zijn eigen versie). *Aantal beschikbaar* leeg betekent onbeperkt.

**Een deal** hoort bij één relatie en één editie en heeft regels
(`DealLine`). Een pakketregel neemt bedrag en vrijkaarten over van het pakket;
beide zijn per regel aan te passen, bijvoorbeeld voor een combinatiedeal.
Maatwerk is een vrije regel. Bedragen van pakketten en maatwerk zijn
**exclusief btw** (21%); tickets gaan tegen 9% (`DealLine.vat_rate`). 

**Tickets** staan op de dealpagina in een eigen blok, los van wat de sponsor
doet. Daar staat hoeveel vrijkaarten de pakketten geven; dat is het begin en
je past het daar aan (`Deal.free_tickets_override`, leeg = wat de pakketten
geven). Tickets die je gratis toevoegt komen er altijd bovenop
(`services.ticket_counts`). Per regel of bij Gegevens staan geen vrijkaarten
meer.

**Een nieuwe deal** begint bij *Sponsor*: een zoekveld over de relaties die
nog geen deal hebben. Een naam die er nog niet is (rechtsvorm en hoofdletters
tellen niet mee) wordt een nieuwe relatie; in WeFact komt die pas bij de
eerste factuur.

**Tickets** gaan per soort (`TicketType`: KOZ Kids kind en ouder, KOZ Cantus,
KOZ Tribute, KOZ Festival, KOZ Weekender), met de gewone prijs **inclusief
9% btw**. De early-birdprijzen van de website zijn één keer ingelezen
(migratie `0007`); daarna houd je ze zelf bij onder Tickets. KOZ Kids had daar
geen prijs en staat op nul tot iemand hem invult. Bij een deal kies je een
soort, het aantal en de prijs: gewoon, met een kortingspercentage of gratis.
De regel bewaart het hele bedrag exclusief btw (`services.ticket_line_values`),
zodat het totaal inclusief btw klopt. Gratis tickets zijn vrijkaarten: ze
tellen mee bij de deal en staan op de vrijkaartenlijst meteen bij hun soort.
Een andere prijs geldt voor nieuwe regels; een bestaande regel houdt wat is
afgesproken. Een soort die in gebruik is kan niet weg, wel uit.

**Status**: voorgesteld, toegezegd, factuur in concept, factuur verstuurd,
betaald, afgevallen. *Factuur in concept* komt vanzelf zodra er een
conceptfactuur in WeFact staat en gaat terug naar toegezegd als dat concept
wordt losgekoppeld. Toegezegd, in concept, verstuurd en betaald tellen als
verkocht (`Deal.CONFIRMED`);
een voorstel houdt geen pakket bezet maar staat er wel bij ("in voorstel").
Een pakket met een vast aantal kan te vaak verkocht raken; het overzicht meldt
dat, de app houdt het niet tegen.

## Logo's in de bezoekersapp

Eén plek voor alles: Sponsoring. De bezoekersapp toont op de tegel *Mede
mogelijk gemaakt door* wat hieruit volgt, zonder eigen lijst.

- **Bij de relatie** staan het logo en de website. Een logo uploaden zet bij
  de lopende deal van deze editie *logo ontvangen* aan.
- **Bij het pakket** staat of het recht geeft op een logo in de app: nee, ja,
  of groot en bovenaan (`Package.app_logo`). Bij het overnemen van pakketten
  naar een nieuw jaar gaat de keuze mee.
- **Bij de deal** kun je daarvan afwijken (`Deal.app_logo`); leeg volgt de
  pakketten, en dan telt het ruimste recht.
- In de app staat wie een deal heeft die is toegezegd, gefactureerd of
  betaald. Groot eerst, daarna op bedrag. Valt de deal af, dan is het logo
  weg. Wie nog geen logo heeft staat er nog niet; het overzicht Partners
  onder Bezoekersapp laat zien van wie het ontbreekt.

Migratie `sponsoring.0005` heeft de oude partnerlijst van de bezoekersapp
overgenomen als relaties (logo en website) en de pakketten een begin gegeven:
groep Hoofdsponsor groot, pakketten met "logo" in de tegenprestaties gewoon.

## Logo's op de website

Dezelfde bron, een tweede plek: koz-festival.nl/sponsors. Elk pakket heeft een
**plek op de website** (Stagepartner, Hoofdsponsor, Goud, Zilver, Brons of
niet); een deal vanaf € 2.500 exclusief btw, tickets niet meegeteld, is minstens
Hoofdsponsor. Per deal kun je afwijken. Onder het logo van een stagepartner of
hoofdsponsor staat wat hij is; bij de deal kun je daar een eigen tekst voor
invullen, zoals *Mainstage-partner*. Is de deal toegezegd (of verder) en heeft de relatie
een logo, dan staat het logo op de website in die categorie; valt de deal af,
dan is het weg. De deal toont *Op de website: Goud*, of *Straks op de website*
zolang de toezegging of het logo nog ontbreekt.

De website (WordPress) haalt de lijst zelf op, elke tien minuten:
`https://app.koz-festival.nl/api/sponsoren.json` (`bezoekers/content.py`,
`website_payload`). Daar staan alleen naam, website, logo en de tekst onder
het logo in. Dit werkt ook als de bezoekersapp dicht is. Aan de kant van
WordPress is het de shortcode `[koz_sponsoren categorie="goud" titel="Goud"]`
(WPCode-snippet; een kopie staat bij het websiteproject in
`code/koz-sponsoren.php`). Meer categorieën in één blok kan met een komma
(`categorie="stage,hoofd"`); een sponsor die nog niet in de app staat, kan er
met `extra="..."` uit de mediabibliotheek van WordPress bij. Is de app even niet
bereikbaar, dan toont de website de laatste goede lijst.

Een wijziging staat binnen ongeveer een kwartier op de website. Binnen een
categorie staan de sponsoren op naam.

Migratie `sponsoring.0011` gaf de bestaande pakketten een plek: Brons en Zilver
hun eigen categorie, vanaf € 2.500 Hoofdsponsor en de rest Goud.

## Vrijkaarten

Een lijst met een naam, een aantal en een categorie; per ticketsoort kun je
aangeven hoeveel ervan van die soort zijn (`FreeTicketType`), en afvinken dat
ze zijn uitgegeven. Tot december 2026 ging dat per showdag; wat er stond is
omgezet naar de soort die bij de dag hoort.
Alleen registratie: er worden geen tickets gemaakt of verstuurd.

Een deal die is toegezegd (of verder) en vrijkaarten heeft, staat vanzelf op de
lijst onder Sponsoring (`services.sync_free_tickets`). Het aantal volgt de
deal; valt de deal af of gaat hij terug naar voorgesteld, dan verdwijnt de
regel. Is er op die regel al iets ingevuld (uitgegeven, een notitie, een
verdeling over de soorten), dan blijft hij bewaard maar staat hij niet meer op
de lijst en telt hij niet mee; wordt de deal weer toegezegd, dan is alles
terug. Zo'n regel pas je aan bij de deal, niet op de lijst; verdelen over de
soorten en afvinken doe je wel op de lijst.

## WeFact

`sponsoring/wefact.py`. WeFact heeft één adres (`WEFACT_API_URL`) waar elk
verzoek naartoe gaat, met de sleutel, een `controller` en een `action`.

| Variabele | Wat | Standaard |
|---|---|---|
| `WEFACT_API_KEY` | de sleutel; geheim, alleen als variabele in Railway | leeg = niet gekoppeld |
| `WEFACT_API_URL` | het adres; moet met `https://` beginnen | `https://api.mijnwefact.nl/v2/` |
| `WEFACT_TAX_HIGH` | de btw-code in WeFact voor 21% | `V21` |
| `WEFACT_TAX_LOW` | de btw-code in WeFact voor 9% | `V9` |

Koppelen: maak in WeFact (Instellingen, API) een sleutel, sta daar het adres
`0.0.0.0/0` toe (Railway heeft geen vast adres) en zet de sleutel als
variabele `WEFACT_API_KEY` bij de service in Railway. Zonder sleutel werkt
alles behalve ophalen en factureren; de schermen zeggen dat dan.

De sleutel komt nooit in een melding, het log of het auditlog. Wat WeFact
terugstuurt wordt per veld gelezen, in lengte begrensd en als platte tekst
getoond.

- **Relaties ophalen** (Relaties, *Ophalen uit WeFact*): alle debiteuren.
  Bestaande relaties worden bijgewerkt op debiteurnummer. Een relatie zonder
  nummer (uit de Excel) wordt gekoppeld als precies één debiteur dezelfde naam
  heeft (hoofdletters, leestekens en "bv"/"vof" tellen niet mee); anders
  koppel je met de hand (bij de relatie, *Koppelen aan WeFact*).
- **Een nieuwe klant** (`services.ensure_debtor`): een sponsor die nog niet in
  WeFact staat, komt daar vanzelf bij de eerste factuur. Daarvoor vraagt de
  app bij de relatie om adres, postcode, plaats en e-mail (KvK- en btw-nummer
  mogen erbij); zonder die gegevens komt er geen factuur en zegt de deal wat
  er mist. De app zoekt eerst in WeFact op naam: staat er precies één klant
  met exact dezelfde naam, dan wordt die gekoppeld. Bij meer dan één, of bij
  een naam die er alleen op lijkt ("Jansen" naast "Jansen B.V."), kiest de app
  niet en koppel je met de hand. Een factuur voor een klant die in hetzelfde
  verzoek pas is gekoppeld of aangemaakt, wordt nooit meteen verstuurd: eerst
  nakijken in WeFact. Ging het antwoord op het aanmaken verloren,
  dan vindt de volgende poging de klant terug: er komt geen tweede.
- **Factuur**: vanaf toegezegd kan er een factuur komen. Onder Instellingen kies
  je wat er bij een toezegging gebeurt: niets (*handmatig*, de knoppen op de
  deal), vanzelf een conceptfactuur, of vanzelf maken en versturen. Een deal
  krijgt hoogstens één factuur; de regels van de deal worden de factuurregels.
  Past er na het maken nog iets aan de deal, dan verandert de factuur in
  WeFact niet mee.
- **Stand**: WeFact kent geen webhooks. `sponsoring_facturen` vraagt elk uur
  de open facturen op (`scripts/railway_start.sh`); de deal schuift mee naar
  factuur verstuurd of betaald, nooit terug. *Stand ophalen* op de deal doet
  hetzelfde direct. Een fout staat bij de deal.

**Veilig factureren.** Een factuur die de deur uit is, haal je niet terug.
Daarom:

- **Versturen vanuit de app staat standaard uit** (`Config.sending_enabled`).
  De app maakt dan alleen conceptfacturen; nakijken en versturen doe je in
  WeFact zelf, en de stand komt daarna vanzelf bij de deal. De knoppen om te
  versturen staan er niet en een nagemaakt verzoek wordt geweigerd. Alleen een
  beheerder zet versturen aan (Instellingen), met een bevestiging en het eigen
  wachtwoord: een sessie die open is blijven staan is niet genoeg. Het staat
  in het auditlog, een geweigerde poging ook. Iedereen van de organisatie ziet
  de instelling.
- De sleutel gaat alleen naar een adres van WeFact zelf (`https://`, een
  hostnaam onder `mijnwefact.nl`, `wefact.nl` of `wefact.com`), ook als iemand
  zich in `WEFACT_API_URL` vertypt. Doorverwijzingen worden niet gevolgd.
- Een deal krijgt hoogstens één factuur, en alleen als hij is toegezegd. Een
  deal die afviel, verstuurt niets meer.
- **Eerst vastleggen, dan vragen.** Vóór een verzoek om te maken of te
  versturen zet de app bij de deal dat er een verzoek loopt
  (`Deal.invoice_busy_since`) en slaat dat op. Pas daarna gaat het verzoek
  naar WeFact, zonder dat de app intussen iets vasthoudt: een trage
  boekhouding houdt het klokken niet op. Een tweede tik, een tweede tabblad of
  de uurlijkse taak ziet dat er al een verzoek loopt en doet niets. Lukt het
  of weigert WeFact duidelijk, dan gaat de aantekening weg.
- **Onbekende afloop.** Komt het antwoord op *maken* niet (goed) aan, of gaat
  de app onderuit vlak na het verzoek, dan blijft de aantekening staan. De
  deal zegt dan dat niet bekend is of de factuur in WeFact staat; er wordt
  geen tweede gemaakt en de regels liggen vast. Kijk in WeFact bij de
  concepten (het kenmerk is `Sponsoring <editie> · <nummer van de deal>`),
  verwijder daar een eventuele dubbele en kies bij de deal *Opnieuw mogelijk
  maken*. Dat staat in het auditlog (`sponsoring.invoice_detached`).
- **Loskoppelen.** Een conceptfactuur die in WeFact is verwijderd of niet
  klopt, koppel je bij de deal los; daarna kunnen de regels weer worden
  aangepast en kan er een nieuwe komen. De app vraagt eerst de stand op: een
  factuur die al is verstuurd, wordt nooit losgekoppeld, en zonder verbinding
  met WeFact ook niet.
- Vóór versturen vraagt de app de stand op. Ging een eerder antwoord verloren
  terwijl WeFact de factuur al had verstuurd, dan gaat hij niet nog een keer.
- Zolang er een factuur is of een verzoek loopt, liggen de regels van de deal
  vast en kan de deal niet worden verwijderd.
- Een weigering van de app zelf (niet toegezegd, geen debiteur, geen regels)
  is een melding op het scherm en blijft niet als fout bij de deal staan.
- Vanzelf versturen (de instelling, en de knop *Maken en versturen*) gebeurt
  alleen als het totaal in WeFact gelijk is aan dat van de deal (tot op tien
  cent). Anders blijft het een concept met een melding: meestal een verkeerde
  btw-code. Na nakijken kan *Versturen* gewoon.
- Een nieuwe deal die je meteen op Toegezegd zet, krijgt nooit vanzelf een
  factuur: dat formulier vraagt er geen bevestiging voor.
- De uurlijkse controle stopt na vijf fouten achter elkaar (verkeerde sleutel,
  WeFact plat) en zet een status die intussen met de hand is veranderd niet
  terug.

- **Loskoppelen vraagt bewijs.** Dat ophalen mislukt, zegt niet dat een concept
  weg is: de app zoekt de factuur dan op in de lijst van WeFact en koppelt pas
  los als zoeken lukt en hij er niet bij zit. Ging het antwoord op *maken*
  verloren, dan kijkt *Opnieuw mogelijk maken* (na twee minuten) eerst bij de
  facturen van die sponsor naar het kenmerk en hangt een gevonden factuur met
  het juiste bedrag alsnog aan de deal. Geeft WeFact geen zeker antwoord, dan
  blijft alles zoals het is.
- Een factuur die in WeFact is gecrediteerd of vervallen, kan los; daarna kan
  er een nieuwe komen.
- Is het bedrag van een concept in WeFact veranderd en klopt het niet met de
  deal, dan stopt *Versturen* één keer en toont het nieuwe bedrag.
- De app rekent altijd exclusief btw, wat er ook in de administratie is
  ingesteld (`VatCalcMethod`). `IgnoreDiscount` staat er bewust niet bij: de
  handleiding noemt het, maar WeFact weigert er de hele factuur om. Een
  automatische korting valt op aan het bedrag, dat de app altijd vergelijkt.
- WeFact blokkeert een adres na 200 verzoeken per minuut. De uurlijkse controle
  wacht daarom even tussen twee facturen en stopt meteen als WeFact de toegang
  weigert.

## Proefdraaien met WeFact

`scripts/wefact_proef.py` loopt de hele koppeling na met de echte code: klant
aanmaken, concept, bedragen met 21% en 9%, dubbel klikken, loskoppelen,
versturen, betaald en crediteren. Nooit in de gewone boekhouding: een klant kan
via de koppeling niet weg en een verstuurde factuur nooit meer. Het script
weigert daarom elke administratie met andere klanten of facturen dan die van de
proef (ook een voorbeeldklant: gooi die eerst weg), en
elke database waarvan de naam niet op `proef` eindigt.

1. Maak in WeFact een nieuwe administratie "KOZ ontwikkelomgeving" en mail
   WeFact met de vraag er een gratis ontwikkelomgeving van te maken (hun
   helpartikel *Gratis ontwikkelomgeving*).
2. Vul daar de eigen bedrijfsgegevens in (anders lukt versturen misschien niet),
   zet onder Instellingen, API de API aan en sta het eigen adres toe.
3. Maak een lege database waarvan de naam op `proef` eindigt, draai
   `manage.py migrate` en dan het script met `WEFACT_PROEF_KEY` (die van de
   ontwikkelomgeving, nooit die van de app) en `WEFACT_PROEF_EMAIL` (je eigen
   adres).

Na afloop zijn de concepten weg; proefklanten en verstuurde facturen blijven in
de ontwikkelomgeving staan. Nog een keer draaien mag.

`sponsoring/test_wefact_proef.py` draait hetzelfde script tegen een nagebouwde
WeFact. Tegen de echte is het nog niet gedraaid; begin tot die tijd op
*handmatig* en kijk het eerste concept na in WeFact.

## Inlezen uit Excel

Deals, *Sponsoradministratie inlezen uit Excel* (`sponsoring/excel_import.py`).
Het oude bestand (tabblad Sponsoroverzicht, één regel per sponsor) gaat in twee
stappen de app in: uploaden en per regel zien wat ermee gebeurt, daarna
bevestigen. Een regel wordt een relatie zonder debiteurnummer (als die er nog
niet is) en een deal met de pakketten als regels en de vrijkaarten per ticketsoort
(vrijdag en zaterdag uit de Excel worden de soort van die dag).
Er wordt nooit een factuur gemaakt.

**Dubbelen bij het inlezen.** Bij elke regel kijkt de app eerst naar de naam:

- *Zelfde naam, nog geen deal in deze editie*: de deal komt bij de bestaande
  relatie.
- *Zelfde naam, al een deal*: dan de pakketten. Zijn ze gelijk, dan kies je
  *Bestaande houden* (alleen de notitie komt erbij) of *Gegevens uit de Excel
  overnemen* (contactpersoon, e-mail, logo, vrijkaarten; notities onder
  elkaar; de stand gaat alleen vooruit en een ontvangen logo blijft
  ontvangen). Verschillen ze, dan kies je *Overslaan*, *Samenvoegen* (de
  ontbrekende pakketten erbij) of *Vervangen* (de pakketten zoals in de Excel;
  verkochte tickets blijven staan, want die kent de Excel niet).
- *Naam lijkt op een bestaande relatie* (bijvoorbeeld Jansen en Janssen, of
  met en zonder "Bakkerij"): *Overslaan*, *Andere sponsor* (nieuw aanmaken) of
  *Zelfde sponsor* (de keuzes hierboven).
- *Twee keer in hetzelfde bestand*: overslaan, of samenvoegen met de eerdere
  regel (zonder een pakket dubbel; de vrijkaarten tellen op). Wordt de eerdere
  regel zelf niet ingelezen, dan wordt deze ook overgeslagen.

Wat de app voorstelt is steeds het voorzichtigste (overslaan of houden); twee
keer hetzelfde bestand inlezen verandert dus niets. Een deal met een factuur
houdt zijn pakketten; alleen de gegevens kunnen worden overgenomen. De keuzes
worden bij het opslaan opnieuw tegen de database gecontroleerd; een keuze die
niet (meer) past, wordt het voorstel. De melding na het inlezen zegt hoeveel
regels zijn overgeslagen.

## Dubbele relaties samenvoegen

Relaties, melding *… lijken dubbel* → *Dubbele relaties*
(`sponsoring/duplicates.py`). De app zoekt groepen met dezelfde naam of een
naam die erop lijkt, hoogstens 100 tegelijk. Per groep kies je welke blijft
en welke erin opgaan; bij *Lijkt op elkaar* staat nog niets aangevinkt. Het
scherm voegt alleen relaties uit één groep samen. De deals verhuizen mee;
hebben twee relaties een deal in dezelfde editie, dan wordt het één deal met
de pakketten van beide (hetzelfde pakket voor hetzelfde bedrag één keer), de
hoogste status en de notities onder elkaar. Vrijkaarten die al waren
uitgegeven, blijven uitgegeven. Lege gegevens van de blijver
worden aangevuld. Dat staat in het auditlog (`sponsoring.relation_merged`,
alleen aantallen).

Niet samen te voegen:

- twee relaties met elk een ander debiteurnummer: dat zijn twee klanten in
  WeFact. Voeg ze daar eerst samen en haal de relaties opnieuw op;
- een relatie met een debiteurnummer als die niet blijft;
- twee deals in dezelfde editie die allebei pakketten hebben terwijl er bij
  één al een factuur is;
- twee deals in dezelfde editie die allebei een factuur hebben.

Namen worden vergeleken zonder hoofdletters, leestekens en rechtsvorm, zodat
een sponsor die intussen aan WeFact is gekoppeld dezelfde blijft. Een pakket
uit de Excel wordt alleen het pakket met dat nummer in de app als het ook zo
heet; anders wordt het een maatwerkregel met de naam en de prijs uit de Excel.
Een leeg of onleesbaar aantal vrijkaarten betekent: volgens de pakketten.

Het bestand komt van buiten: de grenzen en het uitpakken zijn die van de
contactenimport (`festival/contact_import.py`), hoogstens 300 regels, en de
bevestiging is een ondertekende lijst die alleen voor dat account geldt en een
uur geldig is.

## Grenzen en audit

`sponsoring/limits.py`: 100 pakketten en 500 deals per editie, 30 regels per
deal, 1000 regels op de vrijkaartenlijst. Elke POST telt mee voor de limiet per
account (in `org_required`).

Elke wijziging komt in het auditlog (`sponsoring.*`, groep *Sponsoring en
vrijkaarten*). Daar staan bedragen, aantallen en statussen in, geen namen,
adressen of e-mailadressen.

## Wat waar staat

| Bestand | Inhoud |
|---|---|
| `sponsoring/models.py` | `Package`, `Relation`, `Deal`, `DealLine`, `FreeTicket`, `FreeTicketDay`, `Config` |
| `sponsoring/services.py` | bedragen en btw, verkocht en vrij per pakket, het overzicht, status, factuur, vrijkaarten, relaties ophalen |
| `sponsoring/wefact.py` | de koppeling |
| `sponsoring/views.py`, `views_tickets.py` | de schermen |
| `sponsoring/excel_import.py` | inlezen uit Excel |
| `sponsoring/management/commands/` | `koz_sponsorpakketten_2027` (één keer), `sponsoring_facturen` (elk uur) |

Tests staan naast de code (`sponsoring/test_*.py`); geen test praat met het
echte WeFact (`conftest.py`, `_no_real_wefact`).

## Gegevens opzoeken (AI)

Bij een relatie staat de knop **Gegevens opzoeken** zodra de AI-koppeling aan
staat (`ANTHROPIC_API_KEY` in Railway, zie `docs/BANDS.md`). Claude zoekt op
internet het adres, het KvK- en btw-nummer, de website en een algemeen
mailadres en telefoonnummer, en zet wat hij vindt in de **lege** velden van
het formulier. Het is een voorstel: controleer het (de knop Bron opent de
pagina waar het vandaan komt) en kies Opslaan. Alleen de bedrijfsnaam en de
plaats gaan naar de dienst.

De sponsoren van de huidige editie staan ook in **Contacten**, onder Sponsor,
met het label *Uit Sponsoring*. Aanpassen doe je bij de relatie; daar staat nu
ook een telefoonnummer.
