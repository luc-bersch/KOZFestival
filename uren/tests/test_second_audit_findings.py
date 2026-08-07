"""Regressietests bij de bevindingen uit de tweede volledige audit.

Elke test hieronder faalt op de code van vóór de bijbehorende fix. Ze staan
bewust apart van ``test_audit_findings.py``: dat bestand hoort bij de eerdere
ronde, en het is bij een volgende audit prettig te zien welke bevinding wanneer
is gevonden.
"""

from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren.audit import record_event
from uren.models import (
    AuditChainAnchor,
    AuditEvent,
    ClockMode,
    Kiosk,
    TimeEntry,
)
from uren.retention import enforce_retention, retention_preview
from uren.security import hash_token, issue_qr_payload

from .factories import location, mark_recent, passkey, user


@override_settings(
    PRIVACY_HOURS_RETENTION_YEARS=1,
    PRIVACY_AUDIT_RETENTION_YEARS=1,
)
class AuditPrefixPruningTests(TestCase):
    """De bewaartermijn moet een aaneengesloten begin van de keten wegnemen.

    Snoeien op ``occurred_at`` sloeg een gat in het midden zodra die volgorde
    ook maar één keer afweek van de ketenpositie: de eerste overlevende
    gebeurtenis hield dan een ``previous_hash`` die nergens meer op sloeg en
    ``verify_audit`` faalde voorgoed.
    """

    # De tijdstempels worden bij het schrijven gezet, niet achteraf verzet: de
    # append-only trigger staat een UPDATE terecht niet toe. Met een bevroren
    # klok ontstaat dezelfde toestand die een server met een verspringende klok
    # ook zou opleveren, zonder ergens omheen te hoeven werken.
    OUD = "2025-01-01 12:00:00"
    NU = "2026-06-01 12:00:00"

    def _event(self, moment, index):
        with freeze_time(moment):
            record_event("test.chain", details={"index": index})

    def test_a_chain_with_disordered_timestamps_still_verifies_after_pruning(self):
        # Positie 3 valt ná de grens terwijl 1, 2 en 4 eromheen ervóór vallen.
        # Precies die omkering sloeg een gat in de keten toen er op tijd werd
        # gesnoeid in plaats van op ketenpositie.
        for index, moment in enumerate(
            (self.OUD, self.OUD, self.NU, self.OUD, self.NU, self.NU)
        ):
            self._event(moment, index)
        events = list(AuditEvent.objects.order_by("sequence"))
        now = timezone.now()

        counts = enforce_retention(now=now)

        # De prefix loopt tot en met de hoogste positie die vóór de grens viel:
        # dat is nummer 4, inclusief de afwijkende nummer 3 die er tussenin zit.
        self.assertEqual(counts["audit_events"], 4)
        self.assertEqual(
            [event.sequence for event in AuditEvent.objects.order_by("sequence")][:2],
            [events[4].sequence, events[5].sequence],
        )

        anchor = AuditChainAnchor.objects.get(pk=1)
        self.assertEqual(anchor.previous_hash, events[3].event_hash)
        self.assertEqual(anchor.last_sequence, events[3].sequence)

        output = StringIO()
        call_command("verify_audit", stdout=output)
        self.assertIn("geldig", output.getvalue())

    def test_the_preview_counts_what_the_enforcement_deletes(self):
        for index, moment in enumerate((self.OUD, self.NU, self.OUD, self.NU, self.NU)):
            self._event(moment, index)
        now = timezone.now()

        announced = retention_preview(now=now)["audit_events"]
        deleted = enforce_retention(now=now)["audit_events"]
        self.assertEqual(announced, 3)
        self.assertEqual(announced, deleted)


class AdminCorrectionCycleTests(TestCase):
    """Een correctie in een afgesloten urenperiode moet botsen met haar eigen
    buren, niet met die van de huidige periode."""

    def setUp(self):
        self.admin = user(username="correctie", full_name="Cas Correct", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.volunteer = user(username="oudperiode", full_name="Ollie Oud")

    def _entry(self, start, minutes, cycle):
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=start,
            ended_at=start + timedelta(minutes=minutes),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        TimeEntry.objects.filter(pk=entry.pk).update(hours_cycle=cycle)
        entry.refresh_from_db()
        return entry

    def test_an_overlap_inside_a_closed_period_is_still_refused(self):
        base = timezone.now() - timedelta(days=30)
        buur = self._entry(base, 120, cycle=1)
        doelwit = self._entry(base + timedelta(hours=5), 60, cycle=1)

        self.volunteer.current_hours_cycle = 2
        self.volunteer.save(update_fields=("current_hours_cycle",))

        # Verschuif de tweede registratie boven op de eerste. Werd de
        # overlapcontrole tegen de huidige periode gedaan, dan zat `buur` niet
        # in die verzameling en glipte deze correctie er ongemerkt door.
        response = self.client.post(
            reverse("admin_entry_edit", args=[doelwit.pk]),
            {
                "started_at": timezone.localtime(buur.started_at).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "ended_at": timezone.localtime(buur.ended_at).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "note": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "overlapt met een bestaande registratie")
        doelwit.refresh_from_db()
        self.assertEqual(doelwit.started_at, base + timedelta(hours=5))


class KioskImageRateLimitTests(TestCase):
    """De openbare QR-afbeelding telde per kiosk. Wie de code scande had het
    token, en kon daarmee het scherm zelf op 429 zetten."""

    def setUp(self):
        self.kiosk = Kiosk.objects.create(
            name="Tablet",
            location=location(),
            clock_mode=ClockMode.TOGGLE,
            credential_hash=hash_token("kiosk-credential"),
            enrolled_at=timezone.now(),
        )

    @override_settings(RATE_LIMIT_KIOSK_REFRESH=3)
    def test_one_client_cannot_lock_out_the_kiosk(self):
        token, _ = issue_qr_payload(self.kiosk)
        image_url = reverse("kiosk_qr_image")

        misbruiker = Client(REMOTE_ADDR="203.0.113.5")
        for _ in range(3):
            misbruiker.get(image_url, {"data": token})
        self.assertEqual(
            misbruiker.get(image_url, {"data": token}).status_code,
            429,
            "de misbruiker hoort zichzelf buiten te sluiten",
        )

        scherm = Client(REMOTE_ADDR="203.0.113.9")
        self.assertEqual(
            scherm.get(image_url, {"data": token}).status_code,
            200,
            "het scherm zelf hoort daar niets van te merken",
        )


class EmailBackendTests(TestCase):
    """Een smtp-backend zonder mailserver is een belofte die niemand nakomt."""

    def test_the_smtp_backend_is_neutralised_without_a_host(self):
        from importlib import reload

        from feestbouwers import settings as project_settings

        with self.settings():
            import os

            previous = {
                key: os.environ.get(key)
                for key in ("EMAIL_BACKEND", "EMAIL_HOST")
            }
            os.environ["EMAIL_BACKEND"] = (
                "django.core.mail.backends.smtp.EmailBackend"
            )
            os.environ["EMAIL_HOST"] = ""
            try:
                reloaded = reload(project_settings)
                self.assertEqual(
                    reloaded.EMAIL_BACKEND,
                    "django.core.mail.backends.dummy.EmailBackend",
                )
                os.environ["EMAIL_HOST"] = "smtp.example.nl"
                reloaded = reload(project_settings)
                self.assertEqual(
                    reloaded.EMAIL_BACKEND,
                    "django.core.mail.backends.smtp.EmailBackend",
                )
            finally:
                for key, value in previous.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
                reload(project_settings)
