"""Het beheer van de bezoekersapp: timetable, podia en plattegrond."""

import json
from datetime import time

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from bezoekers import urls
from bezoekers.conftest import image_upload, make_act, make_map
from bezoekers.models import ActListing, DayInfo, InfoBlock, LostReport, MenuItem, Poi, SiteMap, Stage
from festival.conftest import give, make_user
from festival.models import Act, EventDay
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db


def routes():
    for pattern in urls.urlpatterns:
        kwargs = {
            name: ("abc" if name == "image_hash" else 999_999)
            for name in pattern.pattern.converters
        }
        yield pattern.name, reverse(pattern.name, kwargs=kwargs)


def page(client, name, *args, day=None):
    response = client.get(reverse(name, args=args) + (f"?dag={day.pk}" if day else ""))
    assert response.status_code == 200
    return response.content.decode()


# --- Toegang -----------------------------------------------------------------


def test_every_route_sends_visitors_to_the_login_page(client):
    for name, url in routes():
        statuses = set()
        for method in (client.get, client.post):
            response = method(url)
            assert response.status_code in (302, 405), f"{name} is bereikbaar zonder login"
            if response.status_code == 302:
                assert response["Location"].startswith(reverse("login")), name
            statuses.add(response.status_code)
        assert 302 in statuses, name


def test_every_route_refuses_an_account_without_the_organisation(client):
    outsider = make_user("opbouwer")
    give(outsider, "opbouw")
    give(outsider, "bands")
    client.force_login(outsider)
    for name, url in routes():
        for method in (client.get, client.post):
            assert method(url).status_code in (403, 405), f"{name} laat een buitenstaander toe"


def test_every_route_refuses_an_account_that_is_not_activated_yet(client):
    waiting = make_user("wachtend", status="pending")
    give(waiting)
    client.force_login(waiting)
    for name, url in routes():
        assert client.get(url).status_code in (403, 405), name


def test_state_only_changes_through_post(client, organiser, saturday, mainstage, edition):
    poi = Poi.objects.create(edition=edition, name="EHBO", x=1, y=1)
    for name, pk in (
        ("bezoekers_stage_delete", mainstage.pk),
        ("bezoekers_poi_delete", poi.pk),
        ("bezoekers_day_publish", saturday.pk),
    ):
        assert client.get(reverse(name, args=[pk])).status_code == 405, name
    for name in ("bezoekers_programme_seed", "bezoekers_poi_import", "bezoekers_map_visibility"):
        assert client.get(reverse(name)).status_code == 405, name
    assert Stage.objects.filter(pk=mainstage.pk).exists() and Poi.objects.filter(pk=poi.pk).exists()


def test_text_is_escaped(client, organiser, saturday, edition):
    evil = '<script>alert("x")</script>'
    Stage.objects.create(edition=edition, name=evil)
    act = make_act(saturday, name=evil)
    Poi.objects.create(edition=edition, name=evil, description=evil, x=1, y=1)
    for url in (
        reverse("bezoekers_timetable"),
        reverse("bezoekers_listing_edit", args=[act.pk]),
        reverse("bezoekers_map"),
    ):
        assert "<script>alert" not in client.get(url).content.decode(), url


# --- Timetable ---------------------------------------------------------------


def test_an_admin_sets_up_the_programme_of_2027_once(client, admin, edition):
    assert "Er zijn nog geen showdagen" in page(client, "bezoekers_timetable")
    assert reverse("bezoekers_programme_seed") in page(client, "bezoekers_timetable")
    client.post(reverse("bezoekers_programme_seed"))
    # Op naam sorteren in Python: hoe de database tekst sorteert (spatie en
    # streepje) hangt af van zijn taalinstelling, en verschilt per server.
    days = sorted(EventDay.objects.filter(edition=edition, kind="show"), key=lambda d: (d.date, d.name))
    assert [day.name for day in days] == ["KOZ Kids", "KOZ-Cantus", "KOZ-Tribute", "KOZ-Festival"]
    kids = DayInfo.objects.get(event_day__name="KOZ Kids")
    assert (kids.opens, kids.closes) == (time(14, 0), time(18, 0))
    assert AuditEvent.objects.filter(action="bezoekers.programme_seeded").exists()
    html = page(client, "bezoekers_timetable")
    assert "KOZ-Tribute" in html and reverse("bezoekers_programme_seed") not in html

    # Een tweede keer doet niets: er komt nooit een dag bij in een editie
    # die al showdagen heeft.
    client.post(reverse("bezoekers_programme_seed"))
    assert EventDay.objects.filter(edition=edition).count() == 4


