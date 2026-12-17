"""De koppeling met WeFact: relaties ophalen en facturen maken, versturen en
bijwerken. Geen test praat met het echte WeFact (``conftest._no_real_wefact``)."""

import urllib.error
from datetime import timedelta
from decimal import Decimal

import pytest

from festival.conftest import PASSWORD
from django.core.management import call_command
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from sponsoring import services, wefact
from sponsoring.conftest import make_deal
from sponsoring.models import Config, Deal, DealLine, FreeTicket, Relation
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

KEY = "geheime-testsleutel"


def test_nested_values_are_sent_the_way_wefact_expects():
    body = wefact.encode({"DebtorCode": "DB1", "InvoiceLines": [{"Description": "Goud & meer", "Number": 1}], "Leeg": None})
    assert body.decode() == (
        "DebtorCode=DB1&InvoiceLines%5B0%5D%5BDescription%5D=Goud+%26+meer&InvoiceLines%5B0%5D%5BNumber%5D=1"
    )


def test_without_a_key_nothing_is_sent(client, organiser, edition, gold, bakery):
    assert not wefact.configured()
    with pytest.raises(wefact.WeFactError):
        wefact.call("debtor", "list")
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    # De autouse-fixture laat elke aanroep van WeFact falen: dit mag er dus geen doen.
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"})
    client.post(reverse("sponsoring_relations_sync"))
    deal.refresh_from_db()
    assert not deal.has_invoice
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert "WeFact is nog niet gekoppeld" in html and "Concept maken" not in html


def test_an_error_never_shows_the_key(fake_wefact):
    # Ook als WeFact de sleutel zelf zou terugsturen, komt hij niet in de melding.
    fake_wefact.answers = [{"status": "error", "errors": [f"Ongeldige api_key {KEY}", "IP niet toegestaan"]}]
    with pytest.raises(wefact.WeFactError) as caught:
        wefact.call("debtor", "list")
    assert "IP niet toegestaan" in str(caught.value) and KEY not in str(caught.value)
    for answer in (b"<html>kapot</html>", b"[1, 2]"):
        fake_wefact.answers = [answer]
        with pytest.raises(wefact.WeFactError):
            wefact.call("debtor", "list")
    # De sleutel zit alleen in het verzoek zelf.
    assert fake_wefact.calls[0]["api_key"] == KEY


