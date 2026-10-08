#!/usr/bin/env bash
# scripts/gate.sh — de poort die vóór een push moet slagen.
#
# Er draait geen CI. Dit script is de enige poort, via de pre-push hook uit
# scripts/install-hooks.sh. Alles gebeurt in Docker, zodat er niets op de host
# geïnstalleerd hoeft te zijn.
#
# De remote `hdd` is een back-upkopie op een tweede schijf, geen publicatie. De
# hook slaat de poort daar bewust over; zie scripts/install-hooks.sh.
#
# Stappen (een fout stopt de gate niet — alle uitkomsten worden verzameld):
#   1. compose      compose.yaml is geldig
#   2. digest       elke image staat op een digest (verschoven tag = opmerking)
#   3. gedeeld      de gedeelde bestanden lopen niet uiteen met de buurrepo's
#   4. ruff         dezelfde vastgezette versie als bij `make lint`
#   5. django       manage.py check, check --deploy en migratiecontrole
#   6. tests        pytest tegen een wegwerp-Postgres
#   7. backup       back-up maken én terugzetten uit die back-up
#   8. tweede kopie de off-host kopie: geslaagd pad én de twee weigeringen
#   9. cve          de gepinde afhankelijkheden tegen de advisorydatabase
#
# BEWUST NIET HIER: de Playwright- en Android-jobs. Die duren minuten en horen
# bij een bewuste release, niet bij elke push. Draai ze handmatig.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Uit de bron gelezen in plaats van hier herhaald.
#
# Deze twee stonden als letterlijke digest in vier respectievelijk drie
# bestanden, die met de hand gelijk moesten blijven. Dat gaat een keer mis, en
# dan bouwt de poort op een ander image dan de stack — precies het verschil dat
# niemand ziet, want beide regels zien er op zichzelf goed uit. Nu is er één
# plek per image: het Dockerfile en compose.yaml.
#
# Wat overblijft is Dockerfile tegenover Dockerfile.backup; die kunnen elkaar
# niet lezen. Stap 2 van deze poort bewaakt dat en blokkeert zodra dezelfde tag
# er op twee verschillende digests staat.
PY_IMAGE="$(awk '/^FROM /{print $2; exit}' "$ROOT/Dockerfile")"
PG_IMAGE="$(awk '/^[[:space:]]*image:[[:space:]]*postgres:/{print $2; exit}' "$ROOT/compose.yaml")"
[ -n "$PY_IMAGE" ] || { echo "geen FROM-regel in Dockerfile"; exit 1; }
[ -n "$PG_IMAGE" ] || { echo "geen postgres-image in compose.yaml"; exit 1; }

# Bestanden die byte-identiek horen te zijn aan die in de genoemde buurrepo's.
declare -A GEDEELD=(
  ["scripts/install-hooks.sh"]="Stemspel LiveTrack People-counter HAEMS"
  ["scripts/backup_crypto.py"]="Stemspel"
  ["scripts/backup_retention.py"]="Stemspel"
)

declare -a STEPS RESULTS
LOGDIR="$(mktemp -d)"
say() { echo; echo "==> $*"; }

# Drie uitkomsten in plaats van twee. Een stap die slaagt maar iets gezien heeft
# wat je hoort te weten schrijft een regel die met `LET OP:` begint; die haalt de
# push niet onderuit maar staat wel in het slotoordeel. Zonder dat onderscheid
# moest elke waarneming kiezen tussen blokkeren en verzwijgen, en dan wordt
# blokkeren de gewoonte — waarna je `--no-verify` gaat typen en de poort niets
# meer bewaakt.
run_step() {
  local name="$1"; shift
  say "$name"
  local log="$LOGDIR/${name// /_}.log"
  if "$@" >"$log" 2>&1; then
    if grep -q '^LET OP:' "$log"; then
      STEPS+=("$name"); RESULTS+=("LET OP")
      echo "    PASS, met opmerking:"
      grep '^LET OP:' "$log" | sed 's/^/    | /'
    else
      STEPS+=("$name"); RESULTS+=("PASS"); echo "    PASS"
    fi
  else
    STEPS+=("$name"); RESULTS+=("FAIL")
    echo "    FAIL — laatste 25 regels ($log):"
    tail -25 "$log" | sed 's/^/    | /'
  fi
}

