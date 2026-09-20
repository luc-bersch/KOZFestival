#!/usr/bin/env bash
set -euo pipefail
umask 077

backup_once() {
  backup_dir="${BACKUP_DATA_PATH:-/backups}"
  retention_count="${BACKUP_RETENTION_COUNT:-30}"
  case "$retention_count" in
    *[!0-9]*|"")
      echo "BACKUP_RETENTION_COUNT moet 0 of een positief geheel getal zijn." >&2
      exit 2
      ;;
  esac

  timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
  compressed="$backup_dir/feestbouwers-$timestamp.sql.gz"
  temporary="$compressed.partial"
  encrypted="$compressed.enc"
  remote_encrypted=""
  remote_checksum=""

  cleanup() {
    rm -f "$temporary" "$temporary.enc"
    if [ -n "$remote_encrypted" ]; then
      rm -f "$remote_encrypted.partial" "$remote_checksum.partial" || true
    fi
  }
  trap cleanup EXIT HUP INT TERM

  PGPASSWORD="$(sed -n '1p' "${POSTGRES_PASSWORD_FILE:-/run/secrets/postgres_password}")"
  export PGPASSWORD
  pg_dump \
    --no-owner \
    --no-privileges \
    --host "${POSTGRES_HOST:-db}" \
    --port "${POSTGRES_PORT:-5432}" \
    --username "${POSTGRES_USER:-feestbouwers}" \
    --dbname "${POSTGRES_DB:-feestbouwers}" \
    | gzip -9 > "$temporary"
  gzip -t "$temporary"
  python "$(dirname "$0")/backup_crypto.py" encrypt \
    "$temporary" "$temporary.enc" "${BACKUP_ENCRYPTION_KEY_FILE:-/run/secrets/backup_encryption_key}"
  mv "$temporary.enc" "$encrypted"
  rm -f "$temporary"
  (
    cd "$backup_dir"
    sha256sum "$(basename "$encrypted")" > "$(basename "$encrypted").sha256"
  )

  if [ "${BACKUP_REMOTE_ENABLED:-0}" = "1" ]; then
    remote_encrypted="/remote-backups/$(basename "$encrypted")"
    remote_checksum="$remote_encrypted.sha256"
    # Deze twee controles stonden hier als kale `test`. Die falen zonder één
    # teken uitvoer, waarna `set -e` het script afbreekt met exit 1 en verder
    # niets — de aanroeper (deploy.sh, de healthcheck) meldt dan alleen dat de
    # back-up "mislukt" is en je zoekt de oorzaak in de database. Het was
    # eenmaal een rechtenprobleem: de map is van een andere uid en de
    # container draait als 10001, dus alleen de other-bits gelden.
    if [ ! -d /remote-backups ]; then
      echo "BACKUP_REMOTE_ENABLED=1 maar /remote-backups is niet gekoppeld — controleer BACKUP_REMOTE_PATH in .env en de bind mount in compose.yaml." >&2
      exit 2
    fi
    if [ ! -w /remote-backups ]; then
      echo "/remote-backups is niet beschrijfbaar voor uid $(id -u):$(id -g) — de map is van $(stat -c '%u:%g' /remote-backups) met rechten $(stat -c '%a' /remote-backups). Geef de map aan deze uid of zet BACKUP_REMOTE_ENABLED=0." >&2
      exit 2
    fi
    local_device="$(df -P "$backup_dir" | awk 'NR == 2 {print $1}')"
    remote_device="$(df -P /remote-backups | awk 'NR == 2 {print $1}')"
    if [ "$local_device" = "$remote_device" ]; then
      echo "De externe back-up moet op een afzonderlijk opslagapparaat of netwerkvolume staan." >&2
      exit 2
    fi
    cp "$encrypted" "$remote_encrypted.partial"
    cp "$encrypted.sha256" "$remote_checksum.partial"
    mv "$remote_encrypted.partial" "$remote_encrypted"
    mv "$remote_checksum.partial" "$remote_checksum"
    chmod 0600 "$remote_encrypted" "$remote_checksum"
    (
      cd /remote-backups
      sha256sum -c "$(basename "$remote_checksum")"
    )
    echo "Tweede back-upkopie gecontroleerd: $remote_encrypted"
  fi

  python "$(dirname "$0")/backup_retention.py" "$backup_dir" "$retention_count" feestbouwers
  if [ "${BACKUP_REMOTE_ENABLED:-0}" = "1" ]; then
    python "$(dirname "$0")/backup_retention.py" /remote-backups "$retention_count" feestbouwers
  fi

  touch "$backup_dir/.last-success"
  chmod 0600 "$backup_dir/.last-success"
  trap - EXIT HUP INT TERM
  echo "Versleutelde back-up opgeslagen: $encrypted"
}

backup_once

if [ "${1:-}" = "--loop" ]; then
  while true; do
    sleep "${BACKUP_INTERVAL_SECONDS:-86400}"
    backup_once
  done
fi
