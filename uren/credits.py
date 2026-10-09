import re
from decimal import (
    Decimal,
    InvalidOperation,
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_UP,
)

from django.utils import timezone
from django.utils.html import escape


APPROVED_HOURS_TOKEN = "AANTAL_UREN_GOEDGEKEURD"  # noqa: S105 - tekstplaceholder, geen secret
# Achtervoegsel dat de afronding van één placeholder overschrijft.
ROUNDING_SUFFIX = r"(?:\|(?P<rounding>exact|omlaag|omhoog|2dec))?"
MULTIPLIER_PATTERN = re.compile(
    rf"%(?P<factor>\d{{1,8}}(?:[.,]\d{{1,4}})?)\s*\*\s*{APPROVED_HOURS_TOKEN}"
    rf"{ROUNDING_SUFFIX}"
)
APPROVED_HOURS_PATTERN = re.compile(
    rf"%{APPROVED_HOURS_TOKEN}{ROUNDING_SUFFIX}"
)
MILESTONE_PATTERN = re.compile(
    r"%MINIMAAL_(?P<hours>\d{1,8}(?:[.,]\d{1,4})?)_UREN_GEHAALD"
)
INLINE_TAG_GAP = (
    r"(?:</?(?:strong|b|em|i|u|span)(?:\s[^>]*)?>)*"
)
TRAILING_INLINE_CLOSE = (
    r"(?P<trailing>(?:</(?:strong|b|em|i|u|span)>)*"
    r")"
)
INLINE_OPEN_PATTERN = re.compile(
    r"<(?:strong|b|em|i|u|span)(?:\s[^>]*)?>"
)


def _markup_tolerant_literal(value):
    return INLINE_TAG_GAP.join(re.escape(character) for character in value)


MARKED_MULTIPLIER_PATTERN = re.compile(
    rf"%{INLINE_TAG_GAP}"
    rf"(?P<factor>\d{{1,8}}(?:[.,]\d{{1,4}})?)"
    rf"{INLINE_TAG_GAP}\*{INLINE_TAG_GAP}"
    rf"{_markup_tolerant_literal(APPROVED_HOURS_TOKEN)}"
    rf"{TRAILING_INLINE_CLOSE}"
)
MARKED_MILESTONE_PATTERN = re.compile(
    rf"{_markup_tolerant_literal('%MINIMAAL_')}"
    rf"(?P<hours>\d{{1,8}}(?:[.,]\d{{1,4}})?)"
    rf"{_markup_tolerant_literal('_UREN_GEHAALD')}"
    rf"{TRAILING_INLINE_CLOSE}"
)
MARKED_APPROVED_HOURS_PATTERN = re.compile(
    rf"{_markup_tolerant_literal(f'%{APPROVED_HOURS_TOKEN}')}"
    rf"{TRAILING_INLINE_CLOSE}"
)


def _normalized_match(match, replacement):
    trailing = match.group("trailing") or ""
    body = match.group(0)
    if trailing:
        body = body[: -len(trailing)]
    # Een sluiting van opmaak die al vóór de placeholder begon, moet blijven.
    # Een sluiting van opmaak die ín de placeholder begon, wordt verwijderd.
    return replacement + (trailing if not INLINE_OPEN_PATTERN.search(body) else "")


def normalize_formatted_tokens(content):
    """Herstel placeholders waarvan per ongeluk een deel is opgemaakt."""
    content = MARKED_MULTIPLIER_PATTERN.sub(
        lambda match: _normalized_match(
            match,
            f"%{match.group('factor')}*{APPROVED_HOURS_TOKEN}",
        ),
        content,
    )
    content = MARKED_MILESTONE_PATTERN.sub(
        lambda match: _normalized_match(
            match,
            f"%MINIMAAL_{match.group('hours')}_UREN_GEHAALD",
        ),
        content,
    )
    return MARKED_APPROVED_HOURS_PATTERN.sub(
        lambda match: _normalized_match(
            match,
            f"%{APPROVED_HOURS_TOKEN}",
        ),
        content,
    )


