#!/usr/bin/env bash
# scripts/deploy.sh — de veilige productie-redeploy voor FeestBouwers.
#
# Zelfde vorm als in de andere repo's op deze host, zodat een deploy overal
# hetzelfde voelt. Stappen:
#
#   1. preflight   repo-root, .env, het gedeelde SWAG-netwerk
#   2. backup      een verse back-up VÓÓR de migratie
#   3. deploy      compose up -d --build --remove-orphans
#   4. health      wachten tot /healthz 200 geeft, gemeten IN de container
#   5. verify      alle services 'healthy'
#
# Er wordt geen poort naar de host gepubliceerd: al het verkeer loopt via SWAG.
# Daarom meet dit script health met `docker exec` en niet met een curl vanaf de
# host — die zou altijd falen.
#
# Opties:
#   --no-backup   sla stap 2 over (bv. je maakte er net zelf een)
#   --yes         niet interactief bevestigen
#   --allow-dirty uitrollen met niet-gecommitte wijzigingen (alleen bij nood)
set -euo pipefail
cd "$(dirname "$0")/.."

NO_BACKUP=""; ASSUME_YES=""; ALLOW_DIRTY=""
for a in "$@"; do
  case "$a" in
    --no-backup) NO_BACKUP=1 ;;
    --yes|-y)    ASSUME_YES=1 ;;
    --allow-dirty) ALLOW_DIRTY=1 ;;
    *) echo "onbekende optie: $a"; exit 2 ;;
  esac
done

red() { printf '\033[31m%s\033[0m\n' "$*"; }
grn() { printf '\033[32m%s\033[0m\n' "$*"; }
say() { echo; echo "==> $*"; }
die() { red "FOUT: $*"; exit 1; }

EDGE_CONTAINER="feestbouwers"

# --- 1. preflight ----------------------------------------------------------
say "1/5 preflight"
[ -f compose.yaml ] || die "compose.yaml niet gevonden — draai vanaf de repo-root"
[ -f .env ] || die ".env ontbreekt in de repo-root"
command -v docker >/dev/null || die "docker niet gevonden"
# Wat er draait, moet uit git na te bouwen zijn; anders is "terug naar de
# vorige versie" een gok (audit 2 november 2026).
if [ -z "$ALLOW_DIRTY" ] && [ -n "$(git status --porcelain 2>/dev/null)" ]; then
  die "er zijn niet-gecommitte wijzigingen — commit en tag eerst (of --allow-dirty bij nood)"
fi
docker compose version >/dev/null 2>&1 || die "docker compose (v2) niet beschikbaar"
# Zonder het gedeelde netwerk komt de stack niet op en is de app onbereikbaar,
# terwijl de containers zelf 'healthy' melden.
docker network inspect data_default >/dev/null 2>&1 \
  || die "het externe netwerk 'data_default' bestaat niet — draait de SWAG-hoofdstack?"
# De proxy-conf in deploy/swag/ is leidend (het swag-label staat op `disable`).
# Ontbreekt hij aan de SWAG-kant, dan serveert de proxy deze site niet.
if [ -d "${SWAG_DIR:-/data/AppData/SWAG}/nginx/proxy-confs" ] \
   && [ ! -f "${SWAG_DIR:-/data/AppData/SWAG}/nginx/proxy-confs/feestbouwers.subdomain.conf" ]; then
  red "    LET OP: feestbouwers.subdomain.conf staat niet in SWAG — draai 'make swag'."
fi
# TRUSTED_PROXY_IPS moet het adres van SWAG bevatten. Klopt dat niet, dan gooit
# TrustedProxyHeadersMiddleware X-Forwarded-Proto weg, ziet Django een
# http-verzoek en stuurt SECURE_SSL_REDIRECT een 301 naar https die SWAG weer
# over http doorzet: een redirect-lus over de hele site. /healthz staat in
# SECURE_REDIRECT_EXEMPT, dus de healthcheck blijft groen en de storing is
# nergens aan te zien. Het adres staat in de SWAG-stack (een andere repo) en
# hier in .env, zonder dat iets die twee aan elkaar bindt — vandaar deze
# controle bij elke deploy.
swag_ip="$(docker inspect swag \
  --format '{{range $net, $conf := .NetworkSettings.Networks}}{{if eq $net "data_default"}}{{$conf.IPAddress}}{{end}}{{end}}' \
  2>/dev/null || true)"