def test_a_refused_or_unreachable_wefact_gives_a_plain_message(settings, monkeypatch):
    settings.WEFACT_API_KEY = KEY

    def forbidden(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

    monkeypatch.setattr(wefact, "_post", _real_post)
    monkeypatch.setattr(wefact, "_open", forbidden)
    with pytest.raises(wefact.WeFactError) as caught:
        wefact.call("debtor", "list")
    assert "0.0.0.0/0" in str(caught.value) and KEY not in str(caught.value)

    def down(request, timeout):
        raise urllib.error.URLError("geen verbinding")

    monkeypatch.setattr(wefact, "_open", down)
    with pytest.raises(wefact.WeFactError) as caught:
        wefact.call("debtor", "list")
    assert "niet bereikbaar" in str(caught.value)

    settings.WEFACT_API_URL = "http://api.mijnwefact.nl/v2/"
    with pytest.raises(wefact.WeFactError) as caught:
        wefact.call("debtor", "list")
    assert "https" in str(caught.value)


# De echte ``_post`` van vóór de autouse-fixture, voor de test hierboven.
_real_post = wefact._post


# --- Relaties ----------------------------------------------------------------


def test_all_debtors_become_relations(client, organiser, fake_wefact, bakery):
    loose = Relation.objects.create(name="Garage Pieters B.V.", contact_person="Piet", email="piet@example.org")
    fake_wefact.debtors = [
        {"Identifier": "7", "DebtorCode": "DB0007", "CompanyName": "Bakkerij Jansen VOF", "Initials": "J.", "SurName": "Jansen", "EmailAddress": "info@jansen.example"},
        {"Identifier": "8", "DebtorCode": "DB0008", "CompanyName": "Garage Pieters BV", "EmailAddress": ""},
        {"Identifier": "9", "DebtorCode": "DB0009", "CompanyName": "", "Initials": "K.", "SurName": "de Vries", "EmailAddress": "k@example.org;tweede@example.org"},
        {"Identifier": "10", "DebtorCode": "", "CompanyName": "Zonder nummer"},
        "geen dict",
    ]
    response = client.post(reverse("sponsoring_relations_sync"), follow=True)
    assert "3 relaties uit WeFact: 1 nieuw, 1 bijgewerkt, 1 gekoppeld" in response.content.decode()
    bakery.refresh_from_db()
    assert (bakery.name, bakery.email, bakery.wefact_id) == ("Bakkerij Jansen VOF", "info@jansen.example", "7")
    # De losse relatie uit de Excel krijgt het debiteurnummer; haar eigen
    # contactpersoon blijft staan omdat WeFact er geen heeft.
    loose.refresh_from_db()
    assert (loose.debtor_code, loose.contact_person, loose.email) == ("DB0008", "Piet", "piet@example.org")
    person = Relation.objects.get(debtor_code="DB0009")
    assert (person.name, person.email) == ("K. de Vries", "k@example.org")
    assert Relation.objects.count() == 3
    assert Config.load().relations_synced_at is not None
    # Nog een keer ophalen maakt geen dubbelen.
    client.post(reverse("sponsoring_relations_sync"))
    assert Relation.objects.count() == 3


def test_an_ambiguous_name_is_not_linked_automatically(fake_wefact):
    loose = Relation.objects.create(name="Jansen")
    fake_wefact.debtors = [
        {"Identifier": "1", "DebtorCode": "DB1", "CompanyName": "Jansen"},
        {"Identifier": "2", "DebtorCode": "DB2", "CompanyName": "Jansen BV"},
    ]
    result = services.sync_relations()
    loose.refresh_from_db()
    assert loose.debtor_code == "" and result["linked"] == 0 and Relation.objects.count() == 3


def test_many_debtors_are_fetched_in_pages(fake_wefact):
    fake_wefact.debtors = [
        {"Identifier": str(i), "DebtorCode": f"DB{i:04d}", "CompanyName": f"Bedrijf {i}"} for i in range(1, 621)
    ]
    assert len(wefact.debtors()) == 620
    # Door tot een lege pagina: zo valt er niets weg als WeFact minder per
    # pagina geeft dan gevraagd.
    assert [c["offset"] for c in fake_wefact.of("debtor", "list")] == ["0", "500", "620"]


def test_merge_a_loose_relation_into_the_one_from_wefact(client, organiser, edition, gold, bakery):
    loose = Relation.objects.create(name="Bakker Jansen", contact_person="Jan", note="Wil graag vooraan")
    Relation.objects.filter(pk=bakery.pk).update(contact_person="")
    deal = make_deal(edition, loose, gold, status=Deal.Status.AGREED)
    services.sync_free_tickets(deal)
    client.post(reverse("sponsoring_relation_merge", args=[loose.pk]), {"target": bakery.pk})
    deal.refresh_from_db()
    bakery.refresh_from_db()
    assert deal.relation == bakery and not Relation.objects.filter(pk=loose.pk).exists()
    assert bakery.contact_person == "Jan" and "vooraan" in bakery.note
    assert FreeTicket.objects.get().name == "Bakkerij Jansen"
    # Een relatie die al gekoppeld is, voeg je niet samen.
    other = Relation.objects.create(name="Ander", debtor_code="DB0099")
    assert client.post(reverse("sponsoring_relation_merge", args=[bakery.pk]), {"target": other.pk}).status_code == 404


def test_merging_when_both_have_a_deal_makes_one_deal(client, organiser, edition, gold, bakery):
    # Tot december 2026 weigerde dit; nu gaan de twee deals samen
    # (sponsoring/duplicates.py, getest in test_dubbelen.py).
    loose = Relation.objects.create(name="Bakker Jansen")
    make_deal(edition, loose, gold)
    kept = make_deal(edition, bakery, gold)
    client.post(reverse("sponsoring_relation_merge", args=[loose.pk]), {"target": bakery.pk})
    assert not Relation.objects.filter(pk=loose.pk).exists()
    assert Deal.objects.get().pk == kept.pk and kept.lines.count() == 1  # hetzelfde pakket telt één keer


# --- Facturen ----------------------------------------------------------------


def agreed_deal(edition, relation, package):
    deal = make_deal(edition, relation, package, status=Deal.Status.AGREED)
    DealLine.objects.create(
        deal=deal, kind=DealLine.Kind.TICKETS, description="Entreetickets", quantity=10, unit_price=Decimal("20")
    )
    return deal


def test_a_concept_invoice_carries_the_lines_with_the_right_vat(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"})
    call = fake_wefact.of("invoice", "add")[0]
    assert call["DebtorCode"] == "DB0007"
    assert call["InvoiceLines[0][Description]"] == "Sponsorpakket Goud"
    assert (call["InvoiceLines[0][PriceExcl]"], call["InvoiceLines[0][TaxCode]"]) == ("700.00", "V21")
    assert (call["InvoiceLines[1][Number]"], call["InvoiceLines[1][PriceExcl]"], call["InvoiceLines[1][TaxCode]"]) == ("10", "20.00", "V9")
    assert "Sponsoring KOZ 2027" in call["ReferenceNumber"]
    deal.refresh_from_db()
    assert (deal.invoice_id, deal.invoice_status, deal.status) == ("55", 0, "concept")
    assert deal.invoice_amount == Decimal("1065.00")
    assert call["ReferenceNumber"].endswith(f" · {deal.pk}")
    # Er is nog niets verstuurd.
    assert not fake_wefact.of("invoice", "sendbyemail")
    event = AuditEvent.objects.get(action="sponsoring.invoice_created")
    assert event.actor == organiser and event.details["lines"] == 2


def test_a_deal_gets_one_invoice_at_most(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    for _ in range(2):
        client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"})
    assert len(fake_wefact.of("invoice", "add")) == 1
    # Met een factuur liggen de regels vast.
    line = deal.lines.first()
    client.post(reverse("sponsoring_line_delete", args=[line.pk]))
    client.post(reverse("sponsoring_line_edit", args=[line.pk]), {"description": "x", "quantity": 1, "unit_price": "1", "free_tickets": 0})
    client.post(reverse("sponsoring_line_add", args=[deal.pk]), {"kind": "maatwerk", "maatwerk-description": "Extra", "maatwerk-unit_price": "5"})
    client.post(reverse("sponsoring_deal_delete", args=[deal.pk]))
    assert deal.lines.count() == 2 and deal.lines.first().unit_price == Decimal("700")
    assert Deal.objects.filter(pk=deal.pk).exists()


def test_sending_moves_the_deal_to_invoiced(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "maak-en-verstuur"})
    deal.refresh_from_db()
    assert (deal.status, deal.invoice_status, deal.invoice_code) == ("gefactureerd", 2, "F2027-0001")
    assert fake_wefact.of("invoice", "sendbyemail")[0]["Identifier"] == "55"
    # Twee keer versturen gaat niet.
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "verstuur"})
    assert len(fake_wefact.of("invoice", "sendbyemail")) == 1
    assert AuditEvent.objects.filter(action="sponsoring.invoice_sent").count() == 1


def test_no_invoice_for_a_proposal_an_unlinked_sponsor_or_an_empty_deal(client, organiser, edition, gold, bakery, fake_wefact):
    proposal = make_deal(edition, bakery, gold)
    unlinked = make_deal(edition, Relation.objects.create(name="Los"), gold, status=Deal.Status.AGREED)
    empty = make_deal(edition, Relation.objects.create(name="Leeg", debtor_code="DB2"), status=Deal.Status.AGREED)
    reasons = ("Zet de deal eerst op Toegezegd", "staat nog niet in WeFact", "nog geen regels")
    for deal, reason in zip((proposal, unlinked, empty), reasons, strict=True):
        response = client.post(
            reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"}, follow=True
        )
        assert reason in response.content.decode()
    assert not fake_wefact.calls
    # De weigering is een melding, geen fout van de factuur: er blijft niets
    # bij de deal hangen en er is niets geclaimd.
    for deal in (proposal, unlinked, empty):
        deal.refresh_from_db()
        assert deal.invoice_error == "" and not deal.invoice_busy


