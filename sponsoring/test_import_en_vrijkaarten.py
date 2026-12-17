"""De sponsoradministratie inlezen uit Excel, en de lijst met vrijkaarten."""

import io
import re
from datetime import datetime
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook

from festival.conftest import give, make_user
from sponsoring import services
from sponsoring.conftest import make_deal
from sponsoring.models import Deal, DealLine, FreeTicket, Package, Relation
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

# De kolommen van het tabblad Sponsoroverzicht, zoals ze in het bestand staan.
HEADERS = [
    "Datum binnenkomst", "Bedrijfsnaam", "Contactpersoon", "E-mailadres",
    "Pakket 1 (nr. - naam)", "Prijs pakket 1 (€)", "Pakket 2 (nr. - naam)", "Prijs pakket 2 (€)",
    "Pakket 3 (nr. - naam)", "Prijs pakket 3 (€)", "Totaalbedrag (€)", "Totaal vrijkaarten",
    "Vrijkaarten voor", "Vrijkaarten vrijdag", "Vrijkaarten zaterdag",
    "Aantal zaterdag bij verdeling (invoer)", "Logo ontvangen?", "Factuuradres afwijkend?",
    "Factuur verstuurd?", "Betaling ontvangen?", "Notities",
]
NVT = "22 - NVT"


def sponsor(name, *, p1="03 - Goud", price1=700, p2=NVT, price2=0, p3=NVT, price3=0, tickets=5,
            friday=None, saturday=None, logo="Nee", invoiced="Nee", paid="Nee", note=None,
            person="Jan", email="jan@example.org", when=datetime(2026, 11, 3)):
    total = sum(p for p in (price1, price2, price3) if isinstance(p, int))
    return [when, name, person, email, p1, price1, p2, price2, p3, price3, total, tickets, "Zaterdag",
            friday, saturday, None, logo, "Nee", invoiced, paid, note]


def workbook(*rows, name="sponsors.xlsx"):
    book = Workbook()
    sheet = book.active
    sheet.title = "Sponsoroverzicht"
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    # Onder de sponsoren staan in het echte bestand lege regels met formules.
    sheet.append([None] * 10 + ["#VALUE!", 0])
    book.create_sheet("Pakketten").append(["Nr", "Naam"])
    buffer = io.BytesIO()
    book.save(buffer)
    return SimpleUploadedFile(name, buffer.getvalue())


def check(client, upload):
    response = client.post(reverse("sponsoring_import"), {"file": upload})
    html = response.content.decode()
    payload = re.search(r'name="payload" value="([^"]+)"', html)
    return html, payload.group(1) if payload else None


# --- Excel -------------------------------------------------------------------


def test_the_excel_becomes_deals(client, organiser, edition, gold, stage, days, kinds):
    friday, saturday = kinds
    html, payload = check(client, workbook(
        sponsor("Bakkerij Jansen", friday=2, saturday=3, logo="Ja"),
        sponsor("Garage Pieters", p1="20 - Stage", price1=4500, p2="03 - Goud", price2=700, tickets=12,
                note="Combinatieprijs", email="geen-adres"),
        sponsor("Kids BV", p1="21 - Maatwerk KOZ Kids", price1=350, tickets=0, paid="Ja", invoiced="Ja"),
    ))
    assert "3 sponsoren gelezen" in html and "3 deals inlezen" in html
    assert "Bakkerij Jansen" in html and "Maatwerk KOZ Kids (maatwerk)" in html
    # Er is nog niets opgeslagen.
    assert not Deal.objects.exists() and not Relation.objects.exists()

    response = client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert response["Location"] == reverse("sponsoring_deals")
    assert Deal.objects.count() == 3

    bakery = Deal.objects.get(relation__name="Bakkerij Jansen")
    assert (bakery.status, bakery.logo_received, str(bakery.agreed_on)) == ("toegezegd", True, "2026-11-03")
    assert bakery.relation.contact_person == "Jan" and bakery.relation.debtor_code == ""
    row = bakery.ticket_row
    assert row.count == 5 and {d.ticket_type_id: d.count for d in row.types.all()} == {friday.pk: 2, saturday.pk: 3}

    garage = Deal.objects.get(relation__name="Garage Pieters")
    assert sorted(garage.lines.values_list("package__number", "unit_price")) == [
        (3, Decimal("700.00")), (20, Decimal("4500.00")),
    ]
    # 12 vrijkaarten in de Excel, 15 uit de pakketten: de Excel wint.
    assert garage.free_tickets_override == 12 and garage.ticket_row.count == 12
    assert "Combinatieprijs" in garage.note and "geen-adres" in garage.note
    assert garage.relation.email == ""

    kids = Deal.objects.get(relation__name="Kids BV")
    line = kids.lines.get()
    assert (kids.status, line.kind, line.package, line.unit_price) == ("betaald", "maatwerk", None, Decimal("350.00"))
    assert not FreeTicket.objects.filter(deal=kids).exists()

    assert services.dashboard(edition)["confirmed"] == Decimal("6250")
    event = AuditEvent.objects.get(action="sponsoring.deals_imported")
    assert event.details == {"count": 3, "updated": 0}


