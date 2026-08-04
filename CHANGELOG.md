# Changelog

## [1.6.1] — 2026-08-04

### Back-up-remote

- **De pre-push hook slaat de poort over voor een back-upremote.** Git geeft de
  remote-naam mee als `$1`; de hook negeerde die en draaide `gate.sh` bij élke
  push. Voor een nachtelijke kopie is dat onwerkbaar — de gate van Stemspel is
  elf stappen inclusief de volledige Playwright-suite. Het gevolg zou zijn dat
  niemand meer pusht, de kopie stil veroudert en de back-up er alleen op papier
  is: precies de storing die de off-host back-up hierboven wekenlang dood hield.
  De namen staan in `BACKUP_REMOTES` (standaard `hdd backup bundle offsite`).
  De poort bewaakt wat je publiceert; een kopie van je eigen commits heeft niets
  te bewaken.
- **Nieuw: een bare repo per project in `/mnt/hdd/git`**, bereikbaar als remote
  `hdd`, met een nachtelijke cron die pusht. Dat is een andere fysieke schijf dan
  `/data`, dus een overleden NVMe of een misgelopen `rm -rf` kost de historie
  niet meer.
- **Dit is nadrukkelijk géén off-host back-up.** Dezelfde machine, dezelfde kast.
  Het dekt schijfuitval, niet brand of diefstal. De kopie van deze machine áf
  moet er nog komen.

### De poort

- **Nieuwe stap 8: de tweede kopie.** Stap 7 draait met `BACKUP_REMOTE_ENABLED`
  uit en raakte de off-host kopie dus nooit aan. Daarom stond de gate groen
  terwijl die kopie in productie dood was. Deze stap draait met de kopie áán.
- **Drie paden, want alleen het geslaagde pad testen houdt dezelfde blinde
  vlek.** De storing zat juist in een weigering: (a) de kopie wordt gemaakt en de
  checksum klopt, (b) een niet-beschrijfbare doelmap wordt geweigerd **mét een
  leesbare melding**, (c) een doelmap op hetzelfde apparaat wordt geweigerd — een
  "tweede kopie" op dezelfde schijf is er geen. Pad (b) is de eigenlijke
  regressietest: draai je de fix in `container_backup.sh` terug naar de kale
  `test -w`, dan valt deze stap om op lege uitvoer.
- **`/remote-backups` is een tmpfs, `/backups` staat op schijf.** `df -P` draait
  binnen de container en geeft voor élke tmpfs de naam `tmpfs` terug. Stonden
  beide op `/tmp` — hier zelf een tmpfs — dan zouden ze niet uit elkaar te houden
  zijn en zou pad (a) stuklopen op de controle van (c). De werkmap komt daarom
  uit `GATE_DISK_TMP` (standaard `/var/tmp`), en de stap controleert die aanname
  hardop vóór hij begint, zodat een verkeerde opstelling niet als een kapotte
  back-up leest.
- **Stap 6 en 7 waren rood en niemand riep erover.** Ze zijn nu allebei groen; de
  gate haalt voor het eerst sinds langere tijd alle acht stappen. Dat ze konden
  blijven staan is dezelfde stille-storing-klasse als de off-host back-up: het
  gaat pas opvallen als je de poort nodig hebt.
- **Stap 6 viel om op `[Errno 30] Read-only file system: '/src/staticfiles'`.**
  `scripts/test.sh` mount de broncode read-only — terecht, een testrun hoort de
  repo niet te wijzigen — maar `STATIC_ROOT` stond hardgecodeerd op
  `BASE_DIR / "staticfiles"`, en whitenoise' manifest-storage schrijft daarheen
  bij het opzetten van een test. Álle tests faalden dus bij setup, niet op hun
  eigen inhoud. `STATIC_ROOT` is nu instelbaar via de omgeving met een
  ongewijzigde default; de testrun wijst hem naar een tmpfs buiten de mount.
  Productie en `collectstatic` bij het bouwen merken er niets van. Een tmpfs
  óver `/src/staticfiles` kan niet — die mountpoint valt binnen de read-only bind
  mount en is dus niet aan te maken. De pytest-cache staat uit
  (`-p no:cacheprovider`), anders blijft er een waarschuwing staan die echte
  waarschuwingen verstopt.
- **Stap 7 viel om op `relation "django_migrations" does not exist`.**
  `container_verify_restore.sh` bevraagt `django_migrations`, `uren_user` en
  `uren_timeentry` — het is geschreven voor een écht Django-dump — terwijl de
  gate een synthetische database met alleen `gate_rijen` opzette. De opzet maakt
  die drie tabellen nu ook aan, met rijen. Bewust nagebouwd in plaats van
  `manage.py migrate` te draaien: dat vraagt een tweede container met een
  pip-install en dat werk doet stap 6 al. Verandert de lijst met controles in de
  verifier, dan moet deze opzet mee.

