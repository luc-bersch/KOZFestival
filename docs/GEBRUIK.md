# Gebruik

De app bedienen: passkeys, roosters, uren beoordelen, signalen en beheer.
Voor productie: [DEPLOY.md](DEPLOY.md).

### Voor vrijwilligers in het kort

Onderin staat een menubalk: **Klokken**, **Mijn uren**, en (afhankelijk van je
rol) **Check** en **Beheer**, en **Ik**.

- **Klokken**: je volgende dienst, of de lopende tijd als je aan het werk bent,
  met onderin de grote knop *Scan om in te klokken* / *uit te klokken*. Geen
  QR-scherm in de buurt? Klap *Geen QR-scherm in de buurt?* open voor
  handmatig klokken of uren achteraf doorgeven.
- **Mijn uren**: goedgekeurd en nog te bekijken, per periode, alle
  registraties met *Aanpassen*, speciale dagen en downloads.
- **Ik**: je naam, toestellen, e-mailadres, rekeningnummer en *Afmelden*.

Wie nog geen passkey heeft, ziet op Klokken *Eerste keer?*: drie korte stappen
(app op het beginscherm, inloggen met vingerafdruk of gezicht, en zo nodig het
rekeningnummer). Elke stap kan worden overgeslagen; alles staat later ook onder
Ik. Ben je automatisch uitgeklokt, dan krijg je een melding met een link om de
eindtijd aan te passen.

### Op je telefoon zetten

De app is een PWA en kan als los pictogram op het startscherm. Er komt geen
appstore aan te pas.

- **Android (Chrome):** open de site, tik op de drie puntjes en kies
  *App installeren* of *Toevoegen aan startscherm*.
- **iPhone en iPad (Safari):** open de site, tik op het deelpictogram en kies
  *Zet op beginscherm*. Alleen Safari kan dit op iOS; andere browsers tonen de
  optie niet.
- **Desktop (Chrome of Edge):** het installatiepictogram staat rechts in de
  adresbalk.

Geïnstalleerd opent de app schermvullend zonder adresbalk, staand of liggend, met
de naam en het pictogram van het platform. Meldingen komen binnen zodra web push
is ingesteld.

Wat níét werkt is offline gebruik. De service worker bewaart alleen de
statische bestanden — stijlen, scripts en pictogrammen — en één vaste
offlinepagina zonder persoonsgegevens. Pagina's en API-antwoorden gaan altijd
rechtstreeks naar het netwerk, want die bevatten persoonsgegevens en
sessieafhankelijke inhoud; die uit een cache bedienen zou betekenen dat iemand
andermans uren te zien krijgt op een gedeeld toestel. Zonder verbinding toont de
app daarom alleen "Je bent offline" met een knop om het opnieuw te proberen.

Installeren vraagt HTTPS. Op de gewone opstelling regelt SWAG dat; zie
[DEPLOY.md](DEPLOY.md).

### QR-code scannen vanuit het vrijwilligersdashboard

Vrijwilligers kunnen op hun dashboard **QR-code scannen** kiezen. De app opent
dan de achtercamera in een schermvullende mobiele scanner; op desktop verschijnt
dezelfde scanner als dialoog. Een QR-foto uit de fotobibliotheek is beschikbaar
als alternatief wanneer een live camera niet bruikbaar is.

De herkenning gebeurt volledig lokaal in de browser. Camerabeelden en gekozen
foto's worden niet geüpload en de decoder wordt als lokaal statisch bestand
meegeleverd, zonder CDN-verzoek. Alleen een URL van de huidige app-origin met
exact het bestaande pad `/bewijs/qr/` en één geldige `code` wordt gevolgd.
Externe, afwijkende en te lange codes blijven in de scanner staan met een
foutmelding. Daarna blijven de bestaande servercontroles gelden: het
ondertekende kioskbewijs, het venster van 20 seconden, sessiebinding,
eenmalig gebruik en de eventuele passkeybevestiging worden niet omzeild.

Cameratoegang staat via `Permissions-Policy` alleen open op het ingelogde
vrijwilligersdashboard en blijft op alle andere pagina's geblokkeerd. De pagina
staat uitsluitend de extra `blob:`-bronnen toe die de lokale decoder en
fotofallback nodig hebben. Productie moet daarom via HTTPS worden aangeboden.
De browser vraagt bij eerste gebruik om toestemming; privé-/incognitomodus kan
die toestemming na het sluiten van de sessie vergeten. Sluiten van de scanner
stopt de camerastream direct.

De scanner gebruikt de lokaal opgenomen MIT-versie van `qr-scanner` 1.4.2.
De licentietekst staat in
`static/uren/qr-scanner.LICENSE.txt`.

### Configureerbaar passkeybeleid

Onder **Beheer → Beveiliging** kiest een beheerder één van drie standen:

- **Verplicht voor iedereen** is de standaard en aanbevolen productiestand.
- **Uitzonderingen voor vrijwilligers toestaan** laat een beheerder per
  vrijwilliger kiezen tussen platformbeleid volgen, altijd verplicht of een
  uitzondering voor de eigen uren. Een uitzondering heeft een vastgelegde
  reden en kan automatisch verlopen.
- **Noodstand: passkeyvereiste uit** slaat de gewone passkeycontrole
  platformbreed over. Deze stand is alleen bedoeld voor een brede storing en
  vereist een reden, de tekstbevestiging `PASSKEYS UIT` en een echte passkey.

Een persoonlijke uitzondering geldt uitsluitend voor QR-/NFC-klokken,
handmatig klokken en zelf uren indienen of wijzigen. Account-, beheer- en
controleacties blijven beschermd. Beheerders en controleurs kunnen geen
uitzondering krijgen; bij het toekennen van zo'n rol wordt een bestaande
uitzondering automatisch verwijderd. De noodstand is breder en slaat ook
gewone beheerbevestigingen over. Het wijzigen van het beleid, het koppelen van
een volgend toestel en het zelf loskoppelen van een toestel blijven ook dan
met een passkey beschermd.