def test_the_programme_button_is_for_admins(client, organiser, edition):
    assert reverse("bezoekers_programme_seed") not in page(client, "bezoekers_timetable")
    assert client.post(reverse("bezoekers_programme_seed")).status_code == 403
    assert not EventDay.objects.filter(edition=edition).exists()


def test_organiser_builds_the_timetable(client, organiser, saturday, edition, visitor):
    client.post(reverse("bezoekers_timetable"), {"action": "stage", "podium-name": "Mainstage", "podium-color": "#FFC43D", "podium-position": "1"})
    stage = Stage.objects.get()

    response = client.post(
        reverse("bezoekers_timetable"),
        {"action": "act", "act-name": " De Dijk ", "act-event_day": saturday.pk,
         "act-stage": stage.pk, "act-start_time": "21:30", "act-end_time": "22:45"},
    )
    act = Act.objects.get()
    assert response["Location"].endswith(f"?dag={saturday.pk}#act-{act.pk}")
    assert (act.name, act.stage, act.created_by) == ("De Dijk", "Mainstage", organiser)
    # Nieuw is nog niet zichtbaar: eerst nakijken, dan publiceren.
    assert not act.listing.published
    assert json.loads(visitor.get("/api/inhoud.json").content)["acts"] == []
    assert "Verborgen" in page(client, "bezoekers_timetable", day=saturday)

    client.post(
        reverse("bezoekers_listing_edit", args=[act.pk]),
        {"name": "De Dijk", "event_day": saturday.pk, "stage": stage.pk, "start_time": "22:00",
         "end_time": "23:15", "description": "Hollandse rock", "published": "on"},
    )
    act.refresh_from_db()
    assert act.start_time == time(22, 0) and act.listing.updated_by == organiser
    (item,) = json.loads(visitor.get("/api/inhoud.json").content)["acts"]
    assert (item["start_label"], item["description"]) == ("22:00", "Hollandse rock")


def test_an_act_without_a_time_cannot_be_published(client, organiser, saturday):
    act = make_act(saturday, start=None, end=None)
    response = client.post(
        reverse("bezoekers_listing_edit", args=[act.pk]),
        {"name": act.name, "event_day": saturday.pk, "published": "on"},
    )
    assert response.status_code == 200 and "begintijd" in response.content.decode()
    assert not ActListing.objects.filter(published=True).exists()


def test_editing_here_leaves_the_rider_data_alone(client, organiser, saturday):
    act = make_act(saturday, contact_phone="06 12345678", description="Intern")
    client.post(
        reverse("bezoekers_listing_edit", args=[act.pk]),
        {"name": "Nieuwe naam", "event_day": saturday.pk, "start_time": "20:00", "description": "Publiek"},
    )
    act.refresh_from_db()
    assert (act.name, act.contact_phone, act.description) == ("Nieuwe naam", "06 12345678", "Intern")
    assert act.listing.description == "Publiek"


def test_a_photo_is_stored_as_a_small_jpeg_and_can_be_removed(client, organiser, saturday):
    act = make_act(saturday)
    url = reverse("bezoekers_listing_edit", args=[act.pk])
    base = {"name": act.name, "event_day": saturday.pk, "start_time": "21:30"}
    client.post(url, {**base, "photo": image_upload("band.png", size=(3000, 2000))})
    listing = ActListing.objects.get(act=act)
    assert bytes(listing.image[:3]) == b"\xff\xd8\xff" and len(listing.image_hash) == 16
    shown = client.get(reverse("bezoekers_listing_image", args=[act.pk, listing.image_hash]))
    assert shown.status_code == 200 and "no-store" in shown["Cache-Control"]

    refused = client.post(url, {**base, "photo": SimpleUploadedFile("x.jpg", b"<html>geen foto</html>")})
    assert refused.status_code == 200 and "kan niet worden gebruikt" in refused.content.decode()

    client.post(url, {**base, "remove_photo": "on"})
    listing.refresh_from_db()
    assert not listing.image_hash and not bytes(listing.image)


