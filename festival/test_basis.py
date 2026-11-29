from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from festival.models import Decision, Edition, EventDay, ModuleAccess, Task
from festival.conftest import give, make_user

pytestmark = pytest.mark.django_db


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


def test_admin_manages_days_and_sees_members(client, edition):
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

    # Wie bij de organisatie hoort, regel je alleen onder Crew (met de
    # toestelbevestiging die daar geldt); Inrichting toont de lijst en neemt
    # geen wijzigingen aan.
    helper = make_user("helper")
    give(helper)
    page = client.get(reverse("festival_setup")).content.decode()
    assert reverse("account_detail", args=[helper.pk]) in page
    client.post(reverse("festival_setup"), {"action": "member", "lid-user": make_user("nieuw").pk})
    assert ModuleAccess.objects.count() == 1


def test_only_one_current_edition(edition):
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    edition.refresh_from_db()
    assert new.is_current and not edition.is_current
    assert Edition.current() == new


def test_edit_screens_open_when_someone_is_linked(client, organiser, edition):
    """Een taak, lijst, band, draaiboekregel of contact waar iemand aan hangt,
    moet gewoon aan te passen zijn. Ook als die persoon de module kwijt is:
    die blijft dan kiesbaar en verdwijnt niet bij het opslaan."""
    from datetime import date, time

    from festival.conftest import make_user
    from festival.models import Act, BuildList, Contact, EventDay, RunItem, Task

    gone = make_user("vertrokken")  # heeft geen enkele module (meer)
    day = EventDay.objects.create(edition=edition, name="Testdag", date=date(2027, 5, 8))
    for person in (organiser, gone):
        pages = {
            "festival_task_edit": Task.objects.create(edition=edition, title="Taak", assignee=person),
            "festival_build_list_edit": BuildList.objects.create(edition=edition, title="Lijst", lead=person),
            "festival_act_edit": Act.objects.create(edition=edition, name="Band", host=person),
            "festival_run_item_edit": RunItem.objects.create(
                edition=edition, event_day=day, start_time=time(12, 0), title="Regel", owner=person
            ),
            "festival_contact_edit": Contact.objects.create(name="Contact", owner=person),
        }
        for name, item in pages.items():
            response = client.get(reverse(name, args=[item.pk]))
            assert response.status_code == 200, name
            assert f'<option value="{person.pk}" selected>' in response.content.decode(), name


def test_add_and_edit_forms_on_one_page_have_their_own_field_ids(client, organiser, edition):
    """Het toevoegformulier en het aanpasvenster staan samen op één pagina.
    Delen ze id's, dan zet een tik op een label het verkeerde veld om."""
    from festival.models import Contact, Task

    task = Task.objects.create(edition=edition, title="Taak")
    Contact.objects.create(name="Contact")
    for name in ("festival_tasks", "festival_decisions", "festival_contacts", "festival_runsheet"):
        html = client.get(reverse(name)).content.decode()
        assert ' id="id_' not in html, name
    html = client.get(reverse("festival_task", args=[task.pk])).content.decode()
    assert 'id="stap-title"' in html and 'id="id_title"' not in html
    edit = client.get(reverse("festival_contact_edit", args=[Contact.objects.get().pk])).content.decode()
    assert 'id="id_on_day"' in edit


def test_search_survives_odd_input(client, organiser, edition):
    for name in ("festival_tasks", "festival_decisions", "festival_contacts"):
        for query in ("%00", "a" * 5000, "%FF%FE", "'; DROP TABLE x; --"):
            assert client.get(reverse(name) + "?q=" + query).status_code == 200, (name, query)