Beleidswijzigingen, redenen, vervaldata en de uitvoerende beheerder komen in
het auditlog. Bestaande passkeys worden bij geen enkele stand verwijderd of
ingetrokken. Een urenregistratie waarbij een vereiste passkey bewust is
overgeslagen krijgt het bevestigingsniveau **Zonder passkey bevestigd**. Dat
niveau is zichtbaar in beheer en staat als afzonderlijke kolom in CSV- en
Excel-exports; het maakt een verder geldige QR-/NFC-registratie niet
automatisch tot beoordelingsgeval.

### Wanneer een passkey opnieuw nodig is

Wanneer het effectieve beleid een passkey vereist, vragen deze acties altijd
een nieuwe, actiegebonden bevestiging:

- in- of uitklokken na een NFC- of QR-scan;
- handmatig in- of uitklokken;
- zelf uren indienen;
- zelf ingevoerde uren wijzigen.

Deze bevestiging wordt na precies die handeling verbruikt. Een persoonlijke
uitzondering kan dit uitsluitend voor de eigen uren overslaan. Een eerdere
beheerbevestiging kan hiervoor niet worden hergebruikt, omdat de passkey hier
bewijst wie de concrete urenhandeling uitvoert.

Een recente bevestiging mag standaard 15 minuten worden hergebruikt voor:

- aanwezigheidschecks starten, vastleggen, afronden of annuleren;
- uren goedkeuren, afwijzen of als beheerder corrigeren;
- accounts, rollen, uitnodigingen, wachtwoordherstellinks,
  toestelherstelverzoeken en gekoppelde toestellen beheren;
- werkplekken, QR-schermen en NFC-stickers maken, wijzigen, intrekken,
  verwijderen of opnieuw koppelen;
- NFC-instellinks maken, de NFC-app downloaden en exports maken.
- de tekst en zichtbaarheid van de pagina **Tegoeden** aanpassen.
- naam en slogan van het platform aanpassen.

Dit zijn handelingen binnen één beheer- of controleronde. Het korte venster
beperkt misbruik van een achtergelaten sessie zonder iedere kleine wijziging
opnieuw te onderbreken. De Android NFC-app vraagt bij fysieke
tagpersonalisatie daarnaast lokaal om de schermvergrendeling van het
beheertoestel.

Alleen bekijken, urenoverzichten filteren, inloggen, openbare registratie, een
uitnodiging gebruiken en een herstelverzoek indienen vragen geen passkey. Een
eerste toestel mag na accountactivatie worden gekoppeld; ieder volgend toestel
vereist een bestaande recente passkey of een door beheer goedgekeurde
herstelroute.

### Passkey op een tweede toestel

Van computer naar telefoon:

1. Open **Mijn account → Mijn toestellen** op de computer.
2. Kies **QR-code en koppellink maken** en bevestig met de bestaande passkey.
3. Scan de tien minuten geldige QR-code met de telefoon.
4. Log op de telefoon in met hetzelfde account en maak daar de passkey.

Van telefoon naar computer hoeft geen lange link te worden overgetypt:

1. Open **Mijn account → Mijn toestellen** op de computer en kies
   **Bevestigen met ander toestel**.
2. Kies in het browser-/systeemvenster een telefoon of apparaat in de buurt.
3. Scan de QR-code op de computer met de telefoon en bevestig daar.
4. Kies daarna op de computer **Toevoegen op dit toestel**.

Van telefoon naar telefoon:

1. Maak op de bestaande telefoon onder **Mijn account → Mijn toestellen** een
   koppellink.
2. Kies **Link delen** en stuur hem via het systeemdeelmenu naar de andere
   telefoon.
3. Log daar in met hetzelfde account en maak de nieuwe passkey.

Een toestel zonder pincode, patroon, wachtwoord of biometrische
schermvergrendeling kan geen ingebouwde passkey maken. Stel eerst
schermvergrendeling in, of gebruik een geschikte beveiligingssleutel met eigen
gebruikersverificatie. Actuele Safari-, Chrome- en Edge-versies ondersteunen
passkeys; oudere browsers en toestellen worden in de interface herkenbaar
afgevangen. De precieze tekst van systeemknoppen verschilt per platform. De
bestaande passkey blijft actief. De eigen koppellink is accountgebonden,
eenmalig bruikbaar en verloopt na tien minuten.

### Rooster

Onder **Beheer → Rooster** plant een beheerder wie wanneer waar staat. Zonder
rooster kent de app alleen wat er gebeurd is: een vrijwilliger die niet komt
opdagen laat geen registratie achter en is daardoor onzichtbaar.

Overlappende diensten voor dezelfde vrijwilliger worden geweigerd, met de
botsende dienst in de foutmelding; aansluitende diensten mogen wel. Een dienst
wordt nooit verwijderd maar geannuleerd, zodat het rooster achteraf te
reconstrueren blijft. `SHIFT_MAX_HOURS` (standaard 16) vangt typefouten af.

De vrijwilliger ziet onder **Klokken** de lopende of eerstvolgende dienst, met
een waarschuwing wanneer de dienst loopt maar er nog niet is ingeklokt.

**Snel vullen.** Bovenaan het rooster staan drie hulpmiddelen:

- *Rooster importeren (CSV)*: één regel per dienst met de kolommen
  vrijwilliger (naam, gebruikersnaam of e-mailadres), werkplek, datum, begin,
  eind en eventueel toelichting. Excel-CSV met puntkomma's, komma's of tabs en
  UTF-16 worden herkend. Een eindtijd vóór de begintijd betekent de volgende
  dag. Je ziet eerst elke regel met zijn probleem; er wordt niets opgeslagen
  zolang er één fout in zit. Het voorbeeldbestand staat op dezelfde pagina.
- *Dag kopiëren*: alle diensten van één dag naar één of meer andere dagen, op
  dezelfde kloktijd (ook over zomer-/wintertijd). Wat zou overlappen, te lang
  zou worden, of bij een uitgeschakelde werkplek of een verwijderd account
  hoort, wordt overgeslagen en gemeld.
- *Dienstoverzicht afdrukken*: één A4 per persoon met de eigen diensten, voor
  wie alleen met een pasje werkt (ook als selectie *alleen pasjeshouders*).

### Oefenmodus

