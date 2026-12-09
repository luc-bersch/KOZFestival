"""Taken voor na afloop: de fase Na afloop, de taken die één keer worden
klaargezet (ASML, Stichting Welzijnszorg) en de herinnering aan iedereen
als niemand een taak heeft opgepakt."""

from datetime import date, timedelta
from importlib import import_module

import pytest
from django.apps import apps as django_apps
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from festival import notify
from festival.conftest import give, make_user
from festival.models import Edition, EventDay, Phase, Task, TaskList
from uren.models import Notification

pytestmark = pytest.mark.django_db


def test_asml_and_welzijnszorg_are_set_up_once(client, organiser, edition):
    EventDay.objects.filter(edition=edition).delete()
    EventDay.objects.create(edition=edition, name="Zaterdag", date=date(2027, 5, 8), kind="show")
    EventDay.objects.create(edition=edition, name="Afbraak", date=date(2027, 5, 10), kind="afbraak")
    call_command("koz_na_het_festival")
    tasks = Task.objects.filter(phase=Phase.AFTER)
    assert tasks.count() == 2
    asml = tasks.get(title__contains="ASML")
    welzijn = tasks.get(title__contains="Welzijnszorg")
    assert "community.engagement@asml.com" in asml.description and "#supportedbyASML" in asml.description
    assert "KOZ Kids" in welzijn.description and "7.500" in welzijn.description
    for task in (asml, welzijn):
        # Twee weken na de laatste showdag, niet na de afbraak; elk jaar terug.
        assert task.due_date == date(2027, 5, 22) and task.yearly and task.task_list is None
    html = client.get(reverse("festival_tasks") + "?fase=na").content.decode()
    assert "ASML" in html and "Welzijnszorg" in html
    # Vooraf toont ze niet.
    assert "Welzijnszorg" not in client.get(reverse("festival_tasks") + "?toon=alle").content.decode()
    # Afgevinkt, aangepast of weggehaald: het komt niet terug.
    welzijn.delete()
    call_command("koz_na_het_festival")
    assert not Task.objects.filter(title__contains="Welzijnszorg").exists()


def test_welzijnszorg_is_added_where_asml_was_already_set_up(edition):
    """Op de echte site staat ASML er al (vorige versie); dan komt alleen
    Welzijnszorg erbij."""
    from uren.audit import record_event

    record_event("festival.auto_after_event_2027", target=edition, details={"tasks": 1})
    call_command("koz_na_het_festival")
    assert list(Task.objects.filter(phase=Phase.AFTER).values_list("title", flat=True)) == [
        "Stichting Welzijnszorg: foto en artikel KOZ Kids delen en factuur sturen"
    ]


def test_another_edition_is_left_alone():
    Edition.objects.create(name="KOZ 2028", is_current=True)
    call_command("koz_na_het_festival")
    assert not Task.objects.filter(phase=Phase.AFTER).exists()


def test_the_old_list_becomes_the_after_phase(edition):
    """Migratie 0017: wat in de lijst Na het festival stond, wordt Na afloop."""
    task_list = TaskList.objects.create(name="Na het festival")
    task = Task.objects.create(edition=edition, task_list=task_list, title="Foto's delen")
    other = Task.objects.create(edition=edition, title="Vergunning")
    import_module("festival.migrations.0017_na_afloop").forwards(django_apps, None)
    task.refresh_from_db()
    other.refresh_from_db()
    assert task.phase == Phase.AFTER and task.task_list is None and task.yearly
    assert other.phase == Phase.BEFORE
    assert not TaskList.objects.filter(name="Na het festival").exists()


def test_quick_add_and_the_form_in_after(client, organiser, edition):
    task_list = TaskList.objects.create(name="Sponsoring")
    client.post(reverse("festival_task_quick_add"), {"title": "Bedankmail sponsors", "fase": "na", "lijst": task_list.pk})
    task = Task.objects.get(title="Bedankmail sponsors")
    assert task.phase == Phase.AFTER and task.yearly and task.task_list is None
    # Het volledige formulier: na afloop staat nooit in een lijst.
    client.post(
        reverse("festival_tasks") + "?fase=na",
        {"title": "Evaluatie", "phase": "na", "task_list": task_list.pk, "priority": "normaal"},
    )
    task = Task.objects.get(title="Evaluatie")
    assert task.phase == Phase.AFTER and task.task_list is None
    # Een taak van vooraf aanpassen zonder het veld: hij blijft van vooraf.
    before = Task.objects.create(edition=edition, title="Podium huren")
    client.post(reverse("festival_task_edit", args=[before.pk]), {"title": "Podium huren", "priority": "hoog"})
    before.refresh_from_db()
    assert before.phase == Phase.BEFORE and before.priority == "hoog"


def test_rider_lines_stay_out_of_the_task_lists(client, organiser, edition):
    from festival.models import Act

    act = Act.objects.create(edition=edition, name="De Band")
    Task.objects.create(edition=edition, act=act, title="Handdoeken", rider_kind="backstage")
    html = client.get(reverse("festival_tasks") + "?toon=alle").content.decode()
    assert "Handdoeken" not in html


def test_nobody_picked_it_up_so_everyone_is_reminded(organiser, edition):
    colleague = make_user("collega")
    give(colleague)
    today = timezone.localdate()
    task = Task.objects.create(edition=edition, phase=Phase.AFTER, title="Factuur Welzijnszorg", due_date=today + timedelta(days=1))
    # Een taak van vooraf zonder eigenaar herinnert niemand (dat bleef zo).
    Task.objects.create(edition=edition, title="Vooraf zonder eigenaar", due_date=today)
    assert notify.send_reminders()["zonder_eigenaar"] == 1
    assert Notification.objects.filter(user=organiser).count() == 1
    assert Notification.objects.filter(user=colleague).count() == 1
    # Eén keer per deadline.
    assert notify.send_reminders()["zonder_eigenaar"] == 0
    # Te laat: nog één keer.
    Task.objects.filter(pk=task.pk).update(due_date=today - timedelta(days=1))
    assert notify.send_reminders()["zonder_eigenaar"] == 1
    # Heeft iemand hem opgepakt, dan alleen die persoon (de gewone herinnering).
    Task.objects.filter(pk=task.pk).update(assignee=colleague, due_date=today - timedelta(days=2))
    assert notify.send_reminders() == {"te_laat": 1, "bijna": 0, "zonder_eigenaar": 0}
