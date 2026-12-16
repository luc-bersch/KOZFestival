# Ontwerp en keuzes

Hoe FeestBouwers fraudebestendigheid bereikt en waarom die keuzes zo zijn.

## Belangrijkste beveiligingseigenschappen

- NFC: alleen NTAG 424 DNA; AES-CMAC, UID en oplopende 24-bits teller worden server-side gecontroleerd. De tagsleutel staat versleuteld met een apart Docker-secret.
- QR: iedere apparaatgekoppelde kiosk ontvangt per servervenster van 20 seconden een ondertekende code. Alleen het scanverzoek moet vóór de deadline aankomen; sinds 1.12.0 telt daarvoor het moment van aankomst in Django, vóór het wachten op de domeinlock, zodat een zware beheeractie een tijdige scan niet alsnog laat verlopen. De kiosk meet zijn rondreistijd en haalt een code uit beeld zodra er minder tijd over is dan een scan nodig heeft (W-FB-05/06). Sinds 1.13.0 geldt een respijt van `QR_GRACE_SECONDS` (standaard 3 s, hoogstens 10) na het einde van het venster, voor een scan die op tijd vertrok maar over trage festivalwifi te laat binnenkwam; de eenmaligheid per kiosk, account en venster blijft gelden. Daarmee is het doorstuurvenster van een gefotografeerde code ~15% langer; dat is een bewuste keuze van de organisatie (november 2026). De code zelf is sinds 1.13.0 compact: 31 bytes (kiosk, venster, configuratietag, nonce) plus een HMAC-SHA256 van 96 bit, 58 tekens in plaats van ~240, zodat de QR-code grover is en sneller scant. Een geaccepteerde scan krijgt vervolgens 120 seconden om in dezelfde browsersessie te worden afgerond; het centrale passkeybeleid bepaalt of daarbij een passkey nodig is.
- Sessie: NFC- en QR-bewijzen zijn gekoppeld aan een stabiel, willekeurig sessiegeheim. Een login die de Django-sessie-ID roteert verbreekt die binding niet.
- Klokken: database-locks, een gedeeltelijke unieke index en idempotentiesleutels voorkomen dubbele of gelijktijdige klokacties.
- Handmatig klokken: een vrijwilliger kan zonder klokpunt in- of uitklokken. Zodra één van beide momenten handmatig is vastgelegd, blijft de volledige registratie herkenbaar en moet zij worden beoordeeld; QR/NFC en handmatig mogen worden gecombineerd. Hetzelfde geldt wanneer een reeds geklokte registratie achteraf wordt bijgesteld: die krijgt het aandachtspunt **tijden achteraf zelf aangepast** en valt daarmee buiten elke bulkgoedkeuring.
- Passkeys: WebAuthn vereist user verification. Nieuwe passkeys vragen een recente bestaande passkey; beheerders kunnen credentials intrekken. Het platformbeleid is standaard verplicht, kan uitsluitend voor de eigen uren van aangewezen vrijwilligers worden versoepeld en heeft een expliciete, gelogde noodstand.
- Controle: ‘niet aangetroffen’ markeert risico zonder automatisch uitklokken. Expliciet uitklokken door een controleur gaat altijd naar beoordeling.
- Functiescheiding: niemand keurt zijn eigen uren goed, ook een beheerder niet. Uren met een aandachtspunt en alle handmatige uren van een beheerder gaan naar *te beoordelen*; `entry_approve`, de bulkactie en `admin_entry_edit` weigeren eigen uren zolang er een andere actieve beheerder is. Alleen de enige actieve beheerder kan het toch, met een verplichte reden, een auditregel (`entry.self_approved`) en een hoog risicosignaal. Uren lopen door naar tegoeden en SEPA-uitbetalingen; zonder deze grens stelde een beheerder zijn eigen uitbetaling vast, ook nadat een controleur hem als niet aangetroffen had gemarkeerd. Een schone klokregistratie keurt automatisch goed zoals bij iedereen: dat is de regel van de app, geen goedkeuring door de eigenaar.
- Automatisch goedkeuren (2.0): bewezen uren — in én uit bij een klokpunt, zonder aandachtspunt — keuren bij het afsluiten vanzelf goed (`services.proven_approval`). De beslissing kijkt naar de aandachtspunten van de registratie zelf én naar de signalen die op die ene registratie te zien zijn: een duur boven `AUTO_APPROVE_MAX_HOURS` of een dagtotaal boven `RISK_MAX_DAILY_HOURS`, en een QR-venster met meer accounts dan `RISK_SHARED_QR_MAX_PLAUSIBLE`. Zo'n signaal komt als aandachtspunt bij de registratie. De drempel voor een gedeeld venster ligt bewust bij "fysiek onmogelijk" en niet bij de signaaldrempel van drie: drie mensen in twintig seconden is bij een aankomstpiek normaal (W-FB-09), en de automatische goedkeuring zou dan juist bij drukte wegvallen. In én uit via een NFC-sticker zonder presentiecontrole ertussen blijft wachten (FB-004): een SUN-URL is over te dragen. De goedkeuring staat in het auditlog als `entry.auto_approved` zonder actor (`record_event(..., system=True)`); een beheerder kan haar altijd terugdraaien door af te wijzen. Een uitklokscan binnen `DOUBLE_SCAN_SECONDS` (60) na het inklokken wordt genegeerd en gelogd als `clock.duplicate_ignored`, zodat een dubbele scan geen goedgekeurde registratie van 0 minuten oplevert.
- Signalering: patronen in de al vastgelegde gegevens worden zichtbaar gemaakt onder **Beheer → Signalen**, waaronder meerdere accounts op hetzelfde kiosktijdvenster. Een signaal verandert nooit zelf een registratie.
- Audit: applicatiegebeurtenissen vormen een SHA-256-keten. PostgreSQL-triggers blokkeren wijzigingen en ongecontroleerde verwijderingen van auditregels, waarnemingen en revisies. Alleen de bewaartermijnopruiming mag oude ketenprefixen verwijderen en verankert daarbij de laatste verwijderde hash; sinds 1.11.0 kan dat op PostgreSQL uitsluitend via de SECURITY DEFINER-functie `uren_prune_audit_prefix`, die alleen een prefix van minstens een jaar oud weghaalt. De volgorde van de keten is de kolom `sequence`, uniek afgedwongen door de database en toegekend onder een advisory lock; `occurred_at` is daarvoor ongeschikt omdat twee gebeurtenissen dezelfde microseconde kunnen delen. Om diezelfde reden snoeit de bewaartermijn op ketenpositie en niet op tijd: alleen zo blijft het verwijderde deel gegarandeerd een prefix.

