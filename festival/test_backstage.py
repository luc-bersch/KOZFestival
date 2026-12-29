"""Backstage: de organisatie op een eigen adres (festival/backstage.py).

Deze tests bewaken de scheiding tussen de twee adressen en de overstap ertussen.
Faalt er één, dan kan iemand op Backstage komen die daar niet hoort, of werkt
een kaartje vaker of langer dan bedoeld: los de oorzaak op en pas niet de test
aan.
"""

from urllib.parse import parse_qs, urlsplit

import pytest
from django.urls import reverse
from django.contrib.sessions.models import Session
from django.test import Client, override_settings

from festival import backstage
from festival.conftest import give, make_user
from festival.models import HandoffNonce, ModuleAccess
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

CREW = "crew.koz.test"
STAGE = "backstage.koz.test"
HOME = "/organisatie/sponsoring/"


@pytest.fixture(autouse=True)
def two_hosts():
    with override_settings(
        CREW_HOST=CREW, BACKSTAGE_HOST=STAGE, ALLOWED_HOSTS=[CREW, STAGE, "testserver"], PASSKEY_RP_ID="koz.test"
    ):
        yield


@pytest.fixture
def crew():
    return Client(HTTP_HOST=CREW)


@pytest.fixture
def stage():
    return Client(HTTP_HOST=STAGE)


@pytest.fixture
def organiser(crew):
    """Een organisatielid dat op het crew-adres is ingelogd."""
    user = make_user("orga")
    give(user)
    crew.force_login(user)
    return user


def local(location, host):
    """Het pad (met query) van een doorverwijzing naar ``host``."""
    parts = urlsplit(location)
    assert (parts.scheme, parts.netloc) == ("https", host), location
    return parts.path + (f"?{parts.query}" if parts.query else "")


def begin(stage, path=HOME):
    """Stap 1: Backstage zet het cookie en stuurt naar het crew-adres."""
    response = stage.get(path)
    assert response.status_code == 302 and response["Location"].startswith("/inloggen/")
    response = stage.get(response["Location"])
    assert response.status_code == 302
    return local(response["Location"], CREW)


def ticket_url(crew, stage, path=HOME):
    """Stap 1 en 2: het adres op Backstage met het kaartje erin."""
    response = crew.get(begin(stage, path))
    assert response.status_code == 302, response.status_code
    return local(response["Location"], STAGE)


def enter(crew, stage, path=HOME):
    response = stage.get(ticket_url(crew, stage, path))
    assert response.status_code == 302, response.status_code
    return response


# --- Zonder BACKSTAGE_HOST verandert er niets ---------------------------------


def test_without_the_setting_nothing_changes(client):
    with override_settings(BACKSTAGE_HOST=""):
        user = make_user("orga")
        give(user)
        client.force_login(user)
        assert client.get(HOME).status_code == 200
        assert client.get("/organisatie/taken/").status_code == 200
        assert client.get("/overstap/").status_code == 404
        assert client.get("/overstap/aankomst/?t=x").status_code == 404
        html = client.get("/organisatie/taken/").content.decode()
        assert "Sponsoring" in html and "Backstage" not in html


# --- Welk scherm op welk adres ------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/organisatie/",
        "/organisatie/taken/",
        "/organisatie/taken/lijsten/",
        "/organisatie/activiteiten/",
        "/organisatie/inrichting/vergoedingen/",
        "/beheer/",
        "/beheer/planning/",
        "/controle/rondes/starten/",
        "/organisatie/sponsoring/",
        "/organisatie/sponsoring/deals/",
        "/organisatie/vrijkaarten/",
        "/organisatie/contacten/",
        "/organisatie/besluiten/",
        "/organisatie/draaiboek/",
        "/organisatie/bands/",
        "/organisatie/bezoekers/",
        "/organisatie/inrichting/",
    ],
)
def test_organisation_screens_do_not_exist_on_the_crew_address(crew, organiser, path):
    response = crew.get(path + "?dag=3")
    assert response.status_code == 302
    assert response["Location"] == f"https://{STAGE}{path}?dag=3"
    # Een formulier wordt niet uitgevoerd en gaat ook niet mee.
    response = crew.post(path, {"naam": "x"})
    assert response.status_code == 302
    assert response["Location"] == f"https://{STAGE}{path}"


