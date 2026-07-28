#!/usr/bin/env bash
# scripts/gate.sh — de poort die vóór een push moet slagen.
#
# Deze repo heeft geen remote, dus .github/workflows/quality.yml draait nergens.
# Dit script draait de snelle helft daarvan lokaal, via de pre-push hook uit
# scripts/install-hooks.sh. Alles gebeurt in Docker, zodat de host schoon blijft.
#
# Stappen (een fout stopt de gate niet — alle uitkomsten worden verzameld):
#   1. compose      compose.yaml is geldig
#   2. ruff         dezelfde vastgezette versie als de workflow
#   3. django       manage.py check, check --deploy en migratiecontrole
#   4. tests        pytest tegen een wegwerp-Postgres
#
# BEWUST NIET HIER: de Playwright- en Android-jobs. Die duren minuten en horen
# bij een bewuste release, niet bij elke push. Draai ze met de workflow zodra er
# een remote is, of handmatig.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY_IMAGE="python:3.13-slim@sha256:6771159cd4fa5d9bba1258caf0b82e6b73458c694d178ad97c5e925c2d0e1a91"
PG_IMAGE="postgres:17-alpine@sha256:742f40ea20b9ff2ff31db5458d127452988a2164df9e17441e191f3b72252193"
GATE_PG_CONTAINER="feestbouwers-gate-pg"
GATE_NET="feestbouwers-gate-net"

declare -a STEPS RESULTS
LOGDIR="$(mktemp -d)"
say() { echo; echo "==> $*"; }

run_step() {
  local name="$1"; shift
  say "$name"
  local log="$LOGDIR/${name// /_}.log"
  if "$@" >"$log" 2>&1; then
    STEPS+=("$name"); RESULTS+=("PASS"); echo "    PASS"
  else
    STEPS+=("$name"); RESULTS+=("FAIL")
    echo "    FAIL — laatste 25 regels ($log):"
    tail -25 "$log" | sed 's/^/    | /'
  fi
}

check_compose() {
  docker compose -f compose.yaml config >/dev/null
}

check_ruff() {
  # Versie gelijk aan quality.yml: een nieuwere ruff mag deze poort niet laten
  # omvallen op regels die er gisteren nog niet waren.
  # --no-cache: de broncode is read-only gemount, dus ruff kan er geen
  # .ruff_cache neerzetten. Zonder deze vlag faalt hij daarop in plaats van op
  # de code.
  docker run --rm -v "$ROOT":/src:ro -w /src "$PY_IMAGE" sh -ec '
    pip install -q ruff==0.14.0
    ruff check --no-cache .'
}

check_django() {
  docker run --rm -v "$ROOT":/src:ro -w /src \
    -e DJANGO_SECRET_KEY=gate-only-key-that-is-long-random-and-never-used-in-production \
    -e NFC_MASTER_KEY=0000000000000000000000000000000000000000000000000000000000000000 \
    -e ALLOWED_HOSTS=production.example \
    -e PASSKEY_ORIGIN=https://production.example \
    -e PASSKEY_RP_ID=production.example \
    -e SECURE_COOKIES=1 -e SECURE_HSTS_SECONDS=31536000 -e SECURE_SSL_REDIRECT=1 \
    "$PY_IMAGE" sh -ec '
      pip install -q --require-hashes -r requirements-dev.lock
      python manage.py check
      python manage.py check --deploy
      python manage.py makemigrations --check --dry-run'
}

# Wegwerp-Postgres op een eigen netwerk. NOOIT de productiedatabase: die draait
# op deze host in dezelfde stack, en een testrun die daar per ongeluk tegenaan
# praat is niet terug te draaien.
check_tests() (
  set -e
  cleanup() {
    docker rm -f "$GATE_PG_CONTAINER" >/dev/null 2>&1 || true
    docker network rm "$GATE_NET" >/dev/null 2>&1 || true
  }
  trap cleanup EXIT
  cleanup
  docker network create "$GATE_NET" >/dev/null
  docker run -d --rm --name "$GATE_PG_CONTAINER" --network "$GATE_NET" \
    -e POSTGRES_DB=feestbouwers_gate \
    -e POSTGRES_USER=feestbouwers \
    -e POSTGRES_PASSWORD=gate-only-password \
    "$PG_IMAGE" >/dev/null
  for _ in $(seq 1 30); do
    docker exec "$GATE_PG_CONTAINER" pg_isready -U feestbouwers -d feestbouwers_gate >/dev/null 2>&1 && break
    sleep 1
  done
  docker run --rm --network "$GATE_NET" -v "$ROOT":/src:ro -w /src \
    -e DATABASE_URL="postgresql://feestbouwers:gate-only-password@$GATE_PG_CONTAINER:5432/feestbouwers_gate" \
    -e DJANGO_SECRET_KEY=gate-only-django-secret-key-with-sufficient-length \
    -e NFC_MASTER_KEY=0000000000000000000000000000000000000000000000000000000000000000 \
    "$PY_IMAGE" sh -ec '
      pip install -q --require-hashes -r requirements-dev.lock
      python manage.py migrate --noinput
      python manage.py verify_audit
      python -m pytest -q'
)

run_step "1 compose-config" check_compose
run_step "2 ruff" check_ruff
run_step "3 django-checks" check_django
run_step "4 tests (wegwerp-postgres)" check_tests

echo
echo "================ GATE-RESULTAAT ================"
FAILED=0
for i in "${!STEPS[@]}"; do
  printf '  %-32s %s\n' "${STEPS[$i]}" "${RESULTS[$i]}"
  [ "${RESULTS[$i]}" = "FAIL" ] && FAILED=1
done
echo "================================================"
if [ "$FAILED" -eq 0 ]; then
  echo "GROEN — Playwright en Android draaien hier bewust niet mee."
else
  echo "ROOD — zie de FAIL-stappen (logs in $LOGDIR)."
fi
exit "$FAILED"
