"""Feedback na een dag (bezoekers/feedback.py) en het liedboek.

Wat naar buiten mag en de lijst met publieke routes staan in test_publiek.py;
hier wat de schrijfroute aanneemt, de vraag na elke dag en het beheer.
"""

import json
from datetime import datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from bezoekers import feedback, push
from bezoekers.models import Feedback, InfoBlock, PublicApp, VisitorMessage
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

# Zaterdag 8 mei 2027, 14:00 tot 01:00 (conftest.saturday).
DURING = timezone.make_aware(datetime(2027, 5, 8, 20, 0))
AFTER = timezone.make_aware(datetime(2027, 5, 9, 10, 0))


def send(visitor, payload, **extra):
    body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
    extra.setdefault("content_type", "application/json")
    return visitor.post("/api/feedback", body, **extra)


@pytest.fixture
def clock(monkeypatch):
    def at(moment):
        monkeypatch.setattr(timezone, "now", lambda: moment)

    return at


def test_an_answer_is_stored_anonymously(visitor, saturday, clock):
    clock(AFTER)
    response = send(visitor, {"day": saturday.pk, "score": 8, "good": "  De sfeer!\r\n", "better": "Meer wc's"})
    assert response.status_code == 204
    assert "no-store" in response["Cache-Control"]
    answer = Feedback.objects.get()
    assert (answer.day, answer.score, answer.good, answer.better) == (saturday, 8, "De sfeer!", "Meer wc's")
    # Niets over het toestel of het adres.
    assert {field.name for field in Feedback._meta.get_fields()} == {
        "id", "edition", "day", "score", "good", "better", "created_at",
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"day": "x", "score": 8},
        {"score": 8},
        {"day": 0, "score": 8},
        {"day": None, "score": 0},
        {"day": None, "score": 11},
        {"day": None, "score": True},
        {"day": None, "score": 7.5},
        {"day": None, "score": 7, "good": "x" * 501},
        {"day": None, "score": 7, "good": ["lijst"]},
        {"day": None, "score": 7, "name": "Piet"},
        [1, 2],
    ],
)
def test_wrong_answers_are_refused(visitor, saturday, clock, payload):
    clock(AFTER)
    if isinstance(payload, dict) and payload.get("day", 1) is None:
        payload["day"] = saturday.pk
    assert send(visitor, payload).status_code == 400
    assert not Feedback.objects.exists()


def test_only_json_small_and_with_the_app_open(visitor, saturday, clock, edition):
    clock(AFTER)
    good = {"day": saturday.pk, "score": 7}
    assert send(visitor, good, content_type="text/plain").status_code == 415
    assert send(visitor, json.dumps(good) + " " * feedback.MAX_BODY).status_code == 413
    assert send(visitor, "{kapot").status_code == 400
    PublicApp.objects.filter(edition=edition).update(is_open=False)
    assert send(visitor, good).status_code == 404
    assert not Feedback.objects.exists()


def test_only_a_day_that_has_started_and_is_not_long_over(visitor, saturday, clock):
    payload = {"day": saturday.pk, "score": 9}
    clock(DURING - timedelta(hours=8))
    assert send(visitor, payload).status_code == 410
    clock(DURING)
    assert send(visitor, payload).status_code == 204
    clock(AFTER + feedback.OPEN_FOR)
    assert send(visitor, payload).status_code == 410
    assert Feedback.objects.count() == 1


def test_control_characters_are_removed(saturday):
    answer = feedback.clean({"day": saturday.pk, "score": 5, "good": "a\x00b‮c\nd"}, {saturday.pk})
    assert answer["good"] == "abc\nd"


def test_the_question_is_scheduled_once_per_day(saturday, edition):
    before = timezone.make_aware(datetime(2027, 5, 1, 12, 0))
    created = feedback.schedule(edition, before)
    assert len(created) == 1
    message = created[0]
    assert message.feedback_day == saturday and message.day == saturday
    assert message.title == "Hoe vond je KOZ-Festival?"
    # Een kwartier na sluiten (01:00 's nachts).
    assert timezone.localtime(message.send_at).replace(tzinfo=None) == datetime(2027, 5, 9, 1, 15)
    assert feedback.schedule(edition, before) == []
    # Tegengehouden in het beheer: hij komt niet terug.
    message.cancelled_at = before
    message.save()
    assert feedback.schedule(edition, before) == []
    assert VisitorMessage.objects.count() == 1


def test_a_waiting_question_moves_with_the_closing_time(saturday, edition):
    from datetime import time

    before = timezone.make_aware(datetime(2027, 5, 1, 12, 0))
    message = feedback.schedule(edition, before)[0]
    saturday.visitor_info.closes = time(2, 0)
    saturday.visitor_info.save()
    assert feedback.schedule(edition, before) == []
    message.refresh_from_db()
    assert timezone.localtime(message.send_at).replace(tzinfo=None) == datetime(2027, 5, 9, 2, 15)