## [1.6.0] — 2026-08-03

Een verse instantie in één commando, met dezelfde vorm in alle vier de repo's op
deze host.

### Verse instantie

- **Nieuw: `make reset` (`scripts/reset.sh`)** wist de instance data —
  `./data/postgres`, de complete database — en laat je met een lege installatie
  achter. Met `ARGS=--with-backups` gaat de lokale `./backups` mee. Tot nu toe
  was dit handwerk met `rm -rf`, en dat handwerk kón niet eens slagen: de
  datadirectory van Postgres is van uid 70 en staat op `0700`, en op deze host
  is er geen sudo zonder wachtwoord.
- **De off-host kopie in `BACKUP_REMOTE_PATH` blijft altijd staan**, ook met
  `--with-backups`. Dat is de laatste kopie die een vergissing hier nog kan
  repareren; die weggooien hoort een bewuste handeling met de hand te blijven.
- **`secrets/` valt nooit onder een reset.** `backup_encryption_key` weggooien
  maakt élke bestaande back-up definitief onleesbaar — een reset die de data
  wist die hij níét aanraakt, is geen reset maar dataverlies met een
  omweg. `django_secret_key`, `postgres_password` en `certs/` blijven om de
  praktische reden dat de stack er anders niet meer mee opkomt.
- **Bevestigen gaat door de projectnaam te typen, niet met `[j/N]`.** Eén
  verkeerde toets op een `[j/N]` is te goedkoop voor iets dat niet terug te
  draaien is. Het script laat eerst zien wat er weggaat, mét groottes; kan het
  een grootte niet lezen (0700), dan zegt het "onbekend" in plaats van een
  getal dat over de inhoud liegt. `--yes` slaat de vraag over voor scripts.
- **`./backups` wordt leeggemaakt, niet verwijderd.** Was de map weg, dan maakt
  Docker hem bij de volgende start opnieuw aan als root en kan de
  back-upcontainer (uid 10001) er niet meer in schrijven. De back-ups zouden dan
  stil stoppen — precies het soort storing dat je pas ontdekt als je een back-up
  nodig hebt.
- **Root-eigen paden gaan weg via een wegwerpcontainer als root**, met een image
  dat de stack zelf al gebruikt. Dus geen pull en geen internet nodig, en geen
  sudo-rechten op de host. De container ziet bewust alleen de oudermap en
  verwijdert daarbinnen één naam: een `rm -rf` met root-rechten verdient die
  grens, ook als een variabele ooit leeg blijkt. `RESET_HELPER_IMAGE=<image>`
  overschrijft de keuze.
- **Staat er geen enkel image van de stack lokaal**, dan volgt `alpine:3` als
  laatste redmiddel, en pas als ook dát niet te halen is stopt het script — met
  een melding die zegt wat je kunt doen. De eerste versie gaf die melding dóór
  als imagenaam aan `docker run` (`invalid reference format: repository name
  (library/FOUT) must be lowercase`): de foutafhandeling zat in een
  `$(...)`-aanroep, waar `exit` alleen de subshell stopt en de uitvoer gewoon
  als argument verderging. Fouten horen te stoppen, niet mee te stromen.