### Auditketen: wat de keten wel en niet bewijst

De audit van oktober 2026 liet zien dat een geldige keten weinig zei. De hash
dekte het tijdstip niet, de laatste gebeurtenissen konden weg zonder dat iets
het merkte, elke sessie van de app kon de retentievlag zetten, en de app
verbond als superuser en kon de triggers dus uitschakelen. Sindsdien:

- **Hashversie 2** neemt ketenpositie en tijdstip mee. Bestaande regels zijn
  niet herschreven — dat zou de append-only-belofte breken — maar migratie
  `0050` heeft hun tijdstippen per blok van 500 posities verzegeld in één
  gebeurtenis `audit.chain_upgraded`. Een regel van versie 1 ná versie 2 is
  een breuk.
- **Een extern ankerpunt.** De worker controleert de keten elk uur en legt het
  hoofd (positie en hash) vast in een bestand op een mount die alleen hij ziet.
  Een korter hoofd of een andere hash op een eerder vastgelegde positie is
  tail-truncatie of herschrijving, en wordt gemeld via de webhook, de logs,
  de workerlogs en een rode balk in beheer (niet op het openbare `/healthz`).
- **Een eigen databaserol** voor web en worker, zonder superuser of
  eigendom: op de audittabel alleen lezen en toevoegen. De triggers zijn met die
  rol niet uit te schakelen, en snoeien kan alleen via de databasefunctie met
  haar ondergrens van een jaar. Een DELETE die geen prefix is, wordt ook voor
  de eigenaar geweigerd.

