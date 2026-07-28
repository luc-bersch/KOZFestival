# FeestBouwers

Nederlandstalige Django 5.2-PWA voor fraudebestendige vrijwilligersuren met NTAG 424 DNA SUN/SDM, roterende kiosk-QR's, WebAuthn-passkeys, een rooster, presentierondes, goedkeuringsflows, risicosignalering, meldingen, exports en een hash-gekoppeld auditlog.

De responsive interface volgt automatisch de lichte of donkere
systeeminstelling van de browser via `prefers-color-scheme`. Er is bewust geen
aparte schakelaar in de app; de kioskweergave behoudt altijd haar contrastrijke
donkerblauwe scanmodus.

Voor de weergave op een telefoon gelden drie afspraken, alle drie afgedekt door
de Playwright-suite:

- geen enkele pagina scrollt zijwaarts, ook niet wanneer een popover openstaat;
- ieder bedienbaar element haalt minimaal 44×44 CSS-pixels;
- een formulierpaneel sluit af met een knop over de volle panelbreedte
  (`.form-panel > .button.primary`). Knoppen die genest in een groep staan,
  zoals *Filteren* en *Wissen*, houden hun eigen breedte.

Het beheeroverzicht heeft meer tabbladen dan er op een telefoon passen. De strip
scrollt daarom horizontaal en zet bij het laden de actieve tab in beeld; op
desktop past alles en scrollt er niets.

## Belangrijkste beveiligingseigenschappen

- NFC: alleen NTAG 424 DNA; AES-CMAC, UID en oplopende 24-bits teller worden server-side gecontroleerd. De tagsleutel staat versleuteld met een apart Docker-secret.
- QR: iedere apparaatgekoppelde kiosk ontvangt per servervenster van 20 seconden een ondertekende code. Alleen het scanverzoek moet vóór de deadline aankomen. Een geaccepteerde scan krijgt vervolgens 120 seconden om in dezelfde browsersessie te worden afgerond; het centrale passkeybeleid bepaalt of daarbij een passkey nodig is.
- Sessie: NFC- en QR-bewijzen zijn gekoppeld aan een stabiel, willekeurig sessiegeheim. Een login die de Django-sessie-ID roteert verbreekt die binding niet.
- Klokken: database-locks, een gedeeltelijke unieke index en idempotentiesleutels voorkomen dubbele of gelijktijdige klokacties.
- Handmatig klokken: een vrijwilliger kan zonder klokpunt in- of uitklokken. Zodra één van beide momenten handmatig is vastgelegd, blijft de volledige registratie herkenbaar en moet zij worden beoordeeld; QR/NFC en handmatig mogen worden gecombineerd. Hetzelfde geldt wanneer een reeds geklokte registratie achteraf wordt bijgesteld: die krijgt het aandachtspunt **tijden achteraf zelf aangepast** en valt daarmee buiten elke bulkgoedkeuring.
- Passkeys: WebAuthn vereist user verification. Nieuwe passkeys vragen een recente bestaande passkey; beheerders kunnen credentials intrekken. Het platformbeleid is standaard verplicht, kan uitsluitend voor de eigen uren van aangewezen vrijwilligers worden versoepeld en heeft een expliciete, gelogde noodstand.
- Controle: ‘niet aangetroffen’ markeert risico zonder automatisch uitklokken. Expliciet uitklokken door een controleur gaat altijd naar beoordeling.
- Signalering: patronen in de al vastgelegde gegevens worden zichtbaar gemaakt onder **Beheer → Signalen**, waaronder meerdere accounts op hetzelfde kiosktijdvenster. Een signaal verandert nooit zelf een registratie.
- Audit: applicatiegebeurtenissen vormen een SHA-256-keten. PostgreSQL-triggers blokkeren wijzigingen en ongecontroleerde verwijderingen van auditregels, waarnemingen en revisies. Alleen de bewaartermijnopruiming mag in één afgeschermde transactie oude ketenprefixen verwijderen en verankert daarbij de laatste verwijderde hash.