def test_reading_the_same_file_twice_adds_nothing(client, organiser, edition, gold):
    file = lambda: workbook(sponsor("Bakkerij Jansen"), sponsor("bakkerij jansen"), sponsor("Nieuw"))  # noqa: E731
    html, payload = check(client, file())
    assert "2 nieuw" in html and "1 overgeslagen" in html
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert Deal.objects.count() == 2
    # Dezelfde bevestiging nog eens, en het bestand opnieuw: geen dubbelen.
    # Zonder keuze blijft wat er staat.
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    html, payload = check(client, file())
    assert "0 nieuw" in html and "2 dubbel" in html and "1 overgeslagen" in html
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert Deal.objects.count() == 2 and Relation.objects.count() == 2


def test_an_existing_relation_is_reused(client, organiser, edition, gold, bakery):
    _, payload = check(client, workbook(sponsor("bakkerij jansen", person="Iemand anders")))
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert Relation.objects.count() == 1
    bakery.refresh_from_db()
    assert bakery.contact_person == "Jan Jansen" and bakery.deals.count() == 1


def test_importing_never_creates_an_invoice(client, organiser, edition, gold, bakery, fake_wefact):
    from sponsoring.models import Config

    Config.objects.update_or_create(pk=1, defaults={"invoice_mode": "versturen"})
    _, payload = check(client, workbook(sponsor("Bakkerij Jansen")))
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert Deal.objects.get().status == "toegezegd"
    assert not fake_wefact.calls


@pytest.mark.parametrize("upload, message", [
    (SimpleUploadedFile("oud.xls", b"\xd0\xcf\x11\xe0 oud excel"), ".xlsx"),
    (SimpleUploadedFile("kapot.xlsx", b"PK\x03\x04 geen zip"), "geen geldig Excel"),
    (SimpleUploadedFile("groot.xlsx", b"x" * 600_000), "groter dan 500 kB"),
])
def test_a_wrong_file_is_refused_with_a_reason(client, organiser, edition, upload, message):
    html, payload = check(client, upload)
    assert message in html and payload is None


def test_a_different_spreadsheet_is_recognised(client, organiser, edition):
    book = Workbook()
    book.active.append(["naam", "telefoon"])
    book.active.append(["Iemand", "0612345678"])
    buffer = io.BytesIO()
    book.save(buffer)
    html, payload = check(client, SimpleUploadedFile("contacten.xlsx", buffer.getvalue()))
    assert "niet de sponsoradministratie" in html and payload is None


def test_a_tampered_or_borrowed_confirmation_is_refused(client, organiser, edition, gold):
    _, payload = check(client, workbook(sponsor("Bakkerij Jansen")))
    for bad in (payload[:-3] + "abc", "", "niet-getekend"):
        response = client.post(reverse("sponsoring_import"), {"action": "import", "payload": bad})
        assert response["Location"] == reverse("sponsoring_import")
    # De bevestiging hoort bij wie het bestand inlas.
    other = make_user("collega")
    give(other)
    client.force_login(other)
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert not Deal.objects.exists()


def test_odd_cells_do_not_break_the_import(client, organiser, edition, gold):
    evil = '<script>alert(1)</script> & Zn'
    html, payload = check(client, workbook(
        sponsor(evil, p1="3 – Goud", price1="€ 700,00", tickets="vijf", when="03-11-2026", logo=True),
        sponsor("x" * 400, p1="geen pakket", price1=None, tickets=99999),
    ))
    assert "<script>" not in html
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    first = Deal.objects.get(relation__name=evil[:160])
    assert first.lines.get().unit_price == Decimal("700.00") and str(first.agreed_on) == "2026-11-03"
    second = Deal.objects.exclude(pk=first.pk).get()
    assert len(second.relation.name) == 160 and not second.lines.exists()


# --- Vrijkaarten -------------------------------------------------------------


