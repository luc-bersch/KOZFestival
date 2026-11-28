"""Contacten importeren uit Excel of CSV."""

import io
import zipfile

import pytest
from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from openpyxl import Workbook

from festival import contact_import, limits
from festival.conftest import give, make_user
from festival.models import Contact
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

URL = "festival_contact_import"
HEAD = "naam;soort;waarvoor;contactpersoon;telefoon;e-mail;website;op de dag;notitie\r\n"


def csv_file(text, name="contacten.csv", encoding="utf-8-sig"):
    return SimpleUploadedFile(name, text.encode(encoding), content_type="text/csv")


def xlsx_file(rows, name="contacten.xlsx"):
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return SimpleUploadedFile(name, buffer.getvalue())


def check(client, upload):
    """Stap 1: uploaden. Geeft de pagina en de ondertekende regels terug."""
    response = client.post(reverse(URL), {"file": upload})
    assert response.status_code == 200
    html = response.content.decode()
    payload = ""
    if 'name="payload" value="' in html:
        payload = html.split('name="payload" value="', 1)[1].split('"', 1)[0]
    return html, payload


def confirm(client, payload):
    return client.post(reverse(URL), {"action": "import", "payload": payload})


def test_csv_in_two_steps(client, organiser):
    html, payload = check(
        client,
        csv_file(
            HEAD
            + "Tentenbouw De Peel;leverancier;Tent en vloer;Jan Jansen;06 12 34 56 78;jan@example.org;example.org;nee;Bouwt donderdag op\r\n"
            + "EHBO-post;Gemeente en hulpdiensten;Eerste hulp;;0687654321;;;ja;\r\n"
        ),
    )
    assert "2 regels gelezen" in html and "2 contacten toevoegen" in html
    assert not Contact.objects.exists()  # nog niets opgeslagen

    assert confirm(client, payload).status_code == 302
    tent, ehbo = Contact.objects.order_by("-name")
    assert (tent.name, tent.kind, tent.role, tent.person) == ("Tentenbouw De Peel", "leverancier", "Tent en vloer", "Jan Jansen")
    assert (tent.phone, tent.email, tent.website, tent.on_day) == ("06 12 34 56 78", "jan@example.org", "https://example.org", False)
    assert tent.note == "Bouwt donderdag op" and tent.created_by == organiser
    assert (ehbo.kind, ehbo.on_day, ehbo.phone) == ("overheid", True, "0687654321")
    # In het auditlog staat alleen het aantal.
    assert AuditEvent.objects.get(action="festival.contacts_imported").details == {"count": 2}


def test_excel_with_own_headers_and_numbers(client, organiser):
    html, payload = check(
        client,
        xlsx_file(
            [
                ["Bedrijf", "Categorie", "Mobiel", "Onbekende kolom", "E-mailadres", "Noodnummer"],
                ["Brouwerij", "Sponsors", 612345678, "negeren", "k@example.org", True],
                [None, None, None, None, None, None],
                ["Slager", None, "0493-123456", None, None, None],
            ]
        ),
    )
    assert "2 contacten toevoegen" in html
    confirm(client, payload)
    brewer = Contact.objects.get(name="Brouwerij")
    # Excel gooit de voorloopnul van een nummer weg; die komt terug.
    assert (brewer.kind, brewer.phone, brewer.email, brewer.on_day) == ("sponsor", "0612345678", "k@example.org", True)
    assert Contact.objects.get(name="Slager").kind == "leverancier"


def test_existing_and_double_rows_are_skipped(client, organiser):
    Contact.objects.create(name="Brouwerij", phone="06 11 11 11 11")
    text = HEAD + "brouwerij;;;;06 99;;;;\r\nSlager;;;;;;;;\r\n slager ;;;;;;;;\r\n"
    html, payload = check(client, csv_file(text))
    assert "1 nieuw" in html and "2 staan al in de lijst" in html
    assert "Staat twee keer in het bestand" in html
    confirm(client, payload)
    assert Contact.objects.count() == 2
    assert Contact.objects.get(name="Brouwerij").phone == "06 11 11 11 11"  # niet overschreven

    # Hetzelfde bestand nog eens: niets nieuws, dus geen knop.
    html, payload = check(client, csv_file(text))
    assert "0 nieuw" in html and not payload


def test_bad_rows_are_shown_and_skipped(client, organiser):
    html, payload = check(
        client,
        csv_file(
            HEAD
            + "Goed;;;;;;;;\r\n"
            + ";leverancier;Zonder naam;;;;;;\r\n"
            + "Fout nummer;;;;bel maar;;;;\r\n"
            + "Fout adres;;;;;geen-adres;javascript:alert(1);;\r\n"
            + "Foute soort;vriend;;;;;;misschien;\r\n"
        ),
    )
    assert "1 nieuw" in html and "4 met een fout" in html
    assert "Onbekende soort" in html and "vul ja of nee in" in html
    confirm(client, payload)
    assert list(Contact.objects.values_list("name", flat=True)) == ["Goed"]


