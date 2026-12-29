"""Het bezoekersadres: wat iedereen op internet kan bereiken.

Faalt hier een test, dan lekt er iets naar buiten of ligt er een deur open.
Los de oorzaak op en pas niet de test aan.
"""

import json
from datetime import time

import pytest
from django.urls import reverse

from bezoekers import content, urls_public
from bezoekers.conftest import image_upload, make_act, make_map, publish
from bezoekers.images import ACT_SIDE, read_image
from bezoekers.models import DayInfo, Poi, SiteMap
from festival.conftest import give, make_user

pytestmark = pytest.mark.django_db

# Elke publieke route staat hier bij naam. Een nieuwe route laat deze test
# falen tot iemand hem bewust heeft toegevoegd.
PUBLIC_ROUTES = {
    "pub_index", "pub_content", "pub_map_image", "pub_act_image",
    # Stap 2 (29 november 2026): de service worker, het manifest en de enige
    # route die iets opslaat, de tellingen van de eerste start (test_app.py).
    "pub_sw", "pub_manifest", "pub_count",
    # Pushmeldingen (test_meldingen.py): aan- en afmelden en de berichten.
    "pub_push", "pub_push_stop", "pub_push_feed",
    # Feedback na een dag (1 december 2026, test_feedback.py): anoniem, met limiet.
    "pub_feedback",
    # Het anonieme gebruik (29 december 2026, test_gebruik.py): alleen optellingen.
    "pub_usage",
    # Na het festival (2 december 2026, test_na_afloop.py): de mini-enquête
    # (anoniem, met limiet), de foto van het bedankscherm en de partnerlogo's.
    "pub_survey", "pub_farewell_image", "pub_sponsor_image",
    # Voor koz-festival.nl (20 december 2026, test_website_sponsors.py): de
    # sponsoren per categorie. Alleen naam, website en logo.
    "pub_website_sponsors",
    # De sfeerfoto van een dag (22 december 2026): alleen van een zichtbare dag.
    "pub_day_image",
    # Iets verloren of gevonden melden (22 december 2026, test_gevonden.py): de
    # enige route die gegevens van een persoon aanneemt. Alleen schrijven, met
    # limiet; er komt nooit iets van terug.
    "pub_lost",
}
ACT_FIELDS = {
    "id", "name", "day", "stage", "start", "end", "start_label", "end_label",
    "description", "image", "tribute", "listen",
}


def bundle(visitor):
    response = visitor.get("/api/inhoud.json")
    assert response.status_code == 200
    return json.loads(response.content)


# --- Twee adressen -----------------------------------------------------------


def test_the_public_routes_are_exactly_the_known_ones():
    assert {pattern.name for pattern in urls_public.urlpatterns} == PUBLIC_ROUTES


def test_the_visitor_address_has_no_crew_routes(visitor):
    for name in ("login", "start", "festival_home", "bezoekers_timetable", "bezoekers_map", "manifest"):
        response = visitor.get(reverse(name))
        if name == "start":
            # "/" bestaat op beide adressen, maar is hier de bezoekersapp.
            assert response.status_code == 200 and b"inloggen" not in response.content.lower()
        elif name == "manifest":
            # Zelfde pad, maar het manifest van de bezoekersapp (stap 2), niet
            # dat van de crew-app met haar pictogrammen en kleuren.
            data = json.loads(response.content)
            assert data["background_color"] == "#160F2E", data
            assert all(icon["src"].startswith("/static/bezoekers/") for icon in data["icons"])
        else:
            assert response.status_code == 404, name


def test_a_logged_in_organiser_gets_nothing_extra_on_the_visitor_address(visitor, client):
    user = make_user("orga")
    give(user)
    client.force_login(user)
    assert visitor.get(reverse("bezoekers_timetable")).status_code == 404
    assert visitor.get(reverse("festival_acts")).status_code == 404


def test_the_crew_address_has_no_public_routes(client, settings):
    settings.VISITOR_HOST = "app.koz.test"
    assert client.get("/api/inhoud.json").status_code == 404
    assert client.get("/media/kaart-abc.jpg").status_code == 404


def test_without_a_visitor_host_the_app_is_not_reachable(client, settings):
    settings.VISITOR_HOST = ""
    assert client.get("/api/inhoud.json").status_code == 404


