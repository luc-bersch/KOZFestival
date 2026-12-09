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
from uren.models import AuditEvent, Invitation, PlatformSettings, User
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
    """Van verplicht naar optioneel vraagt een vers bevestigde passkey."""
    from uren.tests.factories import mark_recent

    boss = make_user("baas", is_admin=True)
    client.force_login(boss)
    set_policy(PlatformSettings.PasskeyPolicy.REQUIRED)
    data = {"passkey_policy": "optional", "passkey_policy_reason": "Wachtwoord is genoeg voor KOZ"}
    assert client.post(reverse("passkey_policy_settings"), data).status_code == 403
    mark_recent(client, passkey(boss), purpose="security_policy")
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

    from django.conf import settings

    def check(**kwargs):
        # De app geeft de juiste uitdaging, het juiste adres en de sleutel van
        # precies deze passkey mee.
        assert kwargs["expected_rp_id"] == settings.PASSKEY_RP_ID
        assert kwargs["expected_origin"] == settings.PASSKEY_ORIGINS
        assert kwargs["require_user_verification"] is True
        assert kwargs["expected_challenge"] == bytes.fromhex(check.challenge)
        assert kwargs["credential_public_key"] == b"test-public-key"
        return SimpleNamespace(new_sign_count=7)

    check.challenge = None
    monkeypatch.setattr(webauthn, "verify_authentication_response", check)
    return check


def start(client, verified=None):
    response = client.post(reverse("passkey_login_options"), "{}", content_type="application/json")
    assert response.status_code == 200
    options = json.loads(response.content)
    if verified is not None:
        verified.challenge = client.session["webauthn_login_challenge"]
    return options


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
    options = start(client, verified)
    assert options["challenge"] and not options.get("allowCredentials")
    response = finish(client, assertion(key, str(user.pk).encode()), "/organisatie/")
    assert response.status_code == 200 and response.json() == {"ok": True, "redirect": "/organisatie/"}
    assert int(client.session["_auth_user_id"]) == user.pk
    key.refresh_from_db()
    assert key.sign_count == 7 and key.last_used_at
    assert AuditEvent.objects.filter(action="account.passkey_login", actor=user).exists()


def test_a_challenge_works_once(client, verified):
    """Ook een mislukte poging verbruikt de uitdaging: daarna eerst opnieuw
    beginnen."""
    user = make_user("vrijwilliger")
    key = passkey(user)
    start(client, verified)
    assert finish(client, {**assertion(key), "rawId": b64(b"onbekend")}).status_code == 403
    assert finish(client, assertion(key)).status_code == 403
    assert "_auth_user_id" not in client.session
    start(client, verified)
    assert finish(client, assertion(key)).status_code == 200


def test_refusals_look_the_same_and_log_nobody_in(client, verified):
    user = make_user("vrijwilliger")
    key = passkey(user)
    other = passkey(make_user("ander"))
    blocked = make_user("geblokkeerd", status="blocked")
    blocked_key = passkey(blocked)
    badge = make_user("pasjeshouder")
    badge_key = passkey(badge)
    User.objects.filter(pk=badge.pk).update(badge_only=True)  # zonder save: de passkey blijft staan
    inactive = make_user("inactief")
    inactive_key = passkey(inactive)
    User.objects.filter(pk=inactive.pk).update(is_active=False)
    broken = {**assertion(key), "response": "geen object"}
    revoked = make_user("ingetrokken")
    revoked_key = passkey(revoked)
    revoked_key.revoked_at = timezone.now()
    revoked_key.save()
    unknown = {**assertion(key), "rawId": b64(b"bestaat-niet")}
    messages = set()
    for credential in (
        unknown,
        assertion(blocked_key),
        assertion(badge_key),
        assertion(inactive_key),
        broken,
        assertion(revoked_key),
        assertion(other, str(user.pk).encode()),  # passkey van de een, account van de ander
    ):
        start(client, verified)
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
    start(client, verified)
    response = finish(client, assertion(key), "https://evil.example/")
    assert response.json()["redirect"] == reverse("start")


def test_garbage_is_a_plain_400(client):
    start(client)
    response = client.post(reverse("passkey_login_complete"), "geen json", content_type="application/json")
    assert response.status_code == 400



# --- Na de review: een passkey is een sleutel; die vervalt met het wachtwoord ---------


