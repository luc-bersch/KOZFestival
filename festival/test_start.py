"""Het startscherm en de modules per account."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from festival.access import is_org_member
from festival.models import ModuleAccess, Task
from festival.conftest import give, make_user
from uren.models import Invitation, TimeEntry, User
from uren.tests.factories import mark_recent, passkey

pytestmark = pytest.mark.django_db


def start_page(client):
    response = client.get(reverse("start"))
    assert response.status_code == 200
    return response.content.decode()


def test_start_is_the_front_door_and_clocking_has_its_own_place(client):
    assert reverse("start") == "/"
    assert reverse("dashboard") == "/klokken/"
    response = client.get("/")
    assert response.status_code == 302 and "/inloggen/" in response["Location"]


def test_login_lands_on_start(client):
    make_user("vera")
    response = client.post(
        reverse("login"), {"username": "vera", "password": "een-lang-testwachtwoord"}
    )
    assert response.status_code == 302 and response["Location"] == "/"


def test_hours_only_account_sees_only_the_hours_block(client):
    user = make_user("vera")
    client.force_login(user)
    page = start_page(client)
    assert "Hoi Vera" in page
    assert "Je bent niet ingeklokt" in page and "Inklokken" in page
    assert reverse("my_hours") in page
    assert "Mijn taken" not in page and reverse("festival_tasks") not in page
    assert reverse("admin_dashboard") not in page

    TimeEntry.objects.create(volunteer=user, started_at=timezone.now() - timedelta(hours=1))
    page = start_page(client)
    assert "Ingeklokt sinds" in page and "Uitklokken" in page


def test_organisation_only_account_sees_tasks_and_no_hours(client, edition):
    user = make_user("orga", is_volunteer=False)
    give(user)
    client.force_login(user)
    today = timezone.localdate()
    Task.objects.create(edition=edition, title="Urgent ding", assignee=user, due_date=today)
    Task.objects.create(
        edition=edition, title="Veel later", assignee=user, due_date=today + timedelta(days=60)
    )
    page = start_page(client)
    assert "Mijn taken" in page and "Urgent ding" in page and "Veel later" not in page
    assert "Inklokken" not in page and reverse("my_hours") not in page
    # De balk onderin wijst niet naar de urenmodule.
    assert f'href="{reverse("dashboard")}"' not in page


def test_account_without_modules_gets_an_explanation(client):
    client.force_login(make_user("leeg", is_volunteer=False))
    assert "Er staat nog niets voor je klaar" in start_page(client)


def test_admin_sees_every_block(client, edition):
    client.force_login(make_user("baas", is_admin=True))
    page = start_page(client)
    assert "Inklokken" in page and "Mijn taken" in page
    assert reverse("admin_dashboard") in page


def test_admin_sets_modules_on_the_account_page(client):
    admin = make_user("baas", is_admin=True)
    person = make_user("piet")
    client.force_login(admin)
    mark_recent(client, passkey(admin))
    page = client.get(reverse("account_detail", args=[person.pk])).content.decode()
    assert 'name="organisatie"' in page and 'name="organisatie" checked' not in page

    url = reverse("account_activate", args=[person.pk])
    # Alleen de module Organisatie: geldig, zonder urenmodule.
    client.post(url, {"organisatie": "on", "status": "active"})
    person.refresh_from_db()
    assert not person.is_volunteer and is_org_member(person)
    assert ModuleAccess.objects.get(user=person).added_by == admin
    page = client.get(reverse("account_detail", args=[person.pk])).content.decode()
    assert 'name="organisatie" checked' in page

    # Terug naar alleen Uren.
    client.post(url, {"volunteer": "on", "status": "active"})
    person.refresh_from_db()
    assert person.is_volunteer and not is_org_member(person)

    # Helemaal niets aanvinken blijft geweigerd.
    client.post(url, {"status": "active"})
    person.refresh_from_db()
    assert person.is_volunteer


def test_invitation_can_carry_the_organisation_module(client):
    admin = make_user("baas", is_admin=True)
    client.force_login(admin)
    mark_recent(client, passkey(admin))
    client.post(
        reverse("invitation_create"),
        {"invite_type": "single", "organisatie": "on"},
    )
    invitation = Invitation.objects.get()
    assert invitation.roles == ["organisatie"]
    assert invitation.role_labels == ["taken en besluiten"]
    assert User.objects.count() == 1


# --- Eén tik klokken en taken op Start -------------------------------------


def _optional_passkeys():
    from uren.models import PlatformSettings

    platform, _ = PlatformSettings.objects.get_or_create(pk=1)
    platform.passkey_policy = PlatformSettings.PasskeyPolicy.OPTIONAL
    platform.save(update_fields=("passkey_policy",))


def _clock_form(page):
    import re

    action = re.search(r'name="action" value="(in|out)"', page).group(1)
    key = re.search(r'name="idempotency_key" value="([^"]+)"', page).group(1)
    return {"action": action, "idempotency_key": key, "next": "/"}


def test_one_tap_on_start_clocks_in_and_out_and_stays_on_start(client):
    _optional_passkeys()
    user = make_user("vera")
    client.force_login(user)
    page = start_page(client)
    # Zonder vingerafdruk een gewone POST: geen omweg via de passkey-API en
    # geen bevestigingsvenster.
    assert "clock-tap" in page and "data-requires-passkey" not in page
    assert "data-confirm" not in page.split('class="clock-panel', 1)[1].split("</section>", 1)[0]

    response = client.post(reverse("manual_clock_action"), _clock_form(page))
    assert response.status_code == 302 and response["Location"] == "/"
    entry = TimeEntry.objects.get(volunteer=user)
    assert entry.ended_at is None and entry.risks == ["handmatig_geklokt"]

    page = start_page(client)
    assert "Aan het werk" in page and "Uitklokken" in page and "live-duration" in page
    response = client.post(reverse("manual_clock_action"), _clock_form(page))
    assert response["Location"] == "/"
    entry.refresh_from_db()
    # Handmatig blijft handmatig: een beheerder kijkt het na.
    assert entry.ended_at and entry.status == TimeEntry.Status.PENDING
    assert "Uitgeklokt om" in start_page(client)


def test_one_tap_ignores_a_double_tap_and_a_foreign_next(client):
    _optional_passkeys()
    user = make_user("vera")
    client.force_login(user)
    form = _clock_form(start_page(client))
    client.post(reverse("manual_clock_action"), form)
    client.post(reverse("manual_clock_action"), form)  # dubbele tik, zelfde sleutel
    assert TimeEntry.objects.filter(volunteer=user).count() == 1

    form = _clock_form(start_page(client))
    form["next"] = "https://aanvaller.example/"
    response = client.post(reverse("manual_clock_action"), form)
    assert response["Location"] == reverse("dashboard")


def test_start_button_still_asks_for_the_phone_when_the_policy_requires_it(client):
    from uren.models import PlatformSettings

    platform, _ = PlatformSettings.objects.get_or_create(pk=1)
    platform.passkey_policy = PlatformSettings.PasskeyPolicy.REQUIRED
    platform.save(update_fields=("passkey_policy",))
    user = make_user("vera")
    client.force_login(user)
    page = start_page(client)
    assert 'data-passkey-purpose="manual_clock:in"' in page
    response = client.post(reverse("manual_clock_action"), _clock_form(page))
    assert response["Location"] == "/"
    assert not TimeEntry.objects.filter(volunteer=user).exists()


def test_scanning_at_a_clock_point_needs_no_extra_tap_without_passkey(client):
    from uren.models import Kiosk, Location
    from uren.security import issue_qr_payload

    _optional_passkeys()
    user = make_user("vera")
    client.force_login(user)
    kiosk = Kiosk.objects.create(name="Ingang", location=Location.objects.create(name="Poort"))
    token, _ = issue_qr_payload(kiosk)
    client.get(reverse("qr_scan"), {"code": token})
    page = client.get(reverse("clock_confirm")).content.decode()
    assert "data-auto-submit" in page and "data-requires-passkey" not in page


def test_start_shows_task_counts_and_adds_a_task_for_me(client, edition):
    user = make_user("orga", is_volunteer=False)
    give(user)
    client.force_login(user)
    today = timezone.localdate()
    Task.objects.create(edition=edition, title="Al te laat", assignee=user, due_date=today - timedelta(days=1))
    Task.objects.create(edition=edition, title="Morgen af", assignee=user, due_date=today + timedelta(days=1))
    page = start_page(client)
    assert "te laat" in page and "deze week" in page
    assert reverse("festival_tasks") in page and reverse("festival_home") in page

    response = client.post(
        reverse("festival_task_quick_add"), {"title": "Pallets halen", "toon": "mij", "next": "/"}
    )
    assert response["Location"] == "/"
    task = Task.objects.get(title="Pallets halen")
    assert task.assignee == user
    assert "Toegevoegd: Pallets halen" in start_page(client)