Onder **Beheer → Voorbereiden** (of Platform) zet een beheerder de oefenmodus
aan. Daarna werkt alles echt — kiosk, scannen, uitklokken, beoordelen, signalen
— maar wat er wordt geregistreerd en ná het begin van de oefening begint, is
een *oefening*: het telt niet mee voor tegoeden, uitbetalingen en exports. Op
elke pagina en op de kiosk staat een oranje balk.

*Oefening beëindigen en wissen* verwijdert alle oefenregistraties met hun
correcties, waarnemingen en scanbewijzen. Accounts, passkeys, kiosks, stickers,
pasjes en diensten blijven staan: die instellen is juist het doel van de
oefening. Tijdens de oefening kunnen de urentellers niet worden gereset.
Echte uren van vóór de oefening die iemand tijdens de oefening doorgeeft,
blijven echt.

### Pauzes

Onder **Beheer → Pauzes** staat één hoofdschakelaar. Staat die uit — de
standaard — dan is er geen pauzeveld bij het invoeren van uren en wordt er
nooit iets afgetrokken.

Staat hij aan, dan verschijnt bij **Uren toevoegen** een veld waarin een
vrijwilliger zijn pauze invult; die tijd telt niet mee. Optioneel trekt de app
daarnaast automatisch pauze af vanaf een ingestelde dienstlengte. Een zelf
ingevulde pauze wordt daarbij nooit overschreven, en de aftrek maakt een
registratie nooit leeg.

De aftrek gebeurt eenmalig bij het afsluiten van een registratie en wordt daar
als concrete waarde vastgelegd. Een latere wijziging van het beleid verandert
dus niets aan uren die al zijn afgerond. Zet je pauzes helemaal uit, dan
blijven eerder vastgelegde pauzes bij die oude registraties staan.

Exports tonen **Bruto**, **Pauze** en **Duur** naast elkaar, zodat altijd na te
rekenen is waarom een totaal afwijkt van de kloktijden.

### Signalen

**Beheer → Signalen** toont patronen in gegevens die de app toch al vastlegt.
Een signaal is geen oordeel en verandert nooit zelf een registratie: dat zou
goedgekeurde uren stilzwijgend heropenen en de auditketen laten groeien met
gebeurtenissen die geen mens heeft veroorzaakt. De beheerder handelt via de
gewone beoordelingsflow.

| Signaal | Ernst | Wanneer |
| --- | --- | --- |
| Doorgestuurde QR | hoog, bij drukte aandacht | `RISK_SHARED_QR_ACCOUNTS` (3) of meer accounts op hetzelfde kioskvenster van 20 seconden. Scanden er in de omliggende minuten (`RISK_SHARED_QR_NEIGHBOUR_WINDOWS`, 3 vensters ervoor en erna) ook veel mensen bij dat scherm, dan is het een aankomstpiek en alleen *aandacht*; meer dan `RISK_SHARED_QR_MAX_PLAUSIBLE` (10) accounts in één venster blijft altijd hoog |
| Dagtotaal | hoog | meer dan `RISK_MAX_DAILY_HOURS` (16) uur op één kalenderdag |
| Identieke duur | aandacht | `RISK_IDENTICAL_DURATION_COUNT` (4) keer exact dezelfde duur bij zelf ingevoerde uren |
| Dienst zonder registratie | aandacht | een voorbije dienst zonder enige overlappende registratie |
| Buiten het rooster | aandacht | vanaf `RISK_UNPLANNED_MIN_COUNT` (2) registraties zonder geplande dienst |
| Gedeeld rekeningnummer | hoog | twee of meer accounts laten op dezelfde rekening uitbetalen |
| Tenaamstelling wijkt af | aandacht | de naam bij de rekening lijkt niet op de accountnaam |
| Rekening vlak vóór een uitbetaling gewijzigd | aandacht | binnen `RISK_PAYOUT_CHANGE_DAYS` (7) dagen vóór een ronde waarin die persoon meeging; het eerste invullen telt niet als wijziging, opnieuw invullen na verwijderen wel |
| Pasje op twee werkplekken | hoog | twee taps van hetzelfde pasje binnen `RISK_BADGE_JUMP_MINUTES` (5) minuten op verschillende werkplekken |
| NFC-tap na een lange stilte | aandacht, hoog bij een tellersprong | een URL van een sticker die langer dan `NFC_TAP_FRESH_MINUTES` (120) minuten stillag; zo lang kan een uitgelezen URL hebben klaargelegen |
| Meerdere accounts vlak na elkaar op één sticker | aandacht, hoog vanaf 3 accounts | opeenvolgende tellerstanden van één sticker door verschillende accounts binnen `RISK_NFC_RAPID_SECONDS` (10) seconden |
| Eigen uren zelf goedgekeurd | hoog | een registratie waarvan goedkeurder en eigenaar dezelfde zijn — alleen mogelijk voor de enige actieve beheerder, met een reden |

*Dienst zonder registratie* en *buiten het rooster* zwijgen volledig zolang er
geen rooster is. Het venster is `RISK_LOOKBACK_DAYS` (30) dagen — behalve voor
de twee rekeningsignalen, die naar de huidige stand kijken: een gedeeld
rekeningnummer is vandaag een probleem, ook als het maanden geleden is
ingevuld.

De twee NFC-signalen horen bij een eigenschap van de stickers: een URL die met
een NFC-app is uitgelezen maar niet geopend, blijft geldig tot iemand anders de
sticker tapt, en kan dan op elk moment en door elk account worden geopend. Een
registratie met *NFC-tap na een lange stilte* wacht daarom op beoordeling, en
in én uit via een sticker zonder presentiecontrole ertussen ook — die laatste
zonder aandachtspunt, dus de bulkactie *bewezen* neemt hem mee. Een
presentieronde tussendoor maakt automatisch goedkeuren weer mogelijk. Waar dit
risico zwaar weegt, is een kiosk-QR beter: die code leeft twintig seconden.

Het signaal *doorgestuurde QR* verdient toelichting. Een kioskcode leeft twintig
seconden en `AttendanceProof` legt kiosk, tijdvenster en gebruiker vast; de
unieke sleutel is (kiosk, gebruiker, venster). Eén persoon kan een venster dus
niet hergebruiken, maar meerdere personen op hetzelfde venster is precies de
handtekening van een doorgestuurde of gefotografeerde code.

