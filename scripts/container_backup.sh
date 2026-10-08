#!/usr/bin/env bash
set -euo pipefail
umask 077

# Off-site kopie (FB-018). De tweede kopie hierboven staat op een andere schijf
# in dezelfde machine; bij diefstal, brand of ransomware op de host is die er
# ook niet meer. Deze stap stuurt het al versleutelde bestand met rclone naar
# een bestemming buiten de host. De sleutel gaat nooit mee.
#
# Staat uit tot hij is ingesteld: BACKUP_OFFSITE_ENABLED=1, een rclone-remote
# in BACKUP_OFFSITE_TARGET (bijvoorbeeld `offsite:feestbouwers`) en een
# rclone.conf als secret. Een mislukte off-site kopie laat de lokale ronde
# bewust slagen — anders zou de herstartlus van de container elke minuut een
# nieuwe back-up maken — maar is wél luid: `.offsite-error` met de reden, geen
# verse `.last-offsite-success`, en daardoor een ongezonde container en een
# rode productiecontrole.
offsite_copy() {
  local file="$1" target="${BACKUP_OFFSITE_TARGET:-}"
  local config="${BACKUP_OFFSITE_RCLONE_CONFIG:-/run/secrets/rclone.conf}"
  local keep="${BACKUP_OFFSITE_RETENTION_COUNT:-${BACKUP_RETENTION_COUNT:-30}}"
  local name remote_sum local_sum old
  if [ -z "$target" ]; then
    echo "BACKUP_OFFSITE_ENABLED=1 maar BACKUP_OFFSITE_TARGET is leeg." >&2; return 1
  fi
  if [ ! -s "$config" ]; then
    echo "BACKUP_OFFSITE_ENABLED=1 maar de rclone-configuratie $config ontbreekt of is leeg." >&2; return 1
  fi
  command -v rclone >/dev/null 2>&1 || { echo "rclone ontbreekt in deze container." >&2; return 1; }
  case "$keep" in *[!0-9]*|"") echo "BACKUP_OFFSITE_RETENTION_COUNT moet een geheel getal zijn." >&2; return 1 ;; esac
  name="$(basename "$file")"
  # Eerst onder een tijdelijke naam, dan hernoemen: een afgebroken upload mag
  # nooit voor een complete back-up worden aangezien.
  rclone --config "$config" copyto "$file" "$target/$name.partial" || return 1
  rclone --config "$config" moveto "$target/$name.partial" "$target/$name" || return 1
  rclone --config "$config" copyto "$file.sha256" "$target/$name.sha256" || return 1
  # Terughalen en narekenen. Een checksum die de bestemming zelf rapporteert
  # zegt alleen iets over wat zij denkt te hebben.
  remote_sum="$(rclone --config "$config" cat "$target/$name" | sha256sum | awk '{print $1}')" || return 1
  local_sum="$(awk '{print $1}' "$file.sha256")"
  if [ "$remote_sum" != "$local_sum" ]; then
    echo "De off-site kopie van $name wijkt af van het origineel." >&2; return 1
  fi
  if [ "$keep" -gt 0 ]; then
    rclone --config "$config" lsf --files-only "$target" \
      | { grep -E '^feestbouwers-[0-9]{8}T[0-9]{6}Z\.sql\.gz\.enc$' || true; } | sort | head -n "-$keep" \
      | while IFS= read -r old; do
          rclone --config "$config" deletefile "$target/$old" || exit 1
          rclone --config "$config" deletefile "$target/$old.sha256" || true
        done || return 1
  fi
  echo "Off-site kopie gecontroleerd: $target/$name"
}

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

  if [ "${BACKUP_OFFSITE_ENABLED:-0}" = "1" ]; then
    if offsite_error="$(offsite_copy "$encrypted" 2>&1)"; then
      echo "$offsite_error"
      rm -f "$backup_dir/.offsite-error"
      touch "$backup_dir/.last-offsite-success"
      chmod 0600 "$backup_dir/.last-offsite-success"
    else
      echo "OFF-SITE KOPIE MISLUKT: $offsite_error" >&2
      printf '%s\n' "$offsite_error" > "$backup_dir/.offsite-error"
      chmod 0600 "$backup_dir/.offsite-error"
    fi
  fi
}

backup_once

if [ "${1:-}" = "--loop" ]; then
  while true; do
    sleep "${BACKUP_INTERVAL_SECONDS:-86400}"
    backup_once
  done
fi