def test_one_question_per_day_even_when_two_rounds_race(saturday, edition):
    from django.db import IntegrityError, transaction

    feedback.schedule(edition, timezone.make_aware(datetime(2027, 5, 1)))
    with pytest.raises(IntegrityError), transaction.atomic():
        VisitorMessage.objects.create(edition=edition, title="x", body="x", send_at=AFTER, feedback_day=saturday)


def test_no_question_for_a_day_that_is_already_over(saturday, edition):
    assert feedback.schedule(edition, AFTER) == []


def test_the_push_opens_the_form(saturday, edition):
    message = feedback.schedule(edition, timezone.make_aware(datetime(2027, 5, 1)))[0]
    message.sent_at = message.send_at
    message.save()
    items = push.feed(edition, message.send_at + timedelta(minutes=1))["messages"]
    assert items == [
        {"id": message.pk, "title": message.title, "body": message.body, "day": saturday.pk, "feedback": saturday.pk, "survey": False}
    ]


def test_old_answers_go_away(saturday, edition):
    old = Feedback.objects.create(edition=edition, day=saturday, score=6)
    Feedback.objects.filter(pk=old.pk).update(created_at=timezone.now() - feedback.KEEP_FOR - timedelta(days=1))
    fresh = Feedback.objects.create(edition=edition, day=saturday, score=7)
    assert feedback.tidy() == 1
    assert list(Feedback.objects.all()) == [fresh]


def test_the_admin_shows_the_average_and_can_remove_an_answer(client, organiser, saturday, edition):
    Feedback.objects.create(edition=edition, day=saturday, score=6, good="Muziek")
    second = Feedback.objects.create(edition=edition, day=saturday, score=9, better="Mijn naam is Piet")
    page = client.get(reverse("bezoekers_feedback")).content.decode()
    assert "7,5" in page or "7.5" in page
    assert "Muziek" in page and "Mijn naam is Piet" in page
    response = client.post(reverse("bezoekers_feedback_delete", args=[second.pk]))
    assert response.status_code == 302
    assert not Feedback.objects.filter(pk=second.pk).exists()
    assert AuditEvent.objects.filter(action="bezoekers.feedback_deleted").count() == 1


def test_the_admin_needs_the_organisation_module(client, saturday, edition):
    from festival.conftest import make_user

    answer = Feedback.objects.create(edition=edition, day=saturday, score=6)
    assert client.get(reverse("bezoekers_feedback")).status_code in (302, 403)
    client.force_login(make_user("vrijwilliger"))
    assert client.get(reverse("bezoekers_feedback")).status_code in (302, 403)
    assert client.post(reverse("bezoekers_feedback_delete", args=[answer.pk])).status_code in (302, 403)
    assert Feedback.objects.filter(pk=answer.pk).exists()


def test_songs_go_out_as_info_of_their_own_kind(visitor, edition, saturday):
    InfoBlock.objects.create(edition=edition, kind="liedboek", title="214 · Io vivat", body="Io vivat, nostrorum sanitas", published=True)
    InfoBlock.objects.create(edition=edition, kind="liedboek", title="Verborgen", body="x", published=False)
    data = json.loads(visitor.get("/api/inhoud.json").content)
    songs = [block for block in data["info"] if block["kind"] == "liedboek"]
    assert [song["title"] for song in songs] == ["214 · Io vivat"]


# --- Na de security-review van 1 december 2026 ---------------------------------


def test_a_day_has_a_ceiling_for_all_addresses_together(visitor, saturday, clock, monkeypatch):
    """De limiet per adres is ruim (gedeelde 4G-adressen); zonder plafond kon een
    script de antwoorden van echte bezoekers wegdrukken."""
    from bezoekers import feedback

    clock(AFTER)
    monkeypatch.setattr(feedback, "MAX_PER_DAY", 2)
    for _ in range(2):
        assert send(visitor, {"day": saturday.pk, "score": 8}).status_code == 204
    refused = send(visitor, {"day": saturday.pk, "score": 8})
    assert refused.status_code == 429 and refused["Retry-After"]
    assert Feedback.objects.count() == 2


def test_an_answer_of_another_edition_cannot_be_removed_here(client, organiser, saturday, edition):
    from festival.models import Edition

    other = Edition.objects.create(name="KOZ 2020")
    answer = Feedback.objects.create(edition=other, day=saturday, score=6)
    assert client.post(reverse("bezoekers_feedback_delete", args=[answer.pk])).status_code == 404
    assert Feedback.objects.filter(pk=answer.pk).exists()
