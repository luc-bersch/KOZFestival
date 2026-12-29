# KOZ Festival op Railway

De app draait op Railway als één service naast een PostgreSQL-database. Een
push naar `main` van `luc-bersch/kozfestival` rolt automatisch uit.
De build gebruikt de `Dockerfile`. Het startcommando staat in Railway onder
Settings, Deploy, Custom Start Command: `sh scripts/railway_start.sh`
(migraties, eerste beheerder, huisstijl, worker, taakherinneringen en de
webserver). Zonder dat commando start alleen de webserver op poort 8000 en
reageert de app niet. De variabele `PORT` moet gelijk zijn aan de poort van
het domein (nu 3000).

## Variabelen van de service

**Sleutels.** Zet `DJANGO_SECRET_KEY` (lange willekeurige tekst) en
`NFC_MASTER_KEY` (64 hexadecimale tekens) bij voorkeur zelf als variabele in
Railway. Ontbreken ze, dan maakt de app ze bij de eerste start aan en bewaart
ze in de database (`scripts/railway_secrets.py`). Dat werkt, maar wie de
database of een back-up kan lezen heeft dan ook de sleutels, en kan daarmee
klokbewijzen vervalsen. Overstappen op variabelen: lees de huidige waarden
uit de tabel `koz_installatie_geheim` en zet precies die als variabele, want
met nieuwe waarden werken bestaande stickers, pasjes en sessies niet meer.
De deploy-log meldt bij elke start of de sleutels nog uit de database komen.

| Naam | Waarde |
|---|---|
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
| `DEBUG` | `0` |
| `ALLOWED_HOSTS` | de domeinen, nu `crew.koz-festival.nl,kozfestival-production.up.railway.app` |
| `CSRF_TRUSTED_ORIGINS` | `https://` + het domein |
| `PASSKEY_RP_ID` | het domein; met Backstage het gedeelde domein (`koz-festival.nl`, zie `docs/BACKSTAGE.md`) |
| `PASSKEY_ORIGIN` | `https://` + het domein |
| `PASSKEY_RP_NAME` | `KOZ Festival` |
| `TRUST_PROXY_HEADERS` | `1` |
| `TRUSTED_PROXY_IPS` | `100.64.0.0/10` (het interne netwerk van Railway) |
| `CLIENT_IP_HEADER` | hoeft niet: op Railway is `X-Real-IP` de standaard. Daaruit leest de app het adres van de bezoeker (voor limieten en het auditlog) |
| `SECURE_COOKIES` | `1`. Op Railway ook de standaard als de variabele ontbreekt; alleen `0` zet het uit |
| `SECURE_SSL_REDIRECT` | `1`. Op Railway ook de standaard als de variabele ontbreekt |
| `SECURE_HSTS_SECONDS` | `31536000` |
| `VISITOR_HOST` | het adres van de bezoekersapp, bijvoorbeeld `app.koz-festival.nl` (zie `docs/BEZOEKERS.md`); leeg = uit |
| `CREW_HOST` | het eigen adres van de crew-app, `crew.koz-festival.nl`; leeg = geen doorverwijzing |
| `CREW_OLD_HOSTS` | oude adressen die naar `CREW_HOST` doorverwijzen, met komma's: `kozfestival-production.up.railway.app` |
| `BACKSTAGE_HOST` | het adres van de organisatie, `backstage.koz-festival.nl` (zie `docs/BACKSTAGE.md`); leeg = alles op het crew-adres. Werkt alleen samen met `CREW_HOST` |
| `INITIAL_ADMIN_USERNAME` | `beheer` |
| `INITIAL_ADMIN_FULL_NAME` | naam van de eerste beheerder |
| `INITIAL_ADMIN_PASSWORD` | zelf kiezen, minstens 12 tekens; na de eerste start weer weghalen |

De eerste beheerder wordt alleen aangemaakt zolang er nog geen actieve
beheerder is, en alleen als `INITIAL_ADMIN_PASSWORD` is gezet.

De tabel `koz_installatie_geheim` hoort bij de installatie: gooi hem niet weg,
want stickers, pasjes en sessies hangen aan die sleutels.

## Back-ups

Sinds 12 december 2026 maakt Railway back-ups van de database (Postgres,
tabblad Backups): elke dag (6 dagen bewaard), elke week (27 dagen) en elke
maand (89 dagen). Terugzetten gaat in hetzelfde tabblad. Een kopie buiten
Railway is er nog niet.

De sleutels `DJANGO_SECRET_KEY`, `NFC_MASTER_KEY` en `VAPID_PRIVATE_KEY`
horen als variabele in de service te staan, niet alleen in de tabel
`koz_installatie_geheim`: anders zitten ze in elke back-up
(`scripts/railway_secrets.py` ruimt de kopie in de database op zodra de
variabele dezelfde waarde heeft).