def test_a_failed_invoice_is_shown_at_the_deal(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    fake_wefact.answers = [{"status": "error", "errors": ["Btw-code V21 bestaat niet"]}]
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"})
    deal.refresh_from_db()
    assert not deal.has_invoice and "V21" in deal.invoice_error
    assert "Btw-code V21 bestaat niet" in client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert not AuditEvent.objects.filter(action="sponsoring.invoice_created").exists()


def test_the_hourly_check_marks_a_paid_invoice(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    services.send_invoice(deal)
    fake_wefact.invoice = {**fake_wefact.invoice, "Status": "4", "AmountOutstanding": "0.00"}
    call_command("sponsoring_facturen")
    deal.refresh_from_db()
    assert (deal.status, deal.invoice_status, deal.invoice_outstanding) == ("betaald", 4, Decimal("0.00"))
    event = AuditEvent.objects.get(action="sponsoring.deal_status", details__to="betaald")
    assert event.actor is None and event.details == {"from": "gefactureerd", "to": "betaald", "by": "wefact"}
    # Een betaalde deal wordt niet meer nagevraagd.
    before = len(fake_wefact.calls)
    call_command("sponsoring_facturen")
    assert len(fake_wefact.calls) == before


def test_the_hourly_check_survives_one_broken_invoice(edition, gold, bakery, fake_wefact):
    first = agreed_deal(edition, bakery, gold)
    second = agreed_deal(edition, Relation.objects.create(name="Tweede", debtor_code="DB2"), gold)
    Deal.objects.filter(pk=first.pk).update(invoice_id="1", invoice_status=2, status="gefactureerd")
    Deal.objects.filter(pk=second.pk).update(invoice_id="2", invoice_status=2, status="gefactureerd")
    paid = {"status": "success", "invoice": {"Identifier": "2", "Status": "4", "AmountIncl": "847", "AmountOutstanding": "0"}}
    fake_wefact.answers = [{"status": "error", "errors": ["Factuur niet gevonden"]}, paid]
    call_command("sponsoring_facturen")
    states = set(Deal.objects.values_list("status", flat=True))
    assert states == {"gefactureerd", "betaald"}
    assert Deal.objects.filter(invoice_error__contains="niet gevonden").count() == 1


def test_wefact_never_moves_a_lost_deal_back(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    Deal.objects.filter(pk=deal.pk).update(invoice_id="55", invoice_status=2, status="afgevallen")
    deal.refresh_from_db()
    fake_wefact.invoice = {**fake_wefact.invoice, "Status": "4"}
    services.refresh_invoice(deal)
    deal.refresh_from_db()
    assert deal.status == "afgevallen" and deal.invoice_status == 4


# --- Automatisch bij een toezegging -----------------------------------------


@pytest.mark.parametrize("mode, added, sent, status", [
    ("handmatig", 0, 0, "toegezegd"),
    ("concept", 1, 0, "concept"),
    ("versturen", 1, 1, "gefactureerd"),
])
def test_agreeing_makes_the_invoice_as_configured(client, organiser, edition, gold, bakery, fake_wefact, mode, added, sent, status):
    Config.objects.update_or_create(pk=1, defaults={"invoice_mode": mode, "sending_enabled": True})
    deal = make_deal(edition, bakery, gold)
    client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "toegezegd"})
    deal.refresh_from_db()
    assert len(fake_wefact.of("invoice", "add")) == added
    assert len(fake_wefact.of("invoice", "sendbyemail")) == sent
    assert deal.status == status


def test_automatic_invoicing_only_fires_on_the_step_to_agreed(client, organiser, edition, gold, bakery, fake_wefact):
    Config.objects.update_or_create(pk=1, defaults={"invoice_mode": "versturen", "sending_enabled": True})
    deal = make_deal(edition, bakery, gold, status=Deal.Status.LOST)
    status = reverse("sponsoring_deal_status", args=[deal.pk])
    client.post(status, {"status": "betaald"})
    client.post(status, {"status": "toegezegd"})
    assert not fake_wefact.calls
    # En een mislukte automatische factuur houdt de toezegging niet tegen.
    other = make_deal(edition, Relation.objects.create(name="Los"), gold)
    response = client.post(reverse("sponsoring_deal_status", args=[other.pk]), {"status": "toegezegd"}, follow=True)
    other.refresh_from_db()
    assert other.status == "toegezegd" and "De factuur is niet gemaakt" in response.content.decode()


def test_the_screen_warns_before_an_invoice_goes_out(client, organiser, edition, gold, bakery, fake_wefact):
    Config.objects.update_or_create(pk=1, defaults={"invoice_mode": "versturen"})
    deal = make_deal(edition, bakery, gold)
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert "meteen gemaakt en naar de sponsor verstuurd" in html


# --- Uit de review van 6 december 2026 ---------------------------------------


def test_a_lost_answer_never_sends_the_invoice_twice(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    # WeFact verstuurt, maar het antwoord komt niet aan.
    sent = {**fake_wefact.invoice, "Status": "2", "InvoiceCode": "F2027-0001"}
    fake_wefact.answers = [{"status": "success", "invoice": fake_wefact.invoice}, wefact.WeFactUncertain("WeFact is nu niet bereikbaar.")]
    fake_wefact.invoice = sent
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "verstuur"})
    deal.refresh_from_db()
    assert deal.invoice_status == 0 and "niet zeker of de factuur is verstuurd" in deal.invoice_error
    # Meteen nog een tik: het eerste verzoek kan nog onderweg zijn, dus er gaat niets.
    assert deal.invoice_busy
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "verstuur"})
    assert len(fake_wefact.of("invoice", "sendbyemail")) == 1
    # Later: de tik vraagt eerst de stand op en verstuurt dus niet opnieuw.
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now() - timedelta(minutes=5))
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "verstuur"})
    deal.refresh_from_db()
    assert not deal.invoice_busy
    assert (deal.status, deal.invoice_status, deal.invoice_code) == ("gefactureerd", 2, "F2027-0001")
    assert len(fake_wefact.of("invoice", "sendbyemail")) == 1
    assert not AuditEvent.objects.filter(action="sponsoring.invoice_sent").exists()


