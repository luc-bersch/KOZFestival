"""Jaarlijkse taken naar een nieuwe editie, en het startscherm Mijn week."""

from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from festival import rollover
from festival.models import (
    Decision,
    Edition,
    EventDay,
    Subtask,
    Task,
    TaskAttachment,
    TaskEvent,
)
from festival.tests import edition, make_user, organiser  # noqa: F401 (fixtures)

pytestmark = pytest.mark.django_db


@pytest.fixture
def yearly(organiser, edition):  # noqa: F811
    """Een jaarlijkse taak in 2027: 14 dagen voor de eerste showdag."""
    EventDay.objects.create(edition=edition, name="Cantus", date=date(2027, 5, 6))
    saturday = EventDay.objects.create(edition=edition, name="Zaterdag", date=date(2027, 5, 8))
    task = Task.objects.create(
        edition=edition,
        title="Hekken bestellen",
        description="Bij dezelfde leverancier.",
        assignee=organiser,
        priority="hoog",
        yearly=True,
        due_date=date(2027, 4, 22),
        event_day=saturday,
        status="klaar",
    )
    Subtask.objects.create(task=task, title="Offerte", done=True, done_by=organiser)
    TaskAttachment.objects.create(task=task, kind="pdf", name="plan.pdf", data=b"%PDF-1", size=6)
    TaskEvent.objects.create(task=task, kind="reactie", text="Oud gesprek", actor=organiser)
    Task.objects.create(edition=edition, title="Eenmalig ding", due_date=date(2027, 4, 1))
    return task


def test_copy_takes_content_but_not_history(organiser, yearly):  # noqa: F811
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    assert rollover.copy_yearly_tasks(new, organiser) == 1
    copy = Task.objects.get(edition=new)
    assert (copy.title, copy.description, copy.priority) == (
        "Hekken bestellen", "Bij dezelfde leverancier.", "hoog",
    )
    assert copy.assignee == organiser and copy.yearly and copy.source_task == yearly
    assert copy.status == Task.Status.OPEN and copy.completed_at is None
    step = copy.subtasks.get()
    assert step.title == "Offerte" and not step.done and step.done_by is None
    assert copy.attachments.get().name == "plan.pdf"
    assert not copy.events.filter(kind="reactie").exists()
    assert "overgenomen uit KOZ 2027" in copy.events.get().text

    # Nog geen showdag in 2028: voorlopig een jaar later, zonder eventdag.
    assert copy.due_date == date(2028, 4, 22) and copy.due_shift_pending
    assert copy.event_day is None

    # Nogmaals overnemen levert niets dubbels op.
    assert rollover.copy_yearly_tasks(new, organiser) == 0
    assert Task.objects.filter(edition=new).count() == 1


def test_deadline_and_day_follow_the_new_festival_date(organiser, yearly):  # noqa: F811
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    rollover.copy_yearly_tasks(new, organiser)

    # Een opbouwdag is geen anker: de deadline blijft voorlopig.
    build = EventDay.objects.create(edition=new, name="Opbouw", date=date(2028, 5, 20), kind="opbouw")
    assert rollover.day_added(build) == {"gekoppeld": 0, "verschoven": 0}

    # 2027: Cantus 6 mei is de eerste showdag. 2028: 25 mei, dus 385 dagen later.
    rollover.day_added(EventDay.objects.create(edition=new, name="Cantus", date=date(2028, 5, 25)))
    copy = Task.objects.get(edition=new)
    assert copy.due_date == date(2027, 4, 22) + timedelta(days=385)
    assert not copy.due_shift_pending and copy.event_day is None

    saturday = EventDay.objects.create(edition=new, name="zaterdag", date=date(2028, 5, 27))
    assert rollover.day_added(saturday)["gekoppeld"] == 1
    copy.refresh_from_db()
    assert copy.event_day == saturday


def test_days_known_up_front_shift_immediately(organiser, yearly):  # noqa: F811
    new = Edition.objects.create(name="KOZ 2028")
    EventDay.objects.create(edition=new, name="Zaterdag", date=date(2028, 5, 27))
    rollover.copy_yearly_tasks(new, organiser)
    copy = Task.objects.get(edition=new)
    # Ankers: 6 mei 2027 en 27 mei 2028.
    assert copy.due_date == date(2027, 4, 22) + (date(2028, 5, 27) - date(2027, 5, 6))
    assert not copy.due_shift_pending and copy.event_day.name == "Zaterdag"


