#!/usr/bin/env bash
# scripts/reset.sh — wist de instance data en levert een verse instantie.
#
# Zelfde vorm als in de andere repo's op deze host, zodat een reset overal
# hetzelfde voelt. Stappen:
#
#   1. preflight   repo-root en docker
#   2. plan        tonen wat er precies weggaat, met groottes
#   3. bevestigen  de projectnaam letterlijk typen (of --yes)
#   4. stoppen     de stack moet stil staan; wissen onder een draaiende
#                  Postgres levert een halve wipe op en een container die
#                  daarna op een half lege datadirectory herstart
#   5. wissen
#   6. starten     na een vraag, want soms wil je eerst nog iets aanpassen
#
# WAT ER WEGGAAT
#   ./data/postgres   de complete database (uren, kaarten, gebruikers)
#   ./backups         ALLEEN met --with-backups: de lokale versleutelde back-ups
#
# WAT ER BLIJFT STAAN, en waarom
#   secrets/          hierin zit backup_encryption_key. Die weggooien maakt
#                     elke bestaande back-up definitief onleesbaar — ook de
#                     kopie op de HDD. Een reset hoort geen back-ups te slopen
#                     die hij niet eens wist. Ook django_secret_key en
#                     postgres_password blijven: zonder die start de stack niet.
#   .env, certs/      configuratie en TLS.
#   private/          de APK die de app aanbiedt; statisch bestand, geen data.
#   de off-host map   BACKUP_REMOTE_PATH (de HDD) wordt NOOIT aangeraakt, ook
#                     niet met --with-backups. Dat is de laatste kopie die een
#                     vergissing hier nog kan repareren; die weggooien moet een
#                     bewuste handeling met de hand blijven.
#
# Na het starten bouwt `manage.py migrate` het schema opnieuw op en maakt
# `ensure_initial_admin` de beheerder aan uit secrets/initial_admin_password.
#
# Opties:
#   --with-backups  ook ./backups leegmaken
#   --yes           niet interactief bevestigen (voor scripts); start de stack
#                   daarna automatisch
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="FeestBouwers"

WITH_BACKUPS=""; ASSUME_YES=""
for a in "$@"; do
  case "$a" in
    --with-backups) WITH_BACKUPS=1 ;;
    --yes|-y)       ASSUME_YES=1 ;;
    *) echo "onbekende optie: $a"; exit 2 ;;
  esac
done

red() { printf '\033[31m%s\033[0m\n' "$*"; }
grn() { printf '\033[32m%s\033[0m\n' "$*"; }
say() { echo; echo "==> $*"; }
die() { red "FOUT: $*" >&2; exit 1; }

# --- gereedschap -----------------------------------------------------------

# Toont de grootte van een pad, of zegt eerlijk dat hij het niet kan zien.
# `du` op ./data/postgres faalt als gewone gebruiker (0700, uid 70); een getal
# van 4.0K tonen zou dan liegen over wat je weggooit.
grootte() {
  local pad="$1" uit
  [ -e "$pad" ] || { echo "ontbreekt"; return 0; }
  if uit="$(du -sh -- "$pad" 2>/dev/null)"; then
    echo "${uit%%[[:space:]]*}"
  else
    echo "onbekend (geen leesrechten)"
  fi
}