def format_decimal(value):
    # Halve cent naar boven, net als saldi en het achtervoegsel |2dec. De
    # standaard van Decimal is half-naar-even: 45 minuten × 0,3 = 0,225 werd dan
    # 0,22 in de tekst, terwijl het saldo 0,23 toonde.
    rounded = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    text = format(rounded, "f").rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")


def rounded_hours(hours, mode):
    if mode == "down":
        return hours.to_integral_value(rounding=ROUND_FLOOR)
    if mode == "up":
        return hours.to_integral_value(rounding=ROUND_CEILING)
    return hours


def render_credits_content(
    content,
    approved_minutes,
    calculation_rounding="exact",
    display_rounding="decimal",
):
    content = normalize_formatted_tokens(content)
    approved_hours = Decimal(approved_minutes) / Decimal(60)
    calculation_hours = rounded_hours(approved_hours, calculation_rounding)
    display_hours = rounded_hours(approved_hours, display_rounding)

    def multiply(match):
        try:
            factor = Decimal(match.group("factor").replace(",", "."))
        except InvalidOperation:
            return match.group(0)
        value = calculation_hours * factor
        suffix = match.group("rounding")
        if suffix:
            rounded, decimals = _round_with_suffix(value, suffix)
            return _number_text(rounded, decimals)
        return format_decimal(value)

    def milestone(match):
        try:
            required_hours = Decimal(match.group("hours").replace(",", "."))
        except InvalidOperation:
            return match.group(0)
        return "wel" if approved_hours >= required_hours else "niet"

    def approved(match):
        suffix = match.group("rounding")
        if suffix:
            rounded, decimals = _round_with_suffix(approved_hours, suffix)
            return _number_text(rounded, decimals)
        return format_decimal(display_hours)

    rendered = MILESTONE_PATTERN.sub(milestone, content)
    rendered = MULTIPLIER_PATTERN.sub(multiply, rendered)
    return APPROVED_HOURS_PATTERN.sub(approved, rendered)


# --- Nieuwe placeholders -----------------------------------------------------
#
# De drie oorspronkelijke placeholders hierboven blijven werken. De rest wordt
# opgebouwd uit dezelfde bouwstenen als hun opmaak-tolerante variant, zodat de
# twee nooit uit elkaar kunnen lopen: één beschrijving levert zowel het patroon
# als de reparatie van een placeholder waarvan per ongeluk een deel is opgemaakt.

INLINE_TAG = r"</?(?:strong|b|em|i|u|span)(?:\s[^>]*)?>"
INLINE_GAP = rf"(?:{INLINE_TAG})*"
OPENING_TAG = re.compile(r"<(?:strong|b|em|i|u|span)(?:\s[^>]*)?>")
KEY_CLASS = "[A-Z0-9_]"


class Lit(str):
    """Een letterlijk stuk tekst in een placeholder."""


class Key:
    """Een sleutel van een tegoedsoort of speciale dag."""

    def __init__(self, name="key"):
        self.name = name


def _token_pattern(parts, *, rounding=False):
    pieces = ["%", INLINE_GAP]
    for part in parts:
        if isinstance(part, Lit):
            pieces.append(INLINE_GAP.join(re.escape(char) for char in part))
        else:
            pieces.append(f"(?P<{part.name}>(?:{KEY_CLASS}|{INLINE_TAG})+)")
        pieces.append(INLINE_GAP)
    if rounding:
        pieces.append(ROUNDING_SUFFIX)
    pieces.append(r"(?P<trailing>(?:</(?:strong|b|em|i|u|span)>)*)")
    return re.compile("".join(pieces))


def _clean_key(value):
    return re.sub(INLINE_TAG, "", value).lower()


