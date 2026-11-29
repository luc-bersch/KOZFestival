"""Takenlijsten met eigen categorieën, snel wisselen en snel toevoegen."""

from datetime import date

import pytest
from django.urls import reverse

from festival import limits, rollover
from festival.conftest import give, make_user
from festival.models import Category, Decision, Edition, Task, TaskList
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

TASKS = "festival_tasks"
LISTS = "festival_task_lists"
QUICK = "festival_task_quick_add"


def page(client, query=""):
    response = client.get(reverse(TASKS) + query)
    assert response.status_code == 200
    return response.content.decode()


@pytest.fixture
def sponsoring(edition):
    """Een lijst met twee categorieën en een paar taken."""
    task_list = TaskList.objects.create(name="Sponsoring", position=1)
    gold = Category.objects.create(name="Hoofdsponsors", task_list=task_list, position=1)
    Category.objects.create(name="Vrienden", task_list=task_list, position=2)
    Task.objects.create(edition=edition, title="Brouwerij bellen", task_list=task_list, category=gold)
    Task.objects.create(edition=edition, title="Brochure nalopen", task_list=task_list)
    Task.objects.create(edition=edition, title="Hekken bestellen")
    return task_list


# --- Lijsten en categorieën maken --------------------------------------------


def test_making_a_list_with_categories(client, organiser):
    response = client.post(reverse(LISTS), {"name": "  Productie ", "description": "Podium en techniek"})
    task_list = TaskList.objects.get()
    assert response["Location"].endswith(f"#lijst-{task_list.pk}")
    assert (task_list.name, task_list.created_by) == ("Productie", organiser)

    add = reverse("festival_list_category_add", args=[task_list.pk])
    for name in ("Podium", "Licht", "  Geluid  "):
        client.post(add, {"name": name})
    client.post(add, {"name": "podium"})  # bestaat al, hoofdletters maken niet uit
    client.post(add, {"name": ""})
    assert list(task_list.categories.values_list("name", flat=True)) == ["Podium", "Licht", "Geluid"]

    html = client.get(reverse(LISTS)).content.decode()
    assert html.index("Podium") < html.index("Licht") < html.index("Geluid")
    assert "Podium en techniek" in html


def test_two_lists_can_use_the_same_category_name(client, organiser):
    first = TaskList.objects.create(name="Sponsoring")
    second = TaskList.objects.create(name="Productie")
    Category.objects.create(name="Overig")  # algemeen
    for task_list in (first, second):
        client.post(reverse("festival_list_category_add", args=[task_list.pk]), {"name": "Overig"})
    assert Category.objects.filter(name="Overig").count() == 3
    assert client.post(reverse(LISTS), {"name": "sponsoring"}).status_code == 200  # dubbele lijstnaam
    assert TaskList.objects.count() == 2


def test_renaming_moving_and_deleting(client, organiser, sponsoring, edition):
    other = TaskList.objects.create(name="Productie", position=2)
    client.post(reverse("festival_task_list_edit", args=[sponsoring.pk]), {"name": "Sponsors", "description": ""})
    sponsoring.refresh_from_db()
    assert sponsoring.name == "Sponsors"

    client.post(reverse("festival_task_list_move", args=[other.pk]), {"richting": "omhoog"})
    assert list(TaskList.objects.values_list("name", flat=True)) == ["Productie", "Sponsors"]
    client.post(reverse("festival_task_list_move", args=[other.pk]), {"richting": "omhoog"})  # staat al bovenaan
    client.post(reverse("festival_task_list_move", args=[other.pk]), {"richting": "onzin"})
    assert TaskList.objects.count() == 2

    friends = Category.objects.get(name="Vrienden")
    client.post(reverse("festival_list_category_move", args=[friends.pk]), {"richting": "omhoog"})
    assert list(sponsoring.categories.values_list("name", flat=True)) == ["Vrienden", "Hoofdsponsors"]
    client.post(reverse("festival_list_category_edit", args=[friends.pk]), {"name": "Vrienden van KOZ"})
    friends.refresh_from_db()
    assert friends.name == "Vrienden van KOZ"

    gold = Category.objects.get(name="Hoofdsponsors")
    confirm = client.get(reverse("festival_list_category_edit", args=[gold.pk])).content.decode()
    assert "1 taak blijven bestaan" in confirm
    client.post(reverse("festival_list_category_delete", args=[gold.pk]))
    assert Task.objects.get(title="Brouwerij bellen").category is None

    # Een lijst weg: de taken blijven, zonder lijst.
    delete = reverse("festival_task_list_delete", args=[sponsoring.pk])
    assert client.get(delete).status_code == 405
    client.post(delete)
    assert not TaskList.objects.filter(pk=sponsoring.pk).exists()
    assert Task.objects.filter(edition=edition, task_list__isnull=True).count() == 3
    assert not Category.objects.filter(name="Vrienden van KOZ").exists()
    event = AuditEvent.objects.get(action="festival.task_list_deleted")
    assert event.details == {"name": "Sponsors", "tasks": 2, "categories": 1}


