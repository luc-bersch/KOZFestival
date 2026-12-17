"""Proef met de echte WeFact-koppeling, in een ontwikkeladministratie.

Nooit in de gewone boekhouding: een klant kan via de koppeling niet weg en een
verstuurde factuur nooit meer. WeFact geeft gratis een ontwikkeladministratie;
zie docs/SPONSORING.md, "Proefdraaien".

De proef loopt de echte code na (``sponsoring/services.py``): klant aanmaken,
concept, bedragen met 21% en 9%, dubbel klikken, loskoppelen, versturen,
betaald en crediteren. Twee sloten vooraf:

- de database moet een wegwerpdatabase zijn (de naam eindigt op ``proef``);
- in de administratie mogen alleen klanten en facturen van "KOZ Proef" staan.
  Staat er één andere, dan is het een echte boekhouding en stopt de proef
  voordat er iets is gemaakt.

Facturen gaan alleen naar het adres in ``WEFACT_PROEF_EMAIL``. De sleutel komt
uit ``WEFACT_PROEF_KEY`` (bewust een andere naam dan die van de app) en wordt
nergens getoond. Na afloop zijn de concepten weg; de proefklanten en de
verstuurde facturen blijven in de ontwikkeladministratie staan. Nog een keer
draaien mag.
"""

import os
import sys
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

PREFIX = "KOZ Proef"


class Stop(Exception):
    """De proef mag of kan niet verder."""


class Report:
    def __init__(self, write=print):
        self.write, self.good, self.bad = write, 0, 0

    def check(self, label, ok, seen=""):
        self.good, self.bad = self.good + bool(ok), self.bad + (not ok)
        self.write(f"  {'ok  ' if ok else 'FOUT'}  {label}" + (f" ({seen})" if seen != "" else ""))
        return ok


