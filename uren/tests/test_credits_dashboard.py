from datetime import datetime, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.credits_engine import notify_new_awards
from uren.models import (
    CreditAwardNotice,
    CreditCondition,
    CreditRule,
    CreditType,
    Notification,
    SpecialDay,
    TimeEntry,
)

from .factories import mark_recent, passkey, user


def moment(day, hour):
    return timezone.make_aware(datetime(2026, 8, day, hour))


class DashboardSpecialDayTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.client.force_login(self.volunteer)
        self.money = CreditType.objects.get(key="uitbetaling")
        now = timezone.now()
        self.day = SpecialDay.objects.create(
            key="opbouwdag",
            name="Opbouwdag",
            description="Wie acht uur werkt, krijgt een vaste vergoeding.",
            starts_at=now + timedelta(days=2),
            ends_at=now + timedelta(days=2, hours=12),
        )
        self.rule = CreditRule.objects.create(
            credit_type=self.money,
            name="Opbouwdagvergoeding",
            payout_kind=CreditRule.Payout.FIXED,
            amount=Decimal("100"),
            hours_scope=CreditRule.HoursScope.DAY,
            hours_special_day=self.day,
        )
        CreditCondition.objects.create(
            rule=self.rule,
            kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
            special_day=self.day,
            threshold_hours=Decimal(8),
        )

    def test_an_upcoming_day_shows_what_it_pays(self):
        response = self.client.get(reverse("my_hours"))
        self.assertContains(response, "Opbouwdag")
        self.assertContains(response, "Wie acht uur werkt")
        self.assertContains(response, "Opbouwdagvergoeding")
        self.assertContains(response, "€ 100,00")

    def test_a_hidden_day_stays_off_the_dashboard(self):
        self.day.show_on_dashboard = False
        self.day.save(update_fields=("show_on_dashboard",))
        self.assertNotContains(self.client.get(reverse("my_hours")), "Opbouwdag")

    def test_a_finished_day_says_whether_it_was_reached(self):
        now = timezone.now()
        self.day.starts_at = now - timedelta(days=1, hours=12)
        self.day.ends_at = now - timedelta(days=1)
        self.day.save(update_fields=("starts_at", "ends_at"))
        response = self.client.get(reverse("my_hours"))
        self.assertContains(response, '<span class="tag neutral">Niet gehaald</span>', html=False)
        self.assertNotContains(response, '<span class="tag success">Gehaald</span>', html=False)

        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=self.day.starts_at,
            ended_at=self.day.ends_at,
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        response = self.client.get(reverse("my_hours"))
        self.assertContains(response, '<span class="tag success">Gehaald</span>', html=False)
        self.assertNotContains(response, "Niet gehaald")

    def test_the_live_fragment_skips_the_calculation(self):
        response = self.client.get(
            reverse("my_hours"), headers={"X-Live-Region": "true"}
        )
        self.assertNotContains(response, "Speciale dagen")


class AwardNotificationTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.tokens = CreditType.objects.get(key="munten")
        self.rule = CreditRule.objects.create(
            credit_type=self.tokens,
            name="Vijftien uur gehaald",
            payout_kind=CreditRule.Payout.FIXED,
            amount=Decimal("10"),
            notify_on_award=True,
        )
        CreditCondition.objects.create(
            rule=self.rule,
            kind=CreditCondition.Kind.MIN_HOURS_TOTAL,
            threshold_hours=Decimal(15),
        )

    def add_hours(self, hours, day=20, status=TimeEntry.Status.PENDING):
        return TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=moment(day, 8),
            ended_at=moment(day, 8) + timedelta(hours=hours),
            source=TimeEntry.Source.MANUAL,
            status=status,
        )

    def test_reaching_a_milestone_sends_one_notification(self):
        self.add_hours(16, status=TimeEntry.Status.APPROVED)
        sent = notify_new_awards(self.volunteer)
        self.assertEqual(len(sent), 1)
        notification = Notification.objects.get(
            kind=Notification.Kind.CREDIT_AWARDED
        )
        self.assertIn("Vijftien uur gehaald", notification.body)
        self.assertEqual(notification.url, "/tegoeden/")

        notify_new_awards(self.volunteer)
        self.assertEqual(
            Notification.objects.filter(
                kind=Notification.Kind.CREDIT_AWARDED
            ).count(),
            1,
        )

    def test_a_rule_without_the_switch_stays_quiet(self):
        self.rule.notify_on_award = False
        self.rule.save(update_fields=("notify_on_award",))
        self.add_hours(16, status=TimeEntry.Status.APPROVED)
        self.assertEqual(notify_new_awards(self.volunteer), [])
        self.assertFalse(
            Notification.objects.filter(
                kind=Notification.Kind.CREDIT_AWARDED
            ).exists()
        )

    def test_a_new_hours_period_makes_it_news_again(self):
        self.add_hours(16, status=TimeEntry.Status.APPROVED)
        notify_new_awards(self.volunteer)
        self.volunteer.current_hours_cycle += 1
        self.volunteer.save(update_fields=("current_hours_cycle",))
        self.add_hours(16, day=25, status=TimeEntry.Status.APPROVED)
        notify_new_awards(self.volunteer)
        self.assertEqual(
            CreditAwardNotice.objects.filter(user=self.volunteer).count(), 2
        )

    def test_approving_an_entry_triggers_the_notification(self):
        entry = self.add_hours(16)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.client.post(reverse("entry_approve", args=[entry.pk]))
        self.assertTrue(
            Notification.objects.filter(
                user=self.volunteer, kind=Notification.Kind.CREDIT_AWARDED
            ).exists()
        )
