"""Na het festival (bezoekers/survey.py), de partners en de routeknop.

De lijst met publieke routes en de onderdelen van het pakket staan in
test_publiek.py; hier wat erin staat, wat de schrijfroute aanneemt, de ene
pushvraag en het beheer.
"""

import json
from datetime import datetime, time, timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from bezoekers import push, survey, texts
from bezoekers.conftest import image_upload
from bezoekers.models import Farewell, FestivalRating, InfoBlock, PublicApp, VisitorMessage
from sponsoring.conftest import make_deal
from sponsoring.models import Deal, Package, Relation, RelationLogo
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

# Zaterdag 8 mei 2027, 14:00 tot 01:00 (conftest.saturday): dicht op 9 mei 01:00.
DURING = timezone.make_aware(datetime(2027, 5, 8, 20, 0))
AFTER = timezone.make_aware(datetime(2027, 5, 9, 10, 0))
FAREWELL_FIELDS = {"title", "body", "photo", "links", "next", "survey"}
SPONSOR_FIELDS = {"id", "name", "url", "logo", "large"}


def package(edition, number, name, price, app_logo, group="Pakket"):
    return Package.objects.create(
        edition=edition, number=number, name=name, group=group, price=price, app_logo=app_logo
    )


def fresh(visitor):
    from django.core.cache import cache

    cache.clear()
    return bundle(visitor)["sponsors"]


@pytest.fixture
def clock(monkeypatch):
    def at(moment):
        monkeypatch.setattr(timezone, "now", lambda: moment)

    return at


def send(visitor, payload, **extra):
    body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
    extra.setdefault("content_type", "application/json")
    return visitor.post("/api/enquete", body, **extra)


def bundle(visitor):
    return json.loads(visitor.get("/api/inhoud.json").content)


# --- De mini-enquête -------------------------------------------------------------


def test_an_answer_is_stored_anonymously(visitor, saturday, clock):
    clock(AFTER)
    response = send(visitor, {"score": 9, "top": ["De sfeer", "De bars", "De sfeer"], "missed": ["Meer toiletten"]})
    assert response.status_code == 204
    assert "no-store" in response["Cache-Control"]
    answer = FestivalRating.objects.get()
    assert (answer.score, answer.top, answer.missed) == (9, ["De sfeer", "De bars"], ["Meer toiletten"])
    # Niets over het toestel of het adres.
    assert {field.name for field in FestivalRating._meta.get_fields()} == {
        "id", "edition", "score", "top", "missed", "created_at",
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"score": 0},
        {"score": 11},
        {"score": True},
        {"score": "8"},
        {"top": ["De sfeer"]},
        {"score": 8, "top": ["Iets wat er niet staat"]},
        {"score": 8, "missed": "Meer toiletten"},
        {"score": 8, "top": [1]},
        {"score": 8, "top": ["De sfeer"] * 13},
        {"score": 8, "naam": "Piet"},
        [8],
        "x",
    ],
)
def test_odd_answers_are_refused(visitor, saturday, clock, payload):
    clock(AFTER)
    assert send(visitor, payload).status_code == 400
    assert not FestivalRating.objects.exists()


def test_only_after_the_festival_and_not_forever(visitor, saturday, clock):
    clock(DURING)
    assert send(visitor, {"score": 8}).status_code == 410
    clock(AFTER + survey.OPEN_FOR)
    assert send(visitor, {"score": 8}).status_code == 410
    clock(AFTER)
    Farewell.objects.create(edition=saturday.edition, survey_open=False)
    assert send(visitor, {"score": 8}).status_code == 410
    assert not FestivalRating.objects.exists()


def test_the_route_wants_small_json(visitor, saturday, clock):
    clock(AFTER)
    assert send(visitor, "score=8", content_type="application/x-www-form-urlencoded").status_code == 415
    assert send(visitor, json.dumps({"score": 8, "top": ["x" * 3000]})).status_code == 413


