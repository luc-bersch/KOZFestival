"""De agendalink (festival/agenda.py): maken, vernieuwen, ontkoppelen, het
open .ics-adres en wat erin staat."""

from datetime import UTC, datetime, time, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from festival import agenda
from festival.conftest import make_user
from festival.models import Activity, ActivitySignup, CalendarFeed
from uren.models import AuditEvent, Availability, BuildDay
from uren.security import hash_token

pytestmark = pytest.mark.django_db


def day(offset):
    return timezone.localdate() + timedelta(days=offset)


@pytest.fixture
def vera():
    return make_user("vera", is_volunteer=True)


@pytest.fixture
def crew(vera):
    client = Client()
    client.force_login(vera)
    return client


def make_link(client):
    """Maak een link en geef het token terug zoals de pagina het één keer toont."""
    assert client.post(reverse("calendar_feed_create")).status_code == 302
    html = client.get(reverse("availability")).content.decode()
    marker = "/agenda/"
    start = html.index(marker, html.index("agenda-link")) + len(marker)
    return html[start : html.index(".ics", start)]


def feed_url(token):
    return reverse("calendar_feed", args=[token])


def test_create_shows_the_link_once_and_stores_only_a_hash(crew, vera):
    html = crew.get(reverse("availability")).content.decode()
    assert "In je agenda" in html and "Agendalink maken" in html
    token = make_link(crew)
    feed = CalendarFeed.objects.get(user=vera)
    assert feed.token_hash == hash_token(token) and token not in feed.token_hash
    # Het token staat nergens leesbaar in de database.
    assert not CalendarFeed.objects.filter(token_hash=token).exists()
    # Na één weergave is het weg; de pagina zegt dan alleen dat er een koppeling is.
    html = crew.get(reverse("availability")).content.decode()
    assert token not in html and "Er is een agendalink" in html
    assert "Nieuwe link" in html and "Ontkoppelen" in html and "data-confirm" in html


def test_the_page_offers_webcal_and_https(crew):
    crew.post(reverse("calendar_feed_create"))
    response = crew.get(reverse("availability"))
    html = response.content.decode()
    assert 'href="webcal://testserver/agenda/' in html and "Openen in agenda" in html
    assert 'value="http://testserver/agenda/' in html and "data-copy-link" in html
    assert "no-store" in response["Cache-Control"]


def test_the_feed_answers_with_a_calendar(crew):
    token = make_link(crew)
    anonymous = Client()
    response = anonymous.get(feed_url(token))
    assert response.status_code == 200
    assert response["Content-Type"] == "text/calendar; charset=utf-8"
    assert response["Cache-Control"] == "private, max-age=900"
    assert response["X-Robots-Tag"] == "noindex"
    body = response.content.decode()
    assert body.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and body.endswith("END:VCALENDAR\r\n")
    assert "PRODID:" in body and "X-WR-CALNAME:KOZ bouwdagen" in body


def test_renewing_stops_the_old_link(crew, vera):
    old = make_link(crew)
    assert crew.post(reverse("calendar_feed_renew")).status_code == 302
    html = crew.get(reverse("availability")).content.decode()
    new = html[html.index("/agenda/", html.index("agenda-link")) + 8 :].split(".ics", 1)[0]
    assert new != old
    assert Client().get(feed_url(old)).status_code == 404
    assert Client().get(feed_url(new)).status_code == 200
    assert CalendarFeed.objects.filter(user=vera).count() == 1


def test_unlinking_removes_the_feed(crew, vera):
    token = make_link(crew)
    assert crew.post(reverse("calendar_feed_remove")).status_code == 302
    assert not CalendarFeed.objects.filter(user=vera).exists()
    assert Client().get(feed_url(token)).status_code == 404
    assert "Agendalink maken" in crew.get(reverse("availability")).content.decode()


def test_unknown_token_is_404(client):
    assert client.get(feed_url("bestaat-niet")).status_code == 404
    assert client.get(feed_url("x" * 500)).status_code == 404


@pytest.mark.parametrize(
    "change", [{"status": "blocked"}, {"is_active": False}, {"is_volunteer": False}, {"status": "deleted"}]
)
def test_a_user_who_no_longer_takes_part_gets_404(crew, vera, change):
    token = make_link(crew)
    # Langs save() om: dat leidt is_active af uit de status.
    type(vera).objects.filter(pk=vera.pk).update(**change)
    assert Client().get(feed_url(token)).status_code == 404


def test_the_routes_need_a_volunteer(client):
    for name in ("calendar_feed_create", "calendar_feed_renew", "calendar_feed_remove"):
        response = client.post(reverse(name))
        assert response.status_code == 302 and response["Location"].startswith(reverse("login")), name
        assert client.get(reverse(name)).status_code == 405, name
    client.force_login(make_user("orga-only", is_volunteer=False))
    for name in ("calendar_feed_create", "calendar_feed_renew", "calendar_feed_remove"):
        assert client.post(reverse(name)).status_code == 403, name
    assert not CalendarFeed.objects.exists()


def test_the_audit_holds_ids_and_no_token(crew, vera):
    token = make_link(crew)
    crew.post(reverse("calendar_feed_renew"))
    crew.post(reverse("calendar_feed_remove"))
    events = AuditEvent.objects.filter(action__startswith="festival.calendar_feed_")
    assert [e.action for e in events.order_by("occurred_at")] == [
        "festival.calendar_feed_created",
        "festival.calendar_feed_renewed",
        "festival.calendar_feed_removed",
    ]
    for event in events:
        text = repr(event.details) + str(event.target_id) + event.target_type
        assert token not in text and hash_token(token) not in text
        assert event.details["user_id"] == vera.pk


