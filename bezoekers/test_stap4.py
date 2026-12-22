"""Stap 4 (30 november 2026): noodmelding, drukte, veelgestelde vragen,
paklijst, de volgorde van de dagen en het eenmalig klaarzetten van de teksten.

De toegang tot de nieuwe beheerroutes (login, module, actief account) testen
test_beheer.py en festival/test_beveiliging.py voor elke route; er is geen
publieke route bijgekomen (test_publiek.py).
"""

import json
from datetime import date, time, timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from bezoekers import texts
from bezoekers.conftest import make_map
from bezoekers.models import DayInfo, InfoBlock, Poi, PublicApp
from festival.models import Edition, EventDay
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

POI_FIELDS = {"id", "name", "category", "x", "y", "description", "crowd", "crowd_at", "menu"}


def bundle(visitor):
    return json.loads(visitor.get("/api/inhoud.json").content)


# --- Wat naar buiten gaat -------------------------------------------------------


def test_days_are_in_the_order_they_open(visitor, edition):
    evening = EventDay.objects.create(edition=edition, name="A-Cantus", date=date(2027, 5, 6), kind="show")
    afternoon = EventDay.objects.create(edition=edition, name="Z-Kids", date=date(2027, 5, 6), kind="show")
    DayInfo.objects.create(event_day=evening, opens=time(19, 0), published=True)
    DayInfo.objects.create(event_day=afternoon, opens=time(14, 0), published=True)
    names = [day["name"] for day in bundle(visitor)["days"]]
    assert [name for name in names if name in {"Z-Kids", "A-Cantus"}] == ["Z-Kids", "A-Cantus"]


def test_no_alert_until_one_is_switched_on(visitor, edition):
    assert bundle(visitor)["alert"] is None
    PublicApp.objects.filter(edition=edition).update(
        alert_title="Onweer", alert_body="Ga naar de tent.", alert_active=False, alert_at=timezone.now()
    )
    assert bundle(visitor)["alert"] is None


def test_only_recent_crowd_leaves_and_points_keep_their_fields(visitor, edition):
    make_map(edition)
    now = timezone.now()
    Poi.objects.create(edition=edition, name="Bar", category="eten", x=1, y=1, crowd="druk", crowd_at=now)
    Poi.objects.create(
        edition=edition, name="Food", category="eten", x=2, y=2, crowd="vol", crowd_at=now - timedelta(hours=2)
    )
    pois = {poi["name"]: poi for poi in bundle(visitor)["pois"]}
    assert all(set(poi) == POI_FIELDS for poi in pois.values())
    assert pois["Bar"]["crowd"] == "druk" and pois["Bar"]["crowd_at"]
    # Een oude tik telt niet: liever niets dan een verouderd "rustig".
    assert pois["Food"]["crowd"] == "" and pois["Food"]["crowd_at"] is None


def test_faq_and_packing_list_leave_with_their_kind(visitor, edition):
    InfoBlock.objects.create(edition=edition, kind="vraag", title="Mag ik mijn hond meenemen?", body="Nee.", published=True)
    InfoBlock.objects.create(edition=edition, kind="paklijst", title="Niet vergeten", body="- Ticket", published=True)
    InfoBlock.objects.create(edition=edition, kind="vraag", title="Concept", body="Geheim", published=False)
    info = bundle(visitor)["info"]
    assert {(block["kind"], block["title"]) for block in info} == {
        ("vraag", "Mag ik mijn hond meenemen?"), ("paklijst", "Niet vergeten"),
    }


# --- De noodmelding ---------------------------------------------------------------