Het uitlenen van een ontgrendelde telefoon en afwezigheid tussen presentierondes blijven organisatorische restrisico's. Een binnen 20 seconden doorgestuurde kiosk-QR blijft technisch mogelijk, maar wordt wel zichtbaar: zie **Beheer → Signalen** hieronder.

## Openbare registratie

`PUBLIC_REGISTRATION` staat standaard op `0`. De registratiepagina geeft dan 404 en het inlogscherm verwijst naar een uitnodiging. Op een installatie die vanaf internet bereikbaar is, is dat de aanbevolen stand: zonder die grendel kan iedereen ongelimiteerd wachtende accounts aanmaken die een beheerder handmatig moet opruimen. Zet hem op `1` als je bewust open aanmelding wilt, bijvoorbeeld op een afgeschermd LAN.

## Lokaal ontwikkelen

Python 3.13 wordt ondersteund.

```bash
python -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver
```

`createsuperuser` maakt direct een actief account met beheerrechten aan en hoeft
alleen bij de eerste inrichting te worden uitgevoerd.

WebAuthn werkt alleen op `localhost` of HTTPS. De lokale defaults gebruiken `rp_id=localhost` en `origin=http://localhost:8000`.

### De poort vóór een push

`.github/workflows/quality.yml` draait nergens: deze repo heeft geen remote.
`scripts/gate.sh` draait de snelle helft daarvan lokaal in Docker — ruff,
`manage.py check` en `check --deploy`, de migratiecontrole, en de pytest-suite
tegen een wegwerp-Postgres. Eenmalig aanhaken:

```bash
bash scripts/install-hooks.sh   # zet de pre-push hook
bash scripts/gate.sh            # of handmatig draaien
```

De Playwright- en Android-jobs zitten er bewust niet in: die duren minuten en
horen bij een bewuste release, niet bij elke push. Overslaan kan met
`git push --no-verify`.


## Bediening

Alle vier de projecten op deze host delen dezelfde commando's. `make help` geeft
het overzicht.

| Commando | Doet |
|---|---|
| `make up` | back-up, bouwen, starten en verifiëren via `scripts/deploy.sh` |
| `make down` | stack stoppen |
| `make ps` / `make logs` | status en logs |
| `make gate` | de poort die vóór een push moet slagen |
| `make hooks` | de pre-push hook installeren (eenmalig per kloon) |
| `make backup` | nu een back-up maken |
| `make restore` | toont het herstelcommando met de juiste argumenten |
| `make swag` | proxy-conf naar SWAG kopiëren en herladen |
| `make deploy` | hetzelfde als `make up` |

### Hoe SWAG deze site serveert

De proxy-conf in [`deploy/swag/`](deploy/swag/) is **leidend**. Het label
`swag=disable` in `compose.yaml` staat er bewust: met `swag=enable` zou
swag-auto-proxy een eigen conf genereren in `/etc/nginx/http.d/`, en nginx laadt
die **vóór** `/config/nginx/proxy-confs/`. Bij een dubbele `server_name` wint de
eerste, dus de handgeschreven conf zou stil genegeerd worden — nginx meldt dan
alleen `conflicting server name ... ignored`.

De overige `swag_*`-labels blijven staan omdat ze documenteren waar de app hangt,
maar ze doen niets meer.

Installeren of bijwerken na een wijziging:

```bash
make swag     # kopieert de conf + het TLS-profiel, draait nginx -t, herlaadt
```

Dat draait eerst `nginx -t` en herlaadt pas als die slaagt, zodat een fout in de
conf de proxy nooit onderuithaalt. **Let op:** dit schrijft buiten deze repo
(standaard `/data/AppData/SWAG`, aan te passen met `SWAG_DIR`).

Wat de conf toevoegt bovenop een kale proxy:

- een **404 op `/healthz`**, zodat de status van de achtergrondworker niet vanaf internet te bevragen is;
- **IP-rate-limits** op nginx-niveau, strenger op de inlog- en registratiepaden;
- een uitzondering voor **`/.well-known/assetlinks.json`**, dat Android zonder redirect en zonder security-headers moet kunnen ophalen om de App Link van de NFC-app te verifiëren.

