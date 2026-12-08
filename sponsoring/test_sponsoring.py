"""Pakketten, deals, het overzicht en de vrijkaarten die uit een deal komen."""

from decimal import Decimal

import pytest
from django.core.management import call_command
from django.urls import reverse

from festival.models import Edition
from sponsoring import services
from sponsoring.conftest import make_deal
from sponsoring.forms import MoneyField
from sponsoring.models import Deal, DealLine, FreeTicket, Package, Relation, TicketType
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db


# --- Bedragen ----------------------------------------------------------------


@pytest.mark.parametrize(
    "typed, value",
    [
        ("700", "700"),
        ("1.250", "1250"),
        ("€ 2.500,00", "2500.00"),
        ("12,5", "12.5"),
        ("12.50", "12.50"),
        ("300,-", "300"),
    ],
)
def test_amounts_are_read_the_way_people_type_them(typed, value):
    assert MoneyField().clean(typed) == Decimal(value)


def test_a_negative_or_absurd_amount_is_refused():
    from django.core.exceptions import ValidationError

    for typed in ("-5", "1000000", "veel"):
        with pytest.raises(ValidationError):
            MoneyField().clean(typed)


# --- Pakketten ---------------------------------------------------------------


def test_add_a_package(client, organiser, edition):
    response = client.post(
        reverse("sponsoring_packages"),
        {
            "number": 4, "name": "Crewshirt mouw", "group": "Crewshirts", "price": "400",
            "free_tickets": 4, "available": 2, "benefits": "Logo op de mouw\nUitnodiging borrel", "active": "on",
        },
    )
    assert response.status_code == 302
    package = Package.objects.get()
    assert (package.edition, package.price, package.available) == (edition, Decimal("400"), 2)
    assert package.benefit_lines == ["Logo op de mouw", "Uitnodiging borrel"]
    html = client.get(reverse("sponsoring_packages")).content.decode()
    assert "Crewshirt mouw" in html and "2 vrij" in html and "0 van 2 verkocht" in html and "€ 400,00" in html


def test_a_package_number_is_unique_per_edition(client, organiser, edition, gold):
    response = client.post(reverse("sponsoring_packages"), {"number": 3, "name": "Dubbel", "price": "1", "free_tickets": 0})
    assert response.status_code == 200
    assert "al in gebruik" in response.content.decode()
    assert Package.objects.count() == 1


def test_packages_are_copied_from_the_previous_edition(client, organiser, edition, gold, stage):
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    Package.objects.create(edition=new, number=3, name="Goud nieuw", price=800)
    html = client.get(reverse("sponsoring_packages")).content.decode()
    assert "Pakketten van KOZ 2027 overnemen" in html
    client.post(reverse("sponsoring_packages_copy"))
    copied = Package.objects.filter(edition=new)
    # Nummer 3 stond er al en blijft zoals het was; nummer 20 komt erbij.
    assert sorted(copied.values_list("number", "name", "price", "available")) == [
        (3, "Goud nieuw", Decimal("800.00"), None),
        (20, "Stage", Decimal("5000.00"), 1),
    ]
    assert Package.objects.filter(edition=edition).count() == 2
    client.post(reverse("sponsoring_packages_copy"))
    assert copied.count() == 2
    assert AuditEvent.objects.filter(action="sponsoring.packages_copied").count() == 1


def test_a_package_in_a_deal_cannot_be_deleted(client, organiser, edition, gold, bakery):
    make_deal(edition, bakery, gold)
    client.post(reverse("sponsoring_package_delete", args=[gold.pk]))
    assert Package.objects.filter(pk=gold.pk).exists()
    assert "Verwijderen" not in client.get(reverse("sponsoring_package_edit", args=[gold.pk])).content.decode()


def test_the_brochure_packages_are_seeded_once(edition):
    call_command("koz_sponsorpakketten_2027")
    packages = Package.objects.filter(edition=edition)
    assert packages.count() == 20
    assert sum(p.price for p in packages) == Decimal("34175")
    wheel = packages.get(number=11)
    assert (wheel.price, wheel.free_tickets, wheel.available) == (Decimal("1250"), 5, 12)
    assert packages.get(number=1).available is None
    assert "sponsorborrel" in packages.get(number=20).benefits
    # Wie ze daarna weghaalt of aanpast, krijgt ze niet terug.
    packages.delete()
    call_command("koz_sponsorpakketten_2027")
    assert not Package.objects.exists()


def test_the_seed_leaves_another_edition_alone():
    Edition.objects.create(name="KOZ 2028", is_current=True)
    call_command("koz_sponsorpakketten_2027")
    assert not Package.objects.exists()


