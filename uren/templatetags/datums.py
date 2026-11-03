"""Template filters for the house date notation; see ``uren.timeutils``."""
from django import template

from .. import timeutils

register = template.Library()


@register.filter
def datum(value):
    return timeutils.format_date(value)


@register.filter
def tijd(value):
    return timeutils.format_time(value)


@register.filter
def moment(value):
    return timeutils.format_datetime(value)


@register.filter
def periode(started_at, ended_at):
    return timeutils.format_range(started_at, ended_at)


@register.filter
def eenheid(value):
    """"6 u 30 min" -> number in the display face, units in the text face."""
    import re

    from django.utils.html import format_html_join

    text = str(value)
    # Een bedrag ("€ 30,00"): het teken vóór het getal blijft staan.
    money = re.match(r"^\s*([^\d\s-]+)\s*(-?\d[\d.,]*)\s*$", text)
    if money:
        from django.utils.html import format_html

        return format_html('<span class="unit">{}</span> {}', money.group(1), money.group(2))
    parts = re.findall(r"(\d+(?:[.,]\d+)?)\s*([^\d\s]*)", text)
    if not parts:
        return value
    # format_html_join escapes both parts and returns safe HTML.
    return format_html_join(" ", '{} <span class="unit">{}</span>', ((n, u) for n, u in parts))


@register.filter
def heleuren(value):
    """"19 u 48 min" -> "19 u": voor grote getallen in een tegel, waar de
    minuten op een telefoon naar een tweede regel sprongen."""
    import re

    match = re.match(r"^\s*(\d+)\s*u\b", str(value))
    if match:
        return f"{match.group(1)} u"
    match = re.match(r"^\s*(\d+)\s*min\b", str(value))
    return "0 u" if match else value