def test_general_categories_stay_with_the_admin(client, organiser):
    general = Category.objects.create(name="Algemeen ding")
    assert client.get(reverse("festival_list_category_edit", args=[general.pk])).status_code == 404
    assert client.post(reverse("festival_list_category_delete", args=[general.pk])).status_code == 404
    assert Category.objects.filter(pk=general.pk).exists()


# --- Het takenscherm ---------------------------------------------------------


def test_switching_between_lists(client, organiser, sponsoring):
    html = page(client, "?toon=alle")
    chips = html.split('aria-label="Lijst"', 1)[1].split("</div>", 1)[0]
    assert "Alle taken (3)" in chips and "Sponsoring (2)" in chips and "Zonder lijst (1)" in chips
    assert "Brouwerij bellen" in html and "Hekken bestellen" in html
    assert "· Sponsoring" in html  # in het overzicht staat erbij uit welke lijst

    html = page(client, f"?lijst={sponsoring.pk}")
    assert "Brouwerij bellen" in html and "Brochure nalopen" in html and "Hekken bestellen" not in html
    assert f'<a class="chip" href="?lijst={sponsoring.pk}" aria-current="true">' in html

    html = page(client, "?lijst=geen")
    assert "Hekken bestellen" in html and "Brouwerij bellen" not in html
    # Een verzonnen lijst toont gewoon alles.
    assert "Hekken bestellen" in page(client, "?lijst=999&toon=alle")


def test_a_list_opens_as_a_board_per_category(client, organiser, sponsoring):
    html = page(client, f"?lijst={sponsoring.pk}")
    heads = [part.split("<", 1)[0].strip() for part in html.split('class="task-group-head">')[1:]]
    # Elke categorie van de lijst, in de eigen volgorde, ook de lege; dan wat geen categorie heeft.
    assert heads == ["Hoofdsponsors", "Vrienden", "Zonder categorie"]
    assert html.count('placeholder="Taak toevoegen"') == 3
    assert "Per categorie" in html

    # Een categorie die niet meer in gebruik is, verdwijnt van het bord.
    Category.objects.filter(name="Vrienden").update(active=False)
    assert 'class="task-group-head">Vrienden' not in page(client, f"?lijst={sponsoring.pk}")


def test_filtering_on_a_category(client, organiser, sponsoring):
    gold = Category.objects.get(name="Hoofdsponsors")
    html = page(client, f"?lijst={sponsoring.pk}&cat={gold.pk}")
    assert "Brouwerij bellen" in html and "Brochure nalopen" not in html
    chips = html.split('aria-label="Categorie"', 1)[1].split("</div>", 1)[0]
    assert "Alle categorieën" in chips and "Vrienden" in chips and "Zonder categorie" in chips
    assert f"cat={gold.pk}" in chips and 'aria-current="true">Hoofdsponsors' in chips

    html = page(client, f"?lijst={sponsoring.pk}&cat=geen")
    assert "Brochure nalopen" in html and "Brouwerij bellen" not in html
    # Zonder lijst: de categorie staat er met zijn lijst bij.
    assert "Sponsoring · Hoofdsponsors" in page(client, "?toon=alle")
    # Een categorie van een andere lijst of onzin filtert niet.
    assert "Brochure nalopen" in page(client, f"?lijst={sponsoring.pk}&cat=abc")


def test_choices_survive_switching(client, organiser, sponsoring):
    gold = Category.objects.get(name="Hoofdsponsors")
    html = page(client, f"?lijst={sponsoring.pk}&cat={gold.pk}&toon=alle&per=persoon&q=brouw")
    scope = html.split('aria-label="Welke taken"', 1)[1].split("</div>", 1)[0]
    for part in (f"lijst={sponsoring.pk}", f"cat={gold.pk}", "per=persoon", "q=brouw"):
        assert part in scope
    assert 'name="lijst"' in html and 'name="cat"' in html  # zoeken blijft binnen de keuze
    # Wisselen van lijst begint schoon.
    lists = html.split('aria-label="Lijst"', 1)[1].split("</div>", 1)[0]
    assert "cat=" not in lists and "q=" not in lists