### Meldingen en pushberichten

Vrijwilligers krijgen bericht wanneer hun uren zijn goedgekeurd of afgewezen —
bij een afwijzing inclusief de reden — en een herinnering wanneer zij na
`CLOCK_REMINDER_HOURS` (8) nog ingeklokt staan. Die herinnering komt eenmalig
per registratie en is bedoeld om de automatische afsluiting te voorkomen.

Een tegoedregel kan daarnaast een bericht sturen zodra iemand hem haalt. Dat
staat per regel aan of uit en gebeurt hoogstens één keer per urenperiode; gaat
de urenteller op nul, dan is het volgende keer weer nieuws. Bij een
bulkgoedkeuring gaat het bericht één keer per vrijwilliger uit en niet per
registratie, want een mijlpaal hangt aan het totaal.

Meldingen staan altijd in de app, bovenaan het scherm. Web push is alleen de
aanjager en volledig optioneel: zonder VAPID-sleutel blijft de functie uit en
werken de meldingen in de app gewoon.

De verstuurde pushberichten bevatten **geen inhoud**. Zij wekken alleen de
service worker, die de tekst daarna zelf ophaalt via een gewoon ingelogd
verzoek. Er passeert dus nooit een persoonsgegeven de pushdienst van Google of
Mozilla. Maak een sleutel met:

```bash
docker compose exec web python manage.py generate_vapid_key --output /tmp/vapid.pem
docker compose cp web:/tmp/vapid.pem ./secrets/vapid_private_key
chmod 600 ./secrets/vapid_private_key
docker compose exec web rm -f /tmp/vapid.pem
```

Schrijf niet rechtstreeks naar `/run/secrets/`: dat is een alleen-lezen bind
mount. Redirect de uitvoer ook niet zonder `--output`, want dan komt er een
waarschuwing achteraan die het sleutelbestand onbruikbaar maakt.

Maak het bestand aan vóórdat je `VAPID_KEY_PATH` erheen laat wijzen. Bestaat
het pad nog niet bij het starten, dan maakt Docker er een lege map van; de
service start dan zonder klacht maar zonder sleutel.

Zet daarna `VAPID_KEY_PATH=./secrets/vapid_private_key`, vul `VAPID_CONTACT`
met een contactadres en start **`web` én `worker`** opnieuw. De worker stuurt
de herinnering bij een vergeten uitklok en heeft dezelfde sleutel nodig. Raak
je de sleutel kwijt, dan moet ieder toestel zich opnieuw aanmelden voor
meldingen; bewaar hem bij de andere secrets.

Onder **Mijn account → Meldingen** zet een vrijwilliger
push per toestel aan. Abonnementen die de pushdienst als verlopen meldt worden
automatisch opgeruimd; gelezen en verlopen meldingen na
`NOTIFICATION_RETENTION_DAYS` (60).

### Eigen uren downloaden

Een vrijwilliger downloadt zijn eigen registraties als CSV of Excel via het
dashboard of de privacypagina, inclusief eerdere urenperioden. De selectie is
hard begrensd op het eigen account. Dit dekt het AVG-recht op inzage en
dataportabiliteit.

Het Excel-bestand bevat zijn tegoeden op een eigen tabblad; als los bestand
staan ze ook op de privacypagina. Het recht op inzage gaat over alles wat er van
iemand wordt vastgelegd, niet alleen over de uren.

### Uren beoordelen

Onder **Beheer → Te beoordelen** kan een beheerder alle registraties **zonder
aandachtspunt** in één keer goedkeuren. Die bulkactie geldt uitsluitend voor
registraties die via NFC of QR zijn geklokt en daarna door niemand zijn
bijgesteld. Zelf ingevoerde uren vallen er altijd buiten: daar zit geen
aanwezigheidsbewijs achter, en dat is precies de reden dat ze worden beoordeeld.
Registraties mét een aandachtspunt — handmatig geklokt, achteraf zelf aangepast,
niet aangetroffen, automatisch afgesloten of uitgeklokt door een controleur —
blijven er eveneens buiten: juist die horen stuk voor stuk te worden bekeken.
De bulkactie levert één auditregel op met de betrokken registraties.

**Niemand keurt zijn eigen uren goed.** Dat geldt ook voor beheerders. Hun
zelf ingevoerde of handmatig geklokte uren, en een klokregistratie met een
aandachtspunt (zoals *niet aangetroffen*), gaan naar *te beoordelen* zoals bij
iedereen. In die lijst staan bij je eigen registraties geen knoppen *Goedkeuren* en
*Aanpassen*; een andere beheerder doet dat. De bulkactie slaat je eigen uren
over. Je eigen uren pas je aan via je eigen urenoverzicht, en dan gaan ze
opnieuw naar beoordeling.
Ben je de enige actieve beheerder, dan kun je je eigen uren toch goedkeuren,
maar alleen met een reden. Die reden komt in het auditlog
(`entry.self_approved`) en de registratie verschijnt als hoog signaal onder
**Beheer → Signalen**, zodat een tweede beheerder het later terugziet. Een
schone klokregistratie (in én uit op een klokpunt, zonder aandachtspunt) keurt
voor een beheerder op dezelfde manier automatisch goed als voor iedereen.

Past een vrijwilliger een reeds geklokte registratie achteraf aan, dan krijgt
zij het aandachtspunt **tijden achteraf zelf aangepast**. Zonder die markering
hield een via QR of NFC vastgelegde registratie na het bijstellen haar schone
uiterlijk en kon zij alsnog met de bulkactie meeliften.

### Activiteiten doorzoeken

**Beheer → Activiteiten** filtert het auditlog op uitvoerder, soort actie,
periode en vrije tekst, met honderd regels per pagina. Zonder filters is een
log met een bewaartermijn van jaren onbruikbaar zodra je iets concreets zoekt.

### Pasjes

Voor vrijwilligers zonder smartphone. Het pasje is dezelfde chip als de
stickers aan de muur — NTAG 424 DNA — maar in kaartformaat, en met een
omgekeerde betekenis: de sticker bewijst een plek, het pasje bewijst een
persoon.