if [ -n "$swag_ip" ]; then
  trusted="$(sed -n 's/^TRUSTED_PROXY_IPS=//p' .env | head -n1)"
  case ",${trusted// /}," in
    *",$swag_ip,"*) ;;
    *) red "    LET OP: SWAG staat op $swag_ip, maar TRUSTED_PROXY_IPS=${trusted:-<leeg>}."
       red "            Zonder dat adres volgt een redirect-lus die /healthz niet ziet." ;;
  esac
fi

# Sinds 1.11.0 verbinden web en worker als een eigen databaserol zonder
# superuser (FB-003). Zolang die niet is ingesteld blijft alles werken, maar
# beschermen de append-only-triggers niets. Niet blokkerend: de omzetting is
# een bewuste stap uit docs/archief/DEPLOY.md, "Databaserollen".
app_user="$(sed -n 's/^POSTGRES_APP_USER=//p' .env | head -n1)"
if [ -z "$app_user" ]; then
  red "    LET OP: POSTGRES_APP_USER is leeg — web en worker verbinden als databaseeigenaar."
  red "            Zie docs/archief/DEPLOY.md, 'Databaserollen'."
fi
# Het ankerpunt van de auditketen. Bestaat de map niet, dan maakt Docker hem
# als root aan en kan de worker (uid 10001) er niet in schrijven: elke
# controle meldt dan een fout in plaats van het ketenhoofd vast te leggen.
checkpoint_dir="$(sed -n 's/^AUDIT_CHECKPOINT_DIR=//p' .env | head -n1)"
checkpoint_dir="${checkpoint_dir:-./state/audit}"
if [ ! -d "$checkpoint_dir" ]; then
  red "    LET OP: $checkpoint_dir bestaat niet. Eenmalig:"
  red "            sudo install -d -o 10001 -g 10001 -m 0700 $checkpoint_dir"
fi

if [ -z "$ASSUME_YES" ]; then
  # Zonder terminal valt er niets te bevestigen. Dit expliciet zeggen, want
  # onder `set -e` gaf `read` bij EOF een kale exit 1 terug: het script stierf
  # zwijgend halverwege de preflight, en dat leest als een mislukte controle
  # terwijl er niets mis is met de opstelling. Zo overkwam het een aanroep
  # vanuit een pipe, een cronjob en een niet-interactieve shell.
  if [ ! -t 0 ]; then
    die "geen terminal om te bevestigen — draai dit in een shell, of geef --yes mee"
  fi
  echo
  read -r -p "Productie-redeploy van FeestBouwers starten? [y/N] " ans || ans=""
  [ "$ans" = "y" ] || [ "$ans" = "Y" ] || { echo "afgebroken."; exit 0; }
fi

# --- 2. backup -------------------------------------------------------------
if [ -z "$NO_BACKUP" ]; then
  say "2/5 back-up vóór de migratie"
  # Gebruik de backupcode uit deze release, niet een oudere image die
  # dumpfouten mogelijk nog niet correct afhandelt.
  docker compose build backup || die "backupimage bouwen mislukt"
  # `run --rm` en niet `exec`: bij een stack die stilstaat is er geen container
  # om in te exec'en, en dan faalt de deploy op "service backup is not running"
  # — precies bij een koude start, waar een back-up vóór de migratie het hardst
  # telt. `run` start de db mee via depends_on en ruimt zichzelf daarna op.
  # Stemspel doet dit al zo; deze repo liep achter.
  docker compose run --rm backup /app/scripts/container_backup.sh || die "back-up mislukt — deploy afgebroken (een migratie is zonder back-up niet terug te draaien)"
