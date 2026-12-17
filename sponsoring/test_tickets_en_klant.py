"""Ticketsoorten, tickets bij een deal (gewone prijs, korting, gratis), de
status "Factuur in concept", een nieuwe sponsor bij een nieuwe deal en de
klant die bij de eerste factuur vanzelf in WeFact komt."""

from decimal import Decimal

import pytest
from django.urls import reverse

from festival.conftest import make_user
from festival.models import Edition
from sponsoring import services, wefact
from sponsoring.conftest import make_deal
from sponsoring.models import Deal, DealLine, FreeTicket, Relation, TicketType
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def cantus(edition, no_types):
    return TicketType.objects.create(edition=edition, name="KOZ Cantus", price=Decimal("45"), position=1)


@pytest.fixture
def newcomer(db):
    """Een sponsor die nog niet in WeFact staat, met alles wat daar nodig is."""
    return Relation.objects.create(
        name="Slagerij Nieuw", contact_person="Nel Nieuw", email="nel@example.org",
        address="Dorpsstraat 1", zipcode="5751 AA", city="Deurne", coc_number="12345678",
    )


# --- Ticketsoorten -----------------------------------------------------------


def test_ticket_types_are_a_list_you_keep_yourself(client, organiser, edition, no_types):
    url = reverse("sponsoring_ticket_types")
    assert client.post(url, {"name": "KOZ Cantus", "price": "45,00", "position": 1, "active": "on"}).status_code == 302
    cantus = TicketType.objects.get()
    assert (cantus.name, cantus.price, cantus.edition) == ("KOZ Cantus", Decimal("45.00"), edition)
    # Dezelfde naam nog een keer kan niet.
    assert client.post(url, {"name": "koz cantus", "price": "1", "position": 2}).status_code == 200
    assert TicketType.objects.count() == 1
    edit = reverse("sponsoring_ticket_type_edit", args=[cantus.pk])
    client.post(edit, {"name": "KOZ Cantus", "price": "47,50", "position": 1, "active": "on"})
    cantus.refresh_from_db()
    assert cantus.price == Decimal("47.50")
    html = client.get(url).content.decode()
    assert "KOZ Cantus" in html and "€ 47,50" in html
    client.post(reverse("sponsoring_ticket_type_delete", args=[cantus.pk]))
    assert not TicketType.objects.exists()


def test_a_ticket_type_in_use_stays(client, organiser, edition, cantus, bakery):
    deal = make_deal(edition, bakery)
    client.post(reverse("sponsoring_line_add", args=[deal.pk]),
                {"kind": "tickets", "tickets-ticket_type": cantus.pk, "tickets-count": 2, "tickets-mode": "normaal"})
    response = client.post(reverse("sponsoring_ticket_type_delete", args=[cantus.pk]), follow=True)
    assert TicketType.objects.filter(pk=cantus.pk).exists()
    assert "in gebruik" in response.content.decode()
    assert "Verwijderen" not in client.get(reverse("sponsoring_ticket_type_edit", args=[cantus.pk])).content.decode()


def test_ticket_types_carry_over_from_the_previous_edition(client, organiser, edition, cantus):
    Edition.objects.update(is_current=False)
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    TicketType.objects.create(edition=new, name="koz cantus", price=Decimal("50"))
    TicketType.objects.create(edition=edition, name="KOZ Festival", price=Decimal("32"))
    client.post(reverse("sponsoring_ticket_types_copy"))
    assert sorted(TicketType.objects.filter(edition=new).values_list("name", "price")) == [
        ("KOZ Festival", Decimal("32.00")), ("koz cantus", Decimal("50.00")),
    ]
    # Een soort van een andere editie is hier niet te openen.
    assert client.get(reverse("sponsoring_ticket_type_edit", args=[cantus.pk])).status_code == 404


# --- Tickets bij een deal -----------------------------------------------------


def add_tickets(client, deal, kind, count, mode, discount=""):
    return client.post(
        reverse("sponsoring_line_add", args=[deal.pk]),
        {"kind": "tickets", "tickets-ticket_type": kind.pk, "tickets-count": count,
         "tickets-mode": mode, "tickets-discount": discount},
    )