def test_the_alert_goes_on_and_off_audited(client, organiser, edition, visitor, koz_policy):
    url = reverse("bezoekers_alert")
    response = client.post(url, {"alert_title": "Onweer op komst", "alert_body": "Ga naar de tent bij de ingang."})
    assert response.status_code == 302
    alert = bundle(visitor)["alert"]
    assert alert["title"] == "Onweer op komst" and alert["body"] == "Ga naar de tent bij de ingang."
    assert set(alert) == {"id", "title", "body"}
    first_id = alert["id"]
    assert "Onweer op komst" in client.get(reverse("bezoekers_app")).content.decode()
    # Een nieuwe melding krijgt een nieuw id, zodat wie de vorige wegtikte hem ziet.
    app = PublicApp.objects.get(edition=edition)
    app.alert_at = timezone.now() - timedelta(minutes=5)
    app.save()
    client.post(url, {"alert_title": "Ontruiming", "alert_body": ""})
    assert bundle(visitor)["alert"]["id"] != first_id
    client.post(url, {"action": "uit"})
    assert bundle(visitor)["alert"] is None
    assert AuditEvent.objects.filter(action="bezoekers.alert_on").count() == 2
    assert AuditEvent.objects.filter(action="bezoekers.alert_off").count() == 1


def test_an_alert_needs_a_title(client, organiser, edition, visitor):
    client.post(reverse("bezoekers_alert"), {"alert_title": "", "alert_body": "Iets"})
    assert bundle(visitor)["alert"] is None
    assert not AuditEvent.objects.filter(action="bezoekers.alert_on").exists()


# --- Drukte ----------------------------------------------------------------------


def test_crowd_is_set_with_one_tap_and_audited(client, organiser, edition, visitor):
    make_map(edition)
    bar = Poi.objects.create(edition=edition, name="Bar", category="eten", x=1, y=1)
    page = client.get(reverse("bezoekers_crowd")).content.decode()
    assert "Bar" in page
    client.post(reverse("bezoekers_crowd_set", args=[bar.pk]), {"crowd": "vol"})
    bar.refresh_from_db()
    assert bar.crowd == "vol" and bar.crowd_at
    assert bundle(visitor)["pois"][0]["crowd"] == "vol"
    client.post(reverse("bezoekers_crowd_set", args=[bar.pk]), {"crowd": ""})
    bar.refresh_from_db()
    assert bar.crowd == "" and bar.crowd_at is None
    assert AuditEvent.objects.filter(action="bezoekers.crowd").count() == 2


def test_crowd_only_takes_known_values_and_places(client, organiser, edition):
    bar = Poi.objects.create(edition=edition, name="Bar", category="eten", x=1, y=1)
    stage = Poi.objects.create(edition=edition, name="Mainstage", category="podium", x=1, y=1)
    client.post(reverse("bezoekers_crowd_set", args=[bar.pk]), {"crowd": "<script>"})
    bar.refresh_from_db()
    assert bar.crowd == ""
    # Een podium of de EHBO staat niet op het scherm Drukte en kan ook niet.
    assert client.post(reverse("bezoekers_crowd_set", args=[stage.pk]), {"crowd": "druk"}).status_code == 404
    assert "Mainstage" not in client.get(reverse("bezoekers_crowd")).content.decode()


def test_crowd_of_another_edition_does_not_exist_here(client, organiser):
    other = Edition.objects.create(name="KOZ 2020")
    bar = Poi.objects.create(edition=other, name="Oude bar", category="eten", x=1, y=1)
    assert client.post(reverse("bezoekers_crowd_set", args=[bar.pk]), {"crowd": "druk"}).status_code == 404
    bar.refresh_from_db()
    assert bar.crowd == ""


# --- Teksten -----------------------------------------------------------------------


def test_the_starter_texts_add_only_what_is_missing(client, organiser, edition):
    InfoBlock.objects.create(edition=edition, title="Munten en betalen", body="Eigen tekst", published=True)
    client.post(reverse("bezoekers_info_seed"))
    assert InfoBlock.objects.filter(edition=edition).count() == len(texts.STARTER_TEXTS)
    assert InfoBlock.objects.get(title="Munten en betalen").body == "Eigen tekst"
    assert not InfoBlock.objects.filter(published=True).exclude(title="Munten en betalen").exists()
    assert reverse("bezoekers_info_seed") not in client.get(reverse("bezoekers_info")).content.decode()


