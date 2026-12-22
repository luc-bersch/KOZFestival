"""Verloren en gevonden voorwerpen: een bezoeker meldt het in de app.

De melding gaat naar POST /api/gevonden: wat het is, waar en wanneer ongeveer,
en een naam met een telefoonnummer of e-mailadres om terug te bellen (bij iets
wat gevonden is mag dat leeg). Het is
de enige plek waar de bezoekersapp gegevens van een persoon aanneemt. Daarom:

- alleen de organisatie ziet de meldingen (Bezoekersapp, Gevonden voorwerpen);
  er gaat niets van naar het inhoudspakket of het auditlog;
- melden kan vanaf een week voor de eerste dag tot OPEN_FOR na de laatste;
- KEEP_FOR na de laatste dag gaat alles weg, afgehandeld of niet.
"""

from datetime import datetime, time, timedelta

from django.conf import settings
from django.utils import timezone

from . import content, feedback
from .models import LostReport

MAX_BODY = 2048
OPEN_BEFORE = timedelta(days=7)
OPEN_FOR = timedelta(days=14)
KEEP_FOR = timedelta(days=30)
# Zonder showdagen is er geen einde om vanaf te tellen; dan telt de melding zelf.
KEEP_WITHOUT_END = timedelta(days=90)
# Een plafond voor alle adressen samen: de limiet per adres is ruim voor
# gedeelde 4G-adressen, dus zonder plafond kon een script de lijst volzetten.
MAX_OPEN = getattr(settings, "VISITOR_LOST_MAX", 1000)
# Met wat de organisatie zelf noteert erbij.
MAX_TOTAL = MAX_OPEN * 2
FIELDS = {"kind", "what", "where", "when", "name", "contact"}
LIMITS = {"what": 120, "where": 120, "when": 80, "name": 60, "contact": 120}


class Invalid(ValueError):
    pass


def _text(value, limit):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise Invalid("tekst")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise Invalid("tekst") from exc
    value = " ".join(feedback.CONTROL.sub("", value).split())
    if len(value) > limit:
        raise Invalid("te lang")
    return value


def clean(data):
    """Alleen de bekende velden, als platte tekst van één regel."""
    if not isinstance(data, dict) or not set(data) <= FIELDS:
        raise Invalid("velden")
    if data.get("kind") not in LostReport.Kind.values:
        raise Invalid("soort")
    report = {"kind": data["kind"], **{name: _text(data.get(name), limit) for name, limit in LIMITS.items()}}
    if len(report["what"]) < 2:
        raise Invalid("wat")
    # Een telefoonnummer (minstens zes cijfers) of iets met een apenstaartje.
    # Wie iets gevonden heeft en het afgeeft, hoeft niets achter te laten.
    digits = sum(char.isdigit() for char in report["contact"])
    needed = report["kind"] == LostReport.Kind.LOST or report["contact"]
    if needed and digits < 6 and "@" not in report["contact"]:
        raise Invalid("contact")
    return report


def festival_span(edition):
    """(begin, einde) van de zichtbare showdagen, of (None, None)."""
    days = list(content.visible_days(edition))
    if not days:
        return None, None
    return min(feedback.opens_at(day) for day in days), max(feedback.closes_at(day) for day in days)


def is_open(edition, now=None):
    now = now or timezone.now()
    start, end = festival_span(edition)
    return bool(start) and start - OPEN_BEFORE <= now <= end + OPEN_FOR


def room(edition):
    reports = LostReport.objects.filter(edition=edition)
    return reports.filter(handled_at__isnull=True).count() < MAX_OPEN and reports.count() < MAX_TOTAL


def add(edition, report):
    return LostReport.objects.create(edition=edition, **report)


def last_day_end(edition):
    """Het einde van de laatste showdag, zichtbaar of niet: de bewaartermijn
    mag niet langer worden doordat iemand na afloop de dagen verbergt."""
    from festival.models import EventDay

    last = EventDay.objects.filter(edition=edition, kind=EventDay.Kind.SHOW).order_by("-date").first()
    if last is None:
        return None
    return timezone.make_aware(datetime.combine(last.date + timedelta(days=1), time(5, 0)))


def tidy(now=None):
    """Haalt de meldingen weg van een editie waarvan de laatste dag KEEP_FOR
    geleden is. Geeft het aantal terug."""
    from festival.models import Edition

    now = now or timezone.now()
    removed = 0
    for edition in Edition.objects.filter(pk__in=LostReport.objects.values("edition")):
        reports = LostReport.objects.filter(edition=edition)
        end = last_day_end(edition)
        if end is None:
            # Geen showdagen om vanaf te tellen: dan telt de melding zelf.
            removed += reports.filter(created_at__lt=now - KEEP_WITHOUT_END).delete()[0]
        elif end + KEEP_FOR < now:
            removed += reports.delete()[0]
    return removed
