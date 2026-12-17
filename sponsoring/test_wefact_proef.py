"""De proef tegen WeFact (scripts/wefact_proef.py), hier tegen een nagebouwde
WeFact die antwoordt zoals developer.wefact.com het beschrijft."""

import importlib.util
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from sponsoring import services, wefact
from sponsoring.models import Relation

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "wefact_proef.py"
spec = importlib.util.spec_from_file_location("wefact_proef", SCRIPT)
proef = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proef)

pytestmark = pytest.mark.django_db
MAIL = "proef@example.org"


class Administration:
    """Een administratie in het geheugen."""

    def __init__(self):
        self.debtors, self.invoices, self.calls, self.serial = [], {}, [], 0

    def __call__(self, body):
        params = dict(parse_qsl(body.decode(), keep_blank_values=True))
        self.calls.append((params["controller"], params["action"]))
        try:
            answer = getattr(self, f"{params['controller']}_{params['action']}")(params)
        except LookupError as error:
            return json.dumps({"status": "error", "errors": [str(error)]}).encode()
        return json.dumps({"status": "success", **answer}).encode()

    def settings_list(self, params):
        return {"settings": {"Tax": {"Codes": {"Sale": {
            "V21": {"Rate": "0.210000"}, "V9": {"Rate": "0.090000"},
        }}}}}

    def debtor_list(self, params):
        rows = [r for r in self.debtors if params.get("searchfor", "").lower() in r["CompanyName"].lower()]
        return {"debtors": rows[int(params.get("offset", 0)):]}

    def debtor_add(self, params):
        row = {"Identifier": len(self.debtors) + 1, "DebtorCode": f"DB{10000 + len(self.debtors)}", **{
            key: params.get(key, "") for key in ("CompanyName", "Initials", "SurName", "EmailAddress", "Sex")
        }}
        self.debtors.append(row)
        return {"debtor": row}

    def invoice_add(self, params):
        debtor = next((r for r in self.debtors if r["DebtorCode"] == params["DebtorCode"]), None)
        if debtor is None:
            raise LookupError("Klant niet gevonden")
        lines, per_rate, index = [], {}, 0
        while f"InvoiceLines[{index}][PriceExcl]" in params:
            line = {k: params[f"InvoiceLines[{index}][{k}]"] for k in ("Number", "Description", "PriceExcl", "TaxCode")}
            rate = {"V21": Decimal("0.21"), "V9": Decimal("0.09")}.get(line["TaxCode"])
            if rate is None:
                raise LookupError("Ongeldige btw-code")
            per_rate[rate] = per_rate.get(rate, 0) + Decimal(line["PriceExcl"]) * int(line["Number"])
            lines.append(line)
            index += 1
        total = sum(
            (excl + (excl * rate).quantize(Decimal("0.01"), ROUND_HALF_UP) for rate, excl in per_rate.items()),
            Decimal("0"),
        )
        self.serial += 1
        self.invoices[str(self.serial)] = {
            **debtor, "Identifier": self.serial, "InvoiceCode": f"[concept]{self.serial:04d}", "Status": 0,
            "AmountIncl": f"{total:.2f}", "AmountOutstanding": f"{total:.2f}", "VatCalcMethod": "excl",
            "ReferenceNumber": params.get("ReferenceNumber", ""), "InvoiceLines": lines,
        }
        return {"invoice": self.invoices[str(self.serial)]}

    def _find(self, params):
        if params["Identifier"] not in self.invoices:
            raise LookupError("Factuur niet gevonden")
        return self.invoices[params["Identifier"]]

    def invoice_show(self, params):
        return {"invoice": self._find(params)}

    def invoice_list(self, params):
        fields = params.get("searchat", "InvoiceCode|CompanyName|SurName").split("|")
        if not set(fields) <= {"InvoiceCode", "CompanyName", "SurName"}:
            raise LookupError("Onbekend zoekveld")
        shown = ("Identifier", "InvoiceCode", "DebtorCode", "CompanyName", "AmountIncl", "Status")
        return {"invoices": [
            {key: r[key] for key in shown} for r in self.invoices.values()
            if any(params.get("searchfor", "").lower() in str(r[field]).lower() for field in fields)
        ]}

    def invoice_delete(self, params):
        if self._find(params)["Status"] != 0:
            raise LookupError("Geen concept")
        del self.invoices[params["Identifier"]]
        return {}

    def invoice_sendbyemail(self, params):
        self._find(params).update(Status=2, InvoiceCode=f"F2026-{int(params['Identifier']):04d}")
        return {"invoice": self._find(params)}

    def invoice_markaspaid(self, params):
        self._find(params).update(Status=4, AmountOutstanding="0.00")
        return {}

    def invoice_credit(self, params):
        # WeFact maakt een creditfactuur en geeft die terug; het origineel vervalt.
        original = self._find(params)
        original.update(Status=9, AmountOutstanding="0.00")
        self.serial += 1
        credit = {**original, "Identifier": self.serial, "InvoiceCode": f"F2026-{self.serial:04d}", "Status": 8}
        self.invoices[str(self.serial)] = credit
        return {"invoice": credit}


@pytest.fixture
def administration(settings, monkeypatch):
    settings.WEFACT_API_KEY = "geheime-testsleutel"
    fake = Administration()
    monkeypatch.setattr(wefact, "_post", fake)
    monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)
    from django.db import connection

    monkeypatch.setitem(connection.settings_dict, "NAME", "kozproef")
    return fake


def test_the_whole_run_is_green_and_leaves_no_concepts(administration):
    lines = []
    report = proef.run(MAIL, lines.append)
    assert report.bad == 0, "\n".join(lines)
    assert report.good > 30
    assert all(invoice["Status"] != 0 for invoice in administration.invoices.values())
    assert "geheime-testsleutel" not in "\n".join(lines)
    assert {row["EmailAddress"] for row in administration.debtors} == {MAIL}


def test_it_refuses_a_real_administration_before_making_anything(administration):
    administration.debtors = [{"Identifier": 1, "DebtorCode": "DB1", "CompanyName": "Echte Klant BV"}]
    with pytest.raises(proef.Stop, match="echte boekhouding"):
        proef.run(MAIL, lambda text: None)
    assert set(administration.calls) == {("debtor", "list"), ("invoice", "list")} and not Relation.objects.exists()


def test_it_refuses_a_real_database_and_a_missing_address(administration, monkeypatch):
    with pytest.raises(proef.Stop, match="WEFACT_PROEF_EMAIL"):
        proef.run("", lambda text: None)
    from django.db import connection

    monkeypatch.setitem(connection.settings_dict, "NAME", "railway")
    with pytest.raises(proef.Stop, match="geen proefdatabase"):
        proef.run(MAIL, lambda text: None)
    assert not administration.calls


def test_the_run_turns_red_when_a_safety_net_does_not_work(administration, monkeypatch):
    # Zoeken vindt niets: dan zou de app een factuur ten onrechte weg noemen.
    monkeypatch.setattr(administration, "invoice_list", lambda params: {"invoices": []}, raising=False)
    lines = []
    assert proef.run(MAIL, lines.append).bad
    assert any("FOUT" in line and "zoeken op" in line for line in lines)


def test_concepts_are_cleaned_up_when_something_breaks(administration, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("stuk")

    monkeypatch.setattr(services, "sync_relations", broken)
    with pytest.raises(RuntimeError):
        proef.run(MAIL, lambda text: None)
    assert administration.invoices == {}