@pytest.mark.parametrize(
    "upload, message",
    [
        (csv_file(""), "leeg"),
        (csv_file("telefoon;e-mail\r\n06;x@example.org\r\n"), "kolomkoppen"),
        (csv_file("naam;telefoon\r\n"), "geen contacten"),
        (SimpleUploadedFile("oud.xls", b"\xd0\xcf\x11\xe0 oud excel"), ".xlsx"),
        (SimpleUploadedFile("kapot.xlsx", b"PK\x03\x04 geen zip"), "geen geldig Excel"),
        (csv_file("naam\r\n" + "x" * (contact_import.MAX_BYTES + 1)), "500 kB"),
    ],
)
def test_unreadable_files_get_a_plain_explanation(client, organiser, upload, message):
    html, payload = check(client, upload)
    assert message in html and not payload and not Contact.objects.exists()


def test_other_encodings_and_separators(client, organiser):
    _, payload = check(client, csv_file("naam,notitie\r\nCafé Zoë,Crème brûlée\r\n", encoding="cp1252"))
    confirm(client, payload)
    assert Contact.objects.get().note == "Crème brûlée"


def test_too_many_rows_and_a_full_list(client, organiser, monkeypatch):
    monkeypatch.setattr(contact_import, "MAX_ROWS", 3)
    rows = "".join(f"Contact {i};;;;;;;;\r\n" for i in range(4))
    html, _ = check(client, csv_file(HEAD + rows))
    assert "Meer dan 3 regels" in html

    monkeypatch.setattr(limits, "MAX_CONTACTS", 2)
    _, payload = check(client, csv_file(HEAD + rows[: len(rows) * 3 // 4]))
    confirm(client, payload)
    assert Contact.objects.count() == 2


def test_a_zip_bomb_is_not_unpacked(client, organiser, monkeypatch):
    monkeypatch.setattr(contact_import, "MAX_UNPACKED_BYTES", 1000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b"0" * 100_000)
    html, _ = check(client, SimpleUploadedFile("bom.xlsx", buffer.getvalue()))
    assert "te groot om in te lezen" in html


def test_the_payload_cannot_be_forged_or_reused_late(client, organiser):
    assert confirm(client, "verzonnen").status_code == 302
    forged = signing.dumps([{"name": "Nep"}], salt="iets-anders")
    confirm(client, forged)
    assert not Contact.objects.exists()

    # Een geldige handtekening omzeilt de controle van het formulier niet.
    crafted = signing.dumps(
        [{"name": "Kwaad", "website": "javascript:alert(1)"}, {"name": "Goed"}],
        salt=contact_import._salt(organiser),
    )
    confirm(client, crafted)
    assert list(Contact.objects.values_list("name", flat=True)) == ["Goed"]


def test_only_the_organisation_can_import(client):
    for module in ("opbouw", "bands"):
        user = make_user(f"alleen-{module}")
        give(user, module)
        client.force_login(user)
        assert client.get(reverse(URL)).status_code == 403
        assert client.post(reverse(URL), {"file": csv_file(HEAD + "Nep;;;;;;;;\r\n")}).status_code == 403
        assert client.get(reverse("festival_contact_example")).status_code == 403
    assert not Contact.objects.exists()


def test_text_from_the_file_is_escaped(client, organiser):
    evil = '<script>alert("x")</script>'
    html, _ = check(client, csv_file(f"naam;soort;waarvoor\r\n{evil};{evil};{evil}\r\n"))
    assert "<script>alert" not in html and "&lt;script&gt;" in html


def test_uploading_is_rate_limited(client, organiser):
    with override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_FESTIVAL_UPLOAD=2):
        statuses = [
            client.post(reverse(URL), {"file": csv_file(HEAD + "A;;;;;;;;\r\n")}).status_code
            for _ in range(4)
        ]
    assert statuses == [200, 200, 429, 429]


def test_example_file_imports_cleanly(client, organiser):
    response = client.get(reverse("festival_contact_example"))
    assert "attachment" in response["Content-Disposition"]
    html, payload = check(client, SimpleUploadedFile("voorbeeld.csv", response.content))
    assert "2 contacten toevoegen" in html
    assert f'href="{reverse(URL)}"' in client.get(reverse("festival_contacts")).content.decode()


def _tampered_sheet(reference):
    """Een Excel-bestand waarvan het werkblad een DOCTYPE met entiteiten heeft."""
    good = io.BytesIO(xlsx_file([["naam"], ["x"]]).read())
    doctype = '<!DOCTYPE b [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
    out = io.BytesIO()
    with zipfile.ZipFile(good) as source, zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                data = doctype.encode() + data.replace(b"<v>", b"<v>" + reference, 1)
            target.writestr(info.filename, data)
    return SimpleUploadedFile("bewerkt.xlsx", out.getvalue())


def test_a_damaged_sheet_gives_an_explanation_not_an_error_page(client, organiser):
    good = io.BytesIO(xlsx_file([["naam"], ["x"]]).read())
    out = io.BytesIO()
    with zipfile.ZipFile(good) as source, zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                data = data[: len(data) // 2]  # halverwege afgebroken
            target.writestr(info.filename, data)
    html, payload = check(client, SimpleUploadedFile("kapot.xlsx", out.getvalue()))
    assert "niet te lezen" in html and not payload


def test_a_sheet_cannot_read_files_from_the_server(client, organiser):
    """Een verwijzing naar een bestand op de server (XXE) levert niets op."""
    html, _ = check(client, _tampered_sheet(b"&x;"))
    assert "root:" not in html and "/bin/" not in html