# --- Deals -------------------------------------------------------------------


def test_a_deal_takes_amount_and_tickets_from_the_package(client, organiser, edition, gold, bakery):
    response = client.post(
        reverse("sponsoring_deals"), {"relation": "bakkerij jansen bv", "package": gold.pk, "status": "voorgesteld"}
    )
    deal = Deal.objects.get()
    assert response["Location"] == reverse("sponsoring_deal", args=[deal.pk])
    line = deal.lines.get()
    assert (line.package, line.unit_price, line.free_tickets) == (gold, Decimal("700"), 5)
    total = services.totals(deal)
    assert (total["excl"], total["incl"], total["tickets"]) == (Decimal("700"), Decimal("847.00"), 5)
    # Een voorstel staat nog niet op de vrijkaartenlijst.
    assert not FreeTicket.objects.exists()


def test_one_deal_per_relation_per_edition(client, organiser, edition, gold, bakery):
    make_deal(edition, bakery, gold)
    response = client.post(reverse("sponsoring_deals"), {"relation": bakery.name, "status": "voorgesteld"})
    assert response.status_code == 200
    assert Deal.objects.count() == 1


def test_a_combination_deal_with_adjusted_price_custom_work_and_bought_tickets(
    client, organiser, edition, gold, stage, bakery, no_types
):
    deal = make_deal(edition, bakery, gold)
    add = reverse("sponsoring_line_add", args=[deal.pk])
    client.post(add, {"kind": "pakket", "pakket-package": stage.pk, "pakket-quantity": 1})
    client.post(add, {"kind": "maatwerk", "maatwerk-description": "Banner bij de ingang",
                      "maatwerk-unit_price": "250", "maatwerk-free_tickets": 2})
    # Tien tickets van € 21,80 inclusief 9% btw: € 200 exclusief.
    festival = TicketType.objects.create(edition=edition, name="KOZ Festival", price=Decimal("21.80"))
    client.post(add, {"kind": "tickets", "tickets-ticket_type": festival.pk, "tickets-count": 10,
                      "tickets-mode": "normaal"})
    # De combinatieprijs: het stagepakket voor 4.500 in plaats van 5.000.
    line = deal.lines.get(package=stage)
    client.post(
        reverse("sponsoring_line_edit", args=[line.pk]),
        {"description": line.description, "quantity": 1, "unit_price": "4.500", "free_tickets": 8},
    )
    total = services.totals(deal)
    assert total["excl"] == Decimal("5650")  # 700 + 4500 + 250 + 200
    assert total["vat"] == [
        {"rate": Decimal("21"), "amount": Decimal("1144.50")},
        {"rate": Decimal("9"), "amount": Decimal("18.00")},
    ]
    assert total["incl"] == Decimal("6812.50")
    # Bijgekochte tickets zijn geen vrijkaarten.
    assert total["tickets"] == 5 + 8 + 2
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert "€ 5.650,00" in html and "Btw 9%" in html and "pakketprijs € 5.000,00" in html


def test_an_agreed_deal_puts_its_free_tickets_on_the_list(client, organiser, edition, gold, bakery):
    deal = make_deal(edition, bakery, gold)
    status = reverse("sponsoring_deal_status", args=[deal.pk])
    client.post(status, {"status": "toegezegd"})
    row = FreeTicket.objects.get()
    assert (row.deal, row.category, row.name, row.count) == (deal, "sponsoring", "Bakkerij Jansen", 5)
    deal.refresh_from_db()
    assert deal.agreed_on is not None
    # Zelf een ander aantal afspreken: de lijst volgt.
    client.post(reverse("sponsoring_deal_tickets", args=[deal.pk]), {"vrij-free_tickets_override": 8})
    row.refresh_from_db()
    assert row.count == 8
    # Een regel erbij verandert het zelf bepaalde aantal niet.
    client.post(reverse("sponsoring_line_add", args=[deal.pk]),
                {"kind": "maatwerk", "maatwerk-description": "Extra", "maatwerk-unit_price": "1", "maatwerk-free_tickets": 3})
    row.refresh_from_db()
    assert row.count == 8
    # Valt de deal af, dan verdwijnt de regel; komt hij terug, dan staat hij er weer.
    client.post(status, {"status": "afgevallen"})
    assert not FreeTicket.objects.exists()
    client.post(status, {"status": "betaald"})
    assert FreeTicket.objects.get().count == 8


def test_an_empty_deal_cannot_be_agreed(client, organiser, edition, bakery):
    deal = make_deal(edition, bakery)
    client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "toegezegd"})
    deal.refresh_from_db()
    assert deal.status == "voorgesteld"


