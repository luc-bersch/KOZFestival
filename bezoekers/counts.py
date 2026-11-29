"""De vragen bij de eerste start: postcode, groepsgrootte, dagen, leeftijd.

Elk antwoord is optioneel en wordt los opgeteld (``VisitorCount``). Er komt
niets binnen wat niet in een vaste lijst past: geen vrije tekst, geen naam,
geen exacte leeftijd. De telefoon stuurt dit één keer; de app bewaart de
antwoorden verder alleen op het toestel.
"""

import re

from django.db import IntegrityError, transaction
from django.db.models import F

from .models import VisitorCount

GROUPS = ("1", "2", "3-4", "5-8", "9+")
AGES = ("0-11", "12-17", "18-24", "25-39", "40-59", "60+")
ABROAD = "buitenland"
POSTCODE = re.compile(r"^[1-9][0-9]{3}$")
MAX_BODY = 1024


class Invalid(ValueError):
    pass


def clean(data, day_ids):
    """Een dict met alleen geldige antwoorden: {vraag: [antwoorden]}.
    Een onbekend veld of een verkeerde waarde maakt het hele verzoek ongeldig;
    een ontbrekend veld is gewoon overgeslagen."""
    if not isinstance(data, dict) or set(data) - {"postcode", "groep", "dagen", "leeftijd"}:
        raise Invalid("onbekende velden")
    answers = {}
    postcode = data.get("postcode")
    if postcode not in (None, ""):
        if not isinstance(postcode, str) or not (POSTCODE.match(postcode) or postcode == ABROAD):
            raise Invalid("postcode")
        answers[VisitorCount.Question.POSTCODE] = [postcode]
    group = data.get("groep")
    if group not in (None, ""):
        if group not in GROUPS:
            raise Invalid("groep")
        answers[VisitorCount.Question.GROUP] = [group]
    age = data.get("leeftijd")
    if age not in (None, ""):
        if age not in AGES:
            raise Invalid("leeftijd")
        answers[VisitorCount.Question.AGE] = [age]
    days = data.get("dagen")
    if days not in (None, []):
        if (
            not isinstance(days, list)
            or len(days) > len(day_ids)
            or not all(isinstance(day, int) and not isinstance(day, bool) for day in days)
            or len(set(days)) != len(days)
            or not set(days) <= set(day_ids)
        ):
            raise Invalid("dagen")
        answers[VisitorCount.Question.DAY] = [str(day) for day in sorted(days)]
    return answers


def add(edition, answers):
    """Telt elk antwoord één keer op."""
    for question, values in answers.items():
        for answer in values:
            _increment(edition, question, answer)


def _increment(edition, question, answer):
    rows = VisitorCount.objects.filter(edition=edition, question=question, answer=answer)
    if rows.update(count=F("count") + 1):
        return
    try:
        with transaction.atomic():
            VisitorCount.objects.create(edition=edition, question=question, answer=answer, count=1)
    except IntegrityError:
        # Tegelijk door een ander verzoek aangemaakt.
        rows.update(count=F("count") + 1)


def summary(edition):
    """Voor het beheer: per vraag de antwoorden met aantallen, groot naar klein
    voor postcodes en in vaste volgorde voor de rest."""
    from .content import visible_days

    rows = list(VisitorCount.objects.filter(edition=edition))
    by_question = {}
    for row in rows:
        by_question.setdefault(row.question, {})[row.answer] = row.count
    day_names = {
        str(day.pk): (day.visitor_info.title or day.name) for day in visible_days(edition)
    }
    sections = []
    for question, label in VisitorCount.Question.choices:
        found = by_question.get(question, {})
        if question == VisitorCount.Question.GROUP:
            items = [(value, found.get(value, 0)) for value in GROUPS]
        elif question == VisitorCount.Question.AGE:
            items = [(value, found.get(value, 0)) for value in AGES]
        elif question == VisitorCount.Question.DAY:
            items = [(day_names.get(value, f"Dag {value}"), count) for value, count in found.items()]
        else:
            items = sorted(found.items(), key=lambda item: (-item[1], item[0]))
        total = sum(count for _, count in items)
        top = max([count for _, count in items] or [0])
        sections.append(
            {
                "question": question,
                "label": label,
                "total": total,
                "items": [
                    {"answer": answer, "count": count, "share": round(100 * count / top) if top else 0}
                    for answer, count in items
                ],
            }
        )
    return sections