Dat maakt het een **toonbewijs**: wie het in handen heeft, klokt als die
persoon. De presentieronde is het tegenwicht. Bij pasjes is die ronde dus geen
extraatje maar het controlemiddel waar het model op leunt; instrueer de
controleurs daarop.

**Uitgeven.** Onder **Beheer → Pasjes** geef je een pasje uit aan een
vrijwilliger. De opdruk wordt voorgesteld met het eerstvolgende vrije nummer.
Eén geldig pasje per persoon: een vervanger vraagt eerst om het oude in te
trekken.

**Beschrijven.** Druk op *Beschrijven* en tap de kaart met de beheerapp op een
Android-toestel, precies zoals bij een NFC-sticker. Er is geen aparte app en
geen nieuwe versie voor nodig. Een chip kan maar één ding zijn: een kaart die
al als klokpunt is ingesteld, wordt geweigerd.

**Het leesstation.** Zet bij een QR-scherm het vinkje *Leest ook pasjes* aan
onder **Beheer → Klokpunten**. Hetzelfde apparaat toont dan de roterende QR
voor wie een telefoon heeft én leest pasjes voor wie er geen heeft. Druk bij
het opstellen één keer op *Pasjeslezer starten*; daarna leest het scherm door
zolang de pagina open staat.

Dit vraagt **Chrome op Android**. Een iPad kan geen pasjes lezen; daar blijft de
QR-code gewoon werken en zegt het scherm dat het geen pasjes leest.

**Klokken.** Eén tik klokt in of uit, afhankelijk van de stand van het
leesstation. De werkplek wordt zo bepaald:

1. loopt er een dienst voor deze persoon, dan die werkplek;
2. is er maar één actieve werkplek, dan die;
3. anders vraagt het scherm één tik op de juiste werkplek.

Uitklokken vraagt nooit iets en landt op het leesstation zelf: dáár sta je op
dat moment. De werkplek waar je gewerkt hebt staat op de begintijd, en dat is
wat een presentieronde en de export gebruiken.

Zonder die afleiding zou elke pasjesregistratie de ingang als werkplek krijgen,
en dan ziet een presentieronde bij de bar die mensen niet staan.

Bij het inklokken toont het scherm alleen de werkplek en de tijd. Bij het
uitklokken ook de duur, het urentotaal van deze urenperiode en het
tegoedensaldo — voor wie geen telefoon heeft is dat scherm de enige plek waar
hij die getallen ziet. Na acht seconden is het scherm weer leeg.

Een NFC-lezer vuurt bij één kaart vaak twee keer. Binnen
`BADGE_TAP_COOLDOWN_SECONDS` (30) telt een tweede tap daarom als dezelfde
handeling.

**Goedkeuren.** Pasje-uren keuren direct goed zolang er geen aandachtspunt is.
Dat is dezelfde regel die al gold: beide tijdstippen komen van een apparaat op
locatie en niemand heeft ze kunnen typen. Wordt iemand bij een presentieronde
niet aangetroffen, dan gaat die registratie alsnog terug naar *te beoordelen* —
goedkeuring is geen eenrichtingsdeur.

**Pasje kwijt.** Trek het in met een reden. Elke volgende tap wordt geweigerd
en vastgelegd, dus je ziet of een verloren pasje nog gebruikt wordt. Opnieuw
uitgeven is een nieuw pasje met een nieuwe sleutel op een nieuwe kaart; een
ingetrokken pasje komt nooit terug.

Een gevonden pasje verraadt niets. Wie het tegen een telefoon houdt, krijgt een
pagina die alleen zegt dat het bij een leesstation hoort — niet van wie het is
of dat het geldig is. Overweeg daarom een nummer op de kaart in plaats van een
naam: dat maakt teruggeven net zo makkelijk en misbruik moeilijker.

**Accounts zonder telefoon.** Zet op het accountscherm het vinkje *Alleen met
pasje*. Dat wist het wachtwoord: inloggen kan dan niet meer, en dat is de
bedoeling — het account bestaat om uren aan te hangen en klokt via het
leesstation. Een controleur of beheerder kan dit niet zijn, want die moeten wél
kunnen inloggen. Uitzetten geeft het wachtwoord niet terug; gebruik daarvoor
het gewone wachtwoordherstel.

Zo iemand krijgt geen meldingen en kan zijn eigen urenoverzicht niet
downloaden. Het recht op inzage verdwijnt daar niet mee: verstrek de uitdraai
op verzoek uit de export.

### Tegoeden

Onder **Beheer → Tegoeden** staan zes tabbladen: *Tekst*, *Soorten*, *Regels*,
*Speciale dagen*, *Saldi* en *Uitbetalen*.

**Soorten.** Een tegoedsoort is een rij, geen keuzelijst in code: tickets,
munten, een uitbetaling in geld of iets eigens. Een verse installatie begint
met vier tickets, munten en een uitbetaling. De sleutel komt letterlijk in
placeholders terecht (`%TEGOED_MUNTEN`) en ligt na het aanmaken vast, zodat de
tekst op de tegoedenpagina niet stilletjes stukgaat. Per soort kies je of
meerdere regels bij elkaar worden opgeteld of dat alleen de hoogste telt.
Alleen een soort met de eenheid *Geld* kan via een bankopdracht worden
uitbetaald.

**Speciale dagen.** Een venster in de tijd, geen kalenderdatum: een opbouwdag
loopt van donderdag 20:00 tot vrijdag 04:00. Uren tellen mee voor zover ze
binnen het venster vallen, ook als de dienst er buiten begon of eindigde. De
pauze wordt naar rato afgetrokken.

**Regels.** Een regel keert een vast bedrag uit of een bedrag per uur, onder
nul of meer voorwaarden:

- minimaal *n* uur in de urenperiode;
- minimaal *n* uur op een speciale dag;
- ingeklokt vóór een tijdstip op een speciale dag;
- uitgeklokt ná een tijdstip op een speciale dag.

Je kiest of álle voorwaarden moeten kloppen of minstens één. Een vast bedrag
kan zich herhalen per drempel (elke vijftien uur opnieuw). Voorwaarden kijken
altijd naar wat iemand écht gewerkt heeft, ook als een andere regel die uren al
heeft verbruikt.