def test_starter_texts_do_not_contradict_the_house_rules():
    """Plastic flessen en eigen eten mogen niet mee (www.koz-festival.nl):
    dan mag de paklijst ze ook niet aanraden."""
    packing = " ".join(body.lower() for kind, _, body in texts.STARTER_TEXTS if kind == InfoBlock.Kind.PACKING)
    for word in ("flesje", "fles", "tussendoortje", "eten"):
        assert word not in packing, word


def test_the_one_off_text_command_publishes_only_finished_texts_once(edition):
    InfoBlock.objects.create(edition=edition, title="KOZ Kids", body="Eigen tekst", published=False)
    call_command("koz_bezoekersapp_teksten")
    blocks = {block.title: block for block in InfoBlock.objects.filter(edition=edition)}
    assert len(blocks) == len(texts.STARTER_TEXTS)
    # Al bestaande teksten blijven zoals ze zijn, ook verborgen.
    assert blocks["KOZ Kids"].body == "Eigen tekst" and not blocks["KOZ Kids"].published
    assert blocks["Huisregels"].published and blocks["Niet vergeten"].published
    assert blocks["Bereikbaarheid"].published and "Walsbergseweg" in blocks["Bereikbaarheid"].body
    assert blocks["EHBO"].published
    assert not any(block.published for block in blocks.values() if "[" in block.body)
    # Eén keer: wat de organisatie daarna verandert, blijft staan.
    InfoBlock.objects.filter(title="Huisregels").update(published=False)
    call_command("koz_bezoekersapp_teksten")
    assert not InfoBlock.objects.get(title="Huisregels").published
    assert AuditEvent.objects.filter(action="bezoekers.auto_texts_2027").count() == 1


def show_day(edition, name, day):
    event_day = EventDay.objects.create(edition=edition, name=name, date=day, kind="show")
    DayInfo.objects.create(event_day=event_day, opens=time(15, 0), closes=time(1, 0), published=True)
    return event_day


def test_the_text_command_puts_the_known_set_times_in_the_timetable(edition, visitor):
    from bezoekers.models import ActListing, Stage
    from festival.models import Act

    cantus = show_day(edition, "KOZ-Cantus", date(2027, 5, 6))
    tribute = show_day(edition, "KOZ-Tribute", date(2027, 5, 7))
    groove_poi = Poi.objects.create(edition=edition, name="KOZ Groove", category="podium", x=5, y=5)
    # Bij Bands al aangemaakt, met een eigen tijd: niet dubbel, tijd blijft.
    own = Act.objects.create(edition=edition, event_day=tribute, name="Voltbeat", start_time=time(22, 0), end_time=time(23, 0))
    hidden = Act.objects.create(edition=edition, event_day=tribute, name="Straatwaarde", start_time=time(23, 30))
    ActListing.objects.create(act=hidden, published=False)
    call_command("koz_bezoekersapp_teksten")
    assert Act.objects.filter(event_day=cantus).count() == 2
    assert Act.objects.filter(event_day=tribute).count() == 7
    assert Act.objects.filter(name="Voltbeat").count() == 1
    own.refresh_from_db()
    assert own.start_time == time(22, 0) and own.listing.published
    # Wie iets bewust verborg, ziet het niet terug in de app.
    hidden.refresh_from_db()
    assert not hidden.listing.published
    groove = Stage.objects.get(edition=edition, name="KOZ Groove")
    assert groove.poi == groove_poi and Stage.objects.get(name="Mainstage").poi is None
    public = {act["name"]: act for act in bundle(visitor)["acts"]}
    assert "Straatwaarde" not in public
    assert public["Cantuccini"]["start_label"] == "20:00" and public["Cantuccini"]["description"] == "Cantusband"
    assert public["Jut & Jul"]["stage"] == groove.pk and public["Jut & Jul"]["end"].startswith("2027-05-08T01:00")
    # Mainstage staat vooraan in de timetable.
    assert [stage["name"] for stage in bundle(visitor)["stages"]] == ["Mainstage", "KOZ Groove"]