def test_there_is_a_ceiling_for_all_addresses_together(visitor, saturday, clock, monkeypatch):
    clock(AFTER)
    monkeypatch.setattr(survey, "MAX_ANSWERS", 1)
    assert send(visitor, {"score": 8}).status_code == 204
    refused = send(visitor, {"score": 8})
    assert refused.status_code == 429 and refused["Retry-After"]


def test_a_closed_app_takes_nothing(visitor, saturday, clock):
    clock(AFTER)
    PublicApp.objects.filter(edition=saturday.edition).update(is_open=False)
    assert send(visitor, {"score": 8}).status_code == 404


def test_old_answers_go_away(saturday, edition):
    old = FestivalRating.objects.create(edition=edition, score=7)
    FestivalRating.objects.filter(pk=old.pk).update(created_at=timezone.now() - survey.KEEP_FOR - timedelta(days=1))
    FestivalRating.objects.create(edition=edition, score=8)
    assert survey.tidy() == 1
    assert FestivalRating.objects.count() == 1


# --- De ene pushvraag --------------------------------------------------------------


def test_one_question_the_day_after_at_noon(saturday, edition):
    message = survey.schedule(edition, DURING)
    assert timezone.localtime(message.send_at) == timezone.make_aware(datetime(2027, 5, 9, 12, 0))
    assert message.survey and message.feedback_day is None
    assert survey.schedule(edition, DURING) is None
    assert VisitorMessage.objects.filter(survey=True).count() == 1


def test_the_question_follows_a_later_closing_time_but_stays_away_when_cancelled(saturday, edition):
    from bezoekers.models import DayInfo
    from festival.models import EventDay

    message = survey.schedule(edition, DURING)
    # Er komt een zondag bij, tot 18:00: de vraag schuift naar maandag 12:00.
    sunday = EventDay.objects.create(edition=edition, name="Zondag", date=saturday.date + timedelta(days=1), kind="show")
    DayInfo.objects.create(event_day=sunday, opens=time(12, 0), closes=time(18, 0), published=True)
    survey.schedule(edition, DURING)
    message.refresh_from_db()
    assert timezone.localtime(message.send_at) == timezone.make_aware(datetime(2027, 5, 10, 12, 0))
    message.cancelled_at = DURING
    message.save()
    assert survey.schedule(edition, DURING) is None
    assert VisitorMessage.objects.filter(survey=True).count() == 1


def test_no_question_when_the_survey_is_off(saturday, edition):
    Farewell.objects.create(edition=edition, survey_open=False)
    assert survey.schedule(edition, DURING) is None


def test_the_push_opens_the_farewell_screen(saturday, edition):
    message = survey.schedule(edition, DURING)
    message.sent_at = message.send_at
    message.save()
    items = push.feed(edition, message.send_at + timedelta(minutes=1))["messages"]
    assert items[0]["survey"] is True and items[0]["feedback"] is None


def test_the_service_worker_knows_the_farewell_screen(visitor):
    assert "/#/bedankt" in visitor.get("/sw.js").content.decode()


# --- Het pakket ---------------------------------------------------------------------


def test_the_farewell_goes_out_field_by_field(visitor, saturday, edition):
    Farewell.objects.create(
        edition=edition,
        title="Tot 2028!",
        presale_url="https://tickets.example/koz",
        volunteer_url="javascript:alert(1)",
        survey_top="De sfeer\nDe bars",
    )
    farewell = bundle(visitor)["farewell"]
    assert set(farewell) == FAREWELL_FIELDS
    assert farewell["title"] == "Tot 2028!"
    # Een knop zonder (goed) adres staat er niet.
    assert farewell["links"] == [{"kind": "voorverkoop", "label": "Tickets volgend jaar", "url": "https://tickets.example/koz"}]
    assert farewell["survey"]["top"] == ["De sfeer", "De bars"]
    assert farewell["photo"] is None


