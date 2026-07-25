import re
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR


APPROVED_HOURS_TOKEN = "AANTAL_UREN_GOEDGEKEURD"  # noqa: S105 - tekstplaceholder, geen secret
MULTIPLIER_PATTERN = re.compile(
    rf"%(?P<factor>\d{{1,8}}(?:[.,]\d{{1,4}})?)\s*\*\s*{APPROVED_HOURS_TOKEN}"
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
    rounded = value.quantize(Decimal("0.01"))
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
        return format_decimal(calculation_hours * factor)

    def milestone(match):
        try:
            required_hours = Decimal(match.group("hours").replace(",", "."))
        except InvalidOperation:
            return match.group(0)
        return "wel" if approved_hours >= required_hours else "niet"

    rendered = MILESTONE_PATTERN.sub(milestone, content)
    rendered = MULTIPLIER_PATTERN.sub(multiply, rendered)
    return rendered.replace(
        f"%{APPROVED_HOURS_TOKEN}",
        format_decimal(display_hours),
    )