def test_the_stage_command_puts_mainstage_first_once(edition, visitor):
    from bezoekers.models import Stage

    Stage.objects.create(edition=edition, name="Extra", position=1)
    Stage.objects.create(edition=edition, name="KOZ Groove", position=2)
    Stage.objects.create(edition=edition, name="Mainstage", position=2)
    Stage.objects.create(edition=edition, name="KOZ Harder", position=5)
    call_command("koz_bezoekersapp_podia")
    order = list(Stage.objects.filter(edition=edition).values_list("name", flat=True))
    assert order == ["Mainstage", "KOZ Harder", "KOZ Groove", "Extra"]
    # Eén keer: wie daarna de volgorde in het beheer verandert, houdt die.
    Stage.objects.filter(name="Extra").update(position=0)
    call_command("koz_bezoekersapp_podia")
    assert Stage.objects.filter(edition=edition).first().name == "Extra"
    assert AuditEvent.objects.filter(action="bezoekers.auto_stages_2027").count() == 1


def test_the_stage_command_does_nothing_for_another_edition(edition):
    from bezoekers.models import Stage

    Edition.objects.filter(pk=edition.pk).update(name="KOZ 2028")
    Stage.objects.create(edition=edition, name="KOZ Groove", position=1)
    Stage.objects.create(edition=edition, name="Mainstage", position=2)
    call_command("koz_bezoekersapp_podia")
    assert Stage.objects.get(name="Mainstage").position == 2
    assert not AuditEvent.objects.filter(action="bezoekers.auto_stages_2027").exists()


def test_the_text_command_does_nothing_for_another_edition(edition):
    Edition.objects.filter(pk=edition.pk).update(name="KOZ 2028")
    call_command("koz_bezoekersapp_teksten")
    assert not InfoBlock.objects.exists()


# --- Het logo ---------------------------------------------------------------------


def test_the_real_logo_is_in_the_app_offline_and_on_the_closed_page(visitor, edition):
    from bezoekers import content

    page = visitor.get("/").content.decode()
    assert 'data-logo="/static/bezoekers/logo' in page
    assert "bezoekers/logo" in visitor.get("/sw.js").content.decode()
    PublicApp.objects.filter(edition=edition).update(is_open=False)
    content.changed()
    closed = visitor.get("/").content.decode()
    assert "komt eraan" in closed and "/static/bezoekers/logo" in closed


def test_the_help_text_command_fills_the_bracketed_texts_once(edition):
    from bezoekers import texts

    texts.seed_missing(edition)
    InfoBlock.objects.filter(edition=edition, title="Kind kwijt?").update(body="Eigen tekst [nog doen]")
    InfoBlock.objects.filter(edition=edition, title="EHBO").update(body="Zelf ingevuld.", published=False)
    old = "Ja, de garderobe staat op de plattegrond. [Wat kost hij?]"
    InfoBlock.objects.filter(edition=edition, title="Is er een garderobe?").update(body=old)
    call_command("koz_bezoekersapp_hulpteksten")
    kind = InfoBlock.objects.get(edition=edition, title="Kind kwijt?")
    assert kind.published and "[" not in kind.body and "medewerker" in kind.body
    garderobe = InfoBlock.objects.get(edition=edition, title="Is er een garderobe?")
    assert garderobe.published and "locker" in garderobe.body
    # Wie het al zelf invulde, houdt zijn tekst (en zijn keuze om hem te verbergen).
    ehbo = InfoBlock.objects.get(edition=edition, title="EHBO")
    assert ehbo.body == "Zelf ingevuld." and not ehbo.published
    assert not InfoBlock.objects.filter(edition=edition, body__contains="[").exists()
    # Eén keer: daarna blijft wat het beheer doet staan.
    InfoBlock.objects.filter(edition=edition, title="Kind kwijt?").update(body="Weer [haken]", published=False)
    call_command("koz_bezoekersapp_hulpteksten")
    assert not InfoBlock.objects.get(edition=edition, title="Kind kwijt?").published
    assert AuditEvent.objects.filter(action="bezoekers.auto_help_texts_2027").count() == 1


def test_the_starter_texts_have_no_brackets_left():
    from bezoekers import texts

    assert not [title for _, title, body in texts.STARTER_TEXTS if "[" in title or "[" in body]
