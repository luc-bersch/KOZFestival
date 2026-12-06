"""Na een dag: "hoe vond je het?" (een cijfer en twee korte teksten).

Een kwartier na sluiten gaat er een pushmelding uit naar wie die dag koos; een
tik opent het formulier in de app (#/feedback/<dag>). Wie geen meldingen heeft,
ziet de vraag op Nu. Het antwoord gaat anoniem naar POST /api/feedback: geen
toestel, geen adres, alleen de dag, het cijfer en de teksten. Na KEEP_FOR gaat
het weg.

De melding is een gewoon bericht (VisitorMessage met ``feedback_day``): het
beheer ziet hem bij Meldingen staan en kan hem daar tegenhouden.
"""

import re
from datetime import datetime, time, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count
from django.utils import timezone

from . import content
from festival.models import Act, EventDay

from .models import Feedback, VisitorMessage

MAX_BODY = 2048
MAX_TEXT = 500
ASK_AFTER = timedelta(minutes=15)
# Zo lang na sluiten kan het nog; daarna is het formulier dicht.
OPEN_FOR = timedelta(days=7)
KEEP_FOR = timedelta(days=400)
# Een plafond per dag voor alle adressen samen (security-review 1 december
# 2026): de limiet per adres is ruim voor gedeelde 4G-adressen, dus zonder
# plafond kon een script de antwoorden van echte bezoekers wegdrukken.
MAX_PER_DAY = getattr(settings, "VISITOR_FEEDBACK_MAX_PER_DAY", 10000)
FIELDS = {"day", "score", "good", "better"}
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")


class Invalid(ValueError):
    pass


def _aware(day, value, after=None):
    moment = content._moment(day, value, after)
    return datetime.fromisoformat(moment) if moment else None


def opens_at(day):
    return _aware(day, day.visitor_info.opens) or timezone.make_aware(datetime.combine(day.date, time(0, 0)))


def closes_at(day):
    """Sluitingstijd; zonder opgegeven tijd het einde van de laatste act, en
    anders het einde van de festivalnacht (dezelfde regel als de app)."""
    closes = _aware(day, day.visitor_info.closes, day.visitor_info.opens)
    if closes:
        return closes
    ends = [
        _aware(day, act.end_time or act.start_time, act.start_time)
        for act in Act.objects.filter(event_day=day)
    ]
    ends = [moment for moment in ends if moment]
    return max(ends) if ends else timezone.make_aware(datetime.combine(day.date + timedelta(days=1), time(5, 0)))


def day_name(day):
    info = getattr(day, "visitor_info", None)
    return (info and info.title) or day.name


def open_days(edition, now=None):
    """Zichtbare showdagen waarover je nu iets kunt zeggen: vanaf het openen
    tot OPEN_FOR na sluiten."""
    now = now or timezone.now()
    return [day for day in content.visible_days(edition) if opens_at(day) <= now <= closes_at(day) + OPEN_FOR]


def _text(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise Invalid("tekst")
    try:
        # Een half teken (losse surrogaat) kan de database niet opslaan.
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise Invalid("tekst") from exc
    value = CONTROL.sub("", value.replace("\r\n", "\n")).strip()
    if len(value) > MAX_TEXT:
        raise Invalid("te lang")
    return value


def clean(data, day_ids):
    if not isinstance(data, dict) or not set(data) <= FIELDS:
        raise Invalid("velden")
    day = data.get("day")
    score = data.get("score")
    if isinstance(day, bool) or not isinstance(day, int) or day not in day_ids:
        raise Invalid("dag")
    if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 10:
        raise Invalid("cijfer")
    return {"day_id": day, "score": score, "good": _text(data.get("good")), "better": _text(data.get("better"))}


def room(edition, day_id):
    return Feedback.objects.filter(edition=edition, day_id=day_id).count() < MAX_PER_DAY


def add(edition, answer):
    return Feedback.objects.create(edition=edition, **answer)


def schedule(edition, now=None):
    """Zet voor elke zichtbare dag die nog moet sluiten de vraag klaar, één
    keer. Een tegengehouden vraag komt niet terug. Geeft de nieuwe berichten."""
    now = now or timezone.now()
    created = []
    asked = {
        message.feedback_day_id: message
        for message in VisitorMessage.objects.filter(edition=edition, feedback_day__isnull=False)
    }
    for day in content.visible_days(edition):
        send_at = closes_at(day) + ASK_AFTER
        message = asked.get(day.pk)
        if message:
            # Sluitingstijd veranderd: een vraag die nog wacht schuift mee.
            waiting = message.sent_at is None and message.cancelled_at is None
            if waiting and message.send_at != send_at and send_at > now:
                message.send_at = send_at
                message.save(update_fields=["send_at"])
            continue
        if send_at <= now:
            continue
        try:
            with transaction.atomic():
                created.append(
                    VisitorMessage.objects.create(
                        edition=edition,
                        title=f"Hoe vond je {day_name(day)}?"[:60],
                        body="Geef een cijfer en vertel wat er vet was en wat beter kan. Anoniem, in een halve minuut.",
                        day=day,
                        send_at=send_at,
                        feedback_day=day,
                    )
                )
        except IntegrityError:
            continue  # een andere ronde was net eerder
    return created


def tidy():
    """Antwoorden ouder dan KEEP_FOR; altijd op de echte klok."""
    return Feedback.objects.filter(created_at__lt=timezone.now() - KEEP_FOR).delete()[0]


def summary(edition):
    """Per dag: aantal, gemiddelde en hoe vaak elk cijfer."""
    rows = []
    # Ook een dag die later verborgen werd, zolang er antwoorden van zijn.
    answered = set(Feedback.objects.filter(edition=edition).values_list("day_id", flat=True))
    visible = list(content.visible_days(edition))
    hidden = EventDay.objects.filter(pk__in=answered - {day.pk for day in visible}).select_related("visitor_info")
    for day in [*visible, *hidden]:
        answers = Feedback.objects.filter(edition=edition, day=day)
        stats = answers.aggregate(count=Count("pk"), average=Avg("score"))
        spread = dict(answers.values_list("score").annotate(n=Count("pk")).values_list("score", "n"))
        rows.append(
            {
                "day": day,
                "name": day_name(day),
                "count": stats["count"],
                "average": stats["average"],
                "spread": [{"score": score, "n": spread.get(score, 0)} for score in range(1, 11)],
                "texts": list(answers.exclude(good="", better="")[:200]),
            }
        )
    return rows