def test_every_spelling_of_the_visitor_host_is_the_visitor_app(client, visitor):
    """Een punt aan het eind, hoofdletters of een poort mogen nooit de
    crew-app op het bezoekersdomein zetten."""
    for host in ("app.koz.test.", "APP.KOZ.TEST", "app.koz.test:443", "App.Koz.Test.:8443"):
        assert client.get("/inloggen/", HTTP_HOST=host).status_code == 404, host
        assert client.get("/api/inhoud.json", HTTP_HOST=host).status_code == 200, host


def test_a_forwarded_host_does_not_switch_apps(client, visitor):
    response = client.get("/api/inhoud.json", HTTP_X_FORWARDED_HOST="app.koz.test")
    assert response.status_code == 404
    response = client.get(
        "/inloggen/", HTTP_HOST="app.koz.test", HTTP_X_FORWARDED_HOST="testserver"
    )
    assert response.status_code == 404


def test_other_hosts_are_refused(client, visitor):
    assert client.get("/api/inhoud.json", HTTP_HOST="evil.example").status_code == 400


def test_only_the_visitor_address_can_share_a_response(rf, settings):
    """De vlag ``allow_public_cache`` werkt alleen op het bezoekersadres en
    nooit samen met een cookie, wat een view ook doet."""
    from django.http import HttpResponse

    from bezoekers.middleware import VisitorHostMiddleware

    settings.VISITOR_HOST = "app.koz.test"
    settings.ALLOWED_HOSTS = ["testserver", "app.koz.test"]

    def shared(request):
        response = HttpResponse("x")
        response["Cache-Control"] = "public, max-age=60"
        response.allow_public_cache = True
        if request.GET.get("cookie"):
            response.set_cookie("sessionid", "geheim")
        return response

    handler = VisitorHostMiddleware(shared)
    assert "public" in handler(rf.get("/", HTTP_HOST="app.koz.test"))["Cache-Control"]
    for request in (rf.get("/"), rf.get("/?cookie=1", HTTP_HOST="app.koz.test")):
        response = handler(request)
        assert response["Cache-Control"] == "private, no-store"
        assert not response.allow_public_cache


def test_only_the_known_routes_take_a_post():
    """Een nieuwe schrijfroute op het bezoekersadres is een bewuste keuze."""
    from bezoekers.middleware import WRITE_PATHS

    assert WRITE_PATHS == {
        "/api/telling", "/api/push", "/api/push/stop", "/api/feedback", "/api/enquete", "/api/gevonden",
        "/api/gebruik",
    }


def test_only_named_fields_of_a_point_leave_the_building(visitor, edition, saturday):
    from bezoekers.models import MenuItem

    stall = Poi.objects.create(edition=edition, name="Frietkraam", category="eten", x=10, y=20)
    MenuItem.objects.create(poi=stall, name="Friet", price=2, note="met mayo", vegetarian=True)
    make_map(edition)
    (poi,) = bundle(visitor)["pois"]
    assert set(poi) == {"id", "name", "category", "x", "y", "description", "menu", "crowd", "crowd_at"}
    assert poi["menu"] == [
        {"name": "Friet", "price": 2.0, "note": "met mayo", "vegetarian": True, "alcohol_free": False}
    ]


def test_public_routes_are_read_only(visitor):
    for path in ("/", "/api/inhoud.json", "/media/kaart-abc.jpg", "/media/act/1-abc.jpg", "/media/dag/1-abc.jpg"):
        assert visitor.post(path).status_code == 405, path


def test_anything_but_reading_stops_at_the_door(settings, saturday):
    """Een echte anonieme POST (met CSRF-controle aan, zoals in productie)
    komt niet bij de CSRF-pagina van de crew-app, de domeinlock of het inlezen
    van een upload: het bezoekersadres geeft meteen een kale 405."""
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.test import Client

    settings.VISITOR_HOST = "app.koz.test"
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "app.koz.test"]
    strict = Client(enforce_csrf_checks=True)
    upload = SimpleUploadedFile("groot.bin", b"x" * 1024)
    for method in (strict.post, strict.put, strict.patch, strict.delete):
        for path in ("/", "/api/inhoud.json", "/bestaat-niet/", "/inloggen/"):
            response = method(path, {"f": upload}, HTTP_HOST="app.koz.test")
            assert response.status_code == 405, (method.__name__, path)
            assert response["Allow"] == "GET, HEAD" and not response.content
            cache_control = response["Cache-Control"]
            assert "private" in cache_control and "no-store" in cache_control
            upload.seek(0)