def _keep_trailing(match, replacement):
    """Sluitingen van opmaak die al vóór de placeholder begon blijven staan."""
    trailing = match.group("trailing") or ""
    body = match.group(0)
    if trailing:
        body = body[: -len(trailing)]
    return replacement + (trailing if not OPENING_TAG.search(body) else "")


def _round_with_suffix(value, suffix):
    value = Decimal(value)
    if suffix == "omlaag":
        return value.to_integral_value(rounding=ROUND_FLOOR), 0
    if suffix == "omhoog":
        return value.to_integral_value(rounding=ROUND_CEILING), 0
    if suffix == "2dec":
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), 2
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), None


def _number_text(value, decimals):
    if decimals is None:
        text = f"{value:f}".rstrip("0").rstrip(".")
        return (text or "0").replace(".", ",")
    return f"{value.quantize(Decimal(1).scaleb(-decimals)):f}".replace(".", ",")


def _format_hours(minutes, suffix, display_rounding):
    hours = Decimal(minutes) / Decimal(60)
    if suffix:
        rounded, decimals = _round_with_suffix(hours, suffix)
        return _number_text(rounded, decimals)
    return format_decimal(rounded_hours(hours, display_rounding))


def _format_credit(value, credit_type, suffix, full=False):
    if not suffix:
        return (
            credit_type.format_amount(value)
            if full
            else credit_type.format_number(value)
        )
    rounded, decimals = _round_with_suffix(value, suffix)
    if full:
        return credit_type.format_amount(rounded)
    return _number_text(rounded, decimals)


NAME_PATTERN = _token_pattern([Lit("NAAM")])
FIRST_NAME_PATTERN = _token_pattern([Lit("VOORNAAM")])
PENDING_HOURS_PATTERN = _token_pattern([Lit("UREN_IN_BEOORDELING")], rounding=True)
REGISTERED_HOURS_PATTERN = _token_pattern(
    [Lit("UREN_TOTAAL_GEREGISTREERD")], rounding=True
)
DAY_HOURS_PATTERN = _token_pattern([Lit("UREN_OP_"), Key()], rounding=True)
CYCLE_START_PATTERN = _token_pattern([Lit("URENPERIODE_START")])
IBAN_STATUS_PATTERN = _token_pattern([Lit("IBAN_STATUS")])
CREDIT_TABLE_PATTERN = _token_pattern([Lit("TEGOEDENTABEL")])
CREDIT_FULL_PATTERN = _token_pattern(
    [Lit("TEGOED_"), Key(), Lit("_VOLUIT")], rounding=True
)
CREDIT_PATTERN = _token_pattern([Lit("TEGOED_"), Key()], rounding=True)
EARNED_PATTERN = _token_pattern([Lit("VERDIEND_"), Key()], rounding=True)
PAID_PATTERN = _token_pattern([Lit("UITGEKEERD_"), Key()], rounding=True)
HOURS_TO_GO_PATTERN = _token_pattern(
    [Lit("RESTUREN_VOOR_"), Key()], rounding=True
)
MILESTONE_REACHED_PATTERN = _token_pattern(
    [Lit("MIJLPAAL_"), Key(), Lit("_GEHAALD")]
)
CONDITIONAL_PATTERN = re.compile(
    r"%ALS_(?P<key>[A-Z0-9_]+)_GEHAALD\{(?P<then>.*?)\}"
    r"(?:%ANDERS\{(?P<otherwise>.*?)\})?"
    r"%EINDE",
    re.DOTALL,
)

# Waar de tabel komt te staan. Een marker en geen HTML: de tabel wordt in het
# sjabloon opgebouwd, zodat de opmaak niet in een tekstveld hoeft te leven.
CREDIT_TABLE_MARKER = "<!--tegoedentabel-->"


