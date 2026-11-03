"""Bevindingen uit de productie-audit van 3 november 2026."""
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import (
    AuditEvent,
    CreditType,
    Notification,
    PasskeyRecovery,
    TimeEntry,
    User,
)
from uren.templatetags.datums import eenheid, heleuren
from uren.views import _next_season_name

from .factories import location, mark_recent, passkey, user


class AdminClockOutTests(TestCase):
    def setUp(self):
        self.admin = user(username="ada", full_name="Ada Beheer", is_admin=True)
        self.key = passkey(self.admin)
        self.vera = user(username="vera", full_name="Vera Vrijwilliger")
        self.entry = TimeEntry.objects.create(
            volunteer=self.vera,
            started_at=timezone.now() - timedelta(hours=3),
            source=TimeEntry.Source.QR,
            start_location=location("Loods"),
        )
        self.client = Client()
        self.client.force_login(self.admin)

    def post(self, reason="Vergeten uit te klokken"):
        mark_recent(self.client, self.key)
        return self.client.post(reverse("entry_clock_out", args=[self.entry.pk]), {"reason": reason})

    def test_an_admin_can_clock_someone_out_and_the_hours_go_to_review(self):
        response = self.post()
        self.assertRedirects(response, f"{reverse('admin_dashboard')}?deel=werk", fetch_redirect_response=False)
        self.entry.refresh_from_db()
        self.assertIsNotNone(self.entry.ended_at)
        self.assertEqual(self.entry.status, TimeEntry.Status.PENDING)
        self.assertIn("uitgeklokt_door_beheer", self.entry.risks)
        event = AuditEvent.objects.get(action="entry.admin_clocked_out")
        self.assertEqual(event.details["reason"], "Vergeten uit te klokken")
        self.assertTrue(Notification.objects.filter(user=self.vera).exists())

    def test_a_reason_is_required(self):
        self.post(reason="  ")
        self.entry.refresh_from_db()
        self.assertIsNone(self.entry.ended_at)

    def test_it_needs_a_recent_passkey(self):
        response = self.client.post(reverse("entry_clock_out", args=[self.entry.pk]), {"reason": "x"})
        self.assertEqual(response.status_code, 403)
        self.entry.refresh_from_db()
        self.assertIsNone(self.entry.ended_at)

    def test_a_volunteer_cannot_do_it(self):
        client = Client()
        client.force_login(self.vera)
        response = client.post(reverse("entry_clock_out", args=[self.entry.pk]), {"reason": "x"})
        self.assertIn(response.status_code, (302, 403))
        self.entry.refresh_from_db()
        self.assertIsNone(self.entry.ended_at)

    def test_the_work_panel_offers_the_action(self):
        page = self.client.get(f"{reverse('admin_dashboard')}?deel=werk")
        self.assertContains(page, reverse("entry_clock_out", args=[self.entry.pk]))


class BadgePersonTests(TestCase):
    def setUp(self):
        self.admin = user(username="ada", full_name="Ada Beheer", is_admin=True)
        self.key = passkey(self.admin)
        self.client = Client()
        self.client.force_login(self.admin)

    def test_an_admin_adds_someone_without_a_smartphone(self):
        mark_recent(self.client, self.key)
        response = self.client.post(reverse("crew_add_badge_person"), {"full_name": "Piet  de Pasjes"})
        person = User.objects.get(full_name="Piet de Pasjes")
        self.assertRedirects(response, f"{reverse('admin_badges')}?voor={person.pk}&nieuw=1", fetch_redirect_response=False)
        self.assertTrue(person.badge_only)
        self.assertTrue(person.is_volunteer)
        self.assertEqual(person.status, User.Status.ACTIVE)
        self.assertFalse(person.has_usable_password())
        page = self.client.get(response["Location"])
        self.assertContains(page, f'<option value="{person.pk}" selected>')

    def test_usernames_stay_unique(self):
        for _ in range(2):
            mark_recent(self.client, self.key)
            self.client.post(reverse("crew_add_badge_person"), {"full_name": "Piet"})
        self.assertEqual(User.objects.filter(full_name="Piet").count(), 2)
        self.assertEqual(len(set(User.objects.filter(full_name="Piet").values_list("username", flat=True))), 2)


