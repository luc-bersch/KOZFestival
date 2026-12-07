"""Bands en riders: klaarzetten door de organisatie, in twee stappen afvinken
door wie de artiesten ontvangt."""

from datetime import date, time, timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from festival import limits
from festival.access import MODULES_FOR_GROUP_INVITES, band_users, build_users, has_module
from festival.conftest import give, make_user
from festival.models import Act, ActAttachment, Category, EventDay, Task
from uren.models import AuditEvent, Invitation

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4 rider"


@pytest.fixture
def act(organiser, edition):
    day = EventDay.objects.create(
        edition=edition, name="Zaterdag", date=date(2027, 5, 8), kind="show"
    )
    band = Act.objects.create(
        edition=edition, name="De Dijk", event_day=day, stage="Mainstage",
        start_time=time(21, 30), contact_name="Tourmanager", contact_phone="06 12345678",
        created_by=organiser,
    )
    Task.objects.create(edition=edition, act=band, rider_kind="eten", title="Warme maaltijd · 8", event_day=day)
    Task.objects.create(edition=edition, act=band, rider_kind="techniek", title="Drumriser", event_day=day)
    return band


@pytest.fixture
def host(client):
    """Artiestenbegeleiding: alleen de module Bands."""
    user = make_user("gastvrouw", is_volunteer=True)
    give(user, "bands")
    client.force_login(user)
    return user


def page(client, name, *args):
    response = client.get(reverse(name, args=args))
    assert response.status_code == 200
    return response.content.decode()


def tick(client, item, step):
    name = {"geregeld": "festival_rider_item_arranged", "klaar": "festival_rider_item_ready"}[step]
    response = client.post(reverse(name, args=[item.pk]))
    item.refresh_from_db()
    return response


def test_organiser_adds_a_band_and_its_rider(client, organiser, edition):
    response = client.post(
        reverse("festival_acts"),
        {"name": " Racoon ", "stage": "Mainstage", "start_time": "20:00", "people": "6"},
    )
    band = Act.objects.get()
    assert response["Location"] == reverse("festival_act", args=[band.pk])
    assert (band.name, band.edition, band.created_by, band.people) == ("Racoon", edition, organiser, 6)
    assert "Nog geen rider" in page(client, "festival_act", band.pk)

    add = reverse("festival_rider_item_add", args=[band.pk])
    client.post(add, {"kind": "eten", "text": "Bier", "amount": "2 kratten", "note": "Koud"})
    client.post(add, {"kind": "techniek", "text": "Monitors", "amount": "4"})
    client.post(add, {"kind": "eten", "text": "   "})
    client.post(add, {"kind": "onzin", "text": "Bestaat niet"})
    assert list(band.tasks.order_by("pk").values_list("rider_kind", "title", "description")) == [
        ("eten", "Bier · 2 kratten", "Koud"), ("techniek", "Monitors · 4", ""),
    ]
    # Een riderregel is een taak in de categorie Riders en staat dus ook bij Taken.
    riders = Category.objects.get(name="Riders", task_list=None)
    assert set(band.tasks.values_list("category", "edition", "created_by")) == {(riders.pk, edition.pk, organiser.pk)}
    assert "Bier · 2 kratten" in client.get(reverse("festival_tasks") + "?toon=alle").content.decode()
    html = page(client, "festival_act", band.pk)
    assert "Eten en drinken" in html and "Techniek en podium" in html
    assert "2 kratten" in html and "Koud" in html and "0 van 2" in html
    assert 'id="soort-eten"' in html and 'id="soort-backstage"' not in html  # lege soorten blijven weg


def test_the_two_ticks_follow_each_other(client, act, host):
    meal = act.tasks.get(title="Warme maaltijd · 8")

    # Geregeld is de taak op bezig, klaar is de taak klaar.
    response = tick(client, meal, "geregeld")
    assert response["Location"].endswith(f"#regel-{meal.pk}")
    assert meal.status == "bezig" and meal.completed_by is None

    tick(client, meal, "klaar")
    assert meal.status == "klaar" and meal.completed_by == host and meal.completed_at

    # Geregeld weghalen haalt ook klaar weg: wat niet geregeld is, staat niet klaar.
    tick(client, meal, "geregeld")
    assert meal.status == "open" and (meal.completed_by, meal.completed_at) == (None, None)

    # Klaar zetten zonder eerst geregeld: dat is dan meteen ook geregeld.
    tick(client, meal, "klaar")
    assert meal.status == "klaar"
    assert "1 van 2 geregeld · 1 klaar" in page(client, "festival_acts")

    # Klaar weghalen laat geregeld staan.
    tick(client, meal, "klaar")
    assert meal.status == "bezig" and meal.completed_by is None
    assert [event.text for event in meal.events.order_by("pk")][-2:] == ["Afgerond", "Op bezig gezet"]