def test_the_crew_address_keeps_hours_checklists_and_login(crew, organiser):
    for path in ("/", "/organisatie/opbouw/", "/activiteiten/", "/passkeys/"):
        assert crew.get(path).status_code == 200, path


@pytest.mark.parametrize(
    "path", ["/klokken/", "/mijn-uren/", "/passkeys/", "/activiteiten/", "/beschikbaarheid/"]
)
def test_crew_screens_do_not_exist_on_backstage(crew, stage, organiser, path):
    enter(crew, stage)
    response = stage.get(path)
    assert response.status_code == 302
    assert response["Location"] == f"https://{CREW}{path}"
    response = stage.post(path, {"naam": "x"})
    assert response.status_code == 302 and response["Location"] == f"https://{CREW}{path}"


def test_backstage_opens_on_its_own_start_page(stage):
    response = stage.get("/")
    assert response.status_code == 302 and response["Location"] == HOME


def test_an_htmx_request_is_told_to_switch_the_whole_page(crew, organiser):
    response = crew.get(HOME, HTTP_HX_REQUEST="true")
    assert response.status_code == 204
    assert response["HX-Redirect"] == f"https://{STAGE}{HOME}"


def test_nobody_logs_in_on_backstage_itself(stage):
    """De inlogpagina bestaat op Backstage niet: ook een POST met een goed
    wachtwoord levert daar geen sessie op."""
    make_user("orga")
    response = stage.post("/inloggen/", {"username": "orga", "password": "een-lang-testwachtwoord"})
    assert response.status_code == 302 and response["Location"].startswith(f"https://{CREW}/overstap/")
    assert "sessionid" not in stage.cookies


# --- De overstap --------------------------------------------------------------


def test_an_organiser_steps_over_and_lands_on_the_page_asked_for(crew, stage, organiser):
    response = enter(crew, stage, "/organisatie/vrijkaarten/")
    assert response["Location"] == "/organisatie/vrijkaarten/"
    assert "no-store" in response["Cache-Control"]
    page = stage.get("/organisatie/vrijkaarten/")
    assert page.status_code == 200
    html = page.content.decode()
    assert "KOZ Backstage" in html and "Crew-app" in html and f"https://{CREW}/" in html
    # Een eigen sessie: het cookie van het crew-adres is niet gedeeld.
    assert stage.cookies["sessionid"].value != crew.cookies["sessionid"].value
    assert AuditEvent.objects.filter(action="festival.backstage_entered", actor=organiser).count() == 1


def test_someone_not_logged_in_is_sent_to_the_crew_login_first(crew, stage):
    url = begin(stage)
    response = crew.get(url)
    assert response.status_code == 302
    assert response["Location"].startswith("/inloggen/?next=/overstap/")


def test_the_ticket_only_works_in_the_browser_that_started(crew, stage, organiser):
    """Een kaartje dat uitlekt of wordt doorgestuurd, is elders niets waard."""
    url = ticket_url(crew, stage)
    stranger = Client(HTTP_HOST=STAGE)
    response = stranger.get(url)
    assert response.status_code == 403
    assert "sessionid" not in stranger.cookies
    assert stranger.get(HOME).status_code == 302
    # Ook met een eigen, ander cookie.
    begin(stranger)
    assert stranger.get(url).status_code == 403