check_compose() {
  docker compose -f compose.yaml config >/dev/null
}

# Alle externe images die deze repo gebruikt, met hun gepinde digest. Via
# `git ls-files` in plaats van een glob: Dockerfiles staan niet overal in de
# wortel (LiveTrack heeft er een in server/), en zo blijft genegeerde rommel
# buiten beeld. Een `FROM` zonder `:` of `/` is een buildfase binnen hetzelfde
# Dockerfile, geen image.
image_refs() {
  {
    git ls-files -z '*Dockerfile' '*Dockerfile.*' 2>/dev/null \
      | xargs -0 -r grep -hoE '^FROM +[^ ]+' 2>/dev/null \
      | awk '{print $2}' | grep -E '[:/]'
    git ls-files -z 'compose*.yaml' 'compose*.yml' 'docker-compose*.yaml' 'docker-compose*.yml' 2>/dev/null \
      | xargs -0 -r grep -hoE '^[[:space:]]*image: +[^ ]+' 2>/dev/null \
      | awk '{print $2}'
  } | sort -u
}

# Een gepinde digest beschermt alleen zolang iemand hem bijwerkt. Er is geen bot
# die dat doet, dus deze stap kijkt of de pin nog bij de tag hoort. Geen netwerk?
# Dan overslaan in plaats van rood: offline is geen defect.
#
# Twee soorten bevinding, en het verschil bepaalt of de push doorgaat:
#
#   NIET GEPIND blokkeert. Dat is een fout in wat je op het punt staat te pushen:
#   vanaf dat moment kan een herpublicatie van de tag ongemerkt iets anders
#   bouwen, en dat is precies waar het pinnen voor is.
#
#   VERSCHOVEN waarschuwt. Dat is geen fout in je commit maar onderhoud dat
#   klaarstaat: upstream heeft opnieuw gebouwd, meestal voor securitypatches.
#   Het stond aanvankelijk op blokkeren, en dat bleek onhoudbaar — deze images
#   worden dagelijks herbouwd, dus stond de poort op de meeste dagen rood zonder
#   dat er iets mis was met de code. Een poort die standaard rood staat leert je
#   hem overslaan; dan bewaakt hij ook het gepinde geval niet meer.
#
# Bijwerken hoort samen te gaan met opnieuw bouwen en uitrollen. Alleen de
# FROM-regel wijzigen laat de repo een digest noemen die niet is wat er draait.
check_digest() {
  local refs; refs="$(image_refs)"
  [ -n "$refs" ] || { echo "geen images gevonden om te controleren"; return 1; }
  local ongepind=0 verschoven=0 tegenstrijdig=0 geremd=0 ref pinned current

  # Eén tag, één digest. Twee bestanden die dezelfde tag op een ándere digest
  # pinnen is geen upstream-verschuiving maar een tegenspraak binnen deze repo:
  # dan bouwt de ene helft van de stack op iets anders dan de andere. Dat is
  # precies het soort verschil dat niemand opmerkt, want beide regels zien er op
  # zichzelf goed uit. Blokkeert daarom wél, in tegenstelling tot een verschoven
  # tag.
  local dubbel tag
  dubbel="$(printf '%s\n' "$refs" | grep '@' | sed 's/@.*//' | sort | uniq -d)"
  while IFS= read -r tag; do
    [ -n "$tag" ] || continue
    echo "  $tag: verschillende digests binnen deze repo:"
    printf '%s\n' "$refs" | awk -v t="$tag" 'index($0, t "@") == 1' | sed 's/^/    /'
    tegenstrijdig=1
  done <<< "$dubbel"
  while IFS= read -r ref; do
    [ -n "$ref" ] || continue
    pinned="${ref#*@}"
    if [ "$pinned" = "$ref" ]; then
      echo "  $ref: NIET op digest gepind"
      ongepind=1
      continue
    fi
    # Stderr meepakken: het verschil tussen "geen netwerk" en "je zit tegen de
    # rate limit" staat daarin, en die twee vragen om iets heel anders. Offline
    # is geen defect en blijft stil; een 429 hoort je wél te bereiken, want dan
    # is de controle níét uitgevoerd terwijl de stap er groen uitziet.
    local uitvoer
    if ! uitvoer="$(timeout 60 docker buildx imagetools inspect "${ref%@*}" --format '{{.Manifest.Digest}}' 2>&1)"; then
      case "$uitvoer" in
        *429*|*"Too Many Requests"*|*toomanyrequests*)
          echo "LET OP: ${ref%@*} is NIET gecontroleerd — Docker Hub antwoordt met 429"
          geremd=1 ;;
        *)
          echo "  ${ref%@*}: registry niet bereikbaar — overgeslagen" ;;
      esac
      continue
    fi
    current="$uitvoer"
    if [ "$pinned" != "$current" ]; then
      echo "LET OP: ${ref%@*} is verschoven — tag staat op $current, gepind is $pinned"
      verschoven=1
    else
      echo "  ${ref%@*}: actueel"
    fi
  done <<< "$refs"

  if [ "$tegenstrijdig" -ne 0 ]; then
    echo "Trek die digests gelijk; één tag hoort in deze repo één image te zijn."
    return 1
  fi
  if [ "$ongepind" -ne 0 ]; then
    echo "Zet elke image op een digest; een tag alleen zegt niets over wat je bouwt."
    return 1
  fi
  if [ "$verschoven" -ne 0 ]; then
    echo "LET OP: bijwerken doe je met de FROM-regel én 'make up', zodat de repo"
    echo "LET OP: blijft zeggen wat er werkelijk draait. Geen haast; dit blokkeert niets."
  fi
  if [ "$geremd" -ne 0 ]; then
    echo "LET OP: deze stap is hierboven niet volledig uitgevoerd. Wacht even, of"
    echo "LET OP: meld je aan met 'docker login' — een overgeslagen controle ziet"
    echo "LET OP: er precies hetzelfde uit als een geslaagde."
  fi
  return 0
}