Er is een **eigen TLS-profiel** (`feestbouwers.ssl.conf`) in plaats van SWAGs algemene
`ssl.conf`. Dat moet: het algemene profiel voegt `Referrer-Policy`,
`X-Frame-Options` en `X-Content-Type-Options` toe terwijl de applicatie die
óók stuurt. De browser krijgt ze dan dubbel en gebruikt de laatste — die van
SWAG. Het eigen profiel houdt bovendien `X-Frame-Options` op `DENY`, strenger dan
SWAGs algemene `SAMEORIGIN`.

## Productiestart met Docker

```bash
cp .env.example .env
# pas tijdzone, hostnaam, bind-mountpaden, RP en SMTP aan
# maak de bind-mountmappen en bestanden zoals beschreven in deploy/secrets/README.md
docker compose build
docker compose up -d
```

De `web`-service draait bij elke start eerst `migrate` en daarna
`ensure_initial_admin`. De bootstrap maakt de beheerder alleen aan wanneer er
nog geen enkel actief adminaccount bestaat; de waarden komen uit
`INITIAL_ADMIN_*` in `.env` en het wachtwoord uit
`secrets/initial_admin_password`. Zodra er één actieve beheerder is, slaat de
bootstrap zichzelf voorgoed over. Omdat de laatste actieve beheerder niet kan
worden verwijderd, geblokkeerd of gedegradeerd, is "geen actieve beheerder"
alleen bereikbaar bij een verse installatie: een bewust verwijderd account
wordt dus nooit opnieuw aangemaakt, ook al draait de bootstrap bij elke
herstart.

Een aparte, expliciete bootstrap blijft mogelijk en gebruikt precies dezelfde
idempotente controle:

```bash
docker compose --profile bootstrap run --rm init
```

Let op: als `INITIAL_ADMIN_USERNAME` is ingesteld maar het wachtwoordsecret
ontbreekt of te kort is, stopt `ensure_initial_admin` met een fout en start
`web` bij een verse installatie niet. Zorg dat `secrets/initial_admin_password`
klopt vóór de eerste `docker compose up -d`. Zonder `INITIAL_ADMIN_USERNAME`
wordt de bootstrap overgeslagen en maak je de beheerder handmatig aan.

Handmatig blijft ook mogelijk:

```bash
docker compose exec web python manage.py createsuperuser
```

`createsuperuser` hoeft maar één keer te worden uitgevoerd en maakt direct een actief account met de applicatierol admin. De services zijn:

- `web`: migraties, Gunicorn op poort 8000 binnen het netwerk (geen publicatie naar de host) en een protocolonafhankelijke healthcheck;
- `worker`: automatische afsluiting na standaard 16 uur en periodieke uitvoering van de ingestelde privacybewaartermijnen;
- `backup`: geïsoleerde dagelijkse AES-256-GCM-back-up naar een host-bind-mount;
- `db`: PostgreSQL 17 met een configureerbare host-bind-mount en `pg_isready`-healthcheck.

Alle mutabele gegevens en private configuratie staan in bind mounts:

- `POSTGRES_DATA_PATH` → PostgreSQL-data;
- `SECRETS_PATH` → losse database-, Django-, NFC- en bootstrapsecrets; iedere
  service krijgt uitsluitend de bestanden die zij nodig heeft;
- `PRIVATE_DATA_PATH` → de afgeschermde gesigneerde APK;
- `TLS_CERTS_PATH` → rechtstreeks door Gunicorn gebruikte TLS-certificaten.
- `BACKUP_DATA_PATH` → versleutelde databaseback-ups en checksums;
- `BACKUP_REMOTE_PATH` → gecontroleerde tweede kopie op een ander opslagapparaat.

Er worden geen named Docker-volumes gebruikt; alle data staat in bind mounts.

### Hoe de app bereikbaar wordt

De app **publiceert geen hostpoort**. De `web`-service hangt aan het gedeelde
Docker-netwerk `data_default`, waar ook SWAG staat, en meldt zich daar aan met
labels in `compose.yaml`:

