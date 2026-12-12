"""Activiteiten met inschrijven (festival/activities.py): plekken, wachtlijst,
doorschuiven, afmelden, herinneringen en wie wat mag."""

from datetime import datetime, time, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from festival import activities
from festival.conftest import give, make_user
from festival.models import Activity, ActivitySignup
from uren.models import Notification

pytestmark = pytest.mark.django_db


def soon(days=7):
    return timezone.localdate() + timedelta(days=days)


@pytest.fixture
def activity():
    return Activity.objects.create(title="Panelen maken", date=soon(), needed=2, location="De loods")


def volunteer(name):
    client = Client()
    user = make_user(name, is_volunteer=True)
    client.force_login(user)
    return client, user


def test_sign_up_until_full_then_waitlist(activity):
    (a, anna), (b, bob), (c, cor) = volunteer("anna"), volunteer("bob"), volunteer("cor")
    for client in (a, b, c):
        assert client.post(reverse("activity_signup", args=[activity.pk])).status_code == 302
    going, waiting = activities.split(activity)
    assert [s.volunteer for s in going] == [anna, bob] and [s.volunteer for s in waiting] == [cor]
    # Iedereen ziet wie er komt en wie wacht.
    html = c.get(reverse("activities")).content.decode()
    assert "2 van 2" in html and "Anna" in html and "Bob" in html and "Wachtlijst 1" in html
    # Twee keer inschrijven telt één keer.
    a.post(reverse("activity_signup", args=[activity.pk]))
    assert activity.signups.count() == 3


def test_cancelling_moves_the_waitlist_up_and_tells_them(activity):
    (a, anna), (b, bob), (c, cor) = volunteer("anna"), volunteer("bob"), volunteer("cor")
    for client in (a, b, c):
        client.post(reverse("activity_signup", args=[activity.pk]))
    a.post(reverse("activity_cancel", args=[activity.pk]))
    going, waiting = activities.split(activity)
    assert [s.volunteer for s in going] == [bob, cor] and not waiting
    assert Notification.objects.filter(user=cor, title="Je kunt mee").count() == 1
    # Wie zichzelf afmeldt, krijgt geen melding.
    assert not Notification.objects.filter(user=anna).exists()


def test_more_or_fewer_people_needed(client, organiser, activity):
    people = [volunteer(name) for name in ("anna", "bob", "cor")]
    for c, _ in people:
        c.post(reverse("activity_signup", args=[activity.pk]))
    cor = people[2][1]
    data = {"title": activity.title, "date": activity.date.isoformat(), "needed": 3, "location": "De loods"}
    assert client.post(reverse("festival_activity", args=[activity.pk]), data).status_code == 302
    assert Notification.objects.filter(user=cor, title="Je kunt mee").count() == 1
    data["needed"] = 1
    client.post(reverse("festival_activity", args=[activity.pk]), data)
    for _, user in people[1:]:
        assert Notification.objects.filter(user=user, title="Je staat op de wachtlijst").count() == 1


def test_the_organisation_sets_up_removes_and_calls_off(client, organiser):
    data = {"title": "Panelen maken", "date": soon(3).isoformat(), "start_time": "10:00", "needed": 5}
    response = client.post(reverse("festival_activities"), data)
    activity = Activity.objects.get(title="Panelen maken")
    assert response["Location"] == reverse("festival_activity", args=[activity.pk])
    # In het verleden openzetten kan niet.
    client.post(reverse("festival_activities"), {**data, "title": "Gisteren", "date": soon(-1).isoformat()})
    assert not Activity.objects.filter(title="Gisteren").exists()
    a, anna = volunteer("anna")
    a.post(reverse("activity_signup", args=[activity.pk]))
    signup = ActivitySignup.objects.get(volunteer=anna)
    client.post(reverse("festival_activity_signup_remove", args=[signup.pk]))
    assert not ActivitySignup.objects.exists()
    assert Notification.objects.filter(user=anna, title="Afgemeld voor een activiteit").exists()
    a.post(reverse("activity_signup", args=[activity.pk]))
    client.post(reverse("festival_activity_delete", args=[activity.pk]))
    assert not Activity.objects.exists()
    assert Notification.objects.filter(user=anna, title="Activiteit gaat niet door").exists()


def test_past_activities_are_closed():
    past = Activity.objects.create(title="Geweest", date=soon(-2), needed=3)
    a, anna = volunteer("anna")
    a.post(reverse("activity_signup", args=[past.pk]))
    assert not past.signups.exists()
    assert "Geweest" not in a.get(reverse("activities")).content.decode()