def test_search_and_done_stay_inside_the_list(client, organiser, sponsoring, edition):
    Task.objects.create(edition=edition, title="Brouwerij elders", status="klaar", task_list=None)
    Task.objects.filter(title="Brouwerij bellen").update(status="klaar")
    html = page(client, f"?lijst={sponsoring.pk}&toon=klaar")
    assert "Brouwerij bellen" in html and "Brouwerij elders" not in html
    assert 'placeholder="Taak toevoegen"' not in html  # bij Klaar typ je geen nieuwe taken
    html = page(client, f"?lijst={sponsoring.pk}&q=brochure")
    assert "Brochure nalopen" in html and "Hekken" not in html


# --- Snel toevoegen ----------------------------------------------------------


def test_typing_a_task_under_a_category(client, organiser, sponsoring):
    friends = Category.objects.get(name="Vrienden")
    back = reverse(TASKS) + f"?lijst={sponsoring.pk}"
    response = client.post(
        reverse(QUICK), {"title": "  Bakker   vragen ", "lijst": sponsoring.pk, "cat": friends.pk, "next": back}
    )
    assert response["Location"] == back
    task = Task.objects.get(title="Bakker vragen")
    assert (task.task_list, task.category, task.assignee, task.created_by) == (sponsoring, friends, None, organiser)
    assert task.events.filter(text="Taak aangemaakt").exists()

    # In "Van mij" is de taak voor jezelf, anders zou hij uit beeld verdwijnen.
    client.post(reverse(QUICK), {"title": "Zelf doen", "lijst": sponsoring.pk, "toon": "mij"})
    assert Task.objects.get(title="Zelf doen").assignee == organiser


def test_quick_add_is_forgiving_and_safe(client, organiser, sponsoring, edition, monkeypatch):
    other = TaskList.objects.create(name="Productie")
    friends = Category.objects.get(name="Vrienden")
    # De categorie bepaalt de lijst.
    client.post(reverse(QUICK), {"title": "Verdwaald", "lijst": other.pk, "cat": friends.pk})
    assert Task.objects.get(title="Verdwaald").task_list == sponsoring
    # Onzin in lijst of categorie: de taak komt er, zonder.
    client.post(reverse(QUICK), {"title": "Los", "lijst": "abc", "cat": "99999999999999999999"})
    assert (Task.objects.get(title="Los").task_list, Task.objects.get(title="Los").category) == (None, None)
    # Leeg, of alleen spaties: niets.
    before = Task.objects.count()
    client.post(reverse(QUICK), {"title": "   "})
    assert Task.objects.count() == before
    # Te lang wordt afgekapt, tekst wordt nooit opmaak.
    client.post(reverse(QUICK), {"title": "<script>alert(1)</script>" + "x" * 300})
    long = Task.objects.get(title__startswith="<script>")
    assert len(long.title) == 160 and "<script>alert" not in page(client, "?toon=alle")
    # Niet naar een andere site, alleen via POST, en met een plafond.
    assert client.post(reverse(QUICK), {"title": "X", "next": "https://example.org/"})["Location"] == reverse(TASKS)
    assert client.get(reverse(QUICK)).status_code == 405
    monkeypatch.setattr(limits, "MAX_TASKS_PER_EDITION", Task.objects.filter(edition=edition).count())
    client.post(reverse(QUICK), {"title": "Te veel"})
    assert not Task.objects.filter(title="Te veel").exists()


# --- Het gewone formulier ----------------------------------------------------


def test_the_form_offers_lists_and_their_categories(client, organiser, sponsoring):
    Category.objects.create(name="Algemeen ding")
    html = page(client, f"?lijst={sponsoring.pk}")
    form = html.split("Taak toevoegen</h2>", 1)[1].split("</form>", 1)[0]
    assert f'<option value="{sponsoring.pk}" selected>Sponsoring</option>' in form  # de lijst waar je in zit
    assert "Sponsoring · Hoofdsponsors" in form and ">Algemeen ding<" in form

    # Een categorie van een lijst zet de taak in die lijst, wat er ook gekozen was.
    other = TaskList.objects.create(name="Productie")
    gold = Category.objects.get(name="Hoofdsponsors")
    client.post(
        reverse(TASKS), {"title": "Via formulier", "priority": "normaal", "task_list": other.pk, "category": gold.pk}
    )
    assert Task.objects.get(title="Via formulier").task_list == sponsoring