def test_nobody_can_be_made_to_work_under_another_account(crew, stage, organiser):
    """Een aanvaller laat een kaartje voor zijn eigen account maken en schuift
    dat een ander toe. Diens browser heeft het cookie van de aanvaller niet."""
    attacker_stage = Client(HTTP_HOST=STAGE)
    attacker_crew = Client(HTTP_HOST=CREW)
    attacker = make_user("ander")
    give(attacker)
    attacker_crew.force_login(attacker)
    url = ticket_url(attacker_crew, attacker_stage)
    begin(stage)  # het slachtoffer heeft wel een eigen cookie
    assert stage.get(url).status_code == 403
    assert "sessionid" not in stage.cookies


def test_a_ticket_made_for_someone_elses_browser_is_refused_there_too(crew, stage, organiser):
    """Andersom: een link naar /overstap/ met de hash van een aanvaller laat het
    crew-adres een kaartje voor het slachtoffer maken. Dat komt alleen in de
    browser van het slachtoffer aan, en daar past het cookie niet."""
    attacker_stage = Client(HTTP_HOST=STAGE)
    lure = begin(attacker_stage)
    response = crew.get(lure)
    assert response.status_code == 302
    url = local(response["Location"], STAGE)
    assert stage.get(url).status_code == 403
    assert "sessionid" not in stage.cookies


def test_a_ticket_works_once(crew, stage, organiser):
    url = ticket_url(crew, stage)
    state = stage.cookies[backstage.state_cookie()].value
    assert stage.get(url).status_code == 302
    # Dezelfde browserstaat nagebootst: alleen het nummer van het kaartje houdt dit tegen.
    again = Client(HTTP_HOST=STAGE)
    again.cookies[backstage.state_cookie()] = state
    assert again.get(url).status_code == 403
    assert "sessionid" not in again.cookies
    assert HandoffNonce.objects.count() == 1


def test_a_ticket_expires_within_a_minute(crew, stage, organiser, monkeypatch):
    assert backstage.TICKET_SECONDS <= 60
    url = ticket_url(crew, stage)
    monkeypatch.setattr(backstage, "TICKET_SECONDS", -1)
    assert stage.get(url).status_code == 403
    assert "sessionid" not in stage.cookies


def test_a_changed_or_made_up_ticket_is_refused(crew, stage, organiser):
    url = ticket_url(crew, stage)
    ticket = parse_qs(urlsplit(url).query)["t"][0]
    flipped = ticket[:10] + ("A" if ticket[10] != "A" else "B") + ticket[11:]
    for value in (flipped, "", "x", ticket + "x", "eyJ1IjoxfQ:1abc:def"):
        assert stage.get("/overstap/aankomst/", {"t": value}).status_code == 403, value
    assert "sessionid" not in stage.cookies


def test_only_the_organisation_gets_a_ticket(crew, stage):
    volunteer = make_user("vrijwilliger")
    crew.force_login(volunteer)
    assert crew.get(begin(stage)).status_code == 403
    pending = make_user("wachtend", status="pending")
    give(pending)
    crew.force_login(pending)
    assert crew.get(begin(stage)).status_code in (302, 403)
    assert "sessionid" not in stage.cookies


@pytest.mark.parametrize("change", ["module", "inactive", "password"])
def test_a_ticket_dies_when_the_account_changes_underway(crew, stage, organiser, change):
    url = ticket_url(crew, stage)
    if change == "module":
        ModuleAccess.objects.filter(user=organiser).delete()
    elif change == "inactive":
        type(organiser).objects.filter(pk=organiser.pk).update(is_active=False)
    else:
        organiser.set_password("een-heel-ander-wachtwoord")
        organiser.save()
    assert stage.get(url).status_code == 403
    assert "sessionid" not in stage.cookies


def test_the_crew_address_makes_no_ticket_without_a_browser_to_bind_it_to(crew, organiser):
    for query in ("", "?s=kort", "?s=" + "g" * 64, "?s=" + "A" * 64):
        response = crew.get("/overstap/" + query)
        assert response.status_code == 302
        assert response["Location"] == f"https://{STAGE}{HOME}", query
        assert "t=" not in response["Location"]