def test_tickets_at_the_normal_price_with_a_discount_or_free(client, organiser, edition, cantus, bakery):
    deal = make_deal(edition, bakery, status=Deal.Status.PROPOSED)
    add_tickets(client, deal, cantus, 10, "normaal")
    add_tickets(client, deal, cantus, 10, "korting", 10)
    add_tickets(client, deal, cantus, 4, "gratis")
    normal, discount, free = deal.lines.order_by("pk")
    assert (normal.description, normal.tickets, normal.discount) == ("10 × KOZ Cantus", 10, 0)
    assert (discount.description, discount.discount) == ("10 × KOZ Cantus (10% korting)", 10)
    assert (free.description, free.amount, free.free_tickets, free.is_gift) == ("4 × KOZ Cantus (gratis)", 0, 4, True)
    # De prijs is inclusief 9% btw: € 450 en € 405 inclusief, samen € 855 op de factuur.
    assert (normal.amount, discount.amount) == (Decimal("412.84"), Decimal("371.56"))
    total = services.totals(deal)
    assert total["incl"] == Decimal("855.00") and total["tickets"] == 4
    assert all(line.vat_rate == Decimal("9") and line.quantity == 1 for line in (normal, discount, free))
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert "10 × KOZ Cantus (10% korting)" in html and "Gratis" in html and "€ 855,00" in html


def test_a_discount_needs_a_percentage(client, organiser, edition, cantus, bakery):
    deal = make_deal(edition, bakery)
    response = add_tickets(client, deal, cantus, 5, "korting")
    assert response.status_code == 200 and "hoeveel procent" in response.content.decode()
    assert add_tickets(client, deal, cantus, 5, "korting", 100).status_code == 200
    assert not deal.lines.exists()
    # Een soort die uit staat of van een andere editie is, kun je niet kiezen.
    TicketType.objects.filter(pk=cantus.pk).update(active=False)
    assert add_tickets(client, deal, cantus, 5, "normaal").status_code == 200
    assert not deal.lines.exists()


def test_free_tickets_from_a_deal_are_placed_on_the_list_by_type(client, organiser, edition, cantus, gold, bakery):
    festival = TicketType.objects.create(edition=edition, name="KOZ Festival", price=Decimal("32"), position=2)
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    add_tickets(client, deal, cantus, 4, "gratis")
    row = FreeTicket.objects.get(deal=deal)
    # Vijf uit het pakket (nog te verdelen) en vier gratis cantuskaarten.
    assert row.count == 9 and {t.ticket_type_id: t.count for t in row.types.all()} == {cantus.pk: 4}
    overview = services.ticket_overview(edition)
    assert [(item["type"].name, item["count"]) for item in overview["per_type"]] == [
        ("KOZ Cantus", 4), ("KOZ Festival", 0),
    ]
    assert overview["unassigned"] == 5
    # De rest verdeel je zelf.
    client.post(reverse("sponsoring_ticket_edit", args=[row.pk]),
                {f"type_{cantus.pk}": 4, f"type_{festival.pk}": 5})
    assert services.ticket_overview(edition)["unassigned"] == 0
    html = client.get(reverse("sponsoring_tickets")).content.decode()
    assert "KOZ Cantus 4" in html and "KOZ Festival 5" in html and "verdeeld" in html


def test_a_ticket_line_is_changed_by_choosing_again(client, organiser, edition, cantus, bakery):
    deal = make_deal(edition, bakery)
    add_tickets(client, deal, cantus, 10, "normaal")
    line = deal.lines.get()
    edit = reverse("sponsoring_line_edit", args=[line.pk])
    html = client.get(edit).content.decode()
    assert "Gewone prijs" in html and "KOZ Cantus · € 45,00" in html
    client.post(edit, {"ticket_type": cantus.pk, "count": 6, "mode": "korting", "discount": 50})
    line.refresh_from_db()
    assert (line.description, line.tickets, line.discount) == ("6 × KOZ Cantus (50% korting)", 6, 50)
    assert line.amount == Decimal("123.85")  # € 135 inclusief
    # Een regel van vóór de ticketsoorten houdt zijn oude formulier.
    old = DealLine.objects.create(deal=deal, kind="tickets", description="Entreetickets", quantity=3, unit_price=20)
    assert "Omschrijving" in client.get(reverse("sponsoring_line_edit", args=[old.pk])).content.decode()


