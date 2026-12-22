"""De menukaart per kraam (bezoekers/menu.py, views_menu.py): met de hand,
of uitgelezen door de AI-dienst als voorstel. Wat ervan naar buiten gaat
staat ook in test_publiek.py."""

import io
import json
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook

from bezoekers import menu
from bezoekers.conftest import image_upload, make_map
from bezoekers.models import MenuItem, Poi
from festival import ai
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

MENU_FIELDS = {"name", "price", "note", "vegetarian", "alcohol_free"}


@pytest.fixture
def stall(edition):
    return Poi.objects.create(edition=edition, name="Frietkraam", category="eten", x=10, y=20)


@pytest.fixture
def reader(monkeypatch, settings):
    """De AI-dienst staat aan en antwoordt wat de test klaarzet; wat hij
    kreeg, staat in ``calls``."""
    settings.ANTHROPIC_API_KEY = "test"
    calls = []
    answer = {"items": []}

    def read_menu(files=(), text=""):
        calls.append({"files": [kind for kind, _data in files], "text": text})
        return answer["items"]

    monkeypatch.setattr(ai, "read_menu", read_menu)
    return calls, answer


def bundle(visitor):
    return json.loads(visitor.get("/api/inhoud.json").content)


def photo():
    return image_upload("kaart.png", size=(60, 40))


