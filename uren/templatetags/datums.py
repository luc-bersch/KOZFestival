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
