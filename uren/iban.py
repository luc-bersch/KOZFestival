"""IBAN-controle zonder extra afhankelijkheid.

Normaliseren, de lengte per land en de controle volgens ISO 13616 (mod-97).
Een pakket erbij zou een lockfile, een advisorycontrole en onderhoud kosten
voor dertig regels rekenwerk.

De lengtetabel dekt de hele SEPA-zone exact. Daarbuiten wordt een IBAN wél
geaccepteerd — de gegevens mogen worden vastgelegd — maar hij gaat niet mee in
een SEPA-batch, omdat zo'n overboeking een BIC, een adres en een kostenverdeling
vraagt die dit bestand niet kent.
"""

import re
import unicodedata

# De SEPA-zone: hier is een overboeking in euro's een gewone binnenlandse
# opdracht en is een BIC sinds 2016 niet meer nodig.
SEPA_LENGTHS = {
    "AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24,
    "DE": 22, "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22,
    "GI": 23, "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27,
    "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MT": 31, "NL": 18,
    "NO": 15, "PL": 28, "PT": 25, "RO": 24, "SE": 24, "SI": 19, "SK": 24,
    "SM": 27, "VA": 22,
}

# Landen buiten de zone waarvan de lengte bekend is. Staat een land hier niet
# bij, dan blijft alleen de algemene grens van 15 tot 34 tekens over.
OTHER_LENGTHS = {
    "AE": 23, "AL": 28, "AZ": 28, "BA": 20, "BH": 22, "BR": 29, "BY": 28,
    "CR": 22, "DO": 28, "EG": 29, "GE": 22, "GT": 28, "IL": 23, "IQ": 23,
    "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "MD": 24, "ME": 22,
    "MK": 19, "MR": 27, "MU": 30, "PK": 24, "PS": 29, "QA": 29, "RS": 22,
    "SA": 24, "SC": 31, "SD": 18, "TL": 23, "TN": 24, "TR": 26, "UA": 29,
    "VG": 24, "XK": 20,
}

MIN_LENGTH = 15
MAX_LENGTH = 34


class IBANError(ValueError):
    """De opgegeven IBAN klopt niet."""


def normalise(value):
    """Normaliseer typografische cijfers; verwijder alleen witruimte."""
    return "".join(unicodedata.normalize("NFKC", value or "").upper().split())


def _mod97(iban):
    rearranged = iban[4:] + iban[:4]
    digits = "".join(
        str(int(character, 36)) if character.isalpha() else character
        for character in rearranged
    )
    return int(digits) % 97


def validate(value):
    """Geef de genormaliseerde IBAN terug of leg uit wat er mis is."""
    iban = normalise(value)
    if not iban:
        raise IBANError("Vul een rekeningnummer in.")
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]+", iban, flags=re.ASCII):
        raise IBANError("Een IBAN bevat uitsluitend Latijnse letters en cijfers, met twee landletters en twee controlecijfers.")
    if len(iban) < MIN_LENGTH or len(iban) > MAX_LENGTH:
        raise IBANError(
            f"Een IBAN heeft tussen {MIN_LENGTH} en {MAX_LENGTH} tekens; "
            f"dit nummer heeft er {len(iban)}."
        )
    country = iban[:2]
    if not country.isalpha() or not iban[2:4].isdigit():
        raise IBANError(
            "Een IBAN begint met twee letters voor het land en twee cijfers."
        )
    expected = SEPA_LENGTHS.get(country) or OTHER_LENGTHS.get(country)
    if expected and len(iban) != expected:
        raise IBANError(
            f"Een {country}-rekeningnummer heeft {expected} tekens; "
            f"dit nummer heeft er {len(iban)}."
        )
    if not all(character.isalnum() for character in iban):
        raise IBANError("Een IBAN bevat alleen letters en cijfers.")
    # De controlecijfers lopen van 02 tot en met 98. Met 00, 01 of 99 kan de
    # rekensom toevallig toch uitkomen, maar zo'n nummer bestaat niet.
    if iban[2:4] in ("00", "01", "99") or _mod97(iban) != 1:
        raise IBANError(
            "Dit rekeningnummer klopt niet. Controleer of er geen teken "
            "verkeerd staat."
        )
    return iban


def is_valid(value):
    try:
        validate(value)
    except IBANError:
        return False
    return True


def in_sepa(value):
    return normalise(value)[:2] in SEPA_LENGTHS


def formatted(value):
    """In groepjes van vier, zoals op een bankafschrift."""
    iban = normalise(value)
    return " ".join(iban[index:index + 4] for index in range(0, len(iban), 4))


def last_digits(value, count=4):
    """Voor het auditlog: genoeg om te herkennen, te weinig om te gebruiken."""
    iban = normalise(value)
    return iban[-count:] if iban else ""
