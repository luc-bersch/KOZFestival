# Productiedraaiboek FeestBouwers

Dit document is de operationele go-livecheck voor een installatie met circa
80 vrijwilligers. Een release is pas gereed wanneer alle blokkerende vakken
hieronder voor de echte productieomgeving zijn afgevinkt.

## Blokkerende go-livecontroles

- [ ] De containergebaseerde `production_preflight.py` slaagt zonder
      uitzonderingen.
- [ ] De productieback-up is versleuteld, gekopieerd naar een tweede
      opslaglocatie en met `scripts/verify_restore.sh` hersteld.
- [ ] `PRIVACY_CONTACT_NAME`, `PRIVACY_CONTACT_EMAIL` en de organisatorisch
      vastgestelde bewaartermijn zijn ingevuld en de privacytekst is beoordeeld.
- [ ] `/healthz` wordt iedere minuut gecontroleerd vanaf het interne netwerk of
      de server zelf; een HTTP 503 en een worker-webhook leiden aantoonbaar tot
      een melding bij de beheerder. Let op: de meegeleverde SWAG-configuratie
      geeft dit pad vanaf internet bewust een 404, omdat het de status van de
      achtergrondworker prijsgeeft. Richt de monitoring dus op
      vanaf een container op hetzelfde Docker-netwerk
      (`http://feestbouwers:8000/healthz`) — er is geen hostpoort meer — of op
      `docker compose exec web python manage.py healthcheck --target web`.
- [ ] De SWAG-configuratie is met `nginx -t` gevalideerd en de apppoort is vanaf
      internet niet rechtstreeks bereikbaar.
- [ ] Minimaal twee actieve beheerders hebben ieder twee werkende passkeys op
      onafhankelijke toestellen; de herstelprocedure is geoefend.
- [ ] **Beheer → Beveiliging** staat op **Verplicht voor iedereen**, of iedere
      persoonlijke uitzondering heeft een eigenaar, concrete reden en passende
      einddatum. De noodstand staat uit.
- [ ] De definitieve Android-release is met de vaste productie-origin gebouwd,
      de signing fingerprint is gecontroleerd en de keystore heeft een
      versleutelde externe back-up.
- [ ] Personalisatie, rotatie, hervatten na een onderbroken tap en de proeftap
      zijn op de werkelijk gebruikte NTAG 424 DNA-revisie getest.
- [ ] **QR-code scannen** is via de productie-HTTPS-origin op ieder beoogd
      iOS-/Android-toestel getest: toestemming toestaan, weigeren en opnieuw
      verlenen, een echte kiosk-QR scannen, een QR-foto kiezen en controleren
      dat camera-indicator en camerastream direct stoppen na sluiten.
- [ ] `PUBLIC_REGISTRATION` staat op `0`, tenzij bewust anders besloten voor
      een afgeschermd netwerk.
- [ ] `ANDROID_APP_FINGERPRINTS` is gevuld en `/.well-known/assetlinks.json`
      is publiek bereikbaar. `ANDROID_APP_LINK_ENABLED` staat pas op `1` als
      elk beheertoestel de nieuwe app heeft; zie *App Links uitrollen*.
- [ ] Web push is bewust aan of uit. Bij aan: `VAPID_KEY_PATH` wijst naar het
      sleutelbestand, `VAPID_CONTACT` is ingevuld, `push_available()` geeft
      `True` in **zowel `web` als `worker`**, en op minstens één toestel is een
      melding daadwerkelijk aangekomen. Bij uit: meldingen zijn alleen in de
      app zichtbaar en dat is met beheer afgestemd.
- [ ] De pauzeregels onder **Beheer → Pauzes** zijn bewust ingesteld. Staat de
      hoofdschakelaar aan, dan is de automatische aftrek nagerekend op een
      proefregistratie.
- [ ] **Beheer → Signalen** is één keer doorlopen op de echte data; de
      drempels `RISK_*` passen bij de omvang van dit evenement.
