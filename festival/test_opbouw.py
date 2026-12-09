"""Opbouwlijsten: klaarzetten door de organisatie, afvinken door de ploeg."""

from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from festival import rollover
from festival.conftest import give, make_user
from festival.models import BuildAttachment, BuildItem, BuildList, Edition, EventDay

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4 tekening"


@pytest.fixture
def build_list(organiser, edition):
    day = EventDay.objects.create(
        edition=edition, name="Opbouw dinsdag", date=date(2027, 5, 4), kind="opbouw"
    )
    build = BuildList.objects.create(
        edition=edition, title="Mainstage", event_day=day, created_by=organiser
    )
    BuildItem.objects.create(build_list=build, kind="nodig", text="Bouwhekken", amount="40 stuks")
    BuildItem.objects.create(build_list=build, kind="doen", text="Vloer leggen")
    return build


@pytest.fixture
def crew(client):
    """Iemand van de opbouwploeg: alleen de module Opbouw."""
    user = make_user("bouwer", is_volunteer=True)
    give(user, "opbouw")
    client.force_login(user)
    return user


def page(client, name, *args):
    response = client.get(reverse(name, args=args))
    assert response.status_code == 200
    return response.content.decode()


def test_organiser_creates_a_list_and_adds_rows(client, organiser, edition):
    response = client.post(
        reverse("festival_build_lists"), {"title": "Entree", "yearly": "on"}
    )
    build = BuildList.objects.get()
    assert response["Location"] == reverse("festival_build_list", args=[build.pk])
    assert (build.edition, build.created_by, build.yearly) == (edition, organiser, True)

    add = reverse("festival_build_item_add", args=[build.pk])
    client.post(add, {"kind": "nodig", "text": "Kassa", "amount": "2"})
    client.post(add, {"kind": "doen", "text": "Tent opzetten", "note": "Haringen in de bus"})
    client.post(add, {"kind": "doen", "text": "   "})
    assert list(build.items.values_list("kind", "text")) == [
        ("doen", "Tent opzetten"), ("nodig", "Kassa"),
    ]
    html = page(client, "festival_build_list", build.pk)
    assert "Wat is er nodig" in html and "Wat moet er gebeuren" in html
    assert "Haringen in de bus" in html and "0 van 2 afgevinkt" in html


def test_crew_sees_and_ticks_but_cannot_change_the_list(client, build_list, crew):
    html = page(client, "festival_build_lists")
    assert "Mainstage" in html and "0 van 2 afgevinkt" in html
    # Geen knop om een lijst te maken, en geen tabbladen van de organisatie.
    assert "Opbouwlijst toevoegen" not in html and reverse("festival_tasks") not in html

    item = build_list.items.get(text="Vloer leggen")
    response = client.post(reverse("festival_build_item_toggle", args=[item.pk]))
    assert response["Location"].endswith(f"#regel-{item.pk}")
    item.refresh_from_db()
    assert item.done and item.done_by == crew and item.done_at

    html = page(client, "festival_build_list", build_list.pk)
    assert "1 van 2 afgevinkt" in html
    assert "Regel toevoegen" not in html and "Verwijder regel" not in html

    client.post(reverse("festival_build_item_toggle", args=[item.pk]))
    item.refresh_from_db()
    assert not item.done and item.done_by is None and item.done_at is None

    for name, args, data in (
        ("festival_build_lists", [], {"title": "Stiekem"}),
        ("festival_build_list_edit", [build_list.pk], {"title": "Anders"}),
        ("festival_build_list_delete", [build_list.pk], {}),
        ("festival_build_list_reset", [build_list.pk], {}),
        ("festival_build_item_add", [build_list.pk], {"kind": "doen", "text": "X"}),
        ("festival_build_item_delete", [item.pk], {}),
        ("festival_build_attachment_add", [build_list.pk], {}),
    ):
        assert client.post(reverse(name, args=args), data).status_code == 403, name
    assert client.get(reverse("festival_build_list_edit", args=[build_list.pk])).status_code == 403
    assert BuildList.objects.get().title == "Mainstage" and build_list.items.count() == 2
    # De rest van de organisatie blijft dicht.
    assert client.get(reverse("festival_tasks")).status_code == 403
    assert client.get(reverse("festival_decisions")).status_code == 403


def test_someone_without_the_module_is_refused(client, build_list):
    client.force_login(make_user("vrijwilliger"))
    item = build_list.items.first()
    assert client.get(reverse("festival_build_lists")).status_code == 403
    assert client.get(reverse("festival_build_list", args=[build_list.pk])).status_code == 403
    assert client.post(reverse("festival_build_item_toggle", args=[item.pk])).status_code == 403
    item.refresh_from_db()
    assert not item.done


def test_all_done_reset_and_delete(client, organiser, build_list):
    for item in build_list.items.all():
        client.post(reverse("festival_build_item_toggle", args=[item.pk]))
    assert "Alles klaar" in page(client, "festival_build_list", build_list.pk)
    assert "Klaar" in page(client, "festival_build_lists")

    client.post(reverse("festival_build_list_reset", args=[build_list.pk]))
    assert not build_list.items.filter(done=True).exists()

    client.post(
        reverse("festival_build_list_edit", args=[build_list.pk]),
        {"title": "Mainstage voorkant", "yearly": "on"},
    )
    build_list.refresh_from_db()
    assert build_list.title == "Mainstage voorkant" and build_list.event_day is None

    client.post(reverse("festival_build_list_delete", args=[build_list.pk]))
    assert not BuildList.objects.exists() and not BuildItem.objects.exists()


