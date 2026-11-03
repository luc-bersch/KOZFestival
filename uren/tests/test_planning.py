"""Bouwdagen, beschikbaarheid, inplannen en de roosterverbeteringen van 2.0."""
from datetime import date, datetime, time, timedelta

from django.contrib.messages import get_messages
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from uren.forms import BuildDayForm, NewShiftForm
from uren.models import AuditEvent, Availability, BuildDay, Notification, Shift
from uren.planning import (
    AvailabilityClosed,
    availability_summary,
    availability_weeks,
    create_build_days,
    iso_week_value,
    parse_iso_week,
    part_window,
    planning_overview,
    series_dates,
    set_availability,
    weekly_dates,
)
from uren.roster import parse_day_list, roster_days
from uren.timeutils import to_utc

from .factories import location, mark_recent, passkey, user


def aware(day, moment):
    return to_utc(timezone.make_aware(datetime.combine(day, moment)))


def next_weekday(weekday, *, after=None):
    """De eerstvolgende ``weekday`` (0 = maandag) na vandaag, minstens morgen."""
    day = (after or timezone.localdate()) + timedelta(days=1)
    while day.weekday() != weekday:
        day += timedelta(days=1)
    return day


def texts(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


class PlanningSetup(TestCase):
    def setUp(self):
        self.admin = user(
            username="ada", full_name="Ada Admin", is_volunteer=False, is_admin=True
        )
        self.admin_key = passkey(self.admin)
        self.sanne = user(username="sanne", full_name="Sanne Stal")
        self.piet = user(username="piet", full_name="Piet Plank")
        self.loods = location("Loods")
        self.saturday = next_weekday(5)
        self.day = BuildDay.objects.create(date=self.saturday, label="Decorbouw")

    def admin_client(self):
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        return client

    def volunteer_client(self, person=None):
        client = Client()
        client.force_login(person or self.sanne)
        return client


class BuildDayTests(PlanningSetup):
    def test_series_of_weekends(self):
        first = date(2027, 9, 4)  # zaterdag
        days = series_dates(first, date(2027, 9, 19), ["5", "6"])
        self.assertEqual(
            days,
            [date(2027, 9, 4), date(2027, 9, 5), date(2027, 9, 11), date(2027, 9, 12),
             date(2027, 9, 18), date(2027, 9, 19)],
        )

    def test_create_series_skips_existing_days_and_audits(self):
        client = self.admin_client()
        first = self.saturday
        response = client.post(
            reverse("admin_build_days"),
            {
                "first": first.isoformat(),
                "last": (first + timedelta(days=15)).isoformat(),
                "weekdays": ["5", "6"],
                "label": "Decorbouw",
                "morning_start": "10:00",
                "morning_end": "13:30",
            },
        )
        self.assertRedirects(response, reverse("admin_build_days"))
        self.assertEqual(BuildDay.objects.count(), 6)
        later = BuildDay.objects.get(date=first + timedelta(days=7))
        self.assertEqual(later.label, "Decorbouw")
        self.assertEqual(later.part_times("morning"), (time(10), time(13, 30)))
        self.assertEqual(later.part_times("evening"), (time(18), time(23)))
        self.assertEqual(
            AuditEvent.objects.filter(action="planning.buildday_created").count(), 5
        )
        messages = texts(response)
        self.assertIn("5 bouwdagen toegevoegd.", messages)
        self.assertTrue(any("Al een bouwdag" in message for message in messages))

    def test_series_needs_weekdays_and_refuses_the_past_and_half_times(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        form = BuildDayForm({"first": yesterday.isoformat()})
        self.assertIn("first", form.errors)
        form = BuildDayForm(
            {
                "first": self.saturday.isoformat(),
                "last": (self.saturday + timedelta(days=30)).isoformat(),
            }
        )
        self.assertIn("weekdays", form.errors)
        form = BuildDayForm({"first": self.saturday.isoformat(), "evening_start": "19:00"})
        self.assertIn("evening_end", form.errors)

    def test_writes_need_a_recent_passkey(self):
        client = Client()
        client.force_login(self.admin)
        response = client.post(
            reverse("admin_build_days"), {"first": (self.saturday + timedelta(days=1)).isoformat()}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(BuildDay.objects.count(), 1)

    def test_edit_and_delete_a_single_day(self):
        Availability.objects.create(volunteer=self.sanne, build_day=self.day, morning=True)
        client = self.admin_client()
        response = client.post(
            reverse("build_day_edit", args=[self.day.pk]),
            {"date": self.day.date.isoformat(), "label": "Podiumbouw", "note": "Neem handschoenen mee"},
        )
        self.assertRedirects(response, reverse("admin_build_days"))
        self.day.refresh_from_db()
        self.assertEqual(self.day.label, "Podiumbouw")
        event = AuditEvent.objects.get(action="planning.buildday_updated")
        self.assertEqual(event.details["old"]["label"], "Decorbouw")

        response = client.post(reverse("build_day_delete", args=[self.day.pk]))
        self.assertRedirects(response, reverse("admin_build_days"))
        self.assertFalse(BuildDay.objects.exists())
        self.assertFalse(Availability.objects.exists())
        self.assertEqual(
            AuditEvent.objects.get(action="planning.buildday_deleted").details["availabilities_removed"], 1
        )

    def test_volunteers_cannot_manage_build_days(self):
        client = self.volunteer_client()
        self.assertEqual(client.get(reverse("admin_build_days")).status_code, 403)
        self.assertEqual(client.get(reverse("admin_planning")).status_code, 403)

    def test_list_page_renders(self):
        response = self.admin_client().get(reverse("admin_build_days"))
        self.assertContains(response, "Decorbouw")


class AvailabilityTests(PlanningSetup):
    def test_whole_day_means_all_three_parts_and_clearing_removes_the_row(self):
        saved = set_availability(self.sanne, self.day, ["all"], "kan pas na 10:00")
        self.assertTrue(saved.whole_day)
        self.assertEqual(saved.parts_label, "Hele dag")
        saved = set_availability(self.sanne, self.day, ["morning", "evening"])
        self.assertEqual(saved.parts_label, "Ochtend, avond")
        self.assertEqual(Availability.objects.count(), 1)
        self.assertIsNone(set_availability(self.sanne, self.day, []))
        self.assertFalse(Availability.objects.exists())

    def test_past_days_are_closed(self):
        past = BuildDay.objects.create(date=timezone.localdate() - timedelta(days=2))
        with self.assertRaises(AvailabilityClosed):
            set_availability(self.sanne, past, ["morning"])
        response = self.volunteer_client().post(
            reverse("availability_save", args=[past.pk]),
            {"parts": ["morning"]},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 409)

    def test_page_lists_upcoming_days_per_week_only(self):
        BuildDay.objects.create(date=timezone.localdate() - timedelta(days=1), label="Voorbij")
        BuildDay.objects.create(date=timezone.localdate() + timedelta(weeks=12), label="Ver weg")
        response = self.volunteer_client().get(reverse("availability"))
        self.assertContains(response, "Decorbouw")
        self.assertNotContains(response, "Voorbij")
        self.assertNotContains(response, "Ver weg")
        weeks = response.context["availability_weeks"]
        self.assertEqual(weeks[0]["week"], iso_week_value(self.saturday))

    def test_htmx_save_returns_the_day_block(self):
        client = self.volunteer_client()
        response = client.post(
            reverse("availability_save", args=[self.day.pk]),
            {"parts": ["morning", "afternoon"], "note": "met auto"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "uren/_availability_day.html")
        self.assertContains(response, 'value="morning" checked')
        availability = Availability.objects.get()
        self.assertEqual((availability.morning, availability.afternoon, availability.evening), (True, True, False))
        self.assertEqual(availability.note, "met auto")

        response = client.post(
            reverse("availability_save", args=[self.day.pk]),
            {"whole_day": "1"},
            HTTP_HX_REQUEST="true",
        )
        self.assertTrue(Availability.objects.get().whole_day)

    def test_no_js_fallback_redirects_and_clear_button(self):
        client = self.volunteer_client()
        url = reverse("availability_save", args=[self.day.pk])
        response = client.post(url, {"parts": ["evening"]})
        self.assertRedirects(response, f"{reverse('availability')}#dag-{self.day.pk}", fetch_redirect_response=False)
        self.assertTrue(Availability.objects.get().evening)
        client.post(url, {"parts": ["evening"], "action": "clear"})
        self.assertFalse(Availability.objects.exists())

    def test_only_volunteers(self):
        client = Client()
        client.force_login(self.admin)
        self.assertEqual(client.get(reverse("availability")).status_code, 403)
        self.assertEqual(
            client.post(reverse("availability_save", args=[self.day.pk]), {"parts": ["morning"]}).status_code,
            403,
        )

    def test_summary_and_volunteer_context(self):
        BuildDay.objects.create(date=self.saturday + timedelta(days=1))
        set_availability(self.sanne, self.day, ["morning"])
        summary = availability_summary(self.sanne)
        self.assertEqual((summary["open_days"], summary["answered"], summary["unanswered"]), (2, 1, 1))
        self.assertEqual(summary["next"][0]["day"], self.day)
        Shift.objects.create(
            volunteer=self.sanne,
            location=self.loods,
            starts_at=aware(self.saturday, time(9)),
            ends_at=aware(self.saturday, time(13)),
        )
        response = self.volunteer_client().get(reverse("dashboard"))
        self.assertEqual(len(response.context["roster_shifts"]), 1)
        self.assertEqual(response.context["availability_summary"]["answered"], 1)
        weeks = availability_weeks(self.sanne)
        self.assertEqual(len(weeks[0]["days"][0]["shifts"]), 1)

    def test_account_deletion_removes_availability(self):
        set_availability(self.sanne, self.day, ["morning"], "privé")
        self.admin_client().post(reverse("account_delete", args=[self.sanne.pk]))
        self.sanne.refresh_from_db()
        self.assertEqual(self.sanne.status, self.sanne.Status.DELETED)
        self.assertFalse(Availability.objects.exists())


class PlanningOverviewTests(PlanningSetup):
    def test_overview_shows_parts_people_and_scheduled_flag(self):
        set_availability(self.sanne, self.day, ["morning", "afternoon"], "na 10:00")
        set_availability(self.piet, self.day, ["morning"])
        Shift.objects.create(
            volunteer=self.sanne,
            location=self.loods,
            starts_at=aware(self.saturday, time(9)),
            ends_at=aware(self.saturday, time(13)),
        )
        other = user(username="olga", full_name="Olga Onaangekondigd")
        Shift.objects.create(
            volunteer=other,
            location=self.loods,
            starts_at=aware(self.saturday, time(19)),
            ends_at=aware(self.saturday, time(22)),
        )
        (day,) = planning_overview(self.saturday, self.saturday)
        morning, afternoon, evening = day.parts
        self.assertEqual([p.volunteer for p in morning.people], [self.piet, self.sanne])
        self.assertEqual([p.scheduled for p in morning.people], [False, True])
        self.assertEqual((morning.available_count, morning.scheduled_count, morning.open_count), (2, 1, 1))
        self.assertEqual(afternoon.people[0].note, "na 10:00")
        self.assertFalse(afternoon.people[0].scheduled)
        self.assertEqual(evening.available_count, 0)
        self.assertEqual(evening.staffed, 1)
        self.assertEqual([shift.volunteer for shift in day.unannounced], [other])
        self.assertEqual(day.available_count, 2)
        self.assertEqual(day.scheduled_people_count, 2)
        self.assertEqual(morning.starts_value, f"{self.saturday.isoformat()}T09:00")

    def test_part_window_uses_own_times_and_runs_past_midnight(self):
        self.day.evening_start = time(20)
        self.day.evening_end = time(1)
        starts_at, ends_at = part_window(self.day, "evening")
        self.assertEqual(ends_at - starts_at, timedelta(hours=5))

    def test_planning_page_week_navigation(self):
        client = self.admin_client()
        set_availability(self.sanne, self.day, ["morning"])
        week = iso_week_value(self.saturday)
        response = client.get(reverse("admin_planning"), {"week": week})
        self.assertContains(response, "Sanne Stal")
        self.assertEqual(response.context["planning_week"]["value"], week)
        self.assertIn("week=", response.context["planning_week"]["next_url"])
        response = client.get(reverse("admin_planning"), {"week": "alles"})
        self.assertIsNone(response.context["planning_week"])
        self.assertEqual(len(response.context["planning_days"]), 1)

    def test_schedule_from_availability_creates_shift_and_notifies(self):
        set_availability(self.sanne, self.day, ["morning"])
        client = self.admin_client()
        response = client.get(
            reverse("planning_schedule"),
            {"dag": self.day.pk, "deel": "morning", "vrijwilliger": self.sanne.pk},
        )
        self.assertEqual(response.status_code, 200)
        initial = response.context["form"].initial
        self.assertEqual(initial["starts_at"].time(), time(9))
        self.assertEqual(initial["ends_at"].time(), time(13))
        self.assertEqual(initial["volunteer"], self.sanne)

        (day,) = planning_overview(self.saturday, self.saturday)
        morning = day.parts[0]
        response = client.post(
            reverse("planning_schedule"),
            {
                "volunteer": self.sanne.pk,
                "location": self.loods.pk,
                "starts_at": morning.starts_value,
                "ends_at": morning.ends_value,
                "note": "Decorbouw",
                "next": reverse("admin_planning"),
            },
        )
        self.assertRedirects(response, reverse("admin_planning"), fetch_redirect_response=False)
        shift = Shift.objects.get()
        self.assertEqual(timezone.localtime(shift.starts_at).time(), time(9))
        notification = Notification.objects.get(user=self.sanne)
        self.assertEqual(notification.kind, Notification.Kind.SHIFT_PLANNED)
        self.assertIn("09:00–13:00 (Loods)", notification.body)
        self.assertTrue(notification.body.startswith("Je bent ingepland op za "))
        event = AuditEvent.objects.get(action="shift.created")
        self.assertEqual(event.details["source"], "planning")
        (day,) = planning_overview(self.saturday, self.saturday)
        self.assertTrue(day.parts[0].people[0].scheduled)

    def test_schedule_uses_the_shift_validations(self):
        Shift.objects.create(
            volunteer=self.sanne,
            location=self.loods,
            starts_at=aware(self.saturday, time(10)),
            ends_at=aware(self.saturday, time(12)),
        )
        response = self.admin_client().post(
            reverse("planning_schedule") + f"?dag={self.day.pk}&deel=morning",
            {
                "volunteer": self.sanne.pk,
                "location": self.loods.pk,
                "starts_at": f"{self.saturday.isoformat()}T09:00",
                "ends_at": f"{self.saturday.isoformat()}T13:00",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("starts_at", response.context["form"].errors)
        self.assertEqual(Shift.objects.count(), 1)
        self.assertFalse(Notification.objects.exists())

    def test_schedule_needs_a_recent_passkey(self):
        client = Client()
        client.force_login(self.admin)
        response = client.post(
            reverse("planning_schedule"),
            {
                "volunteer": self.sanne.pk,
                "location": self.loods.pk,
                "starts_at": f"{self.saturday.isoformat()}T09:00",
                "ends_at": f"{self.saturday.isoformat()}T13:00",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Shift.objects.exists())


class RosterImprovementTests(PlanningSetup):
    def shift_data(self, day, start="18:00", end="22:00", **extra):
        return {
            "volunteer": self.sanne.pk,
            "location": self.loods.pk,
            "starts_at": f"{day.isoformat()}T{start}",
            "ends_at": f"{day.isoformat()}T{end}",
            **extra,
        }

    def test_weekly_dates(self):
        self.assertEqual(
            weekly_dates(date(2027, 9, 4), date(2027, 9, 18)),
            [date(2027, 9, 11), date(2027, 9, 18)],
        )

    def test_repeat_weekly_until_inclusive_and_reports_clashes(self):
        first = self.saturday
        Shift.objects.create(
            volunteer=self.sanne,
            location=self.loods,
            starts_at=aware(first + timedelta(days=14), time(19)),
            ends_at=aware(first + timedelta(days=14), time(20)),
        )
        response = self.admin_client().post(
            reverse("admin_shifts"),
            self.shift_data(first, repeat_until=(first + timedelta(days=21)).isoformat()),
        )
        self.assertEqual(response.status_code, 302)
        # De eerste plus week 1 en 3; week 2 botst.
        self.assertEqual(Shift.objects.count(), 4)
        messages = texts(response)
        self.assertIn("2 diensten herhaald.", messages)
        self.assertTrue(any("1 niet herhaald (overlapt een andere dienst)" in m for m in messages))
        event = AuditEvent.objects.get(action="shift.repeated")
        self.assertEqual(event.details["created"], 2)
        self.assertEqual(
            AuditEvent.objects.filter(action="shift.created", details__source="repeat").count(), 2
        )

    def test_repeat_until_before_the_shift_is_refused(self):
        form = NewShiftForm(
            self.shift_data(self.saturday, repeat_until=(self.saturday - timedelta(days=1)).isoformat())
        )
        self.assertIn("repeat_until", form.errors)

    def test_past_shift_gives_a_warning_but_is_created(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        response = self.admin_client().post(reverse("admin_shifts"), self.shift_data(yesterday))
        self.assertEqual(Shift.objects.count(), 1)
        self.assertIn("Let op: deze dienst ligt in het verleden.", texts(response))

    def test_copy_to_several_date_inputs(self):
        Shift.objects.create(
            volunteer=self.sanne,
            location=self.loods,
            starts_at=aware(self.saturday, time(9)),
            ends_at=aware(self.saturday, time(13)),
        )
        targets = [self.saturday + timedelta(days=7), self.saturday + timedelta(days=14)]
        response = self.admin_client().post(
            reverse("roster_copy"),
            {
                "source_day": self.saturday.isoformat(),
                "target_days": [targets[0].isoformat(), "", targets[1].isoformat()],
            },
        )
        self.assertEqual(Shift.objects.count(), 3)
        self.assertIn("2 diensten gekopieerd.", texts(response))

    def test_repeat_copy_shows_only_the_warning(self):
        Shift.objects.create(
            volunteer=self.sanne,
            location=self.loods,
            starts_at=aware(self.saturday, time(9)),
            ends_at=aware(self.saturday, time(13)),
        )
        client = self.admin_client()
        data = {
            "source_day": self.saturday.isoformat(),
            "target_days": [(self.saturday + timedelta(days=7)).isoformat()],
        }
        client.post(reverse("roster_copy"), data, follow=True)  # leest de meldingen ook
        response = client.post(reverse("roster_copy"), data)
        messages = texts(response)
        self.assertNotIn("0 diensten gekopieerd.", messages)
        self.assertEqual(len(messages), 1)
        self.assertIn("niet gekopieerd", messages[0])

    def test_parse_day_list_accepts_lists_and_old_text(self):
        self.assertEqual(
            parse_day_list(["2027-06-15", "", "16-06-2027, 17-06-2027", "2027-06-15"]),
            [date(2027, 6, 15), date(2027, 6, 16), date(2027, 6, 17)],
        )
        with self.assertRaises(ValueError):
            parse_day_list(["morgen"])

    def test_roster_grouped_by_day_with_week_navigation(self):
        bar = location("Bar")
        Shift.objects.create(
            volunteer=self.sanne, location=self.loods,
            starts_at=aware(self.saturday, time(9)), ends_at=aware(self.saturday, time(13)),
        )
        Shift.objects.create(
            volunteer=self.sanne, location=bar,
            starts_at=aware(self.saturday, time(14)), ends_at=aware(self.saturday, time(16)),
        )
        Shift.objects.create(
            volunteer=self.piet, location=self.loods,
            starts_at=aware(self.saturday, time(9)), ends_at=aware(self.saturday, time(13)),
        )
        far = Shift.objects.create(
            volunteer=self.piet, location=self.loods,
            starts_at=aware(self.saturday + timedelta(days=21), time(9)),
            ends_at=aware(self.saturday + timedelta(days=21), time(13)),
        )
        client = self.admin_client()
        week = iso_week_value(self.saturday)
        response = client.get(reverse("admin_shifts"), {"week": week})
        days = response.context["roster_days"]
        self.assertEqual(len(days), 7)
        saturday = next(day for day in days if day["date"] == self.saturday)
        self.assertEqual((saturday["shift_count"], saturday["people_count"]), (3, 2))
        self.assertEqual(
            [(p["location"].name, p["shift_count"], p["people_count"]) for p in saturday["locations"]],
            [("Bar", 1, 1), ("Loods", 2, 2)],
        )
        self.assertEqual(saturday["build_day"], self.day)
        self.assertNotIn(far, response.context["shifts"])
        nav = response.context["roster_week"]
        self.assertEqual(parse_iso_week(nav["next"]), parse_iso_week(week) + timedelta(days=7))

        # Standaard: de huidige week.
        response = client.get(reverse("admin_shifts"))
        self.assertTrue(response.context["roster_week"]["is_current"])
        # "Alles" en het oude periodefilter tonen alleen dagen met diensten.
        response = client.get(reverse("admin_shifts"), {"week": "alles"})
        self.assertIsNone(response.context["roster_week"])
        self.assertIn(far, response.context["shifts"])
        response = client.get(reverse("admin_shifts"), {"period": "upcoming"})
        self.assertIsNone(response.context["roster_week"])

    def test_roster_days_counts_skip_cancelled(self):
        shift = Shift.objects.create(
            volunteer=self.sanne, location=self.loods,
            starts_at=aware(self.saturday, time(9)), ends_at=aware(self.saturday, time(13)),
            cancelled_at=timezone.now(),
        )
        (day,) = roster_days([shift])
        self.assertEqual((day["shift_count"], day["people_count"]), (0, 0))
        self.assertEqual(day["shifts"], [shift])


class BuildDaySeriesServiceTests(PlanningSetup):
    def test_create_build_days_returns_created_and_existing(self):
        created, existing = create_build_days(
            [self.saturday, self.saturday + timedelta(days=1)], label="X", actor=self.admin
        )
        self.assertEqual([day.date for day in created], [self.saturday + timedelta(days=1)])
        self.assertEqual(existing, [self.saturday])