# Kiest het image voor de wegwerp-rootcontainer verderop. Eerste voorkeur is een
# image dat deze stack zelf al gebruikt: dan hoeft er niets gepulld te worden en
# werkt een reset ook zonder internet. Staat er niets lokaal, dan is alpine:3 het
# laatste redmiddel. RESET_HELPER_IMAGE overschrijft de hele keuze.
#
# Zet HULP_IMAGE, of geeft niet-nul terug met uitleg op stderr. Bewust GEEN
# `printf` van de naam en geen `die` hierbinnen: dit werd eerst als
# `$(hulp_image)` aangeroepen, en toen de functie faalde stopte `die` alleen de
# subshell — de foutmelding zelf kwam als imagenaam bij docker terecht
# ("invalid reference format: repository name (library/FOUT) must be lowercase").
# Een fout die als argument doorstroomt is erger dan een fout die stopt.
HULP_IMAGE=""
hulp_image() {
  [ -z "$HULP_IMAGE" ] || return 0
  if [ -n "${RESET_HELPER_IMAGE:-}" ]; then
    HULP_IMAGE="$RESET_HELPER_IMAGE"
    return 0
  fi
  # Eerst de images van deze stack, dan een klein standaardimage. Alles wat al
  # lokaal staat voldoet: deze container doet niets anders dan `rm`.
  local kandidaat
  for kandidaat in $(docker compose config --images 2>/dev/null) alpine:3 alpine:latest busybox:latest; do
    if docker image inspect "$kandidaat" >/dev/null 2>&1; then HULP_IMAGE="$kandidaat"; return 0; fi
  done
  # Niets lokaal. Dat gebeurt op een host waar de stack nog nooit gedraaid heeft
  # of na een `docker image prune`. Eén klein image halen is dan vriendelijker
  # dan afbreken halverwege een reset; lukt dat niet, dan zegt de melding
  # hieronder wat je zelf kunt doen.
  echo "    geen lokaal image om als root op te ruimen — alpine:3 ophalen..." >&2
  if docker pull -q alpine:3 >/dev/null 2>&1; then HULP_IMAGE="alpine:3"; return 0; fi
  red "FOUT: geen image om als root op te ruimen, en alpine:3 ophalen lukte niet." >&2
  red "      Doe één van deze: 'make up' (bouwt de images van de stack)," >&2
  red "      'docker pull alpine:3', of RESET_HELPER_IMAGE=<een lokaal image>." >&2
  return 1
}

# Verwijdert een pad, ook als het van een container-uid is. ./data/postgres is
# van uid 70 en staat op 0700: daar komt de host-gebruiker niet in, en op deze
# host is er geen sudo zonder wachtwoord. Een wegwerpcontainer draait wél als
# root. Er wordt bewust alleen de OUDERMAP gemount en daarbinnen één naam
# verwijderd, zodat een lege of verkeerde variabele nooit meer kan raken dan
# bedoeld — een `rm -rf` met root-rechten verdient die grens.
wis_pad() {
  local pad="$1" ouder kind
  [ -e "$pad" ] || return 0
  rm -rf -- "$pad" 2>/dev/null && return 0
  ouder="$(dirname -- "$pad")"; kind="$(basename -- "$pad")"
  case "$kind" in ''|.|..|/) die "onveilig pad, weiger te wissen: $pad" ;; esac
  hulp_image || exit 1
  docker run --rm -u 0:0 -v "$PWD/${ouder#./}:/wis" "$HULP_IMAGE" \
    rm -rf -- "/wis/$kind" || die "kon $pad niet verwijderen"
}

# Maakt een map leeg maar laat de map zelf staan. Dat is níét hetzelfde als de
# map verwijderen: ./backups is van uid 10001. Was de map weg, dan maakt Docker
# hem bij de volgende start opnieuw aan als root, en dan kan de back-upcontainer
# er niet meer in schrijven — de back-ups stoppen stil. Een .gitkeep blijft
# staan, die hoort bij de repo.
leeg_map() {
  local map="$1"
  [ -d "$map" ] || return 0
  if find "$map" -mindepth 1 -maxdepth 1 ! -name .gitkeep -exec rm -rf -- {} + 2>/dev/null; then
    return 0
  fi
  hulp_image || exit 1
  docker run --rm -u 0:0 -v "$PWD/${map#./}:/wis" "$HULP_IMAGE" \
    sh -c 'find /wis -mindepth 1 -maxdepth 1 ! -name .gitkeep -exec rm -rf -- {} +' \
    || die "kon $map niet leegmaken"
}

# --- 1. preflight ----------------------------------------------------------
say "1/6 preflight"
[ -f compose.yaml ] || die "compose.yaml niet gevonden — draai dit vanaf de repo-root"
command -v docker >/dev/null || die "docker niet gevonden"
docker compose version >/dev/null 2>&1 || die "docker compose (v2) niet beschikbaar"
grn "    ok"

# --- 2. plan ---------------------------------------------------------------
say "2/6 dit wordt gewist"
echo "    ./data/postgres   $(grootte ./data/postgres)   de complete database"
echo "    ./state/audit     het ankerpunt van de auditketen (hoort bij die database)"
if [ -n "$WITH_BACKUPS" ]; then
  echo "    ./backups         $(grootte ./backups)   de lokale back-ups (--with-backups)"