def test_cookies_are_ignored_on_the_visitor_address(client, visitor, saturday):
    """Er is op het bezoekersadres nooit een ingelogde gebruiker: een
    sessiecookie van de crew-app verandert niets en wordt niet eens bekeken."""
    user = make_user("orga")
    give(user)
    client.force_login(user)
    plain = visitor.get("/api/inhoud.json")
    with_bogus = visitor.get("/api/inhoud.json", HTTP_COOKIE="sessionid=verzonnen; csrftoken=x")
    for response in (plain, with_bogus, visitor.get("/")):
        assert response.status_code == 200 and not response.cookies
        assert "public" in response["Cache-Control"] and "Cookie" not in response.get("Vary", "")
    assert plain.content == with_bogus.content


def test_a_failed_precondition_is_never_a_shared_answer(visitor, saturday):
    """If-Match en If-Unmodified-Since zouden een 412 geven; in een gedeelde
    cache zou die de app voor iedereen breken."""
    for extra in (
        {"HTTP_IF_MATCH": '"iets-anders"'},
        {"HTTP_IF_UNMODIFIED_SINCE": "Sat, 01 Jan 2000 00:00:00 GMT"},
    ):
        response = visitor.get("/api/inhoud.json", **extra)
        assert response.status_code == 200 and json.loads(response.content)["edition"], extra


def test_unknown_pages_give_a_plain_404(visitor, rf):
    """De foutpagina's van de crew-app verwijzen naar routes die hier niet
    bestaan; het bezoekersadres heeft daarom eigen, kale foutpagina's."""
    from django.urls import get_resolver

    assert visitor.get("/bestaat-niet/").status_code == 404
    resolver = get_resolver("bezoekers.urls_public")
    for status in (404, 500):
        handler = resolver.resolve_error_handler(status)
        assert handler.__module__ == "bezoekers.views_public", status
    response = resolver.resolve_error_handler(404)(rf.get("/bestaat-niet/"), None)
    assert response.status_code == 404 and "Niet gevonden" in response.content.decode()
    assert "inloggen" not in response.content.decode().lower()


# --- Wat naar buiten gaat ----------------------------------------------------


def test_only_named_fields_of_an_act_leave_the_building(visitor, saturday, mainstage, organiser):
    act = make_act(
        saturday,
        contact_name="Tourmanager Geheim",
        contact_phone="06 12345678",
        description="Wil geen pers backstage",
        people=8,
        arrival_time=time(17, 7),
        host=organiser,
        stage="Mainstage",
    )
    publish(act, mainstage, description="Hollandse rock")
    response = visitor.get("/api/inhoud.json")
    body = response.content.decode()
    for secret in ("Tourmanager", "12345678", "geen pers", "17:07", organiser.full_name):
        assert secret not in body, secret
    (item,) = json.loads(body)["acts"]
    assert set(item) == ACT_FIELDS
    assert item["name"] == "De Dijk" and item["description"] == "Hollandse rock"
    assert item["stage"] == mainstage.pk and item["day"] == saturday.pk
    assert item["start"].startswith("2027-05-08T21:30") and item["start_label"] == "21:30"


def test_the_bundle_has_exactly_the_known_sections(visitor, saturday):
    assert set(bundle(visitor)) == {
        "open", "edition", "days", "stages", "acts", "map", "pois", "categories", "info", "version",
        # De speurtocht (29 november 2026); de velden bewaakt test_speurtocht.py.
        "hunt",
        # De noodmelding (30 november 2026); de velden bewaakt test_stap4.py.
        "alert",
        # Routeknop, bedankscherm en partners (2 december 2026); de velden
        # bewaakt test_na_afloop.py.
        "route", "farewell", "sponsors",
    }


def test_hidden_and_unfinished_acts_stay_inside(visitor, saturday, mainstage):
    from bezoekers.models import ActListing

    make_act(saturday, name="Zonder vermelding")
    ActListing.objects.create(act=make_act(saturday, name="Verborgen"), published=False)
    publish(make_act(saturday, name="Zonder tijd", start=None, end=None))
    publish(make_act(saturday, name="Zichtbaar"), mainstage)
    assert [act["name"] for act in bundle(visitor)["acts"]] == ["Zichtbaar"]