SWAG termineert HTTPS en spreekt de container aan op hostnaam
`feestbouwers:8000`. Welke site naar welke container gaat, staat in de proxy-conf
in [`deploy/swag/`](deploy/swag/) — zie *Hoe SWAG deze site serveert* hierboven.
Dezelfde opzet als Stemspel en LiveTrack op deze host.

**`db`, `worker`, `backup` en `init` zitten níét op `data_default`.** Zij
draaien op een eigen, niet-gedeeld netwerk. Zou de hele stack aan `data_default`
hangen, dan was PostgreSQL bereikbaar voor elke willekeurige buurcontainer op
die bridge — en daar draaien tientallen andere diensten.

Voor diagnose is er geen hostpoort meer om te curlen; gebruik:

```bash
docker compose exec web python manage.py healthcheck --target web
docker compose logs -f web
```

### Capaciteit en passkeys

`WEB_BIND_IP` en `WEB_PORT` worden niet meer gebruikt: er wordt niets naar de
host gepubliceerd. Intern luistert Gunicorn altijd op poort 8000.
`WEB_WORKERS` en `WEB_THREADS` bepalen hoeveel verzoeken gelijktijdig kunnen
worden verwerkt. De standaard `3 × 2` is geschikt voor een kleine installatie;
controleer CPU-, geheugen- en databasegebruik met een representatieve piektest
voordat je deze waarden verhoogt.

De meegeleverde `scripts/load_test_clocking.py` maakt uitsluitend testdata aan
wanneer de databasenaam eindigt op `_loadtest`. Gebruik nooit de
productiedatabase voor een belastingtest.

Passkeys vereisen een veilige HTTPS-origin en een domeinnaam als RP-ID. Achter
SWAG is dat vanzelf in orde: SWAG levert het certificaat voor
`feestbouwers.<domein>` en de app ziet via `X-Forwarded-Proto` dat het verzoek
over HTTPS binnenkwam. De bijbehorende `.env`:

```dotenv
WEB_TLS_ENABLED=0
TRUST_PROXY_HEADERS=1
TRUSTED_PROXY_IPS=172.10.1.10
TIME_ZONE=Europe/Amsterdam
ALLOWED_HOSTS=feestbouwers.steeghs.cc
CSRF_TRUSTED_ORIGINS=https://feestbouwers.steeghs.cc
PASSKEY_RP_ID=feestbouwers.steeghs.cc
PASSKEY_ORIGIN=https://feestbouwers.steeghs.cc
```

`TRUSTED_PROXY_IPS` is het adres van SWAG op `data_default` (172.10.1.10), niet
de gateway van de eigen bridge: sinds de app op dat gedeelde netwerk zit komt het
verkeer rechtstreeks van SWAG en niet meer via een NAT-hop. Staat hier een
verkeerd adres, dan telt Django het proxy-IP als client-IP en valt iedereen in
dezelfde rate-limit-bucket.

**Zonder SWAG** kan Gunicorn nog steeds zelf TLS doen: zet `WEB_TLS_ENABLED=1`,
leg certificaat en sleutel in `certs/tls.crt` en `certs/tls.key`, zet
`TRUST_PROXY_HEADERS=0`, en voeg in `compose.yaml` weer een `ports:`-regel toe.
Dat pad blijft ondersteund maar is niet de standaard.

### Optionele handgeschreven SWAG-conf

De labels zijn genoeg om de site te serveren. Wil je er nginx-rate-limits en een
afgeschermde healthcheck bovenop, gebruik dan het voorbeeld
[`deploy/swag/feestbouwers.subdomain.conf.example`](deploy/swag/feestbouwers.subdomain.conf.example).
Het spreekt de container op hostnaam `feestbouwers:8000` aan — geen LAN-IP meer.
Kopieer het naar de `nginx/proxy-confs`-map van SWAG zonder de extensie
`.example`. Handiger is `make swag`, dat de conf én het TLS-profiel plaatst,
`nginx -t` draait en pas daarna herlaadt. Kopieer ook
`deploy/swag/feestbouwers.ssl.conf` naar `/config/nginx/feestbouwers.ssl.conf`;
dit per-siteprofiel voorkomt dubbele headers en houdt framing op `DENY`.

