"""Pushmeldingen voor bezoekers (bezoekers/push.py).

Zelfde regel als test_publiek.py: aan- en afmelden zijn openbare schrijfroutes.
Faalt hier iets, dan ligt er een deur open; los de oorzaak op.
"""

import json
from datetime import time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from bezoekers import push
from bezoekers.conftest import VISITOR_HOST, make_act, publish
from bezoekers.models import ActReminder, PublicApp, VisitorMessage, VisitorPush
from uren.models import AuditEvent
from uren.push import generate_private_key_pem

pytestmark = pytest.mark.django_db

FCM = "https://fcm.googleapis.com/fcm/send/abc123"
APPLE = "https://web.push.apple.com/QGx2"


@pytest.fixture
def vapid(settings):
    settings.VAPID_PRIVATE_KEY = generate_private_key_pem()
    settings.VAPID_CONTACT = "https://crew.koz.test"


@pytest.fixture
def woken(monkeypatch):
    """Geen echte pushdienst: we onthouden wie gewekt wordt."""
    calls = []

    def fake(subscription, timeout=2):
        calls.append(subscription.endpoint)
        return (not subscription.endpoint.endswith("dood"), subscription.endpoint.endswith("dood"))

    monkeypatch.setattr(push, "send_wakeup", fake)
    return calls


def subscribe(visitor, payload, **extra):
    body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
    return visitor.post("/api/push", body, content_type=extra.pop("content_type", "application/json"), **extra)


# --- Aanmelden ---------------------------------------------------------------------


def test_a_phone_signs_up_with_days_and_favourites(visitor, vapid, edition, saturday):
    act = publish(make_act(saturday)).act
    response = subscribe(visitor, {"endpoint": FCM, "days": [saturday.pk], "acts": [act.pk]})
    assert response.status_code == 204 and not response.cookies
    assert "no-store" in response["Cache-Control"]
    row = VisitorPush.objects.get()
    assert (row.endpoint, row.days, row.acts) == (FCM, [saturday.pk], [act.pk])
    # Opnieuw aanmelden werkt het abonnement bij, er komt er geen bij.
    subscribe(visitor, {"endpoint": FCM, "days": [], "acts": []})
    assert VisitorPush.objects.get().acts == []


def test_only_known_push_services_and_known_fields_get_in(visitor, vapid, edition, saturday):
    """Het pushadres is een URL waar de server later naartoe belt: alleen de
    bekende pushdiensten, anders kon iemand de server laten bellen waarheen hij wil."""
    for payload in (
        {"endpoint": "https://evil.example/fcm/send/x"},
        {"endpoint": "http://fcm.googleapis.com/fcm/send/x"},
        {"endpoint": "https://fcm.googleapis.com:8443/fcm/send/x"},
        {"endpoint": "https://169.254.169.254/latest"},
        {"endpoint": FCM, "naam": "Jan"},
        {"endpoint": FCM, "days": "alle"},
        {"endpoint": FCM, "acts": [True]},
        {"endpoint": FCM, "acts": list(range(250))},
        ["endpoint"],
        "geen json",
    ):
        assert subscribe(visitor, payload).status_code == 400, payload
    assert subscribe(visitor, {"endpoint": FCM}, content_type="text/plain").status_code == 415
    assert subscribe(visitor, json.dumps({"endpoint": FCM, "x": "y" * 3000})).status_code == 413
    assert not VisitorPush.objects.exists()


def test_hidden_days_and_acts_fall_away_quietly(visitor, vapid, edition, saturday):
    from bezoekers.models import ActListing

    hidden = ActListing.objects.create(act=make_act(saturday, name="Verborgen"), published=False).act
    assert subscribe(visitor, {"endpoint": APPLE, "days": [999999], "acts": [hidden.pk]}).status_code == 204
    row = VisitorPush.objects.get()
    assert row.days == [] and row.acts == []


