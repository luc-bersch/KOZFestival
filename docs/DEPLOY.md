# Productie

De stack draaien, bereikbaar maken, back-uppen en bewaken.
Voor bediening: [GEBRUIK.md](GEBRUIK.md). Voor het waarom: [DESIGN.md](DESIGN.md).

## Productiestart met Docker

```bash
cp .env.example .env
# pas tijdzone, hostnaam, bind-mountpaden, RP en SMTP aan
# maak de bind-mountmappen en bestanden zoals beschreven in deploy/secrets/README.md
docker compose build
docker compose up -d
```

De eenmalige `migrate`-service draait bij elke start eerst `migrate` en daarna
`ensure_initial_admin`; `web` en `worker` starten pas als die geslaagd is. De bootstrap maakt de beheerder alleen aan wanneer er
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

- `migrate`: eenmalig bij elke start; migraties, de eerste beheerder en de rechten van de applicatierol, als eigenaar van de tabellen;
- `web`: Gunicorn op poort 8000 binnen het netwerk (geen publicatie naar de host) en een protocolonafhankelijke healthcheck, als applicatierol;
- `worker`: automatische afsluiting na standaard 16 uur, periodieke uitvoering van de ingestelde privacybewaartermijnen en de periodieke controle van de auditketen, als applicatierol;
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

`WEB_BIND_IP` en `WEB_PORT` bestaan niet meer: er wordt niets naar de host
gepubliceerd. Staan ze nog in je `.env`, haal ze dan weg. Intern luistert
Gunicorn altijd op poort 8000.

