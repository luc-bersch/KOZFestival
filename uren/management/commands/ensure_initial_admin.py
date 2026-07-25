import os
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from uren.audit import record_event
from uren.models import User


class Command(BaseCommand):
    help = "Maakt idempotent de initiële beheerder uit omgevingsvariabelen."

    def handle(self, *args, **options):
        # Primary idempotency guard: once any active admin exists the bootstrap
        # never runs again. Because the last active admin cannot be deleted,
        # blocked or demoted, "no active admin" is only reachable on a fresh
        # install -- so a deliberately removed admin is never recreated, even
        # when this runs on every ``web`` start.
        if User.objects.filter(
            is_admin=True,
            status=User.Status.ACTIVE,
            is_active=True,
        ).exists():
            self.stdout.write("Er is al een actieve beheerder; bootstrap overgeslagen.")
            return

        username = os.environ.get("INITIAL_ADMIN_USERNAME", "").strip()
        if not username:
            self.stdout.write("Geen INITIAL_ADMIN_USERNAME ingesteld; bootstrap overgeslagen.")
            return

        if User.objects.filter(username=username).exists():
            self.stdout.write(
                f"Initiële beheerder '{username}' bestaat al; niets gewijzigd."
            )
            return

        password = os.environ.get("INITIAL_ADMIN_PASSWORD", "")
        password_file = os.environ.get("INITIAL_ADMIN_PASSWORD_FILE", "").strip()
        if not password and password_file:
            path = Path(password_file)
            try:
                if path.is_file():
                    password = path.read_text().strip()
            except OSError as exc:
                raise CommandError(
                    f"INITIAL_ADMIN_PASSWORD_FILE '{path}' kan niet worden gelezen: "
                    f"{exc.strerror or exc}."
                ) from exc
        if not password:
            raise CommandError(
                "INITIAL_ADMIN_PASSWORD of een leesbaar "
                "INITIAL_ADMIN_PASSWORD_FILE is verplicht voor de eerste aanmaak."
            )
        if len(password) < 12:
            raise CommandError("Het initiële adminwachtwoord moet minimaal 12 tekens lang zijn.")

        full_name = os.environ.get("INITIAL_ADMIN_FULL_NAME", "").strip()
        if not full_name:
            raise CommandError("INITIAL_ADMIN_FULL_NAME is verplicht.")
        email = os.environ.get("INITIAL_ADMIN_EMAIL", "").strip() or None

        with transaction.atomic():
            if User.objects.select_for_update().filter(username=username).exists():
                self.stdout.write(
                    f"Initiële beheerder '{username}' is gelijktijdig aangemaakt."
                )
                return
            admin = User.objects.create_superuser(
                username=username,
                password=password,
                full_name=full_name,
                email=email,
            )
            record_event(
                "account.initial_admin_created",
                actor=admin,
                target=admin,
                details={"bootstrap": True},
            )
        self.stdout.write(
            self.style.SUCCESS(f"Initiële beheerder '{username}' aangemaakt.")
        )
