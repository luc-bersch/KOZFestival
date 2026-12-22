"""Shots voor fotografen: de module Media, toekennen, prioriteit en meldingen
(festival/shots.py, festival/views_media.py)."""

from datetime import date, time

import pytest
from django.test import Client
from django.urls import reverse

from festival.conftest import give, make_user
from festival.models import Edition, EventDay, RunItem, ShareLink
from uren.models import Notification

pytestmark = pytest.mark.django_db

LIST = "festival_media_shots"


@pytest.fixture
def day(organiser):
    edition = Edition.current()
    return EventDay.objects.create(edition=edition, name="Zaterdag", date=date(2027, 6, 19), kind=EventDay.Kind.SHOW)


@pytest.fixture
def photographer():
    user = make_user("Fenna Foto")
    give(user, "media")
    return user


def shot(day, title="Confetti", **extra):
    return RunItem.objects.create(
        edition=day.edition, event_day=day, kind=RunItem.Kind.SHOT, start_time=time(21, 30), title=title, **extra
    )


def as_user(user):
    client = Client()
    client.force_login(user)
    return client


def edit(client, item, **changes):
    data = {
        "event_day": item.event_day_id, "kind": item.kind, "start_time": item.start_time.strftime("%H:%M"),
        "title": item.title, "location": item.location, "priority": item.priority,
        "photographer": item.photographer_id or "", "photographer_name": item.photographer_name, "note": item.note,
    }
    data.update(changes)
    return client.post(reverse("festival_run_item_edit", args=[item.pk]) + "?soort=shots", data)


def test_only_media_and_the_organisation_see_the_shots(client, organiser, day, photographer):
    shot(day)
    assert client.get(reverse(LIST)).status_code == 200
    assert as_user(photographer).get(reverse(LIST)).status_code == 200
    outsider = make_user("Buiten Staander")
    give(outsider, "bands")
    for name, args in ((LIST, []), ("festival_media_shot_take", [1]), ("festival_media_shot_done", [1])):
        assert as_user(outsider).get(reverse(name, args=args)).status_code in (403, 405)
        assert as_user(outsider).post(reverse(name, args=args)).status_code == 403
    # Media geeft geen toegang tot de rest van de organisatie.
    for name in ("festival_runsheet", "festival_contacts", "festival_tasks", "festival_share_create"):
        assert as_user(photographer).get(reverse(name)).status_code in (403, 405)
        assert as_user(photographer).post(reverse(name)).status_code == 403


def test_the_organisation_assigns_a_shot_with_a_priority(client, organiser, day, photographer):
    item = shot(day)
    form = client.get(reverse("festival_run_item_edit", args=[item.pk])).content.decode()
    assert "Fenna Foto" in form and "Prioriteit" in form and "zonder account" in form
    assert edit(client, item, priority="moet", photographer=photographer.pk).status_code == 302
    item.refresh_from_db()
    assert (item.priority, item.photographer, item.taken_by) == ("moet", photographer, "Fenna Foto")
    html = client.get(reverse("festival_runsheet") + f"?dag={day.pk}&soort=shots").content.decode()
    assert "Fotograaf: Fenna Foto" in html and '<span class="tag warning">Moet</span>' in html
    note = Notification.objects.get(user=photographer)
    assert note.title == "Shot voor jou" and "Confetti" in note.body and "moet lukken" in note.body
    assert note.url == reverse(LIST)
    # Een fotograaf zonder account: alleen een naam, geen melding.
    assert edit(client, item, photographer="", photographer_name="  Piet   Plaatje ").status_code == 302
    item.refresh_from_db()
    assert (item.photographer, item.photographer_name) == (None, "Piet Plaatje")
    assert Notification.objects.filter(user=photographer, title="Shot niet meer voor jou").count() == 1


def test_a_changed_or_cancelled_shot_tells_the_photographer(client, organiser, day, photographer):
    item = shot(day, photographer=photographer, location="Mainstage")
    assert edit(client, item, note="Alleen een andere toelichting").status_code == 302
    assert not Notification.objects.filter(user=photographer).exists()
    assert edit(client, item, start_time="22:15").status_code == 302
    changed = Notification.objects.get(user=photographer)
    assert changed.title == "Shot gewijzigd" and "22:15" in changed.body
    assert client.post(reverse("festival_run_item_delete", args=[item.pk])).status_code == 302
    assert Notification.objects.filter(user=photographer, title="Shot vervalt").count() == 1


def test_an_ordinary_line_has_no_photographer_fields_and_loses_them(client, organiser, day, photographer):
    crew = RunItem.objects.create(edition=day.edition, event_day=day, start_time=time(10, 0), title="Terrein open")
    form = client.get(reverse("festival_run_item_edit", args=[crew.pk])).content.decode()
    assert "Prioriteit" not in form and "photographer" not in form
    item = shot(day, photographer=photographer, priority="moet")
    assert edit(client, item, kind="draaiboek").status_code == 302
    item.refresh_from_db()
    assert (item.kind, item.photographer, item.priority) == ("draaiboek", None, "belangrijk")
    assert Notification.objects.filter(user=photographer, title="Shot niet meer voor jou").count() == 1