def test_a_lost_answer_on_creating_warns_to_look_in_wefact(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    fake_wefact.answers = [b"<html>halverwege afgebroken"]
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "maak-en-verstuur"})
    deal.refresh_from_db()
    assert not deal.has_invoice and "kijk daar bij de concepten" in deal.invoice_error
    assert not fake_wefact.of("invoice", "sendbyemail")


@pytest.mark.parametrize("amount", ["763.00", None])
def test_a_different_total_in_wefact_is_never_sent_by_itself(client, organiser, edition, gold, bakery, fake_wefact, amount):
    # Een verkeerde btw-code: WeFact rekent 9% waar de app 21% rekent.
    Config.objects.update_or_create(pk=1, defaults={"invoice_mode": "versturen"})
    deal = make_deal(edition, bakery, gold)
    concept = {"Identifier": "55", "InvoiceCode": "[concept]0001", "Status": "0", "AmountIncl": amount}
    fake_wefact.answers = [{"status": "success", "invoice": concept}]
    response = client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "toegezegd"}, follow=True)
    deal.refresh_from_db()
    assert deal.status == "concept" and deal.invoice_is_concept
    assert "is niet dat van de deal" in deal.invoice_error and "€ 847,00" in response.content.decode()
    assert not fake_wefact.of("invoice", "sendbyemail")
    # Met de knop (na nakijken) kan het wel.
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "verstuur"})
    assert len(fake_wefact.of("invoice", "sendbyemail")) == 1


def test_the_same_guard_holds_for_the_button_that_makes_and_sends(client, organiser, edition, gold, bakery, fake_wefact):
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    concept = {"Identifier": "55", "InvoiceCode": "[concept]0001", "Status": "0", "AmountIncl": "700.00"}
    fake_wefact.answers = [{"status": "success", "invoice": concept}]
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "maak-en-verstuur"})
    deal.refresh_from_db()
    assert deal.invoice_is_concept and not fake_wefact.of("invoice", "sendbyemail")


def test_a_new_deal_never_invoices_by_itself(client, organiser, edition, gold, bakery, fake_wefact):
    # Het formulier voor een nieuwe deal vraagt geen bevestiging, dus daar
    # gaat nooit vanzelf een factuur de deur uit.
    Config.objects.update_or_create(pk=1, defaults={"invoice_mode": "versturen"})
    response = client.post(
        reverse("sponsoring_deals"), {"relation": bakery.name, "package": gold.pk, "status": "toegezegd"}, follow=True
    )
    deal = Deal.objects.get()
    assert deal.status == "toegezegd" and not fake_wefact.calls
    assert "nog geen factuur gemaakt" in response.content.decode()
    # Zonder pakket kan een deal niet meteen toegezegd zijn.
    other = Relation.objects.create(name="Leeg", debtor_code="DB2")
    client.post(reverse("sponsoring_deals"), {"relation": other.name, "status": "toegezegd"})
    assert Deal.objects.get(relation=other).status == "voorgesteld"


def test_no_invoice_goes_out_for_a_deal_that_fell_through(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "afgevallen"})
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert 'value="verstuur"' not in html
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "verstuur"})
    assert not fake_wefact.of("invoice", "sendbyemail")


def test_the_check_never_undoes_a_status_set_in_the_meantime(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    Deal.objects.filter(pk=deal.pk).update(invoice_id="55", invoice_status=2, status="gefactureerd")
    stale = Deal.objects.get(pk=deal.pk)
    # Terwijl de ronde loopt, zet iemand de deal op Afgevallen.
    Deal.objects.filter(pk=deal.pk).update(status="afgevallen")
    services.refresh_invoice(stale)
    deal.refresh_from_db()
    assert deal.status == "afgevallen"
    assert not AuditEvent.objects.filter(action="sponsoring.deal_status").exists()


def test_the_hourly_check_stops_after_a_row_of_failures(edition, gold, fake_wefact):
    for number in range(8):
        relation = Relation.objects.create(name=f"Sponsor {number}", debtor_code=f"DB{number}")
        deal = make_deal(edition, relation, gold, status=Deal.Status.INVOICED)
        Deal.objects.filter(pk=deal.pk).update(invoice_id=str(number + 1), invoice_status=2)
    fake_wefact.answers = [{"status": "error", "errors": ["Ongeldige sleutel"]}] * 8
    call_command("sponsoring_facturen")
    assert len(fake_wefact.calls) == 5
    # Een creditfactuur of vervallen factuur wordt niet meer nagevraagd.
    Deal.objects.update(invoice_status=9)
    call_command("sponsoring_facturen")
    assert len(fake_wefact.calls) == 5


def test_a_renamed_debtor_shows_its_new_name_on_the_ticket_list(edition, gold, bakery, fake_wefact):
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    services.sync_free_tickets(deal)
    fake_wefact.debtors = [{"Identifier": "7", "DebtorCode": "DB0007", "CompanyName": "Bakkerij Jansen & Zn"}]
    services.sync_relations()
    assert FreeTicket.objects.get().name == "Bakkerij Jansen & Zn"
    # Niets veranderd: er wordt niets opnieuw opgeslagen, wel de tijd van ophalen.
    before = Relation.objects.get(pk=bakery.pk).synced_at
    assert services.sync_relations()["updated"] == 1
    assert Relation.objects.get(pk=bakery.pk).synced_at > before


# --- Versturen staat standaard uit ------------------------------------------


def test_by_default_the_app_only_makes_concepts(client, organiser, edition, gold, bakery, fake_wefact):
    Config.objects.update_or_create(pk=1, defaults={"sending_enabled": False, "invoice_mode": "versturen"})
    deal = make_deal(edition, bakery, gold)
    # Ook als "versturen" nog ingesteld staat, komt er bij een toezegging alleen een concept.
    client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "toegezegd"})
    deal.refresh_from_db()
    assert deal.invoice_is_concept and deal.status == "concept"
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert 'value="verstuur"' not in html and "verstuur het daar" in html
    # En een nagemaakt verzoek verstuurt ook niets.
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "verstuur"})
    other = make_deal(edition, Relation.objects.create(name="Tweede", debtor_code="DB2"), gold, status=Deal.Status.AGREED)
    html = client.get(reverse("sponsoring_deal", args=[other.pk])).content.decode()
    assert "Concept maken" in html and "maak-en-verstuur" not in html
    client.post(reverse("sponsoring_deal_invoice", args=[other.pk]), {"action": "maak-en-verstuur"})
    other.refresh_from_db()
    assert not other.has_invoice and not fake_wefact.of("invoice", "sendbyemail")
    assert len(fake_wefact.of("invoice", "add")) == 1