# Bestanden die bewust identiek zijn aan die in een ander project op deze host.
# Een kopie die stilletjes uiteenloopt is erger dan geen kopie: de ene repo
# krijgt een fix, de andere niet, en dat merk je pas als een herstel faalt.
# Staan de buurrepo's er niet naast, dan slaat deze stap over.
check_shared() {
  local basis; basis="$(dirname "$ROOT")"
  local gevonden=0 afwijkend=0 bestand buur pad
  for bestand in "${!GEDEELD[@]}"; do
    for buur in ${GEDEELD[$bestand]}; do
      pad="$basis/$buur/$bestand"
      [ -d "$basis/$buur" ] || continue
      gevonden=1
      if [ ! -f "$pad" ]; then
        echo "  $bestand ontbreekt in $buur"; afwijkend=1; continue
      fi
      if cmp -s "$bestand" "$pad"; then
        echo "  $bestand == $buur"
      else
        echo "  $bestand WIJKT AF van $buur"; afwijkend=1
      fi
    done
  done
  [ "$gevonden" -eq 1 ] || { echo "geen buurrepo's gevonden — kopiecontrole overgeslagen"; return 0; }
  [ "$afwijkend" -eq 0 ] || {
    echo "Werk beide kopieën bij; een gedeeld bestand hoort byte-identiek te zijn."
    return 1
  }
}