# --- Een nieuwe sponsor bij een nieuwe deal -----------------------------------


def test_a_new_deal_can_bring_a_new_sponsor(client, organiser, edition, gold, bakery):
    html = client.get(reverse("sponsoring_deals")).content.decode()
    assert 'list="sponsor-namen"' in html and '<option value="Bakkerij Jansen">' in html
    client.post(reverse("sponsoring_deals"), {
        "relation": "  Kapper  Knip ", "contact_person": "Kim Knip", "email": "kim@example.org",
        "package": gold.pk, "status": "voorgesteld",
    })
    relation = Relation.objects.get(name="Kapper Knip")
    assert (relation.contact_person, relation.email, relation.debtor_code) == ("Kim Knip", "kim@example.org", "")
    assert Deal.objects.get().relation == relation
    # Een bestaande naam (hoofdletters en rechtsvorm tellen niet) wordt geen tweede relatie.
    client.post(reverse("sponsoring_deals"), {"relation": "BAKKERIJ JANSEN B.V.", "status": "voorgesteld"})
    assert Relation.objects.count() == 2 and Deal.objects.filter(relation=bakery).count() == 1
    # Wie al een deal heeft, staat niet meer tussen de keuzes.
    assert '<option value="Bakkerij Jansen">' not in client.get(reverse("sponsoring_deals")).content.decode()
    event = AuditEvent.objects.get(action="sponsoring.relation_created")
    assert "Kapper" not in str(event.details) and "kim" not in str(event.details)


def test_the_overview_leads_with_a_new_deal(client, organiser, edition, gold):
    html = client.get(reverse("sponsoring_home")).content.decode()
    assert "Nieuwe deal" in html and f'action="{reverse("sponsoring_deals")}"' in html
    assert "Sponsorpakket" not in html and 'class="list"' not in html


def test_a_new_sponsor_has_its_own_name_and_address(client, organiser, edition, bakery):
    new = Relation.objects.create(name="Kapper Knip")
    url = reverse("sponsoring_relation_edit", args=[new.pk])
    html = client.get(url).content.decode()
    assert "Nog nodig voor de eerste factuur: adres, postcode, plaats, e-mail" in html
    client.post(url, {"name": "Kapper Knip", "email": "kim@example.org", "address": "Markt 2",
                      "zipcode": "5751 bb", "city": "Deurne", "country": "nl", "coc_number": "87654321"})
    new.refresh_from_db()
    assert (new.zipcode, new.country, new.missing_for_debtor) == ("5751 BB", "NL", [])
    # De naam van een ander mag je niet overnemen.
    assert client.post(url, {"name": "Bakkerij Jansen BV"}).status_code == 200
    # Wie in WeFact staat, heeft naam en adres daar.
    html = client.get(reverse("sponsoring_relation_edit", args=[bakery.pk])).content.decode()
    assert 'name="address"' not in html and 'name="name"' not in html


# --- Factuur in concept -------------------------------------------------------


def test_a_concept_invoice_is_a_status_of_its_own(client, organiser, edition, gold, bakery, fake_wefact):
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"})
    deal.refresh_from_db()
    assert deal.status == "concept" and deal.confirmed
    event = AuditEvent.objects.get(action="sponsoring.deal_status")
    assert event.details == {"from": "toegezegd", "to": "concept", "by": "wefact"}
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert "Factuur in concept" in html
    # Nog niet verstuurd: telt als toegezegd geld en staat nog bij te versturen.
    board = services.dashboard(edition)
    assert (board["confirmed"], board["to_invoice"], board["to_invoice_count"]) == (Decimal("700"), Decimal("700"), 1)
    assert services.sync_free_tickets(deal).count == 5
    # In WeFact verstuurd: de app ziet het bij het ophalen.
    fake_wefact.invoice = {**fake_wefact.invoice, "Status": "2"}
    services.refresh_invoice(deal)
    deal.refresh_from_db()
    assert deal.status == "gefactureerd"