**Verbruik.** Regels lopen van boven naar beneden; wie eerst staat, rekent
eerst. Zet je *verbruikt de meegetelde uren* aan, dan tellen die uren niet meer
mee voor de regels eronder. Zo levert een dag met een vaste vergoeding niet óók
nog het gewone uurtarief op. Verbruik gebeurt alleen als de regel daadwerkelijk
uitkeert: haalt iemand de voorwaarde niet, dan vallen zijn uren gewoon terug op
het uurtarief.

Verbruik geldt per tegoedsoort. Uren die voor geld zijn opgegaan leveren nog
gewoon munten op; wil je dat niet, zet de speciale dag dan op de uitsluitlijst
van de muntenregel.

Voorbeeld. Iemand werkt 22 uur, waarvan 8 op de opbouwdag. Regel 1 (vast bedrag
€ 100,00 op de opbouwdag, verbruikt uren, minimaal 8 uur en ingeklokt vóór
09:00) en regel 2 (€ 5,00 per uur) leveren samen € 170,00 op: honderd euro voor
de dag plus veertien resterende uren maal vijf. Zonder verbruik was het € 210,00
geweest.

**Tekst.** De ingebouwde editor ondersteunt koppen, vet, cursief, onderstrepen,
lijsten en een beperkt kleurenpalet. Het menu *Invoegen* zet de juiste
placeholder in de tekst, met de sleutels die je hebt aangemaakt:

| Placeholder | Toont |
|---|---|
| `%NAAM`, `%VOORNAAM` | de naam van de lezer |
| `%AANTAL_UREN_GOEDGEKEURD` | goedgekeurde uren |
| `%10*AANTAL_UREN_GOEDGEKEURD` | uren × een zelfgekozen getal |
| `%MINIMAAL_15_UREN_GEHAALD` | `wel` of `niet` bij een urengrens |
| `%UREN_IN_BEOORDELING` | ingediend, nog niet beoordeeld |
| `%UREN_TOTAAL_GEREGISTREERD` | goedgekeurd plus in beoordeling |
| `%UREN_OP_OPBOUWDAG` | uren binnen dat dagvenster |
| `%URENPERIODE_START` | datum waarop de teller op nul ging |
| `%TEGOED_MUNTEN` | saldo als getal |
| `%TEGOED_MUNTEN_VOLUIT` | saldo met eenheid, bijvoorbeeld *29 munten* |
| `%VERDIEND_MUNTEN`, `%UITGEKEERD_MUNTEN` | de twee helften apart |
| `%RESTUREN_VOOR_MUNTEN` | nog te gaan tot de volgende mijlpaal |
| `%MIJLPAAL_MUNTEN_GEHAALD` | `wel` of `niet` |
| `%IBAN_STATUS` | stand van de uitbetaalgegevens |
| `%TEGOEDENTABEL` | de saldotabel op de plek die je kiest |
| `%ALS_MUNTEN_GEHAALD{…}%ANDERS{…}%EINDE` | voorwaardelijk tekstblok |

Achter een getal mag `|omlaag`, `|omhoog`, `|exact` of `|2dec` staan; zonder
achtervoegsel geldt de paginabrede keuze. Een placeholder die niet bestaat
blijft letterlijk staan — zo zie je meteen dat er een sleutel verkeerd staat in
plaats van een lege plek waar een getal hoorde. Onveilige HTML, scripts,
gebeurtenisattributen en onbekende kleuren worden bij opslaan verwijderd.

Op hetzelfde tabblad zet je per kolom of de tegoedentabel *Verdiend*,
*Uitgekeerd*, *Saldo*, *Nog te gaan* en *Uitleg* toont. Staat
`%TEGOEDENTABEL` niet in de tekst, dan komt de tabel boven de tekst.

De tabel toont alleen soorten waar iets over te zeggen valt: er is een regel
voor, of er staat iets op de teller. Een soort zonder regel kan nooit verdiend
worden en zou alleen een rij nullen opleveren.

**Saldi.** Per persoon: verdiend, correcties, uitgekeerd en saldo. Hier boek je
een handmatige correctie (altijd met een reden), leg je vast dat een ticket of
munt is uitgereikt, keur je iemands uitbetaalgegevens goed of af, en sluit je
een account uit van tegoeden. Regels worden nooit gewijzigd: een fout gaat er
als tegenboeking bij, zodat de geschiedenis leesbaar blijft. Een saldo mag
negatief worden — wordt een registratie afgekeurd nadat het tegoed al is
uitgekeerd, dan blijft die schuld zichtbaar.

**Uitbetalen.** Zie *Geld overmaken* hieronder.

Alleen afgesloten, goedgekeurde registraties uit de huidige urenperiode tellen
mee.

### Uitbetaalgegevens

Iedere vrijwilliger kan onder **Mijn account** een tenaamstelling en
rekeningnummer opgeven. Invullen is niet verplicht; het is alleen nodig voor
een tegoed in geld. Het rekeningnummer wordt gecontroleerd op lengte per land
en op de controlecijfers (mod-97). De hele SEPA-zone mag; een rekening
daarbuiten wordt wel bewaard maar gaat niet mee in een bankbestand.

**De vrijwilliger geeft het zelf op en is er zelf verantwoordelijk voor.** Of
een naam bij een rekeningnummer hoort is buiten een bank om niet vast te
stellen; een beheerder die daarvoor tekent bevestigt iets wat hij niet kan
weten. Zelf opgegeven gegevens zijn daarom meteen bruikbaar voor een
uitbetaling.

Eén geval wacht wél op een beheerder: **een tenaamstelling die afwijkt van de
accountnaam.** Dat is geen controle van het nummer maar een besluit — maken we
geld over naar een ander dan de vrijwilliger, bijvoorbeeld een ouder? Zo'n
rekening verschijnt als signaal onder **Beheer → Signalen** en blijft buiten
elke uitbetaalronde tot iemand akkoord geeft.

Een beheerder kan een rekening ook blokkeren als hij daar reden toe heeft; dan
gaat hij er weer uit.