@pytest.mark.parametrize(
    "target", ["https://evil.example/", "//evil.example/", "/klokken/", "/passkeys/", "javascript:alert(1)", ""]
)
def test_the_ticket_never_leads_anywhere_but_backstage(crew, stage, organiser, target):
    crew_url = begin(stage)
    state_hash = parse_qs(urlsplit(crew_url).query)["s"][0]
    response = crew.get("/overstap/", {"pad": target, "s": state_hash})
    url = local(response["Location"], STAGE)
    assert url.startswith("/overstap/aankomst/?t=")
    response = stage.get(url)
    assert response.status_code == 302 and response["Location"] == HOME


def test_the_two_steps_only_exist_on_their_own_address(crew, stage, organiser):
    enter(crew, stage)
    assert stage.get("/overstap/", {"s": "a" * 64}).status_code == 404
    assert crew.get("/overstap/aankomst/", {"t": "x"}).status_code == 404
    assert crew.post("/overstap/", {"s": "a" * 64}).status_code == 405
    assert stage.post("/overstap/aankomst/", {"t": "x"}).status_code == 405


def test_losing_the_module_closes_backstage_at_once(crew, stage, organiser):
    enter(crew, stage)
    assert stage.get(HOME).status_code == 200
    ModuleAccess.objects.filter(user=organiser).delete()
    assert stage.get(HOME).status_code == 403


def test_changing_the_password_ends_the_backstage_session(crew, stage, organiser):
    enter(crew, stage)
    organiser.set_password("een-heel-ander-wachtwoord")
    organiser.save()
    response = stage.get(HOME)
    assert response.status_code == 302 and response["Location"].startswith("/inloggen/")


@pytest.mark.parametrize("where", ["crew", "stage"])
def test_logging_out_on_one_address_logs_out_on_both(crew, stage, organiser, where):
    enter(crew, stage)
    bystander = Client(HTTP_HOST=CREW)
    other = make_user("ander")
    give(other)
    bystander.force_login(other)
    assert Session.objects.count() == 3
    (crew if where == "crew" else stage).post("/uitloggen/")
    assert stage.get(HOME).status_code == 302
    assert crew.get("/organisatie/opbouw/").status_code == 302
    # Alleen de eigen sessies; een ander blijft ingelogd.
    assert bystander.get("/organisatie/opbouw/").status_code == 200


def test_someone_else_logging_in_on_the_crew_address_ends_backstage(crew, stage, organiser):
    """Op een gedeelde laptop logt een ander in op het crew-adres zonder dat de
    eerste zich afmeldde. Backstage mag dan niet van de eerste blijven."""
    enter(crew, stage)
    assert stage.get(HOME).status_code == 200
    other = make_user("ander")
    give(other)
    crew.post("/inloggen/", {"username": "ander", "password": "een-lang-testwachtwoord"})
    assert crew.get("/organisatie/opbouw/").wsgi_request.user == other
    response = stage.get(HOME)
    assert response.status_code == 302 and response["Location"].startswith("/inloggen/")
    # En de nieuwe overstap levert het account van de ander op.
    enter(crew, stage)
    assert stage.get(HOME).wsgi_request.user == other


def test_backstage_ends_when_the_crew_session_expires(crew, stage, organiser):
    from datetime import timedelta

    from django.utils import timezone

    enter(crew, stage)
    Session.objects.filter(session_key=crew.session.session_key).update(expire_date=timezone.now() - timedelta(seconds=1))
    response = stage.get(HOME)
    assert response.status_code == 302 and response["Location"].startswith("/inloggen/")