def test_a_whole_day_is_published_at_once(client, organiser, saturday):
    make_act(saturday, name="Een")
    make_act(saturday, name="Twee")
    make_act(saturday, name="Zonder tijd", start=None, end=None)
    # De act zonder tijd telt niet mee: die gaat met de knop toch niet aan.
    assert "2 van 3 nog niet zichtbaar gemaakt" in page(client, "bezoekers_timetable", day=saturday)
    client.post(reverse("bezoekers_day_publish", args=[saturday.pk]))
    assert sorted(ActListing.objects.filter(published=True).values_list("act__name", flat=True)) == ["Een", "Twee"]


def test_day_info_is_edited_per_show_day(client, organiser, saturday, edition):
    client.post(
        reverse("bezoekers_day_edit", args=[saturday.pk]),
        {"title": "Zaterdag feest", "opens": "13:00", "closes": "01:00", "published": "on"},
    )
    info = DayInfo.objects.get(event_day=saturday)
    assert (info.title, info.opens) == ("Zaterdag feest", time(13, 0))
    build = EventDay.objects.create(edition=edition, name="Opbouw", date="2027-05-01", kind="opbouw")
    assert client.get(reverse("bezoekers_day_edit", args=[build.pk])).status_code == 404


def test_renaming_a_stage_follows_through_to_bands(client, organiser, saturday, mainstage):
    act = make_act(saturday, stage="Mainstage")
    ActListing.objects.create(act=act, stage=mainstage)
    client.post(
        reverse("bezoekers_stage_edit", args=[mainstage.pk]),
        {"name": "Hoofdpodium", "color": "#2ED3B7", "position": "0"},
    )
    act.refresh_from_db()
    assert act.stage == "Hoofdpodium"

    duplicate = client.post(
        reverse("bezoekers_timetable"),
        {"action": "stage", "podium-name": "hoofdpodium", "podium-color": "#FF4F81", "podium-position": "0"},
    )
    assert duplicate.status_code == 200 and Stage.objects.count() == 1


def test_deleting_a_stage_keeps_the_acts_and_is_logged(client, organiser, saturday, mainstage):
    act = make_act(saturday)
    ActListing.objects.create(act=act, stage=mainstage, published=True)
    client.post(reverse("bezoekers_stage_delete", args=[mainstage.pk]))
    assert not Stage.objects.exists()
    assert ActListing.objects.get(act=act).stage is None
    event = AuditEvent.objects.get(action="bezoekers.stage_deleted")
    assert event.details["name"] == "Mainstage" and event.action_label == "Podium verwijderd"


# --- Plattegrond -------------------------------------------------------------


def test_organiser_uploads_the_map_and_places_points(client, organiser, edition, visitor):
    assert "Nog geen plattegrond" in page(client, "bezoekers_map")
    client.post(reverse("bezoekers_map"), {"action": "map", "kaart-image": image_upload(size=(4000, 3000))})
    site = SiteMap.objects.get(edition=edition)
    assert max(site.width, site.height) == 2400 and site.uploaded_by == organiser
    shown = client.get(reverse("bezoekers_map_image", args=[site.image_hash]))
    assert shown.status_code == 200 and shown["Content-Type"] == "image/jpeg"

    response = client.post(
        reverse("bezoekers_map"),
        {"action": "poi", "punt-name": " EHBO ", "punt-category": "hulp", "punt-x": "12.5",
         "punt-y": "80", "punt-description": "Naast de entree", "punt-active": "on"},
    )
    poi = Poi.objects.get()
    assert response["Location"].endswith(f"#punt-{poi.pk}") and poi.name == "EHBO"
    html = page(client, "bezoekers_map")
    assert 'data-x="12.50"' in html and "Hulp en veiligheid" in html

    # Het publiek ziet de kaart en de punten pas als iemand ze zichtbaar maakt.
    assert "nog verborgen" in html
    public = json.loads(visitor.get("/api/inhoud.json").content)
    assert public["map"] is None and public["pois"] == []
    client.post(reverse("bezoekers_map_visibility"), {"visible": "1"})
    public = json.loads(visitor.get("/api/inhoud.json").content)
    assert public["map"]["width"] == 2400 and public["pois"][0]["name"] == "EHBO"
    shown = AuditEvent.objects.get(action="bezoekers.map_visibility")
    assert shown.details["visible"] is True and shown.actor == organiser

    # Een nieuwe kaart vervangt de oude en begint weer verborgen; de punten
    # blijven staan.
    client.post(reverse("bezoekers_map"), {"action": "map", "kaart-image": image_upload(size=(800, 600))})
    site = SiteMap.objects.get()
    assert site.width == 800 and not site.published and Poi.objects.count() == 1
    assert json.loads(visitor.get("/api/inhoud.json").content)["map"] is None
    assert AuditEvent.objects.filter(action="bezoekers.map_uploaded").count() == 2

    client.post(reverse("bezoekers_map_visibility"), {"visible": "1"})
    client.post(reverse("bezoekers_map_visibility"), {"visible": "0"})
    assert not SiteMap.objects.get().published


