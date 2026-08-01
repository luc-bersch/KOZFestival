#!/usr/bin/env sh
set -eu
umask 077

backup_once() {
  retention_count="${BACKUP_RETENTION_COUNT:-30}"
  case "$retention_count" in
    *[!0-9]*|"")
      echo "BACKUP_RETENTION_COUNT moet 0 of een positief geheel getal zijn." >&2
      exit 2
      ;;
  esac

  timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
  compressed="/backups/feestbouwers-$timestamp.sql.gz"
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

  PGPASSWORD="$(sed -n '1p' /run/secrets/postgres_password)"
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
  python /app/scripts/backup_crypto.py encrypt \
    "$temporary" "$temporary.enc" /run/secrets/backup_encryption_key
  mv "$temporary.enc" "$encrypted"
  rm -f "$temporary"
  (
    cd /backups
    sha256sum "$(basename "$encrypted")" > "$(basename "$encrypted").sha256"
  )

  if [ "${BACKUP_REMOTE_ENABLED:-0}" = "1" ]; then
    remote_encrypted="/remote-backups/$(basename "$encrypted")"
    remote_checksum="$remote_encrypted.sha256"
    test -d /remote-backups
    test -w /remote-backups
    local_device="$(df -P /backups | awk 'NR == 2 {print $1}')"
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

  python /app/scripts/backup_retention.py /backups "$retention_count" feestbouwers
  if [ "${BACKUP_REMOTE_ENABLED:-0}" = "1" ]; then
    python /app/scripts/backup_retention.py /remote-backups "$retention_count" feestbouwers
  fi

  touch /backups/.last-success
  chmod 0600 /backups/.last-success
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