def test_a_backstage_session_is_worth_nothing_on_the_crew_address(crew, stage, organiser):
    """Het cookie van Backstage, overgenomen naar het crew-adres, logt niemand
    in: ook niet nadat de eigenaar zich heeft afgemeld of zijn sessie verliep."""
    from datetime import timedelta

    from django.utils import timezone

    enter(crew, stage)
    stolen = stage.cookies["sessionid"].value
    Session.objects.filter(session_key=crew.session.session_key).update(expire_date=timezone.now() - timedelta(seconds=1))
    thief = Client(HTTP_HOST=CREW)
    thief.cookies["sessionid"] = stolen
    response = thief.get("/organisatie/opbouw/")
    assert response.status_code == 302 and response["Location"].startswith("/inloggen/")
    # De sessie is weg, dus ook geen nieuw kaartje voor Backstage.
    assert not Session.objects.filter(session_key=stolen).exists()
    other = Client(HTTP_HOST=STAGE)
    path = begin(other)
    thief.cookies["sessionid"] = stolen
    response = thief.get(path)
    assert response.status_code == 302 and "/inloggen/" in response["Location"]


def test_a_backstage_session_without_a_crew_session_is_nobody(stage):
    """Een sessie die niet via de overstap is ontstaan, geldt op Backstage niet."""
    user = make_user("orga")
    give(user)
    stage.force_login(user)
    response = stage.get(HOME)
    assert response.status_code == 302 and response["Location"].startswith("/inloggen/")


def test_a_refused_arrival_burns_the_ticket(crew, stage, organiser):
    """De aanvaller begint de overstap in zijn eigen browser en schuift het
    slachtoffer de link naar het crew-adres toe. Het kaartje komt bij het
    slachtoffer aan, wordt geweigerd, en is daarna ook voor de aanvaller dood,
    ook als die het adres met het kaartje te zien krijgt."""
    attacker_stage = Client(HTTP_HOST=STAGE)
    lure = begin(attacker_stage)
    url = local(crew.get(lure)["Location"], STAGE)
    assert stage.get(url).status_code == 403
    assert attacker_stage.get(url).status_code == 403
    assert "sessionid" not in attacker_stage.cookies


def test_a_signed_ticket_the_crew_address_never_issued_is_refused(crew, stage, organiser):
    """Zelfs met de geheime sleutel is een kaartje niet na te maken: het moet
    door het crew-adres zijn vastgelegd."""
    from django.core import signing

    crew_url = begin(stage)
    state_hash = parse_qs(urlsplit(crew_url).query)["s"][0]
    forged = signing.dumps(
        {"u": organiser.pk, "h": organiser.get_session_auth_hash(), "p": HOME, "n": "verzonnen", "s": state_hash},
        salt=backstage.SALT,
        compress=True,
    )
    assert stage.get("/overstap/aankomst/", {"t": forged}).status_code == 403
    assert "sessionid" not in stage.cookies


def test_the_ticket_never_shows_up_in_a_header_scripts_can_read(crew, stage, organiser):
    response = crew.get(begin(stage), HTTP_X_DIALOG="1")
    assert response.status_code == 403
    assert "X-Location" not in response and not HandoffNonce.objects.exists()


def test_a_bands_only_account_reaches_bands_and_nothing_else(crew, stage):
    """Wie alleen de module Bands heeft, houdt Bands: dat staat op Backstage."""
    user = make_user("geluid")
    give(user, "bands")
    crew.force_login(user)
    assert f"https://{STAGE}/organisatie/bands/" in crew.get("/").content.decode()
    response = enter(crew, stage, "/organisatie/sponsoring/")
    assert response["Location"] == "/organisatie/bands/"
    page = stage.get("/organisatie/bands/")
    assert page.status_code == 200
    html = page.content.decode()
    assert ">Sponsoring<" not in html and "<span>Sponsors</span>" not in html
    for closed in (HOME, "/organisatie/vrijkaarten/", "/organisatie/contacten/", "/organisatie/bezoekers/"):
        assert stage.get(closed).status_code == 403, closed
    response = stage.get("/")
    assert response.status_code == 302 and response["Location"] == "/organisatie/bands/"


