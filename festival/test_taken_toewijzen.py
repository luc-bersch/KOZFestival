"""Een taak toewijzen met één keuze in de lijst (festival_task_assign) en
meteen bij het intikken van een nieuwe taak."""

import pytest
from django.urls import reverse

from festival.conftest import give, make_user
from festival.models import Task, TaskEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def second_organiser(db):
    user = make_user("tweede")
    give(user)
    return user


@pytest.fixture
def volunteer(db):
    return make_user("vrijwilliger")


def test_one_choice_assigns_a_task(client, organiser, second_organiser, edition):
    task = Task.objects.create(edition=edition, title="Hekken bestellen")
    page = client.get(reverse("festival_tasks") + "?toon=alle").content.decode()
    url = reverse("festival_task_assign", args=[task.pk])
    assert f'action="{url}"' in page and f'<option value="{second_organiser.pk}"' in page
    assert client.get(url).status_code == 405
    back = reverse("festival_tasks") + "?toon=alle"
    response = client.post(url, {"assignee": second_organiser.pk, "next": back})
    assert response.status_code == 302 and response.url == back
    task.refresh_from_db()
    assert task.assignee == second_organiser
    assert TaskEvent.objects.filter(task=task, text__startswith="Toegewezen aan").count() == 1
    # Nog eens dezelfde: geen tweede regel in de geschiedenis.
    client.post(url, {"assignee": second_organiser.pk})
    assert TaskEvent.objects.filter(task=task, text__startswith="Toegewezen aan").count() == 1
    client.post(url, {"assignee": ""})
    task.refresh_from_db()
    assert task.assignee is None


def test_only_the_organisation_can_get_a_task(client, organiser, volunteer, edition):
    task = Task.objects.create(edition=edition, title="Hekken bestellen")
    url = reverse("festival_task_assign", args=[task.pk])
    for wrong in (volunteer.pk, "999999", "x"):
        client.post(url, {"assignee": wrong})
        task.refresh_from_db()
        assert task.assignee is None
    assert client.post(url, {"assignee": organiser.pk, "next": "https://elders.example/"}).url == reverse("festival_tasks")


def test_a_new_task_goes_straight_to_someone(client, organiser, second_organiser, edition):
    url = reverse("festival_task_quick_add")
    client.post(url, {"title": "Stroom regelen", "wie": second_organiser.pk})
    assert Task.objects.get(title="Stroom regelen").assignee == second_organiser
    # De keuze blijft staan voor de volgende taak.
    page = client.get(reverse("festival_tasks") + "?toon=alle").content.decode()
    assert f'<option value="{second_organiser.pk}" selected>' in page
    client.post(url, {"title": "Voor niemand", "wie": ""})
    assert Task.objects.get(title="Voor niemand").assignee is None
    # Zonder keuze (een oud scherm) blijft het zoals het was.
    client.post(url, {"title": "Van mij", "toon": "mij"})
    assert Task.objects.get(title="Van mij").assignee == organiser