def test_add_free_tickets_by_hand_with_a_split_over_the_days(client, organiser, edition, days, kinds):
    friday, saturday = kinds
    response = client.post(reverse("sponsoring_tickets"), {
        "category": "vrijwilligers", "name": "Opbouwploeg", "count": 20,
        f"type_{friday.pk}": 8, f"type_{saturday.pk}": 10, "note": "Via Kees",
    })
    assert response.status_code == 302
    row = FreeTicket.objects.get()
    assert (row.category, row.count, row.created_by) == ("vrijwilligers", 20, organiser)
    overview = services.ticket_overview(edition)
    assert overview["total"] == 20 and overview["unassigned"] == 2
    assert [item["count"] for item in overview["per_type"]] == [8, 10]
    html = client.get(reverse("sponsoring_tickets")).content.decode()
    assert "Opbouwploeg" in html and "KOZ Tribute 8" in html and "2 nog geen ticket" in html


def test_more_tickets_per_day_than_the_total_is_refused(client, organiser, edition, days, kinds):
    friday, saturday = kinds
    response = client.post(reverse("sponsoring_tickets"), {
        "category": "algemeen", "name": "Gemeente", "count": 4, f"type_{friday.pk}": 3, f"type_{saturday.pk}": 2,
    })
    assert response.status_code == 200 and "meer kaarten verdeeld" in response.content.decode()
    assert not FreeTicket.objects.exists()


def test_sponsor_rows_come_from_deals_only(client, organiser, edition, gold, bakery, days, kinds):
    friday, saturday = kinds
    response = client.post(reverse("sponsoring_tickets"), {"category": "sponsoring", "name": "Nep", "count": 4})
    assert response.status_code == 200 and not FreeTicket.objects.exists()
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    row = services.sync_free_tickets(deal)
    edit = reverse("sponsoring_ticket_edit", args=[row.pk])
    # Naam, aantal en categorie volgen de deal; de dagen en het vinkje zet je hier.
    client.post(edit, {"category": "algemeen", "name": "Iemand anders", "count": 50,
                       f"type_{saturday.pk}": 5, "handed_out": "on", "note": "Opgehaald door Jan"})
    row.refresh_from_db()
    assert (row.category, row.name, row.count, row.handed_out) == ("sponsoring", "Bakkerij Jansen", 5, True)
    assert list(row.types.values_list("ticket_type_id", "count")) == [(saturday.pk, 5)]
    assert client.post(edit, {f"type_{friday.pk}": 4, f"type_{saturday.pk}": 4}).status_code == 200
    # Weghalen kan alleen via de deal.
    client.post(reverse("sponsoring_ticket_delete", args=[row.pk]))
    assert FreeTicket.objects.filter(pk=row.pk).exists()
    # De verdeling blijft staan als de deal later iets verandert.
    DealLine.objects.create(deal=deal, kind="maatwerk", description="Extra", unit_price=1, free_tickets=2)
    services.sync_free_tickets(deal)
    row.refresh_from_db()
    assert row.count == 7 and row.types.get().count == 5 and row.handed_out


def test_tick_off_what_has_been_handed_out(client, organiser, edition):
    row = FreeTicket.objects.create(edition=edition, name="Burgemeester", count=2)
    url = reverse("sponsoring_ticket_handed_out", args=[row.pk])
    client.post(url, {"done": "1"})
    client.post(url, {"done": "1"})  # een dubbele tik klapt niet terug
    row.refresh_from_db()
    assert row.handed_out
    assert AuditEvent.objects.filter(action="sponsoring.ticket_handed_out").count() == 1
    client.post(url, {"done": "0"})
    row.refresh_from_db()
    assert not row.handed_out


def test_delete_a_manual_row(client, organiser, edition):
    row = FreeTicket.objects.create(edition=edition, name="Burgemeester", count=2)
    client.post(reverse("sponsoring_ticket_delete", args=[row.pk]))
    assert not FreeTicket.objects.exists()


def test_the_list_is_grouped_by_category(client, organiser, edition, gold, bakery):
    services.sync_free_tickets(make_deal(edition, bakery, gold, status=Deal.Status.AGREED))
    FreeTicket.objects.create(edition=edition, category="algemeen", name="Burgemeester", count=2)
    FreeTicket.objects.create(edition=edition, category="vrijwilligers", name="Bouwploeg", count=30, handed_out=True)
    overview = services.ticket_overview(edition)
    assert [(g["key"], g["count"]) for g in overview["groups"]] == [
        ("algemeen", 2), ("sponsoring", 5), ("vrijwilligers", 30),
    ]
    html = client.get(reverse("sponsoring_tickets")).content.decode()
    assert html.index("Algemeen") < html.index("Burgemeester") < html.index("Bakkerij Jansen") < html.index("Bouwploeg")
    assert "Naar de deal" in html


