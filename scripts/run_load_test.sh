#!/usr/bin/env sh
set -eu

users="${LOADTEST_USERS:-100}"
concurrency="${LOADTEST_CONCURRENCY:-30}"
port="${LOADTEST_PORT:-18080}"
database="${POSTGRES_DB:-feestbouwers}_loadtest"
container="feestbouwers-loadtest-web"

case "$database" in
  *_loadtest) ;;
  *)
    echo "De tijdelijke databasenaam moet eindigen op _loadtest." >&2
    exit 2
    ;;
esac
case "$port" in
  *[!0-9]*|"")
    echo "LOADTEST_PORT moet een geldig poortnummer zijn." >&2
    exit 2
    ;;
esac

cleanup() {
  docker rm --force "$container" >/dev/null 2>&1 || true
  docker compose exec -T db dropdb --if-exists \
    -U "${POSTGRES_USER:-feestbouwers}" "$database" >/dev/null 2>&1 || true
}
trap cleanup EXIT HUP INT TERM

cleanup
docker compose exec -T db createdb \
  -U "${POSTGRES_USER:-feestbouwers}" "$database"
docker compose run --detach --name "$container" --no-deps \
  --env POSTGRES_DB="$database" \
  --env ALLOWED_HOSTS="127.0.0.1,localhost" \
  --env SECURE_SSL_REDIRECT=0 \
  --env SECURE_COOKIES=0 \
  --env SECURE_HSTS_SECONDS=0 \
  --env TRUST_PROXY_HEADERS=0 \
  --publish "127.0.0.1:${port}:8000" \
  web \
  sh -ec "python manage.py migrate --noinput;
          exec gunicorn feestbouwers.wsgi:application
          --bind 0.0.0.0:8000 --workers 3 --threads 2 --timeout 30"

attempt=0
until docker exec "$container" python -c \
  "import socket; c=socket.create_connection(('127.0.0.1',8000),2); c.close()" \
  2>/dev/null
do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 30 ]; then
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