- [ ] De volledige backend- en Playwright-suite, Android-unit-tests, loadtest en
      mobiele browsermatrix zijn groen op de definitieve release. De
      Playwright-suite bewaakt de layoutafspraken op 390×844 en 1440×1000
      (geen zijwaartse scroll, raakvlakken van 44×44, volledige panelbreedte
      voor formulierknoppen). Handmatig blijft alleen wat een headless browser
      niet kan beoordelen: leesbaarheid buiten in fel zonlicht en de bediening
      met handschoenen of natte vingers.

## Dagelijkse controle

1. Controleer `/healthz`: database en worker moeten beide `ok` zijn. Vanaf de
   server kan dat ook met
   `docker compose exec web python manage.py healthcheck --target web`.
1a. Open **Beheer → Signalen** en beoordeel wat er met hoge ernst tussen staat,
   in het bijzonder meerdere accounts op hetzelfde QR-venster.
2. Controleer het dashboard op automatisch afgesloten registraties, open
   aanwezigheidschecks, risico's, registraties zonder passkey en de
   beoordelingswachtrij.
3. Controleer of de nachtelijke back-up en externe kopie recent en groter dan
   nul zijn. Een checksum is geen vervanging voor de periodieke hersteltest.
4. Een rode melding **Noodstand actief** is altijd een incident: herstel het
   normale passkeybeleid of leg vast wie de storing behandelt.

## Wekelijkse controle

1. Voer `docker compose exec web python manage.py verify_audit` uit.
2. Controleer schijfruimte, containerherstarts en loggroei.
3. Test één kiosk op slaapstand, netwerkverlies, intrekken en opnieuw koppelen.
4. Beoordeel geblokkeerde/verwijderde accounts en ingetrokken toestellen.
5. Controleer persoonlijke passkey-uitzonderingen, redenen en vervaldata via
   **Beheer → Beveiliging**.
6. Scan op één productietoestel een actuele kiosk-QR vanuit het
   vrijwilligersdashboard en sluit de scanner; controleer dat de camera daarna
   niet actief blijft.

## Releaseprocedure

```bash
cd /data/FeestBouwers
docker compose build
docker compose run --rm --no-deps backup /app/scripts/container_backup.sh
docker compose run --rm --no-deps backup \
  /app/scripts/container_verify_restore.sh \
  /backups/feestbouwers-DATUM.sql.gz.enc
docker compose run --rm --no-deps \
  -e BACKUP_DATA_PATH=/backups \
  -e BACKUP_REMOTE_PATH=/remote-backups \
  backup python /app/scripts/production_preflight.py --from-environment
docker compose run --rm web python manage.py check --deploy
docker compose run --rm web python manage.py migrate --plan
docker compose up -d
docker compose ps
docker compose exec web python manage.py healthcheck --target web
docker compose exec web python manage.py verify_audit
```

Maak de nieuwe image eerst in een gelijkwaardige stagingomgeving. Gebruik
`init` niet bij een update: deze service is uitsluitend voor de eerste
beheerder bij een nieuwe installatie. Controleer na een release ook in
**Beheer → Beveiliging** dat de bedoelde stand nog actief is; migratie `0022`
maakt bestaande uren standaard herkenbaar als **Met passkey bevestigd** en
start met **Verplicht voor iedereen**.

Verwacht na de release een **lager aantal bij "zonder aandachtspunt"** onder
**Beheer → Te beoordelen**. Die knop dekte eerder ook zelf ingevoerde uren en
achteraf bijgestelde klokregistraties; beide vallen er nu buiten en moeten stuk
voor stuk worden beoordeeld. Dat is de bedoeling, geen storing. Registraties
die vóór deze release met de bulkactie zijn goedgekeurd, zijn niet met
terugwerkende kracht gemarkeerd: controleer bij twijfel het auditlog op
`entry.bulk_approved` en `manual.updated`.

## App Links uitrollen

De NFC-instellink draagt kortlevend sleutelmateriaal voor een tag. Het custom
scheme `feestbouwers://` is daarvoor zwak: elke andere app op het toestel mag
datzelfde scheme registreren en de link dan opvangen. Een App Link is dat niet,
want Android levert die uitsluitend af bij de app waarvan de handtekening in
`assetlinks.json` van dit domein staat.