def test_packages_of_the_seed_match_the_numbers_in_the_excel(edition):
    """Het echte bestand verwijst naar pakketten met hun nummer uit de brochure."""
    from django.core.management import call_command

    call_command("koz_sponsorpakketten_2027")
    names = dict(Package.objects.filter(edition=edition).values_list("number", "name"))
    assert names[1] == "Brons" and names[11] == "Reuzenradsponsor" and names[19] == "Terreinbarsponsor"
    assert 21 not in names and 22 not in names


# --- Uit de review van 6 december 2026 ---------------------------------------


def test_a_free_package_stays_free_and_typed_amounts_read_as_in_the_forms(client, organiser, edition, gold):
    from sponsoring.excel_import import _money

    _, payload = check(client, workbook(sponsor("Gratis BV", price1=0), sponsor("Tekst BV", price1="1.250")))
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert DealLine.objects.get(deal__relation__name="Gratis BV").unit_price == Decimal("0")
    assert DealLine.objects.get(deal__relation__name="Tekst BV").unit_price == Decimal("1250")
    # Een getal uit Excel blijft een getal.
    assert (_money(1.25), _money("€ 2.500,00"), _money("700,-"), _money(None)) == (
        Decimal("1.25"), Decimal("2500.00"), Decimal("700.00"), None,
    )


def test_fewer_tickets_than_were_split_resets_the_split(client, organiser, edition, gold, bakery, days, kinds):
    friday, saturday = kinds
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    row = services.sync_free_tickets(deal)
    services.set_type_counts(row, {friday.pk: 3, saturday.pk: 2})
    client.post(reverse("sponsoring_deal_tickets", args=[deal.pk]), {"vrij-free_tickets_override": 4})
    row.refresh_from_db()
    assert row.count == 4 and not row.types.exists()
    # Meer kaarten laat de verdeling staan.
    services.set_type_counts(row, {friday.pk: 1})
    client.post(reverse("sponsoring_deal_tickets", args=[deal.pk]), {"vrij-free_tickets_override": 6})
    assert row.types.count() == 1


# --- Uit de review van 6 december 2026 (tweede ronde) ------------------------


def test_an_empty_ticket_cell_means_what_the_packages_give(client, organiser, edition, gold):
    html, payload = check(client, workbook(
        sponsor("Leeg", tickets=None), sponsor("Tekst", tickets="vijf"), sponsor("Nul", tickets=0),
    ))
    assert "vrijkaarten volgens de pakketten" in html and "None" not in html
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    for name in ("Leeg", "Tekst"):
        deal = Deal.objects.get(relation__name=name)
        assert deal.free_tickets_override is None and deal.ticket_row.count == 5
    # Een ingevulde nul is wel een nul.
    assert Deal.objects.get(relation__name="Nul").free_tickets_override == 0


def test_broken_numbers_in_a_cell_are_not_numbers():
    from sponsoring import excel_import

    for value in (float("nan"), float("inf"), "nan", "inf", "-inf", "1e999"):
        assert excel_import._number(value) == 0
        assert excel_import._count(value) is None
        assert excel_import._money(value) is None


def test_a_sponsor_renamed_by_wefact_is_not_imported_again(client, organiser, edition, gold):
    _, payload = check(client, workbook(sponsor("Bakkerij Jansen")))
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    # Na het koppelen aan WeFact heet de relatie zoals daar.
    Relation.objects.update(name="Bakkerij Jansen B.V.", debtor_code="DB0007")
    html, payload = check(client, workbook(sponsor("Bakkerij Jansen"), sponsor("BAKKERIJ JANSEN BV")))
    assert "1 dubbel" in html and "1 overgeslagen" in html
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert Deal.objects.count() == 1


def test_with_two_relations_of_the_same_name_the_one_from_wefact_wins(client, organiser, edition, gold):
    loose = Relation.objects.create(name="Bakkerij Jansen")
    linked = Relation.objects.create(name="Bakkerij Jansen B.V.", debtor_code="DB0007")
    _, payload = check(client, workbook(sponsor("Bakkerij Jansen")))
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    assert Deal.objects.get().relation == linked and not loose.deals.exists()
    assert Relation.objects.count() == 2


