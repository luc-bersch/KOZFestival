"""Wat de review van december 2026 in de bezoekersapp heeft rechtgezet."""

import json
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from bezoekers import feedback, push, survey
from bezoekers.conftest import make_act, publish
from bezoekers.models import DayInfo, Feedback, VisitorPush
from bezoekers.test_meldingen import APPLE, subscribe, vapid  # noqa: F401
from festival import middleware

pytestmark = pytest.mark.django_db

AFTER = timezone.make_aware(datetime(2027, 5, 9, 10, 0))


@pytest.fixture
def clock(monkeypatch):
    def at(moment):
        monkeypatch.setattr(timezone, "now", lambda: moment)

    return at


def post(visitor, path, payload):
    body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
    return visitor.post(path, body, content_type="application/json")


def bundle(visitor):
    return json.loads(visitor.get("/api/inhoud.json").content)


# --- Pushaanmelding ----------------------------------------------------------------


def test_a_phone_with_a_day_that_was_just_hidden_still_signs_up(visitor, vapid, edition, saturday):  # noqa: F811
    """De grens op het aantal dagen was het aantal zichtbare dagen: werd een
    dag verborgen, dan werd elke telefoon die hem nog meestuurde geweigerd."""
    DayInfo.objects.filter(event_day=saturday).update(published=False)
    assert subscribe(visitor, {"endpoint": APPLE, "days": [saturday.pk, 999999]}).status_code == 204
    assert VisitorPush.objects.get().days == []
    too_many = list(range(push.MAX_DAYS + 1))
    assert subscribe(visitor, {"endpoint": APPLE, "days": too_many}).status_code == 400


# --- Service worker ----------------------------------------------------------------


def test_the_service_worker_keeps_every_picture_of_the_bundle_and_reports_late_news(visitor, edition):
    worker = visitor.get("/sw.js").content.decode()
    # Niet alleen de kaart en de acts: ook logo's van partners en de foto na afloop.
    assert "collect(data)" in worker and 'value.startsWith("/media/")' in worker
    assert "data.map.image" not in worker
    # Een pakket dat na het geduld binnenkomt en anders is, meldt hij aan de app.
    assert 'postMessage({ type: "koz-inhoud" })' in worker
    assert "bezoekers/push" in worker
    app = (Path(django_settings.BASE_DIR) / "bezoekers/static/bezoekers/app.js").read_text(encoding="utf-8")
    assert 'event.data.type === "koz-inhoud"' in app


# --- Uploads -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, args",
    [("bezoekers_farewell", []), ("bezoekers_sponsors", []), ("bezoekers_sponsor_edit", [1])],
)
def test_a_farewell_photo_and_a_partner_logo_may_be_as_big_as_one_photo(name, args):
    """Het formulier neemt een foto tot 12 MB aan; de grens vooraan stond voor
    deze schermen nog op 2 MB."""
    assert middleware.limit_for(reverse(name, args=args)) == middleware.SINGLE_IMAGE_LIMIT


# --- Feedback ------------------------------------------------------------------------


def test_half_a_character_is_refused_and_not_an_error(visitor, saturday, clock):
    clock(AFTER)
    # In JSON mag een half teken als \uXXXX staan; Python maakt er een losse
    # surrogaat van, en die kan de database niet opslaan.
    body = json.dumps({"day": saturday.pk, "score": 7, "good": "mooi HALF"}).replace("HALF", chr(92) + "ud83d")
    assert chr(92) + "ud83d" in body
    assert post(visitor, "/api/feedback", body).status_code == 400
    assert not Feedback.objects.exists()


def test_feedback_and_the_survey_do_not_wait_for_the_central_lock(visitor, saturday, clock, monkeypatch):
    """Publieke routes zonder account: duizenden telefoons tegelijk mogen het
    klokken niet ophouden. In een test staat alleen de transactie van de test
    zelf open."""
    clock(AFTER)
    depths = []

    def watched(kind, original):
        def add(edition, answer):
            depths.append((kind, list(connection.savepoint_ids)))
            return original(edition, answer)

        return add

    monkeypatch.setattr(feedback, "add", watched("feedback", feedback.add))
    monkeypatch.setattr(survey, "add", watched("enquete", survey.add))
    assert post(visitor, "/api/feedback", {"day": saturday.pk, "score": 8}).status_code == 204
    assert post(visitor, "/api/enquete", {"score": 9}).status_code == 204
    assert depths == [("feedback", []), ("enquete", [])]


# --- Tijden na middernacht -----------------------------------------------------------


def test_an_act_that_starts_after_midnight_does_not_end_before_it_starts(visitor, edition, saturday):
    late = publish(make_act(saturday, name="Nachtact", start=time(4, 30), end=time(5, 15))).act
    typo = publish(make_act(saturday, name="Tikfout", start=time(14, 0), end=time(13, 0))).act
    morning = publish(make_act(saturday, name="Ochtend", start=time(11, 0), end=time(10, 30))).act
    acts = {act["id"]: act for act in bundle(visitor)["acts"]}
    start, end = (datetime.fromisoformat(acts[late.pk][key]) for key in ("start", "end"))
    assert end - start == timedelta(minutes=45)
    assert (start.day, end.day) == (9, 9)
    # Een einde later op de dag vóór het begin is een tikfout en schuift niet;
    # in de ochtend evenmin (10:30 als einde van iets dat om 11:00 begint).
    assert datetime.fromisoformat(acts[typo.pk]["end"]).day == 8
    assert datetime.fromisoformat(acts[morning.pk]["end"]).day == 8


def test_a_day_that_closes_in_the_morning_closes_the_morning_after(visitor, edition, saturday):
    DayInfo.objects.filter(event_day=saturday).update(closes=time(5, 30))
    saturday.refresh_from_db()
    day = bundle(visitor)["days"][0]
    opens, closes = datetime.fromisoformat(day["opens"]), datetime.fromisoformat(day["closes"])
    assert closes - opens == timedelta(hours=15, minutes=30)
    assert feedback.closes_at(saturday) == closes
