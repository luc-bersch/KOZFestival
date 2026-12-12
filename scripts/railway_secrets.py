"""Geheime sleutels voor een installatie zonder secrets-map (Railway).

Op een eigen server staan de Django-sleutel en de NFC-hoofdsleutel als bestand
in ``secrets/``. Railway kent dat niet. Dit script maakt ontbrekende sleutels
één keer aan, bewaart ze in de database en print ze als ``export``-regels voor
het startscript. Een sleutel die als variabele is gezet gaat altijd voor en
wordt niet opgeslagen; stond hij al in de database, dan wordt die kopie
verwijderd zodra de variabele dezelfde waarde heeft.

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

def _vapid_key():
    """De sleutel waarmee de app pushmeldingen ondertekent (uren/push.py)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    return ec.generate_private_key(ec.SECP256R1()).private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


GENERATORS = {
    "DJANGO_SECRET_KEY": lambda: secrets.token_urlsafe(64),
    "NFC_MASTER_KEY": lambda: secrets.token_hex(32),
    # Pushmeldingen (crew en bezoekers). Een nieuwe sleutel maakt bestaande
    # abonnementen ongeldig; daarom één keer aanmaken en bewaren.
    "VAPID_PRIVATE_KEY": _vapid_key,
}


def _connect(url):
    parsed = urlparse(url)
    return psycopg.connect(
        host=parsed.hostname,
        port=parsed.port or 5432,
        dbname=parsed.path.lstrip("/"),
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        autocommit=True,
    )


def same_key(stored, variable):
    """Is de variabele dezelfde sleutel als de kopie in de database?

    Gewone sleutels (Django, NFC) moeten letterlijk gelijk zijn: de app leest
    ze zoals ze zijn. Een PEM-sleutel (VAPID) vergelijken we op wat hij is:
    Railway haalt de laatste regelovergang weg en plakken kan regeleinden
    veranderen. Leest een van de twee niet, dan blijft de kopie staan.
    """
    if "PRIVATE KEY" not in stored:
        return stored == variable
    from cryptography.hazmat.primitives.serialization import (
        Encoding, NoEncryption, PrivateFormat, load_pem_private_key,
    )

    def der(pem):
        key = load_pem_private_key(pem.strip().encode(), password=None)
        return key.private_bytes(Encoding.DER, PrivateFormat.PKCS8, NoEncryption())

    try:
        return der(stored) == der(variable)
    except ValueError:
        return False


def _clean_up(connection, names):
    """Haalt een sleutel uit de database zodra hij als variabele is gezet.

    Alleen als de variabele dezelfde waarde heeft: dan is de kopie in de
    database overbodig en alleen nog een risico (elke dump of back-up bevat
    hem). Wijkt de variabele af, dan blijft de rij staan en volgt een
    waarschuwing: met een andere sleutel werken bestaande pasjes, stickers en
    sessies niet meer, en dat hoort een bewuste keuze te zijn.
    """
    exists = connection.execute("SELECT to_regclass('koz_installatie_geheim')").fetchone()[0]
    if not exists:
        return
    for name in names:
        row = connection.execute(
            "SELECT waarde FROM koz_installatie_geheim WHERE naam = %s", (name,)
        ).fetchone()
        if row is None:
            continue
        if same_key(row[0], os.environ[name]):
            connection.execute("DELETE FROM koz_installatie_geheim WHERE naam = %s", (name,))
            print(
                f"railway_secrets: {name} staat nu als variabele; de kopie in de "
                "database is verwijderd.",
                file=sys.stderr,
            )
        else:
            print(
                f"railway_secrets: LET OP, de variabele {name} wijkt af van de sleutel "
                "waarmee deze installatie is begonnen. De oude staat nog in de database; "
                "zie docs/RAILWAY.md.",
                file=sys.stderr,
            )


def main():
    missing = [name for name in GENERATORS if not os.environ.get(name)]
    present = [name for name in GENERATORS if name not in missing]
    url = os.environ.get("DATABASE_URL")
    if not url:
        if not missing:
            return 0
        print("railway_secrets: DATABASE_URL ontbreekt.", file=sys.stderr)
        return 1
    with _connect(url) as connection:
        if present:
            _clean_up(connection, present)
        if not missing:
            return 0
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
        # Zodat de app aan beheerders kan laten zien dat dit nog open staat.
        print(f"export KOZ_SECRETS_FROM_DATABASE={shlex.quote(','.join(missing))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
