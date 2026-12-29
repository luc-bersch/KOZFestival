"""Pushmeldingen naar de store-apps via Firebase (uren/push_native.py, docs/APPS.md).

Geen test bereikt Google: het versturen wordt hier nagebootst.
"""

import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import override_settings
from django.urls import reverse

from uren import push, push_native
from uren.models import Notification, PushDelivery, PushSubscription
from uren.push_transport import validate_endpoint

pytestmark = pytest.mark.django_db

TOKEN = "dQw4w9WgXcQ:APA91b" + "x" * 140


def account():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return json.dumps({"project_id": "koz-test", "client_email": "push@koz-test.iam.gserviceaccount.com", "private_key": pem})


@pytest.fixture
def fake_google(monkeypatch, settings):
    """Neemt de rol van Google over; onthoudt wat er verstuurd zou worden."""
    settings.FCM_SERVICE_ACCOUNT = account()
    sent = []
    push_native._cached.update(token="", expires=0)

    def post(url, data, headers, timeout):
        if url == push_native.OAUTH_URL:
            assert b"assertion=" in data
            return 200, json.dumps({"access_token": "ya29.test", "expires_in": 3600}).encode()
        assert url == "https://fcm.googleapis.com/v1/projects/koz-test/messages:send"
        assert headers["Authorization"] == "Bearer ya29.test"
        body = json.loads(data)
        sent.append(body["message"])
        if body["message"]["token"].startswith("weg"):
            return 404, b'{"error": {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}}'
        return 200, b'{"name": "projects/koz-test/messages/1"}'

    monkeypatch.setattr(push_native, "_post", post)
    return sent


def test_an_app_token_is_accepted_and_nothing_else():
    assert validate_endpoint(f"fcm:{TOKEN}") == ("fcm", TOKEN)
    for bad in ("fcm:", "fcm:kort", f"fcm:{TOKEN}<script>", "fcm:" + "a" * 401, "fcm:https://evil.example/x"):
        with pytest.raises(ValueError):
            validate_endpoint(bad)


def test_without_firebase_nothing_goes_to_the_apps(settings):
    settings.FCM_SERVICE_ACCOUNT = ""
    assert not push_native.available()
    assert push_native.send(f"fcm:{TOKEN}", "Titel", "Tekst") == (False, False)
    settings.FCM_SERVICE_ACCOUNT = "{geen json"
    assert not push_native.available()


def test_a_message_carries_the_text_and_the_address(fake_google):
    assert push_native.send(f"fcm:{TOKEN}", "Taak voor jou", "Hekken bestellen", "/organisatie/taken/1/") == (True, False)
    [message] = fake_google
    assert message["token"] == TOKEN
    assert message["notification"] == {"title": "Taak voor jou", "body": "Hekken bestellen"}
    assert message["data"] == {"url": "/organisatie/taken/1/"}
    assert message["android"]["notification"]["channel_id"] == "koz"
    # Een token dat niet meer bestaat: de aanmelding hoort weg.
    assert push_native.send("fcm:weg" + "x" * 30, "T", "B") == (False, True)


def test_the_crew_app_registers_and_gets_its_notification(client, fake_google):
    from uren.tests.factories import user

    person = user(username="vrijwilliger", is_volunteer=True)
    client.force_login(person)
    response = client.post(
        reverse("push_subscribe"), json.dumps({"endpoint": f"fcm:{TOKEN}"}), content_type="application/json"
    )
    assert response.status_code == 200
    subscription = PushSubscription.objects.get(user=person)
    assert subscription.endpoint == f"fcm:{TOKEN}"

    push.notify(person, kind="test", title="Nieuwe dienst", body="Zaterdag 14:00", url="/klokken/")
    assert PushDelivery.objects.filter(subscription=subscription).exists()
    assert push.deliver_pending() == 1
    assert fake_google[-1]["notification"] == {"title": "Nieuwe dienst", "body": "Zaterdag 14:00"}

    # Een verlopen token ruimt zichzelf op.
    gone = PushSubscription.objects.create(user=person, endpoint="fcm:weg" + "y" * 30)
    Notification.objects.update(read_at=None)
    push.wake(person)
    push.deliver_pending()
    assert not PushSubscription.objects.filter(pk=gone.pk).exists()


@override_settings(CREW_APP_ANDROID_FINGERPRINTS=["AB:CD"], CREW_APP_IOS_IDS=["ABCDE12345.nl.kozfestival.crew"])
def test_the_files_that_tie_the_app_to_the_site(client):
    links = client.get("/.well-known/assetlinks.json").json()
    crew = next(item for item in links if item["target"]["package_name"] == "nl.kozfestival.crew")
    assert "delegate_permission/common.get_login_creds" in crew["relation"]
    assert crew["target"]["sha256_cert_fingerprints"] == ["AB:CD"]
    apple = client.get("/.well-known/apple-app-site-association")
    assert apple["Content-Type"] == "application/json"
    assert apple.json() == {"webcredentials": {"apps": ["ABCDE12345.nl.kozfestival.crew"]}}


@override_settings(CREW_APP_ANDROID_FINGERPRINTS=[], ANDROID_APP_FINGERPRINTS=[], CREW_APP_IOS_IDS=[])
def test_without_apps_the_files_do_not_exist(client):
    assert client.get("/.well-known/assetlinks.json").status_code == 404
    assert client.get("/.well-known/apple-app-site-association").status_code == 404