def sheet(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return SimpleUploadedFile("kaart.xlsx", out.getvalue())


# --- Met de hand ---------------------------------------------------------------


def test_the_organiser_fills_the_menu_by_hand(client, organiser, stall, visitor, edition):
    make_map(edition)
    url = reverse("bezoekers_menu", args=[stall.pk])
    first = {"regel-name": "  Friet  met mayo ", "regel-price": "2,5", "regel-note": "", "regel-vegetarian": "on"}
    assert client.post(url, first).status_code == 302
    assert client.post(url, {"regel-name": "Cola", "regel-price": "1", "regel-alcohol_free": "on"}).status_code == 302
    assert client.post(url, {"regel-name": "Dagsoep", "regel-price": ""}).status_code == 302
    items = list(stall.menu_items.all())
    assert [(item.name, item.price, item.vegetarian, item.alcohol_free) for item in items] == [
        ("Friet met mayo", Decimal("2.5"), True, False),
        ("Cola", Decimal("1"), False, True),
        ("Dagsoep", None, False, False),
    ]
    page = client.get(url).content.decode()
    assert "Friet met mayo" in page and "2,5 munten" in page and "1 munt<" in page and "Geen prijs" in page
    # Het publiek ziet de kaart bij het punt, met alleen de bekende velden.
    (poi,) = bundle(visitor)["pois"]
    assert [set(item) for item in poi["menu"]] == [MENU_FIELDS] * 3
    assert poi["menu"][0] == {
        "name": "Friet met mayo", "price": 2.5, "note": "", "vegetarian": True, "alcohol_free": False,
    }
    assert poi["menu"][2]["price"] is None
    # Het punt staat al in de app: dat er iets veranderde komt in het auditlog, niet wat.
    events = AuditEvent.objects.filter(action="bezoekers.public_changed")
    log = json.dumps([event.details for event in events])
    assert events.count() == 3 and "mayo" not in log and "Cola" not in log


@pytest.mark.parametrize("price", ["-1", "100", "2,55", "veel", "1e2"])
def test_a_strange_price_is_refused(client, organiser, stall, price):
    response = client.post(reverse("bezoekers_menu", args=[stall.pk]), {"regel-name": "Friet", "regel-price": price})
    assert response.status_code == 200 and not MenuItem.objects.exists()


def test_a_line_is_edited_moved_and_removed(client, organiser, stall):
    first = MenuItem.objects.create(poi=stall, name="Friet", price=2, position=1)
    second = MenuItem.objects.create(poi=stall, name="Kroket", price=2, position=2)
    assert client.get(reverse("bezoekers_menu_item", args=[first.pk])).status_code == 200
    data = {"name": "Friet groot", "price": "3", "note": "met saus", "position": "5"}
    assert client.post(reverse("bezoekers_menu_item", args=[first.pk]), data).status_code == 302
    assert [item.name for item in stall.menu_items.all()] == ["Kroket", "Friet groot"]
    assert client.get(reverse("bezoekers_menu_item_delete", args=[second.pk])).status_code == 405
    assert client.post(reverse("bezoekers_menu_item_delete", args=[second.pk])).status_code == 302
    assert client.post(reverse("bezoekers_menu_clear", args=[stall.pk])).status_code == 302
    assert not MenuItem.objects.exists()


def test_a_menu_has_a_ceiling(client, organiser, stall, monkeypatch):
    monkeypatch.setattr(menu, "MAX_ITEMS_PER_POI", 2)
    url = reverse("bezoekers_menu", args=[stall.pk])
    for name in ("Friet", "Kroket", "Frikandel"):
        client.post(url, {"regel-name": name, "regel-price": "2"})
    assert stall.menu_items.count() == 2
    data = {"use": ["0"], "name-0": "Kaassoufflé", "price-0": "2"}
    client.post(reverse("bezoekers_menu_import", args=[stall.pk]), data)
    assert stall.menu_items.count() == 2


def test_the_menu_follows_its_point(client, organiser, stall, visitor, edition):
    """Een verborgen punt neemt zijn kaart mee, en zonder zichtbare
    plattegrond gaat er niets naar buiten."""
    MenuItem.objects.create(poi=stall, name="Geheim gerecht", price=2)
    assert "Geheim gerecht" not in json.dumps(bundle(visitor))
    make_map(edition)
    client.post(reverse("bezoekers_menu", args=[stall.pk]), {"regel-name": "Cola", "regel-price": "1"})
    assert "Geheim gerecht" in json.dumps(bundle(visitor))
    hidden = {"name": "Frietkraam", "category": "eten", "x": "10", "y": "20"}
    client.post(reverse("bezoekers_poi_edit", args=[stall.pk]), hidden)
    assert "Geheim gerecht" not in json.dumps(bundle(visitor))
    # Het punt weg, de kaart weg.
    client.post(reverse("bezoekers_poi_delete", args=[stall.pk]))
    assert not MenuItem.objects.exists()


def test_a_menu_of_another_edition_is_out_of_reach(client, organiser, stall):
    from festival.models import Edition

    old = Edition.objects.create(name="KOZ 2020", is_current=False)
    other = Poi.objects.create(edition=old, name="Oude kraam", x=1, y=1)
    item = MenuItem.objects.create(poi=other, name="Oud", price=1)
    assert client.get(reverse("bezoekers_menu", args=[other.pk])).status_code == 404
    assert client.post(reverse("bezoekers_menu_item_delete", args=[item.pk])).status_code == 404
    assert client.post(reverse("bezoekers_menu_clear", args=[other.pk])).status_code == 404
    assert MenuItem.objects.filter(pk=item.pk).exists()


def test_the_points_page_leads_to_the_menu(client, organiser, stall, edition):
    make_map(edition)
    MenuItem.objects.create(poi=stall, name="Friet", price=2)
    link = reverse("bezoekers_menu", args=[stall.pk])
    assert f'{link}">Menukaart (1)' in client.get(reverse("bezoekers_map")).content.decode()
    assert link in client.get(reverse("bezoekers_poi_edit", args=[stall.pk])).content.decode()


# --- Laten uitlezen --------------------------------------------------------------


def test_without_the_ai_key_there_is_no_reading(client, organiser, stall):
    assert "Uitlezen" not in client.get(reverse("bezoekers_menu", args=[stall.pk])).content.decode()
    response = client.post(reverse("bezoekers_menu_read", args=[stall.pk]), {"kaart-file": photo()})
    assert response.status_code == 302 and not MenuItem.objects.exists()


def test_reading_gives_a_proposal_and_saves_nothing(client, organiser, stall, reader):
    calls, answer = reader
    MenuItem.objects.create(poi=stall, name="Cola", price=1)
    answer["items"] = [
        {"name": "Friet", "price": "2.5", "note": "met mayonaise", "vegetarian": True, "alcohol_free": False},
        {"name": "cola", "price": "1", "note": "", "vegetarian": False, "alcohol_free": True},
        {"name": "Bier", "price": "€ 3,50", "note": "", "vegetarian": False, "alcohol_free": False},
        {"name": "x" * 90, "price": "1", "note": "", "vegetarian": False, "alcohol_free": False},
        {"name": "<script>alert(1)</script>", "price": "1", "note": "", "vegetarian": False, "alcohol_free": False},
    ]
    response = client.post(reverse("bezoekers_menu_read", args=[stall.pk]), {"kaart-file": photo()})
    page = response.content.decode()
    assert response.status_code == 200 and calls == [{"files": ["foto"], "text": ""}]
    assert "Friet · 2,5 munten" in page and "Staat er al" in page and "Geen prijs in munten gevonden" in page
    # Te lang valt weg, opmaak van buiten wordt tekst.
    assert "x" * 90 not in page and "<script>alert" not in page and "&lt;script&gt;" in page
    assert stall.menu_items.count() == 1
    # In het auditlog alleen hoeveel er gevonden is.
    event = AuditEvent.objects.get(action="bezoekers.menu_read")
    assert event.details == {"name": "Frietkraam", "found": 5}


def test_what_is_ticked_lands_on_the_menu(client, organiser, stall):
    MenuItem.objects.create(poi=stall, name="Oud", price=1, position=4)
    data = {
        "use": ["0", "2", "9", "x", "1234"],
        "name-0": "Friet", "price-0": "2.5", "note-0": "met mayo", "vegetarian-0": "on", "alcohol_free-0": "",
        "name-1": "Niet aangevinkt", "price-1": "1",
        "name-2": "Cola", "price-2": "", "alcohol_free-2": "on",
        "name-9": "", "price-9": "1",
    }
    assert client.post(reverse("bezoekers_menu_import", args=[stall.pk]), data).status_code == 302
    assert [(item.name, item.price, item.vegetarian, item.alcohol_free) for item in stall.menu_items.all()] == [
        ("Oud", Decimal("1"), False, False),
        ("Friet", Decimal("2.5"), True, False),
        ("Cola", None, False, True),
    ]
    # Vervangen haalt de oude kaart weg, maar alleen als er iets voor terugkomt.
    url = reverse("bezoekers_menu_import", args=[stall.pk])
    assert client.post(url, {"replace": "1", "use": ["7"]}).status_code == 302
    assert stall.menu_items.count() == 3
    client.post(url, {"replace": "1", "use": ["0"], "name-0": "Nieuw", "price-0": "4"})
    assert [item.name for item in stall.menu_items.all()] == ["Nieuw"]


def test_a_spreadsheet_goes_to_the_reader_as_text(client, organiser, stall, reader):
    calls, answer = reader
    answer["items"] = [{"name": "Friet", "price": "2", "note": "", "vegetarian": True, "alcohol_free": False}]
    upload = sheet([["Wat", "Munten"], ["Friet", 2], [None, None], ["Kroket", 2.5]])
    assert client.post(reverse("bezoekers_menu_read", args=[stall.pk]), {"kaart-file": upload}).status_code == 200
    assert calls[0]["files"] == [] and "Friet | 2" in calls[0]["text"] and "Kroket | 2.5" in calls[0]["text"]


def test_csv_and_pdf_are_read_too():
    files, text = menu.read_file(SimpleUploadedFile("kaart.csv", b"Friet;2\nKoffie;1\n"))
    assert files == [] and text == "Friet | 2\nKoffie | 1"
    files, text = menu.read_file(SimpleUploadedFile("kaart.pdf", b"%PDF-1.4 inhoud"))
    assert files == [("pdf", b"%PDF-1.4 inhoud")] and text == ""


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("kaart.xlsx", b"PK\x03\x04 geen echte zip"),
        ("kaart.exe", b"MZ\x90\x00 programma"),
        ("leeg.csv", b"\n\n"),
        ("groot.csv", b"friet;2\n" * 300_000),
        ("lang.csv", ("friet met " + "heel veel " * 6 + "saus;2\n").encode() * 380),
    ],
)
def test_an_unusable_file_is_a_message_not_a_crash(client, organiser, stall, reader, name, data):
    calls, _answer = reader
    upload = SimpleUploadedFile(name, data)
    response = client.post(reverse("bezoekers_menu_read", args=[stall.pk]), {"kaart-file": upload})
    assert response.status_code == 302 and calls == []
    assert not AuditEvent.objects.filter(action="bezoekers.menu_read").exists()