def test_photos_only_for_people_with_the_module(client, organiser, build_list):
    client.post(
        reverse("festival_build_attachment_add", args=[build_list.pk]),
        {"files": [SimpleUploadedFile("tekening.pdf", PDF, content_type="application/pdf")]},
    )
    attachment = BuildAttachment.objects.get()
    assert attachment.uploaded_by == organiser
    served = client.get(reverse("festival_build_attachment", args=[attachment.pk]))
    assert served["Content-Type"] == "application/pdf"
    assert "Zo hoort het" in page(client, "festival_build_list", build_list.pk)

    builder = make_user("bouwer")
    give(builder, "opbouw")
    client.force_login(builder)
    assert client.get(reverse("festival_build_attachment", args=[attachment.pk])).status_code == 200
    assert client.post(
        reverse("festival_build_attachment_delete", args=[attachment.pk])
    ).status_code == 403

    client.force_login(make_user("buitenstaander"))
    assert client.get(reverse("festival_build_attachment", args=[attachment.pk])).status_code == 403
    assert BuildAttachment.objects.count() == 1


def test_lists_come_along_to_the_next_edition(organiser, build_list):
    BuildItem.objects.filter(build_list=build_list).update(done=True, done_by=organiser)
    BuildAttachment.objects.create(build_list=build_list, kind="pdf", name="t.pdf", data=PDF, size=len(PDF))
    BuildList.objects.create(edition=build_list.edition, title="Eenmalig", yearly=False)

    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    copied = rollover.copy_yearly(new, organiser)
    assert (copied.tasks, copied.build_lists) == (0, 1)
    assert copied.sentence == "1 opbouwlijst overgenomen."
    copy = BuildList.objects.get(edition=new)
    assert copy.title == "Mainstage" and copy.source_list == build_list and copy.event_day is None
    assert copy.items.count() == 2 and not copy.items.filter(done=True).exists()
    assert copy.items.get(kind="nodig").amount == "40 stuks"
    assert copy.attachments.get().name == "t.pdf"
    assert rollover.copy_yearly(new, organiser).total == 0

    # Dezelfde dagnaam in het nieuwe jaar koppelt de lijst vanzelf.
    day = EventDay.objects.create(edition=new, name="opbouw DINSDAG", date=date(2028, 5, 23), kind="opbouw")
    rollover.day_added(day)
    copy.refresh_from_db()
    assert copy.event_day == day


def test_start_screen_shows_open_lists_to_the_crew(client, build_list, crew):
    html = client.get(reverse("start")).content.decode()
    assert "Opbouw" in html and "Mainstage" in html and "0 van 2 afgevinkt" in html
    assert "Mijn taken" not in html
    # De balk onderin heeft voor de ploeg een eigen tab Opbouw.
    bar = html.split('<nav class="nav-bar"', 1)[1].split("</nav>", 1)[0]
    assert f'href="{reverse("festival_build_lists")}"' in bar and f'href="{reverse("festival_home")}"' not in bar

    build_list.items.update(done=True)
    assert "Alle checklists zijn af" in client.get(reverse("start")).content.decode()


def test_build_and_teardown_are_separate_and_riders_are_checklists(client, organiser, edition):
    from festival.models import Act, BuildList, Task

    BuildList.objects.create(edition=edition, title="Hekken plaatsen", kind="opbouw")
    BuildList.objects.create(edition=edition, title="Hekken ophalen", kind="afbraak")
    act = Act.objects.create(edition=edition, name="De Band")
    line = Task.objects.create(edition=edition, act=act, title="Handdoeken", rider_kind="backstage")
    html = client.get(reverse("festival_build_lists")).content.decode()
    assert html.index("<h2>Opbouw</h2>") < html.index("Hekken plaatsen") < html.index("<h2>Afbraak</h2>") < html.index("Hekken ophalen")
    assert "Riders" in html and reverse("festival_rider_checklist", args=[act.pk]) in html
    # De rider als checklist: afvinken in twee stappen, terug naar dezelfde lijst.
    page = client.get(reverse("festival_rider_checklist", args=[act.pk])).content.decode()
    assert "Handdoeken" in page
    response = client.post(reverse("festival_checklist_rider_ready", args=[line.pk]), {"done": "1"})
    assert response["Location"].startswith(reverse("festival_rider_checklist", args=[act.pk]))
    line.refresh_from_db()
    assert line.status == "klaar"


def test_the_build_crew_ticks_riders_only_with_the_bands_module(client, edition, crew):
    from festival.models import Act, Task

    act = Act.objects.create(edition=edition, name="De Band")
    line = Task.objects.create(edition=edition, act=act, title="Handdoeken", rider_kind="backstage")
    assert "Riders" not in client.get(reverse("festival_build_lists")).content.decode()
    assert client.get(reverse("festival_rider_checklist", args=[act.pk])).status_code == 403
    assert client.post(reverse("festival_checklist_rider_ready", args=[line.pk]), {"done": "1"}).status_code == 403
