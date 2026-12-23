"""Een taak toewijzen met één keuze in de lijst (festival_task_assign) en
meteen bij het intikken van een nieuwe taak."""

import pytest
from django.urls import reverse

from festival.conftest import give, make_user
from festival.models import Decision, Meeting, Task, TaskEvent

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


def test_the_tasks_nobody_has_are_one_tap_away(client, organiser, edition):
    Task.objects.create(edition=edition, title="Zonder eigenaar")
    Task.objects.create(edition=edition, title="Van iemand", assignee=organiser)
    page = client.get(reverse("festival_tasks") + "?toon=niemand").content.decode()
    assert "Nog niemand (1)" in page and "Zonder eigenaar" in page and "Van iemand" not in page


def test_actions_and_decisions_are_typed_on_the_meeting_page(client, organiser, second_organiser, edition):
    meeting = Meeting.objects.create(edition=edition, title="Kernteam", held_on="2027-01-12", created_by=organiser)
    url = reverse("festival_meeting", args=[meeting.pk])
    page = client.get(url).content.decode()
    assert 'name="overleg"' in page and reverse("festival_meeting_decision_add", args=[meeting.pk]) in page
    data = {"title": "Hekken bestellen", "wie": second_organiser.pk, "overleg": meeting.pk, "next": url + "#acties"}
    assert client.post(reverse("festival_task_quick_add"), data).url == url + "#acties"
    task = Task.objects.get()
    assert task.meeting == meeting and task.assignee == second_organiser
    add = reverse("festival_meeting_decision_add", args=[meeting.pk])
    assert client.get(add).status_code == 405
    assert client.post(add, {"title": "Entree", "text": "Blijft gratis"}).url == url + "#besluiten"
    client.post(add, {"title": "Alleen een onderwerp"})
    client.post(add, {"title": "  "})
    assert [(d.title, d.text, str(d.decided_on), d.meeting_id) for d in Decision.objects.order_by("pk")] == [
        ("Entree", "Blijft gratis", "2027-01-12", meeting.pk),
        ("Alleen een onderwerp", "Alleen een onderwerp", "2027-01-12", meeting.pk),
    ]
    page = client.get(url).content.decode()
    assert "Hekken bestellen" in page and "Blijft gratis" in page


def test_a_build_line_is_edited_in_place(client, organiser, edition):
    from festival.models import BuildItem, BuildList

    build_list = BuildList.objects.create(edition=edition, title="Bar")
    item = BuildItem.objects.create(build_list=build_list, kind=BuildItem.Kind.values[0], text="Tapinstalatie", position=1)
    url = reverse("festival_build_item_edit", args=[item.pk])
    assert url in client.get(reverse("festival_build_list", args=[build_list.pk])).content.decode()
    assert "Tapinstalatie" in client.get(url).content.decode()
    data = {"kind": item.kind, "text": "Tapinstallatie", "amount": "2 stuks", "note": ""}
    response = client.post(url, data)
    assert response.url.endswith(f"#regel-{item.pk}")
    item.refresh_from_db()
    assert (item.text, item.amount) == ("Tapinstallatie", "2 stuks")


def test_an_act_edited_from_the_run_sheet_returns_there(client, organiser, edition):
    from festival.models import Act

    act = Act.objects.create(edition=edition, name="De Band")
    url = reverse("festival_act_edit", args=[act.pk])
    sheet = reverse("festival_runsheet") + "?soort=programma"
    response = client.get(url + "?next=" + sheet)
    assert 'name="next"' in response.content.decode()
    form = response.context["form"]
    fields = {name: form[name].value() for name in form.fields if form[name].value() not in (None, "", False)}
    assert client.post(url, {**fields, "next": sheet}).url == sheet
    assert client.post(url, {**fields, "next": "https://elders.example/"}).url == reverse("festival_runsheet")
    assert "elders.example" not in client.get(url + "?next=https://elders.example/").content.decode()
    assert "javascript" not in client.get(url + "?next=javascript:alert(1)").content.decode().split("<main")[1].split("</main")[0]


