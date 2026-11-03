#!/bin/sh
# Maakt de applicatierol aan (FB-003). Draait vanzelf bij de eerste start van
# een lege database (docker-entrypoint-initdb.d), en met de hand op een
# bestaande database:
#
#   docker compose exec -T db sh /docker-entrypoint-initdb.d/10-app-role.sh
#
# Doet niets zolang POSTGRES_APP_USER leeg is; dan verbindt de app nog als
# eigenaar, zoals vóór 1.11.0.
set -eu
app_user="${POSTGRES_APP_USER:-}"
password_file="${POSTGRES_APP_PASSWORD_FILE:-/run/secrets/postgres_app_password}"
if [ -z "$app_user" ]; then
  echo "10-app-role: POSTGRES_APP_USER is leeg — geen applicatierol aangemaakt."
  exit 0
fi
if [ "$app_user" = "${POSTGRES_USER:-postgres}" ]; then
  echo "10-app-role: POSTGRES_APP_USER mag niet gelijk zijn aan POSTGRES_USER." >&2
  exit 1
fi
# Bij een verse database draait dit script als gebruiker postgres, die het
# secret van de app (uid 10001, modus 0600) niet kan lezen. Dan geen rol met
# een leeg wachtwoord maken: de migrate-service maakt hem aan (uren/db_roles.py).
app_password="$(cat "$password_file" 2>/dev/null || true)"
if [ -z "$app_password" ]; then
  echo "10-app-role: $password_file niet leesbaar of leeg; de migrate-service maakt de rol aan."
  exit 0
fi
psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname "${POSTGRES_DB:-postgres}" \
  -v app_user="$app_user" -v app_password="$app_password" \
  -f /docker-entrypoint-initdb.d/app-role.sql.inc
echo "10-app-role: rol $app_user staat klaar; de rechten zet de migrate-service."
