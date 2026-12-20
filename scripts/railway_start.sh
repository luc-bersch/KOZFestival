#!/bin/sh
# Start van de app op Railway: één container die alles doet.
#
# Op een eigen server (compose.yaml) zijn web, worker, migraties en back-up
# aparte containers. Railway draait één proces per service, dus hier lopen de
# worker en de taakherinneringen als achtergrondproces naast de webserver.
# Stopt de webserver, dan stopt de container en start Railway hem opnieuw.
set -eu

# Ontbrekende sleutels één keer aanmaken en uit de database lezen.
secrets_env="$(python scripts/railway_secrets.py)"
eval "$secrets_env"

python manage.py migrate --noinput
# De eerste beheerder komt er pas als er een wachtwoord voor is opgegeven;
# zonder dat start de app gewoon, alleen kan er nog niemand inloggen.
if [ -n "${INITIAL_ADMIN_PASSWORD:-}" ]; then
  python manage.py ensure_initial_admin
else
  echo "Geen INITIAL_ADMIN_PASSWORD gezet: eerste beheerder overgeslagen."
fi
# Huisstijl, passkeybeleid en de eenmalige stappen, in één proces
# (festival/management/commands/koz_eenmalig.py).
python manage.py koz_eenmalig || echo "koz_eenmalig mislukt; de app start gewoon."

# Vanaf hier verbindt de app als de beperkte rol koz_app, niet als eigenaar:
# dan kan ook een lek in de app het auditlog niet wissen of de triggers
# uitzetten (uren/management/commands/koz_app_rol.py). Lukt dat niet, dan
# start de app als eigenaar en staat dat in het log. Noodknop: zet de
# variabele KOZ_APP_ROL=0.
if [ "${KOZ_APP_ROL:-1}" = "1" ]; then
  # Alleen de ene exportregel overnemen, niets anders wat op stdout belandt.
  if role_env="$(python manage.py koz_app_rol | grep '^export DATABASE_URL=')" && [ -n "$role_env" ]; then
    eval "$role_env"
  else
    echo "LET OP: beperkte databaserol mislukt; de app verbindt als eigenaar."
  fi
fi

# Het ankerpunt van de auditketen. Met een bucket staat het daar (blijft over
# herstarts heen); anders in /tmp, dat een herstart niet overleeft.
if [ -n "${MEDIA_BUCKET:-}" ] && [ -n "${MEDIA_ENDPOINT:-}" ] && [ -n "${MEDIA_ACCESS_KEY_ID:-}" ] && [ -n "${MEDIA_SECRET_ACCESS_KEY:-}" ]; then
  export AUDIT_CHECKPOINT_PATH="${AUDIT_CHECKPOINT_PATH:-bucket:audit/checkpoint.json}"
else
  export AUDIT_CHECKPOINT_PATH="${AUDIT_CHECKPOINT_PATH:-/tmp/audit-checkpoint.json}"
fi

sh -c 'while true; do python manage.py festival_herinneringen || true; sleep 3600; done' &

# Elk uur: is een factuur van een sponsordeal verstuurd of betaald (WeFact)?
sh -c 'while true; do python manage.py sponsoring_facturen || true; sleep 3600; done' &

sh -c 'while true; do python manage.py runworker --interval 60 || true; sleep 10; done' &

# Opnames van vergaderingen uitschrijven: elke twintig seconden een ronde.
sh -c 'while true; do python manage.py festival_opnames --lus 20 || true; sleep 10; done' &

# Pushmeldingen voor bezoekers: elke halve minuut een ronde.
sh -c 'while true; do python manage.py bezoekers_meldingen --lus 30 || true; sleep 10; done' &

# De lussen hierboven zijn eigen processen (sh -c), geen kopie van dit script:
# zo zien ze alleen de omgeving van nu, met de beperkte databaserol, en niet
# meer de oorspronkelijke DATABASE_URL van de eigenaar.
exec gunicorn feestbouwers.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}" \
  --workers "${WEB_WORKERS:-2}" --threads "${WEB_THREADS:-4}" --timeout 30 \
  --logger-class feestbouwers.request_logging.RouteLogger \
  --access-logfile - --error-logfile - \
  --no-control-socket --worker-tmp-dir /dev/shm