De omschakeling moet in deze volgorde, met twee losse schakelaars, omdat een
toestel met een oudere app een https-instellink niet kan openen. Zou de server
meteen overschakelen, dan valt het instellen van stickers op die toestellen
stil.

1. **Domein claimt de app.** Zet `ANDROID_APP_FINGERPRINTS` op de SHA-256 van
   het ondertekeningscertificaat en herstart `web`. Controleer daarna:

   ```bash
   curl -s https://<domein>/.well-known/assetlinks.json
   ```

   Dit verandert de instellink nog niet; die blijft het custom scheme.
2. **App uitrollen.** Bouw en onderteken een APK die de intentfilter voor
   `https://<domein>/nfc/instellen/` declareert, en installeer die op ieder
   beheertoestel. Verifiëren op het toestel:

   ```bash
   adb shell pm get-app-links nl.feestbouwers.nfc
   ```

   Verwacht `verified` bij het domein. Bij `none` heeft het toestel de
   assetlinks nog niet opgehaald; forceren met
   `adb shell pm verify-app-links --re-verify nl.feestbouwers.nfc`.
3. **Server omschakelen.** Zet `ANDROID_APP_LINK_ENABLED=1` en herstart `web`.
   Zet daarna één tag in om te bevestigen dat de link direct in de app opent en
   niet in een browser.

Terugrollen is één regel: `ANDROID_APP_LINK_ENABLED=0` en herstarten. De
instellink valt dan meteen terug op het custom scheme, dat elke geïnstalleerde
versie aankan. De vingerafdrukken mogen daarbij blijven staan.

Bij een nieuwe signing key hoort stap 1 vóór de uitrol te gebeuren, met beide
vingerafdrukken tegelijk in de lijst, zodat oude en nieuwe app naast elkaar
werken.

## Terugrollen

Applicatiecode kan naar het vorige image worden teruggezet zolang de nieuwe
migraties achterwaarts compatibel zijn. Bij een gegevensherstel:

1. zet web en worker stil;
2. maak ook van de foutieve toestand een forensische back-up;
3. herstel uitsluitend een gecontroleerde back-up met `scripts/restore.sh`;
4. voer migraties en `verify_audit` uit;
5. start web en worker en controleer `/healthz`.

Oefen deze procedure met `scripts/verify_restore.sh`; herstel nooit als eerste
oefening rechtstreeks over productie.

Wanneer de hostgebruiker de afgeschermde `0600`-back-ups door Docker
user-isolation niet kan lezen, voer dezelfde controle binnen de back-upcontainer
uit:

```bash
docker compose run --rm --no-deps backup \
  /app/scripts/container_verify_restore.sh \
  /backups/feestbouwers-DATUM.sql.gz.enc
```

## Incidenten

### Verloren of gestolen telefoon

Blokkeer zo nodig eerst het account, trek de betreffende passkey in en beëindig
actieve sessies via een wachtwoordherstel. Beoordeel klokacties en wijzigingen
sinds het laatst bekende veilige moment. Koppel pas daarna een nieuw toestel.

### Brede passkeystoring

Gebruik **Noodstand: passkeyvereiste uit** alleen als meerdere gebruikers door
dezelfde storing geen noodzakelijke klok- of beheeractie meer kunnen uitvoeren.
Leg in het verplichte redenveld incidentnummer, oorzaak en verantwoordelijke
vast. De activerende beheerder moet de wijziging nog met een werkende passkey
bevestigen; als geen beheerder meer een werkende passkey heeft, volg dan eerst
de bestaande herstelprocedure.

De rode beheermelding blijft zichtbaar zolang de noodstand actief is. Herstel
zo snel mogelijk **Verplicht voor iedereen** of de stand met persoonlijke
uitzonderingen. Controleer daarna het auditlog en exporteer de registraties met
bevestigingsniveau **Zonder passkey bevestigd** over het incidentvenster.
Bestaande passkeys hoeven niet opnieuw te worden gekoppeld.

### Gestolen kiosk

