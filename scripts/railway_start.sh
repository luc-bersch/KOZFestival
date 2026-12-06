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
python manage.py koz_huisstijl
# Passkeys optioneel, één keer en alleen als niemand het beleid ooit koos.
python manage.py koz_passkeybeleid
# Eén keer: de bezoekersapp van 2027 klaarzetten en openen (zie het commando).
python manage.py koz_bezoekersapp_2027 || echo "koz_bezoekersapp_2027 mislukt; de app start gewoon."
# Eén keer: de teksten (veelgestelde vragen, paklijst) van stap 4.
python manage.py koz_bezoekersapp_teksten || echo "koz_bezoekersapp_teksten mislukt; de app start gewoon."
python manage.py koz_bezoekersapp_podia || echo "koz_bezoekersapp_podia mislukt; de app start gewoon."
# Eén keer: de teksten met [haken] (EHBO, hulp, kind kwijt, garderobe) invullen.
python manage.py koz_bezoekersapp_hulpteksten || echo "koz_bezoekersapp_hulpteksten mislukt; de app start gewoon."
python manage.py koz_bezoekersapp_bereikbaarheid || echo "koz_bezoekersapp_bereikbaarheid mislukt; de app start gewoon."
# Eén keer: de takenlijst Na het festival, met het eerste punt (zie het commando).
python manage.py koz_na_het_festival || echo "koz_na_het_festival mislukt; de app start gewoon."
# Eén keer: de sponsorpakketten uit de brochure van 2027 (zie het commando).
python manage.py koz_sponsorpakketten_2027 || echo "koz_sponsorpakketten_2027 mislukt; de app start gewoon."

# Het ankerpunt van de auditketen; /tmp is hier de enige schrijfbare plek en
# overleeft een herstart niet. Een vaste plek vraagt een Railway-volume.
export AUDIT_CHECKPOINT_PATH="${AUDIT_CHECKPOINT_PATH:-/tmp/audit-checkpoint.json}"

(
  while true; do
    python manage.py festival_herinneringen || true
    sleep 3600
  done
) &

# Elk uur: is een factuur van een sponsordeal verstuurd of betaald (WeFact)?
(
  while true; do
    python manage.py sponsoring_facturen || true
    sleep 3600
  done
) &

(
  while true; do
    python manage.py runworker --interval 60 || true
    sleep 10
  done
) &

# Pushmeldingen voor bezoekers: elke halve minuut een ronde.
(
  while true; do
    python manage.py bezoekers_meldingen --lus 30 || true
    sleep 10
  done
) &

exec gunicorn feestbouwers.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}" \
  --workers "${WEB_WORKERS:-2}" --threads "${WEB_THREADS:-4}" --timeout 30 \
  --logger-class feestbouwers.request_logging.RouteLogger \
  --access-logfile - --error-logfile - \
  --no-control-socket --worker-tmp-dir /dev/shm
