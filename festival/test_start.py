"""Het startscherm en de modules per account."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from festival.access import is_org_member
from festival.models import OrgMember, Task
from festival.tests import edition, make_user, organiser  # noqa: F401 (fixtures)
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


def test_organisation_only_account_sees_tasks_and_no_hours(client, edition):  # noqa: F811
    user = make_user("orga", is_volunteer=False)
    OrgMember.objects.create(user=user)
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


def test_admin_sees_every_block(client, edition):  # noqa: F811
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
    assert OrgMember.objects.get(user=person).added_by == admin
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
