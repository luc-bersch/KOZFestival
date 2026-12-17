"""Dubbele sponsoren: bij het inlezen van de Excel kiezen wat er gebeurt, en
relaties die al dubbel staan samenvoegen."""

from decimal import Decimal

import pytest
from django.urls import reverse

from sponsoring import duplicates
from sponsoring.conftest import make_deal
from sponsoring.models import Deal, DealLine, FreeTicket, Package, Relation
from sponsoring.test_import_en_vrijkaarten import check, sponsor, workbook
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def silver(edition):
    return Package.objects.create(
        edition=edition, number=2, name="Zilver", group="Pakket", price=Decimal("400"), free_tickets=2
    )


def run(client, *rows, **choices):
    """Leest het bestand in en bevestigt met keuzes per regelnummer
    (``r2="vervangen"``; regel 1 van de Excel zijn de koppen)."""
    html, payload = check(client, workbook(*rows))
    data = {"action": "import", "payload": payload}
    data.update({f"keuze-{key[1:]}": value for key, value in choices.items()})
    client.post(reverse("sponsoring_import"), data)
    return html


# --- Namen -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "alike"),
    [
        ("Bakkerij Jansen B.V.", "bakkerij jansen", True),
        ("Bakkerij Jansen", "Jansen Bakkerij", True),
        ("Bakkerij Jansen", "Bakkerij Janssen", True),
        ("Rabobank", "Rabobank Peel Noord", True),
        ("Jumbo Deurne", "Jumbo Helmond", False),
        ("Bakkerij Jansen", "Slagerij Pietersen", False),
        ("AB", "ABC", False),
    ],
)
def test_names_that_look_alike(first, second, alike):
    assert duplicates.look_alike(duplicates.key(first), duplicates.key(second)) is alike


# --- Inlezen: al een deal in deze editie ---------------------------------------


def test_same_packages_keep_by_default_and_only_add_the_note(client, organiser, edition, gold, bakery):
    deal = make_deal(edition, bakery, gold)
    deal.note = "Belt in maart"
    deal.save()
    html = run(client, sponsor("Bakkerij Jansen", person="Kees", note="Wil een banner"))
    assert "dezelfde pakketten" in html and "Bestaande houden" in html
    deal.refresh_from_db()
    bakery.refresh_from_db()
    assert deal.lines.count() == 1 and bakery.contact_person == "Jan Jansen"
    assert deal.note == "Belt in maart\nWil een banner"


def test_same_packages_take_over_the_details_from_the_excel(client, organiser, edition, gold, bakery):
    deal = make_deal(edition, bakery, gold)
    run(client, sponsor("Bakkerij Jansen", person="Kees", email="kees@example.org", logo="Ja", invoiced="Ja"),
        r2="overnemen")
    deal.refresh_from_db()
    bakery.refresh_from_db()
    assert (bakery.contact_person, bakery.email) == ("Kees", "kees@example.org")
    assert deal.status == Deal.Status.INVOICED and deal.logo_received
    assert deal.lines.count() == 1
    assert AuditEvent.objects.get(action="sponsoring.deals_imported").details == {"count": 0, "updated": 1}


def test_other_packages_are_skipped_unless_you_choose(client, organiser, edition, gold, silver, bakery):
    deal = make_deal(edition, bakery, silver)
    html = run(client, sponsor("Bakkerij Jansen"))
    assert "andere pakketten" in html and "Samenvoegen" in html and "Vervangen" in html
    assert [line.package for line in deal.lines.all()] == [silver]


def test_merge_adds_the_packages_that_are_missing(client, organiser, edition, gold, silver, bakery):
    deal = make_deal(edition, bakery, silver)
    run(client, sponsor("Bakkerij Jansen", p2="02 - Zilver", price2=400), r2="samenvoegen")
    assert sorted(line.package.name for line in deal.lines.all()) == ["Goud", "Zilver"]