def test_a_photographer_takes_ticks_and_returns_a_shot(organiser, day, photographer):
    free = shot(day, "Groepsfoto")
    taken = shot(day, "Vuurwerk", photographer_name="Piet Plaatje")
    me = as_user(photographer)
    html = me.get(reverse(LIST)).content.decode()
    assert "Groepsfoto" in html and "Ik pak deze" in html and "Piet Plaatje" in html
    assert me.post(reverse("festival_media_shot_take", args=[free.pk])).status_code == 302
    free.refresh_from_db()
    assert free.photographer == photographer
    # Wat een ander heeft, pak je niet af en vink je niet af.
    me.post(reverse("festival_media_shot_take", args=[taken.pk]))
    me.post(reverse("festival_media_shot_done", args=[taken.pk]), {"done": "1"})
    taken.refresh_from_db()
    assert taken.photographer is None and taken.photographer_name == "Piet Plaatje" and not taken.done
    assert me.post(reverse("festival_media_shot_done", args=[free.pk]), {"done": "1"}).status_code == 302
    free.refresh_from_db()
    assert free.done and free.done_by == photographer
    html = me.get(reverse(LIST) + "?toon=mij").content.decode()
    assert "1 van jouw 1 gedaan" in html and f'id="shot-{taken.pk}"' not in html
    me.post(reverse("festival_media_shot_done", args=[free.pk]), {"done": "0"})
    assert me.post(reverse("festival_media_shot_take", args=[free.pk]), {"actie": "terug"}).status_code == 302
    free.refresh_from_db()
    assert free.photographer is None and free.is_free
    # Zelf oppakken of teruggeven geeft jezelf geen melding.
    assert not Notification.objects.filter(user=photographer).exists()


def test_only_shots_of_the_current_edition_can_be_taken(organiser, day, photographer):
    crew = RunItem.objects.create(edition=day.edition, event_day=day, start_time=time(10, 0), title="Kassa tellen")
    me = as_user(photographer)
    assert me.post(reverse("festival_media_shot_take", args=[crew.pk])).status_code == 404
    assert me.post(reverse("festival_media_shot_done", args=[crew.pk]), {"done": "1"}).status_code == 404
    assert "Kassa tellen" not in me.get(reverse(LIST) + "?toon=alles").content.decode()


def test_the_media_link_shows_who_takes_which_shot(client, organiser, day, photographer):
    shot(day, "Confetti", photographer=photographer, priority="moet")
    shot(day, "Groepsfoto", priority="leuk")
    for audience in ("media", "beveiliging"):
        client.post(reverse("festival_share_create"), {"groep": audience})
    pages = {
        share.audience: Client().get(reverse("shared_days", args=[share.token])).content.decode()
        for share in ShareLink.objects.all()
    }
    assert "Fotograaf: Fenna Foto" in pages["media"] and "Fotograaf: nog vrij" in pages["media"]
    assert ">Moet<" in pages["media"] and ">Leuk<" in pages["media"]
    assert "Confetti" in pages["beveiliging"] and "Fenna Foto" not in pages["beveiliging"] and "Fotograaf" not in pages["beveiliging"]


def test_the_start_screen_and_menu_point_a_photographer_to_the_shots(organiser, day, photographer):
    shot(day, photographer=photographer)
    html = as_user(photographer).get(reverse("start")).content.decode()
    assert "1 shot op jouw naam nog te doen" in html and reverse(LIST) in html
    assert "Er staat nog niets" not in html


def test_a_ticked_shot_cannot_be_returned_and_a_new_photographer_starts_open(client, organiser, day, photographer):
    item = shot(day, photographer=photographer)
    me = as_user(photographer)
    me.post(reverse("festival_media_shot_done", args=[item.pk]), {"done": "1"})
    me.post(reverse("festival_media_shot_take", args=[item.pk]), {"actie": "terug"})
    item.refresh_from_db()
    assert item.done and item.photographer == photographer
    assert edit(client, item, photographer="", photographer_name="Piet Plaatje").status_code == 302
    item.refresh_from_db()
    assert not item.done and item.done_by is None and item.photographer_name == "Piet Plaatje"


def test_only_a_media_account_can_be_chosen_and_nobody_without_the_module_is_told(client, organiser, day, photographer):
    item = shot(day)
    other = make_user("Geen Media")
    assert edit(client, item, photographer=other.pk).status_code == 200
    item.refresh_from_db()
    assert item.photographer is None
    # Wie de module kwijt is, krijgt geen titels meer toegestuurd.
    item.photographer = photographer
    item.save()
    photographer.module_access.all().delete()
    assert edit(client, item, start_time="23:00").status_code == 302
    assert not Notification.objects.filter(user=photographer).exists()


def test_a_deleted_account_frees_its_shots(organiser, day, photographer):
    from festival.privacy import forget_account

    item = shot(day, photographer=photographer)
    forget_account(photographer, "Fenna Foto")
    item.refresh_from_db()
    assert item.photographer is None and item.is_free


def test_my_lines_on_the_run_sheet_include_the_shots_i_take(client, organiser, day):
    item = shot(day, "Groepsfoto")
    assert client.post(reverse("festival_media_shot_take", args=[item.pk])).status_code == 302
    html = client.get(reverse("festival_runsheet") + f"?dag={day.pk}&soort=shots&wie=mij").content.decode()
    assert "Groepsfoto" in html


def test_a_phone_has_a_tab_to_the_shots(organiser, day, photographer):
    html = as_user(photographer).get(reverse(LIST)).content.decode()
    bar = html.split('<nav class="nav-bar"', 1)[1].split("</nav>", 1)[0]
    assert reverse(LIST) in bar and "Shots" in bar


def test_the_shots_screen_offers_to_switch_on_notifications(organiser, day, photographer):
    html = as_user(photographer).get(reverse(LIST)).content.decode()
    assert "data-push-hint" in html and "data-push-toggle" in html
