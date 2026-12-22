"""Bezoekersapp stap 2: de schermen, de schakelaar, de teksten en de tellingen.

Zelfde regel als test_publiek.py: faalt hier iets, dan lekt er iets naar
buiten of ligt er een deur open. Los de oorzaak op en pas niet de test aan.
"""

import json

import pytest
from django.urls import reverse

from bezoekers import content
from bezoekers.conftest import VISITOR_HOST, make_act, make_map, publish
from bezoekers.models import InfoBlock, Poi, PublicApp, VisitorCount
from festival.conftest import give, make_user
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db


def close(edition):
    PublicApp.objects.filter(edition=edition).update(is_open=False)
    content.changed()


def bundle(visitor):
    return json.loads(visitor.get("/api/inhoud.json").content)


# --- De schakelaar -------------------------------------------------------------


def test_a_closed_app_shows_nothing(visitor, edition, saturday, mainstage):
    listing = publish(make_act(saturday), mainstage, image=b"x", image_hash="abc")
    site = make_map(edition)
    Poi.objects.create(edition=edition, name="EHBO", category="hulp", x=1, y=1)
    InfoBlock.objects.create(edition=edition, title="Munten", body="€1,99", published=True)
    close(edition)

    page = visitor.get("/").content.decode()
    assert "komt eraan" in page and "app.js" not in page
    data = bundle(visitor)
    assert data == {"open": False, "edition": edition.name, "version": data["version"]}
    assert visitor.get(f"/media/kaart-{site.image_hash}.jpg").status_code == 404
    assert visitor.get(f"/media/act/{listing.act_id}-abc.jpg").status_code == 404
    assert visitor.count({"groep": "2"}).status_code == 404
    assert not VisitorCount.objects.exists()


def test_without_a_switch_the_app_is_closed(client, settings, edition, saturday):
    settings.VISITOR_HOST = VISITOR_HOST
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, VISITOR_HOST]
    publish(make_act(saturday))
    assert not PublicApp.objects.exists()
    response = client.get("/api/inhoud.json", HTTP_HOST=VISITOR_HOST)
    assert json.loads(response.content)["open"] is False
    assert "De Dijk" not in response.content.decode()


def test_an_open_app_serves_the_app_and_its_files(visitor, edition):
    page = visitor.get("/")
    body = page.content.decode()
    assert page.status_code == 200 and "app.js" in body and 'data-sw="/sw.js"' in body
    assert "style=" not in body and "<script>" not in body
    assert "public" in page["Cache-Control"] and not page.cookies

    worker = visitor.get("/sw.js")
    assert worker.status_code == 200 and worker["Content-Type"].startswith("text/javascript")
    assert "app.js" in worker.content.decode() and "/api/inhoud.json" in worker.content.decode()

    manifest = visitor.get("/manifest.webmanifest")
    data = json.loads(manifest.content)
    assert data["start_url"] == "/" and data["display"] == "standalone"
    assert {icon["sizes"] for icon in data["icons"]} == {"192x192", "512x512"}
    assert "Feestbouwers" not in manifest.content.decode().casefold().title()


def test_opening_and_closing_is_for_the_organisation_and_audited(client, organiser, edition, koz_policy):
    response = client.post(reverse("bezoekers_app_open"), {"open": "1"})
    assert response.status_code == 302
    assert PublicApp.is_open_for(edition)
    client.post(reverse("bezoekers_app_open"), {"open": "0"})
    assert not PublicApp.is_open_for(edition)
    actions = list(AuditEvent.objects.filter(action__startswith="bezoekers.app_").order_by("sequence").values_list("action", flat=True))
    assert actions == ["bezoekers.app_opened", "bezoekers.app_closed"]
    # Nog een keer dicht: niets nieuws in het log.
    client.post(reverse("bezoekers_app_open"), {"open": "0"})
    assert AuditEvent.objects.filter(action__startswith="bezoekers.app_").count() == 2


def test_the_status_page_shows_what_is_in_the_app(client, organiser, edition, saturday):
    publish(make_act(saturday))
    body = client.get(reverse("bezoekers_app")).content.decode()
    assert "Acts zichtbaar" in body and "Openzetten" in body and reverse("bezoekers_preview") in body


# --- Het voorbeeld in het beheer ----------------------------------------------


