#!/usr/bin/env bash
# De release-loadtest tegen een WEGWERP-Postgres op een eigen netwerk.
#
# Tot 1.12.0 maakte dit script zijn `_loadtest`-database met
# `docker compose exec db createdb`, dus in de PostgreSQL van productie, en
# draaide het de testserver via `docker compose run web` met de
# productieconfiguratie. De naamcontrole hield schrijven in de echte database
# tegen, maar CPU, geheugen en schijf van de productie-db werden wel belast
# (W-FB-16). Nu dezelfde opzet als scripts/test.sh: eigen container, eigen
# netwerk, eigen credentials, een image gebouwd uit deze werkboom, en een
# teardown die ook bij een onderbroken run afgaat. Er wordt niets van
# compose.yaml, .env of secrets/ gebruikt.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

users="${LOADTEST_USERS:-100}"
concurrency="${LOADTEST_CONCURRENCY:-30}"
port="${LOADTEST_PORT:-18080}"
database="feestbouwers_loadtest"
prefix="${LOADTEST_PREFIX:-feestbouwers-loadtest}"
net="$prefix-net"
pg="$prefix-pg"
container="$prefix-web"
image="$prefix-web:local"
PG_IMAGE="${PG_IMAGE:-$(awk '/^[[:space:]]*image:[[:space:]]*postgres:/{print $2; exit}' "$ROOT/compose.yaml")}"

case "$port" in
  *[!0-9]*|"")
    echo "LOADTEST_PORT moet een geldig poortnummer zijn." >&2
    exit 2
    ;;
esac
[ -n "$PG_IMAGE" ] || { echo "geen postgres-image in compose.yaml" >&2; exit 2; }

cleanup() {
  docker rm --force "$container" "$pg" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
}
trap cleanup EXIT HUP INT TERM
cleanup

password="$(openssl rand -hex 16)"
docker network create "$net" >/dev/null
docker run -d --rm --name "$pg" --network "$net" \
  --tmpfs /var/lib/postgresql/data:rw \
  -e POSTGRES_DB="$database" \
  -e POSTGRES_USER=loadtest \
  -e POSTGRES_PASSWORD="$password" \
  "$PG_IMAGE" >/dev/null
# Niet op pg_isready wachten: die slaagt ook tegen de tijdelijke server die
# postgres tijdens het initialiseren opzet.
for _ in $(seq 1 60); do
  docker exec "$pg" psql -U loadtest -d "$database" -tAc "SELECT 1" >/dev/null 2>&1 && break
  sleep 1
done

docker build -q -t "$image" . >/dev/null
docker run --detach --rm --name "$container" --network "$net" \
  --env DATABASE_URL="postgresql://loadtest:$password@$pg:5432/$database" \
  --env DJANGO_SECRET_KEY="loadtest-$(openssl rand -hex 32)" \
  --env NFC_MASTER_KEY=0000000000000000000000000000000000000000000000000000000000000000 \
  --env ALLOWED_HOSTS="127.0.0.1,localhost" \
  --env SECURE_SSL_REDIRECT=0 \
  --env SECURE_COOKIES=0 \
  --env SECURE_HSTS_SECONDS=0 \
  --env TRUST_PROXY_HEADERS=0 \
  --publish "127.0.0.1:${port}:8000" \
  "$image" \
  sh -ec "python manage.py migrate --noinput;
          exec gunicorn feestbouwers.wsgi:application
          --bind 0.0.0.0:8000 --workers 3 --threads 2 --timeout 30" >/dev/null

attempt=0
until docker exec "$container" python -c \
  "import socket; c=socket.create_connection(('127.0.0.1',8000),2); c.close()" \
  2>/dev/null
do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 60 ]; then
    echo "De tijdelijke loadtestserver werd niet op tijd gezond." >&2
    docker logs "$container" >&2
    exit 1
  fi
  sleep 1
done

docker exec "$container" python scripts/load_test_clocking.py \
  --users "$users" \
  --concurrency "$concurrency" \
  --url "http://127.0.0.1:8000"