def guard(email):
    """Alles wat moet kloppen voordat er ook maar iets wordt gemaakt."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email
    from django.db import connection

    from sponsoring import wefact

    name = str(connection.settings_dict["NAME"])
    if os.environ.get("RAILWAY_ENVIRONMENT") or not name.removeprefix("test_").endswith("proef"):
        raise Stop("Dit is geen proefdatabase (de naam moet op 'proef' eindigen).")
    if not wefact.configured():
        raise Stop("De sleutel van de ontwikkeladministratie ontbreekt (WEFACT_PROEF_KEY).")
    try:
        validate_email(email)
    except ValidationError:
        raise Stop("Zet je eigen e-mailadres in WEFACT_PROEF_EMAIL; daar gaan de proeffacturen heen.") from None
    strangers = [row for row in wefact.debtors() if not row["name"].startswith(PREFIX)]
    rows = wefact.call("invoice", "list", {"limit": 1000}).get("invoices") or []
    strangers += [row for row in rows if not str(row.get("CompanyName", "")).startswith(PREFIX)]
    if strangers:
        raise Stop(
            f"In deze administratie staan {len(strangers)} klanten of facturen die niet van de proef "
            "zijn. Dit lijkt een echte boekhouding; er is niets gemaakt."
        )


def refused(call, expected, *errors):
    """De tekst van de weigering, of None als het toch doorging of om een
    andere reden werd geweigerd dan ``expected``."""
    try:
        call()
    except errors as error:
        return str(error) if expected in str(error) else None
    return None


def run(email, write=print):
    from django.utils import timezone

    from festival.models import Edition
    from sponsoring import services, wefact
    from sponsoring.models import Config, Deal, DealLine, Relation

    guard(email)
    report = Report(write)
    check = report.check
    tag = uuid.uuid4().hex[:6]
    drafts = []
    made_before = {row["id"] for row in wefact.find_invoices("CompanyName", PREFIX)}
    edition = Edition.objects.create(name=f"Proef {tag}")

    def relation(name, **extra):
        values = {
            "contact_person": "Sam de Proef", "email": email, "address": "Proefstraat 1",
            "zipcode": "5751 AA", "city": "Deurne", **extra,
        }
        return Relation.objects.create(name=name, **values)

    def deal(rel, *lines):
        item = Deal.objects.create(edition=edition, relation=rel, status=Deal.Status.AGREED)
        for text, quantity, price, rate in lines:
            DealLine.objects.create(
                deal=item, description=text, quantity=quantity, unit_price=Decimal(price),
                # Het btw-tarief volgt uit de soort regel: tickets zijn laag.
                kind=DealLine.Kind.TICKETS if rate == services.VAT_LOW else DealLine.Kind.CUSTOM,
            )
        return item

    def make(item):
        done = services.create_invoice(item, system=True)
        drafts.append(done.invoice_id)
        return done

    def delete(invoice_id):
        wefact.call("invoice", "delete", {"Identifier": invoice_id})
        drafts.remove(invoice_id)

    high, low = services.VAT_HIGH, services.VAT_LOW
    try:
        write("Instellingen")
        codes = (
            (wefact.call("settings", "list").get("settings") or {}).get("Tax", {}).get("Codes", {}).get("Sale", {})
        )
        for code, rate in ((services.settings.WEFACT_TAX_HIGH, high), (services.settings.WEFACT_TAX_LOW, low)):
            found = codes.get(code) if isinstance(codes, dict) else None
            seen = Decimal(str(found["Rate"])) * 100 if found else None
            check(f"btw-code {code} is {rate}%", seen == rate, "ontbreekt" if seen is None else f"{seen:.0f}%")

        write("Klant en concept")
        check("zoeken zonder resultaat geeft een lege lijst", wefact.find_debtors(f"{PREFIX} {tag} niemand") == [])
        # Komma's, een &-teken en accenten: precies wat een naam stuk maakt.
        name = f"{PREFIX} {tag} Café & Zn."
        sponsor = relation(name)
        first = deal(
            sponsor,
            ("Sponsorpakket Goud & vlag – proef", 1, "700.00", high),
            ("Maatwerk met centen", 3, "33.33", high),
            ("Entreetickets", 7, "20.64", low),
        )
        done = make(first)
        sponsor.refresh_from_db()
        ours = services.totals(first)["incl"]
        check("de klant is aangemaakt en gekoppeld", bool(sponsor.debtor_code), sponsor.debtor_code)
        check("de factuur is een concept", done.invoice_status == 0, done.invoice_code)
        check("de deal staat op Factuur in concept", done.status == Deal.Status.CONCEPT, done.status)
        check("het bedrag klopt op de cent", done.invoice_amount == ours, f"app {ours}, WeFact {done.invoice_amount}")
        check("er staat geen waarschuwing bij de deal", done.invoice_error == "", done.invoice_error)

        raw = wefact.call("invoice", "show", {"Identifier": done.invoice_id})["invoice"]
        rows = raw.get("InvoiceLines")
        rows = list(rows.values()) if isinstance(rows, dict) else rows or []
        check("alle regels staan erop", len(rows) == 3, len(rows))
        check(
            "de omschrijving is heel gebleven",
            bool(rows) and rows[0].get("Description") == "Sponsorpakket Goud & vlag – proef",
            rows[0].get("Description") if rows else "",
        )
        check("de bedrijfsnaam is heel gebleven", raw.get("CompanyName") == name, raw.get("CompanyName"))
        check("het kenmerk staat erop", str(first.pk) in str(raw.get("ReferenceNumber")), raw.get("ReferenceNumber"))
        if not check("de factuur gaat naar het proefadres", raw.get("EmailAddress") == email):
            raise Stop("De factuur staat op een ander e-mailadres; er wordt niets verstuurd.")
        write(f"        ter info: btw-berekening {raw.get('VatCalcMethod')}, aanhef {raw.get('Sex')!r}, "
              f"termijn {raw.get('Term')} dagen, verzendwijze {raw.get('InvoiceMethod')}")

        write("Geen dubbele")
        check("tweede factuur wordt geweigerd", refused(lambda: services.create_invoice(first), "al een factuur", services.Refusal))
        twin = relation(name.upper())
        check("dezelfde naam vindt de bestaande klant",
              [row["code"] for row in wefact.find_debtors(name)] == [sponsor.debtor_code])
        check("een dubbele relatie krijgt geen tweede klant",
              refused(lambda: services.ensure_debtor(twin.pk), "hoort al bij", services.Refusal))
        alike = relation(f"{PREFIX} {tag} Café & Zn. B.V.")
        answer = refused(lambda: services.ensure_debtor(alike.pk), "staat al", services.Refusal)
        check("bij een naam die erop lijkt vraagt de app het eerst", answer, answer or "er kwam een tweede klant")
        before = Relation.objects.count()
        services.sync_relations()
        check("klanten ophalen maakt geen dubbele relatie",
              Relation.objects.filter(debtor_code=sponsor.debtor_code).count() == 1,
              f"{Relation.objects.count() - before} erbij")

        write("Verloren antwoord")
        check("zoeken op nummer vindt het concept",
              done.invoice_id in [row["id"] for row in wefact.find_invoices("InvoiceCode", done.invoice_code)],
              done.invoice_code)
        check("zoeken op bedrijfsnaam vindt het concept",
              done.invoice_id in [row["id"] for row in wefact.find_invoices("CompanyName", name)])
        # Alsof het antwoord op "maken" nooit aankwam.
        Deal.objects.filter(pk=first.pk).update(
            invoice_id="", invoice_code="", invoice_status=None, status=Deal.Status.AGREED,
            invoice_busy_since=timezone.now() - timedelta(hours=1),
        )
        services.detach_invoice(first)
        done = Deal.objects.get(pk=first.pk)
        check("de app vindt de factuur terug en hangt hem aan de deal", done.invoice_id in drafts, done.invoice_code)

        write("Versturen op slot, en loskoppelen")
        Config.objects.update_or_create(pk=1, defaults={"sending_enabled": False})
        check("versturen wordt geweigerd zolang het uit staat",
              refused(lambda: services.send_invoice(first), "staat uit", services.Refusal))
        check("en het is nog steeds een concept", services.refresh_invoice(done).invoice_status == 0)
        gone = done.invoice_id
        delete(gone)
        check("een weggegooid concept bestaat niet meer",
              refused(lambda: wefact.show_invoice(gone), "WeFact:", wefact.WeFactError))
        services.detach_invoice(first)
        first.refresh_from_db()
        check("de deal is weer vrij en toegezegd", first.status == Deal.Status.AGREED and not first.has_invoice)

        write("Versturen en betaald")
        done = make(first)
        Config.objects.update_or_create(pk=1, defaults={"sending_enabled": True})
        sent = services.send_invoice(done)
        drafts.remove(done.invoice_id)
        check("de factuur is verstuurd", sent.invoice_status == 2 and sent.status == Deal.Status.INVOICED,
              sent.invoice_code)
        check("hij heeft een echt nummer", "concept" not in sent.invoice_code.lower(), sent.invoice_code)
        check("nog eens versturen wordt geweigerd", refused(lambda: services.send_invoice(sent), "al verstuurd", services.Refusal))
        check("loskoppelen wordt geweigerd", refused(lambda: services.detach_invoice(sent), "is verstuurd", services.Refusal))
        state = wefact.show_invoice(sent.invoice_id)
        check("openstaand is het hele bedrag", state["outstanding"] == ours, state["outstanding"])
        wefact.call("invoice", "markaspaid", {"Identifier": sent.invoice_id})
        paid = services.refresh_invoice(sent)
        check("betaald in WeFact wordt betaald in de app", paid.status == Deal.Status.PAID, paid.status)
        check("er staat niets meer open", paid.invoice_outstanding == 0, paid.invoice_outstanding)

        write("Verstuurd buiten de app om, en crediteren")
        # Een tweede sponsor: elke sponsor heeft één deal per editie.
        second = make(deal(relation(f"{PREFIX} {tag} Tweede"), ("Tweede proef", 1, "100.00", high)))
        wefact.send_invoice(second.invoice_id)
        drafts.remove(second.invoice_id)
        answer = refused(lambda: services.detach_invoice(second), "intussen verstuurd", services.Refusal)
        second.refresh_from_db()
        check("de app merkt dat hij al is verstuurd", answer and second.status == Deal.Status.INVOICED, second.status)
        wefact.call("invoice", "credit", {"Identifier": second.invoice_id})
        after = services.refresh_invoice(second)
        check("een gecrediteerde factuur is herkenbaar", after.invoice_status in services.VOID,
              f"status {after.invoice_status}, deal {after.status}, openstaand {after.invoice_outstanding}")
        services.detach_invoice(after)
        after.refresh_from_db()
        check("en de deal kan een nieuwe krijgen", after.status == Deal.Status.AGREED and not after.has_invoice)

        write("Fouten")
        wrong = [{"description": "Proef", "quantity": 1, "price": Decimal("100"), "tax_code": "ZZ"}]
        for label, code, lines in (
            ("een verkeerde btw-code", sponsor.debtor_code, wrong),
            ("een onbekende klant", "BESTAATNIET", services.invoice_lines(first)),
        ):
            try:
                made = wefact.create_invoice(code, lines)
            except wefact.WeFactError as error:
                check(f"{label} wordt geweigerd", True, str(error))
            else:
                drafts.append(made["id"])
                # Bij een verkeerde btw-code mag het bedrag het verraden: daar
                # kijkt de app naar voordat er iets wordt verstuurd.
                check(f"{label} valt op aan het bedrag",
                      lines is wrong and made["amount"] != Decimal("121.00"), made["amount"])
    except (Stop, services.Refusal, wefact.WeFactError) as error:
        check("de proef liep helemaal door", False, str(error))
    finally:
        _clean(wefact, made_before, write)
    write(f"\n{report.good} goed, {report.bad} fout")
    return report


def _clean(wefact, made_before, write):
    """Gooit de concepten van deze proef weg, ook als er iets misging. Gezocht
    in WeFact zelf: ook een concept waarvan het antwoord verloren ging."""
    try:
        rows = wefact.find_invoices("CompanyName", PREFIX)
    except wefact.WeFactError as error:
        write(f"  let op: opruimen lukte niet, kijk in WeFact bij de concepten ({error})")
        return
    for row in rows:
        if row["status"] != "0" or row["id"] in made_before:
            continue
        try:
            wefact.call("invoice", "delete", {"Identifier": row["id"]})
        except wefact.WeFactError as error:
            write(f"  let op: concept {row['code']} staat er nog ({error})")


if __name__ == "__main__":
    import django

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "feestbouwers.settings")
    # Nooit de sleutel van de app zelf, ook niet als die in de omgeving staat.
    os.environ["WEFACT_API_KEY"] = os.environ.get("WEFACT_PROEF_KEY", "")
    django.setup()
    try:
        outcome = run(os.environ.get("WEFACT_PROEF_EMAIL", "").strip())
    except Stop as reason:
        sys.exit(f"Gestopt: {reason}")
    sys.exit(1 if outcome.bad else 0)
