# Releaseverificatie

## 10 oktober 2026 — 1.12.0 live uitgerold (UI-audit en werking)

Alle bevindingen uit `docs/UI_AUDIT_20261009.md` en `docs/WERKING_20261009.md`
behalve de productkeuzes (zie de afhandelingssecties en CHANGELOG 1.12.0),
waaronder W-FB-01: elke duur via UTC, ruim vóór de overgang van 25 oktober.
Gate groen, pytest 1013, Playwright 90/90.

`bash scripts/deploy.sh --yes` met vooraf een back-up. De `migrate`-service paste
`uren.0052_recompute_dst_durations` toe (productie had geen registraties om te
herberekenen). Database bleef draaien; web, worker en backup vervangen en
`healthy`; web verbindt als `feestbouwers_app`; `verify_audit` in de worker
geldig (9 gebeurtenissen); de site geeft 200. Web-image: `sha256:8d6ece837c29d7edbb3e928ead16455272b580163ce7767a69a330db5409942b`.

## 9 oktober 2026 — 1.11.1 live uitgerold

Commit `b0b9b32`: de testdekking (app 91,3% → 95,8%, 744 → 946 tests) met vier
fixes — een kapotte passkeyrespons geeft 400 in plaats van 500, het auditlog legt
bij acht beheerschermen weer de oude waarde vast, een negatief bedrag in de
CSV-export blijft een getal, en een placeholder zonder achtervoegsel rondt een
halve cent naar boven af. De gate was groen (stap 2 `LET OP`: verschoven
upstream-digests) en Playwright 67/67.

`bash scripts/deploy.sh --yes` maakte vooraf een back-up en verving web en
worker; database en backupcontainer bleven draaien. Nacontrole: alle containers
`healthy`, web verbindt als `feestbouwers_app`, `verify_audit` geldig,
`healthcheck --require-worker` ok, de site geeft 200. In de productiecontainer:
`%0,3*AANTAL_UREN_GOEDGEKEURD` bij 45 minuten geeft `0,23`, `-5,00` blijft
`-5,00` en `-1+1` krijgt een apostrof.

Web-image: `sha256:91408a6dc2e60650e93afe544ce3bf0604677baaabb5f0a2162dabb14e003bd5`. Auditregels van vóór deze uitrol met een onjuiste oude
waarde zijn niet herschreven (hash-keten).

## 8 oktober 2026 — basisimages bijgewerkt

Commit `73c78bb` zet `python:3.13-slim` (web, worker, backup) en
`postgres:17-alpine` op hun huidige upstream-digests. In de commitmessage staat
dat er nog niet gebouwd of getest was; dat gold op het moment van committen
(Docker Hub-limiet). Daarna is de gate op die commit volledig groen geworden (alle
negen stappen PASS) en is `bash scripts/deploy.sh --yes` uitgevoerd, met vooraf
een back-up. De database bleef PostgreSQL 17.11 (zelfde versie, nieuwe
Alpine-basis). Alle containers `healthy`; web en worker verbinden nog als
`feestbouwers_app`, `verify_audit` geldig, `healthcheck --require-worker` ok.

## 8 oktober 2026 — 1.11.0 live uitgerold (audit van 8 oktober)

De uitrol volgt de fixes FB-001 t/m FB-020 uit `docs/AUDIT_20261008.md`
(applicatiecommit `9b81f24`). `bash scripts/gate.sh` was op die commit groen
(stap 2 alleen `LET OP` over verschoven upstream-digests). In het halfuur voor
de herstarts kwamen er geen verzoeken binnen.

**Fase A — code en migraties.** In `.env` zijn `WEB_BIND_IP` en `WEB_PORT`
vervallen en is `AUDIT_CHECKPOINT_DIR=./state/audit` toegevoegd (map
`10001:10001 700`). `bash scripts/deploy.sh --yes` maakte vooraf
`feestbouwers-20261008T160237Z.sql.gz.enc` en paste via de `migrate`-service
`uren.0049_payout_file_download`, `0050_audit_chain_v2` en
`0051_nfc_tap_freshness` toe. De bestaande zeven auditgebeurtenissen zijn met één
`audit.chain_upgraded` verzegeld (`v1_count` 7); de keten telt daarmee acht
geldige gebeurtenissen. De worker schreef het ankerpunt
`/var/lib/feestbouwers/audit/checkpoint.json`.