**Restrisico's.** Een hashketen zonder geheime sleutel bewijst volgorde en
volledigheid ten opzichte van het ankerpunt, geen herkomst: wie mag toevoegen,
kan ook een verzonnen gebeurtenis toevoegen. Wie code draait in de worker, kan
zowel de keten als het ankerpunt aanpassen; alleen `AUDIT_HEAD_WEBHOOK_URL`
legt het hoofd buiten de host vast. Wie de eigenaarsrol heeft (de
migrate-, init- en back-upcontainers, of het wachtwoordbestand), kan de
triggers uitschakelen; het ankerpunt vangt dat achteraf, niet vooraf. Tussen
twee controles (standaard een uur) kan de staart onopgemerkt wijzigen tot de
volgende controle. Regels van versie 1 in een blok dat de bewaartermijn deels
heeft gesnoeid, zijn op tijdstip niet meer te controleren; `verify_audit` meldt
hoeveel.

## Restrisico's bij het klokken

Het uitlenen van een ontgrendelde telefoon en afwezigheid tussen presentierondes blijven organisatorische restrisico's. Een binnen 20 seconden doorgestuurde kiosk-QR blijft technisch mogelijk, maar wordt wel zichtbaar: zie **Beheer → Signalen** hieronder.

**Een NFC-URL is over te dragen en kent geen tijd.** Het enige versheidsanker
van een SUN-bewijs is de oplopende teller. Wie een sticker uitleest met een
NFC-app zonder de URL te openen, houdt een URL over die geldig blijft tot
iemand anders die sticker opnieuw tapt — en die URL kan op elk moment en door
elk account worden geopend; het bewijs hangt aan de sessie die hem opent. Dat
is een eigenschap van SUN en niet weg te nemen zonder een andere tagstrategie
(FB-004, audit van oktober 2026). Wat de app wel doet:

- Zodra de server een tellerstand ziet, is die verbruikt en heeft het bewijs
  twee minuten om te worden afgerond — een geopende URL is dus kort geldig. De
  tijd tussen uitlezen en openen kan de server niet zien. Wel weet hij hoe lang
  de sticker vóór deze tap stillag (`NFCTag.last_tap_at`): zo lang kan een
  URL hooguit hebben klaargelegen. Is dat langer dan `NFC_TAP_FRESH_MINUTES`
  (120), dan krijgt de registratie het aandachtspunt *NFC-tap na een lange
  stilte* en keurt zij niet automatisch goed. Op een stille sticker valt ook
  de eerste echte tap van de ochtend hieronder; dat is de prijs.
- In én uit via een sticker keurt alleen nog automatisch goed als een
  presentieronde de persoon tussendoor heeft gezien. Anders wacht de
  registratie, zonder aandachtspunt, zodat de bulkactie *bewezen* hem in één
  klik kan goedkeuren — maar er heeft dan wel een mens naar gekeken.
- Twee signalen onder **Beheer → Signalen**: een tap na een lange stilte (hoog
  als de teller tussendoor sprong, want dan is de sticker aantoonbaar uitgelezen
  zonder te openen), en meerdere accounts op opeenvolgende tellerstanden van
  één sticker binnen `RISK_NFC_RAPID_SECONDS` (10) seconden — sneller dan mensen
  na elkaar kunnen tappen.

**Restrisico.** Op een drukke sticker is het venster klein — de volgende tap
maakt een uitgelezen URL ongeldig — maar binnen dat venster is een doorgestuurde
URL niet van een echte tap te onderscheiden. Waar dat telt, zet een kiosk-QR
naast of in plaats van de sticker: die code leeft twintig seconden.

## Openbare registratie

`PUBLIC_REGISTRATION` staat standaard op `0`. De registratiepagina geeft dan 404 en het inlogscherm verwijst naar een uitnodiging. Op een installatie die vanaf internet bereikbaar is, is dat de aanbevolen stand: zonder die grendel kan iedereen ongelimiteerd wachtende accounts aanmaken die een beheerder handmatig moet opruimen. Zet hem op `1` als je bewust open aanmelding wilt, bijvoorbeeld op een afgeschermd LAN.

De algemene uitnodigingslink is de scherpere variant van datzelfde risico: die maakt accounts die **meteen actief** zijn, dus zonder de activatie door een beheerder die een zelfregistratie nog afvangt. Een verplichte bovengrens per link (1 tot en met 500) begrenst wat één gelekte link kan opleveren; de link sluit zichzelf zodra hij die haalt. Beheerrechten blijven voorbehouden aan de eenmalige uitnodiging, die per definitie maar één account activeert.

## Tegoeden

