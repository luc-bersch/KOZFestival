"""Vormgeving: de bestellijst drukwerk, de bestandsnamen voor TVE en de
ontwerpen die de app zelf maakt (docs/VORMGEVING.md)."""

import datetime
import io
import re
import zipfile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from festival.conftest import give, make_user
from festival.drukwerk import naming, orders
from festival.drukwerk.render import Spec, number_range, render
from festival.models import Act, EventDay, PrintItem
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

LIST = "festival_design"
MM = 72 / 25.4


def item(edition, name, **extra):
    extra.setdefault("width", 850)
    extra.setdefault("height", 1200)
    extra.setdefault("material", "FOREX")
    extra.setdefault("quantity", 2)
    return PrintItem.objects.create(edition=edition, name=name, **extra)


def boxes(pdf):
    """MediaBox, TrimBox en BleedBox in mm."""
    found = {}
    for key in ("MediaBox", "TrimBox", "BleedBox"):
        match = re.search(rb"/" + key.encode() + rb"\s*\[([^\]]+)\]", pdf)
        found[key] = [round(float(v) / MM, 1) for v in match.group(1).split()]
    return found


# --- Bestandsnamen -----------------------------------------------------------


def test_filenames_follow_the_pattern_of_the_order_list():
    # Precies zoals de namen die al in de lijst stonden.
    assert naming.make_filename("KOZ DJ Booth", 5000, 1000, "FRONTLIT", 4) == "KOZ_DJ_Booth_5000x1000mm_FRONTLIT_4x.pdf"
    assert naming.make_filename("Verboden te roken", 500, 500, "FOREX", 10) == "KOZ_Verboden_Te_Roken_500x500mm_FOREX_10x.pdf"
    # Accenten en tekens die TVE weigert verdwijnen; nooit een cijfer vooraan.
    assert naming.make_filename("Café (bar) #2!", 100, 50, "DIBOND", 1) == "KOZ_Cafe_Bar_2_100x50mm_DIBOND_1x.pdf"
    assert naming.make_filename("Rij", 2400, 1530, "FRONTLIT", 1, suffix="07") == "KOZ_Rij_07_2400x1530mm_FRONTLIT_1x.pdf"


def test_problems_with_a_filename_are_named():
    assert naming.problems("KOZ_DJ_Booth_5000x1000mm_FRONTLIT_4x.pdf", 5000, 1000, "FRONTLIT", 4) == []
    found = " ".join(naming.problems("1 bord (nieuw)!.PDF", 500, 500, "FOREX", 10))
    for text in ("eindigen op .pdf", "niet met een cijfer", "Deze tekens weigert TVE", "geen materiaal", "500x500mm", "10x"):
        assert text in found, text
    assert "FOREX" in " ".join(naming.problems("KOZ_A_500x500mm_FOREX_1x.pdf", 500, 500, "FRONTLIT", 1))
    # De naam uit de lijst met de tikfout: het formaat ontbreekt.
    assert naming.problems("KOZ_Nooduitgang_Vrijdhouden_FRONTLIT_12x.pdf", 3380, 1740, "FRONTLIT", 12) == [
        "Het formaat 3380x1740mm staat niet in de naam."
    ]


def test_sizes_materials_and_bleed():
    assert naming.parse_size("4870x480") == (4870, 480)
    assert naming.parse_size(" 500 x 500 ") == (500, 500)
    assert naming.parse_size("A4") == (210, 297)
    assert naming.parse_size("Zie bijlage") == (None, None)
    assert naming.parse_material("Frontlit ") == "FRONTLIT"
    assert naming.parse_material("pvc blockout") == "BLOCKOUTPVC"
    assert naming.parse_material("Sticker") == ""
    assert naming.bleed_mm("FOREX") == 3 and naming.bleed_mm("FRONTLIT") == 10


# --- De pdf ------------------------------------------------------------------