def test_a_hidden_day_takes_its_acts_along(visitor, saturday):
    publish(make_act(saturday))
    DayInfo.objects.filter(event_day=saturday).update(published=False)
    data = bundle(visitor)
    assert saturday.pk not in [day["id"] for day in data["days"]]
    assert data["acts"] == []


def test_build_days_are_not_public(visitor, edition):
    from festival.models import EventDay

    EventDay.objects.create(edition=edition, name="Opbouw 1", date="2027-05-01", kind="opbouw")
    assert "Opbouw 1" not in [day["name"] for day in bundle(visitor)["days"]]


def test_after_midnight_belongs_to_the_festival_night(visitor, saturday):
    publish(make_act(saturday, name="Afsluiter", start=time(0, 15), end=time(1, 0)))
    publish(make_act(saturday, name="Opener", start=time(14, 30), end=time(15, 15)))
    data = bundle(visitor)
    assert [act["name"] for act in data["acts"]] == ["Opener", "Afsluiter"]
    assert data["acts"][1]["start"].startswith("2027-05-09T00:15")
    day = next(day for day in data["days"] if day["id"] == saturday.pk)
    assert day["opens"].startswith("2027-05-08T14:00")
    assert day["closes"].startswith("2027-05-09T01:00")


def test_a_show_day_is_hidden_until_someone_shows_it(visitor, edition, saturday):
    """Een dag die onder Inrichting wordt toegevoegd staat niet vanzelf op
    internet, en zijn acts ook niet."""
    from festival.models import EventDay

    secret = EventDay.objects.create(
        edition=edition, name="Geheime extra dag", date="2027-05-09", kind="show"
    )
    publish(make_act(secret, name="Verrassingsact"))
    body = visitor.get("/api/inhoud.json").content.decode()
    assert "Geheime extra dag" not in body and "Verrassingsact" not in body

    # Openingstijden invullen maakt hem nog niet zichtbaar; het vinkje wel.
    info = DayInfo.objects.create(event_day=secret, opens=time(14, 0))
    content.changed()
    assert "Verrassingsact" not in visitor.get("/api/inhoud.json").content.decode()
    info.published = True
    info.save()
    content.changed()
    assert "Verrassingsact" in visitor.get("/api/inhoud.json").content.decode()


def test_only_stages_with_a_visible_act_are_named(visitor, saturday, mainstage, edition):
    from bezoekers.models import Stage

    Stage.objects.create(edition=edition, name="Geheim podium")
    assert bundle(visitor)["stages"] == []
    publish(make_act(saturday), mainstage)
    content.changed()
    assert [stage["name"] for stage in bundle(visitor)["stages"]] == ["Mainstage"]


def test_only_active_points_are_on_the_map(visitor, edition, saturday, mainstage):
    ehbo = Poi.objects.create(edition=edition, name="EHBO", category="hulp", x=10, y=20)
    hidden = Poi.objects.create(edition=edition, name="Crewkeet", x=50, y=50, active=False)
    mainstage.poi = hidden
    mainstage.save()
    publish(make_act(saturday), mainstage)
    make_map(edition)
    data = bundle(visitor)
    assert [(poi["name"], poi["x"], poi["y"]) for poi in data["pois"]] == [("EHBO", 10.0, 20.0)]
    # Een podium verwijst niet naar een punt dat het publiek niet ziet.
    assert data["stages"][0]["poi"] is None and str(hidden.pk) != str(ehbo.pk)
    assert "Crewkeet" not in json.dumps(data)


def test_a_map_in_progress_shows_nothing(visitor, edition):
    """Een kaart begint verborgen; zolang zij verborgen is, gaan ook de
    punten niet naar buiten."""
    site = make_map(edition, published=False)
    Poi.objects.create(edition=edition, name="Kassa", x=10, y=20)
    data = bundle(visitor)
    assert data["map"] is None and data["pois"] == []
    assert visitor.get(f"/media/kaart-{site.image_hash}.jpg").status_code == 404


# --- Cache en koppen ---------------------------------------------------------