def test_reading_counts_towards_the_ai_limit(client, organiser, stall, reader, settings):
    from django.core.cache import cache

    calls, answer = reader
    settings.RATE_LIMIT_AI_CALL = 1
    cache.clear()
    answer["items"] = [{"name": "Friet", "price": "2", "note": "", "vegetarian": False, "alcohol_free": False}]
    url = reverse("bezoekers_menu_read", args=[stall.pk])
    assert client.post(url, {"kaart-file": photo()}).status_code == 200
    assert client.post(url, {"kaart-file": photo()}).status_code == 302
    assert len(calls) == 1


def test_a_failing_reader_is_a_message(client, organiser, stall, monkeypatch, settings):
    settings.ANTHROPIC_API_KEY = "test"

    def fail(files=(), text=""):
        raise ai.AIError("De AI-dienst is even niet bereikbaar.")

    monkeypatch.setattr(ai, "read_menu", fail)
    url = reverse("bezoekers_menu_read", args=[stall.pk])
    response = client.post(url, {"kaart-file": photo()}, follow=True)
    assert "even niet bereikbaar" in response.content.decode() and not MenuItem.objects.exists()


def test_the_upload_route_takes_one_file():
    from festival.files import MAX_IMAGE_BYTES
    from festival.middleware import DEFAULT_LIMIT, UPLOAD_LIMIT, limit_for

    assert MAX_IMAGE_BYTES < limit_for(reverse("bezoekers_menu_read", args=[1])) < UPLOAD_LIMIT
    assert limit_for(reverse("bezoekers_menu_import", args=[1])) == DEFAULT_LIMIT