def test_a_deadline_someone_changed_is_left_alone(organiser, yearly):  # noqa: F811
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    rollover.copy_yearly_tasks(new, organiser)
    copy = Task.objects.get(edition=new)
    copy.due_date = date(2028, 3, 1)
    copy.save()
    rollover.day_added(EventDay.objects.create(edition=new, name="Cantus", date=date(2028, 5, 25)))
    copy.refresh_from_db()
    assert copy.due_date == date(2028, 3, 1) and not copy.due_shift_pending


def test_the_chain_continues_the_year_after(organiser, yearly):  # noqa: F811
    second = Edition.objects.create(name="KOZ 2028", is_current=True)
    rollover.copy_yearly_tasks(second, organiser)
    third = Edition.objects.create(name="KOZ 2029", is_current=True)
    assert rollover.copy_yearly_tasks(third, organiser) == 1
    assert Task.objects.get(edition=third).source_task.edition == second


def test_new_current_edition_copies_through_the_setup_screen(client, yearly):  # noqa: F811
    admin = make_user("baas", is_admin=True)
    client.force_login(admin)
    response = client.post(
        reverse("festival_setup"),
        {"action": "edition", "editie-name": "KOZ 2028", "editie-is_current": "on"},
        follow=True,
    )
    assert "1 jaarlijkse taak overgenomen" in response.content.decode()
    new = Edition.objects.get(name="KOZ 2028")
    assert Task.objects.get(edition=new).created_by == admin

    # Een taak die daarna in het oude jaar jaarlijks wordt, staat klaar om over te nemen.
    late = Task.objects.get(title="Eenmalig ding")
    late.yearly = True
    late.save()
    assert "1 jaarlijkse taak nog niet in KOZ 2028" in client.get(reverse("festival_setup")).content.decode()
    client.post(reverse("festival_setup"), {"action": "yearly"})
    assert Task.objects.filter(edition=new).count() == 2

    client.post(
        reverse("festival_setup"),
        {"action": "day", "dag-name": "Cantus", "dag-date": "2028-05-25", "dag-kind": "show"},
    )
    assert not Task.objects.filter(edition=new, due_shift_pending=True).exists()


def test_yearly_checkbox_in_the_form_and_the_log(client, organiser, edition):  # noqa: F811
    client.post(
        reverse("festival_tasks"),
        {"title": "Vergunning aanvragen", "priority": "normaal", "yearly": "on"},
    )
    task = Task.objects.get()
    assert task.yearly
    assert "Jaarlijks" in client.get(reverse("festival_task", args=[task.pk])).content.decode()
    client.post(
        reverse("festival_task_edit", args=[task.pk]),
        {"title": task.title, "priority": "normaal"},
    )
    task.refresh_from_db()
    assert not task.yearly
    assert task.events.filter(text="Niet meer jaarlijks").exists()


def test_my_week(client, organiser, edition):  # noqa: F811
    today = timezone.localdate()
    make = lambda title, **kw: Task.objects.create(edition=edition, title=title, **kw)  # noqa: E731
    make("Achterstallig", assignee=organiser, due_date=today - timedelta(days=3))
    make("Overmorgen", assignee=organiser, due_date=today + timedelta(days=2))
    make("Loopt al", assignee=organiser, status="bezig")
    make("Volgende maand", assignee=organiser, due_date=today + timedelta(days=40))
    make("Al af", assignee=organiser, due_date=today, status="klaar")
    make("Van niemand")
    EventDay.objects.create(edition=edition, name="Zaterdag", date=today + timedelta(days=12))
    Decision.objects.create(edition=edition, title="Bierprijs", text="Blijft gelijk.")

    page = client.get(reverse("festival_home")).content.decode()
    assert page.index("Te laat") < page.index("Achterstallig") < page.index("Deze week")
    assert page.index("Deze week") < page.index("Overmorgen") < page.index("Mee bezig") < page.index("Loopt al")
    assert "Volgende maand" not in page and "Al af" not in page
    assert "En nog 1 taak voor later" in page
    assert "1 taak zonder verantwoordelijke" in page
    assert "Nog 12 dagen tot Zaterdag" in page and "Bierprijs" in page

    client.force_login(make_user("buitenstaander"))
    assert client.get(reverse("festival_home")).status_code == 403


def test_my_week_when_there_is_nothing_to_do(client, organiser, edition):  # noqa: F811
    page = client.get(reverse("festival_home")).content.decode()
    assert "Niets dat deze week af moet" in page