## Het crew-adres verhuizen (crew.koz-festival.nl)

Gedaan op 29 november 2026: domein in Railway, CNAME `crew` en TXT
`_railway-verify.crew` bij Superior (cp.superior.nl), variabelen gezet.
Let op: het wildcard-record `*` wijst naar de webhosting; een nieuw subdomein
heeft dus altijd een eigen record nodig.

De crew-app staat op `crew.koz-festival.nl`; het Railway-adres stuurt door
(`festival/hosts.py`): GET met een 301, de rest met een 308, pad en
zoekparameters blijven staan. NFC-stickers, kiosk-QR's en bladwijzers met het
oude adres werken dus gewoon. Volgorde:

1. Railway, Settings, Networking: domein `crew.koz-festival.nl` toevoegen
   (poort 3000). Bij de DNS-beheerder de CNAME zetten die Railway opgeeft.
2. Wacht tot `https://crew.koz-festival.nl` het inlogscherm geeft.
3. Variabelen: `ALLOWED_HOSTS` = beide adressen,
   `CSRF_TRUSTED_ORIGINS` = `https://crew.koz-festival.nl`,
   `PASSKEY_RP_ID` = `crew.koz-festival.nl` (met Backstage: `koz-festival.nl`),
   `PASSKEY_ORIGIN` = `https://crew.koz-festival.nl`,
   `CREW_HOST` = `crew.koz-festival.nl`,
   `CREW_OLD_HOSTS` = `kozfestival-production.up.railway.app`.
4. Inrichting, Beveiliging meldt of het klopt.

Passkeys en pushabonnementen horen bij een adres. Na de herstart met de
nieuwe `PASSKEY_RP_ID` trekt `koz_passkeybeleid` de oude passkeys in (ze werken
daar niet meer); iedereen kan daarna gewoon opnieuw een toestel koppelen en
meldingen opnieuw aanzetten. De app
zelf (op het beginscherm) moet opnieuw worden toegevoegd.

## Passkeys optioneel

Bij de start zet `koz_passkeybeleid` het passkeybeleid één keer op
"Optioneel", maar alleen als nog nooit iemand het beleid koos. Inloggen met een
wachtwoord is dan genoeg: crew uitnodigen, klokken en beheren kan zonder
passkey. Wie wel een passkey heeft, bevestigt er het beleid, zijn eigen
toestellen, rekeningnummer en e-mailadres mee, en als beheerder of controleur
zijn beheeracties. Een nieuw wachtwoord laat alle passkeys van dat account
vervallen. Terugzetten kan onder Instellingen, Beveiliging.

Wie een telefoon koppelt, kan op het inlogscherm **Inloggen met je telefoon**
kiezen: zonder gebruikersnaam en wachtwoord. Een passkey hoort bij het adres
(`PASSKEY_RP_ID`); na de verhuizing naar crew.koz-festival.nl, en weer na de
overstap naar koz-festival.nl (Beheer op Backstage), koppelt iedereen opnieuw.
Tot een beheerder opnieuw koppelt, vragen zijn beheeracties bij optioneel
beleid geen bevestiging: koppel dus direct na de overstap opnieuw.

## De start en de databaserol

`scripts/railway_start.sh` doet bij elke start, in deze volgorde:

1. de sleutels klaarzetten (`scripts/railway_secrets.py`);
2. de migraties, als eigenaar van de database;
3. huisstijl, passkeybeleid en de eenmalige stappen
   (`python manage.py koz_eenmalig`);
4. de beperkte rol `koz_app` maken en rechten geven
   (`python manage.py koz_app_rol`), en vanaf dan als die rol verbinden. Die
   rol mag het auditlog alleen lezen en aanvullen, de triggers niet
   uitzetten, en de tabel met sleutels niet lezen. Het wachtwoord is afgeleid
   van `DJANGO_SECRET_KEY`; er hoeft niets bewaard te worden;
5. de achtergrondtaken (herinneringen, facturen, worker, pushmeldingen) en de
   webserver.

Lukt stap 4 niet, dan start de app als eigenaar met "LET OP: beperkte
databaserol mislukt" in het log. **Noodknop:** de variabele `KOZ_APP_ROL=0`
laat de app weer als eigenaar verbinden (Railway rolt dan opnieuw uit). Let
op bij het vervangen van `DJANGO_SECRET_KEY`: dan verandert ook het
wachtwoord van `koz_app`, en kan de oude container tijdens de uitrol een
minuut geen nieuwe verbindingen maken.

## Controle vóór de uitrol

Elke push naar `main` draait de controle op GitHub (`.github/workflows/
controle.yml`: lint, migraties, tests). Met **Wait for CI** aan (Railway, de
service, Settings, Deploy) rolt Railway alleen uit als die slaagt. Elke maandag
kijkt `beveiliging.yml` of er bekende lekken in de onderdelen zitten; rood
betekent een onderdeel bijwerken, het houdt geen uitrol tegen.