def test_only_an_admin_changes_what_happens_with_invoices(client, organiser, db):
    assert Config.load().sending_enabled is False and Config.load().invoice_mode == "handmatig"
    page = client.get(reverse("sponsoring_settings"))
    assert page.status_code == 200 and "Alleen een beheerder past dit aan" in page.content.decode()
    response = client.post(reverse("sponsoring_settings"), {"invoice_mode": "versturen", "sending_enabled": "on"})
    assert response.status_code == 403
    assert Config.load().sending_enabled is False and Config.load().invoice_mode == "handmatig"


def test_an_admin_switches_sending_on_deliberately(client, admin, settings):
    settings.RATE_LIMIT_ENABLED = True
    url = reverse("sponsoring_settings")
    # Vanzelf versturen zonder de schakelaar wordt geweigerd.
    response = client.post(url, {"invoice_mode": "versturen"})
    assert "alleen als versturen vanuit de app aan staat" in response.content.decode()
    assert Config.load().invoice_mode == "handmatig"
    # Een open sessie is niet genoeg: aanzetten vraagt het eigen wachtwoord.
    for password in ("", "niet-mijn-wachtwoord"):
        response = client.post(url, {"invoice_mode": "concept", "sending_enabled": "on", "password": password})
        assert "Vul je eigen wachtwoord in" in response.content.decode()
        assert Config.load().sending_enabled is False
    assert AuditEvent.objects.filter(action="sponsoring.sending_refused").count() == 2
    client.post(url, {"invoice_mode": "concept", "sending_enabled": "on", "password": PASSWORD})
    Config.objects.update(sending_enabled=False)
    # Raden gaat niet eindeloos: na te veel pogingen helpt ook het goede wachtwoord even niet.
    for _ in range(settings.RATE_LIMIT_LOGIN_ACCOUNT):
        client.post(url, {"invoice_mode": "concept", "sending_enabled": "on", "password": "fout"})
    response = client.post(url, {"invoice_mode": "concept", "sending_enabled": "on", "password": PASSWORD})
    assert "Te vaak geprobeerd" in response.content.decode() and Config.load().sending_enabled is False
    Config.objects.update(sending_enabled=True, invoice_mode="concept")
    config = Config.load()
    assert (config.invoice_mode, config.sending_enabled) == ("concept", True)
    event = AuditEvent.objects.get(action="sponsoring.settings_updated")
    assert event.details == {"invoice_mode": "concept", "sending_enabled": True}
    # Het wachtwoord staat nergens in het auditlog en komt niet terug op de pagina.
    assert PASSWORD not in str(list(AuditEvent.objects.values_list("details", flat=True)))
    assert PASSWORD not in client.get(url).content.decode()
    # Daarna de stand wijzigen of uitzetten kan zonder.
    client.post(url, {"invoice_mode": "handmatig", "sending_enabled": "on"})
    assert Config.load().invoice_mode == "handmatig"
    client.post(url, {"invoice_mode": "handmatig"})
    assert Config.load().sending_enabled is False


def test_the_key_only_ever_goes_to_wefact_itself(settings, monkeypatch):
    settings.WEFACT_API_KEY = KEY
    monkeypatch.setattr(wefact, "_post", _real_post)

    def never(request, timeout):
        raise AssertionError("Er ging een verzoek naar een ander adres.")

    monkeypatch.setattr(wefact, "_open", never)
    for url in ("https://api.mijnwefact.nl.example.org/v2/", "https://example.org/v2/", "https://wefact.nl.evil.example/"):
        settings.WEFACT_API_URL = url
        with pytest.raises(wefact.WeFactError) as caught:
            wefact.call("debtor", "list")
        assert "klopt niet" in str(caught.value)


def test_wefact_redirects_are_not_followed():
    """Een doorverwijzing volgen zou het antwoord van een ander adres voor dat
    van WeFact aanzien; de controle op het adres geldt alleen het eerste."""
    handlers = [type(handler) for handler in wefact._opener.handlers]
    assert wefact._NoRedirect in handlers
    assert wefact._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://example.org/") is None


# --- WeFact buiten de centrale vergrendeling, met een claim per deal ---------


def test_wefact_is_called_without_any_lock_held(client, organiser, edition, gold, bakery, fake_wefact, monkeypatch):
    """Een trage boekhouding mag het klokken niet ophouden: tijdens het verzoek
    staat er geen transactie open (in een test alleen die van de test zelf)."""
    depths = []
    answer = wefact._post

    def watched(body):
        depths.append(list(connection.savepoint_ids))
        return answer(body)

    monkeypatch.setattr(wefact, "_post", watched)
    Config.objects.update_or_create(pk=1, defaults={"invoice_mode": "versturen", "sending_enabled": True})
    fake_wefact.debtors = [{"Identifier": "7", "DebtorCode": "DB0007", "CompanyName": "Bakkerij Jansen"}]
    deal = make_deal(edition, bakery, gold)
    client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "toegezegd"})
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "ververs"})
    client.post(reverse("sponsoring_relations_sync"))
    other = agreed_deal(edition, Relation.objects.create(name="Tweede", debtor_code="DB2"), gold)
    client.post(reverse("sponsoring_deal_invoice", args=[other.pk]), {"action": "maak-en-verstuur"})
    Deal.objects.filter(pk=other.pk).update(invoice_status=0)
    client.post(reverse("sponsoring_deal_invoice", args=[other.pk]), {"action": "loskoppelen"})
    kinds = {(c["controller"], c["action"]) for c in fake_wefact.calls}
    assert kinds == {("invoice", "add"), ("invoice", "show"), ("invoice", "sendbyemail"), ("debtor", "list")}
    assert depths and all(depth == [] for depth in depths), depths


