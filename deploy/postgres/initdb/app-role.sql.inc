-- De applicatierol voor web en worker (FB-003).
--
-- Geen superuser, geen eigenaar van de tabellen, geen CREATEDB/CREATEROLE.
-- De rechten op de tabellen zet `manage.py migrate` (de migrate-service, als
-- eigenaar) na afloop goed via uren/db_roles.py; dit script maakt alleen de
-- rol en laat hem verbinden. Idempotent: opnieuw draaien zet het wachtwoord
-- en de attributen opnieuw.
--
-- Aanroepen met psql-variabelen, nooit met de waarden in de tekst:
--   psql -v app_user=feestbouwers_app -v app_password="$(cat …)" -f app-role.sql
\set ON_ERROR_STOP on

SELECT format(
    'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
    :'app_user', :'app_password'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
\gexec

SELECT format(
    'ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
    :'app_user', :'app_password'
)
\gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'app_user')
\gexec
