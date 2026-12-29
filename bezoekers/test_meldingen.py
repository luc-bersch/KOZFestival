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

    def fake(subscription, timeout=2, message=None):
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
    assert set(data["messages"][0]) == {"id", "title", "body", "day", "feedback", "survey"}
    assert data["messages"][0]["feedback"] is None
    assert "no-store" in response["Cache-Control"] and not response.cookies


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


def test_a_favourite_gets_one_reminder_a_quarter_before(vapid, woken, edition, saturday, visitor):
    act = publish(make_act(saturday, start=time(21, 30))).act
    other = publish(make_act(saturday, name="Ander", start=time(23, 0), end=time(23, 45))).act
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "fan", acts=[act.pk])
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "ander", acts=[other.pk])
    start = timezone.make_aware(timezone.datetime(2027, 5, 8, 21, 30))
    assert push.tick(now=start - timedelta(minutes=30))["reminders"] == []
    assert push.tick(now=start - push.REMIND_BEFORE)["reminders"] == ["De Dijk"]
    assert woken == [FCM + "fan"]
    assert push.tick(now=start - push.REMIND_BEFORE + timedelta(minutes=1))["reminders"] == []
    assert ActReminder.objects.get(act=act).recipients == 1


def test_without_a_key_nothing_is_sent(settings, woken, edition, visitor):
    settings.VAPID_PRIVATE_KEY = ""
    settings.VAPID_PRIVATE_KEY_FILE = "/bestaat/niet"
    VisitorMessage.objects.create(edition=edition, title="x", body="x", send_at=timezone.now())
    assert push.tick() == {"available": False, "feedback_removed": 0}


# --- Beheer ----------------------------------------------------------------------------


def test_the_organisation_writes_and_cancels_messages(client, organiser, edition, saturday, vapid, koz_policy):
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


# --- Na de security-review van 30 november 2026 ---------------------------------


def test_new_phones_have_a_ceiling_existing_ones_can_always_update(visitor, vapid, edition, monkeypatch, settings):
    """Verzonnen pushadressen van Apple komen door de controle; zonder plafond
    vult een script de tabel en duurt elke verzendronde eindeloos."""
    settings.RATE_LIMIT_VISITOR_PUSH_NEW_TOTAL = 2
    assert subscribe(visitor, {"endpoint": APPLE + "a"}).status_code == 204
    assert subscribe(visitor, {"endpoint": APPLE + "b"}).status_code == 204
    refused = subscribe(visitor, {"endpoint": APPLE + "c"})
    assert refused.status_code == 429 and refused["Retry-After"]
    assert subscribe(visitor, {"endpoint": APPLE + "a", "days": []}).status_code == 204
    assert VisitorPush.objects.count() == 2
    settings.RATE_LIMIT_VISITOR_PUSH_NEW_TOTAL = 100
    monkeypatch.setattr(push, "MAX_SUBSCRIPTIONS", 2)
    assert subscribe(visitor, {"endpoint": APPLE + "d"}).status_code == 429


def test_one_address_cannot_fill_the_hour_for_everyone(visitor, vapid, edition, settings):
    """Review 1 december 2026: met alleen een plafond voor iedereen samen kon één
    adres dat plafond elk uur vullen; dan kwam geen echte bezoeker er meer bij."""
    settings.RATE_LIMIT_VISITOR_PUSH_NEW = 2
    assert subscribe(visitor, {"endpoint": APPLE + "a"}).status_code == 204
    assert subscribe(visitor, {"endpoint": APPLE + "b"}).status_code == 204
    assert subscribe(visitor, {"endpoint": APPLE + "c"}).status_code == 429
    other = subscribe(visitor, {"endpoint": APPLE + "d"}, REMOTE_ADDR="198.51.100.9")
    assert other.status_code == 204


def test_an_active_phone_is_not_tidied_away(visitor, vapid, edition):
    """update() zet auto_now niet; zonder eigen seen_at verdween elk abonnement
    120 dagen na aanmelden, ook als de telefoon gisteren nog bijwerkte."""
    subscribe(visitor, {"endpoint": FCM})
    VisitorPush.objects.update(seen_at=timezone.now() - timedelta(days=200))
    subscribe(visitor, {"endpoint": FCM, "days": []})
    assert push.tidy() == 0 and VisitorPush.objects.exists()
    VisitorPush.objects.update(seen_at=timezone.now() - timedelta(days=200))
    assert push.tidy() == 1


