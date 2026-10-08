from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from uren.db_roles import apply_app_role_grants


class Command(BaseCommand):
    help = (
        "Geeft de applicatierol precies de databaserechten die de app nodig "
        "heeft. Draai als eigenaar van de tabellen (de migrate-service)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--role", default="", help="Standaard DATABASE_APP_ROLE.")

    def handle(self, *args, **options):
        role = options["role"] or settings.DATABASE_APP_ROLE
        if not role:
            raise CommandError("Geef --role of zet DATABASE_APP_ROLE.")
        try:
            applied = apply_app_role_grants(role)
        except RuntimeError as exc:
            raise CommandError(str(exc)) from exc
        if not applied:
            raise CommandError("Alleen PostgreSQL kent aparte databaserollen.")
        self.stdout.write(self.style.SUCCESS(f"Rechten voor {role} toegepast."))