def test_the_device_confirmation_does_not_travel_along(crew, stage, organiser):
    session = crew.session
    session["passkey_verified_at"] = 9_999_999_999
    session.save()
    enter(crew, stage)
    assert "passkey_verified_at" not in stage.session


def test_old_ticket_numbers_are_cleaned_up(crew, stage, organiser):
    from datetime import timedelta

    from django.utils import timezone

    HandoffNonce.objects.create(nonce="oud")
    HandoffNonce.objects.filter(nonce="oud").update(created_at=timezone.now() - timedelta(hours=2))
    enter(crew, stage)
    assert not HandoffNonce.objects.filter(nonce="oud").exists()


# --- Menu's en de geïnstalleerde app -----------------------------------------


def test_the_crew_app_shows_only_hours_and_checklists(crew, organiser):
    html = crew.get("/organisatie/opbouw/").content.decode()
    assert f"https://{STAGE}{HOME}" in html
    for gone in ("Sponsoring", "Vrijkaarten", "Draaiboek", "Contacten", "Besluiten", "Bezoekersapp", "Vooraf", "Na afloop"):
        assert f">{gone}</a>" not in html and f"<span>{gone}</span>" not in html, gone
    start = crew.get("/").content.decode()
    assert f"https://{STAGE}{HOME}" in start


# --- Checklists van bouw en breek: op beide adressen ------------------------


def test_checklists_exist_on_both_addresses_but_are_managed_on_backstage(crew, stage, organiser):
    from festival.models import BuildItem, BuildList, Edition

    edition = Edition.current() or Edition.objects.create(name="KOZ 2027", is_current=True)
    checklist = BuildList.objects.create(edition=edition, title="Mainstage", kind="afbraak")
    item = BuildItem.objects.create(build_list=checklist, kind="doen", text="Kabels oprollen")
    path = f"/organisatie/opbouw/{checklist.pk}/"
    # In de crew-app: afvinken wel, aanpassen niet; wel een knop naar Backstage.
    html = crew.get(path).content.decode()
    assert "Kabels oprollen" in html and f"https://{STAGE}{path}" in html
    assert crew.post(f"/organisatie/opbouw/{checklist.pk}/regel/", {"kind": "doen", "text": "x"}).status_code == 403
    assert crew.post(f"/organisatie/opbouw/{checklist.pk}/verwijderen/").status_code == 403
    assert BuildList.objects.filter(pk=checklist.pk).exists()
    crew.post(f"/organisatie/opbouw/regel/{item.pk}/", {"done": "1"})
    item.refresh_from_db()
    assert item.done
    # De overstap mag er uitkomen, en daar kan de organisatie aanpassen.
    response = enter(crew, stage, path)
    assert response["Location"] == path
    assert stage.post(f"/organisatie/opbouw/{checklist.pk}/regel/", {"kind": "doen", "text": "Hekken"}).status_code == 302
    assert checklist.items.filter(text="Hekken").exists()


def test_tasks_of_the_organisation_live_on_backstage(crew, stage, organiser):
    response = crew.get("/organisatie/taken/?fase=na")
    assert response.status_code == 302 and response["Location"] == f"https://{STAGE}/organisatie/taken/?fase=na"
    enter(crew, stage)
    html = stage.get("/organisatie/taken/?fase=na").content.decode()
    assert "Na afloop" in html and "Vooraf" in html and "Bouw en breek" in html


def test_a_volunteer_sees_no_backstage_link(crew):
    crew.force_login(make_user("vrijwilliger"))
    assert STAGE not in crew.get("/").content.decode()


def test_backstage_is_its_own_installed_app(crew, stage, organiser):
    data = stage.get("/manifest.webmanifest").json()
    # "/" stuurt ieder naar zijn eigen beginscherm (home_for); een vaste
    # pagina gaf een 403 voor wie alleen Controle of Bands heeft.
    assert data["name"] == "KOZ Backstage" and data["start_url"] == "/"
    assert crew.get("/manifest.webmanifest").json()["name"] != "KOZ Backstage"


