"""Bouwdagen, beschikbaarheid, mee-eten en het overzicht "Wie komt"."""
from datetime import date, time, timedelta

from django.contrib.messages import get_messages
from django.test import Client, TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from uren.forms import BuildDayForm
from uren.models import AuditEvent, Availability, BuildDay
from uren.overview import upcoming_build_days
from uren.planning import (
    AvailabilityClosed,
    availability_summary,
    availability_weeks,
    create_build_days,
    iso_week_value,
    parse_iso_week,
    planning_overview,
    series_dates,
    set_availability,
)

from .factories import mark_recent, passkey, user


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
        saved = set_availability(self.sanne, self.day, ["all"])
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
            {"parts": ["morning", "afternoon"]},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "uren/_availability_day.html")
        self.assertContains(response, 'value="morning" checked')
        availability = Availability.objects.get()
        self.assertEqual((availability.morning, availability.afternoon, availability.evening), (True, True, False))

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
        response = self.volunteer_client().get(reverse("dashboard"))
        self.assertNotIn("roster_shifts", response.context)
        self.assertEqual(response.context["availability_summary"]["answered"], 1)
        weeks = availability_weeks(self.sanne)
        self.assertNotIn("shifts", weeks[0]["days"][0])

    def test_account_deletion_removes_availability(self):
        set_availability(self.sanne, self.day, ["morning"])
        self.admin_client().post(reverse("account_delete", args=[self.sanne.pk]))
        self.sanne.refresh_from_db()
        self.assertEqual(self.sanne.status, self.sanne.Status.DELETED)
        self.assertFalse(Availability.objects.exists())


class PlanningOverviewTests(PlanningSetup):
    def test_overview_counts_who_comes_and_who_eats(self):
        self.day.dinner = True
        self.day.save()
        set_availability(self.sanne, self.day, ["morning", "afternoon"], meals=["lunch", "dinner"])
        set_availability(self.piet, self.day, ["morning"], meals=["lunch"])
        blocked = user(username="bob", full_name="Bob Geblokkeerd")
        set_availability(blocked, self.day, ["morning"], meals=["lunch", "dinner"])
        blocked.status = blocked.Status.BLOCKED
        blocked.save(update_fields=["status"])
        (day,) = planning_overview(self.saturday, self.saturday)
        morning, afternoon, evening = day.parts
        self.assertEqual([p.volunteer for p in morning.people], [self.piet, self.sanne])
        self.assertEqual((morning.count, afternoon.count, evening.count), (2, 1, 0))
        self.assertEqual((day.coming_count, day.lunch_count, day.dinner_count), (2, 2, 1))
        self.assertEqual([p.volunteer for p in day.dinner], [self.sanne])

    def test_dinner_does_not_count_on_a_day_without_dinner(self):
        Availability.objects.create(
            volunteer=self.sanne, build_day=self.day, morning=True, lunch=True, dinner=True
        )
        (day,) = planning_overview(self.saturday, self.saturday)
        self.assertEqual((day.lunch_count, day.dinner_count), (1, 0))

    def test_wie_komt_page_shows_counts_and_names(self):
        self.day.dinner = True
        self.day.save()
        set_availability(self.sanne, self.day, ["afternoon"], meals=["lunch", "dinner"])
        set_availability(self.piet, self.day, ["evening"], meals=["lunch"])
        response = self.admin_client().get(
            reverse("admin_planning"), {"week": iso_week_value(self.saturday)}
        )
        self.assertContains(response, '<span class="stat-value">2</span><span class="stat-label">komen</span>', html=False)
        self.assertContains(response, '<span class="stat-value">1</span><span class="stat-label">avondeten</span>', html=False)
        self.assertContains(response, "Wie komt")
        # Voor de kok: Sanne bij de lunch en bij het avondeten.
        self.assertContains(response, '<span class="item-title">Sanne Stal</span>', count=2)
        self.assertNotContains(response, "Inplannen")
        self.assertNotContains(response, "Ingepland")

    def test_wie_komt_page_hides_dinner_on_a_day_without_dinner(self):
        set_availability(self.sanne, self.day, ["morning"], meals=["lunch"])
        response = self.admin_client().get(
            reverse("admin_planning"), {"week": iso_week_value(self.saturday)}
        )
        self.assertContains(response, '<span class="stat-value">1</span><span class="stat-label">lunch</span>')
        self.assertNotContains(response, "<span>Avondeten</span>")
        self.assertNotContains(response, 'stat-label">avondeten')

    def test_admin_overview_lists_coming_build_days(self):
        # Morgen valt altijd binnen het venster; op vrijdag is dat de zaterdag
        # uit setUp (datum is uniek), dus dan die gebruiken.
        tomorrow, _ = BuildDay.objects.update_or_create(
            date=timezone.localdate() + timedelta(days=1),
            defaults={"label": "Morgen", "dinner": True},
        )
        set_availability(self.sanne, tomorrow, ["morning", "afternoon"], meals=["lunch", "dinner"])
        set_availability(self.piet, tomorrow, ["morning"], meals=["lunch"])
        rows = {row["date"]: row for row in upcoming_build_days()}
        row = rows[tomorrow.date]
        self.assertEqual((row["people"], row["lunch"], row["dinner"]), (2, 2, 1))
        self.assertTrue(row["has_dinner"])

    def test_planning_page_week_navigation(self):
        client = self.admin_client()
        set_availability(self.sanne, self.day, ["morning"])
        week = iso_week_value(self.saturday)
        self.assertEqual(parse_iso_week(week), self.saturday - timedelta(days=5))
        response = client.get(reverse("admin_planning"), {"week": week})
        self.assertContains(response, "Sanne Stal")
        self.assertEqual(response.context["planning_week"]["value"], week)
        self.assertIn("week=", response.context["planning_week"]["next_url"])
        response = client.get(reverse("admin_planning"), {"week": "alles"})
        self.assertIsNone(response.context["planning_week"])
        self.assertEqual(len(response.context["planning_days"]), 1)