check_ruff() {
  # Versie bewust vastgezet: een nieuwere ruff mag deze poort niet laten
  # omvallen op regels die er gisteren nog niet waren.
  # --no-cache: de broncode is read-only gemount, dus ruff kan er geen
  # .ruff_cache neerzetten. Zonder deze vlag faalt hij daarop in plaats van op
  # de code.
  docker run --rm -v "$ROOT":/src:ro -w /src "$PY_IMAGE" sh -ec '
    pip install -q ruff==0.14.0
    ruff check --no-cache .'
}

check_django() {
  docker run --rm -v "$ROOT":/src:ro -w /src \
    -e DJANGO_SECRET_KEY=gate-only-key-that-is-long-random-and-never-used-in-production \
    -e NFC_MASTER_KEY=0000000000000000000000000000000000000000000000000000000000000000 \
    -e ALLOWED_HOSTS=production.example \
    -e PASSKEY_ORIGIN=https://production.example \
    -e PASSKEY_RP_ID=production.example \
    -e SECURE_COOKIES=1 -e SECURE_HSTS_SECONDS=31536000 -e SECURE_SSL_REDIRECT=1 \
    "$PY_IMAGE" sh -ec '
      pip install -q --require-hashes -r requirements-dev.lock
      python manage.py check
      python manage.py check --deploy
      python manage.py makemigrations --check --dry-run'
}

# De pytest-suite draait tegen een wegwerp-Postgres. Die opstelling staat in
# scripts/test.sh, zodat `make test` en deze stap gegarandeerd hetzelfde doen —
# en er maar één plek is die kan afwijken van "raak nooit de productiedatabase".
check_tests() {
  bash scripts/test.sh
}