def test_a_detached_concept_is_agreed_again(client, organiser, edition, gold, bakery, fake_wefact):
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"})
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "loskoppelen"})
    deal.refresh_from_db()
    assert deal.status == "toegezegd" and not deal.has_invoice


# --- De klant in WeFact bij de eerste factuur -----------------------------------


def invoice(client, deal):
    return client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"}, follow=True)


def test_the_first_invoice_makes_the_customer_in_wefact(client, organiser, edition, gold, newcomer, fake_wefact):
    deal = make_deal(edition, newcomer, gold, status=Deal.Status.AGREED)
    invoice(client, deal)
    added = fake_wefact.of("debtor", "add")
    assert len(added) == 1
    assert {key: added[0].get(key) for key in (
        "CompanyName", "Initials", "SurName", "Sex", "Mailing", "EmailAddress", "Address", "ZipCode", "City",
        "Country", "CompanyNumber",
    )} == {
        "CompanyName": "Slagerij Nieuw", "Initials": "Nel", "SurName": "Nieuw", "Sex": "u", "Mailing": "no", "EmailAddress": "nel@example.org",
        "Address": "Dorpsstraat 1", "ZipCode": "5751 AA", "City": "Deurne", "Country": "NL",
        "CompanyNumber": "12345678",
    }
    assert "TaxNumber" not in added[0] and "DebtorCode" not in added[0]
    newcomer.refresh_from_db()
    assert newcomer.debtor_code == "DB9000" and newcomer.linked
    assert fake_wefact.of("invoice", "add")[0]["DebtorCode"] == "DB9000"
    deal.refresh_from_db()
    assert deal.status == "concept" and deal.has_invoice and not deal.invoice_busy
    event = AuditEvent.objects.get(action="sponsoring.debtor_created")
    assert event.details == {"debtor": "DB9000"}
    # Een tweede factuur (volgend jaar) maakt geen tweede klant.
    services.ensure_debtor(newcomer.pk)
    assert len(fake_wefact.of("debtor", "add")) == 1


def test_without_an_address_the_app_asks_for_it_first(client, organiser, edition, gold, fake_wefact):
    bare = Relation.objects.create(name="Kapper Knip", email="kim@example.org")
    deal = make_deal(edition, bare, gold, status=Deal.Status.AGREED)
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert "mist nog: adres, postcode, plaats" in html and 'name="action" value="concept"' not in html
    response = invoice(client, deal)
    assert "Vul bij de relatie eerst adres, postcode en plaats in" in response.content.decode()
    assert not fake_wefact.calls
    deal.refresh_from_db()
    assert deal.status == "toegezegd" and not deal.invoice_busy and deal.invoice_error == ""


def test_a_customer_that_is_already_in_wefact_is_linked(client, organiser, edition, gold, newcomer, fake_wefact):
    fake_wefact.debtors = [
        {"Identifier": "7", "DebtorCode": "DB0042", "CompanyName": "SLAGERIJ NIEUW"},
        {"Identifier": "8", "DebtorCode": "DB0043", "CompanyName": "Slagerij Nieuwenhuis"},
    ]
    deal = make_deal(edition, newcomer, gold, status=Deal.Status.AGREED)
    invoice(client, deal)
    newcomer.refresh_from_db()
    assert newcomer.debtor_code == "DB0042" and not fake_wefact.of("debtor", "add")
    assert fake_wefact.of("invoice", "add")[0]["DebtorCode"] == "DB0042"
    assert AuditEvent.objects.filter(action="sponsoring.debtor_linked").exists()


def test_two_customers_with_the_same_name_are_not_guessed(client, organiser, edition, gold, newcomer, fake_wefact):
    fake_wefact.debtors = [
        {"Identifier": "7", "DebtorCode": "DB0042", "CompanyName": "Slagerij Nieuw"},
        {"Identifier": "8", "DebtorCode": "DB0043", "CompanyName": "Slagerij Nieuw"},
    ]
    deal = make_deal(edition, newcomer, gold, status=Deal.Status.AGREED)
    response = invoice(client, deal)
    assert "2 klanten die Slagerij Nieuw heten" in response.content.decode()
    assert not fake_wefact.of("debtor", "add") and not fake_wefact.of("invoice", "add")
    deal.refresh_from_db()
    newcomer.refresh_from_db()
    assert not deal.invoice_busy and not deal.has_invoice and newcomer.debtor_code == ""


