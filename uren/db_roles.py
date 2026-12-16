"""Rechten van de applicatierol in PostgreSQL (FB-003).

Web en worker verbonden als de ``POSTGRES_USER`` die het officiële image als
superuser aanmaakt. Dan beschermt geen enkele trigger iets: die rol kan ze
uitschakelen, de audittabel leegmaken en tijdstippen verzetten. De app krijgt
daarom een eigen rol zonder superuser, zonder eigendom van de tabellen en met
alleen de rechten die zij nodig heeft:

* gewone DML op de tabellen van de app;
* op ``uren_auditevent`` alleen SELECT en INSERT — wijzigen en verwijderen kan
  niet, ook niet met de oude sessievlag;
* op ``uren_auditchainanchor`` alleen SELECT; het anker beweegt via de
  SECURITY DEFINER-functie ``uren_prune_audit_prefix``, die als eigenaar draait
  en alleen een prefix van minstens een jaar oud weghaalt;
* geen TRUNCATE, REFERENCES of TRIGGER, en geen schrijfrechten op
  ``django_migrations``.

Migraties draaien als eigenaar (de ``migrate``-service). Daarna past
``apply_app_role_grants`` deze rechten opnieuw toe, zodat een nieuwe tabel
meteen goed staat en de beperkingen op de audittabellen niet kunnen wegzakken.
"""

from django.db import connection, transaction

# Tabellen waar de app alleen mag lezen en toevoegen.
APPEND_ONLY_FOR_APP = ("uren_auditevent",)
# Tabellen waar de app alleen mag lezen.
READ_ONLY_FOR_APP = ("uren_auditchainanchor", "django_migrations")
# Tabellen waar de app niet bij mag: de sleutels die het startscript op Railway
# als eigenaar leest (scripts/railway_secrets.py). Een lek in de app mag ze niet
# kunnen uitlezen.
NO_ACCESS_FOR_APP = ("koz_installatie_geheim",)


def apply_app_role_grants(role, using_connection=None):
    """Zet de rechten van ``role`` goed. Idempotent; draait als eigenaar."""
    conn = using_connection or connection
    if conn.vendor != "postgresql" or not role:
        return False
    quote = conn.ops.quote_name
    target = quote(role)
    with transaction.atomic(using=conn.alias), conn.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role])
        if cursor.fetchone() is None:
            raise RuntimeError(
                f"De databaserol {role!r} bestaat niet. Maak hem eerst aan; zie "
                "deploy/postgres/initdb/10-app-role.sh."
            )
        cursor.execute(
            "SELECT rolsuper FROM pg_roles WHERE rolname = %s", [role]
        )
        if cursor.fetchone()[0]:
            raise RuntimeError(
                f"De databaserol {role!r} is superuser; dan beschermen de triggers niets."
            )
        cursor.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        )
        tables = [row[0] for row in cursor.fetchall()]
        statements = [
            f"GRANT USAGE ON SCHEMA public TO {target}",
            f"REVOKE CREATE ON SCHEMA public FROM {target}",
            f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {target}",
            # Nieuwe tabellen en reeksen van de eigenaar krijgen deze rechten
            # vanzelf; ``post_migrate`` haalt de uitzonderingen er weer af.
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {target}",
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {target}",
        ]
        for table in tables:
            name = quote(table)
            statements.append(f"REVOKE ALL ON TABLE {name} FROM {target}")
            if table in NO_ACCESS_FOR_APP:
                continue
            if table in APPEND_ONLY_FOR_APP:
                statements.append(f"GRANT SELECT, INSERT ON TABLE {name} TO {target}")
            elif table in READ_ONLY_FOR_APP:
                statements.append(f"GRANT SELECT ON TABLE {name} TO {target}")
            else:
                statements.append(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {name} TO {target}"
                )
        cursor.execute(
            "SELECT 1 FROM pg_proc WHERE proname = 'uren_prune_audit_prefix'"
        )
        if cursor.fetchone() is not None:
            # Een dump zonder rechten (``--no-privileges``) zet na een herstel
            # de standaard-EXECUTE voor PUBLIC terug; daarom elke keer opnieuw.
            statements.append(
                "REVOKE ALL ON FUNCTION uren_prune_audit_prefix(timestamptz) FROM PUBLIC"
            )
            statements.append(
                f"GRANT EXECUTE ON FUNCTION uren_prune_audit_prefix(timestamptz) TO {target}"
            )
        for statement in statements:
            cursor.execute(statement)
    return True


def ensure_app_role(role, password, using_connection=None):
    """Maak de applicatierol aan of zet zijn wachtwoord gelijk aan het secret.

    Draait als eigenaar in de migrate-service. Het init-script van Postgres
    kon dit bij een verse installatie niet: het draait als gebruiker
    ``postgres`` en kan het secret van de app (uid 10001, modus 0600) niet
    lezen, waarna de rol een leeg wachtwoord kreeg en web niet startte.
    """
    conn = using_connection or connection
    if conn.vendor != "postgresql" or not role or not password:
        return False
    from psycopg import sql

    conn.ensure_connection()
    raw = conn.connection
    with conn.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role])
        verb = "ALTER" if cursor.fetchone() else "CREATE"
        cursor.execute(
            sql.SQL(
                "{} ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS PASSWORD {}"
            )
            .format(sql.SQL(verb), sql.Identifier(role), sql.Literal(password))
            .as_string(raw)
        )
        cursor.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}")
            .format(sql.Identifier(conn.settings_dict["NAME"]), sql.Identifier(role))
            .as_string(raw)
        )
    return True


def derived_password(secret_key, role):
    """Een vast wachtwoord voor de rol, afgeleid van de geheime sleutel van de
    app. Zo hoeft het nergens bewaard te worden en blijft het gelijk over
    herstarts heen: een oude container die tijdens een uitrol nog draait, kan
    dan nog steeds verbinden."""
    import hashlib
    import hmac

    return hmac.new(secret_key.encode(), f"koz-app-db:{role}".encode(), hashlib.sha256).hexdigest()


def _app_role_password(settings):
    path = getattr(settings, "DATABASE_APP_PASSWORD_FILE", "")
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def apply_grants_after_migrate(sender, using="default", **kwargs):
    from django.conf import settings
    from django.db import connections

    role = getattr(settings, "DATABASE_APP_ROLE", "")
    if role:
        ensure_app_role(role, _app_role_password(settings), connections[using])
        apply_app_role_grants(role, connections[using])