# Een back-up die niet terug te zetten is, is geen back-up. Deze stap maakt er
# een van een wegwerpdatabase en zet hem terug in een tweede wegwerpdatabase.
check_backup() (
  # Bewust een subshell (ronde haken): de opruim-trap hoort dan bij déze shell.
  # Een `trap ... RETURN` in een gewone functie is niet function-local en zou bij
  # de volgende functie-return opnieuw afgaan, met een lege $work onder `set -u`.
  set -e
  work="$(mktemp -d)"
  net="feestbouwers-gate-backup-net"
  pg="feestbouwers-gate-backup-pg"
  opruimen() {
    docker rm -f "$pg" >/dev/null 2>&1 || true
    docker network rm "$net" >/dev/null 2>&1 || true
    rm -rf "$work"
  }
  trap opruimen EXIT
  opruimen
  mkdir -p "$work/backups" "$work/secrets"
  openssl rand -hex 32 > "$work/secrets/backup_encryption_key"
  echo "gate-only-password" > "$work/secrets/postgres_password"

  docker network create "$net" >/dev/null
  docker run -d --rm --name "$pg" --network "$net" \
    -e POSTGRES_DB=feestbouwers_gate -e POSTGRES_USER=feestbouwers \
    -e POSTGRES_PASSWORD=gate-only-password "$PG_IMAGE" >/dev/null
  # Niet op pg_isready wachten: die slaagt ook tegen de tijdelijke server die
  # postgres tijdens het initialiseren opzet, waarna de echte herstart de eerste
  # verbinding weggooit. Wachten op een query die het echt doet.
  for _ in $(seq 1 60); do
    docker exec "$pg" psql -U feestbouwers -d feestbouwers_gate -tAc "SELECT 1" >/dev/null 2>&1 && break
    sleep 1
  done
  # gate_rijen bewijst dat de gegevens de reis dump → versleutelen → ontsleutelen
  # → laden overleven. De drie tabellen daarnaast zijn er omdat
  # container_verify_restore.sh ze bevraagt: die verifier is geschreven voor een
  # écht Django-dump en viel op deze synthetische database om met
  # `relation "django_migrations" does not exist`. Daardoor was stap 7 rood
  # zonder dat er iets mis was met de back-up.
  #
  # Bewust de tabellen nabouwen en niet `manage.py migrate` draaien: dat vraagt
  # een pip-install van requirements-dev.lock in een tweede container, en dat is
  # precies het werk dat stap 6 al doet. Deze stap gaat over de back-upketen, niet
  # over het schema.
  #
  # LET OP: verandert de lijst met controles in container_verify_restore.sh, dan
  # moet deze opzet mee. Dat is de prijs van een snelle stap.
  docker exec "$pg" psql -U feestbouwers -d feestbouwers_gate -q -v ON_ERROR_STOP=1 \
    -c "CREATE TABLE gate_rijen (id serial PRIMARY KEY, n int);" \
    -c "INSERT INTO gate_rijen (n) SELECT generate_series(1, 100);" \
    -c "CREATE TABLE django_migrations (id serial PRIMARY KEY, app text NOT NULL, name text NOT NULL, applied timestamptz NOT NULL DEFAULT now());" \
    -c "INSERT INTO django_migrations (app, name) VALUES ('uren', '0001_initial'), ('uren', '0002_gate');" \
    -c "CREATE TABLE uren_user (id serial PRIMARY KEY, username text UNIQUE NOT NULL);" \
    -c "INSERT INTO uren_user (username) VALUES ('gate-beheerder'), ('gate-vrijwilliger');" \
    -c "CREATE TABLE uren_timeentry (id serial PRIMARY KEY, user_id int NOT NULL REFERENCES uren_user(id), minuten int NOT NULL);" \
    -c "INSERT INTO uren_timeentry (user_id, minuten) SELECT 1, generate_series(1, 5);"

  docker build -q -f Dockerfile.backup -t feestbouwers-gate-backup . >/dev/null
  docker run --rm --network "$net" \
    -u "$(id -u):$(id -g)" \
    -v "$work/backups":/backups \
    -v "$work/secrets/backup_encryption_key":/run/secrets/backup_encryption_key:ro \
    -v "$work/secrets/postgres_password":/run/secrets/postgres_password:ro \
    -e POSTGRES_HOST="$pg" -e POSTGRES_USER=feestbouwers -e POSTGRES_DB=feestbouwers_gate \
    feestbouwers-gate-backup /app/scripts/container_backup.sh

  archive="$(basename "$(ls "$work"/backups/feestbouwers-*.enc | head -1)")"
  ( cd "$work/backups" && sha256sum -c "$archive.sha256" )

  docker run --rm --network "$net" \
    -u "$(id -u):$(id -g)" \
    -v "$work/backups":/backups \
    -v "$work/secrets/backup_encryption_key":/run/secrets/backup_encryption_key:ro \
    -v "$work/secrets/postgres_password":/run/secrets/postgres_password:ro \
    -e POSTGRES_HOST="$pg" -e POSTGRES_USER=feestbouwers -e POSTGRES_DB=feestbouwers_gate \
    feestbouwers-gate-backup /app/scripts/container_verify_restore.sh "/backups/$archive"
)