## Drukte tijdens het festival (bezoekersapp)

Bezoekers en crew delen één service (keuze december 2026: één backend, één
Backstage). Dat kan, omdat de bezoekersapp licht is:

- Het pakket (`/api/inhoud.json`, ongeveer 7 kB) wordt per proces 30
  seconden onthouden en heeft een ETag; een telefoon haalt het elke 4 minuten
  en krijgt meestal "niets veranderd" (304) terug. Het pakket mag 60
  seconden in een cache; de app-pagina mag in een cache maar wordt elke keer
  opnieuw gecontroleerd.
- Het doel is 8000 bezoekers tegelijk met de app open: dat is ruwweg 35 tot
  100 verzoeken per seconde. Een proef op een laptop met dezelfde instelling
  als Railway (2 workers, 4 threads) haalde 1370 per seconde zonder fouten,
  met 200 telefoons tegelijk (p95 182 ms).

**Belastingsproef op de echte app (16 december 2026)**, met
`python scripts/belasting_bezoekers_echt.py https://app.koz-festival.nl 250 40`:
elke telefoon doet een eerste bezoek (pagina, stijlen, scripts, lettertypes,
plattegrond en foto's, meldingen, pakket, acht zinnen van de speurtocht) en
gebruikt de app daarna zonder pauze. Met 250 telefoons, 40 seconden: 358
verzoeken per seconde, 6 MB per seconde onverpakt, 1 fout op ruim 14.000,
pakket p95 0,8 s. Los daarvan gemeten: de server gebruikte minder dan één
processorkern (Railway, Metrics), de grens lag bij de laptop die de proef
draaide, en de crew-app (`/healthz`) bleef even snel (0,1 s).

Herhaal de proef als het hele programma erin staat, op een rustig moment en
in overleg. Wordt het krap, dan in deze volgorde:

1. `WEB_WORKERS` ophogen (bijvoorbeeld 4) en Railway meer geheugen geven;
2. een CDN (bijvoorbeeld Cloudflare) alleen voor `app.koz-festival.nl`. Dat
   helpt vooral voor het pakket (openbaar, 60 seconden, met ETag); de
   app-pagina zelf wordt bij elke controle opnieuw gemaakt;
3. pas daarna een aparte service voor de bezoekers.

Niet doen: Railway-replica's van deze service. Elke replica start ook de
achtergrondtaken (herinneringen, facturen, worker), en die horen één keer te
draaien.

## Verschillen met een eigen server

- **Back-ups.** De back-upcontainer uit `compose.yaml` draait hier niet. Zet
  back-ups van de database aan in Railway of maak ze zelf; zonder back-up is
  alles weg bij een fout.
- **Auditketen.** Met de bucket (zie Foto's) staat het externe ankerpunt in
  de bucket (`AUDIT_CHECKPOINT_PATH=bucket:audit/checkpoint.json`, zet het
  startscript zelf) en blijft het over herstarts heen. Zonder bucket staat het
  in `/tmp`. Is de bucket even weg, dan slaat de controle het anker die ronde
  over; dat is geen breuk.
- **Pushberichten.** Werken pas met `VAPID_PRIVATE_KEY` en `VAPID_CONTACT`
  (`python manage.py generate_vapid_key`). Zonder staan meldingen alleen in de
  app. De apps uit de stores krijgen hun meldingen via Firebase:
  `FCM_SERVICE_ACCOUNT` (de JSON van het service-account), en voor inloggen
  met een passkey in de crew-app `CREW_APP_ANDROID_FINGERPRINTS` en
  `CREW_APP_IOS_IDS`. Zie docs/APPS.md.
- **Mail.** Zonder `EMAIL_HOST` is er geen "wachtwoord vergeten"; een beheerder
  maakt dan een herstellink onder Crew.
- **Foto's van de opbouw.** Een Railway-bucket in hetzelfde project, gekoppeld
  met verwijzingen (zo komt de sleutel nooit in beeld):
  `MEDIA_BUCKET=${{<bucket>.BUCKET}}`, `MEDIA_ENDPOINT=${{<bucket>.ENDPOINT}}`,
  `MEDIA_REGION=${{<bucket>.REGION}}`,
  `MEDIA_ACCESS_KEY_ID=${{<bucket>.ACCESS_KEY_ID}}` en
  `MEDIA_SECRET_ACCESS_KEY=${{<bucket>.SECRET_ACCESS_KEY}}`. Zet bij de bucket
  onder Settings › Browser access (CORS) een regel voor
  `https://crew.koz-festival.nl` (methoden POST en GET). Zegt het tabblad
  Credentials van de bucket dat hij path-style gebruikt, zet dan ook
  `MEDIA_PATH_STYLE=1`. Zonder deze variabelen staat het tabblad *Foto's* uit.
