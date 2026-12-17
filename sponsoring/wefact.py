"""De koppeling met WeFact (boekhouding): relaties ophalen en facturen maken.

WeFact kent één adres waar alles naartoe gaat (``WEFACT_API_URL``), met in elk
verzoek de sleutel, een ``controller`` en een ``action``. De sleutel staat
alleen in de omgeving (``WEFACT_API_KEY``) en komt nooit in een melding, het
log of het auditlog. In WeFact moet bij de sleutel het adres van deze server
zijn toegestaan; Railway heeft geen vast adres, dus daar staat ``0.0.0.0/0``.

Er zijn geen webhooks: of een factuur betaald is, vraagt de app zelf op
(``services.refresh_invoice``, elk uur via ``sponsoring_facturen``).

Wat WeFact terugstuurt komt van buiten: velden worden bij naam gelezen, in
lengte begrensd en nooit als opmaak vertrouwd.
"""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation

from django.conf import settings

TIMEOUT = 15
ALLOWED_HOST_SUFFIXES = (".mijnwefact.nl", ".wefact.nl", ".wefact.com")
PAGE = 500
MAX_DEBTORS = 5000
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


DENIED_TEXT = (
    "WeFact laat de app er niet in. Klopt de sleutel, en is bij de sleutel in WeFact het "
    "adres 0.0.0.0/0 toegestaan? Het kan ook een tijdelijke blokkade zijn: probeer het niet "
    "steeds opnieuw en vraag de beheerder het na te kijken."
)


class WeFactError(Exception):
    """WeFact weigerde of was onbereikbaar. De tekst mag aan de organisatie
    getoond worden: er staat geen sleutel in."""


class WeFactUncertain(WeFactError):
    """Het antwoord kwam niet (goed) aan: onbekend of WeFact het verzoek heeft
    uitgevoerd. Bij een factuur maken of versturen mag dat nooit blind opnieuw."""


class WeFactDenied(WeFactError):
    """WeFact laat de app er niet in: verkeerde sleutel, adres niet toegestaan
    of te veel verzoeken. Dat zegt niets over de factuur waar naar gevraagd
    werd, en doorgaan maakt een blokkade alleen langer."""


def configured():
    return bool(settings.WEFACT_API_KEY)


def _flatten(value, prefix, out):
    """Zet geneste gegevens om naar de vorm die WeFact verwacht:
    ``InvoiceLines[0][Description]=...`` (zoals PHP's http_build_query)."""
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(item, f"{prefix}[{key}]" if prefix else str(key), out)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _flatten(item, f"{prefix}[{index}]", out)
    elif value is not None:
        out.append((prefix, str(value)))


