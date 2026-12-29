"""Hoe de bezoekersapp gebruikt wordt (bezoekers/usage.py), voor de organisatie:
nu, per dag, per uur en welke schermen het meest."""

from datetime import date

from django.shortcuts import render

from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import no_edition

from . import usage


def _chosen_day(request, days):
    """De dag uit ``?dag=2027-05-08``, anders de laatste dag met gebruik."""
    value = request.GET.get("dag", "")
    try:
        chosen = date.fromisoformat(value)
    except ValueError:
        chosen = None
    known = [entry["day"] for entry in days]
    if chosen in known:
        return chosen
    return known[0] if known else None


@org_required
def usage_page(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    per_day = usage.days(edition)
    day = _chosen_day(request, per_day)
    day_summary = None
    if day is not None:
        day_summary = usage.summary(edition, *usage.day_bounds(day))
    return render(
        request,
        "bezoekers/usage.html",
        {
            "edition": edition,
            "now": usage.active_now(edition),
            "total": usage.summary(edition),
            "days": per_day,
            "day": day,
            "day_summary": day_summary,
            "hours": usage.hours(edition, day) if day else [],
        },
    )