def test_a_design_meets_the_specifications():
    """CMYK, tekst als contouren, geen snijtekens, afloop volgens het materiaal,
    TrimBox op netto en BleedBox op bruto."""
    pdf = render(Spec("Dranklijst", "Dranklijst", "Bier | 1\n\nFris | 1", "", 850, 1200, "FOREX", 14), "bord")[0][1]
    assert pdf.startswith(b"%PDF-")
    assert boxes(pdf) == {
        "MediaBox": [0.0, 0.0, 856.0, 1206.0],
        "TrimBox": [3.0, 3.0, 853.0, 1203.0],
        "BleedBox": [0.0, 0.0, 856.0, 1206.0],
    }
    assert b"/BaseFont" not in pdf and b"/FontFile" not in pdf  # geen lettertype, alleen contouren
    assert b"DeviceCMYK" in pdf and b"DeviceRGB" not in pdf and b" rg" not in pdf
    banner = render(Spec("Uitgang", "Uitgang", "", "uitgang_rechts", 3380, 1740, "FRONTLIT", 1), "pictogram")[0][1]
    assert boxes(banner)["TrimBox"] == [10.0, 10.0, 3390.0, 1750.0]


def test_every_design_renders():
    cases = [
        ("bord", Spec("Huisregels", "Huisregels", "Geen glas\nNiet over het hek", "", 850, 1200, "FOREX", 1)),
        ("pictogram", Spec("Roken", "Verboden te roken", "", "niet_roken", 500, 500, "FOREX", 10)),
        ("pictogram", Spec("Nood", "Nooduitgang", "", "uitgang_links", 3380, 1740, "FRONTLIT", 8)),
        ("pictogram", Spec("Vrij", "Nooduitgang vrijhouden", "Niet parkeren", "", 3380, 1740, "FRONTLIT", 12)),
        ("munten", Spec("Munten", "Munten", "5 10 20\n1,99", "", 420, 320, "FOREX", 4)),
        ("patroon", Spec("DJ", "", "", "", 5000, 1000, "FRONTLIT", 4)),
        ("timetable", Spec("TT", "Timetable", "", "", 850, 1200, "FOREX", 1, acts=(("20:00", "Band", "Main"),))),
        # Ook lege of rare inhoud geeft een bestand, geen fout.
        ("bord", Spec("Leeg", "", "", "", 300, 200, "", None)),
        ("bord", Spec("Lang", "X" * 80, ("woord " * 400 + "| 1\n") * 20, "", 200, 200, "FOREX", 1)),
    ]
    for template, spec in cases:
        files = render(spec, template)
        assert files and files[0][1].startswith(b"%PDF-"), (template, spec.name)


def test_a_numbered_series_gives_a_file_per_number():
    assert number_range("1 t/m 35") == list(range(1, 36))
    assert number_range("3-1, 7") == [1, 2, 3, 7]
    assert number_range("") == []
    files = render(Spec("Fiets", "", "1-3", "fiets", 2400, 1530, "FRONTLIT", 1), "nummers")
    assert [number for number, _ in files] == [1, 2, 3]


def test_ten_percent_when_one_item_is_over_five_meters(edition):
    small = item(edition, "Bord")
    assert orders.order_scale([small]) == 1.0
    big = item(edition, "Hoofdingang", width=10000, height=1500, material="FRONTLIT")
    assert orders.order_scale([small, big]) == 0.1 and orders.too_big([small, big]) == [big]
    # Op 10% is alles een tiende, ook de afloop.
    pdf = render(Spec("Bord", "Bord", "", "", 850, 1200, "FOREX", 2, scale=0.1), "bord")[0][1]
    assert boxes(pdf)["TrimBox"] == [0.3, 0.3, 85.3, 120.3]


# --- Inlezen uit Excel -------------------------------------------------------


def excel(rows):
    book = Workbook()
    sheet = book.active
    sheet.append(["Name", "Subitems", "Bestandsnaam", "Deadline", "Status KOZ", "Controle KOZ",
                  "Opmerking", "Formaat (mm) (breedte x hoogte)", "Aantal", "Materiaal", "Bestelling"])
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return SimpleUploadedFile("Vormgeving_KOZ.xlsx", out.getvalue())


