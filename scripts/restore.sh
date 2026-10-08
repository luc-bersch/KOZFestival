#!/usr/bin/env bash
set -euo pipefail
umask 077

if [ "$#" -lt 2 ]; then
  echo "Gebruik: $0 BACK-UP DOELDATABASE [--confirm]" >&2
  exit 2
fi

backup_file="$1"
target_database="$2"
confirmation="${3:-}"

case "$target_database" in
  *[!A-Za-z0-9_]*|"")
    echo "Ongeldige databasenaam." >&2
    exit 2
    ;;
esac
test -f "$backup_file"

checksum_file="$backup_file.sha256"
if [ -f "$checksum_file" ]; then
  read -r expected_checksum _ < "$checksum_file"
  case "$expected_checksum" in
    *[!0-9a-fA-F]*|"")
      echo "Ongeldige SHA-256-checksum bij de back-up." >&2
      exit 2
      ;;
  esac
  if [ "${#expected_checksum}" -ne 64 ]; then
    echo "Ongeldige SHA-256-checksum bij de back-up." >&2
    exit 2
  fi
  actual_checksum="$(sha256sum "$backup_file")"
  actual_checksum="${actual_checksum%% *}"
  if [ "$actual_checksum" != "$expected_checksum" ]; then
    echo "Checksumcontrole mislukt; herstel is afgebroken." >&2
    exit 2
  fi
  echo "Checksum van de back-up is geldig."
else
  echo "Waarschuwing: naastliggende checksum ontbreekt; integriteit wordt alleen via encryptie/gzip gecontroleerd." >&2
fi

if [ "$confirmation" != "--confirm" ]; then
  echo "Herstel kan gegevens in '$target_database' overschrijven." >&2
  echo "Herhaal met --confirm nadat database en back-up zijn gecontroleerd." >&2
  exit 2
fi

temporary="$(mktemp "${TMPDIR:-/tmp}/feestbouwers-restore.XXXXXX.sql.gz")"
cleanup() {
  rm -f "$temporary"
}
trap cleanup EXIT HUP INT TERM

case "$backup_file" in
  *.enc)
    test -n "${BACKUP_ENCRYPTION_KEY_FILE:-}"
    "${BACKUP_PYTHON:-python3}" scripts/backup_crypto.py decrypt \
      "$backup_file" "$temporary" "$BACKUP_ENCRYPTION_KEY_FILE"
    ;;
  *)
    cp "$backup_file" "$temporary"
    ;;
esac

gzip -t "$temporary"
gzip -dc "$temporary" | docker compose exec -T db \
  psql --single-transaction -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-feestbouwers}" -d "$target_database"
echo "Back-up hersteld in database: $target_database"
# Een dump bevat bewust geen rechten (--no-privileges). De applicatierol kan na
# een herstel dus nog niets; `migrate` zet die rechten opnieuw goed. Het
# externe ankerpunt van de auditketen kent nog het hoofd van vóór het herstel
# en slaat terecht alarm: zet het na controle bewust opnieuw.
echo "Daarna:  docker compose run --rm migrate"
echo "         docker compose run --rm --no-deps worker python manage.py verify_audit --reset-checkpoint"
