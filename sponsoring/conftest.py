"""Gedeelde bouwstenen voor de tests van sponsoring en vrijkaarten."""

import json
from datetime import date
from decimal import Decimal

import pytest

from festival.conftest import _no_real_ai, _no_real_transcription, admin, edition, organiser  # noqa: F401
from festival.models import EventDay
from sponsoring import wefact
from sponsoring.models import Deal, DealLine, Package, Relation


@pytest.fixture
def days(edition):  # noqa: F811
    """Een vrijdag en een zaterdag als showdag."""
    EventDay.objects.filter(edition=edition).delete()
    friday = EventDay.objects.create(edition=edition, name="Vrijdag", date=date(2027, 5, 7), kind="show")
    saturday = EventDay.objects.create(edition=edition, name="Zaterdag", date=date(2027, 5, 8), kind="show")
    return friday, saturday


@pytest.fixture
def gold(edition):  # noqa: F811
    return Package.objects.create(
        edition=edition, number=3, name="Goud", group="Pakket", price=Decimal("700"), free_tickets=5
    )


@pytest.fixture
def stage(edition):  # noqa: F811
    """Een pakket waar er maar één van is."""
    return Package.objects.create(
        edition=edition, number=20, name="Stage", group="Hoofdsponsor", price=Decimal("5000"),
        free_tickets=10, available=1,
    )


@pytest.fixture
def bakery(db):
    return Relation.objects.create(
        name="Bakkerij Jansen", contact_person="Jan Jansen", email="jan@example.org", debtor_code="DB0007"
    )


def make_deal(edition, relation, *packages, status=Deal.Status.PROPOSED):  # noqa: F811
    deal = Deal.objects.create(edition=edition, relation=relation, status=status)
    for package in packages:
        DealLine.objects.create(
            deal=deal,
            kind=DealLine.Kind.PACKAGE,
            package=package,
            description=f"Sponsorpakket {package.name}",
            unit_price=package.price,
            free_tickets=package.free_tickets,
        )
    return deal


class FakeWeFact:
    """Staat in voor WeFact: onthoudt elk verzoek en antwoordt uit een rij
    klaargezette antwoorden (of met een vaste standaard per actie)."""

    def __init__(self):
        self.calls = []
        self.answers = []
        self.debtors = []
        self.invoices = []  # wat ``invoice list`` teruggeeft
        self.invoice = {"Identifier": "55", "InvoiceCode": "[concept]0001", "Status": "0",
                        "AmountIncl": "847.00", "AmountOutstanding": "847.00"}

    def __call__(self, body):
        from urllib.parse import parse_qsl

        params = dict(parse_qsl(body.decode()))
        self.calls.append(params)
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        key = (params["controller"], params["action"])
        if key == ("debtor", "list"):
            offset = int(params.get("offset", 0))
            rows = self.debtors
            if "searchfor" in params:
                needle = params["searchfor"].lower()
                rows = [row for row in rows if needle in str(row.get("CompanyName", "")).lower()]
            return json.dumps({"status": "success", "debtors": rows[offset:offset + 500]}).encode()
        if key == ("debtor", "add"):
            debtor = {"Identifier": str(900 + len(self.debtors)), "DebtorCode": f"DB9{len(self.debtors):03d}",
                      "CompanyName": params.get("CompanyName", "")}
            self.debtors.append(debtor)
            return json.dumps({"status": "success", "debtor": debtor}).encode()
        if key == ("invoice", "list"):
            return json.dumps({"status": "success", "invoices": self.invoices}).encode()
        if key == ("invoice", "add"):
            # Net als WeFact: het totaal volgt uit de regels en hun btw-code.
            rates = {"V21": Decimal("1.21"), "V9": Decimal("1.09")}
            total, index = Decimal("0"), 0
            while f"InvoiceLines[{index}][PriceExcl]" in params:
                line = f"InvoiceLines[{index}]"
                rate = rates.get(params[f"{line}[TaxCode]"], Decimal("1"))
                total += Decimal(params[f"{line}[PriceExcl]"]) * int(params[f"{line}[Number]"]) * rate
                index += 1
            amount = f"{total:.2f}"
            self.invoice = {**self.invoice, "AmountIncl": amount, "AmountOutstanding": amount}
        if key == ("invoice", "sendbyemail"):
            self.invoice = {**self.invoice, "Status": "2", "InvoiceCode": "F2027-0001"}
        return json.dumps({"status": "success", "invoice": self.invoice}).encode()

    def of(self, controller, action):
        return [c for c in self.calls if (c["controller"], c["action"]) == (controller, action)]


@pytest.fixture
def fake_wefact(settings, monkeypatch):
    """WeFact gekoppeld, maar elk verzoek gaat naar ``FakeWeFact``. Versturen
    vanuit de app staat hier aan; standaard is dat uit (zie de tests)."""
    from sponsoring.models import Config

    Config.objects.update_or_create(pk=1, defaults={"sending_enabled": True})
    settings.WEFACT_API_KEY = "geheime-testsleutel"
    fake = FakeWeFact()
    monkeypatch.setattr(wefact, "_post", fake)
    return fake


@pytest.fixture(autouse=True)
def _no_real_wefact(monkeypatch, settings):
    """Geen test praat ooit met het echte WeFact."""
    settings.WEFACT_API_KEY = ""

    def refuse(body):
        raise AssertionError("Een test probeerde WeFact te bereiken.")

    def no_network(request, timeout):
        raise AssertionError("Een test probeerde WeFact over het netwerk te bereiken.")

    monkeypatch.setattr(wefact, "_post", refuse)
    # Ook als een test het echte _post terugzet: het netwerk blijft dicht.
    monkeypatch.setattr(wefact, "_open", no_network)


@pytest.fixture
def no_types(db):
    """De migratie zet de ticketsoorten van de website klaar; een test begint
    met een lege lijst."""
    from sponsoring.models import TicketType

    TicketType.objects.all().delete()


@pytest.fixture
def kinds(edition, days, no_types):  # noqa: F811
    """De ticketsoorten van de vrijdag en de zaterdag."""
    from sponsoring.models import TicketType

    return (
        TicketType.objects.create(edition=edition, name="KOZ Tribute", price=Decimal("31"), position=1),
        TicketType.objects.create(edition=edition, name="KOZ Festival", price=Decimal("32"), position=2),
    )


@pytest.fixture(autouse=True)
def _fresh_duplicate_count():
    """Het aantal dubbele relaties wordt even onthouden; elke test begint leeg."""
    from sponsoring import duplicates

    duplicates.forget_count()
    yield
    duplicates.forget_count()


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    """De uurlijkse controle wacht tussen twee facturen; een test niet."""
    from sponsoring.management.commands import sponsoring_facturen

    monkeypatch.setattr(sponsoring_facturen, "PAUSE", 0)