def test_a_lost_answer_never_makes_a_second_customer(client, organiser, edition, gold, newcomer, fake_wefact):
    deal = make_deal(edition, newcomer, gold, status=Deal.Status.AGREED)
    # Zoeken lukt, het aanmaken krijgt geen antwoord: WeFact heeft de klant wel gemaakt.
    fake_wefact.answers = [
        {"status": "success", "debtors": []},
        wefact.WeFactUncertain("WeFact is nu niet bereikbaar."),
    ]
    response = invoice(client, deal)
    assert "niet zeker of de klant in WeFact is aangemaakt" in response.content.decode()
    deal.refresh_from_db()
    # Er is nog geen factuur gevraagd, dus de deal is niet geclaimd.
    assert not deal.invoice_busy and not deal.has_invoice
    fake_wefact.debtors = [{"Identifier": "7", "DebtorCode": "DB0042", "CompanyName": "Slagerij Nieuw"}]
    invoice(client, deal)
    newcomer.refresh_from_db()
    assert newcomer.debtor_code == "DB0042" and len(fake_wefact.of("debtor", "add")) == 1
    assert len(fake_wefact.of("invoice", "add")) == 1


def test_a_customer_that_belongs_to_another_relation_is_refused(client, organiser, edition, gold, newcomer, fake_wefact):
    Relation.objects.create(name="Slagerij Nieuw (oud)", debtor_code="DB0042")
    fake_wefact.debtors = [{"Identifier": "7", "DebtorCode": "DB0042", "CompanyName": "Slagerij Nieuw"}]
    deal = make_deal(edition, newcomer, gold, status=Deal.Status.AGREED)
    response = invoice(client, deal)
    assert "hoort al bij een andere relatie" in response.content.decode()
    deal.refresh_from_db()
    assert not deal.invoice_busy and not fake_wefact.of("invoice", "add")


def test_a_name_that_only_looks_alike_is_never_linked_by_itself(client, organiser, edition, gold, newcomer, fake_wefact):
    """"Slagerij Nieuw" en "Nieuw Slagerij B.V." zijn misschien hetzelfde
    bedrijf, misschien niet: de app kiest niet en maakt ook geen tweede."""
    fake_wefact.debtors = [{"Identifier": "7", "DebtorCode": "DB0042", "CompanyName": "Slagerij Nieuw B.V."}]
    deal = make_deal(edition, newcomer, gold, status=Deal.Status.AGREED)
    response = invoice(client, deal)
    assert "In WeFact staat al Slagerij Nieuw B.V. (DB0042)" in response.content.decode()
    newcomer.refresh_from_db()
    deal.refresh_from_db()
    assert newcomer.debtor_code == "" and not deal.invoice_busy
    assert not fake_wefact.of("debtor", "add") and not fake_wefact.of("invoice", "add")


def test_the_legal_form_does_not_hide_a_customer(client, organiser, edition, gold, fake_wefact):
    """Zoeken op "Jansen B.V." vindt "Jansen BV" niet; zonder rechtsvorm wel."""
    fake_wefact.debtors = [{"Identifier": "7", "DebtorCode": "DB0042", "CompanyName": "Slagerij Jansen BV"}]
    relation = Relation.objects.create(
        name="Slagerij Jansen B.V.", email="j@example.org", address="Straat 1", zipcode="5751 AA", city="Deurne"
    )
    with pytest.raises(services.Refusal, match="In WeFact staat al Slagerij Jansen BV"):
        services.ensure_debtor(relation.pk)
    assert not fake_wefact.of("debtor", "add")


