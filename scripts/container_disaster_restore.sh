#!/usr/bin/env bash
# scripts/container_disaster_restore.sh — de productiedatabase vervangen door
# een back-up. Draait IN de back-upcontainer, die de sleutel en de back-ups
# heeft:
#
#   docker compose stop web worker backup
#   docker compose run --rm backup /app/scripts/container_disaster_restore.sh \
#       /backups/feestbouwers-JJJJMMDD-UUMMSS.sql.gz.enc --confirm
#   docker compose run --rm migrate
#   docker compose up -d
#   docker compose exec worker python manage.py verify_audit --reset-checkpoint
#
# Of in één keer: `make disaster-restore BACKUP=/backups/feestbouwers-….sql.gz.enc`.
#
# Wat het doet, en waarom zo:
# 1. checksum controleren en ontsleutelen naar /tmp (een tmpfs);
# 2. de dump laden in een NIEUWE database naast de huidige. Een dump zonder
#    --clean in de bestaande database laden faalt op de eerste CREATE TABLE;
# 3. tellen of er accounts en registraties in staan;
# 4. de huidige database hernoemen naar <naam>_voor_herstel_<tijd> en de
#    nieuwe in haar plaats zetten. Er wordt niets weggegooid: terug kan met
#    dezelfde twee ALTER DATABASE-regels andersom.
#
# Web en worker moeten gestopt zijn; met open verbindingen weigert PostgreSQL
# het hernoemen, en dan blijft alles zoals het was.
set -euo pipefail
umask 077

if [ "$#" -ne 2 ] || [ "$2" != "--confirm" ]; then
  echo "Gebruik: $0 /backups/feestbouwers-….sql.gz.enc --confirm" >&2
  exit 2
fi
backup_file="$1"
case "$backup_file" in
  /backups/feestbouwers-*.sql.gz.enc) ;;
  *) echo "Gebruik uitsluitend een versleutelde back-up uit /backups." >&2; exit 2 ;;
esac
test -f "$backup_file"
test -f "$backup_file.sha256"

user="${POSTGRES_USER:-feestbouwers}"
live="${POSTGRES_DB:-feestbouwers}"
stamp="$(date -u +%Y%m%d%H%M%S)"
fresh="${live}_herstel_${stamp}"
previous="${live}_voor_herstel_${stamp}"
temporary="$(mktemp /tmp/feestbouwers-herstel.XXXXXX.sql.gz)"
PGPASSWORD="$(sed -n '1p' /run/secrets/postgres_password)"
export PGPASSWORD
pg() { psql -v ON_ERROR_STOP=1 --host "${POSTGRES_HOST:-db}" --port "${POSTGRES_PORT:-5432}" --username "$user" "$@"; }

cleanup() { rm -f "$temporary"; }
trap cleanup EXIT HUP INT TERM

echo "==> 1/4 checksum en ontsleutelen"
(cd /backups && sha256sum -c "$(basename "$backup_file").sha256")
python /app/scripts/backup_crypto.py decrypt "$backup_file" "$temporary" /run/secrets/backup_encryption_key
gzip -t "$temporary"

echo "==> 2/4 laden in een nieuwe database ($fresh)"
createdb --host "${POSTGRES_HOST:-db}" --port "${POSTGRES_PORT:-5432}" --username "$user" "$fresh"
if ! gzip -dc "$temporary" | pg --single-transaction --dbname "$fresh" >/dev/null; then
  dropdb --host "${POSTGRES_HOST:-db}" --port "${POSTGRES_PORT:-5432}" --username "$user" "$fresh" || true
  echo "Laden mislukt; de productiedatabase is niet aangeraakt." >&2
  exit 1
fi

echo "==> 3/4 controleren"
pg --dbname "$fresh" -c "SELECT COUNT(*) AS accounts FROM uren_user;" \
  -c "SELECT COUNT(*) AS registraties FROM uren_timeentry;" \
  -c "SELECT MAX(occurred_at) AS laatste_auditregel FROM uren_auditevent;"

echo "==> 4/4 omwisselen ($live -> $previous, $fresh -> $live)"
pg --dbname postgres \
  -c "ALTER DATABASE \"$live\" RENAME TO \"$previous\";" \
  -c "ALTER DATABASE \"$fresh\" RENAME TO \"$live\";"

echo
echo "Hersteld. De vorige database staat nog als $previous."
echo "Nu: docker compose run --rm migrate && docker compose up -d"
echo "Daarna: docker compose exec worker python manage.py verify_audit --reset-checkpoint"
echo "Terug naar de vorige: stop web en worker en hernoem andersom."