def test_forms_may_follow_the_step_over_and_nothing_else():
    """Chrome toetst een doorverwijzing na een formulier (inloggen, afmelden)
    aan form-action. Daar staan alleen onze eigen twee adressen in."""
    import subprocess
    import sys

    code = (
        "import django, os; os.environ['CREW_HOST']='crew.koz.test'; os.environ['BACKSTAGE_HOST']='backstage.koz.test';"
        "from django.conf import settings; print(settings.CONTENT_SECURITY_POLICY)"
    )
    policy = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout  # noqa: S603
    assert "form-action 'self' https://crew.koz.test https://backstage.koz.test;" in policy
    code = code.replace("os.environ['BACKSTAGE_HOST']='backstage.koz.test';", "os.environ.pop('BACKSTAGE_HOST', None);")
    policy = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout  # noqa: S603
    assert "form-action 'self';" in policy


# --- Beheer en controle op Backstage -----------------------------------------


def test_the_device_confirmation_works_on_both_addresses(crew, stage, organiser):
    """De bevestiging met een toestel bij een beheeractie bestaat op beide
    adressen: ze wordt niet naar het andere adres gestuurd."""
    assert backstage.side("/api/passkeys/bevestiging/start/") == "shared"
    assert backstage.side("/api/passkeys/bevestiging/voltooien/") == "shared"
    enter(crew, stage)
    answers = [client.post("/api/passkeys/bevestiging/start/").status_code for client in (crew, stage)]
    # Zonder passkey krijgt ieder adres hetzelfde antwoord van dezelfde view.
    assert answers[0] == answers[1] and answers[0] not in (301, 302, 404, 500), answers


def test_an_admin_manages_on_backstage(crew, stage):
    admin = make_user("baas", is_admin=True)
    crew.force_login(admin)
    response = crew.get("/beheer/")
    assert response.status_code == 302 and response["Location"] == f"https://{STAGE}/beheer/"
    enter(crew, stage, "/beheer/")
    assert stage.get("/beheer/").status_code == 200
    html = stage.get("/organisatie/backstage/").content.decode()
    assert f'href="{reverse("admin_dashboard")}"' in html


def test_a_controller_reaches_only_the_rounds(crew, stage):
    controller = make_user("controleur", is_controller=True)
    crew.force_login(controller)
    assert backstage.may_enter(controller)
    response = enter(crew, stage, "/controle/rondes/starten/")
    assert response["Location"] == "/controle/rondes/starten/"
    assert stage.get("/controle/rondes/starten/").status_code == 200
    # Sponsoring en beheer zijn niet voor hem.
    assert stage.get(HOME).status_code == 403
    assert stage.get("/beheer/").status_code == 403
    # Een overstap naar Sponsoring komt bij de rondes uit.
    assert backstage.path_for(controller, HOME) == backstage.CHECK_HOME
    assert backstage.path_for(controller, "/beheer/") == backstage.CHECK_HOME


def test_the_controller_finds_the_rounds_on_the_start_screen(crew, stage):
    controller = make_user("controleur2", is_controller=True)
    give(controller)
    crew.force_login(controller)
    enter(crew, stage, "/organisatie/backstage/")
    assert f'href="{reverse("round_start")}"' in stage.get("/organisatie/backstage/").content.decode()


def test_a_volunteer_still_cannot_enter_backstage():
    assert not backstage.may_enter(make_user("vrijwilliger"))


def test_links_made_on_backstage_point_to_the_crew_address(rf):
    from uren.views import crew_absolute_uri

    request = rf.get("/beheer/", HTTP_HOST=STAGE)
    request.on_backstage = True
    assert crew_absolute_uri(request, "/uitnodiging/abc/") == f"https://{CREW}/uitnodiging/abc/"
    request = rf.get("/beheer/", HTTP_HOST=CREW)
    request.on_backstage = False
    assert crew_absolute_uri(request, "/uitnodiging/abc/") == f"http://{CREW}/uitnodiging/abc/"