- **Na het stoppen wordt gecontroleerd of er nog een container `./data`
  openhoudt.** `docker compose down` geeft alleen een waarschuwing ("No resource
  found to remove for project ...") wanneer de stack onder een andere
  projectnaam draait — gestart vanuit een kopie van de repo, of met `-p`. Dat is
  geen fout, dus zonder deze controle zou het wissen daarna onder een draaiende
  Postgres gebeuren: stille corruptie in plaats van een melding. Gecontroleerd
  wordt niet de projectnaam maar wie de map openhoudt; dat is naam-onafhankelijk
  en de melding noemt de containers die eerst weg moeten.
- **Aan het eind vraagt het script of de stack meteen weer omhoog moet.**
  Bij ja bouwt `manage.py migrate` het schema opnieuw op en maakt
  `ensure_initial_admin` de beheerder aan.

### Reverse proxy

- **SWAG staat op 172.30.1.10.** Het gedeelde netwerk `data_default` is verhuisd
  van `172.10.0.0/16` naar `172.30.0.0/16`. `TRUSTED_PROXY_IPS` is bijgewerkt in
  `.env.example` en op beide plekken in `docs/DEPLOY.md`. Bleef het oude adres
  staan, dan telde Django het proxy-IP als client-IP en viel iedere bezoeker in
  dezelfde rate-limit-bucket.

### Back-up

- **`deploy.sh` maakte geen back-up bij een stilstaande stack.** Stap 2 deed
  `docker compose exec -T backup`, en dat vereist een draaiende container. Bij
  een koude start bestaat die niet en stierf de deploy op `service "backup" is
  not running` — precies waar een back-up vóór de migratie het hardst telt. Nu
  `run --rm`, dat de db meestart via `depends_on` en zichzelf opruimt. Stemspel
  deed het al zo.
- **De off-host kopie had nog nooit gedraaid.** [1.5.0] hieronder meldt dat
  `./backups` én de externe kopie zijn omgezet naar 10001:10001, maar
  `/mnt/hdd/FeestBouwers_backup` bleef van uid 1000 met `0775`. De
  back-upcontainer draait als 10001, dus daarvoor golden alleen de other-bits
  (`r-x`) en ontbrak schrijfrecht. De map was leeg en `/backups/.last-success`
  bestond niet. Inmiddels omgezet; er staan twee geverifieerde kopieën en de
  healthcheck van de back-upcontainer is voor het eerst groen.
- **Die storing was onzichtbaar, en dat was het echte probleem.**
  `.last-success` wordt pas ná de remote-stap aangeraakt, dus de healthcheck kon
  nooit groen worden — er was geen verschil te zien tussen "nooit gelukt" en
  "nog niet gelukt". De lokale versleutelde back-ups werden wél geschreven; die
  stap zit vóór de kopie.
- **`container_backup.sh` brak stil af op die rechtencontrole.** De twee
  controles op `/remote-backups` stonden er als kale `test`. Faalt zo'n test,
  dan schrijft hij niets en breekt `set -e` het script af met exit 1 — de
  aanroeper meldt enkel dat de back-up mislukt is en je zoekt de oorzaak in de
  database. Beide melden nu wat er mis is; de tweede drukt uid, eigenaar en
  modus af en noemt de twee uitwegen.
- **Het comment in `compose.yaml` noemt nu ook `BACKUP_REMOTE_PATH`.** De
  eenmalige `sudo chown 10001:10001` stond er alleen voor `./backups`. Dat het
  externe pad dezelfde behandeling nodig heeft stond nergens, en dat is precies
  waarom het is overgeslagen.

## [1.5.0] — 2026-08-01

Opschoning en gelijktrekken met de andere drie projecten op deze host.

### Back-ups

- **De back-upcontainer draait niet meer als root**, maar als uid 10001 — de
  `app`-gebruiker uit de Dockerfile, dezelfde die de secrets bezit. De andere
  projecten doen dit al.
  De back-upmappen zijn mee omgezet naar 10001:10001 — zowel `./backups` als de
  externe kopie, die allebei van root waren. Op een andere host is dat eenmalig
  `sudo chown -R 10001:10001 ./backups` vóór de eerste `make deploy`.
- **`backup_retention.py` neemt de naamprefix als argument**, zodat het bestand
  gedeeld kan worden met Stemspel. De regex dekt nu ook `.tar.gz` en `.db.gz`.
  Er is een test bij die bewijst dat back-ups van een ánder project in dezelfde
  map met rust worden gelaten.
- **`backup_crypto.py` is gedeeld met Stemspel** en byte-identiek. Het
  formaatmerk `FBACKUP1` is bewust ongewijzigd gebleven: bestaande back-ups
  moeten terug te zetten blijven.

### Testen

- **`scripts/test.sh`** bevat de wegwerp-Postgres-opstelling die eerst alleen in
  de gate stond. `make test` en de gate draaien nu gegarandeerd hetzelfde, zodat
  er maar één plek is die kan afwijken van "raak nooit de productiedatabase".
- **De gate heeft er twee stappen bij**: de digestcontrole en een volledige
  back-up-met-herstelronde op een wegwerpdatabase.
- **De wachtlussen op een wegwerp-Postgres gebruiken geen `pg_isready` meer.**
  Die slaagt ook tegen de tijdelijke server die Postgres tijdens het
  initialiseren opzet; de echte herstart daarna gooit de eerste verbinding weg,
  waarna de gate faalt op een race in plaats van op de code.

### Externe back-upkopie verhuisd

`BACKUP_REMOTE_PATH` wijst van `/mnt/hdd/Data_backups/FeestBouwers` naar
`/mnt/hdd/FeestBouwers_backup`. De bestaande 18 back-ups zijn meeverhuisd en hun
checksums zijn op de nieuwe plek nagelopen; de oude map is daarna verwijderd. De
nieuwe map staat op 10001:10001 met modus 0700, gelijk aan de lokale back-upmap.

Nog steeds een ander opslagapparaat dan `./backups` (sda1 tegenover nvme0n1p2),
wat `container_backup.sh` ook afdwingt: een tweede kopie op dezelfde schijf
beschermt nergens tegen.

### Let op bij de volgende Postgres-upgrade

De back-upcontainer haalt `postgresql-client` uit Debian en dat is nu versie 17,
gelijk aan de server. Zodra die twee uiteenlopen schrijft `pg_dump` regels die de
server niet kent (`SET transaction_timeout = 0;` bij een client 17 tegen een
server 16), en dan weigert de restore. Stemspel liep hier tegenaan; daar draait
het back-upimage daarom op hetzelfde Postgres-image als de database. Overweeg
diezelfde stap hier bij de volgende versiesprong.

### Gedeeld met de andere drie projecten op deze host

- **CI verwijderd.** De GitHub-workflows en de Renovate-configuratie draaiden
  nergens: geen van de vier repo's heeft een remote. Ze wekten wel de indruk dat
  er ergens gecontroleerd werd. `scripts/gate.sh` is nu de enige poort — inclusief
  de controle of de gepinde image-digests nog bij hun tag horen, het werk dat
  Renovate zou doen.
- **De gate heeft overal dezelfde vorm.** Stap 1 is `compose-config`, stap 2
  `image-digests`, stap 3 `gedeelde bestanden`, daarna de eigen controles van het
  project, en als laatste altijd back-up mét herstel. Het slotoordeel is overal
  hetzelfde blok.
- **De digestcontrole kijkt naar álle images**, niet alleen naar de eerste
  `FROM`. De lijst komt uit `git ls-files`, zodat een Dockerfile in een submap
  (zoals `server/Dockerfile`) niet meer buiten beeld valt. Een image dat helemaal
  niet op digest gepind is, valt nu ook op.
- **Nieuwe stap: gedeelde bestanden.** Bestanden die bewust identiek zijn aan die
  in een buurrepo worden byte-voor-byte vergeleken. Een kopie die stilletjes
  uiteenloopt is erger dan geen kopie: de ene repo krijgt een fix, de andere niet,
  en dat merk je pas als een herstel faalt. Staan de buurrepo's er niet naast, dan
  slaat de stap over.
- **`make test`, `make lint` en `make clean` bestaan nu in alle vier**, naast de
  bestaande targets. `make down` ruimt overal wezen op (`--remove-orphans`).
- **De `.gitignore` heeft overal dezelfde kop** met de gedeelde regels; daaronder
  staat alleen nog wat echt bij dit project hoort.

---

## [1.4.0] — 2026-07-28

Alle vier de projecten op deze host zijn gelijkgetrokken in bediening en
deployment. Wat er in dit project veranderde:

- **Ingress via SWAG.** De app publiceert geen hostpoort meer en hangt aan het
  gedeelde netwerk `data_default`. De proxy-conf in `deploy/swag/` is leidend;
  het label staat op `swag=disable` omdat swag-auto-proxy anders een eigen conf
  genereert die nginx eerder laadt, waardoor de handgeschreven versie stil
  genegeerd wordt. Plaatsen met `make swag`.
- **Eigen TLS-profiel** naast de proxy-conf, zodat de security-headers van de
  applicatie niet door SWAGs algemene profiel worden overschreven.
- **`/healthz`** als uniform health-pad in alle vier de projecten, met een 404
  op de proxy zodat de probe niet vanaf internet te bevragen is.
- **Databases op een eigen netwerk**, niet op `data_default`: daar draaien
  tientallen andere containers.
- **`make`-targets** met overal dezelfde namen: `up`, `down`, `ps`, `logs`,
  `gate`, `hooks`, `backup`, `restore`, `swag`, `deploy`.
- **`scripts/gate.sh` + pre-push hook.** Deze repo heeft geen remote, dus de
  GitHub-workflows draaien nergens; de hook is de enige plek waar de poort
  daadwerkelijk afgaat.
- **Logrotatie** via de `local`-driver met dezelfde grenzen als de andere
  projecten, en base-images op digest gepind.

- **`TRUSTED_PROXY_IPS`** wijst nu naar het adres van SWAG op het gedeelde
  netwerk in plaats van de gateway van de eigen bridge; anders telde Django het
  proxy-IP als client-IP en viel iedereen in dezelfde rate-limit-bucket.