def test_the_bundle_may_be_cached_by_everyone(visitor, saturday):
    response = visitor.get("/api/inhoud.json")
    assert response["Cache-Control"] == "public, max-age=60"
    assert "Cookie" not in response.get("Vary", "")
    assert not response.cookies
    assert response["Content-Security-Policy"]
    etag = response["ETag"]
    assert json.loads(response.content)["version"] == etag.strip('"')

    for validator in (etag, f"W/{etag}", f'"oud", {etag}', "*"):
        again = visitor.get("/api/inhoud.json", HTTP_IF_NONE_MATCH=validator)
        assert again.status_code == 304, validator
        assert again["Cache-Control"] == "public, max-age=60" and not again.content
    assert visitor.get("/api/inhoud.json", HTTP_IF_NONE_MATCH='"oud"').status_code == 200


def test_the_version_changes_with_the_content(visitor, saturday):
    first = visitor.get("/api/inhoud.json")["ETag"]
    publish(make_act(saturday))
    content.changed()
    assert visitor.get("/api/inhoud.json")["ETag"] != first


def test_errors_are_never_shared(visitor):
    for path in ("/bestaat-niet/", "/media/kaart-nep.jpg", "/media/act/1-nep.jpg", "/media/dag/1-nep.jpg"):
        response = visitor.get(path)
        assert response.status_code == 404 and "no-store" in response["Cache-Control"], path


def test_search_engines_skip_the_data(visitor, saturday):
    assert visitor.get("/api/inhoud.json")["X-Robots-Tag"] == "noindex"


# --- Afbeeldingen ------------------------------------------------------------


def act_photo(day, **extra):
    data, image_hash, *_ = read_image(image_upload("band.png"), ACT_SIDE)
    listing = publish(make_act(day, **extra), image=data, image_hash=image_hash)
    return listing, f"/media/act/{listing.act_id}-{image_hash}.jpg"


def test_an_act_photo_is_public_only_while_the_act_is(visitor, saturday):
    listing, url = act_photo(saturday)
    assert bundle(visitor)["acts"][0]["image"] == url
    response = visitor.get(url)
    assert response.status_code == 200 and response["Content-Type"] == "image/jpeg"
    # Kort genoeg om een foto die weg moet ook echt weg te krijgen.
    assert response["Cache-Control"] == "public, max-age=3600"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Robots-Tag"] == "noindex"
    assert visitor.get(url.replace(listing.image_hash, "0" * 16)).status_code == 404

    listing.published = False
    listing.save()
    assert visitor.get(url).status_code == 404


def test_a_photo_follows_the_same_rules_as_the_bundle(visitor, saturday, edition):
    """Een foto is nooit te zien van iets dat niet in het pakket staat: niet
    van een verborgen dag, niet zonder begintijd, niet van een eerdere editie."""
    from festival.models import Edition, EventDay

    _, no_time = act_photo(saturday, name="Zonder tijd", start=None, end=None)
    assert visitor.get(no_time).status_code == 404

    _, url = act_photo(saturday, name="Zichtbaar")
    assert visitor.get(url).status_code == 200
    DayInfo.objects.filter(event_day=saturday).update(published=False)
    assert visitor.get(url).status_code == 404
    DayInfo.objects.filter(event_day=saturday).update(published=True)

    unlisted = EventDay.objects.create(edition=edition, name="Extra", date="2027-05-09", kind="show")
    _, hidden = act_photo(unlisted, name="Embargo")
    assert visitor.get(hidden).status_code == 404

    Edition.objects.create(name="KOZ 2028", is_current=True)
    assert visitor.get(url).status_code == 404


def test_the_map_image_is_served_by_its_hash(visitor, edition):
    site = make_map(edition)
    info = bundle(visitor)["map"]
    assert (info["width"], info["height"]) == (1200, 800)
    assert visitor.get(info["image"]).status_code == 200
    assert visitor.get("/media/kaart-nep.jpg").status_code == 404
    site.published = False
    site.save()
    assert visitor.get(info["image"]).status_code == 404