def encode(params):
    out = []
    _flatten(params, "", out)
    return urllib.parse.urlencode(out).encode()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """WeFact verwijst niet door. Een doorverwijzing volgen zou het antwoord
    van een ander adres voor dat van WeFact aanzien."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _open(request, timeout):
    """De enige plek waar een verzoek het netwerk op gaat. Apart, zodat de
    tests haar dichtzetten (sponsoring/conftest.py)."""
    return _opener.open(request, timeout=timeout)


def _post(body):
    """Het eigenlijke verzoek. Apart, zodat tests het vervangen."""
    url = settings.WEFACT_API_URL
    if not url.startswith("https://"):
        raise WeFactError("Het adres van WeFact moet met https:// beginnen.")
    # De sleutel gaat mee in het verzoek: alleen naar WeFact zelf, ook als
    # iemand zich in de variabele vertypt.
    host = urllib.parse.urlsplit(url).hostname or ""
    if not host.endswith(ALLOWED_HOST_SUFFIXES):
        raise WeFactError("Het adres van WeFact klopt niet (WEFACT_API_URL).")
    request = urllib.request.Request(  # noqa: S310 — vast, geconfigureerd https-adres
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with _open(request, TIMEOUT) as response:
            return response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 429):
            raise WeFactDenied(DENIED_TEXT) from error
        # Een echt "nee" van WeFact is een gewoon antwoord met een foutmelding
        # erin. Elke andere code kan van iets onderweg komen.
        raise WeFactUncertain(f"WeFact gaf een fout terug (code {error.code}).") from error
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as error:
        raise WeFactUncertain("WeFact is nu niet bereikbaar. Probeer het later opnieuw.") from error


def call(controller, action, params=None):
    """Eén aanroep. Geeft het antwoord terug als dict, of gooit ``WeFactError``."""
    if not configured():
        raise WeFactError("WeFact is nog niet gekoppeld: de sleutel ontbreekt.")
    body = encode(
        {"api_key": settings.WEFACT_API_KEY, "controller": controller, "action": action, **(params or {})}
    )
    raw = _post(body)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise WeFactUncertain("Het antwoord van WeFact is te groot.")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as error:
        raise WeFactUncertain("WeFact gaf een onleesbaar antwoord.") from error
    if not isinstance(data, dict):
        raise WeFactUncertain("WeFact gaf een onverwacht antwoord.")
    if data.get("status") != "success":
        errors = data.get("errors")
        if isinstance(errors, (list, tuple)) and errors:
            text = "; ".join(str(item) for item in errors[:3])
        else:
            text = "onbekende fout"
        # WeFact hoort de sleutel niet terug te sturen; doet het dat toch, dan
        # komt hij hier niet verder.
        text = text.replace(settings.WEFACT_API_KEY, "[sleutel]")
        # Komt een verzoek er niet door, dan heet de controller "invalid"
        # (developer.wefact.com/limits).
        if data.get("controller") == "invalid":
            raise WeFactDenied(f"{DENIED_TEXT} WeFact zegt: {text}"[:280])
        raise WeFactError(f"WeFact: {text}"[:280])
    return data


def text(value, limit=160):
    """Een veld uit WeFact als platte, begrensde tekst."""
    if value is None or isinstance(value, (dict, list)):
        return ""
    return " ".join(str(value).split())[:limit]


def amount(value):
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        return None


def debtors():
    """Alle debiteuren: ``{id, code, name, person, email}`` per stuk."""
    found, offset = [], 0
    while offset < MAX_DEBTORS:
        data = call(
            "debtor", "list", {"offset": offset, "limit": PAGE, "sort": "DebtorCode", "order": "ASC"}
        )
        rows = data.get("debtors")
        if not isinstance(rows, list) or not rows:
            break
        found.extend(item for item in map(_debtor, rows) if item)
        # Door tot een lege pagina: WeFact kan minder per pagina geven dan
        # gevraagd, en dan zou de rest ongemerkt wegvallen.
        offset += len(rows)
    return found


def _debtor(row):
    if not isinstance(row, dict):
        return None
    code = text(row.get("DebtorCode"), 40)
    if not code:
        return None
    person = " ".join(
        part for part in (text(row.get("Initials"), 40), text(row.get("SurName"), 80)) if part
    )
    return {
        "id": text(row.get("Identifier"), 40),
        "code": code,
        "name": text(row.get("CompanyName")) or person or code,
        "person": person,
        "email": text(row.get("EmailAddress"), 254).split(";")[0].strip(),
    }


SEARCH_LIMIT = 100


def find_debtors(name):
    """De debiteuren waar deze naam in voorkomt (bedrijfsnaam of achternaam),
    hoogstens ``SEARCH_LIMIT``: wie er zoveel terugkrijgt, heeft niet alles."""
    data = call(
        "debtor", "list", {"searchat": "CompanyName|SurName", "searchfor": name, "limit": SEARCH_LIMIT}
    )
    rows = data.get("debtors")
    if not isinstance(rows, list):
        return []
    return [item for item in map(_debtor, rows) if item]


def create_debtor(*, name, person="", email="", address="", zipcode="", city="", country="NL",
                  coc_number="", vat_number=""):
    """Maakt een klant aan in WeFact; het nummer deelt WeFact zelf uit.
    Facturen gaan per e-mail."""
    first, _, last = " ".join(person.split()).partition(" ")
    params = {
        "CompanyName": name,
        "Initials": first if last else "",
        "SurName": last or first,
        # Zonder deze twee maakt WeFact er "de heer" van en zet het de klant
        # op de lijst voor mailings.
        "Sex": "u",
        "Mailing": "no",
        "EmailAddress": email,
        "Address": address,
        "ZipCode": zipcode,
        "City": city,
        "Country": country or "NL",
        "CompanyNumber": coc_number,
        "TaxNumber": vat_number,
        "InvoiceMethod": 0,
    }
    data = call("debtor", "add", {key: value for key, value in params.items() if value != ""})
    found = _debtor(data.get("debtor"))
    if found is None:
        # WeFact zei "gelukt" maar stuurde de klant niet mee.
        raise WeFactUncertain("WeFact gaf geen klantnummer terug.")
    return found


def _invoice(data):
    row = data.get("invoice")
    if not isinstance(row, dict):
        # WeFact zei "gelukt" maar stuurde de factuur niet mee: dan is niet
        # bekend wat er is gebeurd.
        raise WeFactUncertain("WeFact gaf geen factuur terug.")
    status = row.get("Status")
    try:
        status = int(status)
    except (TypeError, ValueError):
        status = None
    return {
        "id": text(row.get("Identifier"), 40),
        "code": text(row.get("InvoiceCode"), 60),
        "status": status,
        "amount": amount(row.get("AmountIncl")),
        "outstanding": amount(row.get("AmountOutstanding")),
        "reference": text(row.get("ReferenceNumber")),
    }


def create_invoice(debtor_code, lines, *, reference="", description=""):
    """Maakt een conceptfactuur. ``lines``: dicts met ``description``,
    ``quantity``, ``price`` (excl. btw) en ``tax_code``."""
    params = {
        "DebtorCode": debtor_code,
        # Niet overlaten aan de instellingen van de administratie: de app
        # rekent ook exclusief btw, en een korting hoort in de deal te staan.
        "VatCalcMethod": "excl",
        "IgnoreDiscount": 1,
        "InvoiceLines": [
            {
                "Number": line["quantity"],
                "Description": line["description"],
                "PriceExcl": f"{line['price']:.2f}",
                "TaxCode": line["tax_code"],
            }
            for line in lines
        ],
    }
    if reference:
        params["ReferenceNumber"] = reference
    if description:
        params["Description"] = description
    return _invoice(call("invoice", "add", params))


def send_invoice(invoice_id):
    """Verstuurt een (concept)factuur per e-mail; daarmee wordt hij definitief."""
    return _invoice(call("invoice", "sendbyemail", {"Identifier": invoice_id}))


def find_invoices(searchat, searchfor):
    """Facturen waar ``searchfor`` in het veld ``searchat`` voorkomt:
    ``[{id, code, status}]``. Het kenmerk staat niet in deze lijst, wel in
    ``show_invoice``."""
    data = call("invoice", "list", {"searchat": searchat, "searchfor": searchfor, "limit": SEARCH_LIMIT})
    rows = data.get("invoices")
    if not isinstance(rows, list):
        return []
    return [
        {
            "id": text(row.get("Identifier"), 40),
            "code": text(row.get("InvoiceCode"), 60),
            "status": text(row.get("Status"), 4),
        }
        for row in rows
        if isinstance(row, dict)
    ]


def show_invoice(invoice_id):
    return _invoice(call("invoice", "show", {"Identifier": invoice_id}))