def test_a_package_number_that_means_something_else_here_becomes_custom_work(client, organiser, edition, gold):
    # In de Excel is 03 Zilver; in de app is 03 Goud. Dan niet stil Goud boeken.
    html, payload = check(client, workbook(sponsor("Schilder", p1="03 - Zilver", price1=500, tickets=2)))
    assert "Zilver (maatwerk)" in html
    client.post(reverse("sponsoring_import"), {"action": "import", "payload": payload})
    line = Deal.objects.get().lines.get()
    assert (line.kind, line.package, line.description, line.unit_price) == ("maatwerk", None, "Zilver", Decimal("500.00"))
    assert Deal.objects.get().free_tickets_override == 2


def test_a_wrong_tap_on_the_status_keeps_what_was_filled_in(client, organiser, edition, gold, bakery, days, kinds):
    friday, saturday = kinds
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    row = services.sync_free_tickets(deal)
    services.set_type_counts(row, {friday.pk: 2, saturday.pk: 3})
    FreeTicket.objects.filter(pk=row.pk).update(note="Ophalen bij de kassa", handed_out=True)
    status = reverse("sponsoring_deal_status", args=[deal.pk])
    client.post(status, {"status": "voorgesteld"})
    # Van de lijst af, en niet te openen of af te vinken.
    assert "Bakkerij Jansen" not in client.get(reverse("sponsoring_tickets")).content.decode()
    assert services.ticket_overview(edition)["total"] == 0
    assert client.get(reverse("sponsoring_ticket_edit", args=[row.pk])).status_code == 404
    # Terug op Toegezegd staat alles er weer.
    client.post(status, {"status": "toegezegd"})
    row.refresh_from_db()
    assert (row.count, row.note, row.handed_out) == (5, "Ophalen bij de kassa", True)
    assert {d.ticket_type_id: d.count for d in row.types.all()} == {friday.pk: 2, saturday.pk: 3}
    assert services.ticket_overview(edition)["total"] == 5


def test_a_row_nobody_touched_goes_when_the_deal_is_no_longer_agreed(client, organiser, edition, gold, bakery):
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    services.sync_free_tickets(deal)
    client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "afgevallen"})
    assert not FreeTicket.objects.exists()


def test_the_overview_counts_what_was_agreed_and_only_what_is_for_sale(edition, gold, stage, bakery):
    # Goud met korting verkocht: de omzet is wat er is afgesproken.
    deal = make_deal(edition, bakery, gold, stage, status=Deal.Status.AGREED)
    DealLine.objects.filter(deal=deal, package=gold).update(unit_price=Decimal("500"))
    usage = {row["package"].number: row for row in services.package_usage(edition)}
    assert usage[3]["revenue"] == Decimal("500") and usage[20]["revenue"] == Decimal("5000")
    # Een pakket met een vast aantal dat niet meer wordt aangeboden, telt niet als te verkopen.
    old = Package.objects.create(edition=edition, number=30, name="Oud", price=Decimal("900"), available=4, active=False)
    board = services.dashboard(edition)
    assert board["open_value"] == Decimal("0") and board["open_packages"] == 0
    Package.objects.filter(pk=old.pk).update(active=True)
    board = services.dashboard(edition)
    assert board["open_value"] == Decimal("3600") and board["open_packages"] == 4


# --- Zoeken en filteren in de vrijkaarten --------------------------------------


def test_free_tickets_can_be_searched_and_filtered(client, organiser, edition):
    from sponsoring.models import FreeTicket

    done = FreeTicket.objects.create(edition=edition, name="Burgemeester", count=2, handed_out=True)
    FreeTicket.objects.create(edition=edition, name="Brandweer", count=4)
    url = reverse("sponsoring_tickets")
    html = client.get(url).content.decode()
    assert "Burgemeester" in html and "Brandweer" in html
    html = client.get(url, {"q": "brand"}).content.decode()
    assert "Brandweer" in html and "Burgemeester" not in html
    html = client.get(url, {"toon": "open"}).content.decode()
    assert "Brandweer" in html and "Burgemeester" not in html
    assert "Niemand gevonden" in client.get(url, {"q": "zzz"}).content.decode()
    # Het vinkje brengt je terug naar dezelfde gefilterde lijst.
    back = f"{url}?toon=open"
    response = client.post(reverse("sponsoring_ticket_handed_out", args=[done.pk]), {"done": "0", "next": back})
    assert response["Location"] == back
    response = client.post(
        reverse("sponsoring_ticket_handed_out", args=[done.pk]), {"done": "1", "next": "https://elders.example/"}
    )
    assert response["Location"] == url