**Fase B — eigen databaserol.** `secrets/postgres_app_password` aangemaakt
(eigenaar en rechten als `postgres_password`), `POSTGRES_APP_USER=feestbouwers_app`
en `POSTGRES_APP_PASSWORD_PATH` in `.env`, daarna `docker compose up -d db`,
`10-app-role.sh` en `docker compose run --rm migrate`. Controle:
`feestbouwers_app|f|t` (geen superuser) en rechten `t|f|t|f` (INSERT maar geen
DELETE op de audittabel, UPDATE op urenregistraties, geen EXECUTE voor `public`
op de prune-functie). Web en worker verbinden nu als `feestbouwers_app`;
`verify_audit` meldt geen databaserol-waarschuwing meer.

Nacontrole, alle geslaagd:

```sh
docker compose exec -T web python manage.py healthcheck --target web --require-worker
docker compose exec -T web python manage.py migrate --check
docker compose exec -T web python manage.py verify_audit
docker compose exec -T web python manage.py check --deploy
docker compose exec -T web python -m pip check
docker compose exec -T worker python manage.py runworker --once
make preflight
```

`make preflight` meldt alleen dat er nog geen off-site kopie is ingesteld
(FB-018, staat bewust uit tot er een bestemming is). De site antwoordt via SWAG met
een redirect naar `/inloggen/`.

Uitgerolde images:

- Web: `sha256:8657a251ee7e9cc75d23929fad60d5f675000fa1b55af5e475facbb40cb08333`
- Worker: `sha256:c47850a0b937fc640a47959dfd35aef76fa33ebe158c4badbdaae366d8f49693`
- Backup: `sha256:3d6a9d32862b6b1470ab893fbf4ef2b7b6fc3de99a159dd36c4b102eab24d2c4`

Er is geen Android-release gebouwd (versionCode blijft 3).

## 27 september 2026 — 1.10.1 daadwerkelijk live uitgerold

De centrale uitrol is uitgevoerd vanaf applicatiecommit `4b3cc3d`, na de
onafhankelijke review. Web, worker en backupcontainer zijn vervangen en melden
`healthy`, met nul restarts bij de nacontrole. Er zijn geen nieuwe migraties boven
`uren.0048_snapshot_award_notices` en geen gegevens gereset.

Voor de herstart is `feestbouwers-20260927T123544Z.sql.gz.enc` gemaakt en op de
tweede schijf gecontroleerd. De echte versleutelde kopie is met
`container_verify_restore.sh` in een tijdelijke database hersteld: 66 migraties,
één account en nul urenregistraties. De tijdelijke database is opgeruimd; dezelfde
account-/registratieaantallen zijn na uitrol bevestigd.

Uitgevoerd:

```sh
bash scripts/deploy.sh --yes
make swag
docker compose exec -T backup /app/scripts/container_verify_restore.sh /backups/feestbouwers-20260927T123544Z.sql.gz.enc
docker compose exec -T web python manage.py healthcheck --target web --require-worker
docker compose exec -T web python manage.py migrate --check
docker compose exec -T web python manage.py verify_audit
docker compose exec -T web python manage.py check --deploy
docker compose exec -T web python -m pip check
docker compose exec -T backup python3 /app/scripts/production_preflight.py --from-environment
```

Alle controles slagen; de bestaande auditketen van zeven gebeurtenissen is
geldig. De nieuwe SWAG-route-, TLS- en logprofielen zijn geïnstalleerd, met
geslaagde `nginx -t` en reload. Via de echte lokale SWAG-TLS-poort, met normale
certificaat- en hostnaamcontrole, zijn login (200), een beschermde bankdownload
zonder sessie (302), een ongeldige uitnodiging (403) en de publiek afgeschermde
healthroute (404) gecontroleerd. Dynamische applicatieantwoorden bevatten
`private, no-store`. Een echte financiële export is niet tegen productie
aangemaakt; die flow is in de geïsoleerde suite getest.

Een synthetisch token in pad/query en Referer verschijnt niet in de nieuwe
applicatie- of proxylogs. De HTTP-redirect is binnen SWAG gecontroleerd; de host
publiceert uitsluitend poort 443. Oude logs zijn niet verwijderd. De vorige
proxyconfiguratie is vóór installatie bewaard buiten de repository.

Uitgerolde image-ID's:

- Web: `sha256:2b06f469a7437c98860a79c21c3fc0f7592d164231ea938b6095e21cf86796e5`
- Worker: `sha256:b63a8edaf9de8b995fa42de1dc7f68f0fb19206cf06977e0b65c9d0f1cf48ae3`
- Backup: `sha256:3f061f6f3b3a46c5900ecaa0a3ec5c5d2918f57c867e55f9d0bd96d781d1e164`

De vorige runtime-images zijn lokaal behouden onder de betreffende
containernamen met tag `pre-audit-20260927`. Uitrolbewijs en hersteluitvoer staan
onder `/tmp/opencode/live-release-20260927`. Er is niet gepusht. Android is voor
deze release ongewijzigd; fysieke NFC-, bank- en pushacceptatie blijven buiten
deze nieuwe productiecontrole.

## 27 september 2026 — FB-1 t/m FB-5, geïsoleerd geverifieerd

Release 1.10.1 is voorbereid in `/data/FeestBouwers`. Er is uitsluitend aan deze
repository gewerkt. Testdata, credentials, TLS-certificaten en databases zijn
synthetisch. Er is niet gedeployed of gepusht; productiecontainers, `.env`,
databases, secrets en SWAG-configuratie zijn niet gebruikt of gewijzigd.

De opstelling onder `/tmp/opencode/fix20260927-feest` gebruikt een eigen
Docker-netwerk, een PostgreSQL 17-container met tmpfs-opslag en testcontainers
van maximaal 2 CPU/2 GiB met proceslimieten. De wrapper mount uitsluitend
expliciete bronmappen en configuratiebestanden read-only, nooit de repositorywortel.
Statische testbestanden staan op tmpfs. PostgreSQL gebruikt de gepinde digest uit
Compose; de testimage installeert `requirements-dev.lock` met hashcontrole.
Chromium en Ruff 0.14.0 zitten in die afzonderlijke testimage.

| Controle | Echt resultaat |
|---|---|
| Volledige Django/PostgreSQL-suite | **668 passed, 82 subtests passed**, 62 browsertests apart; 255,56 s |
| Volledige Chromium/Playwright-suite | **62 passed**, 187,33 s |
| Concurrency | Vier reset-/intrekkingsinterleavings en vier bestaande financiële interleavings; echte PostgreSQL-lockwacht waargenomen; inbegrepen in de volledige suite |
| Gunicorn/Django-logredactie | Subprocess met acht tokenroutes; na aanvullende broncontrole uitgebreid met worker-500 en HTTP-parserfout, afzonderlijk opnieuw groen: **1 passed** |
| SWAG/nginx | Twee geïsoleerde runs van de echte snippets: `nginx -t`, TLS, HTTP-redirect, 200/301/404/429/502; geen canary in enig testlog |
| Django | `check`, veilige `check --deploy`, `makemigrations --check --dry-run`, `migrate --check`: groen; geen nieuwe migraties |
| Schone database | Alle bestaande migraties t/m `uren.0048_snapshot_award_notices` toegepast; `verify_audit` groen (lege synthetische auditketen) |
| Lint/configuratie | Ruff, shellsyntax, `git diff --check`, Compose-configuratie zonder env-resolutie en `make -n swag`: groen |
| Dependencies/build | `pip check` groen; nieuwe runtime-image gebouwd, officiële SEPA-schemahashes gecontroleerd, 140 statische bestanden verzameld |

De eerste regressieruns waren bewust rood: oude autorisaties bleven geldig,
e-mailherstel liet beheergrants toe, snapshots verschenen bij no-ops,
geblokkeerde accounts werden betaald, Gunicorn logde canaries en exports misten
cacheheaders. Twee testopstellingsproblemen zijn tijdens ontwikkeling hersteld:
methodbinding bij het interleavingcheckpoint en consistente `serialized_rollback`
bij de nieuwe transactionele tests. Die mislukte opstellingen gelden niet als
bewijs van applicatiefouten. De volledige groene runs zijn daarna uitgevoerd.

### Exacte commando's en artefacten

Vanuit `/data/FeestBouwers`, met de bewaarde `run.sh`, `test_settings.py` en
`Dockerfile.test` onder de tijdelijke werkmap:

```bash
docker build --memory=2g --cpu-quota=200000 -f /tmp/opencode/fix20260927-feest/Dockerfile.test -t fix20260927-feest-test .
docker network create --label fix.owner=fix20260927-feest fix20260927-feest
docker run -d --name fix20260927-feest-pg --label fix.owner=fix20260927-feest --network fix20260927-feest --cpus 2 --memory 2g --pids-limit 128 --tmpfs /var/lib/postgresql/data:rw,size=1g -e POSTGRES_USER=fix -e POSTGRES_DB=fix -e POSTGRES_PASSWORD=synthetic-only postgres:17-alpine@sha256:18cfe3ef5e6815560c98237d6216d1e5119702fb0f3894c8785dd58b8bbe5d73

bash /tmp/opencode/fix20260927-feest/run.sh python -m pytest --ds=test_settings -p no:cacheprovider --basetemp=/work/backend-tests --junitxml=/work/backend.xml
bash /tmp/opencode/fix20260927-feest/run.sh python -m pytest --ds=test_settings -p no:cacheprovider -m e2e --basetemp=/work/browser-tests --junitxml=/work/browser.xml uren/tests/e2e
bash /tmp/opencode/fix20260927-feest/run.sh python -m pytest --ds=test_settings -p no:cacheprovider --basetemp=/work/log-final --junitxml=/work/log-final.xml uren/tests/test_request_logging.py
bash /tmp/opencode/fix20260927-feest/run.sh sh -ec 'ruff check --no-cache uren feestbouwers scripts; python manage.py check; python manage.py makemigrations --check --dry-run; python manage.py migrate --noinput; python manage.py migrate --check; python manage.py verify_audit; pip check; SECURE_COOKIES=1 SECURE_HSTS_SECONDS=31536000 SECURE_SSL_REDIRECT=1 ALLOWED_HOSTS=feestbouwers.example PASSKEY_ORIGIN=https://feestbouwers.example PASSKEY_RP_ID=feestbouwers.example python manage.py check --deploy'
python3 scripts/test_proxy_logging.py --work-dir /tmp/opencode/fix20260927-feest
python3 scripts/test_proxy_logging.py --work-dir /tmp/opencode/fix20260927-feest --image lscr.io/linuxserver/swag:latest
docker compose --env-file /dev/null --project-directory /tmp/opencode/fix20260927-feest -f /data/FeestBouwers/compose.yaml config --no-env-resolution --quiet
bash -n scripts/*.sh
make -n swag
git diff --check
docker build --memory=2g --cpu-quota=200000 -t fix20260927-feest-runtime .
```

`backend.xml`, `browser.xml` en `log-final.xml` bewaren het nieuwe testbewijs.
De proxybewijzen staan in `proxy-10iv2fey` (nginx) en `proxy-hzk71mi1` (SWAG).
De tests hebben alleen hun eigen proxycontainers/netwerken opgeruimd; ook de
eigen PostgreSQL-container en het eigen testnetwerk worden na afronding verwijderd.
Voor herhaling kunnen bovenstaande twee aanmaakcommando's opnieuw worden gebruikt.

Gebouwde runtime-image: `fix20260927-feest-runtime`,
`sha256:74e7feeaa802e912621757aa00dac60e5be47a144cb12a1e3a1c5f6c94b7ce1a`.
De volledige bestaande pushgate is niet ongewijzigd gestart: die leest de lokale
Compose-omgeving en gebruikt vaste opruimnamen zonder deze resourcegrenzen.
De relevante Django-, test-, lint- en configuratiecontroles zijn hierboven
veilig geïsoleerd uitgevoerd. Een nieuwe online advisoryscan, backup/restoreproef
en Android-build horen niet bij het hier vermelde bewijs.

### Overdracht voor uitrol

1. De centrale agent kan de normale `scripts/deploy.sh`-route gebruiken voor
   actuele backup, imagebuild, herstart en healthverificatie. Er zijn **geen
   nieuwe schema- of datamigraties** bovenop 0048 nodig en geen datareset.
2. Werk ook de drie SWAG-profielen bij met `make swag`: proxy, TLS en het nieuwe
   logprofiel. Controleer `nginx -t`, de geselecteerde HTTP/TLS-serverblokken en
   de afwezigheid van een concurrerende auto-proxyconfiguratie. Alleen een
   applicatieherstart verhelpt proxylogging niet.
3. Verifieer na uitrol met synthetische tokens dat zowel Gunicorn- als SWAG-logs
   tokenvrij blijven en dat een echte export `private, no-store` teruggeeft.
   Controleer web/worker-health, `migrate --check` en `verify_audit`.