def test_moving_a_task_to_another_list_is_logged(client, organiser, sponsoring):
    other = TaskList.objects.create(name="Productie")
    task = Task.objects.get(title="Brochure nalopen")
    client.post(
        reverse("festival_task_edit", args=[task.pk]),
        {"title": task.title, "priority": task.priority, "task_list": other.pk},
    )
    task.refresh_from_db()
    assert task.task_list == other and task.events.filter(text="Lijst: Productie").exists()
    assert "Productie" in client.get(reverse("festival_task", args=[task.pk])).content.decode()


def test_decisions_only_use_general_categories(client, organiser, sponsoring, edition):
    general = Category.objects.create(name="Algemeen ding")
    gold = Category.objects.get(name="Hoofdsponsors")
    html = client.get(reverse("festival_decisions")).content.decode()
    assert "Algemeen ding" in html and "Hoofdsponsors" not in html
    data = {"title": "Besluit", "text": "Tekst", "decided_on": "2027-01-01"}
    assert client.post(reverse("festival_decisions"), {**data, "category": gold.pk}).status_code == 200
    client.post(reverse("festival_decisions"), {**data, "category": general.pk})
    assert Decision.objects.get().category == general


# --- Verder ------------------------------------------------------------------


def test_yearly_tasks_keep_their_list(organiser, sponsoring, edition):
    gold = Category.objects.get(name="Hoofdsponsors")
    Task.objects.filter(title="Brouwerij bellen").update(yearly=True, due_date=date(2027, 4, 1))
    Edition.objects.update(is_current=False)
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    rollover.copy_yearly_tasks(new, organiser)
    copy = Task.objects.get(edition=new)
    assert (copy.task_list, copy.category) == (sponsoring, gold)


def test_only_the_organisation_manages_lists(client, sponsoring):
    gold = Category.objects.get(name="Hoofdsponsors")
    user = make_user("bouwer")
    give(user, "opbouw")
    client.force_login(user)
    for name, args in (
        (LISTS, []),
        ("festival_task_list_edit", [sponsoring.pk]),
        ("festival_list_category_edit", [gold.pk]),
    ):
        assert client.get(reverse(name, args=args)).status_code == 403
    for name, args in (
        (QUICK, []),
        (LISTS, []),
        ("festival_task_list_delete", [sponsoring.pk]),
        ("festival_task_list_move", [sponsoring.pk]),
        ("festival_list_category_add", [sponsoring.pk]),
        ("festival_list_category_delete", [gold.pk]),
        ("festival_list_category_move", [gold.pk]),
    ):
        assert client.post(reverse(name, args=args), {"title": "x", "name": "x"}).status_code == 403
    assert TaskList.objects.count() == 1 and sponsoring.categories.count() == 2 and Task.objects.count() == 3


def test_ceilings_and_escaping(client, organiser, monkeypatch):
    monkeypatch.setattr(limits, "MAX_TASK_LISTS", 1)
    monkeypatch.setattr(limits, "MAX_CATEGORIES_PER_LIST", 1)
    evil = '<script>alert("x")</script>'
    client.post(reverse(LISTS), {"name": evil, "description": evil})
    client.post(reverse(LISTS), {"name": "Tweede"})
    task_list = TaskList.objects.get()
    for name in (evil, "Tweede"):
        client.post(reverse("festival_list_category_add", args=[task_list.pk]), {"name": name})
    assert task_list.categories.count() == 1
    for url in (reverse(LISTS), reverse(TASKS) + f"?lijst={task_list.pk}"):
        html = client.get(url).content.decode()
        assert "<script>alert" not in html and "&lt;script&gt;" in html, url


def test_without_lists_the_screen_points_the_way(client, organiser, edition):
    Task.objects.create(edition=edition, title="Losse taak", assignee=organiser)
    html = page(client)
    assert "Losse taak" in html and "lijsten en categorieën" in html
    assert "Zonder lijst" not in html  # zonder lijsten is dat geen zinnige keuze
    assert 'placeholder="Typ een taak en druk op Enter"' in html
    assert "Nog geen lijsten" in client.get(reverse(LISTS)).content.decode()


def test_lists_page_keeps_the_chosen_order(client, organiser, edition):
    TaskList.objects.create(name="Zeker eerst", position=1)
    TaskList.objects.create(name="Alfabetisch eerder", position=2)
    html = client.get(reverse(LISTS)).content.decode()
    assert html.index("Zeker eerst") < html.index("Alfabetisch eerder")
