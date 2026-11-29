"""Passkeys optioneel voor KOZ (besluit van de eigenaar, 29 november 2026).

De urenmodule begint met "verplicht voor iedereen". Voor KOZ is inloggen met een
wachtwoord genoeg: vrijwilligers moeten zonder passkey uitgenodigd kunnen
worden en kunnen klokken. Deze opdracht draait bij elke start (na de
migraties) en zet het beleid één keer op "optioneel", maar alleen zolang nog
nooit iemand het beleid zelf heeft aangepast. Een latere keuze in het beheer
(ook terug naar verplicht) blijft dus staan.
"""

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from uren.audit import record_event
from uren.models import PlatformSettings

REASON = "KOZ: passkeys zijn optioneel; inloggen met een wachtwoord is genoeg (besluit eigenaar, 29-11-2026)."


class Command(BaseCommand):
    help = "Zet het passkeybeleid één keer op optioneel, als niemand het ooit aanpaste. Idempotent."

    def handle(self, *args, **options):
        with transaction.atomic():
            platform, _ = PlatformSettings.objects.select_for_update().get_or_create(
                pk=1, defaults={"name": "KOZ Festival"}
            )
            if (
                platform.passkey_policy != PlatformSettings.PasskeyPolicy.REQUIRED
                or platform.passkey_policy_updated_at is not None
            ):
                self.stdout.write("Passkeybeleid: eerder gekozen, niets veranderd.")
                return
            platform.passkey_policy = PlatformSettings.PasskeyPolicy.OPTIONAL
            platform.passkey_policy_reason = REASON
            platform.passkey_policy_updated_at = timezone.now()
            platform.save(
                update_fields=(
                    "passkey_policy", "passkey_policy_reason", "passkey_policy_updated_at",
                )
            )
            record_event(
                "security.passkey_policy_updated",
                target=platform,
                system=True,
                details={
                    "old_policy": PlatformSettings.PasskeyPolicy.REQUIRED,
                    "new_policy": platform.passkey_policy,
                    "old_reason": "",
                    "reason": REASON,
                },
            )
        self.stdout.write("Passkeybeleid: op optioneel gezet.")