Het voorbeeld bevat ruime IP-limieten voor een team op één gedeeld wifi-adres,
en een bodylimiet van 1 MB. De upstreamtimeouts komen uit SWAGs
`proxy.conf`. Controleer na kopiëren altijd
eerst `nginx -t` en herlaad pas daarna SWAG. De fijnmazige limieten per account,
passkeysessie en kiosk blijven in de applicatie actief.

`SECURE_SSL_REDIRECT=1` en `SECURE_COOKIES=1` kunnen ingeschakeld blijven. De
healthcheck ontsnapt aan de HTTPS-redirect via `SECURE_REDIRECT_EXEMPT`, anders
zou de container zichzelf een 301 sturen en nooit de echte database- en
workercontrole bereiken.

Met `TRUST_PROXY_HEADERS=1` vertrouwt Django het door SWAG ingestelde
`X-Forwarded-Proto`, maar uitsluitend wanneer het verzoek afkomstig is van een
adres uit `TRUSTED_PROXY_IPS`. Neem daar precies het adres van SWAG op en geen
breder bereik; klopt het niet, dan is dat te zien doordat het accesslog voor elk
verzoek hetzelfde bron-IP toont.

Een passkeybevestiging voor beheer- en controleacties blijft standaard 15 minuten
geldig. Pas dit venster zo nodig aan met `PASSKEY_RECENT_SECONDS` (in seconden);
iedere wijziging binnen hetzelfde venster vereist geen nieuwe bevestiging.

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

De vrijwilliger ziet op zijn dashboard de lopende of eerstvolgende dienst, met
een waarschuwing wanneer de dienst loopt maar er nog niet is ingeklokt.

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
| Doorgestuurde QR | hoog | `RISK_SHARED_QR_ACCOUNTS` (3) of meer accounts op hetzelfde kioskvenster van 20 seconden |
| Dagtotaal | hoog | meer dan `RISK_MAX_DAILY_HOURS` (16) uur op één kalenderdag |
| Identieke duur | aandacht | `RISK_IDENTICAL_DURATION_COUNT` (4) keer exact dezelfde duur bij zelf ingevoerde uren |
| Dienst zonder registratie | aandacht | een voorbije dienst zonder enige overlappende registratie |
| Buiten het rooster | aandacht | vanaf `RISK_UNPLANNED_MIN_COUNT` (2) registraties zonder geplande dienst |

De laatste twee zwijgen volledig zolang er geen rooster is. Het venster is
`RISK_LOOKBACK_DAYS` (30) dagen.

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

Past een vrijwilliger een reeds geklokte registratie achteraf aan, dan krijgt
zij het aandachtspunt **tijden achteraf zelf aangepast**. Zonder die markering
hield een via QR of NFC vastgelegde registratie na het bijstellen haar schone
uiterlijk en kon zij alsnog met de bulkactie meeliften.

### Activiteiten doorzoeken

**Beheer → Activiteiten** filtert het auditlog op uitvoerder, soort actie,
periode en vrije tekst, met honderd regels per pagina. Zonder filters is een
log met een bewaartermijn van jaren onbruikbaar zodra je iets concreets zoekt.

### Pagina Tegoeden

Een beheerder kan de tekstpagina via **Beheer → Tegoeden** publiceren of
verbergen. De ingebouwde editor ondersteunt koppen, vet, cursief,
onderstrepen, lijsten en een beperkt kleurenpalet. De tekst ondersteunt deze
veilige vervangingen:

- `%AANTAL_UREN_GOEDGEKEURD` voor de goedgekeurde uren van de lezer;
- `%10*AANTAL_UREN_GOEDGEKEURD` voor uren × een zelfgekozen getal;
- `%MINIMAAL_15_UREN_GEHAALD` voor het woord `wel` of `niet` bij een
  zelfgekozen urengrens.

