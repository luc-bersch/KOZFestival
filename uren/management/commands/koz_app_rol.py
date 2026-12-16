"""Railway: laat de app verbinden met een eigen, beperkte databaserol (S13).

Op Railway is er één databasegebruiker, de eigenaar (superuser). Verbindt de
app daarmee, dan beschermen de triggers op het auditlog niets: die rol kan ze
uitschakelen. Dit commando draait in het startscript als eigenaar, na de
migraties:

1. maakt de rol ``koz_app`` aan (of zet zijn wachtwoord gelijk), zonder
   superuser en zonder eigendom van tabellen;
2. geeft hem precies de rechten uit ``uren.db_roles`` (auditlog alleen lezen
   en toevoegen, de sleutels van de installatie helemaal niet);
3. print één regel ``export DATABASE_URL=...`` met die rol, die het
   startscript overneemt voor de webserver en de achtergrondtaken.

Het wachtwoord is afgeleid van de geheime sleutel van de app
(``db_roles.derived_password``): niets om te bewaren, en gelijk over
herstarts heen. Print nooit iets anders naar stdout: het startscript voert
die uit.
"""

import os
import shlex
from urllib.parse import quote, unquote, urlparse, urlunparse

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from uren.db_roles import apply_app_role_grants, derived_password, ensure_app_role

ROLE = "koz_app"


def url_for(owner_url, role, password):
    parsed = urlparse(owner_url)
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    netloc = f"{quote(role, safe='')}:{quote(password, safe='')}@{host}"
    return urlunparse(parsed._replace(netloc=netloc))


def can_log_in(url):
    """Kan deze URL verbinden en de tabellen van de app lezen?"""
    import psycopg

    parsed = urlparse(url)
    try:
        with psycopg.connect(
            host=parsed.hostname,
            port=parsed.port or 5432,
            dbname=parsed.path.lstrip("/"),
            user=unquote(parsed.username or ""),
            password=unquote(parsed.password or ""),
            connect_timeout=5,
        ) as conn:
            conn.execute("SELECT 1 FROM django_migrations LIMIT 1")
        return True
    except psycopg.Error:
        return False


class Command(BaseCommand):
    help = "Maakt de beperkte databaserol voor de app en print de DATABASE_URL ervoor."

    def add_arguments(self, parser):
        parser.add_argument("--role", default=ROLE)

    def handle(self, *args, **options):
        owner_url = os.environ.get("DATABASE_URL", "")
        if not owner_url:
            raise CommandError("Geen DATABASE_URL.")
        if settings.SECRET_KEY.startswith("dev-only"):
            raise CommandError("Geen echte geheime sleutel: dan is het wachtwoord te raden.")
        role = options["role"]
        password = derived_password(settings.SECRET_KEY, role)
        url = url_for(owner_url, role, password)
        try:
            # Werkt het wachtwoord al, dan niet opnieuw zetten: zo staat het
            # niet bij elke start in een databaselog.
            if not can_log_in(url):
                ensure_app_role(role, password)
            apply_app_role_grants(role)
            # Pas omschakelen als de rol echt kan inloggen en de tabellen ziet.
            if not can_log_in(url):
                raise RuntimeError("inloggen als de rol lukt niet")
        except Exception as exc:  # noqa: BLE001 - het startscript valt terug op de eigenaar
            raise CommandError(f"Databaserol {role} lukt niet: {exc.__class__.__name__}") from exc
        self.stderr.write(f"Databaserol {role} klaar; de app verbindt daarmee.")
        self.stdout.write(f"export DATABASE_URL={shlex.quote(url)}\n")