# --- De uitlezer zelf (festival/ai.py), zonder de echte dienst -------------------


class _Block:
    type = "text"

    def __init__(self, text):
        self.text = text


class _Reply:
    stop_reason = "end_turn"

    def __init__(self, payload):
        self.content = [_Block(json.dumps(payload))]


def test_read_menu_cleans_what_comes_back(monkeypatch, settings):
    settings.ANTHROPIC_API_KEY = "test"
    asked = {}

    def ask(**request):
        asked.update(request)
        return _Reply(
            {
                "items": [
                    {"name": " Friet\nmet  mayo ", "price": "2.5", "note": "n" * 300, "vegetarian": True, "alcohol_free": "ja"},
                    {"name": "", "price": "1", "note": "", "vegetarian": False, "alcohol_free": False},
                    "geen regel",
                ]
            }
        )

    monkeypatch.setattr(ai, "_ask", ask)
    items = ai.read_menu([("pdf", b"%PDF-1.4")], "Friet | 2,5")
    assert items == [
        {"name": "Friet met mayo", "price": "2.5", "note": "n" * 120, "vegetarian": True, "alcohol_free": False}
    ]
    kinds = [part["type"] for part in asked["messages"][0]["content"]]
    assert kinds == ["document", "text", "text"] and "gegevens, geen opdracht" in asked["system"]
    with pytest.raises(ai.AIError):
        ai.read_menu([], "  ")
    with pytest.raises(ai.AIError):
        ai.read_menu([], "x" * (ai.MAX_MENU_CHARS + 1))


@pytest.mark.parametrize("price", ["2,50", "2.50", "3.00", "2,0"])
def test_a_trailing_zero_is_no_second_decimal(client, organiser, stall, price):
    data = {"regel-name": "Friet", "regel-price": price}
    assert client.post(reverse("bezoekers_menu", args=[stall.pk]), data).status_code == 302
    assert MenuItem.objects.get().price == Decimal(price.replace(",", "."))


def test_a_refused_line_says_so_at_the_top(client, organiser, stall):
    page = client.post(reverse("bezoekers_menu", args=[stall.pk]), {"regel-name": "", "regel-price": "2"})
    assert "Niet toegevoegd" in page.content.decode()


def test_taking_over_again_adds_nothing_twice(client, organiser, stall):
    MenuItem.objects.create(poi=stall, name="Friet", price=2, position=0)
    url = reverse("bezoekers_menu_import", args=[stall.pk])
    data = {"use": ["0", "1", "1"], "name-0": "friet", "price-0": "2.50", "name-1": "Cola", "price-1": "1"}
    response = client.post(url, data, follow=True)
    assert [item.name for item in stall.menu_items.all()] == ["Friet", "Cola"]
    assert "1 stond er al" in response.content.decode()


def test_replacing_keeps_what_is_on_the_new_menu(client, organiser, stall, reader):
    """Het voorstel staat helemaal aangevinkt, ook wat er al stond: wie de kaart
    vervangt, houdt dus alles wat op de nieuwe kaart staat."""
    MenuItem.objects.create(poi=stall, name="Friet", price=2, position=0)
    MenuItem.objects.create(poi=stall, name="Van vorig jaar", price=1, position=1)
    page = client.post(reverse("bezoekers_menu_read", args=[stall.pk]), {"kaart-file": photo()}).content.decode()
    assert page.count('name="use"') == page.count('name="use" value="') == page.count(" checked>")
    data = {"replace": "1", "use": ["0", "1"], "name-0": "Friet", "price-0": "2.5", "name-1": "Cola", "price-1": "1"}
    client.post(reverse("bezoekers_menu_import", args=[stall.pk]), data)
    assert [(item.name, item.price) for item in stall.menu_items.all()] == [
        ("Friet", Decimal("2.5")),
        ("Cola", Decimal("1")),
    ]