def test_one_ipv6_connection_counts_as_one_address(rf):
    from bezoekers.views_public import visitor_identity

    def identity(address):
        request = rf.get("/", REMOTE_ADDR=address)
        return visitor_identity(request)

    # Een aansluiting heeft een heel /64-blok; per adres tellen is geen limiet.
    assert identity("2a02:a45:1:2::1") == identity("2a02:a45:1:2:ffff:1:2:3")
    assert identity("2a02:a45:1:2::1") != identity("2a02:a45:1:3::1")
    assert identity("192.0.2.7") == "ip:192.0.2.7"
    assert identity("::ffff:192.0.2.7") == "ip:192.0.2.7"


def test_deeply_nested_json_is_a_bad_request_not_a_crash(visitor, vapid, edition):
    deep = "[" * 1000 + "]" * 1000
    assert subscribe(visitor, deep).status_code == 400
    shallower = "[" * 450 + "]" * 450  # past onder de 1 KB van afmelden
    assert visitor.post("/api/push/stop", shallower, content_type="application/json").status_code == 400
    assert visitor.count("[" * 500 + "]" * 500).status_code == 400


def test_a_new_message_is_in_the_feed_when_the_phones_wake(vapid, edition, visitor, monkeypatch):
    """De feed wordt even onthouden; een net verstuurd bericht moet er toch in
    staan als de telefoons wakker worden."""
    VisitorPush.objects.create(edition=edition, endpoint=FCM)
    assert json.loads(visitor.get("/api/meldingen.json").content)["messages"] == []
    VisitorMessage.objects.create(edition=edition, title="Onweer", body="Schuilen", send_at=timezone.now())
    seen = []
    # In plaats van de telefoons: op het moment van wekken de feed ophalen.
    monkeypatch.setattr(
        push, "wake", lambda subscriptions, message=None: seen.append(json.loads(visitor.get("/api/meldingen.json").content)) or 1
    )
    push.tick()
    assert [m["title"] for m in seen[0]["messages"]] == ["Onweer"]


def test_reminders_go_before_messages(vapid, edition, saturday, visitor, monkeypatch):
    order = []
    monkeypatch.setattr(push, "due_reminders", lambda edition, now=None: order.append("herinneringen") or [])
    monkeypatch.setattr(push, "due_messages", lambda edition, now=None: order.append("berichten") or [])
    push.tick()
    assert order == ["herinneringen", "berichten"]


# --- Na de review van 1 december 2026 ----------------------------------------------


def test_the_feed_is_never_kept_anywhere(vapid, edition, visitor):
    """Versturen gebeurt in een ander proces dan de webserver: een onthouden feed
    (per proces of in een cache onderweg) mist dan het nieuwe bericht."""
    first = visitor.get("/api/meldingen.json")
    assert "no-store" in first["Cache-Control"]
    VisitorMessage.objects.create(edition=edition, title="Onweer", body="x", send_at=timezone.now(), sent_at=timezone.now())
    assert [m["title"] for m in json.loads(visitor.get("/api/meldingen.json").content)["messages"]] == ["Onweer"]


def test_a_message_that_is_far_too_late_does_not_go_out(vapid, woken, edition, visitor):
    VisitorPush.objects.create(edition=edition, endpoint=FCM)
    old = VisitorMessage.objects.create(edition=edition, title="Gisteren", body="x", send_at=timezone.now() - timedelta(hours=2))
    fresh = VisitorMessage.objects.create(edition=edition, title="Nu", body="x", send_at=timezone.now() - timedelta(minutes=5))
    assert push.tick()["messages"] == [fresh.pk]
    old.refresh_from_db()
    assert old.sent_at is None and old.cancelled_at


def test_messages_of_another_edition_stay(vapid, woken, edition, visitor):
    from festival.models import Edition

    other = Edition.objects.create(name="KOZ 2020")
    VisitorMessage.objects.create(edition=other, title="Oud", body="x", send_at=timezone.now())
    assert push.tick()["messages"] == [] and woken == []


def test_a_moved_act_gets_one_new_reminder(vapid, woken, edition, saturday, visitor):
    listing = publish(make_act(saturday, start=time(21, 30)))
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "fan", acts=[listing.act.pk])
    start = timezone.make_aware(timezone.datetime(2027, 5, 8, 21, 30))
    assert push.tick(now=start - push.REMIND_BEFORE)["reminders"] == ["De Dijk"]
    # Uitgesteld naar 22:15: voor de nieuwe tijd nog één herinnering.
    listing.act.start_time = time(22, 15)
    listing.act.save()
    from bezoekers import content

    content.changed()
    later = start + timedelta(minutes=45)
    assert push.tick(now=later - push.REMIND_BEFORE)["reminders"] == ["De Dijk"]
    assert push.tick(now=later - push.REMIND_BEFORE + timedelta(minutes=1))["reminders"] == []
    assert woken == [FCM + "fan", FCM + "fan"]