De historische waardering, financiële retentie en transactieregels zijn uitgebreid.
Zie [AUDIT_FIXES.md](archief/AUDIT_FIXES.md) voor het actuele snapshotmodel, de betekenis
van regelgeldigheid en verschilboekingen na correcties van afgesloten perioden.

Tegoeden worden **berekend, niet opgeslagen** — met één uitzondering. De regels
worden bij elke weergave losgelaten op de goedgekeurde uren van de huidige
urenperiode, zodat de tegoedenpagina, het beheerscherm en de export nooit uit
elkaar kunnen lopen. Wat níét uit de regels volgt — een handmatige correctie,
een uitkering, een bevriezing — staat in één append-only grootboek. Die drie
zijn hetzelfde ding: een ondertekend bedrag op een moment, met een reden en een
auteur. Het saldo is dan één formule: berekend + grootboek.

**Seizoen = urenperiode.** In de interface heet de urenperiode sinds 2.0
*seizoen*. Technisch verandert er niets: een seizoen is de teller
`current_hours_cycle` per account. Bij het afsluiten legt `HoursSeason` per
account naam en grenzen van het afgesloten seizoen vast, zodat vrijwilligers
het alleen-lezen terugzien (`uren/seasons.py`); voor resets van vóór 2.0
worden die gegevens afgeleid uit de registraties. De begeleide stap
*Seizoen afsluiten* gebruikt dezelfde reset als de knop onder Mensen &
toegang, inclusief het bevriezen hieronder.

**Bevriezen bij een urenreset** is de reden dat dat grootboek er moet zijn. De
motor rekent alleen over de huidige periode, dus het verhogen van
`current_hours_cycle` zou ieders openstaande tegoed laten verdampen. Vóór de
ophoging, in dezelfde transactie, legt de reset het berekende bedrag vast als
grootboekregel. Correcties en uitkeringen stonden er al in en worden niet nog
eens meegenomen, dus twee resets achter elkaar tellen niet dubbel.

**Verbruik** lost de dubbeltelling op die ontstaat zodra een speciale dag een
vaste vergoeding kent naast een uurtarief. Een regel kan de uren die hij
meetelde uit de pot halen voor de regels eronder. Twee grenzen maken dat
voorspelbaar: verbruik gebeurt alleen bij een daadwerkelijke uitkering — anders
zou wie de voorwaarde net niet haalt zowel het vaste bedrag als zijn uurtarief
mislopen — en verbruik geldt per tegoedsoort, zodat uren die voor geld zijn
opgegaan nog gewoon munten opleveren. Bij *hoogste regel wint* krijgt elke regel
een verse pot; verbruik heeft daar per definitie geen betekenis.

**Voorwaarden kijken naar de werkelijkheid.** "Minimaal vijftien uur gehaald"
blijft waar, ook als een dagvergoeding acht van die uren al heeft verbruikt.
Verbruik gaat over uitbetalen, niet over wat iemand gewerkt heeft.

**Een speciale dag is een venster**, geen kalenderdatum: een opbouwdag loopt van
donderdag 20:00 tot vrijdag 04:00. Uren tellen als overlap, met de pauze naar
rato eraf — zonder die verhouding kan de som van de dagdelen groter worden dan
de duur die meetelt. Voorwaarden over een tijdstip leggen om dezelfde reden een
absoluut moment vast en geen kloktijd: bij een venster over middernacht zou
"vóór 09:00" twee kandidaten hebben.