def test_no_push_while_the_app_is_closed_or_without_a_key(visitor, settings, edition):
    settings.VAPID_PRIVATE_KEY = ""
    settings.VAPID_PRIVATE_KEY_FILE = "/bestaat/niet"
    assert subscribe(visitor, {"endpoint": FCM}).status_code == 404
    settings.VAPID_PRIVATE_KEY = generate_private_key_pem()
    settings.VAPID_CONTACT = "https://crew.koz.test"
    PublicApp.objects.update(is_open=False)
    assert subscribe(visitor, {"endpoint": FCM}).status_code == 404
    assert visitor.get("/api/meldingen.json").status_code == 404


def test_signing_off_removes_the_phone(visitor, vapid, edition):
    subscribe(visitor, {"endpoint": FCM})
    response = visitor.post("/api/push/stop", json.dumps({"endpoint": FCM}), content_type="application/json")
    assert response.status_code == 204 and not VisitorPush.objects.exists()


def test_the_push_routes_have_a_limit_per_address(visitor, vapid, edition, settings):
    settings.RATE_LIMIT_VISITOR_PUSH = 2
    statuses = [subscribe(visitor, {"endpoint": FCM}).status_code for _ in range(3)]
    assert statuses == [204, 204, 429]


def test_other_posts_on_the_visitor_address_still_stop_at_the_door(visitor):
    for path in ("/api/push/", "/api/meldingen.json", "/api/push/stop/", "/api/pushx"):
        assert visitor.post(path).status_code == 405, path


def test_the_push_routes_do_not_exist_on_the_crew_address(client, organiser, vapid):
    response = client.post("/api/push", json.dumps({"endpoint": FCM}), content_type="application/json")
    assert response.status_code in (403, 404, 405)
    assert not VisitorPush.objects.exists()


# --- Wat de telefoon ophaalt ---------------------------------------------------------


def test_the_feed_has_only_recent_sent_messages(visitor, edition, saturday):
    now = timezone.now()
    VisitorMessage.objects.create(edition=edition, title="Regen", body="Om 16:00", day=saturday, send_at=now, sent_at=now)
    VisitorMessage.objects.create(edition=edition, title="Gepland", body="x", send_at=now + timedelta(hours=1))
    VisitorMessage.objects.create(edition=edition, title="Ingetrokken", body="x", send_at=now, sent_at=now, cancelled_at=now)
    VisitorMessage.objects.create(edition=edition, title="Oud", body="x", send_at=now - timedelta(days=1), sent_at=now - timedelta(days=1))
    response = visitor.get("/api/meldingen.json")
    data = json.loads(response.content)
    assert [(m["title"], m["day"]) for m in data["messages"]] == [("Regen", saturday.pk)]
    assert set(data["messages"][0]) == {"id", "title", "body", "day"}
    assert "public" in response["Cache-Control"] and not response.cookies


def test_the_feed_names_acts_that_are_about_to_start(visitor, edition, saturday, monkeypatch):
    act = publish(make_act(saturday, start=time(21, 30))).act
    publish(make_act(saturday, name="Later", start=time(23, 0), end=time(23, 45)))
    start = timezone.make_aware(timezone.datetime(2027, 5, 8, 21, 30))
    monkeypatch.setattr(timezone, "now", lambda: start - timedelta(minutes=10))
    data = json.loads(visitor.get("/api/meldingen.json").content)
    assert [a["id"] for a in data["soon"]] == [act.pk]
    assert set(data["soon"][0]) == {"id", "name", "stage", "start_label"}


# --- Versturen -----------------------------------------------------------------------


def test_a_message_goes_out_once_to_the_right_phones(vapid, woken, edition, saturday, visitor):
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "1", days=[])
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "2", days=[saturday.pk])
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "3", days=[saturday.pk + 1])
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "dood", days=[])
    message = VisitorMessage.objects.create(edition=edition, title="Last call", body="Bar sluit", day=saturday, send_at=timezone.now())
    result = push.tick()
    assert result["messages"] == [message.pk]
    assert sorted(woken) == [FCM + "1", FCM + "2", FCM + "dood"]
    message.refresh_from_db()
    assert message.sent_at and message.recipients == 2
    assert not VisitorPush.objects.filter(endpoint=FCM + "dood").exists()
    woken.clear()
    assert push.tick()["messages"] == [] and woken == []