SHEET = [
    ["KOZ DJ Booth", "Stages", "KOZ_DJ_Booth_5000x1000mm_FRONTLIT_4x.pdf", None, "Kan starten", None,
     "Banner voor de DJ booth", "5000x1000", 4, "Frontlit ", None],
    ["Nooduitgang Links  ", "Veiligheid ", "KOZ_Nooduitgang_L_3380x1740mm_FRONTLIT_8x.pdf", None, "Kan starten",
     None, "Pijl naar links", "3380x1740", 8, "Frontlit ", None],
    ["Dranghek fietsenparkeerplaats", None, None, datetime.datetime(2027, 4, 1), "Kan niet starten", None,
     "Graag banners maken van 1 t/m 35", "2400x1530", "1 per stuk (35 stuks)", "Frontlit ", None],
    ["Ticketontwerpen", None, None, None, "Gereed", None, "1 ticket per dag", "A4", None, None, None],
    ["Sticker ontwerpen", None, None, None, "Kan niet starten", None, None, None, None, "Sticker", None],
    ["Banner muntautomaat", None, None, None, None, None, None, "Zie bijlage", 3, None, None],
    ["Time table Zaterdag", None, None, None, "Kan niet starten", None, None, None, None, None, None],
    ["Verboden te roken", None, None, None, None, None, None, "500 x 500", 10, "Forex", None],
    [None, None, None, None, None, None, None, None, None, None, None],
]


def test_reading_the_order_list(client, organiser, edition):
    EventDay.objects.create(edition=edition, name="Zaterdag", date=datetime.date(2027, 5, 8), kind="show")
    response = client.post(reverse("festival_design_import"), {"file": excel(SHEET)})
    assert response.status_code == 302
    assert PrintItem.objects.count() == 8
    booth = PrintItem.objects.get(name="KOZ DJ Booth")
    # Een ingevulde bestandsnaam blijft letterlijk staan.
    assert booth.filename == "KOZ_DJ_Booth_5000x1000mm_FRONTLIT_4x.pdf" == booth.effective_filename
    assert (booth.group, booth.status, booth.width, booth.height, booth.quantity, booth.material) == (
        "Stages", "kan_starten", 5000, 1000, 4, "FRONTLIT"
    )
    assert booth.template == "patroon" and not booth.design_needed  # het vinkje zet je zelf
    links = PrintItem.objects.get(name="Nooduitgang Links")
    assert (links.group, links.template, links.icon) == ("Veiligheid", "pictogram", "uitgang_links")
    bikes = PrintItem.objects.get(name="Dranghek fietsenparkeerplaats")
    assert (bikes.quantity, bikes.quantity_note, bikes.deadline) == (1, "1 per stuk (35 stuks)", datetime.date(2027, 4, 1))
    assert (bikes.template, bikes.icon, bikes.content) == ("nummers", "fiets", "1-35")
    assert len(orders.files_for(bikes)) == 35
    tickets = PrintItem.objects.get(name="Ticketontwerpen")
    assert (tickets.width, tickets.height, tickets.status, tickets.filename_problems) == (210, 297, "gereed", [])
    assert PrintItem.objects.get(name="Sticker ontwerpen").material_other == "Sticker"
    assert PrintItem.objects.get(name="Banner muntautomaat").size_note == "Zie bijlage"
    assert PrintItem.objects.get(name="Time table Zaterdag").event_day.name == "Zaterdag"
    assert AuditEvent.objects.get(action="festival.print_items_imported").details == {"count": 8}

    # Nog eens inlezen verandert niets aan wat er al staat.
    booth.note = "Aangepast"
    booth.save()
    client.post(reverse("festival_design_import"), {"file": excel(SHEET)})
    assert PrintItem.objects.count() == 8
    booth.refresh_from_db()
    assert booth.note == "Aangepast"


def test_an_unreadable_file_gets_an_explanation(client, organiser):
    for upload, text in (
        (SimpleUploadedFile("leeg.csv", b""), "Het bestand is leeg"),
        (SimpleUploadedFile("x.csv", b"Iets;Anders\r\n1;2\r\n"), "kolomkoppen"),
        (SimpleUploadedFile("kapot.xlsx", b"PK\x03\x04 geen zip"), "geen geldig Excel"),
    ):
        html = client.post(reverse("festival_design_import"), {"file": upload}).content.decode()
        assert text in html, text
    assert not PrintItem.objects.exists()


# --- De schermen -------------------------------------------------------------


