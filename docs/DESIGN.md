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