def test_without_settings_the_defaults_go_out(visitor, saturday):
    farewell = bundle(visitor)["farewell"]
    assert farewell["title"] and farewell["links"] == []
    assert "Niets, het was top" in farewell["survey"]["missed"]


def test_sponsors_come_from_confirmed_deals_with_a_right_to_a_logo(visitor, saturday, edition):
    """Eén bron: de deals van Sponsoring. Wat de app toont volgt de stand van
    de deal en het recht uit het pakket, niet een tweede lijst."""
    gold = package(edition, 3, "Goud", 700, "normaal")
    main = package(edition, 20, "Stage", 5000, "groot", group="Hoofdsponsor")
    bronze = package(edition, 1, "Brons", 300, "nee")
    def sponsor(name, **fields):
        return Relation.objects.create(name=name, logo_hash="abc", **fields)

    bart = sponsor("Bakker Bart", website="https://bakker.example", email="bart@example.org")
    main_sponsor = sponsor("Zeta Bouw", website="ftp://raar.example")
    make_deal(edition, bart, gold, status=Deal.Status.AGREED)
    make_deal(edition, main_sponsor, main, status=Deal.Status.PAID)
    make_deal(edition, sponsor("Alleen brons"), bronze, status=Deal.Status.AGREED)
    proposed = make_deal(edition, sponsor("Nog niet rond"), gold)
    lost = make_deal(edition, sponsor("Afgevallen"), gold, status=Deal.Status.LOST)
    sponsors = fresh(visitor)
    # Groot eerst, dan de rest.
    assert [(item["name"], item["large"]) for item in sponsors] == [("Zeta Bouw", True), ("Bakker Bart", False)]
    assert all(set(item) == SPONSOR_FIELDS for item in sponsors)
    assert sponsors[0]["url"] is None and sponsors[1]["url"] == "https://bakker.example"
    # Niets over de deal: geen e-mail, bedrag of debiteur.
    assert "bart@example.org" not in visitor.get("/api/inhoud.json").content.decode()
    # Toegezegd: erbij. Afgevallen: weg. Per deal afwijken kan beide kanten op.
    Deal.objects.filter(pk=proposed.pk).update(status=Deal.Status.INVOICED)
    Deal.objects.filter(relation=bart).update(status=Deal.Status.LOST)
    Deal.objects.filter(relation__name="Alleen brons").update(app_logo="groot")
    Deal.objects.filter(relation=main_sponsor).update(app_logo="nee")
    assert [item["name"] for item in fresh(visitor)] == ["Alleen brons", "Nog niet rond"]
    # Zonder logo nog niet in de app.
    Relation.objects.filter(name="Nog niet rond").update(logo_hash="")
    assert [item["name"] for item in fresh(visitor)] == ["Alleen brons"]
    assert lost.status == Deal.Status.LOST


def test_the_route_address(visitor, saturday, edition):
    assert bundle(visitor)["route"] == "Walsbergseweg, Deurne"
    PublicApp.objects.filter(edition=edition).update(address="")
    from django.core.cache import cache

    cache.clear()
    assert bundle(visitor)["route"] is None


def test_images_follow_the_same_rules(visitor, client, organiser, saturday, edition):
    client.post(reverse("bezoekers_farewell"), {"title": "Bedankt", "survey_open": "on", "survey_top": "A", "survey_missed": "B", "picture": image_upload("foto.png")})
    bart = Relation.objects.create(name="Bart")
    deal = make_deal(edition, bart, package(edition, 3, "Goud", 700, "normaal"), status=Deal.Status.AGREED)
    client.post(reverse("sponsoring_relation_edit", args=[bart.pk]), {"name": "Bart", "picture": image_upload("logo.png", size=(300, 100))})
    data = bundle(visitor)
    assert visitor.get(data["farewell"]["photo"]).status_code == 200
    logo = data["sponsors"][0]["logo"]
    assert visitor.get(logo).status_code == 200
    assert visitor.get("/media/bedankt-0000000000000000.jpg").status_code == 404
    # Het logo van een sponsor die niet (meer) in de app staat is er niet.
    Deal.objects.filter(pk=deal.pk).update(status=Deal.Status.LOST)
    assert visitor.get(logo).status_code == 404
    PublicApp.objects.filter(edition=edition).update(is_open=False)
    assert visitor.get(data["farewell"]["photo"]).status_code == 404


