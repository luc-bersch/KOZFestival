#!/usr/bin/env bash
set -euo pipefail
umask 077

if [ "$#" -ne 1 ]; then
  echo "Gebruik: $0 /backups/BACK-UP.sql.gz.enc" >&2
  exit 2
fi
backup_file="$1"
case "$backup_file" in
  /backups/feestbouwers-*.sql.gz.enc) ;;
  *)
    echo "Gebruik uitsluitend een versleutelde back-up uit /backups." >&2
    exit 2
    ;;
esac
test -f "$backup_file"
test -f "$backup_file.sha256"

timestamp="$(date -u +%Y%m%d%H%M%S)"
database="${POSTGRES_DB:-feestbouwers}_restorecheck_$timestamp"
user="${POSTGRES_USER:-feestbouwers}"
temporary="$(mktemp /tmp/feestbouwers-restore.XXXXXX.sql.gz)"

cleanup() {
  rm -f "$temporary"
  dropdb --if-exists \
    --host "${POSTGRES_HOST:-db}" \
    --port "${POSTGRES_PORT:-5432}" \
    --username "$user" \
    "$database" >/dev/null 2>&1 || true
}
trap cleanup EXIT HUP INT TERM

cd /backups
sha256sum -c "$(basename "$backup_file").sha256"
cd /app
python /app/scripts/backup_crypto.py decrypt \
  "$backup_file" \
  "$temporary" \
  /run/secrets/backup_encryption_key
gzip -t "$temporary"

PGPASSWORD="$(sed -n '1p' /run/secrets/postgres_password)"
export PGPASSWORD
createdb \
  --host "${POSTGRES_HOST:-db}" \
  --port "${POSTGRES_PORT:-5432}" \
  --username "$user" \
  "$database"
gzip -dc "$temporary" | psql \
  --single-transaction \
  -v ON_ERROR_STOP=1 \
  --host "${POSTGRES_HOST:-db}" \
  --port "${POSTGRES_PORT:-5432}" \
  --username "$user" \
  --dbname "$database"
psql \
  -v ON_ERROR_STOP=1 \
  --host "${POSTGRES_HOST:-db}" \
  --port "${POSTGRES_PORT:-5432}" \
  --username "$user" \
  --dbname "$database" \
  -c "SELECT COUNT(*) AS migraties FROM django_migrations;" \
  -c "SELECT COUNT(*) AS accounts FROM uren_user;" \
  -c "SELECT COUNT(*) AS registraties FROM uren_timeentry;"
touch /backups/.last-restore-success
chmod 0600 /backups/.last-restore-success
echo "Hersteltest geslaagd; tijdelijke database wordt verwijderd."
