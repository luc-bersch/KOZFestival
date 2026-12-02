"""Na het festival: de mini-enquête over het hele festival.

Een cijfer (1 tot 10), en tikken wat er top was en wat je miste, uit de keuzes
op het scherm Na afloop (``Farewell``). Geen vrije tekst: de uitkomst is
alleen cijfers en aantallen. Anoniem: geen toestel, geen adres.

Open vanaf het sluiten van de laatste zichtbare dag tot ``OPEN_FOR`` daarna.
De dag na de laatste dag om ``ASK_AT`` gaat er één pushmelding uit
(VisitorMessage met ``survey``); het beheer ziet hem bij Meldingen en kan hem
daar tegenhouden. Na ``KEEP_FOR`` gaan de antwoorden weg.
"""

from datetime import time, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count
from django.utils import timezone

from . import content
from .feedback import closes_at
from .models import Farewell, FestivalRating, VisitorMessage

MAX_BODY = 2048
MAX_OPTIONS = 12
MAX_OPTION_LENGTH = 60
OPEN_FOR = timedelta(days=30)
KEEP_FOR = timedelta(days=400)
ASK_AT = time(12, 0)
MAX_ANSWERS = getattr(settings, "VISITOR_SURVEY_MAX_ANSWERS", 20000)
FIELDS = {"score", "top", "missed"}


class Invalid(ValueError):
    pass


def options(text):
    """De keuzes uit het tekstvak: één per regel, zonder lege en dubbele."""
    seen = []
    for line in (text or "").splitlines():
        line = line.strip()[:MAX_OPTION_LENGTH]
        if line and line not in seen:
            seen.append(line)
    return seen[:MAX_OPTIONS]


def farewell(edition):
    """Het scherm Na afloop; zonder rij de standaard (niet opgeslagen)."""
    return Farewell.objects.filter(edition=edition).first() or Farewell(edition=edition)


def last_day(edition):
    days = list(content.visible_days(edition))
    return max(days, key=closes_at) if days else None


def is_open(edition, now=None):
    now = now or timezone.now()
    if not farewell(edition).survey_open:
        return False
    day = last_day(edition)
    return bool(day) and closes_at(day) <= now <= closes_at(day) + OPEN_FOR


def _choices(value, allowed):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_OPTIONS:
        raise Invalid("keuzes")
    picked = []
    for item in value:
        if not isinstance(item, str) or item not in allowed:
            raise Invalid("keuze")
        if item not in picked:
            picked.append(item)
    return picked


def clean(data, form):
    if not isinstance(data, dict) or not set(data) <= FIELDS:
        raise Invalid("velden")
    score = data.get("score")
    if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 10:
        raise Invalid("cijfer")
    return {
        "score": score,
        "top": _choices(data.get("top"), options(form.survey_top)),
        "missed": _choices(data.get("missed"), options(form.survey_missed)),
    }


def room(edition):
    return FestivalRating.objects.filter(edition=edition).count() < MAX_ANSWERS


def add(edition, answer):
    return FestivalRating.objects.create(edition=edition, **answer)


def ask_at(day):
    """De dag na de laatste dag om ASK_AT (sluit hij na middernacht, dan die dag)."""
    closes = timezone.localtime(closes_at(day))
    moment = closes.replace(hour=ASK_AT.hour, minute=ASK_AT.minute, second=0, microsecond=0)
    return moment if moment > closes else moment + timedelta(days=1)


def schedule(edition, now=None):
    """Zet de ene vraag klaar, of schuift hem mee als de laatste dag verandert.
    Een tegengehouden vraag komt niet terug. Geeft het nieuwe bericht of None."""
    now = now or timezone.now()
    day = last_day(edition)
    if day is None or not farewell(edition).survey_open:
        return None
    send_at = ask_at(day)
    message = VisitorMessage.objects.filter(edition=edition, survey=True).first()
    if message:
        waiting = message.sent_at is None and message.cancelled_at is None
        if waiting and message.send_at != send_at and send_at > now:
            message.send_at = send_at
            message.save(update_fields=["send_at"])
        return None
    if send_at <= now:
        return None
    try:
        with transaction.atomic():
            return VisitorMessage.objects.create(
                edition=edition,
                title=f"Hoe was {edition.name}?"[:60],
                body="Eén cijfer en een paar tikjes: wat was top en wat miste je? Anoniem, in tien seconden.",
                send_at=send_at,
                survey=True,
            )
    except IntegrityError:
        return None  # een andere ronde was net eerder


def tidy():
    """Antwoorden ouder dan KEEP_FOR; altijd op de echte klok."""
    return FestivalRating.objects.filter(created_at__lt=timezone.now() - KEEP_FOR).delete()[0]


def summary(edition):
    """Aantal, gemiddelde, hoe vaak elk cijfer, en per keuze hoe vaak (ook
    keuzes die later uit de lijst gingen)."""
    form = farewell(edition)
    answers = FestivalRating.objects.filter(edition=edition)
    stats = answers.aggregate(count=Count("pk"), average=Avg("score"))
    spread = dict(answers.values_list("score").annotate(n=Count("pk")).values_list("score", "n"))
    top, missed = {}, {}
    for picked_top, picked_missed in answers.values_list("top", "missed"):
        for item in picked_top or []:
            top[item] = top.get(item, 0) + 1
        for item in picked_missed or []:
            missed[item] = missed.get(item, 0) + 1

    def ranked(counts, current):
        names = current + [name for name in counts if name not in current]
        rows = [{"name": name, "n": counts.get(name, 0)} for name in names]
        return sorted(rows, key=lambda row: -row["n"])

    return {
        "count": stats["count"],
        "average": stats["average"],
        "spread": [{"score": score, "n": spread.get(score, 0)} for score in range(1, 11)],
        "top": ranked(top, options(form.survey_top)),
        "missed": ranked(missed, options(form.survey_missed)),
    }
