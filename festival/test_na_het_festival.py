"""De takenlijst "Na het festival" die één keer wordt klaargezet."""

from datetime import date

import pytest
from django.core.management import call_command
from django.urls import reverse

from festival.models import Edition, EventDay, Task, TaskList

pytestmark = pytest.mark.django_db


def test_the_list_and_the_asml_task_are_set_up_once(client, organiser, edition):
    EventDay.objects.filter(edition=edition).delete()
    EventDay.objects.create(edition=edition, name="Zaterdag", date=date(2027, 5, 8), kind="show")
    EventDay.objects.create(edition=edition, name="Afbraak", date=date(2027, 5, 10), kind="afbraak")
    call_command("koz_na_het_festival")
    task_list = TaskList.objects.get(name="Na het festival")
    task = Task.objects.get(task_list=task_list)
    assert task.edition == edition and task.status == "open"
    assert "community.engagement@asml.com" in task.description and "#supportedbyASML" in task.description
    # Twee weken na de laatste showdag, niet na de afbraak.
    assert task.due_date == date(2027, 5, 22)
    html = client.get(reverse("festival_task", args=[task.pk])).content.decode()
    assert "ASML" in html and "Na het festival" in html
    # Afgevinkt, aangepast of weggehaald: het komt niet terug.
    task.delete()
    call_command("koz_na_het_festival")
    assert not Task.objects.filter(task_list=task_list).exists()
    assert TaskList.objects.filter(name="Na het festival").count() == 1


def test_an_existing_list_with_that_name_is_used(edition):
    existing = TaskList.objects.create(name="na het festival")
    call_command("koz_na_het_festival")
    assert TaskList.objects.filter(name__iexact="Na het festival").count() == 1
    assert Task.objects.filter(task_list=existing, title__contains="ASML").count() == 1


def test_another_edition_is_left_alone():
    before = TaskList.objects.count()
    Edition.objects.create(name="KOZ 2028", is_current=True)
    call_command("koz_na_het_festival")
    assert TaskList.objects.count() == before and not Task.objects.filter(title__contains="ASML").exists()