def test_a_new_password_revokes_every_passkey():
    """Wie met een gestolen wachtwoord een telefoon koppelde, is eruit zodra
    de eigenaar zijn wachtwoord herstelt."""
    user = make_user("vrijwilliger")
    keys = [passkey(user), passkey(make_user("ander"))]
    user.set_password("een-heel-nieuw-wachtwoord")
    user.save()
    keys[0].refresh_from_db()
    keys[1].refresh_from_db()
    assert keys[0].revoked_at and not keys[1].revoked_at
    event = AuditEvent.objects.get(action="passkey.revoked_with_password")
    assert event.details == {"passkeys": 1, "reason": "password"}


def test_both_password_resets_revoke_passkeys():
    """De reset per mail en die van een beheerder gebruiken allebei Django's
    SetPasswordForm."""
    from django.contrib.auth.forms import SetPasswordForm

    user = make_user("vrijwilliger")
    key = passkey(user)
    new = "een-heel-nieuw-wachtwoord-2026"
    form = SetPasswordForm(user, {"new_password1": new, "new_password2": new})
    assert form.is_valid(), form.errors
    form.save()
    key.refresh_from_db()
    assert key.revoked_at is not None


def test_rehashing_at_login_keeps_passkeys():
    """Django herberekent soms de hash bij het inloggen; dat is geen nieuw
    wachtwoord en mag passkeys niet laten vervallen."""
    user = make_user("vrijwilliger")
    key = passkey(user)
    User.objects.filter(pk=user.pk).update(password="pbkdf2_sha256$1000$zout$" + "a" * 44)
    user.refresh_from_db()
    user.password = user.password + "x"  # zoals de setter zonder set_password
    user.save(update_fields=["password"])
    key.refresh_from_db()
    assert key.revoked_at is None


def test_becoming_a_badge_holder_revokes_passkeys():
    user = make_user("vrijwilliger")
    key = passkey(user)
    user.badge_only = True
    user.save()
    key.refresh_from_db()
    assert key.revoked_at is not None


def test_whoever_has_a_passkey_still_protects_money_and_identity():
    set_policy(OPTIONAL)
    volunteer = make_user("vrijwilliger")
    boss = make_user("baas", is_admin=True)
    for account in (volunteer, boss):
        for purpose in ("payout_account", "account_email", "privileged", "clock:abc"):
            assert not passkey_required(account, purpose=purpose), (account, purpose)
    passkey(volunteer)
    passkey(boss)
    assert passkey_required(volunteer, purpose="payout_account")
    assert passkey_required(volunteer, purpose="account_email")
    assert not passkey_required(volunteer, purpose="clock:abc")
    assert not passkey_required(volunteer, purpose="privileged")
    assert passkey_required(boss, purpose="privileged") and passkey_required(boss, purpose=None)
    assert not passkey_required(boss, purpose="manual_clock:in")


def test_pairing_a_second_phone_needs_a_first(client):
    set_policy(OPTIONAL)
    client.force_login(make_user("vrijwilliger"))
    assert client.post(reverse("passkey_pairing_create")).status_code == 403


def test_the_owner_hears_about_a_new_phone():
    from uren.models import Notification
    from uren.webauthn import _tell_owner

    user = make_user("vrijwilliger")
    _tell_owner(passkey(user))
    note = Notification.objects.get(user=user)
    assert note.kind == "passkey_added" and "Wijzig je wachtwoord" in note.body


def test_a_new_address_revokes_the_old_passkeys(settings):
    PlatformSettings.objects.filter(pk=1).delete()
    key = passkey(make_user("vrijwilliger"))
    settings.PASSKEY_RP_ID = "kozfestival-production.up.railway.app"
    call_command("koz_passkeybeleid")
    key.refresh_from_db()
    assert key.revoked_at is None  # de eerste keer: alleen onthouden
    assert PlatformSettings.objects.get(pk=1).passkey_rp_id == settings.PASSKEY_RP_ID
    call_command("koz_passkeybeleid")
    key.refresh_from_db()
    assert key.revoked_at is None  # hetzelfde adres: niets
    settings.PASSKEY_RP_ID = "crew.koz-festival.nl"
    call_command("koz_passkeybeleid")
    key.refresh_from_db()
    assert key.revoked_at is not None
    event = AuditEvent.objects.get(action="passkey.revoked_new_address")
    assert event.details == {"old": "kozfestival-production.up.railway.app", "new": "crew.koz-festival.nl", "passkeys": 1}