# Stap 7 draait met BACKUP_REMOTE_ENABLED uit en raakt de tweede kopie dus niet.
# Daardoor stond de gate wekenlang groen terwijl de off-host kopie in productie
# dood was: de map was van uid 1000, de container draait als 10001, `test -w`
# faalde, en dat faalde zonder één teken uitvoer. Deze stap dekt precies dat gat.
#
# Drie paden, want alleen het geslaagde pad testen zou dezelfde blinde vlek
# houden — de storing zat juist in een weigering:
#   a. de kopie wordt gemaakt en klopt
#   b. een niet-beschrijfbare doelmap wordt geweigerd MÉT een leesbare melding
#   c. een doelmap op hetzelfde apparaat wordt geweigerd (een "tweede kopie" op
#      dezelfde schijf is er geen)
#
# /remote-backups is een tmpfs: `df -P` draait binnen de container, en alleen zo
# is het apparaat gegarandeerd een ander dan dat van de bind mount op /backups.
# Een named volume zou op dezelfde host-filesystem kunnen landen en dan zou pad
# (a) op de controle van (c) stuklopen.
check_backup_remote() (
  set -e
  # /backups moet hier op een ECHTE schijf staan en niet onder /tmp: dat is op
  # deze host een tmpfs, en `df -P` geeft voor élke tmpfs de naam "tmpfs" terug.
  # Twee tmpfs'en zijn dan niet uit elkaar te houden, en pad (a) zou stuklopen op
  # de controle van (c) — de kopie zou lijken op hetzelfde apparaat te staan
  # terwijl er niets mis is. GATE_DISK_TMP wijst naar een map op schijf.
  GATE_DISK_TMP="${GATE_DISK_TMP:-/var/tmp}"
  work="$(mktemp -d -p "$GATE_DISK_TMP")"
  net="feestbouwers-gate-remote-net"
  pg="feestbouwers-gate-remote-pg"
  opruimen() {
    docker rm -f "$pg" >/dev/null 2>&1 || true
    docker network rm "$net" >/dev/null 2>&1 || true
    rm -rf "$work"
  }
  trap opruimen EXIT
  opruimen
  mkdir -p "$work/backups" "$work/secrets" "$work/alleen-lezen" "$work/zelfde-apparaat"
  openssl rand -hex 32 > "$work/secrets/backup_encryption_key"
  echo "gate-only-password" > "$work/secrets/postgres_password"

  docker network create "$net" >/dev/null
  docker run -d --rm --name "$pg" --network "$net" \
    -e POSTGRES_DB=feestbouwers_gate -e POSTGRES_USER=feestbouwers \
    -e POSTGRES_PASSWORD=gate-only-password "$PG_IMAGE" >/dev/null
  for _ in $(seq 1 60); do
    docker exec "$pg" psql -U feestbouwers -d feestbouwers_gate -tAc "SELECT 1" >/dev/null 2>&1 && break
    sleep 1
  done
  docker exec "$pg" psql -U feestbouwers -d feestbouwers_gate -q -v ON_ERROR_STOP=1 \
    -c "CREATE TABLE gate_rijen (id serial PRIMARY KEY, n int);" \
    -c "INSERT INTO gate_rijen (n) SELECT generate_series(1, 100);"

  docker build -q -f Dockerfile.backup -t feestbouwers-gate-backup . >/dev/null

  # De aanname onder pad (a) hardop controleren. Klopt zij niet, dan zou (a)
  # falen op de controle van (c) en zoek je de fout in de back-up terwijl er
  # alleen iets mis is met de opstelling van de gate zelf.
  apparaten="$(docker run --rm -u "$(id -u):$(id -g)" \
    -v "$work/backups":/backups --tmpfs /remote-backups:rw,mode=1777 \
    --entrypoint sh feestbouwers-gate-backup -c \
    'echo "$(df -P /backups | awk "NR == 2 {print \$1}") $(df -P /remote-backups | awk "NR == 2 {print \$1}")"')"
  set -- $apparaten
  if [ "$1" = "$2" ]; then
    echo "opstelling klopt niet: /backups en /remote-backups melden hetzelfde apparaat ($1)."
    echo "GATE_DISK_TMP=$GATE_DISK_TMP ligt kennelijk op een tmpfs; wijs hem naar een map op schijf."
    exit 1
  fi
  echo "apparaten verschillen: /backups=$1, /remote-backups=$2"

  draai() {
    # $1 = extra mount-argumenten (als één string), rest = niets. Geeft de
    # uitvoer door en laat de exitcode aan de aanroeper.
    docker run --rm --network "$net" \
      -u "$(id -u):$(id -g)" \
      -v "$work/backups":/backups \
      -v "$work/secrets/backup_encryption_key":/run/secrets/backup_encryption_key:ro \
      -v "$work/secrets/postgres_password":/run/secrets/postgres_password:ro \
      -e POSTGRES_HOST="$pg" -e POSTGRES_USER=feestbouwers -e POSTGRES_DB=feestbouwers_gate \
      -e BACKUP_REMOTE_ENABLED=1 \
      $1 \
      --entrypoint sh feestbouwers-gate-backup -c "$2"
  }

  # --- a. het geslaagde pad ---------------------------------------------------
  # Verifiëren moet binnen dezelfde container: een tmpfs verdwijnt als hij stopt.
  echo "a. kopie naar een schrijfbare tweede map"
  draai "--tmpfs /remote-backups:rw,mode=1777" '
    set -e
    /app/scripts/container_backup.sh
    ls /remote-backups/feestbouwers-*.enc >/dev/null 2>&1 || { echo "geen kopie in /remote-backups"; exit 1; }
    cd /remote-backups && sha256sum -c ./*.sha256
  '
  test -f "$work/backups/.last-success" || {
    echo "  .last-success ontbreekt terwijl de ronde slaagde"
    exit 1
  }
  echo "  kopie gemaakt en checksum geverifieerd"

  # --- b. niet-beschrijfbare doelmap ------------------------------------------
  # Dit is de storing zelf. Niet alleen dát hij faalt telt, maar dat hij het
  # ZEGT: de kale `test -w` brak af zonder uitvoer, en daardoor zocht iedereen
  # de oorzaak in de database in plaats van in de rechten.
  echo "b. niet-beschrijfbare tweede map wordt geweigerd"
  uit="$(draai "-v $work/alleen-lezen:/remote-backups:ro" '/app/scripts/container_backup.sh' 2>&1)" && rc=0 || rc=$?
  [ "$rc" -ne 0 ] || { echo "  de back-up slaagde terwijl /remote-backups niet beschrijfbaar is"; exit 1; }
  case "$uit" in
    *"niet beschrijfbaar"*) echo "  geweigerd met een leesbare melding" ;;
    *) echo "  faalde zonder bruikbare melding — dat was juist de bug:"; echo "$uit" | sed 's/^/    | /'; exit 1 ;;
  esac

  # --- c. doelmap op hetzelfde apparaat ---------------------------------------
  echo "c. tweede map op hetzelfde apparaat wordt geweigerd"
  uit="$(draai "-v $work/zelfde-apparaat:/remote-backups" '/app/scripts/container_backup.sh' 2>&1)" && rc=0 || rc=$?
  [ "$rc" -ne 0 ] || { echo "  de back-up slaagde terwijl de kopie op hetzelfde apparaat staat"; exit 1; }
  case "$uit" in
    *"afzonderlijk opslagapparaat"*) echo "  geweigerd met een leesbare melding" ;;
    *) echo "  faalde zonder bruikbare melding:"; echo "$uit" | sed 's/^/    | /'; exit 1 ;;
  esac
)

# Stap 2 bewaakt de image-digests, maar niets bewaakte de Python-kant. Drie
# advisories op `cryptography` stonden maandenlang in requirements.lock zonder
# dat iets erover riep; ze werden bij een handmatige audit gevonden. Deze stap
# stelt dezelfde vraag automatisch.
#
# `--no-deps`: uv heeft de volledige afhankelijkhedenboom al opgelost, dus het
# lockbestand ís de lijst. Zonder die vlag zou pip-audit opnieuw gaan resolven
# en daarbij versies buiten de lock meenemen — dan controleer je iets anders dan
# wat je installeert.
#
# Geen netwerk? Overslaan in plaats van rood, net als bij de digeststap: offline
# is geen defect. Een echte bevinding geeft exitcode 1 en dus wél rood.
check_cve() {
  docker run --rm -v "$ROOT":/src:ro -w /src -e HOME=/tmp "$PY_IMAGE" sh -ec '
    pip install -q --user pip-audit==2.10.1 2>/dev/null
    export PATH=/tmp/.local/bin:$PATH
    for lock in requirements.lock requirements-dev.lock requirements-backup.lock; do
      echo "== $lock"
      if ! uitvoer="$(pip-audit --no-deps --progress-spinner off -r "$lock" 2>&1)"; then
        case "$uitvoer" in
          *"Temporary failure in name resolution"*|*"Connection refused"*|*"Max retries exceeded"*|*"Network is unreachable"*)
            echo "   advisorydatabase niet bereikbaar — overgeslagen" ;;
          *) echo "$uitvoer"; exit 1 ;;
        esac
      else
        echo "$uitvoer"
      fi
    done
    # Django kondigt securityreleases aan in zijn release-notes, en de
    # advisorydatabase loopt daar soms dagen op achter. Op 8 oktober 2026 stond
    # deze stap groen terwijl 5.2.18 al twee dagen uit was. Daarom ook kijken of
    # er in dezelfde reeks een nieuwere patch is; dat is een opmerking, geen
    # blokkade, want het kan net zo goed een gewone bugfix zijn.
    python3 - <<"PY"
import json, re, urllib.request
pin = None
for regel in open("requirements.txt", encoding="utf-8"):
    m = re.match(r"(?i)django==(\d+)\.(\d+)\.(\d+)\s*$", regel.strip())
    if m:
        pin = tuple(int(x) for x in m.groups())
if pin is None:
    raise SystemExit(0)
try:
    with urllib.request.urlopen("https://pypi.org/pypi/Django/json", timeout=20) as r:
        releases = json.load(r)["releases"]
except Exception as exc:  # offline is geen defect
    print(f"   PyPI niet bereikbaar ({exc.__class__.__name__}) — patchcontrole overgeslagen")
    raise SystemExit(0)
reeks = [tuple(int(x) for x in v.split(".")) for v in releases
         if re.fullmatch(r"\d+\.\d+\.\d+", v) and v.startswith(f"{pin[0]}.{pin[1]}.")]
nieuwste = max(reeks, default=pin)
if nieuwste > pin:
    print("LET OP: Django " + ".".join(map(str, pin)) + " is gepind, maar "
          + ".".join(map(str, nieuwste)) + " staat op PyPI. Lees de release-notes:"
          " een securitypatch staat daar eerder dan in de advisorydatabase.")
else:
    print("   Django " + ".".join(map(str, pin)) + " is de nieuwste patch in deze reeks")
PY'
}

run_step "1 compose-config" check_compose
run_step "2 image-digests" check_digest
run_step "3 gedeelde bestanden" check_shared
run_step "4 ruff" check_ruff
run_step "5 django-checks" check_django
run_step "6 tests (wegwerp-postgres)" check_tests
run_step "7 back-up + herstel" check_backup
run_step "8 tweede kopie (BACKUP_REMOTE_ENABLED=1)" check_backup_remote
run_step "9 kwetsbare afhankelijkheden" check_cve

echo
echo "================ GATE-RESULTAAT ================"
FAILED=0
LETOP=0
for i in "${!STEPS[@]}"; do
  printf '  %-42s %s\n' "${STEPS[$i]}" "${RESULTS[$i]}"
  [ "${RESULTS[$i]}" = "FAIL" ] && FAILED=1
  [ "${RESULTS[$i]}" = "LET OP" ] && LETOP=1
done
echo "================================================"
if [ "$FAILED" -eq 0 ]; then
  echo "GROEN — Playwright en Android draaien hier bewust niet mee."
  [ "$LETOP" -eq 0 ] || echo "Er staat een opmerking hierboven; die blokkeert niets."
else
  echo "ROOD — zie de FAIL-stappen (logs in $LOGDIR)."
fi
exit "$FAILED"