def test_a_point_must_be_on_the_map(client, organiser, edition):
    response = client.post(
        reverse("bezoekers_map"),
        {"action": "poi", "punt-name": "Buiten", "punt-category": "overig", "punt-x": "140", "punt-y": "-3"},
    )
    assert response.status_code == 200 and not Poi.objects.exists()


def test_something_that_is_not_an_image_is_refused(client, organiser):
    response = client.post(
        reverse("bezoekers_map"),
        {"action": "map", "kaart-image": SimpleUploadedFile("kaart.svg", b"<svg onload=alert(1)>")},
    )
    assert response.status_code == 200 and not SiteMap.objects.exists()
    assert "kan niet worden gebruikt" in response.content.decode()


def test_a_point_is_edited_and_deleted(client, organiser, edition):
    poi = Poi.objects.create(edition=edition, name="Bar", category="eten", x=10, y=10)
    client.post(
        reverse("bezoekers_poi_edit", args=[poi.pk]),
        {"name": "Bar Noord", "category": "eten", "x": "55", "y": "45", "description": ""},
    )
    poi.refresh_from_db()
    assert (poi.name, float(poi.x), poi.active) == ("Bar Noord", 55.0, False)

    client.post(reverse("bezoekers_poi_delete", args=[poi.pk]))
    assert not Poi.objects.exists()
    assert AuditEvent.objects.get(action="bezoekers.poi_deleted").details["name"] == "Bar Noord"


def points_file(rows, name="punten.json"):
    return SimpleUploadedFile(name, json.dumps(rows).encode(), content_type="application/json")


def test_points_from_the_site_drawing_are_imported_in_one_go(client, organiser, edition, visitor):
    make_map(edition)
    rows = [
        {"name": "Mainstage", "category": "podium", "x": 82.39, "y": 53.87},
        {"name": "Reuzenrad", "category": "attractie", "x": 48.8, "y": 53.4},
        {"name": "Bar", "category": "eten", "x": 29.0, "y": 34.1},
        {"name": "Bar", "category": "eten", "x": 58.8, "y": 43.8},
    ]
    response = client.post(reverse("bezoekers_poi_import"), {"punten-file": points_file(rows)}, follow=True)
    assert "4 punten toegevoegd." in response.content.decode()
    assert Poi.objects.filter(edition=edition, active=True).count() == 4
    assert "Attracties" in page(client, "bezoekers_map")
    assert AuditEvent.objects.get(action="bezoekers.pois_imported").details == {"added": 4, "skipped": 0}
    assert {poi["category"] for poi in json.loads(visitor.get("/api/inhoud.json").content)["pois"]} == {"podium", "attractie", "eten"}

    # Nog een keer, met één nieuw punt erbij: alleen dat ene komt erbij.
    rows.append({"name": "EHBO", "category": "hulp", "x": 22.7, "y": 60.4, "description": "Naast de ingang"})
    again = client.post(reverse("bezoekers_poi_import"), {"punten-file": points_file(rows)}, follow=True)
    assert "1 punt toegevoegd, 4 stonden er al." in again.content.decode()
    assert Poi.objects.count() == 5 and Poi.objects.get(name="EHBO").description == "Naast de ingang"