def test_an_unknown_status_is_refused(client, organiser, edition, gold, bakery):
    deal = make_deal(edition, bakery, gold)
    client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "gratis"})
    deal.refresh_from_db()
    assert deal.status == "voorgesteld"


def test_deleting_a_deal_removes_its_lines_and_free_tickets(client, organiser, edition, gold, bakery):
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    services.sync_free_tickets(deal)
    client.post(reverse("sponsoring_deal_delete", args=[deal.pk]))
    assert not Deal.objects.exists() and not DealLine.objects.exists() and not FreeTicket.objects.exists()
    assert Relation.objects.filter(pk=bakery.pk).exists()


def test_search_and_status_filter(client, organiser, edition, gold, bakery):
    make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    make_deal(edition, Relation.objects.create(name="Garage Pieters"), gold)
    page = reverse("sponsoring_deals")
    assert "Garage Pieters" not in client.get(page, {"status": "toegezegd"}).content.decode()
    html = client.get(page, {"q": "garage"}).content.decode()
    assert "Garage Pieters" in html and "Bakkerij Jansen" not in html
    assert client.get(page, {"status": "<script>"}).status_code == 200


# --- Beschikbaarheid en overzicht -------------------------------------------


def test_availability_counts_agreed_deals_only(edition, stage, bakery):
    make_deal(edition, bakery, stage)
    row = services.package_usage(edition)[0]
    assert (row["sold"], row["proposed"], row["left"], row["full"]) == (0, 1, 1, False)
    Deal.objects.update(status=Deal.Status.INVOICED)
    row = services.package_usage(edition)[0]
    assert (row["sold"], row["proposed"], row["left"], row["full"], row["over"]) == (1, 0, 0, True, False)
    make_deal(edition, Relation.objects.create(name="Tweede"), stage, status=Deal.Status.AGREED)
    assert services.package_usage(edition)[0]["over"] is True
    Deal.objects.update(status=Deal.Status.LOST)
    assert services.package_usage(edition)[0]["left"] == 1


def test_the_dashboard_adds_it_all_up(client, organiser, edition, gold, stage, bakery):
    make_deal(edition, bakery, gold, stage, status=Deal.Status.PAID)
    make_deal(edition, Relation.objects.create(name="Tweede"), gold, status=Deal.Status.AGREED)
    make_deal(edition, Relation.objects.create(name="Derde"), gold, status=Deal.Status.INVOICED)
    make_deal(edition, Relation.objects.create(name="Vierde"), gold)
    make_deal(edition, Relation.objects.create(name="Vijfde"), gold, status=Deal.Status.LOST)
    board = services.dashboard(edition)
    assert board["confirmed"] == Decimal("7100") and board["confirmed_count"] == 3
    assert board["paid"] == Decimal("5700")
    assert board["to_invoice"] == Decimal("700") and board["outstanding"] == Decimal("700")
    assert board["proposed"] == Decimal("700")
    assert board["tickets"] == 15 + 5 + 5
    assert (board["sold_packages"], board["open_packages"]) == (4, 0)
    html = client.get(reverse("sponsoring_home")).content.decode()
    # Het overzicht: de cijfers en de grote knop; de lijst met pakketten staat bij Pakketten.
    assert "€ 7.100,00" in html and "Nieuwe deal" in html and "4 verkocht" in html
    assert 'list="sponsor-namen"' in html and "Uitverkocht" not in html


def test_the_dashboard_shows_what_is_still_for_sale(edition, stage):
    Package.objects.filter(pk=stage.pk).update(available=3)
    board = services.dashboard(edition)
    assert (board["open_packages"], board["open_value"]) == (3, Decimal("15000"))


def test_without_an_edition_the_screens_explain_why(client, organiser):
    Edition.objects.update(is_current=False)
    for name in ("sponsoring_home", "sponsoring_deals", "sponsoring_packages", "sponsoring_tickets", "sponsoring_import"):
        assert client.get(reverse(name)).status_code == 200, name


def test_every_action_has_a_readable_label_in_the_audit_log():
    """Elke actie die sponsoring vastlegt heeft een Nederlandse omschrijving."""
    import re
    from pathlib import Path

    labels = AuditEvent(action="").action_label_map
    used = set()
    for path in Path(__file__).parent.rglob("*.py"):
        if path.name.startswith("test_") or path.name == "conftest.py":
            continue
        used |= set(re.findall(r'"(sponsoring\.[a-z_0-9]+)"', path.read_text(encoding="utf-8")))
    used.discard("sponsoring.excel_import")  # het zout van de import, geen actie
    assert used and used <= set(labels), sorted(used - set(labels))