class BuildDaySeriesServiceTests(PlanningSetup):
    def test_create_build_days_returns_created_and_existing(self):
        created, existing = create_build_days(
            [self.saturday, self.saturday + timedelta(days=1)], label="X", actor=self.admin
        )
        self.assertEqual([day.date for day in created], [self.saturday + timedelta(days=1)])
        self.assertEqual(existing, [self.saturday])


class MealTests(PlanningSetup):
    """Mee-eten: lunch altijd, avondeten alleen op een dag met avondeten (C2)."""

    def test_lunch_is_saved_and_dinner_only_when_offered(self):
        saved = set_availability(self.sanne, self.day, ["morning"], meals=["lunch", "dinner"])
        self.assertEqual((saved.lunch, saved.dinner), (True, False))
        self.day.dinner = True
        self.day.save()
        saved = set_availability(self.sanne, self.day, ["morning"], meals=["dinner"])
        # Avondeten past niet bij alleen de ochtend.
        self.assertEqual((saved.lunch, saved.dinner), (False, False))
        saved = set_availability(self.sanne, self.day, ["morning", "evening"], meals=["dinner"])
        self.assertEqual((saved.lunch, saved.dinner), (False, True))

    def test_meals_need_a_part_and_clearing_the_parts_clears_the_meals(self):
        self.assertIsNone(set_availability(self.sanne, self.day, [], meals=["lunch"]))
        self.assertFalse(Availability.objects.exists())
        set_availability(self.sanne, self.day, ["morning"], meals=["lunch"])
        self.assertIsNone(set_availability(self.sanne, self.day, [], meals=["lunch"]))
        self.assertFalse(Availability.objects.exists())

    def test_htmx_save_with_meals(self):
        self.day.dinner = True
        self.day.save()
        client = self.volunteer_client()
        url = reverse("availability_save", args=[self.day.pk])
        response = client.post(
            url,
            {"parts": ["afternoon"], "meals": ["lunch", "dinner"]},
            HTTP_HX_REQUEST="true",
        )
        self.assertContains(response, 'name="meals" value="lunch" checked')
        self.assertContains(response, 'name="meals" value="dinner" checked')
        availability = Availability.objects.get()
        self.assertEqual((availability.lunch, availability.dinner), (True, True))
        client.post(url, {"parts": ["afternoon"], "meals": ["lunch"], "action": "clear"}, HTTP_HX_REQUEST="true")
        self.assertFalse(Availability.objects.exists())

    def test_day_block_offers_dinner_only_on_a_dinner_day(self):
        client = self.volunteer_client()
        url = reverse("availability_save", args=[self.day.pk])
        # Alleen 's ochtends: wel lunch, geen avondeten (die is er niet).
        response = client.post(url, {"parts": ["morning"]}, HTTP_HX_REQUEST="true")
        self.assertContains(response, 'value="lunch"')
        self.assertNotContains(response, 'value="dinner"')
        self.day.dinner = True
        self.day.save()
        # Alleen 's avonds op een dag met avondeten: geen lunch, wel avondeten.
        response = client.post(url, {"parts": ["evening"]}, HTTP_HX_REQUEST="true")
        self.assertNotContains(response, 'value="lunch"')
        self.assertContains(response, 'value="dinner"')
        self.assertNotContains(response, "dieetwens")
        client.post(url, {"action": "clear"}, HTTP_HX_REQUEST="true")

    def test_unknown_meal_is_refused(self):
        response = self.volunteer_client().post(
            reverse("availability_save", args=[self.day.pk]),
            {"parts": ["morning"], "meals": ["ontbijt"]},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Availability.objects.exists())