def test_the_list_shows_names_problems_and_scale(client, organiser, edition):
    item(edition, "Dranklijst", template="bord", design_needed=True, group="Bar")
    item(edition, "Fout", filename="1 fout.pdf", group="Bar")
    item(edition, "Hoofdingang", width=10000, height=1500, material="FRONTLIT", quantity=1)
    html = client.get(reverse(LIST)).content.decode()
    assert "KOZ_Dranklijst_850x1200mm_FOREX_2x.pdf" in html and "(gemaakt)" in html
    assert "Let op:" in html and "Deze tekens weigert TVE" in html
    assert "Alle ontwerpen gaan op 10%: Hoofdingang is groter dan 5 meter" in html
    assert "Ontwerpen (1)" in html
    assert "Ontwerp nodig (1)" in client.get(reverse(LIST)).content.decode()
    assert "Fout" not in client.get(reverse(LIST) + "?toon=ontwerp").content.decode().split("task-group")[-1]


def test_adding_suggests_a_design(client, organiser, edition):
    client.post(reverse(LIST), {"name": "Verboden te roken", "status": "kan_starten", "width": 500, "height": 500,
                                "quantity": 10, "material": "FOREX"})
    added = PrintItem.objects.get()
    assert (added.template, added.icon, added.title, added.created_by) == ("pictogram", "niet_roken", "Verboden te roken", organiser)
    # Alleen breedte zonder hoogte kan niet.
    assert client.post(reverse(LIST), {"name": "Half", "status": "kan_starten", "width": 500}).status_code == 200


def test_editing_keeps_the_filename_literally(client, organiser, edition):
    entry = item(edition, "Nooduitgang vrijhouden", filename="KOZ_Nooduitgang_Vrijdhouden_FRONTLIT_12x.pdf",
                 width=3380, height=1740, material="FRONTLIT", quantity=12)
    page = client.get(reverse("festival_design_edit", args=[entry.pk])).content.decode()
    assert "Het formaat 3380x1740mm staat niet in de naam." in page
    name = "KOZ_Nooduitgang_Vrijhouden_3380x1740mm_FRONTLIT_12x.pdf"
    data = {"name": entry.name, "status": "kan_starten", "width": 3380, "height": 1740, "quantity": 12,
            "material": "FRONTLIT", "filename": f"  {name} "}
    assert client.post(reverse("festival_design_edit", args=[entry.pk]), data).status_code == 302
    entry.refresh_from_db()
    assert entry.filename == name and entry.filename_problems == []
    data["filename"] = "map/bestand.pdf"
    assert client.post(reverse("festival_design_edit", args=[entry.pk]), data).status_code == 200


def test_ticking_status_and_deleting(client, organiser, edition):
    entry = item(edition, "Bord")
    toggle = reverse("festival_design_toggle", args=[entry.pk])
    assert client.get(toggle).status_code == 405
    client.post(toggle, {"done": "1"})
    client.post(toggle, {"done": "1"})  # dubbel tikken klapt niet terug
    entry.refresh_from_db()
    assert entry.design_needed
    client.post(reverse("festival_design_status", args=[entry.pk]), {"status": "gereed"})
    client.post(reverse("festival_design_status", args=[entry.pk]), {"status": "onzin"})
    entry.refresh_from_db()
    assert entry.status == "gereed"
    client.post(reverse("festival_design_delete", args=[entry.pk]))
    assert not PrintItem.objects.exists()
    assert AuditEvent.objects.get(action="festival.print_item_deleted").details["name"] == "Bord"


def test_downloading_a_design(client, organiser, edition):
    entry = item(edition, "Verboden te roken", template="pictogram", icon="niet_roken", width=500, height=500, quantity=10)
    response = client.get(reverse("festival_design_file", args=[entry.pk]) + "?download=1")
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == 'attachment; filename="KOZ_Verboden_Te_Roken_500x500mm_FOREX_10x.pdf"'
    assert response.content.startswith(b"%PDF-")
    assert client.get(reverse("festival_design_file", args=[entry.pk]))["Content-Disposition"].startswith("inline")
    # Zonder soort ontwerp of formaat maakt de app niets.
    other = item(edition, "Bandje", template="", width=None, height=None)
    assert client.get(reverse("festival_design_file", args=[other.pk])).status_code == 404