Onveilige HTML, scripts, gebeurtenisattributen en onbekende kleuren worden bij
opslaan verwijderd. Alleen afgesloten, goedgekeurde registraties tellen mee.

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

### Migraties

```bash
docker compose run --rm web python manage.py migrate
docker compose run --rm web python manage.py showmigrations
```

### Healthchecks

De containers controleren zichzelf met een commando dat de applicatie echt
uitoefent; een kale TCP-verbinding zou blijven slagen terwijl de database weg
is of de worker stilstaat.

```bash
docker compose exec web python manage.py healthcheck --target web
docker compose exec worker python manage.py healthcheck --target worker
docker compose exec web python manage.py healthcheck --target database
```

`--target web` doet een echt HTTP-verzoek naar `/healthz` en slaagt zolang de
database bereikbaar is. Een achterlopende worker levert `degraded` op; dat is
de zorg van de workercontrole. Zou de webcontrole daar ook op falen, dan zouden
beide services bij een koude start op elkaar blijven wachten. `/healthz` is
daarom vrijgesteld van de HTTPS-redirect en hoort via de reverse proxy **niet**
naar buiten te worden gepubliceerd.

### Bewaartermijnen

De worker past de ingestelde bewaargrenzen periodiek toe op afgeronde uren,
revisies, presentiewaarnemingen, bewijzen en auditgebeurtenissen. Vooraf
controleren zonder gegevens te wijzigen:

```bash
docker compose exec web python manage.py enforce_retention --dry-run
```

De echte uitvoering is bewust onomkeerbaar:

```bash
docker compose exec web python manage.py enforce_retention
docker compose exec web python manage.py verify_audit
```

Bij het verwijderen van een oud auditprefix blijft de laatste verwijderde hash
als ketenanker bewaard, zodat de resterende keten verifieerbaar blijft. Stel
`PRIVACY_HOURS_RETENTION_YEARS` en `PRIVACY_AUDIT_RETENTION_YEARS` uitsluitend
volgens het vastgestelde organisatiebeleid in.

### Back-up en herstel

```bash
./scripts/backup.sh /beveiligde/backups
./scripts/verify_restore.sh /beveiligde/backups/feestbouwers-DATUM.sql.gz.enc
./scripts/restore.sh /beveiligde/backups/feestbouwers-DATUM.sql.gz.enc \
  feestbouwers --confirm
```

`BACKUP_ENCRYPTION_KEY_FILE` is verplicht en versleutelt iedere back-up
streaming met AES-256-GCM; een onversleutelde fallback bestaat niet. Met
`BACKUP_REMOTE_ENABLED=1` kopieert
`BACKUP_REMOTE_PATH` het gecontroleerde bestand en de SHA-256-checksum naar een
tweede, reeds gekoppelde opslaglocatie. De scripts weigeren een pad op hetzelfde
opslagapparaat als de lokale back-upmap.
De standaard Compose-service `backup` maakt bij het starten direct een
versleutelde back-up en herhaalt dit iedere 24 uur; interval en healthgrens zijn
via `.env` instelbaar. `BACKUP_RETENTION_COUNT=30` bewaart standaard de dertig
nieuwste databaseback-ups en bijbehorende checksums. Dezelfde limiet geldt voor
een ingeschakelde tweede opslaglocatie. Gebruik `0` om automatisch verwijderen
uit te schakelen. Opschoning start pas nadat de nieuwe back-up en eventuele
tweede kopie succesvol zijn gecontroleerd. Zet `BACKUP_REMOTE_ENABLED=1` pas
aan wanneer `BACKUP_REMOTE_PATH` naar een schrijfbare, aangekoppelde tweede
opslag wijst.
Een tweede schijf in dezelfde server beschermt tegen een defecte systeemschijf,
maar is geen offsite-back-up tegen diefstal, brand of een defect van de hele
server. De systemd-voorbeelden onder `deploy/systemd/` zijn alleen
een alternatief voor installaties die de Compose-service bewust uitschakelen.
Test herstel periodiek met `verify_restore.sh`; dit gebruikt een tijdelijke
database, controleert de inhoud en verwijdert die na de controle. Als de
afgeschermde `0600`-bestanden alleen vanuit Docker leesbaar zijn, gebruik dan
`scripts/container_verify_restore.sh` zoals beschreven in het
productiedraaiboek. Bewaar de back-upsleutel
en het NFC-master-key afzonderlijk: zonder die sleutels zijn respectievelijk de
back-up en bestaande tags niet bruikbaar.