**Een reeks is een rij vensters.** Een herhalende speciale dag ("elke zaterdag
van 5 september t/m 28 november, 09:00–18:00") slaat de regel op en niet de
keren; `SpecialDay.windows()` rekent ze uit in de lokale tijdzone, zodat 09:00
ook na de klokwissel 09:00 blijft. `starts_at`/`ends_at` zijn bij een reeks het
begin van de eerste en het einde van de laatste keer, zodat sortering, status
en dashboard ongewijzigd werken. De motor kent per dag een lijst vensters;
een losse dag heeft er één en rekent precies als vroeger. Een urenvoorwaarde
op een reeks kijkt naar de beste keer, niet naar het totaal. Een regel met de
reeks als urenbereik, of een vast bedrag met een voorwaarde over een reeks,
rekent per keer en telt de keren op; het plafond geldt daarna voor het
totaal. Een bedrag per uur of per dag over alle uren rekent één keer, anders
zou dezelfde pot per keer opnieuw worden uitbetaald.

**Per gewerkte dag** knipt de beschikbare uren uit de pot op lokale
middernacht (`timeutils.local_day_pieces`). Omdat de pot cumulatief op hele
minuten rekent, tellen de stukken van een dienst over middernacht precies op
tot het geheel. Verbruik haalt alleen de uren van de dagen die meetelden uit de
pot. Voor de financiële retentie komen er alleen middernachten bij als grens,
nooit begin- of eindtijden van een registratie.

**Het jaarmaximum** begrenst op twee plekken. De motor kapt de verdiensten van
een periode af op het maximum, zodat de uitleg het zegt en het saldo niet
meer belooft dan mag. De uitbetaalronde betaalt per persoon nooit meer dan het
maximum min wat er in het kalenderjaar van de uitvoerdatum al is uitbetaald
(teruggedraaide rondes tellen niet). Het jaar van de uitvoerdatum, omdat het
geld dan bij de ontvanger binnenkomt.

**Uitreiken blijft binnen het saldo**, gecontroleerd in
`payouts.record_handout` onder de domeinlock en niet alleen in het formulier:
tussen tonen en opslaan kan een goedkeuring of een tweede beheerder het saldo
veranderen. Geld kan niet worden uitgereikt; dat loopt altijd via een ronde,
anders zijn het jaarmaximum en de rekeningcontrole te omzeilen.

**Placeholders** worden opgebouwd uit dezelfde bouwstenen als hun
opmaak-tolerante variant, zodat een placeholder waarvan per ongeluk een deel is
opgemaakt nog steeds herkend wordt. Elke ingevulde waarde gaat door `escape()`
voordat hij in de al gesaneerde HTML belandt; `%NAAM` zet immers door de
gebruiker ingevulde tekst midden in de pagina. Een onbekende placeholder blijft
letterlijk staan: een lege plek waar een beheerder een getal verwacht valt
niemand op.

## Uitbetalen

**De naam bij een rekeningnummer is offline niet te verifiëren**, en dus vraagt
de app dat ook van niemand. Alleen een dienst als de IBAN-Naam Check weet het
zeker, en die bestaat bovendien alleen voor Nederlandse rekeningen. Een
beheerder die op *goedkeuren* drukt bevestigt iets wat hij niet kan vaststellen:
dat is schijnzekerheid, en het verplaatst een verantwoordelijkheid naar iemand
die er niets aan kan doen.

Daarom ligt de verantwoordelijkheid bij degene die het opgeeft. Zelf opgegeven
gegevens zijn meteen bruikbaar. Wat de app wél doet is structureel controleren
wat structureel te controleren is — mod-97 en de landlengte — en één ding aan
een mens voorleggen dat een mens kan beoordelen: **een tenaamstelling die
afwijkt van de accountnaam.** Dat is geen controle van het nummer maar een
besluit over de vraag of er geld naar een ander dan de vrijwilliger gaat.

Vult een beheerder de gegevens namens iemand in — nodig voor wie niet kan
inloggen — dan verschuift de verantwoordelijkheid wél, en dat blijft zichtbaar
in de status en in het auditlog.

Komt er ooit een geautomatiseerde controle bij, dan hoort die in
`uren/payouts.py` naast `names_look_alike`; het model heeft er geen veld voor
nodig, want `PayoutAccount.check_status` legt de uitkomst al vast.

**De IBAN-controle zit in de repo** (`uren/iban.py`): normaliseren, de lengte
per land en mod-97 volgens ISO 13616. Dertig regels rekenwerk wegen niet op
tegen een pakket met een lockfile, een advisorycontrole en onderhoud. Buiten de
SEPA-zone wordt een nummer wél opgeslagen maar niet in een batch gezet: zo'n
overboeking vraagt een BIC, een adres en een kostenverdeling die het bestand
niet kent.

**Een uitbetaalronde kent geen conceptstatus.** Het overzicht vóór het
aanmaken ís het concept; zodra een ronde bestaat zijn de bedragen van het saldo
af. Een half afgemaakte ronde die wel in de app staat maar niet bij de bank is
precies hoe er twee keer betaald wordt. Regels, grootboekboekingen en de ronde
zelf ontstaan daarom in één transactie.

**Terugdraaien verwijdert niets, maar maakt het bestand onbruikbaar.** De bank
kan een bestand weigeren; de bedragen komen dan als tegenboeking terug en gaan
mee in de volgende ronde. Tot de audit van oktober 2026 bleef het oude pain.001
daarna gewoon ophaalbaar "als bewijs", maar bewijs vraagt niet om een
indienbaar bestand: zo stonden er twee uitvoerbare opdrachten voor hetzelfde
geld. Een teruggedraaide ronde levert daarom server-side geen pain.001 meer op
(de poging komt in het auditlog) en alleen nog een CSV-overzicht met de laatste
cijfers van elk rekeningnummer.

Het eerste ophalen wordt op de ronde vastgelegd, onder dezelfde
rijvergrendeling als het terugdraaien, zodat de twee elkaar niet kunnen
passeren. Is het bestand eenmaal opgehaald, dan kan het bij de bank liggen;
terugdraaien vraagt dan de expliciete bevestiging dat de bank het heeft
geweigerd. Die bevestiging staat op de ronde en in het auditlog. Wat de app
niet kan voorkomen is dat iemand een eerder opgehaald bestand alsnog indient;
de waarschuwing op de ronde zegt dat met zoveel woorden.

**Het bankbestand staat nooit op schijf.** Het bevat de rekeningnummers van
alle vrijwilligers tegelijk en wordt bij elke download opnieuw opgebouwd uit de
vastgelegde regels — die als momentopname zijn bewaard, zodat een latere
bankwissel de geschiedenis niet herschrijft.

## Pasjes

Het actuele personalisatieprofiel en de officiële NXP-protocolverwijzingen staan
in [AUDIT_FIXES.md](archief/AUDIT_FIXES.md). ASCII-counterweergave is MSB-first; de
binaire invoer voor cryptografie is LSB-first. Counterhergebruik wordt per
niet-wrappende sleutelgeneratie gecontroleerd.

**Het pasje draait het vertrouwensmodel om.** Bij een sticker of QR bewijst het
klokpunt de plek en de ingelogde sessie de persoon. Bij een pasje bewijst het
leesstation de plek en de kaart de persoon. Daarmee is een pasje een
toonbewijs: wie het in handen heeft, klokt als die persoon. Dat is de prijs
voor vrijwilligers die zonder smartphone anders geen enkele klokroute hebben,
en hij is bewust betaald.

**De presentieronde is het tegenwicht**, niet het pasje zelf. Een controleur
telt mensen, geen kaarten. `record_observation` zet een al goedgekeurde
registratie terug op *te beoordelen* zodra iemand niet wordt aangetroffen; bij
pasjes is dat het dragende controlemiddel en niet langer een extraatje.

**Automatisch goedkeuren volgt de bestaande regel.** Die luidt: automatisch
goedkeuren mag alleen als beide tijdstippen van een apparaat op locatie komen
en niemand ze heeft kunnen typen. Een pasje in én uit op een leesstation
voldoet daaraan, dus `CLEAN_APPROVAL_SOURCES` krijgt er een bron bij en verder
verandert er niets aan de beoordelingslogica.

**Eén controle die de stickers niet kennen:** het account achter het pasje moet
nog actief zijn en nog vrijwilliger. Een sticker weet niet wie hem aanraakt en
laat die vraag aan de sessie; een pasje ís de identiteit, dus die vraag hoort
bij de tap gesteld te worden.

**Alle weigeringen geven dezelfde tekst.** Wie een gevonden pasje probeert,
hoort niet te leren of het onbekend is, ingetrokken, al gebruikt of alleen
verkeerd ondertekend. Het auditlog kent het verschil wél, met een eigen actie
per geval. Om dezelfde reden is de landingspagina achter de SUN-URL — die je
ziet als je een pasje tegen een telefoon houdt — geen orakel.

**Het bewijs hangt aan het leesstation**, niet aan een browsersessie.
`kiosk_binding` gebruikt dezelfde hashvorm als `session_binding`, zodat een
pasjesbewijs nooit per ongeluk op een browsersessie kan matchen.

**Het rooster bepaalt de werkplek.** Eén leesstation bij de ingang weet niet
waar iemand gaat werken. Zou elke pasjesregistratie de ingang als werkplek
krijgen, dan ziet een presentieronde bij de bar die mensen niet staan —
`_round_remaining_entries` zoekt immers op `start_location`. De werkplek komt
daarom uit de lopende dienst; is er maar één actieve werkplek dan valt er niets
te kiezen; alleen anders vraagt het scherm één tik.

Voor de kiosk-QR geldt sinds 1.12.0 dezelfde regel (W-FB-03): DESIGN raadt de
QR juist aan waar het NFC-risico zwaar weegt, en dat scherm staat vaak bij de
ingang. Bij inklokken geeft een lopende of binnen
`BADGE_SHIFT_LOOKAHEAD_MINUTES` beginnende dienst de werkplek; zonder dienst
blijft het de plek van het scherm (een keuzescherm zoals bij pasjes is niet
nodig: de vrijwilliger staat dan gewoon waar hij scant). Het bevestigscherm
toont de roosterwerkplek, en het bewijs zelf houdt de plek van de scan.

Sinds december 2026 plant de app geen diensten meer (alleen bouwdagen met wie
komt en wie mee-eet). Deze regels blijven staan voor diensten die al
bestonden; zonder dienst geldt de enige werkplek, de keuze of de plek van het
scherm.

Het uitklokken landt wél op het leesstation, want dáár staat de persoon op dat
moment. Begin- en eindlocatie zeggen dus verschillende dingen, en dat is de
bedoeling: de eerste is waar iemand werkte, de tweede waar hij afmeldde.

**Eén instel-URL voor stickers en pasjes.** De beheerapp krijgt een token en
een SDM-URL en schrijft wat hem gegeven wordt. Zou een pasje een eigen eindpunt
krijgen, dan vroeg dat een nieuwe APK, een handtekeningcontrole en een
App Links-uitrol voor precies dezelfde handeling. Het token wijst daarom naar
een sticker óf een pasje, en de uid-controle kijkt in beide tabellen: een
fysieke chip kan maar één ding zijn.

**Een koeltijd op de tap.** Een NFC-lezer vuurt bij één kaart vaak twee keer.
Zonder grens klokt de tweede puls meteen weer uit en staat iemand een dienst
lang op nul minuten.

**Eén nieuw risicosignaal, niet twee.** Een pasje dat binnen enkele minuten op
twee werkplekken klokt is de handtekening van een doorgegeven kaart. Het
oorspronkelijk bedachte tweede signaal — een pasje dat klokt terwijl de
eigenaar zelf inlogt — is niet gebouwd: de grendel van één open registratie per
vrijwilliger maakt dat geval structureel onmogelijk. Wie zijn pasje uitleent
kan zélf niet meer inklokken en meldt dat. Een signaal daarvoor zou ruis zijn.

**Web NFC is een grens van het platform.** Lezen kan alleen in Chrome op
Android. Waar het ontbreekt valt het scherm niet stil: de QR-kant werkt door en
het leesstation zegt dat het geen pasjes leest. De uitnodiging om een pasje aan
te bieden blijft dan verborgen — die tonen zou mensen uitnodigen voor iets wat
niet gebeurt.

## Een rekeningnummer verplicht stellen

**Uren zijn onaantastbaar.** De verplichting blokkeert nooit klokken of het
indienen van uren. Iemand die bij de poort staat mag niet stuklopen op een
administratieve eis, en een verloren registratie is niet meer terug te halen.
Wat er wél op wacht is de tegoedenpagina en de eigen download — precies de
dingen waar een rekeningnummer voor nodig is.

**Beheerders worden nooit weggeleid.** Een beheerder die zelf ook vrijwilliger
is zou anders van Beheer → Platform worden weggestuurd, en dat is de pagina
waar de schakelaar staat. Wie hem omzet moet hem ook weer uit kunnen zetten.

**De ontsnapping bestond al.** Wie geen geld aanneemt of geen rekening heeft,
krijgt het vinkje *verdient geen tegoeden*; dat sluit de verplichting
automatisch uit. Er is dus geen tweede uitzonderingsmechanisme bijgekomen.

**Een pasje-account kan niet voldoen.** Dat account heeft geen bruikbaar
wachtwoord en kan dus nooit zelf iets invullen. Zonder een beheerdersroute zou
de verplichting voor die groep onvervulbaar zijn — vandaar dat een beheerder de
gegevens namens hen vastlegt. Zijn bevestiging telt daar als de controle, want
er is niemand anders die kan bevestigen. Dat het door beheer is ingevuld blijft
zichtbaar: niemand heeft deze gegevens zelf opgegeven.