def test_a_series_and_the_zip_of_everything(client, organiser, edition):
    bikes = item(edition, "Fietsen", template="nummers", icon="fiets", content="1-3", width=2400, height=1530,
                 material="FRONTLIT", quantity=1, design_needed=True)
    item(edition, "Roken", template="pictogram", icon="niet_roken", width=500, height=500, design_needed=True)
    item(edition, "Voor de vormgever", design_needed=True)  # geen soort ontwerp: niet in de zip
    one = client.get(reverse("festival_design_file", args=[bikes.pk]) + "?nummer=2&download=1")
    assert 'filename="KOZ_Fietsen_02_2400x1530mm_FRONTLIT_1x.pdf"' in one["Content-Disposition"]
    series = client.get(reverse("festival_design_file", args=[bikes.pk]) + "?download=1")
    names = zipfile.ZipFile(io.BytesIO(b"".join(series.streaming_content))).namelist()
    assert names == [f"KOZ_Fietsen_{n:02d}_2400x1530mm_FRONTLIT_1x.pdf" for n in (1, 2, 3)]
    response = client.get(reverse("festival_design_zip"))
    names = zipfile.ZipFile(io.BytesIO(b"".join(response.streaming_content))).namelist()
    assert len(names) == 4 and "KOZ_Roken_500x500mm_FOREX_2x.pdf" in names


def test_the_order_list_for_tve(client, organiser, edition):
    item(edition, "Fietsen", template="nummers", content="1-2", width=2400, height=1530, material="FRONTLIT",
         quantity=1, area="Fietsen", deadline=datetime.date(2027, 4, 1))
    item(edition, "Sticker", material="", material_other="Sticker")
    response = client.get(reverse("festival_design_order"))
    rows = list(load_workbook(io.BytesIO(response.content)).active.values)
    assert rows[0][:7] == ("Bestandsnaam", "Area", "Materiaal", "Breedte (mm)", "Hoogte (mm)", "Aantal", "Uiterlijke leverdatum")
    assert [r[0] for r in rows[1:]] == [
        "KOZ_Fietsen_01_2400x1530mm_FRONTLIT_1x.pdf", "KOZ_Fietsen_02_2400x1530mm_FRONTLIT_1x.pdf"
    ]
    assert rows[1][1:6] == ("Fietsen", "FRONTLIT", 2400, 1530, 1)


def test_a_timetable_uses_the_acts_of_the_day(client, organiser, edition):
    day = EventDay.objects.create(edition=edition, name="Zaterdag", date=datetime.date(2027, 5, 8), kind="show")
    Act.objects.create(edition=edition, name="Late band", event_day=day, start_time=datetime.time(0, 30))
    Act.objects.create(edition=edition, name="Vroege band", event_day=day, start_time=datetime.time(20, 0))
    entry = item(edition, "Timetable Zaterdag", template="timetable", event_day=day)
    from festival.views_design import _spec

    assert [a[1] for a in _spec(entry, 1.0).acts] == ["Vroege band", "Late band"]  # de nacht hoort erbij
    assert client.get(reverse("festival_design_file", args=[entry.pk])).status_code == 200


def test_text_is_escaped(client, organiser, edition):
    evil = '<script>alert("x")</script>'
    entry = item(edition, evil, group=evil, note=evil, filename=evil)
    for url in (reverse(LIST), reverse("festival_design_edit", args=[entry.pk])):
        html = client.get(url).content.decode()
        assert "<script>alert" not in html and "&lt;script&gt;" in html, url


def test_who_may_see_it(client, edition):
    entry = item(edition, "Bord", template="bord")
    designer = make_user("vormgever")
    give(designer, "vormgeving")
    client.force_login(designer)
    assert client.get(reverse(LIST)).status_code == 200
    assert client.get(reverse("festival_design_file", args=[entry.pk])).status_code == 200
    # De vormgever ziet de rest van de organisatie niet.
    assert client.get(reverse("festival_tasks")).status_code == 403
    for module in ("opbouw", "bands", "media"):
        other = make_user(f"alleen-{module}")
        give(other, module)
        client.force_login(other)
        assert client.get(reverse(LIST)).status_code == 403, module
        assert client.get(reverse("festival_design_file", args=[entry.pk])).status_code == 403, module
        assert client.post(reverse("festival_design_delete", args=[entry.pk])).status_code == 403, module
    assert PrintItem.objects.filter(pk=entry.pk).exists()