def test_a_bad_points_file_adds_nothing(client, organiser, edition):
    good = {"name": "Bar", "category": "eten", "x": 10, "y": 10}
    for rows, reason in (
        ([good, {"name": "Buiten", "category": "eten", "x": 140, "y": 10}], "Punt 2 klopt niet"),
        ([good, {"name": "Raar", "category": "geheim", "x": 1, "y": 1}], "Punt 2 klopt niet"),
        ([good, {"category": "eten", "x": 1, "y": 1}], "Punt 2 klopt niet"),
        ({"name": "geen lijst"}, "lijst met punten"),
        ([], "geen punten"),
        ([good, "tekst"], "lijst met punten"),
    ):
        response = client.post(reverse("bezoekers_poi_import"), {"punten-file": points_file(rows)}, follow=True)
        assert reason in response.content.decode(), reason
    junk = SimpleUploadedFile("punten.json", b"<script>alert(1)</script>")
    response = client.post(reverse("bezoekers_poi_import"), {"punten-file": junk}, follow=True)
    assert "geen geldig JSON-bestand" in response.content.decode()
    huge = SimpleUploadedFile("punten.json", b"[" + b" " * 300_000 + b"]")
    assert "te groot" in client.post(reverse("bezoekers_poi_import"), {"punten-file": huge}, follow=True).content.decode()
    # Onbekende velden doen niets: geen ander veld dan de bekende wordt gezet.
    sneaky = [{**good, "active": False, "edition_id": 999, "id": 7}]
    client.post(reverse("bezoekers_poi_import"), {"punten-file": points_file(sneaky)})
    poi = Poi.objects.get()
    assert poi.edition == edition and poi.active and poi.name == "Bar"


def test_showing_and_hiding_is_logged(client, organiser, saturday, edition):
    """Wie wat voor het publiek zichtbaar maakte, moet terug te vinden zijn."""
    act = make_act(saturday)
    base = {"name": act.name, "event_day": saturday.pk, "start_time": "21:30"}
    url = reverse("bezoekers_listing_edit", args=[act.pk])
    client.post(url, {**base, "published": "on"})
    client.post(url, {**base, "published": "on", "description": "Alleen de tekst"})
    client.post(url, base)
    # Twee regels: aan en weer uit. Alleen de tekst wijzigen is geen regel.
    events = AuditEvent.objects.filter(action="bezoekers.act_visibility")
    assert sorted(event.details["visible"] for event in events) == [False, True]

    make_act(saturday, name="Tweede")
    client.post(reverse("bezoekers_day_publish", args=[saturday.pk]))
    assert sorted(AuditEvent.objects.get(action="bezoekers.day_acts_published").details["acts"]) == ["De Dijk", "Tweede"]

    client.post(reverse("bezoekers_day_edit", args=[saturday.pk]), {"title": "", "opens": "14:00"})
    hidden = AuditEvent.objects.get(action="bezoekers.day_visibility")
    assert hidden.details == {"day": saturday.name, "visible": False}
    assert hidden.action_label.startswith("Dag zichtbaar")


def test_a_day_from_setup_is_hidden_until_shown(client, organiser, edition, visitor):
    day = EventDay.objects.create(edition=edition, name="Zondag", date="2027-05-09", kind="show")
    assert "Dag verborgen" in page(client, "bezoekers_timetable", day=day)
    client.post(reverse("bezoekers_day_edit", args=[day.pk]), {"title": "", "published": "on"})
    assert "Dag verborgen" not in page(client, "bezoekers_timetable", day=day)
    assert "Zondag" in visitor.get("/api/inhoud.json").content.decode()