def test_nothing_of_the_original_file_survives(edition):
    """Geen locatie, geen commentaar, geen kleurprofiel: de opgeslagen JPEG is
    helemaal van ons."""
    import io

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    exif = Image.Exif()
    exif[0x010E] = "Geheime beschrijving"  # ImageDescription
    exif[0x0112] = 6  # Orientation: een kwartslag gedraaid
    source = io.BytesIO()
    Image.new("RGB", (400, 200), (10, 120, 200)).save(
        source, format="JPEG", exif=exif, comment=b"Geheim commentaar"
    )
    assert b"Geheim" in source.getvalue()

    data, _, width, height = read_image(SimpleUploadedFile("foto.jpg", source.getvalue()), 900)
    assert b"Geheim" not in data
    stored = Image.open(io.BytesIO(data))
    assert not stored.getexif() and "comment" not in stored.info
    # Wel rechtop gezet, zoals de telefoon hem bedoelde.
    assert (width, height) == (200, 400)


def test_a_broken_file_is_a_form_error_not_a_crash():
    from django.core.exceptions import ValidationError
    from django.core.files.uploadedfile import SimpleUploadedFile

    for junk in (b"\x89PNG\r\n\x1a\n" + b"\x00" * 40, b"\xff\xd8\xff\xe0" + b"\x00" * 10, b"RIFF0000WEBPVP8 "):
        with pytest.raises(ValidationError):
            read_image(SimpleUploadedFile("kapot.png", junk), 900)


def test_upload_routes_take_one_photo_and_no_more(client, organiser):
    """De plattegrond en de actfoto mogen één foto groot zijn (de 2 MB van een
    gewoon formulier is te weinig voor een kaart), maar geen tien: de
    verzoekgrens van festival/middleware.py weigert vóór het inlezen."""
    from festival.files import MAX_IMAGE_BYTES
    from festival.middleware import DEFAULT_LIMIT, UPLOAD_LIMIT, limit_for

    for name, args in (("bezoekers_map", []), ("bezoekers_listing_edit", [1]), ("bezoekers_day_edit", [1])):
        limit = limit_for(reverse(name, args=args))
        assert MAX_IMAGE_BYTES < limit < UPLOAD_LIMIT, name
    assert limit_for(reverse("bezoekers_poi_import")) == DEFAULT_LIMIT
    response = client.post(
        reverse("bezoekers_map"),
        data=b"x",
        content_type="multipart/form-data; boundary=x",
        CONTENT_LENGTH=str(MAX_IMAGE_BYTES + 3 * 1024 * 1024),
    )
    assert response.status_code == 413
    assert not SiteMap.objects.exists()


# --- Na de review van 29 november (samenvoegen met koz) ------------------------


def test_the_door_answer_has_the_security_headers(settings):
    """Ook de kale 405 van het bezoekersadres krijgt CSP en de andere koppen."""
    from django.test import Client

    settings.VISITOR_HOST = "app.koz.test"
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "app.koz.test"]
    response = Client().post("/", {}, HTTP_HOST="app.koz.test")
    assert response.status_code == 405
    assert "default-src 'self'" in response["Content-Security-Policy"]
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in response["Cache-Control"]


def test_one_crooked_act_does_not_break_the_app_for_everyone(visitor, saturday):
    """Een act die naar een dag van een andere editie wijst (een fout, een
    import) blijft weg; het pakket en de andere acts werken gewoon."""
    from festival.models import Edition, EventDay

    other = Edition.objects.create(name="KOZ 2028")
    stray_day = EventDay.objects.create(edition=other, name="Elders", date="2028-05-06", kind="show")
    DayInfo.objects.create(event_day=stray_day, published=True)
    stray = make_act(saturday, name="Scheef")
    stray.event_day = stray_day
    stray.save()
    publish(stray)
    publish(make_act(saturday, name="Recht"))
    assert [act["name"] for act in bundle(visitor)["acts"]] == ["Recht"]


def test_a_failing_conversion_is_a_form_error(monkeypatch):
    from django.core.exceptions import ValidationError

    from bezoekers import images

    def broken(*args, **kwargs):
        raise OSError("kapot bij het omzetten")

    monkeypatch.setattr(images, "_as_jpeg", broken)
    with pytest.raises(ValidationError):
        read_image(image_upload(), 900)


def test_strangers_cannot_send_big_requests_anywhere(client):
    """Zonder sessie geldt overal de gewone grens: wie niet is ingelogd kan
    niets uploaden en hoeft dus ook niets groots te laten inlezen."""
    from festival.middleware import DEFAULT_LIMIT

    for path in (reverse("bezoekers_map"), reverse("festival_attachment_add", args=[1])):
        response = client.post(
            path, data=b"x", content_type="multipart/form-data; boundary=x",
            CONTENT_LENGTH=str(DEFAULT_LIMIT + 1),
        )
        assert response.status_code == 413, path