else
  echo "    ./backups         blijft staan — geef --with-backups mee om ook die te wissen"
fi
echo
# Het pad uit .env lezen in plaats van de naam van de variabele tonen: bij een
# reset wil je zwart-op-wit zien wélke map buiten schot blijft, niet moeten
# nazoeken waar hij ook alweer heen wees.
REMOTE="$(sed -n 's/^BACKUP_REMOTE_PATH=//p' .env 2>/dev/null | head -n1)"
echo "    blijft altijd staan: secrets/, .env, certs/, private/, en de off-host"
echo "    back-upmap ${REMOTE:-(BACKUP_REMOTE_PATH staat niet in .env)}"

# --- 3. bevestigen ---------------------------------------------------------
say "3/6 bevestigen"
if [ -z "$ASSUME_YES" ]; then
  # Zonder terminal valt er niets te bevestigen. Dit expliciet zeggen, want
  # onder `set -e` geeft `read` bij EOF een kale exit 1 — dat leest als een
  # mislukte controle terwijl er niets mis is met de opstelling.
  [ -t 0 ] || die "geen terminal om te bevestigen — draai dit in een shell, of geef --yes mee"
  echo "    Dit is niet terug te draaien."
  read -r -p "    Typ '$PROJECT' om door te gaan: " ant || ant=""
  [ "$ant" = "$PROJECT" ] || { echo "afgebroken."; exit 0; }
else
  echo "    overgeslagen (--yes)"
fi

# --- 4. stoppen ------------------------------------------------------------
say "4/6 stack stoppen"
# Zonder -v: er zijn geen named volumes met data, en een `-v` zou alleen maar
# meer weghalen dan dit script belooft.
docker compose down --remove-orphans || die "docker compose down mislukt"

# `down` meldt "No resource found to remove for project ..." als hij niets
# vindt — óók wanneer de stack onder een ANDERE projectnaam draait, bijvoorbeeld
# gestart vanuit een kopie van deze repo of met `-p`. Dat is een waarschuwing,
# geen fout, dus zonder deze controle zou stap 5 de datadirectory onder een
# draaiend Postgres vandaan wissen: stille corruptie in plaats van een melding.
# Er wordt niet op projectnaam gecontroleerd maar op wie ./data nog openhoudt.
# Dat is naam-onafhankelijk en noemt meteen welke container in de weg zit.
resten="$(docker ps -q | xargs -r docker inspect \
  --format '{{.Name}}{{range .Mounts}} {{.Source}}{{end}}' 2>/dev/null \
  | grep -F " $PWD/data" | sed 's|^/||; s| .*||' | tr '\n' ' ' || true)"
resten="${resten% }"
[ -z "$resten" ] || die "deze containers houden ./data nog open: $resten — stop ze eerst ('docker stop $resten'), of draai reset vanuit de map waaruit de stack gestart is"
grn "    niets houdt ./data meer open"

# --- 5. wissen -------------------------------------------------------------
say "5/6 wissen"
wis_pad ./data/postgres
grn "    database weg"
# Het ankerpunt kent het ketenhoofd van de database die net is gewist. Bleef
# het staan, dan meldde de worker van de verse instantie meteen een ingekorte
# auditketen. De map zelf blijft (uid 10001), alleen de inhoud gaat weg.
leeg_map "${AUDIT_CHECKPOINT_DIR:-./state/audit}"
grn "    ankerpunt van de auditketen weg"
if [ -n "$WITH_BACKUPS" ]; then
  leeg_map ./backups
  grn "    lokale back-ups weg"
fi

# --- 6. starten ------------------------------------------------------------
say "6/6 starten"
start=""
if [ -n "$ASSUME_YES" ]; then
  start=1
elif [ -t 0 ]; then
  read -r -p "    Stack nu starten? [j/N] " ant || ant=""
  case "$ant" in j|J|y|Y) start=1 ;; esac
fi

if [ -n "$start" ]; then
  docker compose up -d --build --remove-orphans || die "docker compose up mislukt"
  grn "    gestart — migraties en de initiële beheerder draaien in de webcontainer"
  echo "    volgen met: docker compose logs -f web"
else
  echo "    niet gestart. Starten met: make up"
fi

echo
grn "$PROJECT is gereset."