def test_a_talk_starts_from_the_contact(client, organiser, edition):
    from festival.models import Contact

    contact = Contact.objects.create(name="Stagebouwer BV")
    page = client.get(reverse("festival_contact_edit", args=[contact.pk])).content.decode()
    link = reverse("festival_meetings") + f"?contact={contact.pk}"
    assert link in page
    form = client.get(link).context["form"]
    assert form["contact"].value() == contact.pk and form["kind"].value() == "gesprek"
    assert form["title"].value() == "Gesprek met Stagebouwer BV"


def test_a_new_contact_needs_only_a_few_fields(client, organiser, edition):
    page = client.get(reverse("festival_contacts")).content.decode()
    assert "Meer velden" in page
    assert page.index('name="phone"') < page.index("Meer velden") < page.index('name="website"')


def test_start_says_what_is_waiting(client, organiser, edition):
    Task.objects.create(edition=edition, title="Van mij", assignee=organiser)
    Task.objects.create(edition=edition, title="Van niemand")
    page = client.get(reverse("festival_backstage_start")).content.decode()
    assert "1 open voor jou · 1 nog niemand" in page


def test_a_task_carries_a_contact_you_can_ask(client, organiser, edition):
    from festival import task_ask as ask
    from festival.models import Contact

    contact = Contact.objects.create(name="Tentenbouwer BV", person="Jan Jansen", phone="06 1234 5678", email="jan@tent.example")
    task = Task.objects.create(edition=edition, title="Tent & vloer regelen", contact=contact)
    page = client.get(reverse("festival_task", args=[task.pk])).content.decode()
    assert "https://wa.me/31612345678?text=Hoi%20Jan%2C%20vraag%20over%20%27Tent%20%26%20vloer%20regelen%27" in page
    assert "tel:+31612345678" in page and "mailto:jan@tent.example?subject=" in page
    # Zonder contact kies je in WhatsApp zelf aan wie.
    bare = Task.objects.create(edition=edition, title="Los")
    page = client.get(reverse("festival_task", args=[bare.pk])).content.decode()
    assert "https://wa.me/?text=Vraag%20over%20%27Los%27" in page and "tel:" not in page
    assert ask.wa_number("+31 6 1234 5678") == "31612345678"
    assert ask.wa_number("0031612345678") == "31612345678"
    assert ask.wa_number("toestel 12") == "" and ask.wa_number("") == ""
    assert ask.wa_number("+31 (0)6 1234 5678") == "31612345678"
    # Een buitenlands nummer zonder landcode raden we niet.
    assert ask.wa_number("0151 23456789") == ""
    assert ask.wa_number("+32 475 12 34 56") == "32475123456"


def test_the_contact_is_chosen_on_the_task_form(client, organiser, edition):
    from festival.models import Contact

    contact = Contact.objects.create(name="Gemeente")
    task = Task.objects.create(edition=edition, title="Vergunning")
    url = reverse("festival_task_edit", args=[task.pk])
    form = client.get(url).context["form"]
    data = {name: form[name].value() for name in form.fields if form[name].value() not in (None, "", False)}
    assert client.post(url, {**data, "contact": contact.pk}).status_code == 302
    task.refresh_from_db()
    assert task.contact == contact
    contact.delete()
    task.refresh_from_db()
    assert task.contact is None


def test_new_write_routes_only_take_post(client, organiser, edition):
    from bezoekers.models import InfoBlock
    from festival.models import Meeting

    meeting = Meeting.objects.create(edition=edition, title="Overleg", held_on="2027-01-05")
    block = InfoBlock.objects.create(edition=edition, title="Tekst", body="x")
    assert client.get(reverse("festival_meeting_decision_add", args=[meeting.pk])).status_code == 405
    assert client.get(reverse("bezoekers_info_visible", args=[block.pk])).status_code == 405