# --- Sfeerfoto van een dag, tribute en luisterlink (22 december 2026) ----------


DAY_FIELDS = {"id", "name", "date", "opens", "closes", "image"}


def test_only_named_fields_of_a_day_leave_the_building(visitor, saturday):
    for day in bundle(visitor)["days"]:
        assert set(day) == DAY_FIELDS


def test_a_day_photo_is_public_only_while_the_day_is(visitor, saturday, edition):
    data, image_hash, *_ = read_image(image_upload("sfeer.png"), ACT_SIDE)
    DayInfo.objects.filter(event_day=saturday).update(image=data, image_hash=image_hash)
    url = f"/media/dag/{saturday.pk}-{image_hash}.jpg"
    day = next(day for day in bundle(visitor)["days"] if day["id"] == saturday.pk)
    assert day["image"] == url
    response = visitor.get(url)
    assert response.status_code == 200 and response["Content-Type"] == "image/jpeg"
    assert response["Cache-Control"] == "public, max-age=3600"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Robots-Tag"] == "noindex"
    assert visitor.get(url.replace(image_hash, "0" * 16)).status_code == 404
    assert visitor.post(url).status_code == 405

    DayInfo.objects.filter(event_day=saturday).update(published=False)
    assert visitor.get(url).status_code == 404
    DayInfo.objects.filter(event_day=saturday).update(published=True)
    assert visitor.get(url).status_code == 200

    # Niet van een eerdere editie.
    from festival.models import Edition

    Edition.objects.create(name="KOZ 2028", is_current=True)
    assert visitor.get(url).status_code == 404


def test_the_organiser_sets_and_removes_a_day_photo(client, organiser, saturday):
    url = reverse("bezoekers_day_edit", args=[saturday.pk])
    base = {"title": "", "opens": "14:00", "closes": "01:00", "published": "on"}
    assert client.post(url, {**base, "photo": image_upload("sfeer.png")}).status_code == 302
    info = DayInfo.objects.get(event_day=saturday)
    assert info.image_hash and bytes(info.image)[:2] == b"\xff\xd8"
    assert client.get(reverse("bezoekers_day_image", args=[saturday.pk, info.image_hash])).status_code == 200

    from django.core.files.uploadedfile import SimpleUploadedFile

    broken = SimpleUploadedFile("kapot.jpg", b"geen foto", content_type="image/jpeg")
    response = client.post(url, {**base, "photo": broken})
    assert response.status_code == 200 and response.context["form"].errors.get("photo")
    assert DayInfo.objects.get(event_day=saturday).image_hash == info.image_hash

    assert client.post(url, {**base, "remove_photo": "on"}).status_code == 302
    assert DayInfo.objects.get(event_day=saturday).image_hash == ""


def test_the_listen_link_only_goes_to_spotify_or_youtube(saturday):
    from bezoekers.forms import ListingForm
    from bezoekers.models import ActListing

    act = make_act(saturday)

    def errors(url):
        form = ListingForm(
            {"name": act.name, "event_day": saturday.pk, "listen_url": url}, instance=ActListing(act=act), act=act
        )
        form.is_valid()
        return form.errors.get("listen_url")

    assert errors("https://open.spotify.com/artist/abc") is None
    assert errors("https://youtu.be/abc") is None
    assert errors("http://open.spotify.com/artist/abc")
    assert errors("https://evil.example/open.spotify.com")
    assert errors("javascript:alert(1)")
    assert errors("https://evil.example\\@open.spotify.com/x")
    assert errors("https://naam@open.spotify.com/x")
    assert errors("https://open.spotify.com:8443/x")
    # Zonder https:// ervoor geplakt: dat vullen we aan.
    assert errors("open.spotify.com/artist/abc") is None
    assert errors("https://m.youtube.com/watch?v=abc") is None


def test_tribute_and_listen_are_in_the_bundle(visitor, saturday):
    publish(make_act(saturday, name="Bad Medicine"), tribute_of="Bon Jovi", listen_url="https://open.spotify.com/artist/abc")
    act = bundle(visitor)["acts"][0]
    assert act["tribute"] == "Bon Jovi" and act["listen"] == "https://open.spotify.com/artist/abc"
