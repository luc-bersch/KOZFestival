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

    parts = re.findall(r"(\d+(?:[.,]\d+)?)\s*([^\d\s]*)", str(value))
    if not parts:
        return value
    # format_html_join escapes both parts and returns safe HTML.
    return format_html_join(" ", '{} <span class="unit">{}</span>', ((n, u) for n, u in parts))