Trek het QR-scherm direct in. De lokale credential kan daarna geen nieuwe codes
meer ophalen. Maak pas na controle een nieuwe koppellink; oude QR-codes verlopen
uiterlijk aan het einde van hun tijdvenster.

### Vermoedelijk gekopieerde of beschadigde NFC-sticker

Schakel de sticker server-side uit. Bewaar hem voor onderzoek, controleer teller-
en replaymeldingen en personaliseer een nieuwe fysieke NTAG 424 DNA. Hergebruik
van sleutels is niet toegestaan.

### Database- of workerstoring

Laat de app niet ongemerkt zonder worker doordraaien: `/healthz` geeft dan 503.
Herstel databaseconnectiviteit, voer `runworker --once` uit en beoordeel daarna
automatisch afgesloten registraties.

### Internetstoring op locatie

Kiosks verbergen verlopen codes en halen na herstel automatisch een nieuwe op.
Gebruik in de storing handmatig in-/uitklokken; deze registraties blijven
bewust ter beoordeling staan. Noteer begin/einde van de storing voor de
beoordelaar.

### Meldingen komen niet aan

Meldingen in de app werken los van web push; die zijn altijd zichtbaar zodra
iemand de app opent. Komt een pushmelding niet aan, controleer dan in deze
volgorde:

1. `docker compose exec web python manage.py shell` en
   `from uren.push import push_available; push_available()` — is er een
   VAPID-sleutel én een `VAPID_CONTACT`?
2. Staat de melding wél in de database (`Notification`)? Dan is het bezorgen
   het probleem, niet het aanmaken.
3. `docker compose logs web | grep -i push` toont geweigerde of onbereikbare
   pushdiensten. Abonnementen die met 404 of 410 worden geweigerd, ruimt de
   app zelf op.
4. Heeft de vrijwilliger onder **Mijn account → Meldingen** op dít toestel
   toestemming gegeven? Toestemming geldt per browser en per toestel.
5. Komen goedkeuringsmeldingen wél aan maar de herinnering bij een vergeten
   uitklok niet, kijk dan naar de **worker**: die verstuurt hem en heeft
   dezelfde VAPID-sleutel nodig. Controleer met
   `docker compose exec worker python -c "import django; django.setup();
   from uren.push import push_available; print(push_available())"`.

Push uitzetten kan zonder gevolgen: haal `VAPID_CONTACT` leeg en herstart
`web` en `worker`. De meldingen blijven dan in de app staan.

De sleutel is niet te herstellen. Raakt hij kwijt, dan weigeren de pushdiensten
de bestaande abonnementen en moet ieder toestel onder **Mijn account →
Meldingen** opnieuw toestemming geven. Neem `secrets/vapid_private_key` dus mee
in dezelfde beveiligde back-up als de andere secrets.

### Camera of QR-scanner werkt niet

Controleer eerst of de app via de definitieve HTTPS-origin is geopend en of
cameratoegang voor precies die site is toegestaan. De camera is bewust alleen
beschikbaar op het vrijwilligersdashboard; op andere pagina's meldt de
`Permissions-Policy` `camera=()`. Sluit andere apps die de camera bezet houden,
open de scanner opnieuw en probeer zo nodig **QR-foto kiezen**. Privé- of
incognitomodus kan eerder gegeven toestemming vergeten. Laat een vrijwilliger
nooit de beveiligingswaarschuwing omzeilen door een externe QR-link handmatig
te openen; gebruik bij aanhoudende storing handmatig klokken en registreer het
incident.

## Capaciteit

De standaard 3 workers × 2 threads biedt zes gelijktijdige webverzoeken.
PostgreSQL en database-locks bewaken dubbele klokacties. Voer voor iedere grote
wijziging de loadtest alleen tegen een database uit waarvan de naam eindigt op
`_loadtest`. Monitor tijdens de test CPU, geheugen, databaseverbindingen, p95 en
foutpercentage. `scripts/run_load_test.sh` maakt hiervoor een geïsoleerde
database en tijdelijke webcontainer en ruimt beide altijd weer op. Schaal pas
op basis van deze metingen.