def test_the_preview_shows_what_is_visible_while_the_app_is_closed(client, organiser, edition, saturday, mainstage):
    publish(make_act(saturday, name="Zichtbaar"), mainstage, image=b"x", image_hash="abc")
    from bezoekers.models import ActListing

    ActListing.objects.create(act=make_act(saturday, name="Verborgen"), published=False)
    site = make_map(edition)
    page = client.get(reverse("bezoekers_preview")).content.decode()
    assert "data-preview" in page and "data-sw" not in page and "data-count" not in page
    assert 'rel="manifest"' not in page
    data = client.get(reverse("bezoekers_preview_content")).json()
    assert [act["name"] for act in data["acts"]] == ["Zichtbaar"]
    assert data["acts"][0]["image"] == reverse("bezoekers_listing_image", args=[data["acts"][0]["id"], "abc"])
    assert data["map"]["image"] == reverse("bezoekers_map_image", args=[site.image_hash])
    assert client.get(data["map"]["image"]).status_code == 200
    # De versie verandert met de inhoud: anders houdt de app het oude pakket vast.
    assert client.get(reverse("bezoekers_preview_content")).json()["version"] == data["version"]
    publish(make_act(saturday, name="Nieuw"), mainstage)
    assert client.get(reverse("bezoekers_preview_content")).json()["version"] != data["version"]


def test_the_preview_is_not_on_the_visitor_address(visitor, client, organiser):
    assert visitor.get(reverse("bezoekers_preview")).status_code == 404
    assert visitor.get(reverse("bezoekers_preview_content")).status_code == 404


# --- Teksten ---------------------------------------------------------------------


def test_only_published_texts_go_out_and_only_their_fields(visitor, edition):
    InfoBlock.objects.create(edition=edition, title="Munten", body="Een munt kost €1,99.", published=True)
    InfoBlock.objects.create(edition=edition, title="Concept", body="Geheim", published=False)
    InfoBlock.objects.create(edition=edition, kind="nood", title="Kind kwijt?", body="Meldpunt", published=True)
    data = bundle(visitor)
    assert [(block["kind"], block["title"]) for block in data["info"]] == [("info", "Munten"), ("nood", "Kind kwijt?")]
    assert set(data["info"][0]) == {"id", "kind", "title", "body"}
    assert "Geheim" not in json.dumps(data)


def test_starter_texts_come_hidden_and_once(client, organiser, edition, visitor):
    client.post(reverse("bezoekers_info_seed"))
    from bezoekers.texts import STARTER_TEXTS
    assert InfoBlock.objects.count() == len(STARTER_TEXTS) and not InfoBlock.objects.filter(published=True).exists()
    client.post(reverse("bezoekers_info_seed"))
    assert InfoBlock.objects.count() == len(STARTER_TEXTS)
    assert "Kind kwijt?" in client.get(reverse("bezoekers_info")).content.decode()
    assert bundle(visitor)["info"] == []


def test_making_a_text_visible_is_audited(client, organiser, edition):
    block = InfoBlock.objects.create(edition=edition, title="EHBO", body="Bij de ingang")
    data = {"kind": "nood", "title": "EHBO", "body": "Bij de ingang", "position": 0, "published": "on"}
    assert client.post(reverse("bezoekers_info_edit", args=[block.pk]), data).status_code == 302
    event = AuditEvent.objects.get(action="bezoekers.info_visibility")
    assert event.details == {"title": "EHBO", "visible": True}


def test_text_is_never_html(client, organiser, edition, visitor):
    evil = '<script>alert("x")</script>'
    InfoBlock.objects.create(edition=edition, title=evil, body=evil, published=True)
    assert "<script>alert" not in client.get(reverse("bezoekers_info")).content.decode()
    # In het pakket staat de tekst als tekst; de app zet hem met textContent neer.
    assert bundle(visitor)["info"][0]["body"] == evil


# --- Tellingen -------------------------------------------------------------------


def counted():
    return {(row.question, row.answer): row.count for row in VisitorCount.objects.all()}


def test_answers_are_counted_separately(visitor, edition, saturday):
    response = visitor.count({"postcode": "5751", "groep": "3-4", "dagen": [saturday.pk], "leeftijd": "25-39"})
    assert response.status_code == 204 and not response.cookies
    assert "no-store" in response["Cache-Control"]
    visitor.count({"postcode": "5751", "groep": "2"})
    assert counted() == {
        ("postcode", "5751"): 2,
        ("groep", "3-4"): 1,
        ("groep", "2"): 1,
        ("dag", str(saturday.pk)): 1,
        ("leeftijd", "25-39"): 1,
    }