def test_every_write_counts_towards_the_limit(client, organiser, saturday, mainstage, edition, settings):
    """Een gestolen wachtwoord of een op hol geslagen script kan het beheer
    niet vullen of het auditlog laten vollopen."""
    from django.core.cache import cache

    poi = Poi.objects.create(edition=edition, name="Bar", x=1, y=1)
    item = MenuItem.objects.create(poi=poi, name="Bier", price=2)
    report = LostReport.objects.create(edition=edition, kind="gevonden", what="Jas")
    make_map(edition)
    settings.RATE_LIMIT_FESTIVAL_WRITE = 0
    cache.clear()
    for name, args in (
        ("bezoekers_timetable", []),
        ("bezoekers_programme_seed", []),
        ("bezoekers_listing_edit", [make_act(saturday).pk]),
        ("bezoekers_day_edit", [saturday.pk]),
        ("bezoekers_day_publish", [saturday.pk]),
        ("bezoekers_stage_edit", [mainstage.pk]),
        ("bezoekers_stage_delete", [mainstage.pk]),
        ("bezoekers_map", []),
        ("bezoekers_map_visibility", []),
        ("bezoekers_poi_import", []),
        ("bezoekers_poi_edit", [poi.pk]),
        ("bezoekers_poi_delete", [poi.pk]),
        ("bezoekers_menu", [poi.pk]),
        ("bezoekers_menu_read", [poi.pk]),
        ("bezoekers_menu_import", [poi.pk]),
        ("bezoekers_menu_clear", [poi.pk]),
        ("bezoekers_menu_item", [item.pk]),
        ("bezoekers_menu_item_delete", [item.pk]),
        ("bezoekers_lost", []),
        ("bezoekers_lost_handle", [report.pk]),
        ("bezoekers_lost_delete", [report.pk]),
    ):
        assert client.post(reverse(name, args=args)).status_code == 429, name
        assert client.get(reverse(name, args=args)).status_code in (200, 405), name
    assert Stage.objects.exists() and Poi.objects.exists() and not AuditEvent.objects.filter(action__startswith="bezoekers.").exists()
    assert MenuItem.objects.exists() and LostReport.objects.filter(handled_at__isnull=True).exists()


def test_every_edit_page_opens(client, organiser, saturday, mainstage, edition):
    """De pagina's om iets aan te passen openen ook echt. Tekst aanpassen gaf
    een foutpagina zonder dat een test het zag: alleen het opslaan was getest."""
    poi = Poi.objects.create(edition=edition, name="Bar", category="eten", x=1, y=1)
    item = MenuItem.objects.create(poi=poi, name="Bier", price=2)
    text = InfoBlock.objects.create(edition=edition, title="Munten", body="Een munt kost €1,99.")
    LostReport.objects.create(edition=edition, kind="gevonden", what="Jas")
    make_map(edition)
    for name, args in (
        ("bezoekers_listing_edit", [make_act(saturday).pk]),
        ("bezoekers_day_edit", [saturday.pk]),
        ("bezoekers_stage_edit", [mainstage.pk]),
        ("bezoekers_poi_edit", [poi.pk]),
        ("bezoekers_menu", [poi.pk]),
        ("bezoekers_menu_item", [item.pk]),
        ("bezoekers_info_edit", [text.pk]),
        ("bezoekers_lost", []),
        ("bezoekers_map", []),
    ):
        assert client.get(reverse(name, args=args)).status_code == 200, name
    delete = reverse("bezoekers_info_delete", args=[text.pk])
    assert f'action="{delete}"' in page(client, "bezoekers_info_edit", text.pk)


def test_the_tab_is_part_of_the_organisation(client, organiser):
    assert reverse("bezoekers_timetable") in page(client, "festival_tasks")


# --- Na de review van 29 november (samenvoegen met koz) ------------------------


def test_a_dummy_file_does_not_escape_the_write_limit(client, organiser, saturday, mainstage, edition, settings):
    """Een leeg meegestuurd bestand omzeilde de limiet per account op elke
    route die geen upload verwacht, ook bij de rest van de organisatie. Nu
    telt het voor de strengere uploadlimiet."""
    from django.core.cache import cache

    poi = Poi.objects.create(edition=edition, name="Bar", x=1, y=1)
    settings.RATE_LIMIT_FESTIVAL_WRITE = 1000
    settings.RATE_LIMIT_FESTIVAL_UPLOAD = 0
    cache.clear()
    for name, args in (
        ("bezoekers_day_edit", [saturday.pk]),
        ("bezoekers_stage_delete", [mainstage.pk]),
        ("bezoekers_poi_delete", [poi.pk]),
        ("bezoekers_map_visibility", []),
        ("festival_tasks", []),
        ("festival_decisions", []),
    ):
        dummy = {"x": SimpleUploadedFile("a.txt", b"")}
        assert client.post(reverse(name, args=args), dummy).status_code == 429, name
    assert Stage.objects.exists() and Poi.objects.exists()