def test_a_message_that_just_went_out_cannot_be_cancelled(client, organiser, edition, vapid):
    message = VisitorMessage.objects.create(edition=edition, title="Weg", body="x", send_at=timezone.now())
    url = reverse("bezoekers_message_cancel", args=[message.pk])
    # De verzender is net klaar terwijl het beheer de pagina nog open heeft.
    VisitorMessage.objects.filter(pk=message.pk).update(sent_at=timezone.now())
    assert client.post(url).status_code == 404
    message.refresh_from_db()
    assert message.cancelled_at is None


def test_with_a_phone_linked_reaching_all_visitors_needs_it(client, organiser, edition, saturday, vapid):
    """M3 (december 2026): een gestolen wachtwoord alleen stuurt geen valse
    melding naar alle bezoekers, als de afzender een toestel heeft gekoppeld."""
    from uren.models import PlatformSettings
    from uren.tests.factories import mark_recent, passkey

    PlatformSettings.objects.update_or_create(pk=1, defaults={"passkey_policy": PlatformSettings.PasskeyPolicy.OPTIONAL})
    key = passkey(organiser)
    message = {"bericht-title": "Ontruiming", "bericht-body": "Nep", "bericht-day": saturday.pk, "bericht-send_at": ""}
    page = client.get(reverse("bezoekers_messages")).content.decode()
    assert 'data-passkey-purpose="visitor_broadcast"' in page
    # Zonder bevestiging: een gewone melding, het getypte bericht blijft staan.
    refused = client.post(reverse("bezoekers_messages"), message)
    assert refused.status_code == 200 and "schermvergrendeling" in refused.content.decode()
    assert "Ontruiming" in refused.content.decode()
    client.post(reverse("bezoekers_alert"), {"alert_title": "Ontruiming", "alert_body": "Nep"})
    client.post(reverse("bezoekers_app_open"), {"open": "1"})
    assert not VisitorMessage.objects.exists()
    assert not PublicApp.objects.filter(alert_active=True).exists()
    assert not PublicApp.objects.filter(is_open=True).exists()

    mark_recent(client, key, purpose="visitor_broadcast")
    assert client.post(reverse("bezoekers_messages"), message).status_code == 302
    assert VisitorMessage.objects.count() == 1
    # De bevestiging geldt voor één keer.
    client.post(reverse("bezoekers_messages"), message)
    assert VisitorMessage.objects.count() == 1

    # Uitzetten moet in een noodgeval snel: zonder toestel.
    PublicApp.objects.filter(edition=edition).update(is_open=True, alert_active=True)
    client.post(reverse("bezoekers_app_open"), {"open": "0"})
    client.post(reverse("bezoekers_alert"), {"action": "uit"})
    assert PublicApp.objects.filter(edition=edition, is_open=False, alert_active=False).exists()


def test_the_question_names_how_many_phones(client, organiser, edition, vapid):
    html = client.get(reverse("bezoekers_messages")).content.decode()
    assert "klaarzetten voor maximaal 0 telefoons?" in html


def test_the_store_app_registers_with_a_firebase_token_and_gets_the_text(visitor, vapid, edition, monkeypatch):
    """De app uit de App Store of Play Store meldt zich aan met "fcm:<token>"
    en krijgt de tekst van een bericht mee (docs/APPS.md)."""
    token = "fcm:" + "t" * 150
    assert subscribe(visitor, {"endpoint": token, "days": [], "acts": []}).status_code == 204
    assert VisitorPush.objects.filter(endpoint=token).exists()

    sent = []
    monkeypatch.setattr(
        "uren.push_native.send",
        lambda endpoint, title, body, url="", timeout=3: sent.append((endpoint, title, body, url)) or (True, False),
    )
    VisitorMessage.objects.create(
        edition=edition, title="Regen", body="Neem een poncho mee", send_at=timezone.now() - timedelta(minutes=1)
    )
    push.due_messages(edition)
    assert sent == [(token, "Regen", "Neem een poncho mee", "#/nu")]