def test_replace_makes_the_deal_what_the_excel_says(client, organiser, edition, gold, silver, bakery):
    deal = make_deal(edition, bakery, silver)
    deal.free_tickets_override = 9
    deal.save()
    run(client, sponsor("Bakkerij Jansen", tickets=None, paid="Ja"), r2="vervangen")
    deal.refresh_from_db()
    assert [line.package for line in deal.lines.all()] == [gold]
    assert deal.status == Deal.Status.PAID and deal.free_tickets_override is None
    assert FreeTicket.objects.get(deal=deal).count == gold.free_tickets


def test_replace_keeps_sold_tickets_and_take_over_never_goes_back(
    client, organiser, edition, gold, silver, bakery
):
    deal = make_deal(edition, bakery, silver, status=Deal.Status.PAID)
    deal.logo_received = True
    deal.save()
    DealLine.objects.create(
        deal=deal, kind=DealLine.Kind.TICKETS, description="Entreetickets", quantity=10, unit_price=Decimal("20")
    )
    run(client, sponsor("Bakkerij Jansen"), r2="vervangen")
    deal.refresh_from_db()
    kinds = sorted((line.kind, line.package_id) for line in deal.lines.all())
    assert kinds == sorted([(DealLine.Kind.PACKAGE, gold.pk), (DealLine.Kind.TICKETS, None)])
    # De Excel zegt Toegezegd en geen logo: de stand gaat niet terug.
    assert deal.status == Deal.Status.PAID and deal.logo_received


def test_an_invoiced_deal_keeps_its_packages(client, organiser, edition, gold, silver, bakery):
    deal = make_deal(edition, bakery, silver, status=Deal.Status.INVOICED)
    Deal.objects.filter(pk=deal.pk).update(invoice_id="17")
    html = run(client, sponsor("Bakkerij Jansen", paid="Ja", person="Kees"), r2="vervangen")
    assert "factuur" in html and "Vervangen" not in html
    deal.refresh_from_db()
    assert [line.package for line in deal.lines.all()] == [silver]
    # Een keuze die niet kan, wordt het voorzichtige standaardantwoord.
    assert deal.status == Deal.Status.INVOICED
    run(client, sponsor("Bakkerij Jansen", paid="Ja", person="Kees"), r2="overnemen")
    deal.refresh_from_db()
    bakery.refresh_from_db()
    assert [line.package for line in deal.lines.all()] == [silver]
    assert deal.status == Deal.Status.INVOICED and bakery.contact_person == "Kees"


def test_a_made_up_choice_changes_nothing(client, organiser, edition, gold, silver, bakery):
    deal = make_deal(edition, bakery, silver)
    run(client, sponsor("Bakkerij Jansen"), r2="verwijder-alles")
    assert [line.package for line in deal.lines.all()] == [silver]
    assert Deal.objects.count() == 1


# --- Inlezen: een naam die erop lijkt ------------------------------------------


def test_a_look_alike_name_asks_first(client, organiser, edition, gold, bakery):
    html = run(client, sponsor("Bakkerij Janssen"))
    assert "Lijkt op de relatie Bakkerij Jansen" in html
    assert not Deal.objects.exists() and Relation.objects.count() == 1


def test_a_look_alike_can_be_the_same_sponsor(client, organiser, edition, gold, bakery):
    run(client, sponsor("Bakkerij Janssen"), r2="koppel")
    assert Deal.objects.get().relation == bakery and Relation.objects.count() == 1


def test_a_look_alike_can_be_another_sponsor(client, organiser, edition, gold, bakery):
    run(client, sponsor("Bakkerij Janssen"), r2="andere")
    assert Deal.objects.get().relation.name == "Bakkerij Janssen" and Relation.objects.count() == 2


def test_a_look_alike_with_a_deal_can_be_merged(client, organiser, edition, gold, silver, bakery):
    deal = make_deal(edition, bakery, silver)
    run(client, sponsor("Bakkerij Janssen"), r2="samenvoegen")
    assert sorted(line.package.name for line in deal.lines.all()) == ["Goud", "Zilver"]
    assert Relation.objects.count() == 1


# --- Inlezen: twee keer in hetzelfde bestand -------------------------------------


def test_twice_in_the_file_with_the_same_packages_is_skipped(client, organiser, edition, gold):
    html = run(client, sponsor("Nieuw BV"), sponsor("nieuw"))
    assert "Staat al in regel 2" in html
    assert Deal.objects.get().lines.count() == 1


