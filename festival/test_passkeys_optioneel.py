"""Passkeys optioneel (29 november 2026).

Vrijwilligers worden uitgenodigd en klokken zonder passkey; een beheerder
nodigt uit zonder passkey. Wie wel een passkey heeft, bevestigt er nog steeds
het beleid en zijn toestellen mee.
"""

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from festival.conftest import make_user
from uren.models import AuditEvent, Invitation, PlatformSettings
from uren.security import passkey_required
from uren.tests.factories import passkey

pytestmark = pytest.mark.django_db
OPTIONAL = PlatformSettings.PasskeyPolicy.OPTIONAL


def set_policy(value):
    platform, _ = PlatformSettings.objects.get_or_create(pk=1)
    platform.passkey_policy = value
    platform.save(update_fields=("passkey_policy",))
    return platform


def test_optional_asks_nobody_for_a_passkey_for_normal_work():
    set_policy(OPTIONAL)
    volunteer = make_user("vrijwilliger")
    boss = make_user("baas", is_admin=True, is_controller=True)
    for account in (volunteer, boss):
        for purpose in ("clock:abc", "manual_clock:in", "manual:new", "privileged", "account_email", None):
            assert not passkey_required(account, purpose=purpose), (account, purpose)


def test_optional_still_protects_the_policy_for_whoever_has_a_passkey():
    set_policy(OPTIONAL)
    without = make_user("zonder", is_admin=True)
    with_key = make_user("met", is_admin=True)
    passkey(with_key)
    for purpose in ("security_policy", "passkey_management"):
        assert not passkey_required(without, purpose=purpose)
        assert passkey_required(with_key, purpose=purpose)


def test_required_stays_required():
    set_policy(PlatformSettings.PasskeyPolicy.REQUIRED)
    assert passkey_required(make_user("vrijwilliger"), purpose="clock:abc")


def test_an_admin_invites_crew_without_a_passkey(client):
    set_policy(OPTIONAL)
    boss = make_user("baas", is_admin=True)
    client.force_login(boss)
    response = client.post(reverse("invitation_create"), {"invite_type": "single", "volunteer": "on"})
    assert response.status_code == 200
    invitation = Invitation.objects.get()
    assert invitation.roles == ["volunteer"] and invitation.created_by == boss


def test_the_passkey_endpoint_tells_the_browser_it_is_not_needed(client):
    set_policy(OPTIONAL)
    client.force_login(make_user("vrijwilliger"))
    response = client.post(
        reverse("passkey_authentication_options"),
        data='{"purpose": "clock:abc"}',
        content_type="application/json",
    )
    assert response.json() == {"ok": True, "passkey_required": False}


def test_welcome_offers_linking_a_phone_as_a_choice_when_optional(client):
    """Nieuwe vrijwilligers zien de stap wel, maar als keuze: het mag, het
    hoeft niet, en dan log je makkelijker in."""
    set_policy(OPTIONAL)
    client.force_login(make_user("nieuw"))
    body = client.get(reverse("welcome") + "?stap=passkey").content.decode()
    assert "Koppel je telefoon" in body and "hoeft niet" in body and "Overslaan" in body
    set_policy(PlatformSettings.PasskeyPolicy.REQUIRED)
    body = client.get(reverse("welcome") + "?stap=passkey").content.decode()
    assert "Koppel je telefoon" in body and "hoeft niet" not in body


def test_the_start_command_switches_once_and_leaves_a_choice_alone():
    PlatformSettings.objects.filter(pk=1).delete()
    call_command("koz_passkeybeleid")
    platform = PlatformSettings.objects.get(pk=1)
    assert platform.passkey_policy == OPTIONAL and platform.passkey_policy_reason
    event = AuditEvent.objects.filter(action="security.passkey_policy_updated").latest("sequence")
    assert event.details["new_policy"] == OPTIONAL and event.actor is None

    # Iemand zet het in het beheer terug op verplicht: dat blijft staan.
    platform.passkey_policy = PlatformSettings.PasskeyPolicy.REQUIRED
    platform.passkey_policy_updated_at = timezone.now()
    platform.save()
    count = AuditEvent.objects.count()
    call_command("koz_passkeybeleid")
    platform.refresh_from_db()
    assert platform.passkey_policy == PlatformSettings.PasskeyPolicy.REQUIRED
    assert AuditEvent.objects.count() == count