# --- Het beheer ---------------------------------------------------------------------


def test_the_admin_saves_the_farewell(client, organiser, saturday, edition):
    page = client.get(reverse("bezoekers_farewell"))
    assert page.status_code == 200 and "12:00" in page.content.decode()
    response = client.post(
        reverse("bezoekers_farewell"),
        {
            "title": "Tot volgend jaar",
            "presale_url": "https://tickets.example",
            "next_date": "2028-05-25",
            "survey_open": "on",
            "survey_top": "De sfeer\n\nDe sfeer\nDe bars",
            "survey_missed": "Meer toiletten",
        },
    )
    assert response.status_code == 302
    farewell = Farewell.objects.get()
    assert farewell.survey_top == "De sfeer\nDe bars"
    assert AuditEvent.objects.filter(action="bezoekers.farewell_changed").exists()


def test_the_admin_refuses_odd_links_and_too_many_choices(client, organiser, saturday, edition):
    many = "\n".join(f"Keuze {n}" for n in range(13))
    response = client.post(
        reverse("bezoekers_farewell"),
        {"title": "x", "presale_url": "ftp://x.example", "survey_open": "on", "survey_top": many, "survey_missed": "A"},
    )
    assert response.status_code == 200
    assert not Farewell.objects.exists()


def test_the_survey_results_are_numbers_on_the_feedback_page(client, organiser, saturday, edition):
    FestivalRating.objects.create(edition=edition, score=8, top=["De sfeer"], missed=["Meer toiletten"])
    FestivalRating.objects.create(edition=edition, score=6, top=["De sfeer", "Weg uit de lijst"])
    result = survey.summary(edition)
    assert result["count"] == 2 and result["average"] == 7
    top = {row["name"]: row["n"] for row in result["top"]}
    assert top["De sfeer"] == 2 and top["Weg uit de lijst"] == 1 and top["De bars"] == 0
    page = client.get(reverse("bezoekers_feedback")).content.decode()
    assert "Het hele festival" in page and "Wat miste je?" in page


def test_the_logo_lives_with_the_relation(client, organiser, saturday, edition):
    """Uploaden bij de relatie: het vinkje "logo ontvangen" gaat vanzelf aan,
    en het overzicht onder Bezoekersapp laat zien wat er in de app staat."""
    bart = Relation.objects.create(name="Bakker Bart")
    deal = make_deal(edition, bart, package(edition, 3, "Goud", 700, "normaal"), status=Deal.Status.AGREED)
    page = client.get(reverse("bezoekers_sponsors")).content.decode()
    assert "Bakker Bart" in page and "Geen logo" in page
    response = client.post(
        reverse("sponsoring_relation_edit", args=[bart.pk]),
        {"name": "Bakker Bart", "country": "NL", "website": "bakker.example", "picture": image_upload("logo.png", size=(300, 100))},
    )
    assert response.status_code == 302
    bart.refresh_from_db()
    deal.refresh_from_db()
    assert bart.logo_hash and bart.website == "https://bakker.example" and deal.logo_received
    assert client.get(reverse("sponsoring_relation_logo", args=[bart.pk, bart.logo_hash])).status_code == 200
    event = AuditEvent.objects.filter(action="sponsoring.relation_updated").latest("sequence")
    assert event.details["fields"] == ["logo", "website"]
    assert "Geen logo" not in client.get(reverse("bezoekers_sponsors")).content.decode()
    # Geen afbeelding: een zin bij het veld, geen serverfout.
    from django.core.files.uploadedfile import SimpleUploadedFile

    bad = client.post(reverse("sponsoring_relation_edit", args=[bart.pk]), {"name": "Bakker Bart", "picture": SimpleUploadedFile("x.png", b"geen plaatje")})
    assert bad.status_code == 200 and "kan niet worden gebruikt" in bad.content.decode()
    client.post(reverse("sponsoring_relation_edit", args=[bart.pk]), {"name": "Bakker Bart", "remove_picture": "on"})
    bart.refresh_from_db()
    assert not bart.logo_hash and not RelationLogo.objects.exists()