def test_the_feed_is_rate_limited(crew, settings):
    token = make_link(crew)
    settings.RATE_LIMIT_ENABLED = True
    settings.RATE_LIMIT_FESTIVAL_AGENDA = 2
    anonymous = Client()
    assert anonymous.get(feed_url(token)).status_code == 200
    assert anonymous.get(feed_url(token)).status_code == 200
    assert anonymous.get(feed_url(token)).status_code == 429


# --- De inhoud ---------------------------------------------------------------


def events_of(body):
    """De VEVENT-blokken, met de vouwen weer recht."""
    unfolded = body.replace("\r\n ", "")
    blocks = unfolded.split("BEGIN:VEVENT\r\n")[1:]
    return [dict(line.split(":", 1) for line in block.split("END:VEVENT")[0].split("\r\n") if ":" in line) for block in blocks]


def test_the_content_is_mine_and_in_the_window(vera):
    other = make_user("otto", is_volunteer=True)
    near = BuildDay.objects.create(date=day(3), label="Decorbouw", note="Neem werkhandschoenen mee")
    late = BuildDay.objects.create(date=day(4), evening_end=time(1))
    far = BuildDay.objects.create(date=day(7 * 27))
    old = BuildDay.objects.create(date=day(-40))
    mine = Availability.objects.create(volunteer=vera, build_day=near, morning=True, afternoon=True, lunch=True, dinner=True)
    evening = Availability.objects.create(volunteer=vera, build_day=late, evening=True)
    Availability.objects.create(volunteer=vera, build_day=far, morning=True)
    Availability.objects.create(volunteer=vera, build_day=old, morning=True)
    Availability.objects.create(volunteer=other, build_day=BuildDay.objects.create(date=day(5)), morning=True)

    timed = Activity.objects.create(
        title="Panelen maken", date=day(6), start_time=time(10), end_time=time(14), location="De loods", needed=1
    )
    whole = Activity.objects.create(title="Hekken; zetten, klaar", date=day(8), needed=2, location="Veld")
    full = Activity.objects.create(title="Vol", date=day(9), needed=1)
    ActivitySignup.objects.create(activity=timed, volunteer=vera)
    ActivitySignup.objects.create(activity=whole, volunteer=other)
    ActivitySignup.objects.create(activity=whole, volunteer=vera)
    ActivitySignup.objects.create(activity=full, volunteer=other)
    ActivitySignup.objects.create(activity=full, volunteer=vera)  # wachtlijst

    body = agenda.calendar(vera)
    events = {event["UID"]: event for event in events_of(body)}
    assert set(events) == {
        f"bouwdag-{mine.pk}@koz-festival",
        f"bouwdag-{evening.pk}@koz-festival",
        f"klus-{timed.pk}@koz-festival",
        f"klus-{whole.pk}@koz-festival",
    }
    first = events[f"bouwdag-{mine.pk}@koz-festival"]
    assert first["SUMMARY"] == "Bouwdag · Decorbouw"
    assert "Je komt: ochtend\\, middag" in first["DESCRIPTION"]
    assert "Je eet mee: lunch en avondeten" in first["DESCRIPTION"]
    # 09:00 tot 18:00 Amsterdamse tijd, in UTC.
    start = timezone.make_aware(datetime.combine(day(3), time(9)))
    assert first["DTSTART"] == start.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    second = events[f"bouwdag-{evening.pk}@koz-festival"]
    end = timezone.make_aware(datetime.combine(day(5), time(1)))
    assert second["SUMMARY"] == "Bouwdag" and second["DTEND"] == end.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    assert "Je eet mee" not in second["DESCRIPTION"]
    klus = events[f"klus-{timed.pk}@koz-festival"]
    assert klus["SUMMARY"] == "Panelen maken" and klus["LOCATION"] == "De loods"
    hele_dag = events[f"klus-{whole.pk}@koz-festival"]
    assert hele_dag["SUMMARY"] == "Hekken\\; zetten\\, klaar"
    assert f"DTSTART;VALUE=DATE:{day(8):%Y%m%d}" in body and f"DTEND;VALUE=DATE:{day(9):%Y%m%d}" in body
    # Geen namen van anderen.
    assert "Otto" not in body and "otto" not in body
    assert all("DTSTAMP" in event for event in events.values())


def test_lines_end_in_crlf_and_are_folded(vera):
    BuildDay.objects.create(date=day(2), label="Lang " * 15, note="Één heel lange toelichting met é en ü " * 3)
    Availability.objects.create(volunteer=vera, build_day=BuildDay.objects.get(date=day(2)), morning=True)
    body = agenda.calendar(vera)
    raw = body.encode()
    assert b"\n" not in raw.replace(b"\r\n", b"")
    lines = body.split("\r\n")[:-1]
    assert all(len(line.encode()) <= 75 for line in lines)
    assert any(line.startswith(" ") for line in lines)
    # Recht gevouwen is de tekst weer heel.
    assert "Één heel lange toelichting" in body.replace("\r\n ", "")


def test_escape_and_fold():
    assert agenda.escape("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne"
    folded = agenda.fold("X" * 200)
    assert [len(part) for part in folded] == [75, 75, 52]
    assert all(part.startswith(" ") for part in folded[1:])
    # Een teken van twee bytes wordt nooit doormidden gesneden.
    for part in agenda.fold("é" * 100):
        assert len(part.encode()) <= 75
        part.encode().decode()
