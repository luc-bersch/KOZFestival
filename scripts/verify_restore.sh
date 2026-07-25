#!/usr/bin/env sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "Gebruik: $0 BACK-UP" >&2
  exit 2
fi

timestamp="$(date -u +%Y%m%d%H%M%S)"
database="${POSTGRES_DB:-feestbouwers}_restorecheck_$timestamp"
user="${POSTGRES_USER:-feestbouwers}"

cleanup() {
  docker compose exec -T db dropdb --if-exists -U "$user" "$database" >/dev/null
}
trap cleanup EXIT HUP INT TERM

docker compose exec -T db createdb -U "$user" "$database"
scripts/restore.sh "$1" "$database" --confirm
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$user" -d "$database" \
  -c "SELECT COUNT(*) AS migraties FROM django_migrations;" \
  -c "SELECT COUNT(*) AS accounts FROM uren_user;" \
  -c "SELECT COUNT(*) AS registraties FROM uren_timeentry;"
restore_marker="${BACKUP_RESTORE_MARKER:-$(dirname "$1")/.last-restore-success}"
touch "$restore_marker"
chmod 0600 "$restore_marker"
echo "Hersteltest geslaagd; tijdelijke database wordt verwijderd."