class BuildDayDinnerTests(PlanningSetup):
    def test_series_with_dinner_and_audit(self):
        first = self.saturday + timedelta(days=1)
        response = self.admin_client().post(
            reverse("admin_build_days"),
            {"first": first.isoformat(), "label": "Podium", "dinner": "on"},
        )
        self.assertRedirects(response, reverse("admin_build_days"))
        self.assertTrue(BuildDay.objects.get(date=first).dinner)
        event = AuditEvent.objects.get(action="planning.buildday_created")
        self.assertIs(event.details["dinner"], True)

    def test_without_the_box_there_is_no_dinner(self):
        first = self.saturday + timedelta(days=1)
        self.admin_client().post(reverse("admin_build_days"), {"first": first.isoformat()})
        self.assertFalse(BuildDay.objects.get(date=first).dinner)

    def test_edit_turns_dinner_on_and_audits_it(self):
        response = self.admin_client().post(
            reverse("build_day_edit", args=[self.day.pk]),
            {"date": self.day.date.isoformat(), "label": "Decorbouw", "dinner": "on"},
        )
        self.assertRedirects(response, reverse("admin_build_days"))
        self.day.refresh_from_db()
        self.assertTrue(self.day.dinner)
        event = AuditEvent.objects.get(action="planning.buildday_updated")
        self.assertEqual((event.details["old"]["dinner"], event.details["new"]["dinner"]), (False, True))

    def test_turning_dinner_off_drops_the_old_choices(self):
        self.day.dinner = True
        self.day.save()
        set_availability(self.sanne, self.day, ["morning"], meals=["lunch", "dinner"])
        self.admin_client().post(
            reverse("build_day_edit", args=[self.day.pk]),
            {"date": self.day.date.isoformat(), "label": "Decorbouw"},
        )
        choice = Availability.objects.get(volunteer=self.sanne)
        self.assertEqual((choice.lunch, choice.dinner), (True, False))

    def test_build_day_list_leaves_out_blocked_accounts(self):
        set_availability(self.sanne, self.day, ["morning"])
        set_availability(self.piet, self.day, ["morning"])
        self.piet.status = self.piet.Status.BLOCKED
        self.piet.save(update_fields=["status"])
        response = self.admin_client().get(reverse("admin_build_days"))
        self.assertEqual(next(day.available for day in response.context["build_days"] if day.pk == self.day.pk), 1)

    def test_meal_question_waits_for_a_day_part(self):
        response = self.volunteer_client().get(reverse("availability"))
        self.assertNotContains(response, "Eet je mee?")
        set_availability(self.sanne, self.day, ["afternoon"])
        response = self.volunteer_client().get(reverse("availability"))
        self.assertContains(response, "Eet je mee?")
        self.assertContains(response, 'value="lunch"')

    def test_whole_day_stays_on_and_a_whole_week_at_once(self):
        client = self.volunteer_client()
        url = reverse("availability_save", args=[self.day.pk])
        client.post(url, {"whole_day": "1"}, HTTP_HX_REQUEST="true")
        # Nog eens tikken wist niets (ook de maaltijden niet).
        client.post(url, {"whole_day": "1", "meals": ["lunch"]}, HTTP_HX_REQUEST="true")
        client.post(url, {"whole_day": "1", "meals": ["lunch"]}, HTTP_HX_REQUEST="true")
        saved = Availability.objects.get(volunteer=self.sanne)
        self.assertTrue(saved.whole_day and saved.lunch)
        Availability.objects.all().delete()

        sunday = BuildDay.objects.create(date=self.saturday + timedelta(days=1))
        set_availability(self.sanne, self.day, ["morning"], meals=["lunch"])
        week = iso_week_value(self.saturday)
        response = client.post(reverse("availability_week", args=[week]), {"action": "all"})
        self.assertRedirects(response, f"{reverse('availability')}#week-{week}")
        rows = {row.build_day_id: row for row in Availability.objects.filter(volunteer=self.sanne)}
        self.assertTrue(rows[self.day.pk].whole_day and rows[sunday.pk].whole_day)
        # De gekozen lunch blijft staan.
        self.assertTrue(rows[self.day.pk].lunch)
        client.post(reverse("availability_week", args=[week]), {"action": "clear"})
        self.assertFalse(Availability.objects.filter(volunteer=self.sanne).exists())
        # Alleen voor vrijwilligers.
        self.assertEqual(self.admin_client().post(reverse("availability_week", args=[week]), {"action": "all"}).status_code, 403)

    def test_form_shows_the_dinner_box(self):
        response = self.admin_client().get(reverse("admin_build_days"))
        self.assertContains(response, 'name="dinner"')
        self.assertContains(response, "Er is avondeten")