def test_only_rider_tasks_can_be_ticked_through_the_bands(client, act, host, edition):
    """De module Bands geeft geen toegang tot de andere taken."""
    other = Task.objects.create(edition=edition, title="Vergunning")
    for name in ("festival_rider_item_arranged", "festival_rider_item_ready"):
        assert client.post(reverse(name, args=[other.pk])).status_code == 404
    other.refresh_from_db()
    assert other.status == "open"


def test_host_sees_and_ticks_but_cannot_change_the_band(client, act, host):
    html = page(client, "festival_acts")
    assert "De Dijk" in html and "21:30" in html and "0 van 2 geregeld" in html
    assert "Band toevoegen" not in html and reverse("festival_tasks") not in html

    html = page(client, "festival_act", act.pk)
    assert 'href="tel:0612345678"' in html and "Tourmanager" in html
    assert "Regel toevoegen" not in html and "Verwijder regel" not in html

    item = act.tasks.first()
    for name, args, data in (
        ("festival_acts", [], {"name": "Stiekem"}),
        ("festival_act_edit", [act.pk], {"name": "Anders"}),
        ("festival_act_delete", [act.pk], {}),
        ("festival_rider_item_add", [act.pk], {"kind": "eten", "text": "X"}),
        ("festival_rider_item_delete", [item.pk], {}),
        ("festival_act_attachment_add", [act.pk], {}),
    ):
        assert client.post(reverse(name, args=args), data).status_code == 403, name
    assert client.get(reverse("festival_act_edit", args=[act.pk])).status_code == 403
    assert Act.objects.get().name == "De Dijk" and act.tasks.count() == 2
    # De rest blijft dicht: de module Bands geeft geen taken of opbouwlijsten.
    for name in ("festival_tasks", "festival_decisions", "festival_build_lists"):
        assert client.get(reverse(name)).status_code == 403, name


def test_other_modules_do_not_open_the_bands(client, act):
    builder = make_user("bouwer")
    give(builder, "opbouw")
    item = act.tasks.first()
    for user in (builder, make_user("vrijwilliger")):
        client.force_login(user)
        assert not has_module(user, "bands")
        assert client.get(reverse("festival_acts")).status_code == 403
        assert client.get(reverse("festival_act", args=[act.pk])).status_code == 403
        assert client.post(reverse("festival_rider_item_ready", args=[item.pk])).status_code == 403
    item.refresh_from_db()
    assert item.status == "open"
    # Wie alleen Bands heeft, wordt geen aanspreekpunt van een opbouwlijst.
    host = make_user("gastvrouw")
    give(host, "bands")
    assert host in band_users() and host not in build_users() and builder not in band_users()


def test_ticking_only_through_post(client, act, organiser):
    item = act.tasks.first()
    for name in ("festival_rider_item_arranged", "festival_rider_item_ready", "festival_rider_item_delete"):
        assert client.get(reverse(name, args=[item.pk])).status_code == 405
    assert client.get(reverse("festival_act_delete", args=[act.pk])).status_code == 405
    item.refresh_from_db()
    assert item.status == "open" and Act.objects.exists()


def test_edit_delete_and_audit_trail(client, organiser, act):
    for item in act.tasks.all():
        tick(client, item, "klaar")
    assert "Alles klaar" in page(client, "festival_act", act.pk)
    assert "Klaar" in page(client, "festival_acts")

    client.post(
        reverse("festival_act_edit", args=[act.pk]),
        {"name": "De Dijk (afscheid)", "start_time": "22:00"},
    )
    act.refresh_from_db()
    assert act.name == "De Dijk (afscheid)" and act.start_time == time(22, 0) and act.event_day is None

    client.post(reverse("festival_act_delete", args=[act.pk]))
    assert not Act.objects.exists() and not Task.objects.exists()
    event = AuditEvent.objects.get(action="festival.act_deleted")
    assert event.details == {"name": "De Dijk (afscheid)", "items": 2, "attachments": 0}
    assert event.actor == organiser