Er is geen nieuwe hardware- of capaciteitsclaim. De containerlimieten bewijzen
geen piekcapaciteit op productiehardware. Fysieke NTAG/NFC-interactie, installatie
op telefoons, echte bankimport, SMTP-aflevering en pushdiensten zijn in deze
herstelronde niet beproefd. De bestaande Androidrelease is niet gewijzigd.

## Historisch: productie-uitrol van 19 september 2026

## Uitgevoerde uitrol

De nieuwe web-, worker- en backup-images zijn gebouwd en uitgerold. De worker is
vóór de webmigratie gestopt en daarna opnieuw gestart. Alle drie services zijn
healthy; de webcontrole met `--require-worker` slaagt. Er is geen datareset
uitgevoerd.

De auditrelease wordt rechtstreeks op `main` vastgelegd en naar de bestaande
`hdd`-remote (`/mnt/hdd/git/FeestBouwers.git`) gepubliceerd. Er is geen aparte
featurebranch of pull request in deze werkwijze. De HDD-remote is een lokale
Git-kopie en geen off-host publicatie. Controleer de actuele toestand met
`git status --short --branch` en `git rev-list --left-right --count HEAD...hdd/main`.

Toegepaste urenmigraties: `0045_audit_fixes`, `0046_nfc_key_generations`,
`0047_financial_period_exclusion` en `0048_snapshot_award_notices`.

## Back-up en migratierepetitie

Voor de migratie is met de nieuwe backupcode dit archief gemaakt:

`feestbouwers-20260919T131945Z.sql.gz.enc`

De versleutelde kopie en checksum zijn op zowel de lokale opslag als de aparte
HDD gecontroleerd. Het archief is eerst in een nieuw aangemaakte
`feestbouwers_audit_rehearsal_20260919`-database hersteld. Alle vier migraties
slaagden daar; bestaande account-, uren-, grootboek- en auditrijen en het
grootboektotaal bleven behouden. Deze tijdelijke database is daarna verwijderd.

Ook de operationele `container_verify_restore.sh` is met het echte archief
geslaagd. De productiecontrole voor configuratie, back-ups en herstelbewijs
meldt geen problemen. `check --deploy`, `migrate --check` en `verify_audit`
slagen op de bijgewerkte installatie.

## Software- en toegangscontroles

- 647 backendtests en 71 subtests, 62 browsertests en 11 Android-tests slagen.
- De vijf aanvullende reviewerblockers zijn onafhankelijk opnieuw gecontroleerd
  en gesloten; het bewijs staat in `AUDIT_FIXES.md`.
- De echte TLS/SWAG-route naar `/inloggen/` geeft 200 met beveiligingsheaders.
  `/healthz` is via de publieke route afgeschermd met 404.
- De gepubliceerde App Links bevatten het juiste releasecertificaat.

## Androidrelease

De productiebuild gebruikt `https://feestbouwers.steeghs.cc`, package
`nl.feestbouwers.nfc`, versie 1.2.0 en versionCode 3. De tests zijn ook bij deze
build uitgevoerd. De APK is met de bestaande sleutel ondertekend en via APK
Signature Scheme v3 gecontroleerd.

Gepubliceerd bestand: `private/feestbouwers-nfc-release.apk`.

SHA-256 van de APK:
`8330102e91fca2539608345af299cc02d52e52945edcd7900e10df5f7b91a618`.

Certificaat-SHA-256:
`e3c749359f6ce46f2f05e2e284fcc42d78c38c2ae7db2c4057181cb6f465fb2c`.

Het vorige bestand is behouden met suffix `.pre-audit-20260919`. De nieuwe APK
is niet op een fysiek beheertoestel geïnstalleerd. Echte NTAG-personalisatie,
onderbreking/herstel, bankimport en aflevering door de pushproviders blijven
acceptatiecontroles op de gebruikte apparatuur en diensten.

## Uitgerolde images

- Web: `sha256:4dc2b01f9f650ce2c00183994d382adcf979939034c7f6ae97cf7de6643583ed`
- Worker: `sha256:288ccc763a0579b10dc5d5799a3f817bb71ec078708a8c8e452ec7482ead224b`
- Backup: `sha256:b0bd443585de2e34168b3f1afbf4ad07ab868fb84b03dddfc0fe230cb321c7b5`

De vorige images zijn lokaal behouden met tag `pre-audit-20260919`. Een eventuele
rollback moet ook de gewijzigde schema- en financiële betekenis meenemen.