def test_a_reminder_the_day_before_once(activity):
    activity.date = soon(1)
    activity.save()
    (a, anna), (b, _bob), (c, cor) = volunteer("anna"), volunteer("bob"), volunteer("cor")
    for client in (a, b, c):
        client.post(reverse("activity_signup", args=[activity.pk]))
    today = timezone.localdate()
    morning = timezone.make_aware(datetime.combine(today, time(9, 0)))
    evening = timezone.make_aware(datetime.combine(today, time(18, 0)))
    assert activities.send_reminders(morning) == 0  # pas 's avonds
    assert activities.send_reminders(evening) == 2  # de wachtlijst gaat niet mee
    assert activities.send_reminders(evening) == 0
    assert Notification.objects.filter(user=anna, title__startswith="Morgen").count() == 1
    assert not Notification.objects.filter(user=cor, title__startswith="Morgen").exists()


def test_who_may_do_what(activity):
    # Zonder login: naar inloggen.
    anonymous = Client()
    for url in (reverse("activities"), reverse("activity_signup", args=[activity.pk])):
        response = anonymous.post(url) if "inschrijven" in url else anonymous.get(url)
        assert response.status_code == 302 and response["Location"].startswith(reverse("login"))
    # Een account dat nog niet actief is, schrijft niet in.
    waiting = Client()
    waiting.force_login(make_user("wachtend", status="pending", is_volunteer=True))
    waiting.post(reverse("activity_signup", args=[activity.pk]))
    assert not activity.signups.exists()
    # Een vrijwilliger zet niets klaar.
    a, _ = volunteer("anna")
    assert a.get(reverse("festival_activities")).status_code == 403
    assert a.post(reverse("festival_activity_delete", args=[activity.pk])).status_code == 403
    assert Activity.objects.filter(pk=activity.pk).exists()


def test_needed_must_be_sensible(client, organiser):
    for needed in (0, 201, -1):
        client.post(reverse("festival_activities"), {"title": "X", "date": soon().isoformat(), "needed": needed})
    assert not Activity.objects.exists()


def test_the_crew_app_and_backstage_both_link_it(client, organiser):
    give(organiser, "opbouw")
    assert reverse("festival_activities") in client.get(reverse("festival_backstage_start")).content.decode()
    a, _ = volunteer("anna")
    assert reverse("activities") in a.get(reverse("availability")).content.decode()


def test_someone_who_stopped_keeps_no_place(activity):
    (a, anna), (b, bob), (c, cor) = volunteer("anna"), volunteer("bob"), volunteer("cor")
    for client in (a, b, c):
        client.post(reverse("activity_signup", args=[activity.pk]))
    anna.status = anna.Status.BLOCKED
    anna.save()
    going, waiting = activities.split(activity)
    assert [s.volunteer for s in going] == [bob, cor] and not waiting
    assert "Anna" not in c.get(reverse("activities")).content.decode()


def test_a_moved_activity_tells_everyone_and_reminds_again(client, organiser, activity):
    (a, anna), (b, bob), (c, cor) = volunteer("anna"), volunteer("bob"), volunteer("cor")
    for x in (a, b, c):
        x.post(reverse("activity_signup", args=[activity.pk]))
    ActivitySignup.objects.update(reminded=True)
    data = {"title": activity.title, "date": soon(9).isoformat(), "needed": 2, "location": "Het terrein"}
    client.post(reverse("festival_activity", args=[activity.pk]), data)
    for user in (anna, bob, cor):
        assert Notification.objects.filter(user=user, title="Activiteit gewijzigd").count() == 1
    assert not ActivitySignup.objects.filter(reminded=True).exists()
    # Alleen de titel aanpassen: geen bericht.
    client.post(reverse("festival_activity", args=[activity.pk]), {**data, "title": "Panelen zagen"})
    assert Notification.objects.filter(user=anna, title="Activiteit gewijzigd").count() == 1
    # Naar het verleden verplaatsen kan niet.
    client.post(reverse("festival_activity", args=[activity.pk]), {**data, "date": soon(-1).isoformat()})
    activity.refresh_from_db()
    assert activity.date == soon(9)


def test_opening_an_activity_can_tell_all_volunteers(client, organiser):
    _, anna = volunteer("anna")
    _, gone = volunteer("weg")
    gone.status = gone.Status.BLOCKED
    gone.save()
    data = {"title": "Panelen maken", "date": soon(3).isoformat(), "needed": 5, "announce": "on"}
    client.post(reverse("festival_activities"), data)
    assert Notification.objects.filter(user=anna, title="Wie helpt? Panelen maken").count() == 1
    assert not Notification.objects.filter(user=gone).exists()
    client.post(reverse("festival_activities"), {**data, "title": "Stil", "announce": ""})
    assert not Notification.objects.filter(title__contains="Stil").exists()