def test_admin_stays_on_the_crew_address_until_passkeys_cover_backstage(crew, settings):
    """Zolang PASSKEY_RP_ID nog het crew-adres is, werkt een passkey niet op
    Backstage: beheer blijft dan op het crew-adres. De volgorde van uitrollen
    en de variabele zetten maakt zo niet uit."""
    settings.PASSKEY_RP_ID = CREW
    for path in ("/beheer/", "/controle/rondes/starten/", "/organisatie/inrichting/vergoedingen/"):
        assert backstage.side(path) == "crew", path
    assert backstage.side(HOME) == "backstage"
    admin = make_user("baas2", is_admin=True)
    crew.force_login(admin)
    assert crew.get("/beheer/").status_code == 200
    settings.PASSKEY_RP_ID = "koz.test"
    assert backstage.side("/beheer/") == "backstage"


def test_a_member_of_the_organisation_is_no_admin_on_backstage(crew, stage, organiser):
    enter(crew, stage)
    assert stage.get("/beheer/").status_code == 403


def test_bands_only_cannot_reach_the_rounds():
    user = make_user("bandjes")
    give(user, "bands")
    assert backstage.path_for(user, "/controle/rondes/starten/") == backstage.BANDS_HOME


def test_the_menu_groups_what_belongs_together(crew, stage, organiser):
    enter(crew, stage)
    run = stage.get(reverse("festival_runsheet")).content.decode()
    drawer = run.split('aria-label="Hoofdnavigatie"', 1)[1].split("</nav>", 1)[0]
    # Eén ingang per onderwerp; de onderdelen staan als tabbladen op de pagina.
    for label in ("<span>Taken</span>", "<span>Showdagen</span>", "<span>Overleg</span>"):
        assert drawer.count(label) == 1, label
    for label in ("Activiteiten", "Besluiten", "Draaiboek", "<span>Bands</span>"):
        assert label not in drawer, label
    assert drawer.count("<span>Bezoekersapp</span>") == 1
    assert 'aria-label="Showdagen"' in run and "Shots en effecten" in run
    for name in ("festival_meetings", "festival_decisions"):
        html = stage.get(reverse(name)).content.decode()
        assert 'aria-label="Overleg"' in html
        assert reverse("festival_meetings") in html and reverse("festival_decisions") in html
    activities = stage.get(reverse("festival_activities")).content.decode()
    tabs = activities.split('aria-label="Taken"', 1)[1].split("</nav>", 1)[0]
    assert reverse("festival_tasks") in tabs and "Activiteiten</a>" in tabs



def test_a_design_only_account_reaches_vormgeving_and_nothing_else(crew, stage):
    """De vormgever (alleen de module Vormgeving) komt op Backstage bij de
    bestellijst drukwerk, en nergens anders."""
    user = make_user("vormgever")
    give(user, "vormgeving")
    crew.force_login(user)
    assert f"https://{STAGE}/organisatie/vormgeving/" in crew.get("/").content.decode()
    response = enter(crew, stage, "/organisatie/sponsoring/")
    assert response["Location"] == "/organisatie/vormgeving/"
    page = stage.get("/organisatie/vormgeving/")
    assert page.status_code == 200
    html = page.content.decode()
    assert "<span>Vormgeving</span>" in html and ">Sponsoring<" not in html
    for closed in (HOME, "/organisatie/vrijkaarten/", "/organisatie/contacten/", "/organisatie/bands/", "/organisatie/taken/"):
        assert stage.get(closed).status_code == 403, closed
    response = stage.get("/")
    assert response.status_code == 302 and response["Location"] == "/organisatie/vormgeving/"