def test_the_admin_can_choose_optional_in_the_settings(client):
    boss = make_user("baas", is_admin=True)
    client.force_login(boss)
    set_policy(PlatformSettings.PasskeyPolicy.OPTIONAL)
    response = client.post(
        reverse("passkey_policy_settings"),
        {"passkey_policy": "optional", "passkey_policy_reason": "Wachtwoord is genoeg voor KOZ"},
    )
    assert response.status_code == 302
    assert PlatformSettings.objects.get(pk=1).passkey_policy == OPTIONAL


# --- Inloggen met de telefoon ------------------------------------------------------

import base64  # noqa: E402
import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def assertion(key, user_handle=None):
    response = {"clientDataJSON": "x", "authenticatorData": "x", "signature": "x"}
    if user_handle is not None:
        response["userHandle"] = b64(user_handle)
    return {"id": b64(bytes(key.credential_id)), "rawId": b64(bytes(key.credential_id)), "type": "public-key", "response": response}


@pytest.fixture
def verified(monkeypatch):
    """De cryptografische controle zelf is van py_webauthn; hier gaat het om
    wat de app eromheen beslist."""
    from uren import webauthn

    monkeypatch.setattr(webauthn, "verify_authentication_response", lambda **kwargs: SimpleNamespace(new_sign_count=7))


def start(client):
    response = client.post(reverse("passkey_login_options"), "{}", content_type="application/json")
    assert response.status_code == 200
    return json.loads(response.content)


def finish(client, credential, next_url=""):
    return client.post(
        reverse("passkey_login_complete"),
        json.dumps({"credential": credential, "next": next_url}),
        content_type="application/json",
    )


def test_the_login_page_offers_a_phone(client):
    body = client.get(reverse("login")).content.decode()
    assert "data-passkey-login" in body and "Inloggen met je telefoon" in body


def test_logging_in_with_a_passkey(client, verified):
    user = make_user("vrijwilliger")
    key = passkey(user)
    options = start(client)
    assert options["challenge"] and not options.get("allowCredentials")
    response = finish(client, assertion(key, str(user.pk).encode()), "/organisatie/")
    assert response.status_code == 200 and response.json() == {"ok": True, "redirect": "/organisatie/"}
    assert int(client.session["_auth_user_id"]) == user.pk
    key.refresh_from_db()
    assert key.sign_count == 7 and key.last_used_at
    assert AuditEvent.objects.filter(action="account.passkey_login", actor=user).exists()


def test_a_challenge_works_once(client, verified):
    user = make_user("vrijwilliger")
    key = passkey(user)
    start(client)
    assert finish(client, assertion(key)).status_code == 200
    client.logout()
    assert finish(client, assertion(key)).status_code == 403


def test_refusals_look_the_same_and_log_nobody_in(client, verified):
    user = make_user("vrijwilliger")
    key = passkey(user)
    other = passkey(make_user("ander"))
    blocked = make_user("geblokkeerd", status="blocked")
    blocked_key = passkey(blocked)
    revoked = make_user("ingetrokken")
    revoked_key = passkey(revoked)
    revoked_key.revoked_at = timezone.now()
    revoked_key.save()
    unknown = {**assertion(key), "rawId": b64(b"bestaat-niet")}
    messages = set()
    for credential in (
        unknown,
        assertion(blocked_key),
        assertion(revoked_key),
        assertion(other, str(user.pk).encode()),  # passkey van de een, account van de ander
    ):
        start(client)
        response = finish(client, credential)
        assert response.status_code == 403, credential
        messages.add(response.json()["error"])
    assert len(messages) == 1
    assert "_auth_user_id" not in client.session
    # Zonder uitdaging ook niet.
    assert finish(client, assertion(key)).status_code == 403


def test_a_failed_signature_is_refused(client, monkeypatch):
    from uren import webauthn

    def broken(**kwargs):
        raise ValueError("handtekening klopt niet")

    monkeypatch.setattr(webauthn, "verify_authentication_response", broken)
    key = passkey(make_user("vrijwilliger"))
    start(client)
    assert finish(client, assertion(key)).status_code == 403
    assert "_auth_user_id" not in client.session


def test_the_redirect_stays_on_this_site(client, verified):
    key = passkey(make_user("vrijwilliger"))
    start(client)
    response = finish(client, assertion(key), "https://evil.example/")
    assert response.json()["redirect"] == reverse("start")


def test_garbage_is_a_plain_400(client):
    start(client)
    response = client.post(reverse("passkey_login_complete"), "geen json", content_type="application/json")
    assert response.status_code == 400