def test_an_activity_that_ended_today_is_closed(activity):
    now = timezone.localtime()
    activity.date = now.date()
    activity.end_time = (now - timedelta(minutes=5)).time()
    activity.save()
    a, _ = volunteer("anna")
    if activity.end_time < now.time():  # niet rond middernacht
        a.post(reverse("activity_signup", args=[activity.pk]))
        assert not activity.signups.exists()


def test_reminders_stay_quiet_at_night(monkeypatch):
    from io import StringIO

    from django.core.management import call_command

    from festival.management.commands import festival_herinneringen as command

    night = timezone.make_aware(datetime.combine(timezone.localdate(), time(2, 0)))
    monkeypatch.setattr(command.timezone, "localtime", lambda *args: night)
    out = StringIO()
    call_command("festival_herinneringen", stdout=out)
    assert "Stille uren" in out.getvalue()


def test_an_overnight_activity_is_not_over_after_midnight_of_its_first_day():
    today = timezone.localdate()
    activity = Activity(title="Nachtklus", date=today, start_time=time(20, 0), end_time=time(2, 0), needed=2)
    early = timezone.make_aware(datetime.combine(today, time(2, 30)))
    assert not activities.is_over(activity, early)
    normal = Activity(title="Ochtend", date=today, start_time=time(9, 0), end_time=time(12, 0), needed=2)
    assert activities.is_over(normal, timezone.make_aware(datetime.combine(today, time(12, 30))))


def test_no_double_message_when_number_and_date_change_together(client, organiser, activity):
    people = [volunteer(name) for name in ("anna", "bob", "cor")]
    for c, _ in people:
        c.post(reverse("activity_signup", args=[activity.pk]))
    cor = people[2][1]
    data = {"title": activity.title, "date": soon(9).isoformat(), "needed": 3, "location": "De loods"}
    client.post(reverse("festival_activity", args=[activity.pk]), data)
    assert Notification.objects.filter(user=cor).count() == 1
    assert Notification.objects.filter(user=people[0][1], title="Activiteit gewijzigd").count() == 1


def test_announcing_at_night_does_not_wake_phones(client, organiser, monkeypatch):
    from uren import push

    _, anna = volunteer("anna")
    woken = []
    monkeypatch.setattr(push, "push_available", lambda: True)
    monkeypatch.setattr(push, "wake", lambda user: woken.append(user))
    night = timezone.make_aware(datetime.combine(timezone.localdate(), time(23, 30)))
    monkeypatch.setattr(activities.timezone, "localtime", lambda *args: night)
    client.post(reverse("festival_activities"), {"title": "Laat", "date": soon(3).isoformat(), "needed": 2, "announce": "on"})
    assert Notification.objects.filter(user=anna, title="Wie helpt? Laat").exists()
    assert woken == []


# --- S9: klussen met plek op Start -------------------------------------------


def test_start_shows_jobs_with_room_and_signs_up_in_one_tap(activity):
    a, anna = volunteer("anna")
    Activity.objects.create(title="Al geweest", date=timezone.localdate() - timedelta(days=1), needed=3)
    full = Activity.objects.create(title="Vol", date=soon(), needed=1)
    ActivitySignup.objects.create(activity=full, volunteer=make_user("bob", is_volunteer=True))
    html = a.get(reverse("start")).content.decode()
    assert "Klussen met plek" in html and "Panelen maken" in html and "nog 2 plekken" in html
    assert "Al geweest" not in html and "Vol" not in html
    assert reverse("activity_signup", args=[activity.pk]) in html
    response = a.post(reverse("activity_signup", args=[activity.pk]), {"from": "start"})
    # Na inschrijven terug op Start; daar staat de klus niet meer bovenaan.
    assert response.status_code == 302 and response["Location"] == reverse("start")
    assert ActivitySignup.objects.filter(activity=activity, volunteer=anna).exists()
    assert "Klussen met plek" not in a.get(reverse("start")).content.decode()


def test_start_shows_at_most_three_jobs_and_counts_the_rest():
    for number in range(5):
        Activity.objects.create(title=f"Klus {number}", date=soon(number + 1), needed=2)
    a, _anna = volunteer("anna")
    html = a.get(reverse("start")).content.decode()
    assert all(f"Klus {number}" in html for number in range(3))
    assert "Klus 3" not in html and "En nog 2 klussen met plek" in html


def test_no_job_block_for_someone_who_is_not_crew(activity):
    client = Client()
    client.force_login(make_user("org", is_volunteer=False))
    assert "Klussen met plek" not in client.get(reverse("start")).content.decode()