Elke container heeft een geheugen-, CPU- en procesgrens (`*_MEM_LIMIT`,
`*_CPUS`, `*_PIDS_LIMIT` in `.env`), en `web`, `worker` en `migrate` draaien met
een alleen-lezen bestandssysteem met alleen `/tmp` als tmpfs. De back-upcontainer
heeft geen enkele capability.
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
TRUSTED_PROXY_IPS=172.30.1.10
TIME_ZONE=Europe/Amsterdam
ALLOWED_HOSTS=feestbouwers.steeghs.cc
CSRF_TRUSTED_ORIGINS=https://feestbouwers.steeghs.cc
PASSKEY_RP_ID=feestbouwers.steeghs.cc
PASSKEY_ORIGIN=https://feestbouwers.steeghs.cc
```

`TRUSTED_PROXY_IPS` is het adres van SWAG op `data_default` (172.30.1.10), niet
de gateway van de eigen bridge: sinds de app op dat gedeelde netwerk zit komt het
verkeer rechtstreeks van SWAG en niet meer via een NAT-hop. Staat hier een
verkeerd adres, dan telt Django het proxy-IP als client-IP en valt iedereen in
dezelfde rate-limit-bucket.

**Zonder SWAG** kan Gunicorn nog steeds zelf TLS doen: zet `WEB_TLS_ENABLED=1`,
leg certificaat en sleutel in `certs/tls.crt` en `certs/tls.key`, zet
`TRUST_PROXY_HEADERS=0`, en voeg in `compose.yaml` weer een `ports:`-regel toe.
Dat pad blijft ondersteund maar is niet de standaard.

### Handgeschreven SWAG-conf en tokenveilige logs

De handgeschreven configuratie is leidend; `swag=disable` voorkomt een tweede,
eerder geladen auto-proxyserver. Gebruik
[`feestbouwers.subdomain.conf`](../deploy/swag/feestbouwers.subdomain.conf).
De upstream is `feestbouwers:8000`. `make swag` plaatst dit bestand in
`nginx/proxy-confs` en plaatst zowel `feestbouwers.ssl.conf` als
`feestbouwers.logging.conf` rechtstreeks in `nginx/`. Daarna volgt `nginx -t`
en alleen bij succes een reload. Het TLS-profiel voorkomt dubbele headers en
houdt framing op `DENY`; het logprofiel wordt eenmaal in de http-context geladen.

Het eigen HTTP-redirectserverblok en het TLS-serverblok gebruiken beide
`feestbouwers_safe`. Dit bewaart methode, vaste routegroep, status, duur en
upstreamstatus in `/config/log/nginx/feestbouwers_access.log`. Ruwe paden,
querystrings, Referer en User-Agent worden niet opgeslagen, ook niet bij een
onbekende route of een rate-limitweigering. nginx kan zijn foutlog niet
redigeren: de per-site `error_log` gaat daarom naar `/dev/null`. De veilige
statuslogs blijven beschikbaar voor 4xx/5xx-diagnose; configuratiefouten blijven
zichtbaar bij `nginx -t`. Controleer dat er geen andere server voor dezelfde
hostnaam vóór deze configuratie wordt geladen.

Gunicorn gebruikt in zowel Dockerfile als Compose de `RouteLogger`. De app logt
route-identiteit, methode, status en duur; Django-requestfouten behouden ook het
exceptiontype, maar geen ruwe request- of exceptiontekst. Dynamische responses,
waaronder bankbestanden en uren-/tegoedexports, krijgen `private, no-store`.
Statische bestanden en expliciet publieke infrastructuur behouden hun cachebeleid.

De geïsoleerde proxycontrole is herhaalbaar met
`python3 scripts/test_proxy_logging.py --work-dir /tmp/opencode/fix20260927-feest`.
Die map moet bestaan. De proef gebruikt eigen certificaten, containers en netwerk,
maximaal 2 CPU/2 GiB per container en bewaart de synthetische logs in die map.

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
breder bereik.

**Klopt dat adres niet, dan ligt de site plat zonder dat iets het meldt.** De
middleware gooit `X-Forwarded-Proto` dan weg, Django ziet een http-verzoek en
`SECURE_SSL_REDIRECT=1` stuurt een 301 naar https die SWAG opnieuw over http
doorzet: een redirect-lus over elke pagina. `/healthz` staat in
`SECURE_REDIRECT_EXEMPT` en blijft dus 200 geven, dus de containerhealthcheck,
`deploy.sh` en de monitoring melden allemaal niets. In het accesslog is het te
zien doordat elk verzoek hetzelfde bron-IP toont.

Het adres van SWAG staat vastgezet in de SWAG-stack zelf
(`ipv4_address: 172.30.1.10` op `data_default`, in de compose van die repo) en
hier nog een keer in `.env`, zonder dat iets die twee aan elkaar bindt. Daarom
controleert `scripts/deploy.sh` bij elke deploy of ze nog overeenkomen en
waarschuwt het als dat niet zo is. Wijzig je het adres aan de SWAG-kant, werk
dan `TRUSTED_PROXY_IPS` in dezelfde handeling bij.

Een passkeybevestiging voor beheer- en controleacties blijft standaard 15 minuten
geldig. Pas dit venster zo nodig aan met `PASSKEY_RECENT_SECONDS` (in seconden);
iedere wijziging binnen hetzelfde venster vereist geen nieuwe bevestiging.

### Migraties

Migraties draaien als eigenaar van de tabellen, in de eigen `migrate`-service.
`web` en `worker` hebben die rechten niet meer.

```bash
docker compose run --rm migrate
docker compose run --rm migrate python manage.py showmigrations
```

### Databaserollen

Tot en met 1.10.1 verbonden `web` en `worker` als de `POSTGRES_USER` die het
officiële postgres-image als **superuser** aanmaakt. Dan beschermen de
append-only-triggers niets: die rol kan ze uitschakelen, de audittabel
leegmaken en tijdstippen verzetten (FB-003). Sinds 1.11.0 zijn er twee rollen:

| Rol | Wie | Rechten |
|---|---|---|
| eigenaar (`POSTGRES_USER`) | `migrate`, `init`, `backup`, `db` | eigenaar van alle tabellen; in het image superuser |
| applicatie (`POSTGRES_APP_USER`) | `web`, `worker` | DML op de app-tabellen; op `uren_auditevent` alleen `SELECT`/`INSERT`; op het ketenanker en `django_migrations` alleen `SELECT`; geen `TRUNCATE`; `EXECUTE` op `uren_prune_audit_prefix` |

De rechten van de applicatierol staan in `uren/db_roles.py` en worden na elke
`migrate` opnieuw gezet, zodat een nieuwe tabel meteen goed staat. Handmatig:
`docker compose run --rm migrate python manage.py apply_db_grants`.
`verify_audit` meldt het met een `Let op` als de app nog als superuser of
eigenaar verbindt.

**Nieuwe installatie.** Zet `POSTGRES_APP_USER` en
`POSTGRES_APP_PASSWORD_PATH` in `.env` en maak het wachtwoordbestand vóór de
eerste start (`openssl rand -base64 32`). De `migrate`-service maakt de rol
aan en zet bij elke start zijn wachtwoord gelijk aan dat bestand
(`uren/db_roles.py`). Het init-script `deploy/postgres/initdb/10-app-role.sh`
kan dat bij een lege database niet: het draait als gebruiker `postgres`, die het
bestand (eigendom 10001, `0400`/`0600`) niet mag lezen. Het slaat de rol dan
over in plaats van hem een leeg wachtwoord te geven — tot 2.0.1 gebeurde dat
wel en startte web op een verse installatie niet.

**Bestaande installatie omzetten.** In deze volgorde; de stappen staan met
verificatie en terugrollen in het runbook bij de release.

1. Wachtwoordbestand maken, eigendom 10001 en `0400`, naast `postgres_password`.
2. `POSTGRES_APP_USER` en `POSTGRES_APP_PASSWORD_PATH` in `.env` zetten.
3. `docker compose up -d db` — de db-container krijgt de nieuwe mounts.
4. `docker compose exec -T db sh /docker-entrypoint-initdb.d/10-app-role.sh` —
   maakt de rol (idempotent).
5. `docker compose run --rm migrate` — zet de rechten.
6. `docker compose up -d` — web en worker verbinden nu als applicatierol.
7. `docker compose exec worker python manage.py verify_audit` mag geen `Let op`
   over de databaserol meer geven.

Terugrollen kan door `POSTGRES_APP_USER` leeg te maken en `docker compose up
-d`: web en worker verbinden dan weer als eigenaar. De rol mag blijven staan.

Na een **herstel uit een back-up** zijn de rechten van de applicatierol weg
(de dump bevat bewust geen rechten): draai `docker compose run --rm migrate`.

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
revisies, presentiewaarnemingen, bewijzen, tegoedboekingen, uitbetaalrondes en
auditgebeurtenissen. Een uitbetaalronde bewaart een kopie van tenaamstelling en
rekeningnummer; die valt daarom onder dezelfde termijn als de uren waar het
tegoed uit voortkomt. Vooraf controleren zonder gegevens te wijzigen:

```bash
docker compose exec web python manage.py enforce_retention --dry-run
```

De echte uitvoering is bewust onomkeerbaar:

```bash
docker compose exec web python manage.py enforce_retention
docker compose exec worker python manage.py verify_audit
```

Bij het verwijderen van een oud auditprefix blijft de laatste verwijderde hash
als ketenanker bewaard, zodat de resterende keten verifieerbaar blijft. Op
PostgreSQL gebeurt dat sinds 1.11.0 uitsluitend in de database-functie
`uren_prune_audit_prefix` (SECURITY DEFINER, uit migratie `0050`). Die weigert
alles wat jonger is dan een jaar en kan alleen een prefix weghalen; de oude
sessievlag `feestbouwers.retention_cleanup` werkt voor de audittabel niet meer.
Een `PRIVACY_AUDIT_RETENTION_YEARS` van 1 is daardoor ook het minimum.

Voor revisies, presentiewaarnemingen en grootboekregels geldt sinds 2.1.0
(migratie `0059`) hetzelfde principe. De sessievlag is alleen nog het signaal
dat een opschoning bedoeld is; de database laat per regel alleen los wat zelf
minstens 364 dagen oud is of bij een oefenregistratie hoort. Een registratie
met een recente correctie of controle blijft daarom staan tot ook die
geschiedenis verlopen is, en een uitbetaalronde wacht op haar jongste boeking.
De retentie meldt dat niet als fout; het aantal bij `--dry-run` houdt er al
rekening mee. Stel
`PRIVACY_HOURS_RETENTION_YEARS` en `PRIVACY_AUDIT_RETENTION_YEARS` uitsluitend
volgens het vastgestelde organisatiebeleid in.

De grens is een tijdstip, maar de verwijdering gebeurt op **ketenpositie**
(`sequence`). Alleen die is strikt monotoon; `occurred_at` niet. Zouden de twee
volgordes ooit uiteenlopen — een klok die terugstapt, twee gebeurtenissen in
dezelfde microseconde — dan zou verwijderen op tijd geen prefix van de keten
afhalen maar er een gat in slaan, waarna `verify_audit` voorgoed faalt. De
prefix loopt daarom tot en met de hoogste ketenpositie die vóór de grens valt.
Dat kan een gebeurtenis een microseconde te vroeg meenemen; een verifieerbare
keten weegt zwaarder dan een exacte grens per regel.

### Back-up en herstel

```bash
make backup                                   # nu een back-up
make verify-restore                           # hersteltest op de nieuwste
make disaster-restore BACKUP=/backups/feestbouwers-DATUM.sql.gz.enc
```

De oude `scripts/restore.sh` laadt een dump in een bestaande database. Een dump
zonder `--clean` faalt daar op de eerste `CREATE TABLE`, dus voor productie is
dat géén herstelpad meer; zie [Noodherstel](#noodherstel).

`BACKUP_ENCRYPTION_KEY_FILE` is verplicht en versleutelt iedere back-up
streaming met AES-256-GCM; een onversleutelde fallback bestaat niet. Met
`BACKUP_REMOTE_ENABLED=1` kopieert
`BACKUP_REMOTE_PATH` het gecontroleerde bestand en de SHA-256-checksum naar een
tweede, reeds gekoppelde opslaglocatie. De scripts weigeren een pad op hetzelfde
opslagapparaat als de lokale back-upmap.
De standaard Compose-service `backup` maakt bij het starten direct een
versleutelde back-up en herhaalt dit iedere 24 uur; interval en healthgrens zijn
via `.env` instelbaar. Een back-up blijft staan als hij bij de nieuwste
`BACKUP_RETENTION_COUNT` (30) hoort **of** jonger is dan `BACKUP_RETENTION_DAYS`
(30), met bijbehorende checksum (`scripts/backup_prune.py`). Elke uitrol en
herstart maakt direct een extra back-up; met alleen een aantal was "30" in
oktober 2026 maar 21 dagen. Dezelfde regel geldt voor een ingeschakelde tweede
opslaglocatie. `BACKUP_RETENTION_COUNT=0` schakelt automatisch verwijderen uit,
`BACKUP_RETENTION_DAYS=0` kijkt alleen naar het aantal. Wat buiten de regel
valt, gaat al vóór een nieuwe back-up weg (zo maakt opruimen een volle schijf
weer vrij); de nieuwste `BACKUP_RETENTION_COUNT` blijven altijd staan, ook als
de ronde daarna mislukt. Dump, compressie en versleuteling lopen in één stroom
zonder onversleuteld tussenbestand, en het resultaat wordt teruggelezen
voordat het als geslaagd telt. Zet `BACKUP_REMOTE_ENABLED=1` pas
aan wanneer `BACKUP_REMOTE_PATH` naar een schrijfbare, aangekoppelde tweede
opslag wijst.
Een tweede schijf in dezelfde server beschermt tegen een defecte systeemschijf,
maar is geen offsite-back-up tegen diefstal, brand of een defect van de hele
server.

**Off-site kopie.** Daarvoor is er een derde, optionele bestemming buiten de
host. De back-upcontainer stuurt het al versleutelde bestand en zijn checksum
met `rclone` naar `BACKUP_OFFSITE_TARGET` (elke rclone-backend: S3, B2, SFTP,
WebDAV/Nextcloud, …), haalt het terug om de SHA-256 na te rekenen en bewaart
daar de nieuwste `BACKUP_OFFSITE_RETENTION_COUNT` (standaard gelijk aan
`BACKUP_RETENTION_COUNT`). Inschakelen:

1. Kies een bestemming en maak met `rclone config` een remote, bijvoorbeeld
   `offsite`. Bewaar de `rclone.conf` als secret (eigendom 10001, `0600`) en
   wijs `BACKUP_OFFSITE_RCLONE_CONFIG_PATH` ernaar.
2. Zet `BACKUP_OFFSITE_TARGET=offsite:feestbouwers` en
   `BACKUP_OFFSITE_ENABLED=1`, en herstart de back-upservice.
3. Controleer: `docker compose run --rm backup /app/scripts/container_backup.sh`
   eindigt met `Off-site kopie gecontroleerd`, en `make preflight` slaagt.

Een mislukte off-site kopie laat de lokale back-up bewust staan — anders zou
de herstartlus van de container steeds een nieuwe back-up maken — maar is wel
luid: `/backups/.offsite-error` bevat de reden, de container wordt ongezond en
`make preflight` meldt het. Bewaar de `backup_encryption_key` óók buiten de
host, maar nooit op dezelfde off-site plek als de back-ups. Zolang de off-site
kopie uit staat, noemt `make preflight` dat als opmerking.

**Off-site buiten de app.** Kopieer je de back-upmappen al zelf naar buiten
de host, bijvoorbeeld met een nachtelijke job naar Backblaze B2, zet dan
`BACKUP_OFFSITE_EXTERNAL_CONFIRMED=1`. De opmerking verdwijnt dan; de app
controleert die kopie niet. Zorg dat de job `BACKUP_REMOTE_PATH` (of
`./backups`) meeneemt en dat de `backup_encryption_key` ergens anders staat
dan die kopie.

De systemd-voorbeelden onder `deploy/systemd/` zijn alleen
een alternatief voor installaties die de Compose-service bewust uitschakelen.
Test herstel periodiek met `verify_restore.sh`; dit gebruikt een tijdelijke
database, controleert de inhoud en verwijdert die na de controle. Als de
afgeschermde `0600`-bestanden alleen vanuit Docker leesbaar zijn, gebruik dan
`scripts/container_verify_restore.sh` zoals beschreven in het
productiedraaiboek. Bewaar de back-upsleutel
en het NFC-master-key afzonderlijk: zonder die sleutels zijn respectievelijk de
back-up en bestaande tags niet bruikbaar.

Een geslaagde hersteltest laat `/backups/.last-restore-success` achter, en
`production_preflight.py` eist dat die er is en hoogstens 90 dagen oud
(`--restore-max-age-days`). Dat is de enige plek waar zichtbaar wordt of er
ooit een échte productieback-up is teruggezet: stap 7 van de poort zet er ook
een terug, maar in een synthetische database met met de hand nagebouwde
tabellen. Die stap bewijst de back-upketen — versleutelen, ontsleutelen,
checksum, laden — niet dat dít dump laadt. Draai de hersteltest daarom elk
kwartaal met een echte back-up:

```bash
make verify-restore   # pakt zelf de nieuwste back-up
make preflight        # controleert onder meer of dat bewijs er is
```

**`scripts/deploy.sh` draait `make preflight` aan het eind van elke uitrol**, als
losse waarschuwing die de deploy niet tegenhoudt. Dat is er bewust ingezet:
niets riep dit script ooit automatisch aan, waardoor de eis "bewijs dat een
back-up terug te zetten is" maandenlang onvervuld kon blijven terwijl élke
geautomatiseerde controle groen stond. De nachtelijke back-up werd gemaakt, de
checksum klopte, de kopie ging naar de tweede schijf — dat bewijst alleen dat de
bytes overleven.

Wat een checksum níét afdekt, en een hersteltest wél:

- **de sleutel.** Wordt `secrets/backup_encryption_key` vervangen, dan is elke
  oudere back-up definitief onleesbaar, ook de kopie op de HDD. De checksum
  blijft kloppen, want die gaat over de versleutelde bytes.
- **het schema.** Migraties `0003` en `0021` maken een trigger-functie aan en
  `0030` voegt een `UNIQUE`-constraint toe. Die moeten door `pg_dump` heen en er
  aan de andere kant weer uit komen; een back-up kan intact zijn en tóch
  weigeren te laden.

### Verse instantie

`make reset` (`scripts/reset.sh`) wist de instance data en levert een lege
installatie op — bijvoorbeeld na een testperiode, of wanneer een nieuw seizoen
met een schone urenadministratie begint.

```bash
make reset                              # wist ./data/postgres; ./backups blijft
make reset ARGS=--with-backups          # leegt ook de lokale ./backups
make reset ARGS="--with-backups --yes"  # zonder vragen (voor scripts)
```

Het script toont eerst wat er weggaat mét groottes en vraagt daarna om de
projectnaam letterlijk te typen. Bewust geen `[j/N]`: dat is te makkelijk per
ongeluk te bevestigen voor iets dat niet terug te draaien is. `--yes` slaat de
vraag over en start de stack daarna automatisch.

Wat een reset **nooit** aanraakt:

- `secrets/` — hierin zit `backup_encryption_key`. Die weggooien maakt elke
  bestaande back-up definitief onleesbaar, ook de kopie op de tweede opslag. Een
  reset hoort geen back-ups te slopen die hij niet eens wist. `django_secret_key`
  en `postgres_password` blijven om dezelfde praktische reden: zonder die
  bestanden start de stack niet meer.
- `BACKUP_REMOTE_PATH` — de off-host kopie blijft staan, óók met
  `--with-backups`. Dat is de laatste kopie die een vergissing hier nog kan
  repareren; die weggooien moet een bewuste handeling met de hand blijven.
- `.env`, `certs/` en `private/` (de APK is een statisch bestand, geen data).

Twee implementatiedetails die verklaren waarom dit een script is en geen
`rm -rf`:

- `data/postgres` is van uid 70 en staat op `0700`; zonder sudo komt de
  host-gebruiker daar niet in. Het script verwijdert die map met een
  wegwerpcontainer als root, met een image dat de stack zelf al gebruikt — geen
  pull, dus ook bruikbaar zonder internet. Staat er niets van de stack lokaal
  (bijvoorbeeld na een `docker image prune`), dan haalt het script `alpine:3`
  op; lukt ook dat niet, dan stopt het met wat je zelf kunt doen — `make up`,
  `docker pull alpine:3`, of `RESET_HELPER_IMAGE=<een lokaal image>`.
- `backups/` wordt **leeggemaakt, niet verwijderd**. Was de map weg, dan maakt
  Docker hem bij de volgende start opnieuw aan als root, en dan kan de
  back-upcontainer (uid 10001) er niet meer in schrijven — de back-ups zouden
  stil stoppen.

Na het stoppen controleert het script of er nog een container `./data`
openhoudt. `docker compose down` meldt namelijk alleen een waarschuwing
(`No resource found to remove for project ...`) wanneer de stack onder een
andere projectnaam draait — gestart vanuit een kopie van deze repo, of met `-p`.
Dat is geen fout, dus zonder die controle zou het wissen daarna onder een
draaiende Postgres gebeuren. Blijft er iets over, dan stopt het script en noemt
het de containers die eerst weg moeten.

Aan het eind vraagt het script of de stack meteen weer omhoog moet. Bij ja
bouwt `manage.py migrate` het schema opnieuw op en maakt
`ensure_initial_admin` de beheerder aan uit `secrets/initial_admin_password`.

---


Dit document is de operationele go-livecheck voor een installatie met circa
80 vrijwilligers. Een release is pas gereed wanneer alle blokkerende vakken
hieronder voor de echte productieomgeving zijn afgevinkt.

## Blokkerende go-livecontroles

- [ ] De containergebaseerde `production_preflight.py` slaagt zonder
      uitzonderingen. Draai hem **in de back-upcontainer**: `backups/` is
      `0700` van uid 10001, dus vanaf de host komt hij er niet in en meldt hij
      dat ook als zodanig.
- [ ] De productieback-up is versleuteld, gekopieerd naar een tweede
      opslaglocatie en met `scripts/verify_restore.sh` hersteld. Het bewijs
      daarvan is `/backups/.last-restore-success`; zonder dat bestand — of met
      een dat ouder is dan 90 dagen — faalt de preflight hierboven.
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
- [ ] Pasjes zijn bewust aan of uit. Bij aan: het leesstation draait op **Chrome
      op Android** (een iPad kan geen pasjes lezen), er is één keer op
      *Pasjeslezer starten* gedrukt, en er is met een **echte kaart** in- en
      uitgeklokt op de productie-origin — het uitlezen van een NTAG 424 is het
      enige deel dat geen enkele geautomatiseerde test kan afdekken. Controleer
      daarbij dat de werkplek uit het rooster komt en dat de bevestiging na
      acht seconden verdwijnt. Instrueer de controleurs dat hun presentieronde
      bij pasjes het dragende controlemiddel is: een pasje bewijst een kaart,
      geen mens.
- [ ] Tegoeden zijn bewust aan of uit. Bij aan: de soorten en regels onder
      **Beheer → Tegoeden** zijn op een proefaccount nagerekend, en de tekst
      op de pagina toont geen placeholder die letterlijk is blijven staan.
      Wordt er in geld uitbetaald, dan zijn de naam en het rekeningnummer van
      de vereniging ingevuld onder **Beheer → Platform**, en is één
      uitbetaalronde met één regel als proef door de bank geaccepteerd vóór de
      eerste echte ronde. Een bestand dat de bank weigert is geen ramp — de
      ronde is terug te draaien — maar dat wil je niet op de dag zelf
      ontdekken.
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

## Auditketen

De worker controleert de keten elk uur (`AUDIT_VERIFY_INTERVAL_MINUTES`) en
legt daarna het ketenhoofd — positie en hash — vast in
`AUDIT_CHECKPOINT_DIR/checkpoint.json`. Die map is alleen in de worker
gekoppeld; web en de database kunnen hem niet aanraken. Vindt een volgende
controle een korter hoofd of een andere hash op dezelfde positie, dan is de
keten ingekort of herschreven. Dat komt:

- via `ALERT_WEBHOOK_URL` (één keer per nieuwe breuk);
- in de workerlogs als `AUDITKETEN GEBROKEN`;
- op `/healthz` als `"audit": "broken"` (de status blijft 200: een gebroken
  keten is een incident voor een mens, geen reden om de containers te
  herstarten);
- als rode balk bovenaan elke beheerpagina.

Het ankerpunt schuift alleen op na een geslaagde controle. Behandel een breuk
als beveiligingsincident: maak een forensische back-up, zet het ankerpunt niet
opnieuw en vergelijk met de laatste back-up. Alleen na een **bewust herstel**
uit een back-up is het verwachte gedrag dat de controle faalt; zet het
ankerpunt dan opnieuw met
`docker compose run --rm --no-deps worker python manage.py verify_audit --reset-checkpoint`
(dat komt als `audit.checkpoint_reset` in het auditlog).

`AUDIT_HEAD_WEBHOOK_URL` stuurt het hoofd na elke geslaagde controle ook naar
een ontvanger buiten deze host. Zonder die tweede kopie kan iemand die code in
de worker draait zowel de keten als het ankerpunt aanpassen; zie de
restrisico's in DESIGN.md.

## Wekelijkse controle

1. Voer `docker compose exec worker python manage.py verify_audit` uit (in de
   worker: alleen daar is het externe ankerpunt gekoppeld; in `web` eindigt de
   uitvoer altijd met een `Let op` over het ankerpunt), of kijk op
   `/healthz` of `"audit"` op `ok` staat; de worker doet dezelfde controle elk
   uur.
2. Controleer schijfruimte, containerherstarts en loggroei.
3. Test één kiosk op slaapstand, netwerkverlies, intrekken en opnieuw koppelen.
4. Beoordeel geblokkeerde/verwijderde accounts en ingetrokken toestellen.
5. Controleer persoonlijke passkey-uitzonderingen, redenen en vervaldata via
   **Beheer → Beveiliging**.
6. Scan op één productietoestel een actuele kiosk-QR vanuit het
   vrijwilligersdashboard en sluit de scanner; controleer dat de camera daarna
   niet actief blijft.

## Elk kwartaal

1. `make verify-restore` — zet de nieuwste back-up terug in een wegwerpdatabase
   en vernieuwt daarmee `/backups/.last-restore-success`.
2. `make preflight` — bevestigt dat dat bewijs er is en niet is verlopen.

Sla je dit over, dan gaat er niets stuk en wordt er niets rood: de dagelijkse
back-up blijft draaien en de healthcheck van de back-upcontainer blijft groen,
want die kijkt alleen of `.last-success` jonger is dan 26 uur. De enige plek
waar het opvalt is de waarschuwing aan het eind van de volgende deploy. Dat is
precies waarom die waarschuwing er staat.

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
docker compose run --rm --no-deps web python manage.py check --deploy
docker compose run --rm migrate python manage.py migrate --plan
docker compose up -d
docker compose ps
docker compose exec web python manage.py healthcheck --target web
docker compose exec worker python manage.py verify_audit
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

`scripts/deploy.sh` weigert een werkboom met niet-gecommitte wijzigingen en
bewaart het draaiende image als `feestbouwers-web:vorige` en
`feestbouwers-worker:vorige`. Code terugzetten:

```bash
git checkout <vorige tag>
docker tag feestbouwers-web:vorige feestbouwers-web:latest
docker tag feestbouwers-worker:vorige feestbouwers-worker:latest
docker compose up -d --no-build web worker
```

Dat kan zolang de nieuwe migraties achterwaarts compatibel zijn. Voor 1.13.0:
`0053` en `0054` voegen alleen kolommen met een databasestandaard toe, dus de
oude code draait er gewoon op. Draai `migrate uren 0052` alleen als het moet,
en beëindig dan eerst de oefenmodus: anders worden oefenregistraties echte uren.

### Noodherstel

De productiedatabase vervangen door een back-up, bijvoorbeeld na corruptie of
een verwijdering die terug moet:

```bash
docker compose exec backup ls -1 /backups        # kies de back-up
make disaster-restore BACKUP=/backups/feestbouwers-DATUM.sql.gz.enc
```

Wat dat doet (`scripts/container_disaster_restore.sh`):

1. web, worker en back-up stoppen;
2. in de back-upcontainer de checksum controleren en ontsleutelen naar een tmpfs;
3. de dump laden in een **nieuwe** database naast de huidige en tellen of er
   accounts en registraties in staan — mislukt dat, dan is productie niet aangeraakt;
4. de huidige database hernoemen naar `feestbouwers_voor_herstel_<tijd>` en de
   nieuwe op haar plaats zetten;
5. `migrate` (zet ook de rechten van de applicatierol), `up -d` en `verify_audit`.

`verify_audit` meldt na een herstel naar een oudere back-up dat het ketenanker
in de worker verder is dan de database. Dat klopt: de keten is teruggezet.
Controleer dat de rest groen is en leg het anker daarna opnieuw vast met
`docker compose exec worker python manage.py verify_audit --reset-checkpoint` (komt in het auditlog).

Terug naar de toestand van vóór het herstel: stop web en worker en hernoem de
twee databases andersom (`ALTER DATABASE … RENAME TO …` via
`docker compose exec db psql -U feestbouwers postgres`).

Maak, als het kan, eerst ook een back-up van de foutieve toestand (`make backup`):
die is dan bewijs.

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
foutpercentage. `scripts/run_load_test.sh` start hiervoor een eigen
wegwerp-Postgres op een eigen netwerk en een webcontainer uit een image van de
werkboom, en ruimt beide altijd weer op; de productiedatabase en `.env` worden
niet gebruikt (tot 1.12.0 draaide de test in het productiecluster). Schaal pas
op basis van deze metingen.