def test_every_unlocked_view_exists():
    from django.urls import get_resolver

    from uren.locking import UNLOCKED_VIEWS

    names = {key for key in get_resolver().reverse_dict if isinstance(key, str)}
    from bezoekers import urls_public

    names |= {pattern.name for pattern in urls_public.urlpatterns}
    # Herstellen per e-mail staat alleen in de routes als er mail is ingesteld.
    names |= {"password_reset", "password_reset_confirm"}
    assert UNLOCKED_VIEWS <= names, sorted(UNLOCKED_VIEWS - names)


def test_while_a_request_is_on_its_way_a_second_one_is_refused(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now())
    response = client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "concept"}, follow=True)
    assert "Er wordt al aan de factuur van deze deal gewerkt" in response.content.decode()
    assert not fake_wefact.calls
    deal.refresh_from_db()
    assert not deal.has_invoice and deal.invoice_error == ""


def test_an_unknown_outcome_blocks_a_second_invoice_until_someone_looked(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    url = reverse("sponsoring_deal_invoice", args=[deal.pk])
    fake_wefact.answers = [wefact.WeFactUncertain("WeFact is nu niet bereikbaar.")]
    client.post(url, {"action": "concept"})
    deal.refresh_from_db()
    assert deal.invoice_unknown and f" · {deal.pk}" in deal.invoice_error
    # Ook veel later maakt de app geen tweede, met geen van de knoppen of de automaat.
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now() - timedelta(days=3))
    Config.objects.update_or_create(pk=1, defaults={"invoice_mode": "versturen", "sending_enabled": True})
    for action in ("concept", "maak-en-verstuur", "verstuur", "ververs"):
        client.post(url, {"action": action})
    Deal.objects.filter(pk=deal.pk).update(status="voorgesteld")
    client.post(reverse("sponsoring_deal_status", args=[deal.pk]), {"status": "toegezegd"})
    assert len(fake_wefact.of("invoice", "add")) == 1 and len(fake_wefact.calls) == 1
    # De regels liggen vast en de deal kan niet weg.
    line = deal.lines.first()
    client.post(reverse("sponsoring_line_delete", args=[line.pk]))
    client.post(reverse("sponsoring_line_add", args=[deal.pk]), {"kind": "maatwerk", "maatwerk-description": "Extra", "maatwerk-unit_price": "5"})
    client.post(reverse("sponsoring_deal_delete", args=[deal.pk]))
    assert Deal.objects.get(pk=deal.pk).lines.count() == 2
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert "niet zeker of WeFact hem heeft gemaakt" in html and "Concept maken" not in html
    assert 'value="loskoppelen"' in html and "sponsoring_line" not in html
    # Na nakijken in WeFact maakt iemand het weer mogelijk; dat staat in de activiteit.
    response = client.post(url, {"action": "loskoppelen"}, follow=True)
    assert "Je kunt weer een factuur maken" in response.content.decode()
    deal.refresh_from_db()
    assert not deal.invoice_busy and deal.invoice_error == ""
    event = AuditEvent.objects.get(action="sponsoring.invoice_detached")
    assert event.actor == organiser and event.details == {"invoice": "", "in_wefact": False}
    client.post(url, {"action": "concept"})
    deal.refresh_from_db()
    assert deal.invoice_id == "55" and len(fake_wefact.of("invoice", "add")) == 2


def test_a_plain_no_from_wefact_can_simply_be_tried_again(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    url = reverse("sponsoring_deal_invoice", args=[deal.pk])
    fake_wefact.answers = [{"status": "error", "errors": ["Btw-code V21 bestaat niet"]}]
    client.post(url, {"action": "concept"})
    deal.refresh_from_db()
    assert not deal.invoice_busy and "V21" in deal.invoice_error
    client.post(url, {"action": "concept"})
    deal.refresh_from_db()
    assert deal.invoice_id == "55" and deal.invoice_error == ""


def test_an_invoice_that_could_not_be_stored_is_never_made_twice(client, organiser, edition, gold, bakery, fake_wefact, monkeypatch):
    deal = agreed_deal(edition, bakery, gold)
    url = reverse("sponsoring_deal_invoice", args=[deal.pk])
    store = services._store_invoice

    def broken(*args, **kwargs):
        raise RuntimeError("database weg")

    monkeypatch.setattr(services, "_store_invoice", broken)
    response = client.post(url, {"action": "concept"}, follow=True)
    assert "is in WeFact gemaakt, maar vastleggen in de app lukte niet" in response.content.decode()
    monkeypatch.setattr(services, "_store_invoice", store)
    deal.refresh_from_db()
    assert deal.invoice_unknown and "[concept]0001" in deal.invoice_error
    client.post(url, {"action": "concept"})
    assert len(fake_wefact.of("invoice", "add")) == 1
    assert not AuditEvent.objects.filter(action="sponsoring.invoice_created").exists()


def test_success_without_an_invoice_counts_as_unknown(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    fake_wefact.answers = [{"status": "success"}]
    with pytest.raises(wefact.WeFactUncertain):
        services.create_invoice(deal)
    assert Deal.objects.get(pk=deal.pk).invoice_unknown


@pytest.mark.parametrize("answer, detached, text", [
    ({"status": "error", "errors": ["Factuur niet gevonden"]}, True, "Je kunt weer een factuur maken"),
    (wefact.WeFactDenied("WeFact weigert de toegang."), False, "niet na te gaan"),
    (None, True, "Het concept staat nog in WeFact"),
    ({"status": "success", "invoice": {"Identifier": "55", "InvoiceCode": "F2027-0001", "Status": "2", "AmountIncl": "1065.00"}},
     False, "intussen verstuurd"),
    (wefact.WeFactUncertain("WeFact is nu niet bereikbaar."), False, "niet na te gaan"),
])
def test_a_concept_is_detached_only_when_that_is_safe(client, organiser, edition, gold, bakery, fake_wefact, answer, detached, text):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    if answer is not None:
        fake_wefact.answers = [answer]
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert 'value="loskoppelen"' in html
    response = client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "loskoppelen"}, follow=True)
    assert text in response.content.decode()
    deal.refresh_from_db()
    assert deal.has_invoice is not detached
    assert AuditEvent.objects.filter(action="sponsoring.invoice_detached").exists() is detached
    if not detached and answer.__class__ is dict:
        # Hij bleek verstuurd: de stand is bijgewerkt en de deal schuift mee.
        assert (deal.status, deal.invoice_status) == ("gefactureerd", 2)