def render_credits_page(content, *, summary, page, user):
    """De tekst van de tegoedenpagina met alle placeholders ingevuld.

    Onbekende placeholders blijven letterlijk staan. Een lege plek waar een
    beheerder een getal verwacht is erger dan een zichtbaar verkeerd woord:
    het eerste valt niemand op.
    """
    results = {result.credit_type.key: result for result in summary.results}

    def credit_result(match):
        return results.get(_clean_key(match.group("key")))

    def person(match, value):
        return _keep_trailing(match, escape(value))

    content = NAME_PATTERN.sub(
        lambda match: person(match, user.get_full_name()), content
    )
    content = FIRST_NAME_PATTERN.sub(
        lambda match: person(match, user.get_full_name().split(" ")[0]), content
    )
    content = CYCLE_START_PATTERN.sub(
        lambda match: _keep_trailing(
            match,
            timezone.localtime(user.hours_cycle_started_at).strftime("%d-%m-%Y")
            if user.hours_cycle_started_at
            else "het begin",
        ),
        content,
    )
    content = IBAN_STATUS_PATTERN.sub(
        lambda match: _keep_trailing(match, escape(payout_status_label(user))),
        content,
    )
    content = PENDING_HOURS_PATTERN.sub(
        lambda match: _keep_trailing(
            match,
            _format_hours(
                summary.pending_minutes,
                match.group("rounding"),
                page.display_rounding,
            ),
        ),
        content,
    )
    content = REGISTERED_HOURS_PATTERN.sub(
        lambda match: _keep_trailing(
            match,
            _format_hours(
                summary.approved_minutes + summary.pending_minutes,
                match.group("rounding"),
                page.display_rounding,
            ),
        ),
        content,
    )

    def day_hours(match):
        key = _clean_key(match.group("key"))
        if key not in summary.day_minutes:
            return match.group(0)
        return _keep_trailing(
            match,
            _format_hours(
                summary.day_minutes[key],
                match.group("rounding"),
                page.display_rounding,
            ),
        )

    content = DAY_HOURS_PATTERN.sub(day_hours, content)

    def credit_value(reader, full=False):
        def replace(match):
            result = credit_result(match)
            if result is None:
                return match.group(0)
            return _keep_trailing(
                match,
                _format_credit(
                    reader(result),
                    result.credit_type,
                    match.group("rounding"),
                    full=full,
                ),
            )

        return replace

    content = CREDIT_FULL_PATTERN.sub(
        credit_value(lambda result: result.balance, full=True), content
    )
    content = CREDIT_PATTERN.sub(
        credit_value(lambda result: result.balance), content
    )
    content = EARNED_PATTERN.sub(
        credit_value(lambda result: result.total_earned), content
    )
    content = PAID_PATTERN.sub(credit_value(lambda result: result.paid), content)

    def hours_to_go(match):
        result = credit_result(match)
        if result is None:
            return match.group(0)
        minutes = result.minutes_to_go or 0
        return _keep_trailing(
            match,
            _format_hours(minutes, match.group("rounding"), page.display_rounding),
        )

    content = HOURS_TO_GO_PATTERN.sub(hours_to_go, content)

    def milestone(match):
        result = credit_result(match)
        if result is None:
            return match.group(0)
        return _keep_trailing(match, "wel" if result.milestone_reached else "niet")

    content = MILESTONE_REACHED_PATTERN.sub(milestone, content)

    def conditional(match):
        result = results.get(match.group("key").lower())
        if result is None:
            return match.group(0)
        if result.milestone_reached:
            return match.group("then")
        return match.group("otherwise") or ""

    content = CONDITIONAL_PATTERN.sub(conditional, content)

    return CREDIT_TABLE_PATTERN.sub(
        lambda match: _keep_trailing(match, CREDIT_TABLE_MARKER), content
    )


def payout_status_label(user):
    """Tekst voor %IBAN_STATUS. De gegevens zelf komen in een latere fase."""
    account = getattr(user, "payout_account", None)
    if account is None:
        return "nog niet ingevuld"
    return account.status_label
