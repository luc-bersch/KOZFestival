"""Passkeys voor KOZ, bij elke start (na de migraties).

1. Optioneel (besluit van de eigenaar, 29 november 2026). De urenmodule begint
   met "verplicht voor iedereen". Voor KOZ is inloggen met een wachtwoord
   genoeg. Het beleid gaat één keer naar "optioneel", maar alleen zolang nog
   nooit iemand het beleid zelf heeft aangepast; een latere keuze in het
   beheer (ook terug naar verplicht) blijft staan.
2. Een nieuw adres. Een passkey hoort bij één adres (PASSKEY_RP_ID). Verhuist
   de app (crew.koz-festival.nl), dan werken de oude passkeys niet meer, maar
   tellen ze nog als "gekoppeld": wie er een had, kon dan niet opnieuw koppelen
   en een beheerder kon het beleid niet meer aanpassen. Daarom worden ze bij
   een nieuw adres ingetrokken. De eerste keer wordt alleen het adres onthouden.
"""

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from festival.backstage import covers
from uren.audit import record_event
from uren.models import Passkey, PlatformSettings

REASON = "KOZ: passkeys zijn optioneel; inloggen met een wachtwoord is genoeg (besluit eigenaar, 29-11-2026)."


class Command(BaseCommand):
    help = "Passkeybeleid eenmalig op optioneel; passkeys van een oud adres intrekken. Idempotent."

    def handle(self, *args, **options):
        with transaction.atomic():
            platform, _ = PlatformSettings.objects.select_for_update().get_or_create(
                pk=1, defaults={"name": "KOZ Festival"}
            )
            self._policy(platform)
            self._address(platform)

    def _policy(self, platform):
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
            update_fields=("passkey_policy", "passkey_policy_reason", "passkey_policy_updated_at")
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

    @staticmethod
    def _deliberate(address):
        """Is dit een echt adres waar de app nu op draait? Alleen dan trekt een
        ander adres de oude passkeys in."""
        if not address or "." not in address or address == "localhost":
            return False
        return not settings.CREW_HOST or covers(address)

    def _address(self, platform):
        current = settings.PASSKEY_RP_ID
        previous = platform.passkey_rp_id
        if previous == current:
            return
        if previous and not self._deliberate(current):
            # Een ontbrekende of verkeerd getypte variabele is geen verhuizing.
            # Intrekken is niet terug te draaien, en wie geen passkey meer
            # heeft, hoeft bij optioneel beleid ook niets meer te bevestigen.
            self.stdout.write(
                f"Passkeys: PASSKEY_RP_ID is nu {current or '(leeg)'}, maar de passkeys horen bij "
                f"{previous}. Dat lijkt geen verhuizing: er is niets ingetrokken. Zet de variabele goed."
            )
            return
        revoked = 0
        update = ["passkey_rp_id"]
        if previous:
            moment = timezone.now()
            revoked = Passkey.objects.filter(revoked_at__isnull=True).update(revoked_at=moment)
            platform.passkey_rp_changed_at = moment
            update.append("passkey_rp_changed_at")
            record_event(
                "passkey.revoked_new_address",
                target=platform,
                system=True,
                details={"old": previous, "new": current, "passkeys": revoked},
            )
        platform.passkey_rp_id = current
        platform.save(update_fields=update)
        self.stdout.write(
            f"Passkeys: adres {current}" + (f", {revoked} van {previous} ingetrokken." if previous else " onthouden.")
        )