def test_the_upload_routes_count_the_upload_limit(client, organiser, saturday, settings):
    from django.core.cache import cache

    settings.RATE_LIMIT_FESTIVAL_UPLOAD = 0
    cache.clear()
    act = make_act(saturday)
    for name, args, data in (
        ("bezoekers_map", [], {"action": "map", "kaart-image": image_upload()}),
        ("bezoekers_listing_edit", [act.pk], {"name": act.name, "photo": image_upload()}),
        ("bezoekers_poi_import", [], {"punten-file": points_file([{"name": "A", "category": "eten", "x": 1, "y": 1}])}),
    ):
        assert client.post(reverse(name, args=args), data).status_code == 429, name
    assert not SiteMap.objects.exists() and not Poi.objects.exists()


def test_changes_to_what_the_public_sees_are_logged(client, organiser, saturday, mainstage, edition):
    act = make_act(saturday)
    ActListing.objects.create(act=act, stage=mainstage, published=True, description="Oud")
    url = reverse("bezoekers_listing_edit", args=[act.pk])
    base = {
        "name": act.name, "event_day": saturday.pk, "stage": mainstage.pk,
        "start_time": "21:30", "end_time": "22:45", "published": "on",
    }
    client.post(url, {**base, "description": "Nieuw en anders"})
    event = AuditEvent.objects.get(action="bezoekers.public_changed")
    assert event.details == {"what": "act", "name": act.name, "fields": ["description"]}
    assert "Nieuw" not in str(event.details)

    make_map(edition)
    client.post(
        reverse("bezoekers_map"),
        {"action": "poi", "punt-name": "EHBO", "punt-category": "hulp", "punt-x": "1", "punt-y": "1", "punt-active": "on"},
    )
    poi = Poi.objects.get()
    client.post(reverse("bezoekers_poi_edit", args=[poi.pk]), {"name": "EHBO", "category": "hulp", "x": "1", "y": "1"})
    logged = [
        event.details for event in AuditEvent.objects.filter(action="bezoekers.public_changed")
        if event.details["what"] == "punt"
    ]
    assert sorted(tuple(details["fields"]) for details in logged) == [("active",), ("nieuw",)]

    client.post(reverse("bezoekers_stage_edit", args=[mainstage.pk]), {"name": "Mainstage", "color": "#2ED3B7", "position": "0"})
    whats = [event.details["what"] for event in AuditEvent.objects.filter(action="bezoekers.public_changed")]
    assert "podium" in whats

    client.post(
        reverse("bezoekers_day_edit", args=[saturday.pk]),
        {"title": "Zaterdag", "opens": "14:00", "closes": "01:00", "published": "on"},
    )
    day_events = [
        event.details for event in AuditEvent.objects.filter(action="bezoekers.public_changed")
        if event.details["what"] == "dag"
    ]
    assert day_events == [{"what": "dag", "name": saturday.name, "fields": ["title"]}]


def test_opening_hours_alone_do_not_publish_a_day(client, organiser, edition, visitor):
    day = EventDay.objects.create(edition=edition, name="Zondag", date="2027-05-09", kind="show")
    form_html = client.get(reverse("bezoekers_day_edit", args=[day.pk])).content.decode()
    checkbox = form_html.split('name="published"')[1].split(">")[0]
    assert "checked" not in checkbox
    client.post(reverse("bezoekers_day_edit", args=[day.pk]), {"title": "", "opens": "12:00"})
    assert not DayInfo.objects.get(event_day=day).published
    assert "Zondag" not in visitor.get("/api/inhoud.json").content.decode()


def test_the_tag_says_whether_the_public_really_sees_it(client, organiser, saturday):
    act = make_act(saturday, name="Vroeg")
    ActListing.objects.create(act=act, published=True)
    DayInfo.objects.filter(event_day=saturday).update(published=False)
    html = page(client, "bezoekers_timetable", day=saturday)
    assert "Nog niet in de app" in html and ">Zichtbaar<" not in html