def test_rider_file_only_for_people_with_the_module(client, organiser, act):
    client.post(
        reverse("festival_act_attachment_add", args=[act.pk]),
        {"files": [SimpleUploadedFile("rider.pdf", PDF, content_type="application/pdf")]},
    )
    attachment = ActAttachment.objects.get()
    assert attachment.uploaded_by == organiser
    served = client.get(reverse("festival_act_attachment", args=[attachment.pk]))
    assert served["Content-Type"] == "application/pdf"
    assert served["Content-Disposition"].startswith("attachment;")
    assert "rider.pdf" in page(client, "festival_act", act.pk)

    host = make_user("gastvrouw")
    give(host, "bands")
    client.force_login(host)
    assert client.get(reverse("festival_act_attachment", args=[attachment.pk])).status_code == 200
    assert client.post(
        reverse("festival_act_attachment_delete", args=[attachment.pk])
    ).status_code == 403

    builder = make_user("bouwer")
    give(builder, "opbouw")
    client.force_login(builder)
    assert client.get(reverse("festival_act_attachment", args=[attachment.pk])).status_code == 403
    assert ActAttachment.objects.count() == 1


def test_text_is_escaped(client, organiser, act):
    evil = '<script>alert("x")</script>'
    Act.objects.filter(pk=act.pk).update(
        name=evil, stage=evil, description=evil, contact_name=evil, contact_phone='"><script>'
    )
    act.tasks.update(title=evil, description=evil)
    for url in (reverse("start"), reverse("festival_acts"), reverse("festival_act", args=[act.pk])):
        html = client.get(url).content.decode()
        assert "<script>alert" not in html and '"><script>' not in html, url


def test_rider_rows_are_capped(client, organiser, act, monkeypatch):
    monkeypatch.setattr(limits, "MAX_ITEMS_PER_ACT", 3)
    add = reverse("festival_rider_item_add", args=[act.pk])
    for i in range(3):
        client.post(add, {"kind": "overig", "text": f"Regel {i}"})
    assert act.tasks.count() == 3


def test_ticking_is_rate_limited_per_account(client, act, host):
    item = act.tasks.first()
    with override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_FESTIVAL_WRITE=2):
        statuses = [
            client.post(reverse("festival_rider_item_arranged", args=[item.pk])).status_code
            for _ in range(4)
        ]
    assert statuses == [302, 302, 429, 429]


def test_a_group_link_cannot_hand_out_the_bands(client, admin):
    """Bij een band staan telefoonnummers: niet voor iedereen met een link."""
    assert "bands" not in MODULES_FOR_GROUP_INVITES
    response = client.post(
        reverse("invitation_create"),
        {"invite_type": "general", "label": "Poster", "max_uses": "25", "volunteer": "on", "bands": "on"},
    )
    assert response.status_code == 302 and not Invitation.objects.exists()
    html = client.get(reverse("admin_accounts") + "?uitnodigen=groep").content.decode()
    group_form = html.split('class="invite-general', 1)[1].split("</form>", 1)[0]
    assert 'name="bands"' not in group_form
    # Bij een persoonlijke uitnodiging en bij het account staat het vinkje wel.
    assert 'name="bands"' in html


def test_start_screen_shows_the_bands_still_to_do(client, act, host):
    past = EventDay.objects.create(
        edition=act.edition, name="Vorig weekend",
        date=timezone.localdate() - timedelta(days=3), kind="show",
    )
    Act.objects.create(edition=act.edition, name="Al geweest", event_day=past)
    html = client.get(reverse("start")).content.decode()
    assert "De Dijk" in html and "0 van 2 geregeld" in html and "Al geweest" not in html
    assert "Mijn taken" not in html and "Opbouw" not in html
    bar = html.split('<nav class="nav-bar"', 1)[1].split("</nav>", 1)[0]
    assert f'href="{reverse("festival_acts")}"' in bar
    assert f'href="{reverse("festival_home")}"' not in bar

    act.tasks.update(status="klaar")
    Act.objects.filter(name="Al geweest").delete()
    assert "Voor alle bands staat alles klaar" in client.get(reverse("start")).content.decode()


def test_organiser_has_the_bands_tab(client, organiser, act):
    html = page(client, "festival_home")
    tabs = html.split('<nav class="tabs"', 1)[1].split("</nav>", 1)[0]
    assert f'href="{reverse("festival_acts")}"' in tabs
    assert "Bands" in client.get(reverse("start")).content.decode()