class ShiftPlannerRemovedTests(PlanningSetup):
    """Besluit december 2026 (S1): geen rooster meer, alleen bouwdagen en wie komt."""

    REMOVED = (
        "admin_shifts",
        "roster_import",
        "roster_example",
        "roster_copy",
        "roster_print",
        "shift_edit",
        "shift_cancel",
        "planning_schedule",
    )

    def test_removed_url_names_no_longer_resolve(self):
        for name in self.REMOVED:
            with self.subTest(name=name), self.assertRaises(NoReverseMatch):
                reverse(name, args=[1]) if name in ("shift_edit", "shift_cancel") else reverse(name)

    def test_old_roster_paths_are_gone(self):
        client = self.admin_client()
        for path in ("/beheer/rooster/importeren/", "/beheer/planning/inplannen/"):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 404)
        # Een oude bladwijzer naar het rooster komt bij Wie komt.
        self.assertRedirects(client.get("/beheer/rooster/"), reverse("admin_planning"))
        self.assertEqual(self.volunteer_client().get("/beheer/rooster/").status_code, 403)

    def test_future_shifts_were_cancelled_by_the_migration(self):
        import importlib

        from uren.models import Location, Shift

        migration = importlib.import_module("uren.migrations.0065_bouwdag_maaltijden")
        spot = Location.objects.create(name="Loods")
        start = timezone.now()
        past = Shift.objects.create(volunteer=self.sanne, location=spot, starts_at=start - timedelta(days=2), ends_at=start - timedelta(days=2, hours=-2))
        future = Shift.objects.create(volunteer=self.sanne, location=spot, starts_at=start + timedelta(days=2), ends_at=start + timedelta(days=2, hours=2))
        from django.apps import apps

        migration.cancel_future_shifts(apps, None)
        past.refresh_from_db()
        future.refresh_from_db()
        self.assertIsNone(past.cancelled_at)
        self.assertIsNotNone(future.cancelled_at)

    def test_planning_nav_and_tabs_point_to_wie_komt(self):
        response = self.admin_client().get(reverse("admin_build_days"))
        self.assertContains(response, f'href="{reverse("admin_planning")}"')
        self.assertContains(response, "Wie komt")
        self.assertNotContains(response, ">Rooster<")


class AvailabilityReviewTests(PlanningSetup):
    def test_unknown_week_action_changes_nothing_and_an_empty_week_says_so(self):
        set_availability(self.sanne, self.day, ["morning"])
        client = self.volunteer_client()
        week = iso_week_value(self.saturday)
        client.post(reverse("availability_week", args=[week]), {"action": "wis"})
        self.assertTrue(Availability.objects.filter(volunteer=self.sanne).exists())
        far = iso_week_value(self.saturday + timedelta(weeks=20))
        response = client.post(reverse("availability_week", args=[far]), {"action": "all"}, follow=True)
        self.assertContains(response, "geen bouwdagen meer")

    def test_the_build_day_note_stays_visible(self):
        self.day.note = "Neem laarzen mee"
        self.day.save()
        self.assertContains(self.volunteer_client().get(reverse("availability")), "Neem laarzen mee")
