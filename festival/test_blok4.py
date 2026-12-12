"""Blok 4 (december 2026): het weekoverzicht (C13), de vergaderagenda (C14)
en "Vraag het de app" (C16)."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from festival import ai, weekly
from festival.conftest import give, make_user
from festival.meeting_agenda import draft
from festival.models import Activity, ActivitySignup, Decision, Meeting, Task, WeeklyMail
from uren.models import AuditEvent, Notification

pytestmark = pytest.mark.django_db


@pytest.fixture
def ai_on(settings):
    settings.ANTHROPIC_API_KEY = "test"


def fake_answer(monkeypatch, payload):
    seen = {}

    def answer(**request):
        seen.update(request)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(payload))])

    monkeypatch.setattr(ai, "_ask", answer)
    return seen


# --- C14: agenda ----------------------------------------------------------------


def test_the_agenda_is_drafted_from_points_actions_and_deadlines(edition, organiser):
    today = timezone.localdate()
    last = Meeting.objects.create(edition=edition, title="Bestuur", held_on=today - timedelta(days=14), open_points="Vuurwerk\nParkeren")
    Task.objects.create(edition=edition, title="Hekken bestellen", meeting=last, assignee=organiser, due_date=today + timedelta(days=3))
    Task.objects.create(edition=edition, title="Klaar al", meeting=last, status=Task.Status.DONE)
    Task.objects.create(edition=edition, title="Begroting rond", due_date=today + timedelta(days=10))
    Task.objects.create(edition=edition, title="Ver weg", due_date=today + timedelta(days=60))
    text = draft(edition, today)
    assert text.startswith("1. Opening")
    assert "Vuurwerk" in text and "Parkeren" in text
    assert "Hekken bestellen (" in text and "Klaar al" not in text
    assert "Begroting rond" in text and "Ver weg" not in text
    assert text.splitlines()[-1].endswith("Rondvraag en sluiting")


def test_saving_the_agenda_makes_the_next_meeting(client, edition, organiser):
    page = client.get(reverse("festival_meeting_agenda"))
    assert page.status_code == 200 and "Opening en mededelingen" in page.content.decode()
    response = client.post(
        reverse("festival_meeting_agenda"),
        {"title": "Bestuur maart", "held_on": "2027-03-01", "agenda": "1. Opening\n2. Eigen punt: tenten", "action": "save"},
    )
    meeting = Meeting.objects.get(title="Bestuur maart")
    assert response["Location"] == reverse("festival_meeting", args=[meeting.pk])
    assert "Eigen punt: tenten" in meeting.agenda
    assert "Eigen punt: tenten" in client.get(response["Location"]).content.decode()


def test_the_ai_tidies_the_agenda_without_saving(client, edition, organiser, ai_on, monkeypatch):
    seen = fake_answer(monkeypatch, {"items": [
        {"title": "Opening", "minutes": 5, "lines": []},
        {"title": "Vuurwerk", "minutes": 20, "lines": ["Piet vertelt", "x" * 500]},
        {"title": "", "minutes": 3, "lines": []},
        {"title": "Rondvraag", "minutes": 999, "lines": []},
    ]})
    response = client.post(
        reverse("festival_meeting_agenda"),
        {"title": "Bestuur", "held_on": "2027-03-01", "agenda": "1. Opening\n2. Vuurwerk", "action": "ai"},
    )
    html = response.content.decode()
    assert response.status_code == 200 and not Meeting.objects.exists()
    agenda = response.context["form"]["agenda"].value()
    lines = agenda.splitlines()
    # Lege titels vallen weg, 999 minuten ook, en een regel wordt ingekort.
    assert lines[:3] == ["1. Opening (5 min)", "2. Vuurwerk (20 min)", "   - Piet vertelt"]
    assert lines[3] == "   - " + "x" * 200 and lines[4] == "3. Rondvraag"
    # Je eigen versie blijft te zien.
    assert "Jouw versie van voor het ordenen" in html
    assert "<concept>" in seen["messages"][0]["content"]
    assert AuditEvent.objects.filter(action="festival.agenda_tidied").exists()


def test_enter_in_the_agenda_form_saves_and_never_calls_the_ai(client, edition, organiser, ai_on, monkeypatch):
    monkeypatch.setattr(ai, "_ask", lambda **request: pytest.fail("de AI werd aangeroepen"))
    page = client.get(reverse("festival_meeting_agenda")).content.decode()
    # Opslaan staat vóór Laten ordenen: Enter in een veld kiest de eerste knop.
    assert page.index('value="save"') < page.index('value="ai"')
    client.post(reverse("festival_meeting_agenda"), {"title": "Bestuur", "held_on": "2027-03-01", "agenda": "1. Opening"})
    assert Meeting.objects.filter(title="Bestuur").exists()


# --- C16: vraag het de app ---------------------------------------------------------


@pytest.fixture
def knowledge(edition):
    Decision.objects.create(edition=edition, title="Vuurwerk", text="We doen dit jaar geen vuurwerk, wel een lasershow.")
    Decision.objects.create(edition=edition, title="Parkeren", text="Parkeren bij de sporthal.")
    Meeting.objects.create(edition=edition, title="Bestuur", transcript="Lang verhaal. Over het vuurwerk: te duur.")
    Task.objects.create(edition=edition, title="Vergunning vuurwerkshow aanvragen")


def test_search_finds_decisions_meetings_and_tasks(client, organiser, knowledge):
    html = client.get(reverse("festival_ask"), {"q": "wat hebben we besloten over het vuurwerk?"}).content.decode()
    assert "geen vuurwerk, wel een lasershow" in html
    assert "Bestuur" in html and "Vergunning vuurwerkshow aanvragen" in html
    assert "Parkeren bij de sporthal" not in html
    # Bij elk resultaat staat de editie.
    assert f"Besluit · {Decision.objects.get(title='Vuurwerk').edition.name}" in html
    # Een streepje maakt van een woord geen uitsluiting.
    assert "geen vuurwerk" in client.get(reverse("festival_ask"), {"q": "-vuurwerk"}).content.decode()
    # Zonder AI-koppeling geen AI-knop.
    assert "Vraag het de AI</button>" not in html


def test_the_ai_answers_only_from_what_was_found(client, organiser, knowledge, ai_on, monkeypatch):
    found = Decision.objects.get(title="Vuurwerk")
    seen = fake_answer(monkeypatch, {"answer": "Geen vuurwerk; een lasershow.", "refs": [f"B{found.pk}", "B99999", "X1"]})
    response = client.post(reverse("festival_ask"), {"q": "vuurwerk"})
    html = response.content.decode()
    assert "Geen vuurwerk; een lasershow." in html
    assert 'Bronnen: <a href="' + reverse("festival_decision_edit", args=[found.pk]) in html
    assert "B99999" not in html
    assert "Parkeren bij de sporthal" not in seen["messages"][0]["content"]
    event = AuditEvent.objects.get(action="festival.question_answered")
    assert "vuurwerk" not in json.dumps(event.details)


def test_only_the_organisation_may_ask(knowledge):
    client = Client()
    client.force_login(make_user("vrijwilliger", is_volunteer=True))
    assert client.get(reverse("festival_ask"), {"q": "vuurwerk"}).status_code == 403
    assert client.get(reverse("festival_meeting_agenda")).status_code == 403
    assert client.post(reverse("festival_week_mail"), {"by_mail": "0"}).status_code == 403


# --- C13: weekoverzicht -----------------------------------------------------------


def monday_morning():
    today = timezone.localdate()
    monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
    return timezone.make_aware(datetime.combine(monday, datetime.min.time()).replace(hour=9))


def test_the_weekly_summary_goes_out_once_on_monday(edition, settings):
    settings.EMAIL_HOST = "smtp.example.test"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    anna = make_user("anna", email="anna@example.test")
    give(anna)
    bob = make_user("bob", email="bob@example.test")
    give(bob)
    quiet = make_user("stil", email="stil@example.test")
    give(quiet)
    now = monday_morning()
    Task.objects.create(edition=edition, title="Hekken bestellen", assignee=anna, due_date=now.date() + timedelta(days=2))
    Task.objects.create(edition=edition, title="Bob zijn klus", assignee=bob, due_date=now.date() + timedelta(days=1))
    WeeklyMail.objects.create(user=bob, by_mail=False)
    WeeklyMail.objects.create(user=quiet, by_mail=False)
    Task.objects.create(edition=edition, title="Niets voor stil", assignee=None, due_date=now.date() + timedelta(days=40))

    assert weekly.send_weekly(now - timedelta(hours=2)) == 0  # vóór acht uur
    assert weekly.send_weekly(now + timedelta(days=1)) == 0  # dinsdag
    sent = weekly.send_weekly(now)
    # Anna en Bob hebben iets; "stil" ziet de deadlines van anderen.
    assert sent == 3
    assert Notification.objects.filter(user=anna, kind=weekly.KIND).count() == 1
    assert ["anna@example.test"] in [message.to for message in mail.outbox]
    assert all(message.to != ["bob@example.test"] for message in mail.outbox)  # mail uit, wel in de app
    assert Notification.objects.filter(user=bob, kind=weekly.KIND).exists()
    assert "Hekken bestellen" in next(m.body for m in mail.outbox if m.to == ["anna@example.test"])
    # Een tweede ronde dezelfde week doet niets.
    assert weekly.send_weekly(now + timedelta(hours=3)) == 0
    assert Notification.objects.filter(user=anna, kind=weekly.KIND).count() == 1


def test_mijn_week_shows_the_extras_and_the_mail_switch(client, edition, organiser, settings):
    settings.EMAIL_HOST = ""
    # Zonder mail geen schakelaar: de melding in de app komt toch.
    assert "Op maandag per mail" not in client.get(reverse("festival_home")).content.decode()
    settings.EMAIL_HOST = "smtp.example.test"
    organiser.email = "orga@example.test"
    organiser.save()
    today = timezone.localdate()
    other = make_user("piet")
    give(other)
    Task.objects.create(edition=edition, title="Piet zijn deadline", assignee=other, due_date=today - timedelta(days=today.weekday()) + timedelta(days=6))
    activity = Activity.objects.create(title="Panelen maken", date=today + timedelta(days=3), needed=4)
    ActivitySignup.objects.create(activity=activity, volunteer=make_user("vrijwilliger", is_volunteer=True))
    html = client.get(reverse("festival_home")).content.decode()
    assert "Piet zijn deadline" in html and "Panelen maken" in html and "1 nieuw deze week" in html
    assert "Op maandag per mail" in html and ">Uitzetten<" in html
    client.post(reverse("festival_week_mail"), {"by_mail": "0"})
    assert WeeklyMail.objects.get(user=organiser).by_mail is False
    assert ">Aanzetten<" in client.get(reverse("festival_home")).content.decode()


def test_a_failing_send_gives_the_week_back(edition, monkeypatch):
    anna = make_user("anna")
    give(anna)
    now = monday_morning()
    Task.objects.create(edition=edition, title="Hekken", assignee=anna, due_date=now.date())

    def broken(*args, **kwargs):
        raise RuntimeError("stuk")

    monkeypatch.setattr(weekly, "_send_one", broken)
    assert weekly.send_weekly(now) == 0
    assert WeeklyMail.objects.get(user=anna).last_week == ""
    monkeypatch.undo()
    assert weekly.send_weekly(now) == 1
    assert WeeklyMail.objects.get(user=anna).last_week == weekly.iso_week(now.date())


def test_search_uses_the_index_and_skips_rider_lines(client, organiser, edition, knowledge):
    from django.db import connection

    from festival import ask
    from festival.models import Act, meeting_search_vector

    act = Act.objects.create(edition=edition, name="De Band")
    Task.objects.create(edition=edition, title="Vuurwerkbril voor de drummer", act=act)
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL enable_seqscan = off")
        plan = (
            Meeting.objects.annotate(search=meeting_search_vector())
            .filter(search=ask._query(["vuurwerk"]))
            .explain()
        )
    assert "festival_meeting_search" in plan
    html = client.get(reverse("festival_ask"), {"q": "vuurwerk"}).content.decode()
    assert "Vuurwerkbril" not in html


def test_the_ai_gets_every_kind(knowledge):
    from festival import ask

    results = ask.search("vuurwerk")
    kinds = [item["kind"] for item in ask.for_ai(results)]
    assert {"besluit", "vergadering", "taak"} <= set(kinds)
