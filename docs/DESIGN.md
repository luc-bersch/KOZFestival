# Ontwerp en keuzes

Hoe FeestBouwers fraudebestendigheid bereikt en waarom die keuzes zo zijn.

## Belangrijkste beveiligingseigenschappen

- NFC: alleen NTAG 424 DNA; AES-CMAC, UID en oplopende 24-bits teller worden server-side gecontroleerd. De tagsleutel staat versleuteld met een apart Docker-secret.
- QR: iedere apparaatgekoppelde kiosk ontvangt per servervenster van 20 seconden een ondertekende code. Alleen het scanverzoek moet vóór de deadline aankomen. Een geaccepteerde scan krijgt vervolgens 120 seconden om in dezelfde browsersessie te worden afgerond; het centrale passkeybeleid bepaalt of daarbij een passkey nodig is.
- Sessie: NFC- en QR-bewijzen zijn gekoppeld aan een stabiel, willekeurig sessiegeheim. Een login die de Django-sessie-ID roteert verbreekt die binding niet.
- Klokken: database-locks, een gedeeltelijke unieke index en idempotentiesleutels voorkomen dubbele of gelijktijdige klokacties.
- Handmatig klokken: een vrijwilliger kan zonder klokpunt in- of uitklokken. Zodra één van beide momenten handmatig is vastgelegd, blijft de volledige registratie herkenbaar en moet zij worden beoordeeld; QR/NFC en handmatig mogen worden gecombineerd. Hetzelfde geldt wanneer een reeds geklokte registratie achteraf wordt bijgesteld: die krijgt het aandachtspunt **tijden achteraf zelf aangepast** en valt daarmee buiten elke bulkgoedkeuring.
- Passkeys: WebAuthn vereist user verification. Nieuwe passkeys vragen een recente bestaande passkey; beheerders kunnen credentials intrekken. Het platformbeleid is standaard verplicht, kan uitsluitend voor de eigen uren van aangewezen vrijwilligers worden versoepeld en heeft een expliciete, gelogde noodstand.
- Controle: ‘niet aangetroffen’ markeert risico zonder automatisch uitklokken. Expliciet uitklokken door een controleur gaat altijd naar beoordeling.
- Signalering: patronen in de al vastgelegde gegevens worden zichtbaar gemaakt onder **Beheer → Signalen**, waaronder meerdere accounts op hetzelfde kiosktijdvenster. Een signaal verandert nooit zelf een registratie.
- Audit: applicatiegebeurtenissen vormen een SHA-256-keten. PostgreSQL-triggers blokkeren wijzigingen en ongecontroleerde verwijderingen van auditregels, waarnemingen en revisies. Alleen de bewaartermijnopruiming mag in één afgeschermde transactie oude ketenprefixen verwijderen en verankert daarbij de laatste verwijderde hash. De volgorde van de keten is de kolom `sequence`, uniek afgedwongen door de database en toegekend onder een advisory lock; `occurred_at` is daarvoor ongeschikt omdat twee gebeurtenissen dezelfde microseconde kunnen delen. Om diezelfde reden snoeit de bewaartermijn op ketenpositie en niet op tijd: alleen zo blijft het verwijderde deel gegarandeerd een prefix.

Het uitlenen van een ontgrendelde telefoon en afwezigheid tussen presentierondes blijven organisatorische restrisico's. Een binnen 20 seconden doorgestuurde kiosk-QR blijft technisch mogelijk, maar wordt wel zichtbaar: zie **Beheer → Signalen** hieronder.

## Openbare registratie

`PUBLIC_REGISTRATION` staat standaard op `0`. De registratiepagina geeft dan 404 en het inlogscherm verwijst naar een uitnodiging. Op een installatie die vanaf internet bereikbaar is, is dat de aanbevolen stand: zonder die grendel kan iedereen ongelimiteerd wachtende accounts aanmaken die een beheerder handmatig moet opruimen. Zet hem op `1` als je bewust open aanmelding wilt, bijvoorbeeld op een afgeschermd LAN.

De algemene uitnodigingslink is de scherpere variant van datzelfde risico: die maakt accounts die **meteen actief** zijn, dus zonder de activatie door een beheerder die een zelfregistratie nog afvangt. Een verplichte bovengrens per link (1 tot en met 500) begrenst wat één gelekte link kan opleveren; de link sluit zichzelf zodra hij die haalt. Beheerrechten blijven voorbehouden aan de eenmalige uitnodiging, die per definitie maar één account activeert.

## Tegoeden

Tegoeden worden **berekend, niet opgeslagen** — met één uitzondering. De regels
worden bij elke weergave losgelaten op de goedgekeurde uren van de huidige
urenperiode, zodat de tegoedenpagina, het beheerscherm en de export nooit uit
elkaar kunnen lopen. Wat níét uit de regels volgt — een handmatige correctie,
een uitkering, een bevriezing — staat in één append-only grootboek. Die drie
zijn hetzelfde ding: een ondertekend bedrag op een moment, met een reden en een
auteur. Het saldo is dan één formule: berekend + grootboek.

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

**Placeholders** worden opgebouwd uit dezelfde bouwstenen als hun
opmaak-tolerante variant, zodat een placeholder waarvan per ongeluk een deel is
opgemaakt nog steeds herkend wordt. Elke ingevulde waarde gaat door `escape()`
voordat hij in de al gesaneerde HTML belandt; `%NAAM` zet immers door de
gebruiker ingevulde tekst midden in de pagina. Een onbekende placeholder blijft
letterlijk staan: een lege plek waar een beheerder een getal verwacht valt
niemand op.

## Uitbetalen

**De naam bij een rekeningnummer is offline niet te verifiëren.** Alleen een
dienst als de IBAN-Naam Check weet het zeker, en die bestaat bovendien alleen
voor Nederlandse rekeningen. Daarom drie lagen: de vrijwilliger geeft zelf op
en bevestigt expliciet, een genormaliseerde vergelijking met de accountnaam
levert een signaal op, en een beheerder tekent er uiteindelijk voor. Komt er
ooit een geautomatiseerde controle bij, dan hoort die in `uren/payouts.py`
naast `names_look_alike`; het model heeft er geen veld voor nodig, want
`PayoutAccount.check_status` legt de uitkomst al vast.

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

**Terugdraaien verwijdert niets.** De bank kan een bestand weigeren; de
bedragen komen dan als tegenboeking terug en het bestand blijft ophaalbaar als
bewijs van wat er is aangeboden.

**Het bankbestand staat nooit op schijf.** Het bevat de rekeningnummers van
alle vrijwilligers tegelijk en wordt bij elke download opnieuw opgebouwd uit de
vastgelegde regels — die als momentopname zijn bewaard, zodat een latere
bankwissel de geschiedenis niet herschrijft.
