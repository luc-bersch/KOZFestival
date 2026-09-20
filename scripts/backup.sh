#!/usr/bin/env bash
set -euo pipefail
umask 077

backup_dir="${1:-./backups}"
retention_count="${BACKUP_RETENTION_COUNT:-30}"
case "$retention_count" in
  *[!0-9]*|"")
    echo "BACKUP_RETENTION_COUNT moet 0 of een positief geheel getal zijn." >&2
    exit 2
    ;;
esac

mkdir -p "$backup_dir"
if [ -z "${BACKUP_ENCRYPTION_KEY_FILE:-}" ]; then
  echo "BACKUP_ENCRYPTION_KEY_FILE is verplicht; onversleutelde back-ups zijn niet toegestaan." >&2
  exit 2
fi
test -f "$BACKUP_ENCRYPTION_KEY_FILE"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
output="$backup_dir/feestbouwers-$timestamp.sql.gz"
temporary="$output.partial"
final_output="$output.enc"
remote_output=""
remote_checksum=""

cleanup() {
  rm -f "$temporary" "$temporary.enc"
  if [ -n "$remote_output" ]; then
    rm -f "$remote_output.partial" "$remote_checksum.partial" || true
  fi
}
trap cleanup EXIT HUP INT TERM

docker compose exec -T db sh -c \
  'pg_dump --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  | gzip -9 > "$temporary"
gzip -t "$temporary"

"${BACKUP_PYTHON:-python3}" scripts/backup_crypto.py encrypt \
  "$temporary" "$temporary.enc" "$BACKUP_ENCRYPTION_KEY_FILE"
mv "$temporary.enc" "$final_output"
rm -f "$temporary"
chmod 0600 "$final_output"

final_dir="$(dirname "$final_output")"
final_name="$(basename "$final_output")"
(
  cd "$final_dir"
  sha256sum "$final_name" > "$final_name.sha256"
  chmod 0600 "$final_name.sha256"
)

if [ "${BACKUP_REMOTE_ENABLED:-0}" = "1" ]; then
  test -n "${BACKUP_REMOTE_PATH:-}"
  test -d "$BACKUP_REMOTE_PATH"
  test -w "$BACKUP_REMOTE_PATH"
  local_device="$(df -P "$backup_dir" | awk 'NR == 2 {print $1}')"
  remote_device="$(df -P "$BACKUP_REMOTE_PATH" | awk 'NR == 2 {print $1}')"
  if [ "$local_device" = "$remote_device" ]; then
    echo "BACKUP_REMOTE_PATH moet op een afzonderlijk opslagapparaat of netwerkvolume staan." >&2
    exit 2
  fi
  remote_output="$BACKUP_REMOTE_PATH/$final_name"
  remote_checksum="$remote_output.sha256"
  cp -p "$final_output" "$remote_output.partial"
  cp -p "$final_output.sha256" "$remote_checksum.partial"
  mv "$remote_output.partial" "$remote_output"
  mv "$remote_checksum.partial" "$remote_checksum"
  chmod 0600 "$remote_output" "$remote_checksum"
  (
    cd "$BACKUP_REMOTE_PATH"
    sha256sum -c "$final_name.sha256"
  )
  echo "Tweede back-upkopie gecontroleerd: $remote_output"
fi

"${BACKUP_PYTHON:-python3}" scripts/backup_retention.py \
  "$backup_dir" "$retention_count" feestbouwers
if [ "${BACKUP_REMOTE_ENABLED:-0}" = "1" ]; then
  "${BACKUP_PYTHON:-python3}" scripts/backup_retention.py \
    "$BACKUP_REMOTE_PATH" "$retention_count" feestbouwers
fi

trap - EXIT HUP INT TERM
echo "Back-up gecontroleerd en opgeslagen: $final_output"