def test_nothing_goes_out_while_the_app_is_closed(vapid, woken, edition, visitor):
    VisitorPush.objects.create(edition=edition, endpoint=FCM)
    VisitorMessage.objects.create(edition=edition, title="Wacht", body="x", send_at=timezone.now())
    PublicApp.objects.update(is_open=False)
    assert push.tick()["messages"] == [] and woken == []
    assert VisitorMessage.objects.get().sent_at is None


def test_a_cancelled_or_future_message_stays(vapid, woken, edition, visitor):
    VisitorPush.objects.create(edition=edition, endpoint=FCM)
    VisitorMessage.objects.create(edition=edition, title="Later", body="x", send_at=timezone.now() + timedelta(hours=1))
    VisitorMessage.objects.create(edition=edition, title="Weg", body="x", send_at=timezone.now(), cancelled_at=timezone.now())
    assert push.tick()["messages"] == [] and woken == []


def test_a_favourite_gets_one_reminder_ten_minutes_before(vapid, woken, edition, saturday, visitor):
    act = publish(make_act(saturday, start=time(21, 30))).act
    other = publish(make_act(saturday, name="Ander", start=time(23, 0), end=time(23, 45))).act
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "fan", acts=[act.pk])
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "ander", acts=[other.pk])
    start = timezone.make_aware(timezone.datetime(2027, 5, 8, 21, 30))
    assert push.tick(now=start - timedelta(minutes=30))["reminders"] == []
    assert push.tick(now=start - timedelta(minutes=10))["reminders"] == ["De Dijk"]
    assert woken == [FCM + "fan"]
    assert push.tick(now=start - timedelta(minutes=9))["reminders"] == []
    assert ActReminder.objects.get(act=act).recipients == 1


def test_without_a_key_nothing_is_sent(settings, woken, edition, visitor):
    settings.VAPID_PRIVATE_KEY = ""
    settings.VAPID_PRIVATE_KEY_FILE = "/bestaat/niet"
    VisitorMessage.objects.create(edition=edition, title="x", body="x", send_at=timezone.now())
    assert push.tick() == {"available": False}


# --- Beheer ----------------------------------------------------------------------------


def test_the_organisation_writes_and_cancels_messages(client, organiser, edition, saturday, vapid):
    page = client.get(reverse("bezoekers_messages")).content.decode()
    assert "Telefoons met meldingen aan" in page
    response = client.post(
        reverse("bezoekers_messages"),
        {"bericht-title": "Regen", "bericht-body": "Neem een jas mee", "bericht-day": saturday.pk, "bericht-send_at": "2099-05-08T15:00"},
    )
    assert response.status_code == 302
    message = VisitorMessage.objects.get()
    assert message.day == saturday and message.sent_at is None
    assert AuditEvent.objects.filter(action="bezoekers.message_created").exists()
    client.post(reverse("bezoekers_message_cancel", args=[message.pk]))
    message.refresh_from_db()
    assert message.cancelled_at
    assert AuditEvent.objects.filter(action="bezoekers.message_cancelled").exists()


def test_a_message_in_the_past_is_refused(client, organiser, edition, vapid):
    client.post(reverse("bezoekers_messages"), {"bericht-title": "x", "bericht-body": "y", "bericht-send_at": "2020-01-01T10:00"})
    assert not VisitorMessage.objects.exists()


def test_the_app_page_carries_the_push_key_only_when_there_is_one(visitor, settings, edition):
    settings.VAPID_PRIVATE_KEY = ""
    settings.VAPID_PRIVATE_KEY_FILE = "/bestaat/niet"
    assert "data-push-key" not in visitor.get("/").content.decode()
    settings.VAPID_PRIVATE_KEY = generate_private_key_pem()
    settings.VAPID_CONTACT = "https://crew.koz.test"
    body = visitor.get("/").content.decode()
    assert "data-push-key" in body and "push.js" in body
    assert VISITOR_HOST  # de fixture zet het bezoekersadres
