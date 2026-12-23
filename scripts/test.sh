#!/usr/bin/env bash
# De pytest-suite tegen een WEGWERP-Postgres op een eigen netwerk.
#
# Nooit de productiedatabase: die draait op deze host in dezelfde stack, en een
# testrun die daar per ongeluk tegenaan praat is niet terug te draaien. Daarom
# een eigen container, een eigen netwerk en eigen credentials — en een teardown
# die ook bij een onderbroken run afgaat.
#
# Wordt gebruikt door `make test` én door stap 4 van scripts/gate.sh, zodat er
# maar één plek is waar deze opstelling staat.
#
#   bash scripts/test.sh        de gewone suite (zonder browser)
#   bash scripts/test.sh e2e    de Playwright-suite in Chromium (`make e2e`);
#                               installeert Chromium in de wegwerpcontainer,
#                               duurt zo'n tien minuten
set -euo pipefail
MODE="${1:-unit}"
case "$MODE" in
  unit) PYTEST='python -m pytest -q -p no:cacheprovider' ;;
  # E2E_ARGS="-k design_system" draait een deel van de suite.
  e2e)  PYTEST="python -m playwright install --with-deps chromium >/dev/null
    python -m pytest -q -p no:cacheprovider -o addopts= -m e2e ${E2E_ARGS:-}" ;;
  *) echo "Onbekende modus: $MODE (unit of e2e)" >&2; exit 2 ;;
esac
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Uit de bron gelezen in plaats van hier herhaald.
#
# Deze twee stonden als letterlijke digest in vier respectievelijk drie
# bestanden, die met de hand gelijk moesten blijven. Dat gaat een keer mis, en
# dan bouwt de poort op een ander image dan de stack — precies het verschil dat
# niemand ziet, want beide regels zien er op zichzelf goed uit. Nu is er één
# plek per image: het Dockerfile en compose.yaml.
#
# Wat overblijft is Dockerfile tegenover Dockerfile.backup; die kunnen elkaar
# niet lezen. Stap 2 van deze poort bewaakt dat en blokkeert zodra dezelfde tag
# er op twee verschillende digests staat.
#
# De omgevingsvariabelen blijven werken; ze overschrijven wat hier wordt gelezen.
PY_IMAGE="${PY_IMAGE:-$(awk '/^FROM /{print $2; exit}' "$ROOT/Dockerfile")}"
PG_IMAGE="${PG_IMAGE:-$(awk '/^[[:space:]]*image:[[:space:]]*postgres:/{print $2; exit}' "$ROOT/compose.yaml")}"
PG_CONTAINER="${GATE_PG_CONTAINER:-feestbouwers-gate-pg}"
NET="${GATE_NET:-feestbouwers-gate-net}"

cleanup() {
  docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup

docker network create "$NET" >/dev/null
docker run -d --rm --name "$PG_CONTAINER" --network "$NET" \
  -e POSTGRES_DB=feestbouwers_gate \
  -e POSTGRES_USER=feestbouwers \
  -e POSTGRES_PASSWORD=gate-only-password \
  "$PG_IMAGE" >/dev/null
# Niet op pg_isready wachten: die slaagt ook tegen de tijdelijke server die
# postgres tijdens het initialiseren opzet, waarna de echte herstart de eerste
# verbinding weggooit. Wachten op een query die het echt doet.
for _ in $(seq 1 60); do
  docker exec "$PG_CONTAINER" psql -U feestbouwers -d feestbouwers_gate -tAc "SELECT 1" >/dev/null 2>&1 && break
  sleep 1
done

# /src blijft read-only: een testrun hoort de broncode niet te kunnen wijzigen.
# STATIC_ROOT moet daarom bùiten die mount liggen. Whitenoise' manifest-storage
# schrijft bij het opzetten van een test naar STATIC_ROOT, en met de default
# (BASE_DIR/staticfiles) viel de hele suite om op `[Errno 30] Read-only file
# system: '/src/staticfiles'` — alle tests faalden bij setup, niet op hun eigen
# inhoud. Een tmpfs óver /src/staticfiles kan niet: de mountpoint valt binnen de
# read-only bind mount en is dus niet aan te maken.
docker run --rm --network "$NET" -v "$ROOT":/src:ro -w /src \
  --tmpfs /var/tmp/staticfiles:rw,mode=1777 \
  -e STATIC_ROOT=/var/tmp/staticfiles \
  -e DATABASE_URL="postgresql://feestbouwers:gate-only-password@$PG_CONTAINER:5432/feestbouwers_gate" \
  -e DJANGO_SECRET_KEY=gate-only-django-secret-key-with-sufficient-length \
  -e NFC_MASTER_KEY=0000000000000000000000000000000000000000000000000000000000000000 \
  -e DJANGO_ALLOW_ASYNC_UNSAFE=1 \
  "$PY_IMAGE" sh -ec '
    pip install -q --require-hashes -r requirements-dev.lock
    python scripts/fetch_sepa_schemas.py
    python manage.py migrate --noinput
    python manage.py verify_audit
    '"$PYTEST"