def test_nothing_else_than_the_known_answers_gets_in(visitor, edition, saturday):
    from festival.models import EventDay

    hidden = EventDay.objects.create(edition=edition, name="Geheim", date="2027-05-09", kind="show")
    for payload in (
        {"naam": "Jan"},
        {"postcode": "5751AB"},
        {"postcode": "0123"},
        {"postcode": 5751},
        {"groep": "12"},
        {"leeftijd": "37"},
        {"dagen": [hidden.pk]},
        {"dagen": [saturday.pk, saturday.pk]},
        {"dagen": [True]},
        {"dagen": "alle"},
        ["postcode"],
        "geen json",
    ):
        assert visitor.count(payload).status_code == 400, payload
    assert visitor.count({"postcode": "buitenland"}).status_code == 204
    assert visitor.count({}).status_code == 204
    assert counted() == {("postcode", "buitenland"): 1}


def test_the_count_route_is_small_and_json_only(visitor, edition):
    assert visitor.count({"groep": "2"}, content_type="text/plain").status_code == 415
    assert visitor.count({"groep": "2"}, content_type="application/x-www-form-urlencoded").status_code == 415
    big = json.dumps({"postcode": "5751", "x": "y" * 2000})
    assert visitor.count(big).status_code == 413
    assert visitor.get("/api/telling").status_code == 405
    for method in ("put", "patch", "delete"):
        assert getattr(__import__("django.test", fromlist=["Client"]).Client(), method)(
            "/api/telling", HTTP_HOST=VISITOR_HOST
        ).status_code == 405
    assert not VisitorCount.objects.exists()


def test_the_count_route_has_a_limit_per_address(visitor, edition, settings):
    settings.RATE_LIMIT_VISITOR_COUNT = 2
    statuses = [visitor.count({"groep": "2"}).status_code for _ in range(4)]
    assert statuses == [204, 204, 429, 429]
    assert counted() == {("groep", "2"): 2}


def test_the_count_route_ignores_cookies_and_needs_no_csrf(settings, edition, visitor):
    from django.test import Client

    strict = Client(enforce_csrf_checks=True)
    user = make_user("orga")
    give(user)
    strict.force_login(user)
    response = strict.post(
        "/api/telling", json.dumps({"groep": "2"}), content_type="application/json", HTTP_HOST=VISITOR_HOST
    )
    assert response.status_code == 204 and not response.cookies


def test_the_count_route_does_not_exist_on_the_crew_address(client, organiser, edition):
    response = client.post("/api/telling", json.dumps({"groep": "2"}), content_type="application/json")
    assert response.status_code in (403, 404, 405)
    assert not VisitorCount.objects.exists()


def test_the_organisation_sees_the_totals(client, organiser, visitor, edition, saturday):
    visitor.count({"postcode": "5751", "groep": "2", "dagen": [saturday.pk]})
    visitor.count({"postcode": "5751"})
    body = client.get(reverse("bezoekers_app")).content.decode()
    assert "5751" in body and "KOZ-Festival" in body


def test_the_page_and_the_bundle_always_agree(visitor, edition):
    """Een ander webproces opende de app, maar dit proces onthoudt nog het dichte
    pakket: dan zegt de voorpagina ook nog "komt eraan". Anders kreeg een
    telefoon de app met een dicht pakket en herlaadde hij steeds opnieuw."""
    close(edition)
    assert bundle(visitor)["open"] is False
    PublicApp.objects.filter(edition=edition).update(is_open=True)  # zonder content.changed()
    assert "komt eraan" in visitor.get("/").content.decode()
    assert bundle(visitor)["open"] is False
    content.changed()
    assert "app.js" in visitor.get("/").content.decode()
    assert bundle(visitor)["open"] is True


def test_the_service_worker_keeps_only_the_app_as_the_start_page(visitor, edition):
    worker = visitor.get("/sw.js").content.decode()
    assert 'url.pathname === "/"' in worker and "isHtml" in worker
    assert "PATIENCE" in worker and "tidy" in worker