def test_the_partner_overview_only_reads(client, organiser, saturday, edition):
    assert client.post(reverse("bezoekers_sponsors"), {"partner-name": "Bart"}).status_code == 405
    assert "Nog geen logo's in de app" in client.get(reverse("bezoekers_sponsors")).content.decode()


def test_the_route_address_can_be_changed(client, organiser, saturday, edition):
    client.post(reverse("bezoekers_route"), {"address": "Walsbergseweg 1, Deurne"})
    assert PublicApp.objects.get(edition=edition).address == "Walsbergseweg 1, Deurne"
    assert "Routeknop" in client.get(reverse("bezoekers_info")).content.decode()


def test_the_admin_needs_the_organisation_module(client, saturday, edition):
    from festival.conftest import make_user

    bart = Relation.objects.create(name="Bart", logo_hash="abc")
    RelationLogo.objects.create(relation=bart, data=b"x")
    client.force_login(make_user("vrijwilliger"))
    for url in (
        reverse("bezoekers_farewell"),
        reverse("bezoekers_sponsors"),
        reverse("sponsoring_relation_edit", args=[bart.pk]),
        reverse("sponsoring_relation_logo", args=[bart.pk, "abc"]),
    ):
        assert client.get(url).status_code in (302, 403)
    assert client.post(reverse("bezoekers_route"), {"address": "x"}).status_code in (302, 403)


# --- De tekst Bereikbaarheid --------------------------------------------------------


def test_the_travel_text_is_completed_once_and_only_if_untouched(edition):
    old = InfoBlock.objects.create(edition=edition, kind="info", title="Bereikbaarheid", body=texts.OLD_TRAVEL, published=True)
    call_command("koz_bezoekersapp_bereikbaarheid")
    old.refresh_from_db()
    assert "station Deurne" in old.body and old.published
    old.body = "Eigen tekst"
    old.save()
    call_command("koz_bezoekersapp_bereikbaarheid")
    old.refresh_from_db()
    assert old.body == "Eigen tekst"
    assert AuditEvent.objects.filter(action="bezoekers.auto_travel_text_2027").count() == 1


def test_the_old_parking_tip_is_replaced_where_it_still_stands(edition):
    """De plek van je fiets gaat nu met de gps, niet meer op de kaart."""
    from uren.audit import record_event

    record_event("bezoekers.auto_travel_text_2027", target=edition, details={})
    before = f"Met de auto: parkeren aan de weg.\n\n{texts.OLD_TRAVEL_TIP}"
    untouched = InfoBlock.objects.create(edition=edition, kind="info", title="Bereikbaarheid", body=before, published=True)
    own = InfoBlock.objects.create(edition=edition, kind="info", title="Bereikbaarheid", body="Eigen tekst", published=False)
    call_command("koz_bezoekersapp_bereikbaarheid")
    untouched.refresh_from_db()
    own.refresh_from_db()
    assert untouched.body == f"Met de auto: parkeren aan de weg.\n\n{texts.TRAVEL_TIP}"
    assert own.body == "Eigen tekst" and not own.published
    call_command("koz_bezoekersapp_bereikbaarheid")
    untouched.refresh_from_db()
    assert untouched.body.count("Mijn fiets staat hier") == 1
