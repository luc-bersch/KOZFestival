"""Geheime sleutels voor een installatie zonder secrets-map (Railway).

Op een eigen server staan de Django-sleutel en de NFC-hoofdsleutel als bestand
in ``secrets/``. Railway kent dat niet. Dit script maakt ontbrekende sleutels
één keer aan, bewaart ze in de database en print ze als ``export``-regels voor
het startscript. Een sleutel die als variabele is gezet gaat altijd voor en
wordt niet opgeslagen.

De sleutels staan daarmee naast de gegevens die ze beschermen: wie de database
kan lezen, heeft ze ook. Wil je dat scheiden, zet ze dan als variabele in
Railway (en gebruik voor een bestaande installatie dezelfde waarden).
"""

import os
import secrets
import shlex
import sys
from urllib.parse import unquote, urlparse

import psycopg

GENERATORS = {
    "DJANGO_SECRET_KEY": lambda: secrets.token_urlsafe(64),
    "NFC_MASTER_KEY": lambda: secrets.token_hex(32),
}


def main():
    missing = [name for name in GENERATORS if not os.environ.get(name)]
    if not missing:
        return 0
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("railway_secrets: DATABASE_URL ontbreekt.", file=sys.stderr)
        return 1
    parsed = urlparse(url)
    with psycopg.connect(
        host=parsed.hostname,
        port=parsed.port or 5432,
        dbname=parsed.path.lstrip("/"),
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        autocommit=True,
    ) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS koz_installatie_geheim ("
            "naam text PRIMARY KEY, waarde text NOT NULL, "
            "aangemaakt timestamptz NOT NULL DEFAULT now())"
        )
        for name in missing:
            # ON CONFLICT: twee containers die tegelijk starten kiezen samen één waarde.
            connection.execute(
                "INSERT INTO koz_installatie_geheim (naam, waarde) VALUES (%s, %s) "
                "ON CONFLICT (naam) DO NOTHING",
                (name, GENERATORS[name]()),
            )
            value = connection.execute(
                "SELECT waarde FROM koz_installatie_geheim WHERE naam = %s", (name,)
            ).fetchone()[0]
            print(f"export {name}={shlex.quote(value)}")
            # Naar stderr: stdout wordt door het startscript ingelezen en mag
            # alleen de export-regels bevatten. De waarde zelf komt nooit in de log.
            print(
                f"railway_secrets: {name} komt uit de database. Veiliger is een "
                "eigen variabele in Railway; zie docs/RAILWAY.md.",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