def test_a_points_file_with_duplicates_adds_each_point_once(client, organiser, edition):
    row = {"name": "Bar", "category": "eten", "x": 10, "y": 10}
    client.post(reverse("bezoekers_poi_import"), {"punten-file": points_file([row, row, {**row, "name": "BAR"}])})
    assert Poi.objects.count() == 1


def test_the_setup_screen_tells_the_admin_about_the_visitor_address(settings, monkeypatch):
    from festival import security_status

    class Request:
        META = {}

        def get_host(self):
            return "crew.koz.test"

    monkeypatch.setattr(security_status, "request_ip", lambda request: "1.2.3.4")
    texts = lambda: " ".join(item["text"] for item in security_status.checks(Request()))  # noqa: E731
    settings.VISITOR_HOST = ""
    monkeypatch.setenv("VISITOR_HOST", "https://")
    assert "geen geldige hostnaam" in texts()
    settings.VISITOR_HOST = "crew.koz.test"
    assert "hetzelfde adres als de crew-app" in texts()
    settings.VISITOR_HOST = "app.koz.test"
    assert "staat aan op app.koz.test" in texts()


def test_changing_the_stage_at_bands_follows_through_to_the_timetable(client, organiser, saturday, mainstage):
    tent = Stage.objects.create(edition=mainstage.edition, name="Tent", position=1)
    act = make_act(saturday, stage="Mainstage")
    ActListing.objects.create(act=act, stage=mainstage)
    form = client.get(reverse("festival_act_edit", args=[act.pk])).content.decode()
    # Bij Bands kies je uit de podia van de bezoekersapp.
    assert '<option value="Tent">Tent</option>' in form
    client.post(
        reverse("festival_act_edit", args=[act.pk]),
        {"name": act.name, "event_day": saturday.pk, "stage": "Tent", "start_time": "20:00"},
    )
    assert ActListing.objects.get(act=act).stage == tent
    # Geen podium bij Bands is ook geen podium in de timetable.
    client.post(
        reverse("festival_act_edit", args=[act.pk]),
        {"name": act.name, "event_day": saturday.pk, "stage": "", "start_time": "20:00"},
    )
    assert ActListing.objects.get(act=act).stage is None


def test_saving_the_timetable_keeps_the_stage_from_bands(client, organiser, saturday, mainstage):
    act = make_act(saturday, stage="mainstage")
    from bezoekers.forms import ListingForm
    from festival.forms import ActForm

    # Hoofdletters maken geen tweede keuze.
    choices = [value for value, _label in ActForm(instance=act, edition=act.edition).fields["stage"].choices]
    assert choices.count("Mainstage") == 1 and "mainstage" not in choices
    listing = ListingForm(instance=ActListing(act=act), act=act)
    assert listing.initial["stage"] == mainstage.pk


def test_only_a_real_stage_change_at_bands_touches_the_timetable(client, organiser, saturday, mainstage):
    act = make_act(saturday, stage="")
    listing = ActListing.objects.create(act=act, stage=mainstage, published=True)
    # Een andere opslag van de act (bijvoorbeeld de status) laat het podium staan.
    act.name = "Nieuwe naam"
    act.save()
    listing.refresh_from_db()
    assert listing.stage == mainstage
    # Een podium dat verdwijnt, verdwijnt ook bij Bands.
    act.stage = "Mainstage"
    act.save(update_fields=["stage"])
    client.post(reverse("bezoekers_stage_delete", args=[mainstage.pk]))
    act.refresh_from_db()
    assert act.stage == ""


def test_a_text_is_shown_or_hidden_from_the_list(client, organiser, edition):
    block = InfoBlock.objects.create(edition=edition, title="Parkeren", body="Op het veld.")
    url = reverse("bezoekers_info_visible", args=[block.pk])
    assert url in client.get(reverse("bezoekers_info")).content.decode()
    assert client.get(url).status_code == 405
    assert client.post(url, {"visible": "1"}).status_code == 302
    block.refresh_from_db()
    assert block.published
    client.post(url, {"visible": "0"})
    block.refresh_from_db()
    assert not block.published
    assert AuditEvent.objects.filter(action="bezoekers.info_visibility").count() == 2