def test_twice_in_the_file_with_other_packages_can_be_combined(client, organiser, edition, gold, silver):
    run(client, sponsor("Nieuw BV"), sponsor("nieuw", p1="02 - Zilver", price1=400, note="Tweede regel"),
        r3="bij-regel")
    deal = Deal.objects.get()
    assert sorted(line.package.name for line in deal.lines.all()) == ["Goud", "Zilver"]
    assert "Tweede regel" in deal.note


def test_combining_with_a_skipped_row_skips_both(client, organiser, edition, gold, silver, bakery):
    make_deal(edition, bakery, gold)
    html = run(
        client, sponsor("Bakkerij Jansen", p1="02 - Zilver", price1=400), sponsor("Bakkerij Jansen BV"),
        r3="bij-regel",
    )
    assert "Samenvoegen met de eerdere regel" in html
    # Regel 2 wordt overgeslagen (het voorstel), dus regel 3 ook: niets verdwijnt stil.
    assert [line.package for line in Deal.objects.get().lines.all()] == [gold]


def test_combined_rows_do_not_double_a_package(client, organiser, edition, gold, silver):
    run(
        client, sponsor("Nieuw BV", p2="02 - Zilver", price2=400, tickets=3),
        sponsor("nieuw", tickets=6), r3="bij-regel",
    )
    deal = Deal.objects.get()
    assert sorted(line.package.name for line in deal.lines.all()) == ["Goud", "Zilver"]
    assert deal.free_tickets_override == 9


def test_look_alikes_within_the_file_are_asked(client, organiser, edition, gold):
    html = run(client, sponsor("Bakkerij Jansen"), sponsor("Bakkerij Janssen"), r3="andere")
    assert "Lijkt op Bakkerij Jansen in regel 2" in html
    assert Deal.objects.count() == 2


# --- Bestaande dubbelen ----------------------------------------------------------


def test_groups_find_same_and_look_alike_names(bakery):
    Relation.objects.create(name="Bakkerij Jansen B.V.")
    Relation.objects.create(name="Bakkerij Janssen")
    Relation.objects.create(name="Slagerij Pietersen")
    groups = duplicates.relation_groups()
    assert len(groups) == 1
    assert groups[0]["relations"][0] == bakery  # die uit WeFact eerst
    assert len(groups[0]["relations"]) == 3