class RecoveryTests(TestCase):
    def setUp(self):
        self.admin = user(username="ada", full_name="Ada Beheer", is_admin=True)
        self.key = passkey(self.admin)
        self.vera = user(username="vera", full_name="Vera Vrijwilliger")
        passkey(self.vera)
        self.recovery = PasskeyRecovery.objects.create(user=self.vera)
        self.client = Client()
        self.client.force_login(self.admin)

    def approve(self):
        mark_recent(self.client, self.key)
        return self.client.post(reverse("passkey_recovery_approve", args=[self.recovery.pk]))

    def test_an_admin_can_make_a_new_link_while_the_first_is_unused(self):
        self.approve()
        self.recovery.refresh_from_db()
        first = self.recovery.token_hash
        response = self.approve()
        self.assertEqual(response.status_code, 200)
        self.recovery.refresh_from_db()
        self.assertNotEqual(self.recovery.token_hash, first)
        page = self.client.get(reverse("admin_accounts"))
        self.assertContains(page, "Nieuwe link")

    def test_the_volunteer_sees_what_to_do_and_can_ask_again_after_expiry(self):
        self.approve()
        volunteer = Client()
        volunteer.force_login(self.vera)
        page = volunteer.get(reverse("passkey_manage"))
        self.assertContains(page, "Open de link die je van de beheerder krijgt")
        self.assertNotContains(page, "Hulp vragen")
        PasskeyRecovery.objects.filter(pk=self.recovery.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        page = volunteer.get(reverse("passkey_manage"))
        self.assertContains(page, "Hulp vragen")


class SmallFixesTests(TestCase):
    def test_the_next_season_follows_the_year_in_the_name(self):
        self.assertEqual(_next_season_name("Opbouw KOZ 2027"), "Opbouw KOZ 2028")
        self.assertEqual(_next_season_name("Seizoen 2026"), "Seizoen 2027")
        self.assertEqual(_next_season_name("Opbouw"), f"Seizoen {timezone.localdate().year + 1}")

    def test_money_keeps_its_sign(self):
        self.assertIn("€", str(eenheid("€ 30,00")))
        self.assertIn('<span class="unit">u</span>', str(eenheid("6 u")))
        self.assertEqual(heleuren("19 u 48 min"), "19 u")
        self.assertEqual(heleuren("12 min"), "0 u")

    def test_a_blocked_account_hears_why_only_with_the_right_password(self):
        person = user(username="sanne", full_name="Sanne", status=User.Status.BLOCKED)
        person.set_password("een-goed-wachtwoord-42")
        person.is_active = False
        person.save()
        client = Client()
        wrong = client.post(reverse("login"), {"username": "sanne", "password": "fout-wachtwoord-123"})
        self.assertNotContains(wrong, "geblokkeerd")
        right = client.post(reverse("login"), {"username": "sanne", "password": "een-goed-wachtwoord-42"})
        self.assertContains(right, "Je account is geblokkeerd")

    def test_fixed_units_fill_in_their_own_words(self):
        from uren.forms import CreditTypeForm

        form = CreditTypeForm({
            "key": "munt2", "name": "Munten", "unit": CreditType.Unit.TOKEN,
            "decimals": 0, "combine": CreditType.Combine.SUM, "sort_order": 1,
            "active": "on", "visible_on_page": "on",
        })
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["unit_singular"], "munt")
        self.assertEqual(form.cleaned_data["unit_plural"], "munten")
        custom = CreditTypeForm({
            "key": "bon", "name": "Bonnen", "unit": CreditType.Unit.CUSTOM,
            "decimals": 0, "combine": CreditType.Combine.SUM, "sort_order": 1,
        })
        self.assertFalse(custom.is_valid())
        self.assertIn("unit_singular", custom.errors)