@pytest.mark.parametrize("address, crew_host", [
    ("localhost", ""),                                   # de variabele ontbreekt
    ("", ""),
    ("crew.koz-festival.n", "crew.koz-festival.nl"),     # vertypt
    ("backstage.koz-festival.nl", "crew.koz-festival.nl"),
])
def test_a_missing_or_mistyped_address_revokes_nothing(settings, address, crew_host):
    """Intrekken kan niet terug, en zonder passkey vraagt een beheeractie bij
    optioneel beleid geen bevestiging meer. Een vergissing in de variabele mag
    dat dus niet veroorzaken."""
    PlatformSettings.objects.filter(pk=1).delete()
    key = passkey(make_user("vrijwilliger"))
    settings.CREW_HOST = "crew.koz-festival.nl"
    settings.PASSKEY_RP_ID = "crew.koz-festival.nl"
    call_command("koz_passkeybeleid")
    settings.CREW_HOST = crew_host
    settings.PASSKEY_RP_ID = address
    call_command("koz_passkeybeleid")
    key.refresh_from_db()
    assert key.revoked_at is None
    assert PlatformSettings.objects.get(pk=1).passkey_rp_id == "crew.koz-festival.nl"
    assert not AuditEvent.objects.filter(action="passkey.revoked_new_address").exists()
    # Staat de variabele weer goed, dan is er niets aan de hand.
    settings.CREW_HOST = "crew.koz-festival.nl"
    settings.PASSKEY_RP_ID = "crew.koz-festival.nl"
    call_command("koz_passkeybeleid")
    key.refresh_from_db()
    assert key.revoked_at is None


def test_the_shared_domain_is_a_real_move(settings):
    """Beheer staat op Backstage: de passkeys gaan van crew.koz-festival.nl
    naar het gedeelde domein. De oude werken daar niet en worden ingetrokken."""
    PlatformSettings.objects.filter(pk=1).delete()
    key = passkey(make_user("vrijwilliger"))
    settings.CREW_HOST = "crew.koz-festival.nl"
    settings.BACKSTAGE_HOST = "backstage.koz-festival.nl"
    settings.PASSKEY_RP_ID = "crew.koz-festival.nl"
    call_command("koz_passkeybeleid")
    settings.PASSKEY_RP_ID = "koz-festival.nl"
    call_command("koz_passkeybeleid")
    key.refresh_from_db()
    assert key.revoked_at is not None
    assert PlatformSettings.objects.get(pk=1).passkey_rp_id == "koz-festival.nl"


@pytest.mark.parametrize("address, expected", [
    ("koz-festival.nl", True),
    ("crew.koz-festival.nl", False),      # werkt niet op Backstage
    ("backstage.koz-festival.nl", False),
    ("festival.nl", False),               # geen domein van ons ("koz-festival.nl" eindigt niet op ".festival.nl")
    ("evil-koz-festival.nl", False),
])
def test_which_address_covers_both(settings, address, expected):
    from festival.backstage import covers

    settings.CREW_HOST = "crew.koz-festival.nl"
    settings.BACKSTAGE_HOST = "backstage.koz-festival.nl"
    assert covers(address) is expected


def test_without_backstage_only_the_crew_address_covers(settings):
    from festival.backstage import covers, passkey_domain

    settings.CREW_HOST = "crew.koz-festival.nl"
    settings.BACKSTAGE_HOST = ""
    assert covers("crew.koz-festival.nl") and covers("koz-festival.nl")
    assert passkey_domain() == "crew.koz-festival.nl"
    settings.CREW_HOST = ""
    assert not covers("koz-festival.nl")
    settings.CREW_HOST, settings.BACKSTAGE_HOST = "crew.koz-festival.nl", "backstage.koz-festival.nl"
    assert passkey_domain() == "koz-festival.nl"


def test_after_a_move_everyone_links_again_without_help(client, settings):
    """Na de overstap naar een ander adres zijn de oude passkeys ingetrokken.
    Wie er een had, kan zelf een nieuw toestel koppelen: geen herstel nodig."""
    from uren import webauthn

    PlatformSettings.objects.filter(pk=1).delete()
    user = make_user("vrijwilliger")
    passkey(user)
    settings.CREW_HOST = "crew.koz-festival.nl"
    settings.BACKSTAGE_HOST = "backstage.koz-festival.nl"
    settings.PASSKEY_RP_ID = "crew.koz-festival.nl"
    call_command("koz_passkeybeleid")
    assert webauthn.counted_passkeys(user).exists()
    settings.PASSKEY_RP_ID = "koz-festival.nl"
    call_command("koz_passkeybeleid")
    assert not webauthn.counted_passkeys(user).exists()
    client.force_login(user)
    response = client.post("/api/passkeys/registratie/start/")
    assert response.status_code == 200, response.content
    page = client.get("/passkeys/").content.decode()
    assert "Vraag eerst hulp" not in page