def test_merge_moves_deals_and_fills_in_what_is_missing(organiser, edition, gold, silver, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV", phone="0612345678", note="Via Kees")
    make_deal(edition, other, silver)
    duplicates.merge_relations(bakery, [other], actor=organiser)
    bakery.refresh_from_db()
    assert not Relation.objects.filter(pk=other.pk).exists()
    assert bakery.deals.get().lines.get().package == silver
    assert bakery.phone == "0612345678" and "Via Kees" in bakery.note
    assert AuditEvent.objects.get(action="sponsoring.relation_merged").details == {
        "deals": 1, "merged_deals": 0, "relations": 1,
    }


def test_two_deals_in_one_edition_become_one(organiser, edition, gold, silver, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV")
    keep = make_deal(edition, bakery, gold, status=Deal.Status.PROPOSED)
    drop = make_deal(edition, other, silver, status=Deal.Status.AGREED)
    drop.note = "Logo volgt"
    drop.save()
    duplicates.merge_relations(bakery, [other], actor=organiser)
    deal = Deal.objects.get()
    assert deal.pk == keep.pk and deal.relation == bakery
    assert sorted(line.package.name for line in deal.lines.all()) == ["Goud", "Zilver"]
    assert deal.status == Deal.Status.AGREED and "Logo volgt" in deal.note
    assert FreeTicket.objects.get(deal=deal).count == gold.free_tickets + silver.free_tickets


def test_an_invoiced_deal_never_changes_amount(organiser, edition, gold, silver, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV")
    invoiced = make_deal(edition, bakery, gold, status=Deal.Status.INVOICED)
    Deal.objects.filter(pk=invoiced.pk).update(invoice_id="17")
    make_deal(edition, other, silver)
    with pytest.raises(duplicates.MergeProblem, match="gefactureerd"):
        duplicates.merge_relations(bakery, [other], actor=organiser)
    assert Relation.objects.count() == 2 and DealLine.objects.count() == 2
    # Zonder pakketten bij de andere deal gaat het wel: die lege deal verdwijnt.
    DealLine.objects.filter(deal__relation=other).delete()
    duplicates.merge_relations(bakery, [other], actor=organiser)
    assert Deal.objects.get().pk == invoiced.pk


def test_the_same_package_twice_is_sold_once(organiser, edition, gold, silver, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV")
    make_deal(edition, bakery, gold)
    make_deal(edition, other, gold, silver)
    duplicates.merge_relations(bakery, [other], actor=organiser)
    assert sorted(line.package.name for line in Deal.objects.get().lines.all()) == ["Goud", "Zilver"]


def test_handed_out_tickets_stay_handed_out(organiser, edition, gold, silver, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV")
    make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    drop = make_deal(edition, other, silver, status=Deal.Status.AGREED)
    from sponsoring import services

    services.sync_free_tickets(drop)
    FreeTicket.objects.filter(deal=drop).update(handed_out=True)
    duplicates.merge_relations(bakery, [other], actor=organiser)
    assert FreeTicket.objects.get().handed_out


def test_two_invoiced_deals_are_not_merged(organiser, edition, gold, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV")
    first = make_deal(edition, bakery, gold, status=Deal.Status.INVOICED)
    second = make_deal(edition, other, status=Deal.Status.INVOICED)
    Deal.objects.filter(pk__in=[first.pk, second.pk]).update(invoice_id="17")
    with pytest.raises(duplicates.MergeProblem, match="factuur"):
        duplicates.merge_relations(bakery, [other], actor=organiser)
    assert Deal.objects.count() == 2


def test_two_wefact_customers_are_not_merged_here(organiser, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV", debtor_code="DB0008")
    with pytest.raises(duplicates.MergeProblem, match="WeFact"):
        duplicates.merge_relations(bakery, [other], actor=organiser)
    loose = Relation.objects.create(name="Bakkerij Jansen VOF")
    with pytest.raises(duplicates.MergeProblem, match="moet blijven"):
        duplicates.merge_relations(loose, [bakery], actor=organiser)
    assert Relation.objects.count() == 3


def test_the_page_lists_and_merges(client, organiser, edition, gold, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV")
    make_deal(edition, other, gold)
    assert "1 groep relaties lijkt dubbel" in client.get(reverse("sponsoring_relations")).content.decode()
    page = client.get(reverse("sponsoring_relation_duplicates")).content.decode()
    assert "Zelfde naam" in page and "DB0007" in page
    client.post(reverse("sponsoring_relation_duplicates"), {"blijft": bakery.pk, "weg": [bakery.pk, other.pk]})
    assert list(Relation.objects.all()) == [bakery] and Deal.objects.get().relation == bakery
    assert "Geen dubbele relaties" in client.get(reverse("sponsoring_relation_duplicates")).content.decode()


def test_the_page_only_merges_within_a_group_and_look_alikes_start_unticked(client, organiser, bakery):
    alike = Relation.objects.create(name="Bakkerij Janssen")
    stranger = Relation.objects.create(name="Slagerij Pietersen")
    page = client.get(reverse("sponsoring_relation_duplicates")).content.decode()
    assert "Lijkt op elkaar" in page and f'value="{alike.pk}" checked' not in page
    client.post(reverse("sponsoring_relation_duplicates"), {"blijft": bakery.pk, "weg": [stranger.pk]})
    assert Relation.objects.count() == 3


def test_the_page_explains_why_a_merge_cannot(client, organiser, bakery):
    other = Relation.objects.create(name="Bakkerij Jansen BV", debtor_code="DB0008")
    page = client.get(reverse("sponsoring_relation_duplicates")).content.decode()
    assert "aparte klant in WeFact" in page
    response = client.post(
        reverse("sponsoring_relation_duplicates"), {"blijft": bakery.pk, "weg": [other.pk]}, follow=True
    )
    assert "Voeg ze eerst in WeFact samen" in response.content.decode()
    assert Relation.objects.count() == 2