def test_a_sent_invoice_is_never_detached(client, organiser, edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    services.send_invoice(deal)
    before = len(fake_wefact.calls)
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert 'value="loskoppelen"' not in html
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "loskoppelen"})
    deal.refresh_from_db()
    assert deal.invoice_id == "55" and len(fake_wefact.calls) == before
    # Zonder koppeling is niets na te gaan, dus ook een concept blijft dan vast.
    Deal.objects.filter(pk=deal.pk).update(invoice_status=0)


def test_without_the_link_a_concept_stays_attached(client, organiser, edition, gold, bakery, fake_wefact, settings):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    settings.WEFACT_API_KEY = ""
    client.post(reverse("sponsoring_deal_invoice", args=[deal.pk]), {"action": "loskoppelen"})
    assert Deal.objects.get(pk=deal.pk).invoice_id == "55"


def test_a_failed_check_moves_the_deal_to_the_back_of_the_round(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    Deal.objects.filter(pk=deal.pk).update(invoice_id="1", invoice_status=2, status="gefactureerd")
    fake_wefact.answers = [{"status": "error", "errors": ["Factuur niet gevonden"]}]
    call_command("sponsoring_facturen")
    deal.refresh_from_db()
    assert deal.invoice_checked_at is not None and "niet gevonden" in deal.invoice_error
    # Wie nog nooit is nagekeken, gaat voor.
    other = agreed_deal(edition, Relation.objects.create(name="Tweede", debtor_code="DB2"), gold)
    Deal.objects.filter(pk=other.pk).update(invoice_id="2", invoice_status=2, status="gefactureerd")
    assert [d.pk for d in services.open_invoice_deals()] == [other.pk, deal.pk]


def test_fetching_the_state_settles_an_old_claim_but_not_a_fresh_one(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now())
    services.refresh_invoice(Deal.objects.get(pk=deal.pk))
    assert Deal.objects.get(pk=deal.pk).invoice_busy
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now() - timedelta(minutes=5))
    services.refresh_invoice(Deal.objects.get(pk=deal.pk))
    assert not Deal.objects.get(pk=deal.pk).invoice_busy


def test_a_concept_with_a_different_total_keeps_its_warning(client, organiser, edition, gold, bakery, fake_wefact):
    # Handmatig een concept: klopt het bedrag in WeFact niet, dan staat dat
    # bij de deal en blijft het staan, ook na Stand ophalen.
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    concept = {"Identifier": "55", "InvoiceCode": "[concept]0001", "Status": "0", "AmountIncl": "763.00"}
    fake_wefact.answers = [{"status": "success", "invoice": concept}]
    fake_wefact.invoice = concept
    url = reverse("sponsoring_deal_invoice", args=[deal.pk])
    client.post(url, {"action": "concept"})
    client.post(url, {"action": "ververs"})
    deal.refresh_from_db()
    assert "is niet dat van de deal" in deal.invoice_error
    # Zodra het bedrag klopt, is de waarschuwing weg.
    fake_wefact.invoice = {**concept, "AmountIncl": "847.00"}
    client.post(url, {"action": "ververs"})
    deal.refresh_from_db()
    assert deal.invoice_error == ""