Twee accounts met hetzelfde rekeningnummer en een rekening die vlak vóór een
uitbetaalronde is aangepast leveren allebei een signaal op.

**Verplicht stellen.** Onder **Beheer → Platform** kun je een rekeningnummer
verplicht maken voor vrijwilligers. Wat er dan gebeurt:

- **klokken en uren indienen blijven altijd werken.** Iemand die om zes uur bij
  de poort staat mag daar nooit op stuklopen; uren zijn het enige wat je echt
  niet kwijt wilt;
- de tegoedenpagina en de eigen downloads leiden naar het invulformulier, en op
  het dashboard staat een melding die pas verdwijnt als het is ingevuld.

Buiten schot blijven, zonder dat je er iets voor hoeft te doen: wie is
uitgesloten van tegoeden — dat vinkje is de ontsnapping voor wie geen geld
aanneemt of geen rekening heeft — en wie alleen met een pasje werkt, want die
kan niet inloggen. Beheerders worden nooit weggeleid; anders zouden ze niet
meer bij de schakelaar kunnen die ze zelf hebben omgezet.

**Invullen namens iemand anders.** Onder **Beheer → Tegoeden → Saldi** kun je
per persoon de gegevens vastleggen. Dat is bedoeld voor wie niet kan inloggen.
Neem ze over van een bankpas of afschrift en bevestig dat. Dat het door beheer
is ingevuld blijft zichtbaar bij de status en staat in het auditlog — daar is
de verantwoordelijkheid wél verschoven, en dat hoort niemand achteraf te
hoeven raden.

### Geld overmaken

Vul eerst onder **Beheer → Platform** de rekening van de vereniging in; zonder
naam en rekeningnummer weigert de bank het bestand.

Onder **Beheer → Tegoeden → Uitbetalen** zie je wie er klaarstaat en wie niet,
met de reden erbij: geen gegevens ingevuld, een tenaamstelling die nog op
akkoord wacht, een geblokkeerde rekening, een rekening buiten de SEPA-zone of
een account dat is uitgesloten van tegoeden. Dat overzicht ís het concept — een ronde
bestaat pas als je hem vastlegt, en op dat moment gaan de bedragen van de saldi
af. Daarna haal je het bankbestand op (`pain.001.001.03`, de versie die elke
Nederlandse bank accepteert).

Naam, rekeningnummer en bedrag staan als kopie op de regel, dus een tweede
download levert exact hetzelfde bestand op, ook als iemand daarna van bank
wisselt. Het bestand staat nergens op schijf: het bevat de rekeningnummers van
alle vrijwilligers tegelijk en wordt bij elke download opnieuw opgebouwd.

Weigert de bank het bestand, of trek je de opdracht in, dan draai je de ronde
terug. Er wordt niets verwijderd: de bedragen komen als tegenboeking terug bij
de vrijwilligers en gaan mee in de volgende ronde. Daarom levert een
teruggedraaide ronde **geen bankbestand meer** op; in plaats daarvan is er een
*Overzicht (geen bankopdracht)* — een CSV met namen, bedragen en alleen de
laatste cijfers van elk rekeningnummer, als bewijs van wat er is aangeboden.

Is het bankbestand al eens opgehaald, dan vraagt terugdraaien een extra vinkje:
dat de bank het bestand aantoonbaar heeft geweigerd of dat de opdracht is
ingetrokken. Zonder die bevestiging blijven de bedragen van het saldo af. Een
opgehaald bestand kan nog bij de bank liggen, en dan zou dezelfde uitbetaling
er twee keer uitgaan. Dien een eenmaal teruggedraaid bestand nooit meer in.

### Logo en pictogram

Onder **Beheer → Platform** upload je het logo (PNG, JPG of WebP, hoogstens
1 MB). Het staat in de kop, op de kiosk en op de poster. Het app-pictogram (het
icoon op het beginscherm en in de browsertab) wordt uit het logo gemaakt op de
achtergrondkleur die je kiest; een apart vierkant pictogram uploaden kan ook.
Een telefoon die de app al op het beginscherm heeft, toont het nieuwe icoon
soms pas na opnieuw installeren.

### Poster voor de ingang

**Beheer → Voorbereiden → Poster voor de ingang** maakt een A4 "Eerste keer
crew?" met een QR-code. Plak er een algemene uitnodigingslink in (die zie je
alleen bij het aanmaken, onder Mensen & toegang); zonder link verwijst de
poster naar de startpagina. Afdrukken met Ctrl+P of *Delen › Afdrukken*.

### Platformnaam en slogan

Onder **Beheer → Platform** kan een beheerder de naam en slogan aanpassen. De
wijziging verschijnt in navigatie, paginatitels, inlogscherm, voettekst,
deelacties en het PWA-manifest. De standaardwaarden zijn `FeestBouwers` en
`We gaan een feestje bouwen!`.

### Accounts blokkeren en verwijderen

**Blokkeren** is tijdelijk: rollen, e-mailadres, wachtwoord en passkeys blijven
bewaard, maar alle actieve sessies eindigen en inloggen wordt geweigerd. Een
beheerder kan het account later weer activeren.

**Verwijderen** is de definitieve beheeractie. Het wachtwoord wordt
onbruikbaar, passkeys worden ingetrokken, herstelroutes vervallen, rollen
worden verwijderd en het e-mailadres komt vrij. Naam en gebruikersnaam worden
direct geanonimiseerd. Historische uren en auditregels blijven alleen binnen de
ingestelde bewaartermijn beschikbaar. Het eigen account, de laatste actieve
beheerder en een account met een lopende teller kunnen niet worden verwijderd.

### Een nieuwe urenperiode starten

Onder **Beheer → Mensen & toegang** kan een beheerder de urenteller van één
account of van alle niet-verwijderde accounts op nul zetten. Dit start een
nieuwe urenperiode; registraties uit eerdere perioden worden niet verwijderd.
Een reset is pas mogelijk nadat de betreffende personen zijn uitgeklokt en
alle te beoordelen uren zijn afgehandeld. De actie vraagt een recente
passkeybevestiging, een expliciete bevestiging in de browser en wordt in het
auditlog vastgelegd.

