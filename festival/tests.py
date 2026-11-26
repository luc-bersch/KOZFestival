from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from festival.models import Decision, Edition, EventDay, OrgMember, Task
from uren.models import User

pytestmark = pytest.mark.django_db


def make_user(username, **extra):
    return User.objects.create_user(
        username=username,
        password="een-lang-testwachtwoord",
        full_name=username.title(),
        status=User.Status.ACTIVE,
        **extra,
    )


@pytest.fixture
def edition():
    return Edition.objects.get(is_current=True)


@pytest.fixture
def organiser(client):
    user = make_user("orga")
    OrgMember.objects.create(user=user)
    client.force_login(user)
    return user


def test_seed_gives_a_current_edition_and_categories(edition):
    assert edition.name == "KOZ 2027"
    assert edition.tasks.count() == 0


def test_volunteer_without_membership_is_refused(client):
    client.force_login(make_user("vrijwilliger"))
    for name in ("festival_tasks", "festival_decisions", "festival_setup"):
        assert client.get(reverse(name)).status_code == 403


def test_organiser_sees_tasks_but_not_setup(client, organiser):
    assert client.get(reverse("festival_tasks")).status_code == 200
    assert client.get(reverse("festival_decisions")).status_code == 200
    assert client.get(reverse("festival_setup")).status_code == 403


def test_anonymous_is_sent_to_login(client):
    response = client.get(reverse("festival_tasks"))
    assert response.status_code == 302
    assert "/inloggen/" in response["Location"]


def test_create_task_and_tick_it_off(client, organiser, edition):
    day = EventDay.objects.create(edition=edition, name="Zaterdag", date=date(2027, 6, 12))
    response = client.post(
        reverse("festival_tasks"),
        {"title": "Hekken bestellen", "assignee": organiser.pk, "event_day": day.pk, "priority": "normaal"},
    )
    assert response.status_code == 302
    task = Task.objects.get()
    assert (task.edition, task.created_by, task.event_day) == (edition, organiser, day)

    page = client.get(reverse("festival_tasks")).content.decode()
    assert "Hekken bestellen" in page

    client.post(reverse("festival_task_status", args=[task.pk]), {"status": "klaar"})
    task.refresh_from_db()
    assert task.is_done and task.completed_by == organiser and task.completed_at

    # De rij zelf, niet de titel: die staat ook in de melding "Klaar: …".
    row = f'href="{reverse("festival_task", args=[task.pk])}"'
    assert row not in client.get(reverse("festival_tasks")).content.decode()
    assert row in client.get(reverse("festival_tasks") + "?toon=klaar").content.decode()

    client.post(reverse("festival_task_status", args=[task.pk]), {"status": "open"})
    task.refresh_from_db()
    assert not task.is_done and task.completed_by is None and task.completed_at is None


def test_overdue_and_groupings(client, organiser, edition):
    today = timezone.localdate()
    Task.objects.create(
        edition=edition, title="Te laat ding", assignee=organiser,
        due_date=today - timedelta(days=2),
    )
    Task.objects.create(edition=edition, title="Van een ander")
    for grouping in ("datum", "categorie", "dag", "persoon"):
        page = client.get(
            reverse("festival_tasks") + f"?toon=alle&per={grouping}"
        ).content.decode()
        assert "Te laat ding" in page and "Van een ander" in page
    mine = client.get(reverse("festival_tasks")).content.decode()
    assert "Te laat" in mine and "Van een ander" not in mine


def test_status_rejects_unknown_value_and_foreign_redirect(client, organiser, edition):
    task = Task.objects.create(edition=edition, title="Taak")
    response = client.post(
        reverse("festival_task_status", args=[task.pk]),
        {"status": "weg", "next": "https://example.org/"},
    )
    task.refresh_from_db()
    assert task.status == Task.Status.OPEN
    assert response["Location"] == reverse("festival_tasks")


def test_decision_create_search_and_edit_trail(client, organiser, edition):
    day = EventDay.objects.create(edition=edition, name="Vrijdag", date=date(2027, 6, 11))
    client.post(
        reverse("festival_decisions"),
        {
            "title": "Openingstijden",
            "text": "Terrein open om 19:00, muziek tot 01:00.",
            "decided_on": "2026-11-26",
            "event_day": day.pk,
        },
    )
    decision = Decision.objects.get()
    assert decision.created_by == organiser and decision.updated_at is None

    assert "Openingstijden" in client.get(
        reverse("festival_decisions") + "?q=muziek"
    ).content.decode()
    assert "Openingstijden" not in client.get(
        reverse("festival_decisions") + "?q=parkeren"
    ).content.decode()

    client.post(
        reverse("festival_decision_edit", args=[decision.pk]),
        {
            "title": "Openingstijden",
            "text": "Terrein open om 18:30.",
            "decided_on": "2026-11-26",
            "event_day": day.pk,
        },
    )
    decision.refresh_from_db()
    assert decision.text == "Terrein open om 18:30."
    assert decision.updated_by == organiser and decision.updated_at


def test_admin_manages_days_and_members(client, edition):
    admin = make_user("baas", is_admin=True)
    client.force_login(admin)
    assert client.get(reverse("festival_tasks")).status_code == 200

    client.post(
        reverse("festival_setup"),
        {"action": "day", "dag-name": "Opbouw dinsdag", "dag-date": "2027-06-08", "dag-kind": "opbouw"},
    )
    day = EventDay.objects.get()
    assert day.edition == edition and day.kind == "opbouw"

    duplicate = client.post(
        reverse("festival_setup"),
        {"action": "day", "dag-name": "opbouw DINSDAG", "dag-date": "2027-06-09", "dag-kind": "opbouw"},
    )
    assert duplicate.status_code == 200 and EventDay.objects.count() == 1

    helper = make_user("helper")
    client.post(reverse("festival_setup"), {"action": "member", "lid-user": helper.pk})
    assert OrgMember.objects.filter(user=helper, added_by=admin).exists()
    client.post(reverse("festival_member_remove", args=[helper.pk]))
    assert not OrgMember.objects.filter(user=helper).exists()


def test_only_one_current_edition(edition):
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    edition.refresh_from_db()
    assert new.is_current and not edition.is_current
    assert Edition.current() == new
