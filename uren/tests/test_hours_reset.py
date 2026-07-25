from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import AuditEvent, CreditsPage, TimeEntry, User
from .factories import mark_recent, passkey, user


class HoursResetTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="urenresetbeheer",
            full_name="Rosa Reset",
            is_volunteer=False,
            is_admin=True,
        )
        self.key = passkey(self.admin)
        self.volunteer = user(
            username="nieuwurenjaar",
            full_name="Nora Nieuwjaar",
        )
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def entry(self, owner=None, *, status=TimeEntry.Status.APPROVED, note=""):
        owner = owner or self.volunteer
        return TimeEntry.objects.create(
            volunteer=owner,
            started_at=timezone.now() - timedelta(hours=2),
            ended_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.MANUAL,
            status=status,
            note=note,
        )

    def test_admin_resets_one_account_without_deleting_history(self):
        old_entry = self.entry(note="vorige periode")

        response = self.client.post(
            reverse("account_hours_reset", args=[self.volunteer.pk]),
            follow=True,
        )

        self.assertContains(response, "staat weer op nul")
        self.volunteer.refresh_from_db()
        old_entry.refresh_from_db()
        self.assertEqual(self.volunteer.current_hours_cycle, 2)
        self.assertIsNotNone(self.volunteer.hours_cycle_started_at)
        self.assertEqual(old_entry.hours_cycle, 1)
        self.assertTrue(TimeEntry.objects.filter(pk=old_entry.pk).exists())
        self.assertTrue(
            AuditEvent.objects.filter(
                action="account.hours_reset",
                target_id=str(self.volunteer.pk),
            ).exists()
        )

        volunteer_client = self.client_class()
        volunteer_client.force_login(self.volunteer)
        dashboard = volunteer_client.get(reverse("dashboard"))
        self.assertNotContains(dashboard, "vorige periode")
        self.assertEqual(dashboard.context["volunteer_totals"]["approved"], "0 u")

        CreditsPage.objects.create(
            pk=1,
            enabled=True,
            content="<p>Je hebt %AANTAL_UREN_GOEDGEKEURD uur.</p>",
        )
        self.assertContains(
            volunteer_client.get(reverse("credits")),
            "Je hebt 0 uur.",
        )

        new_entry = self.entry(note="huidige periode")
        self.assertEqual(new_entry.hours_cycle, 2)
        dashboard = volunteer_client.get(reverse("dashboard"))
        self.assertEqual(
            [entry.pk for entry in dashboard.context["recent_entries"]],
            [new_entry.pk],
        )
        self.assertEqual(dashboard.context["volunteer_totals"]["approved"], "1 u")

    def test_reset_is_blocked_by_open_or_pending_hours(self):
        pending = self.entry(status=TimeEntry.Status.PENDING)
        response = self.client.post(
            reverse("account_hours_reset", args=[self.volunteer.pk]),
            follow=True,
        )
        self.assertContains(response, "beoordeel alle openstaande uren")
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.current_hours_cycle, 1)

        pending.status = TimeEntry.Status.APPROVED
        pending.save(update_fields=("status", "updated_at"))
        pending.ended_at = None
        pending.status = TimeEntry.Status.OPEN
        pending.save(update_fields=("ended_at", "status", "updated_at"))
        response = self.client.post(
            reverse("account_hours_reset", args=[self.volunteer.pk]),
            follow=True,
        )
        self.assertContains(response, "Klok deze persoon uit")
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.current_hours_cycle, 1)

    def test_admin_can_reset_all_non_deleted_accounts_at_once(self):
        second = user(username="tweedejaar", full_name="Tweede Jaar")
        deleted = user(
            username="verwijderdhistorisch",
            full_name="Verwijderd Historisch",
            status=User.Status.DELETED,
            is_active=False,
        )
        first_entry = self.entry(note="eerste historie")
        second_entry = self.entry(second, note="tweede historie")

        response = self.client.post(
            reverse("all_account_hours_reset"),
            follow=True,
        )

        self.assertContains(response, "accounts staan weer op nul")
        self.admin.refresh_from_db()
        self.volunteer.refresh_from_db()
        second.refresh_from_db()
        deleted.refresh_from_db()
        self.assertEqual(self.admin.current_hours_cycle, 2)
        self.assertEqual(self.volunteer.current_hours_cycle, 2)
        self.assertEqual(second.current_hours_cycle, 2)
        self.assertEqual(deleted.current_hours_cycle, 1)
        self.assertEqual(first_entry.hours_cycle, 1)
        self.assertEqual(second_entry.hours_cycle, 1)
        self.assertTrue(
            AuditEvent.objects.filter(action="account.hours_reset_all").exists()
        )

    def test_export_can_select_current_previous_or_all_cycles(self):
        self.entry(note="oude jaarregel")
        self.client.post(
            reverse("account_hours_reset", args=[self.volunteer.pk])
        )
        self.entry(note="nieuwe jaarregel")

        current = self.client.get(
            reverse("export_selection"),
            {"hours_cycle": "current", "file_type": "csv"},
        ).content.decode("utf-8-sig")
        previous = self.client.get(
            reverse("export_selection"),
            {"hours_cycle": "previous", "file_type": "csv"},
        ).content.decode("utf-8-sig")
        all_cycles = self.client.get(
            reverse("export_selection"),
            {"hours_cycle": "all", "file_type": "csv"},
        ).content.decode("utf-8-sig")

        self.assertIn("Urenperiode", current)
        self.assertIn("Huidig", current)
        self.assertIn("nieuwe jaarregel", current)
        self.assertNotIn("oude jaarregel", current)
        self.assertIn("Eerder (periode 1)", previous)
        self.assertIn("oude jaarregel", previous)
        self.assertNotIn("nieuwe jaarregel", previous)
        self.assertIn("oude jaarregel", all_cycles)
        self.assertIn("nieuwe jaarregel", all_cycles)

    def test_reset_requires_recent_admin_confirmation(self):
        session = self.client.session
        session.pop("passkey_verified_at", None)
        session.pop("passkey_id", None)
        session.save()

        response = self.client.post(
            reverse("account_hours_reset", args=[self.volunteer.pk])
        )

        self.assertEqual(response.status_code, 403)
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.current_hours_cycle, 1)