Nieuwe registraties worden door een database-lock eenduidig aan de oude of
nieuwe periode gekoppeld, ook als iemand precies tijdens een reset probeert te
klokken. In het portaal en op de pagina Tegoeden tellen alleen registraties uit
de huidige urenperiode mee.

Een vrijwilliger kan zijn eigen registraties uit een afgesloten periode niet
meer aanpassen; een beheerder kan dat wél, via **Uren corrigeren**. De
overlapcontrole kijkt daarbij naar de periode waar de registratie zelf in zit,
niet naar de huidige — anders zou een correctie in een oude periode nooit
botsen met haar eigen buren en dus ongemerkt dubbele uren kunnen opleveren.

## Beheerflow

Het beheer is ingedeeld naar de fase van het evenement:

- **Voorbereiden**: een checklist (crew, tweede beheerder, werkplekken, kiosk,
  rooster, pasjes, tegoeden, rekening van de vereniging) met per stap een link,
  de oefenmodus en de poster.
- **Tijdens**: te beoordelen, nu aan het werk, signalen en aanwezigheidschecks.
- **Afronden**: beoordelen, tegoeden controleren, uitbetalen, bewaren en de
  urentellers op nul.

Onderaan elke fase staan alle beheerpagina's. De stappen hieronder zijn de
volledige route voor een nieuwe instantie.

1. Activeer accounts en ken additieve rechten toe onder **Beheer → Mensen & toegang**; of maak een eenmalige uitnodiging. Een *algemene link* dient voor een hele groep tegelijk; daarbij hoort verplicht een maximum aantal accounts (1 tot en met 500). Die grens is er omdat een algemene link accounts oplevert die meteen actief zijn — er komt geen activatie door een beheerder meer aan te pas, dus één gelekte link zou zonder grens dertig dagen lang onbeperkt werkende accounts opleveren. De link sluit zichzelf zodra het maximum is bereikt en verdwijnt dan uit *Open uitnodigingen*. Beheerrechten blijven voorbehouden aan de eenmalige uitnodiging.
2. Maak werkplekken onder **Beheer → Klokpunten**.
2a. Plan desgewenst diensten onder **Beheer → Rooster**; dat maakt no-shows en klokken buiten het rooster zichtbaar.
3. Maak NFC-stickers en QR-schermen onder **Beheer → Klokpunten**.
4. Open een kiosk-enrollmentlink één keer op de tablet. De intrekbare credential blijft alleen in de lokale browseropslag.
5. Open voor een tag de vijf minuten geldige deep link op een Android 10+-toestel met de beheerapp en tap de fysieke tag.
6. Publiceer uitsluitend een extern gesigneerde release-APK via de read-only mount uit `ANDROID_APK_PATH`. De signing-keystore hoort nooit in Git of het image.
7. Heb je vrijwilligers zonder smartphone: zet bij één QR-scherm *Leest ook pasjes* aan, geef pasjes uit onder **Beheer → Pasjes**, beschrijf ze met de beheerapp en markeer die accounts als *Alleen met pasje*.
8. Wil je met tegoeden werken: maak de soorten en eventueel speciale dagen onder **Beheer → Tegoeden**, zet de regels erbij en schakel de pagina in. Betaal je in geld uit, vul dan ook de rekening van de vereniging in onder **Beheer → Platform** en vraag vrijwilligers hun uitbetaalgegevens in te vullen onder **Mijn account**.

De instellink uit stap 5 draagt kortlevend sleutelmateriaal. Standaard gebruikt
hij het custom scheme `feestbouwers://`, dat een andere app op hetzelfde
toestel kan registreren en zo kan onderscheppen. Met een geverifieerde App Link
is dat uitgesloten. Die omschakeling kent twee schakelaars, omdat een toestel
met een oudere app een https-instellink niet kan openen:

| Instelling | Effect |
| --- | --- |
| `ANDROID_APP_FINGERPRINTS` | Publiceert `/.well-known/assetlinks.json`; de link blijft ongewijzigd. |
| `ANDROID_APP_LINK_ENABLED=1` | Maakt van de instellink een geverifieerde https-App Link. |

Zet de tweede pas om nadat elk beheertoestel een APK heeft die de intentfilter
voor `/nfc/instellen/` declareert. De volledige volgorde, met de
`adb`-controles en het terugrolpad, staat in
[DEPLOY.md](DEPLOY.md) onder *App Links
uitrollen*.

Locatie en klokmodus worden bij iedere nieuwe scan server-side gelezen en vereisen geen nieuwe NFC-personalisatie. Sleutelrotatie vereist een nieuwe fysieke tap.

Onder **Beheer → Downloaden** kan de beheerder registraties selecteren op
datumperiode, vrijwilliger, status, bron, in-/uitkloklocatie, risicomarkering en
urenperiode. Kies **Huidige urenperiode**, **Eerdere urenperioden** of **Alle
urenperioden**. CSV bevat de gefilterde detailregels met de urenperiode per
regel; Excel bevat daarnaast een totalenblad met de goedgekeurde uren binnen
dezelfde selectie.

### Wachtwoord herstellen

De link **Wachtwoord vergeten?** staat altijd op het inlogscherm. Als SMTP is
ingesteld, kan de gebruiker zelf een herstellink per e-mail aanvragen. Zonder
SMTP maakt een beheerder onder **Mensen & toegang → Hulp bij toegang** een
eenmalige link. "Zonder SMTP" betekent: `EMAIL_HOST` is leeg. De zelfservice-
URL's worden dan niet geregistreerd, en de mailbackend valt terug op de
dummy-backend — anders zou elke verzending blijven hangen op een verbinding
naar `localhost:587`. Die link verloopt na één uur, werkt één keer en beëindigt na
gebruik alle bestaande sessies van het account. De beheerder ziet en bepaalt
het nieuwe wachtwoord niet.

Let op: het initiële wachtwoordsecret wordt alleen gebruikt wanneer het
bootstrapaccount nog niet bestaat. Het aanpassen van
`secrets/initial_admin_password` wijzigt dus bewust geen bestaand wachtwoord.
Gebruik daarna **Mensen & toegang → Hulp bij toegang** of voer eenmalig
`python manage.py changepassword GEBRUIKERSNAAM` uit.