else
  say "2/5 back-up overgeslagen (--no-backup)"
fi

# --- 3. deploy -------------------------------------------------------------
say "3/5 deploy"
# Het draaiende image bewaren als :vorige, zodat terugrollen een image heeft.
for svc in web worker; do
  img="$(docker compose images -q "$svc" 2>/dev/null | head -1)"
  [ -n "$img" ] && docker tag "$img" "feestbouwers-$svc:vorige" >/dev/null 2>&1 || true
done
docker compose up -d --build --remove-orphans || die "docker compose up mislukt"

# --- 4. health -------------------------------------------------------------
say "4/5 wachten op /healthz (in ${EDGE_CONTAINER})"
healthy=""
for _ in $(seq 1 60); do
  if docker exec "$EDGE_CONTAINER" python manage.py healthcheck --target web >/dev/null 2>&1; then healthy=1; break; fi
  sleep 2
done
[ -n "$healthy" ] || die "/healthz werd niet 200 binnen ~120s — bekijk: docker compose logs"
grn "    /healthz = 200"

# --- 5. verify -------------------------------------------------------------
say "5/5 verificatie"
# Wachten tot de healthcheck een oordeel heeft: /healthz kan al 200 geven
# terwijl Docker nog "starting" meldt (start_period). Die status één keer
# uitlezen zou de deploy op een race rood maken terwijl de app gewoon draait.
for c in $(docker compose ps --format '{{.Name}}'); do
  st=""
  for _ in $(seq 1 60); do
    st="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}nohc{{end}}' "$c" 2>/dev/null || echo '?')"
    case "$st" in healthy|nohc|unhealthy) break ;; esac
    sleep 2
  done
  case "$st" in
    healthy|nohc) printf '    %-28s %s\n' "$c" "$st" ;;
    *) die "$c is niet healthy (status: ${st})" ;;
  esac
done

# --- productiecontrole ------------------------------------------------------
# Bewust NIET blokkerend, en bewust hier aan het eind.
#
# production_preflight.py controleert wat je lokaal kunt vaststellen: de
# privacyvelden, de tweede back-uplocatie op een ander apparaat, de checksum van
# de nieuwste back-up tegen zijn off-host kopie, de bestandsrechten, en of er in
# de afgelopen 90 dagen een échte hersteltest is gedraaid.
#
# Niets riep dit script ooit automatisch aan: het stond alleen in de checklist
# in docs/archief/DEPLOY.md. Daardoor kon de eis "bewijs dat een back-up terug te zetten
# is" maandenlang onvervuld blijven terwijl elke geautomatiseerde controle groen
# stond — de nachtelijke back-up werd gemaakt, de checksum klopte, de kopie ging
# naar de HDD. Dat bewijst dat de bytes overleven, niet dat er een werkende
# database uit komt.
#
# Een deploy is het natuurlijke moment om dat te horen: je bent er toch, en de
# stack draait net. Blokkeren zou niet kloppen — een hersteltest van 91 dagen
# oud is geen reden om een uitrol tegen te houden.
say "productiecontrole (niet blokkerend)"
if ! docker compose ps --status running --format '{{.Service}}' 2>/dev/null | grep -qx backup; then
  echo "    back-upcontainer draait niet — overgeslagen."
elif uit="$(docker compose exec -T backup \
      python3 /app/scripts/production_preflight.py --from-environment 2>&1)"; then
  grn "    $uit"
else
  echo "$uit" | sed 's/^/    /'
  red "    De deploy is groen; dit is een losse waarschuwing over de productiegereedheid."
  red "    Hersteltest draaien:"
  red "      docker compose exec backup /app/scripts/container_verify_restore.sh \\"
  red "        /backups/\$(docker compose exec -T backup sh -c 'ls -1 /backups/feestbouwers-*.enc | tail -1' | xargs basename)"
fi

echo
grn "================ DEPLOY GROEN ================"
grn "  FeestBouwers draait, health 200."
echo  "  Controleer of SWAG de site serveert: https://feestbouwers.<domein>"
grn "=============================================="