@pytest.mark.parametrize("how", ["knop", "toezegging"])
def test_an_invoice_for_a_brand_new_customer_is_never_sent_in_the_same_breath(
    client, organiser, edition, gold, newcomer, fake_wefact, how
):
    from sponsoring.models import Config

    Config.objects.update_or_create(pk=1, defaults={"sending_enabled": True, "invoice_mode": "versturen"})
    if how == "knop":
        deal = make_deal(edition, newcomer, gold, status=Deal.Status.AGREED)
        response = client.post(
            reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "maak-en-verstuur"}, follow=True
        )
    else:
        deal = make_deal(edition, newcomer, gold)
        response = client.post(
            reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "toegezegd"}, follow=True
        )
    assert "nu pas als klant in WeFact gezet" in response.content.decode()
    deal.refresh_from_db()
    assert deal.invoice_is_concept and not fake_wefact.of("invoice", "sendbyemail")
    # Na nakijken kan het met de knop.
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "verstuur"})
    assert len(fake_wefact.of("invoice", "sendbyemail")) == 1


def test_a_ticket_line_cannot_outgrow_the_amount_field(client, organiser, edition, cantus, bakery):
    TicketType.objects.filter(pk=cantus.pk).update(price=Decimal("9999.99"))
    deal = make_deal(edition, bakery)
    response = add_tickets(client, deal, cantus, 2000, "normaal")
    assert response.status_code == 200 and "te groot" in response.content.decode()
    assert not deal.lines.exists()


def test_filling_in_the_address_brings_you_back_to_the_deal(client, organiser, edition, gold, fake_wefact):
    bare = Relation.objects.create(name="Kapper Knip")
    deal = make_deal(edition, bare, gold, status=Deal.Status.AGREED)
    url = reverse("sponsoring_relation_edit", args=[bare.pk]) + f"?deal={deal.pk}"
    assert url in client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    response = client.post(url, {"name": "Kapper Knip", "email": "kim@example.org", "address": "Markt 2",
                                 "zipcode": "5751 BB", "city": "Deurne", "country": "NL"})
    assert response["Location"] == reverse("sponsoring_deal", args=[deal.pk]) + "#factuur"
    # Een verzonnen nummer stuurt niemand ergens anders heen.
    response = client.post(reverse("sponsoring_relation_edit", args=[bare.pk]) + "?deal=999999",
                           {"name": "Kapper Knip", "country": "NL"})
    assert response["Location"] == reverse("sponsoring_relations")


# --- Tickets als eigen blok bij de deal ----------------------------------------


def test_tickets_have_their_own_block_at_the_deal(client, organiser, edition, cantus, gold, bakery):
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    url = reverse("sponsoring_deal", args=[deal.pk])
    html = client.get(url).content.decode()
    regels, tickets = html.split('id="tickets"')[0], html.split('id="tickets"')[1].split('id="factuur"')[0]
    # Wat de pakketten geven is het begin; het staat bij Tickets, niet bij de regel.
    assert "5 vrijkaart" not in regels.split('id="regels"')[1]
    assert "Vrijkaarten bij de pakketten" in tickets and "5 vrijkaarten" in tickets
    # Niet meer bij Gegevens.
    assert 'name="free_tickets_override"' not in html and 'name="vrij-free_tickets_override"' in html
    # Hier pas je het aan.
    response = client.post(reverse("sponsoring_deal_tickets", args=[deal.pk]), {"vrij-free_tickets_override": 4})
    assert response["Location"] == url + "#tickets"
    assert services.totals(deal := Deal.objects.get(pk=deal.pk))["tickets"] == 4
    assert FreeTicket.objects.get(deal=deal).count == 4
    # Gratis tickets komen er bovenop, ook bij een zelf bepaald aantal.
    add_tickets(client, deal, cantus, 2, "gratis")
    add_tickets(client, deal, cantus, 3, "normaal")
    total = services.totals(deal)
    assert (total["tickets_base"], total["tickets_gifts"], total["tickets"]) == (4, 2, 6)
    assert FreeTicket.objects.get(deal=deal).count == 6
    html = client.get(url).content.decode()
    tickets = html.split('id="tickets"')[1].split('id="factuur"')[0]
    assert "2 × KOZ Cantus (gratis)" in tickets and "3 × KOZ Cantus" in tickets and "Zelf bepaald" in tickets
    assert "KOZ Cantus" not in html.split('id="tickets"')[0].split('id="regels"')[1]
    # Leeg maken is weer wat de pakketten geven.
    client.post(reverse("sponsoring_deal_tickets", args=[deal.pk]), {"vrij-free_tickets_override": ""})
    assert services.totals(Deal.objects.get(pk=deal.pk))["tickets"] == 5 + 2
    # Alleen via een formulier.
    assert client.get(reverse("sponsoring_deal_tickets", args=[deal.pk])).status_code == 405