## Beheerflow

1. Activeer accounts en ken additieve rechten toe onder **Beheer → Mensen & toegang**; of maak een eenmalige uitnodiging.
2. Maak werkplekken onder **Beheer → Klokpunten**.
2a. Plan desgewenst diensten onder **Beheer → Rooster**; dat maakt no-shows en klokken buiten het rooster zichtbaar.
3. Maak NFC-stickers en QR-schermen onder **Beheer → Klokpunten**.
4. Open een kiosk-enrollmentlink één keer op de tablet. De intrekbare credential blijft alleen in de lokale browseropslag.
5. Open voor een tag de vijf minuten geldige deep link op een Android 10+-toestel met de beheerapp en tap de fysieke tag.
6. Publiceer uitsluitend een extern gesigneerde release-APK via de read-only mount uit `ANDROID_APK_PATH`. De signing-keystore hoort nooit in Git of het image.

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
[docs/PRODUCTION_RUNBOOK.md](docs/PRODUCTION_RUNBOOK.md) onder *App Links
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
eenmalige link. Die link verloopt na één uur, werkt één keer en beëindigt na
gebruik alle bestaande sessies van het account. De beheerder ziet en bepaalt
het nieuwe wachtwoord niet.

Let op: het initiële wachtwoordsecret wordt alleen gebruikt wanneer het
bootstrapaccount nog niet bestaat. Het aanpassen van
`secrets/initial_admin_password` wijzigt dus bewust geen bestaand wachtwoord.
Gebruik daarna **Mensen & toegang → Hulp bij toegang** of voer eenmalig
`python manage.py changepassword GEBRUIKERSNAAM` uit.

## Testen

```bash
pytest
python manage.py verify_audit
python manage.py check --deploy
```

De Django-suite dekt cryptografie, replay/tellervolgorde, sessiebinding,
intrekking, QR-deadlines, de aparte afrondtermijn bij een last-second scan,
hergebruik per vrijwilliger, idempotentie, passkeybeleid en uitzonderingen,
bevestigingsniveaus, handmatige revisies, presentierisico's, automatische
afsluiting, pauzeberekening, het rooster met overlapcontrole, de
risicosignalering, de reikwijdte van de bulkgoedkeuring, meldingen en
VAPID-ondertekening, exports, auditregistratie
en de pagina-afhankelijke camera- en contentbeveiliging. De Playwright-suite controleert daarnaast de scanner op
mobiel en desktop, weigering van externe QR-URL's, een geldig ondertekend
kioskbewijs, de echte lokale decoder met QR-foto, en de drie layoutafspraken
hierboven: de actieve beheertab blijft op een telefoon in beeld, de popover met
accountacties past binnen het scherm — ook op de ingesprongen rij van een
account dat op activatie wacht — en de knop van een formulierpaneel spant de
volle panelbreedte.

De foutpagina's worden met `DEBUG=False` getest en lopen dan door
`ManifestStaticFilesStorage`. De suite verzamelt daarom eenmalig zelf de
statische bestanden wanneer `staticfiles/staticfiles.json` nog ontbreekt; een
losse `collectstatic` vooraf is niet nodig.

Voor browserflows:

```bash
playwright install chromium
pytest -m e2e -o addopts=
```

De release-loadtest draait uitsluitend tegen een automatisch aangemaakte
database waarvan de naam op `_loadtest` eindigt:

```bash
scripts/run_load_test.sh
```

WebAuthn-hardware, live cameratoegang en NTAG-personalisatie moeten daarnaast op
de beoogde iOS-/Android-toestellen en fysieke NTAG 424 DNA-tags worden
gevalideerd voordat productiegegevens worden geaccepteerd.