def test_an_amount_that_does_not_fit_is_left_empty(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    fake_wefact.answers = [{"status": "success", "invoice": {
        "Identifier": "55", "InvoiceCode": "[concept]0001", "Status": "0",
        "AmountIncl": "123456789012.00", "AmountOutstanding": "NaN"}}]
    services.create_invoice(deal)
    deal.refresh_from_db()
    assert deal.invoice_id == "55" and deal.invoice_amount is None and deal.invoice_outstanding is None


# --- Gevonden bij het nalezen van de documentatie van WeFact (december 2026) -----


def test_a_refused_check_is_no_proof_that_the_concept_is_gone(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    # Ophalen mislukt gewoon, maar ook zoeken komt er niet door.
    fake_wefact.answers = [{"status": "error", "errors": ["Onbekend"]}, wefact.WeFactDenied("Geweigerd.")]
    with pytest.raises(services.Refusal, match="niet na te gaan"):
        services.detach_invoice(deal)
    # Zoeken lukt en de factuur staat er gewoon.
    fake_wefact.invoices = [{"Identifier": 55, "InvoiceCode": "[concept]0001"}]
    fake_wefact.answers = [{"status": "error", "errors": ["Onbekend"]}]
    with pytest.raises(services.Refusal, match="staat nog in WeFact"):
        services.detach_invoice(deal)
    assert Deal.objects.get(pk=deal.pk).has_invoice


def test_a_lost_invoice_is_found_again_by_its_reference(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now() - timedelta(hours=1))
    fake_wefact.invoices = [{"Identifier": 55, "InvoiceCode": "[concept]0001"}]
    fake_wefact.invoice = {**fake_wefact.invoice, "ReferenceNumber": services.invoice_reference(deal), "AmountIncl": "1065.00"}
    assert "hangt nu aan deze deal" in services.detach_invoice(deal)
    deal.refresh_from_db()
    assert deal.invoice_id == "55" and not deal.invoice_busy and deal.status == Deal.Status.CONCEPT
    assert AuditEvent.objects.get(action="sponsoring.invoice_created").details["found_again"]


def test_an_old_concept_with_the_same_reference_is_not_adopted(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now() - timedelta(hours=1))
    fake_wefact.invoices = [{"Identifier": 55, "InvoiceCode": "[concept]0001"}]
    fake_wefact.invoice = {
        **fake_wefact.invoice, "ReferenceNumber": services.invoice_reference(deal), "AmountIncl": "12.00",
    }
    with pytest.raises(services.Refusal, match="niet zeker dat"):
        services.detach_invoice(deal)
    deal.refresh_from_db()
    assert deal.invoice_unknown


def test_an_outage_does_not_free_a_deal_with_an_unknown_invoice(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now() - timedelta(hours=1))
    fake_wefact.answers = [wefact.WeFactUncertain("WeFact is nu niet bereikbaar.")]
    with pytest.raises(services.Refusal, match="niet na te gaan"):
        services.detach_invoice(deal)
    deal.refresh_from_db()
    assert deal.invoice_unknown


def test_detaching_loses_from_someone_who_sends_at_the_same_moment(edition, gold, bakery, fake_wefact, monkeypatch):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    show = wefact.show_invoice

    def slow(invoice_id):
        state = show(invoice_id)
        # Terwijl WeFact "concept" antwoordt, verstuurt een ander hem.
        Deal.objects.filter(pk=deal.pk).update(invoice_status=2, status=Deal.Status.INVOICED)
        return state

    monkeypatch.setattr(wefact, "show_invoice", slow)
    with pytest.raises(services.Refusal):
        services.detach_invoice(deal)
    deal.refresh_from_db()
    assert deal.has_invoice and deal.status == Deal.Status.INVOICED


def test_a_paid_deal_is_not_detached_after_a_credit(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    Deal.objects.filter(pk=deal.pk).update(invoice_status=8, status=Deal.Status.PAID)
    with pytest.raises(services.Refusal, match="staat op Betaald"):
        services.detach_invoice(deal)


def test_an_invoice_of_another_deal_is_never_adopted(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    Deal.objects.filter(pk=deal.pk).update(invoice_busy_since=timezone.now() - timedelta(hours=1))
    fake_wefact.invoices = [{"Identifier": 55, "InvoiceCode": "[concept]0001"}]
    fake_wefact.invoice = {**fake_wefact.invoice, "ReferenceNumber": services.invoice_reference(deal) + "1"}
    assert "Je kunt weer een factuur maken" in services.detach_invoice(deal)
    assert not Deal.objects.get(pk=deal.pk).has_invoice


@pytest.mark.parametrize("status", [8, 9])
def test_a_credited_invoice_can_be_replaced(client, organiser, edition, gold, bakery, fake_wefact, status):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    services.send_invoice(deal)
    fake_wefact.invoice = {**fake_wefact.invoice, "Status": status}
    services.refresh_invoice(Deal.objects.get(pk=deal.pk))
    html = client.get(reverse("sponsoring_deal", args=[deal.pk])).content.decode()
    assert "in WeFact gecrediteerd" in html and 'value="loskoppelen"' in html
    assert "gecrediteerde factuur is losgekoppeld" in services.detach_invoice(deal)
    deal.refresh_from_db()
    assert deal.status == Deal.Status.AGREED and not deal.has_invoice


def test_the_app_never_makes_up_that_an_invoice_was_sent(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    concept = {"status": "success", "invoice": dict(fake_wefact.invoice)}
    fake_wefact.answers = [concept, concept, concept]  # kijken, versturen, nog eens kijken
    with pytest.raises(wefact.WeFactUncertain, match="niet dat de factuur is verstuurd"):
        services.send_invoice(deal)
    deal.refresh_from_db()
    assert deal.status == Deal.Status.CONCEPT and deal.invoice_busy


def test_a_changed_concept_is_shown_before_it_is_sent(edition, gold, bakery, fake_wefact):
    deal = agreed_deal(edition, bakery, gold)
    services.create_invoice(deal)
    fake_wefact.invoice = {**fake_wefact.invoice, "AmountIncl": "12.00"}
    with pytest.raises(services.Refusal, match="in WeFact aangepast"):
        services.send_invoice(deal)
    deal.refresh_from_db()
    assert deal.invoice_amount == Decimal("12.00") and not deal.invoice_busy and deal.invoice_error
    assert not fake_wefact.of("invoice", "sendbyemail")
    services.send_invoice(deal)
    assert len(fake_wefact.of("invoice", "sendbyemail")) == 1


def test_the_round_stops_at_once_when_wefact_refuses(edition, gold, bakery, fake_wefact):
    for number in range(3):
        relation = Relation.objects.create(name=f"Sponsor {number}", debtor_code=f"DB{number}")
        deal = agreed_deal(edition, relation, gold)
        Deal.objects.filter(pk=deal.pk).update(invoice_id=str(number), invoice_status=2, status="gefactureerd")
    blocked = {"controller": "invalid", "status": "error", "errors": ["IP 1.2.3.4 currently in firewall"]}
    fake_wefact.answers = [blocked, blocked, blocked]
    call_command("sponsoring_facturen")
    assert len(fake_wefact.calls) == 1


def test_the_invoice_does_not_depend_on_account_settings(edition, gold, bakery, fake_wefact):
    services.create_invoice(agreed_deal(edition, bakery, gold))
    sent = fake_wefact.of("invoice", "add")[0]
    assert sent["VatCalcMethod"] == "excl"
    # De handleiding noemt "0" of "1", maar WeFact weigert dan de hele factuur
    # (gezien op 17 december 2026). Een korting valt op aan het bedrag.
    assert "IgnoreDiscount" not in sent