def test_the_new_deal_form_is_a_search_list(client, organiser, edition, bakery):
    for name in ("sponsoring_home", "sponsoring_deals"):
        html = client.get(reverse(name)).content.decode()
        assert "sponsoring/deal_new.js" in html and "data-deal-new" in html, name
        assert '<option value="Bakkerij Jansen">' in html


# --- Bedrijfsgegevens opzoeken (festival/ai.py) --------------------------------


def company_answer(**found):
    from festival.test_gebruiksgemak import Block, answer

    fields = dict.fromkeys(
        ("address", "zipcode", "city", "country", "coc_number", "vat_number", "website", "email",
         "phone", "source", "remark"),
        "",
    )
    fields.update(found)
    return answer(Block(type="tool_use", name="bedrijfsgegevens", input=fields), stop_reason="tool_use")


def test_company_details_are_looked_up_as_a_proposal(client, organiser, monkeypatch, settings):
    from festival import ai
    from festival.test_gebruiksgemak import Block, FakeClaude, answer

    settings.ANTHROPIC_API_KEY = "test-sleutel"
    relation = Relation.objects.create(name="Bakkerij Jansen", email="eigen@example.org")
    fake = FakeClaude(
        answer(Block(type="server_tool_use", name="web_search"), stop_reason="pause_turn"),
        company_answer(
            address="Dorpsstraat 1", zipcode="5751 ab", city="Deurne", country="nl", coc_number="12345678",
            vat_number="NL123456789B01", website="javascript:alert(1)", email="info@bakkerij.example",
            source="https://bakkerij.example/contact",
        ),
    )
    monkeypatch.setattr(ai, "_client", lambda: fake)
    url = reverse("sponsoring_relation_lookup", args=[relation.pk])
    html = client.post(url).content.decode()
    assert 'value="Dorpsstraat 1"' in html and 'value="5751 AB"' in html and 'value="12345678"' in html
    assert "Gevonden en hieronder ingevuld" in html and "https://bakkerij.example/contact" in html
    # Wat er al stond blijft staan, en een adres dat geen webadres is komt er niet in.
    assert 'value="eigen@example.org"' in html and "info@bakkerij.example" not in html
    assert "javascript:" not in html
    # Na de pauze gaat hetzelfde gesprek verder.
    assert len(fake.requests) == 2 and fake.requests[1]["messages"][1]["role"] == "assistant"
    assert "Bakkerij Jansen" in fake.requests[0]["messages"][0]["content"]
    # Er is niets opgeslagen.
    relation.refresh_from_db()
    assert relation.address == "" and relation.coc_number == ""
    event = AuditEvent.objects.filter(action="sponsoring.relation_lookup").latest("sequence")
    assert event.details == {"found": 5}
    # Het formulier slaat op bij de relatie zelf, niet bij het opzoeken.
    assert f'action="{reverse("sponsoring_relation_edit", args=[relation.pk])}"' in html


def test_company_lookup_needs_the_key_and_the_organisation(client, organiser):
    relation = Relation.objects.create(name="Bakkerij Jansen")
    url = reverse("sponsoring_relation_lookup", args=[relation.pk])
    assert "Gegevens opzoeken" not in client.get(reverse("sponsoring_relation_edit", args=[relation.pk])).content.decode()
    assert client.post(url).status_code == 302  # zonder sleutel geen aanroep (_no_real_ai)
    assert client.get(url).status_code == 405
    client.force_login(make_user("vrijwilliger"))
    assert client.post(url).status_code == 403
