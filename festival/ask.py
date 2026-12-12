"""C16 "Vraag het de app": zoeken in besluiten, vergaderingen en taken.

Eerst gewoon zoeken (PostgreSQL, Nederlandse woordstammen: "vuurwerk" vindt
ook "vuurwerkshow"), over alle edities, met de editie bij elk resultaat. Er
staat een GIN-index op dezelfde uitdrukking (festival/models.py), dus ook met
veel lange notulen blijft dit snel. Riderregels (``Task.act``) horen bij Bands
en doen niet mee. Met de AI-koppeling aan kan iemand daarna een antwoord in
gewone taal vragen; dat steunt alleen op wat hier gevonden is
(``ai.answer_question``) en noemt de bronnen.
"""

import re
from functools import reduce
from operator import or_

from django.contrib.postgres.search import SearchQuery, SearchRank
from django.db.models import Q
from django.urls import reverse

from .models import (
    Decision,
    Meeting,
    Task,
    decision_search_vector,
    meeting_search_vector,
    task_search_vector,
)

MAX_PER_KIND = 8
# Zoveel per soort gaan er hoogstens naar de AI, om en om.
AI_PER_KIND = {"besluit": 5, "vergadering": 4, "taak": 3}
SNIPPET = 220
# Lengte van de woorden voor het letterlijk zoeken als de woordstam niets vindt.
LITERAL_MIN = 4
# Lange woorden lijken vaak alleen in het begin op elkaar ("besluit",
# "besloten"); zoveel letters vergelijkt het knipsel.
STEM = 5
# Woorden die in een vraag staan maar niets zeggen over het onderwerp.
STOP = {
    "wat", "wie", "waar", "wanneer", "hoe", "waarom", "welke", "hebben", "heeft", "hadden", "we", "wij",
    "over", "het", "de", "een", "is", "zijn", "was", "er", "van", "voor", "met", "en", "of", "in", "op",
    "aan", "bij", "dat", "die", "dit", "ook", "nog", "al", "besloten", "afgesproken", "gezegd", "ik", "je",
    "naar", "deze", "om", "te", "toe", "uit", "dan", "als", "maar", "kan", "moet", "wordt", "worden",
}
# Een rang telt de lengte van de tekst mee (1) en blijft tussen 0 en 1 (32):
# lange notulen staan dan niet vanzelf bovenaan.
NORMALIZATION = 1 | 32


def words(question):
    found = re.findall(r"[\wÀ-ÿ'-]+", (question or "").lower())
    # Een streepje of aanhalingsteken vooraan betekent bij websearch "niet".
    found = [word.strip("-'") for word in found]
    return [word for word in found if len(word) > 1 and word not in STOP][:8]


def _query(terms):
    return reduce(or_, (SearchQuery(term, config="dutch", search_type="plain") for term in terms))


def snippet(text, terms):
    """Een stukje tekst rond het eerste gevonden woord, zonder opmaak."""
    text = " ".join((text or "").split())
    lowered = text.lower()
    hits = [at for at in (lowered.find(term[:STEM]) for term in terms) if at >= 0]
    start = max(0, min(hits) - SNIPPET // 3) if hits else 0
    piece = text[start:start + SNIPPET]
    return ("…" if start else "") + piece + ("…" if start + SNIPPET < len(text) else "")


def _ranked(queryset, vector, query, terms, title_fields):
    found = list(
        queryset.annotate(search=vector)
        .filter(search=query)
        .annotate(rank=SearchRank(vector, query, normalization=NORMALIZATION))
        .order_by("-rank")[:MAX_PER_KIND]
    )
    if found:
        return found
    # Geen woordstam gevonden (een naam, een afkorting): dan letterlijk in de
    # titels, met woorden die lang genoeg zijn om iets te betekenen.
    long_terms = [term for term in terms if len(term) >= LITERAL_MIN]
    if not long_terms:
        return []
    match = reduce(or_, (Q(**{f"{field}__icontains": term}) for term in long_terms for field in title_fields))
    return list(queryset.filter(match)[:MAX_PER_KIND])


def search(question):
    """Geeft een lijst bronnen terug, de beste eerst per soort. Elke bron is
    een dict met ``ref``, ``kind``, ``edition``, ``title``, ``date``,
    ``snippet``, ``url`` en ``text`` (de tekst die eventueel naar de AI gaat)."""
    terms = words(question)
    if not terms:
        return []
    query = _query(terms)
    results = []
    for decision in _ranked(
        Decision.objects.select_related("edition"), decision_search_vector(), query, terms, ("title",)
    ):
        results.append({
            "ref": f"B{decision.pk}", "kind": "besluit", "edition": decision.edition.name,
            "title": decision.title, "date": decision.decided_on,
            "snippet": snippet(decision.text, terms), "text": decision.text,
            "url": reverse("festival_decision_edit", args=[decision.pk]),
        })
    for meeting in _ranked(
        Meeting.objects.select_related("edition"), meeting_search_vector(), query, terms, ("title", "open_points")
    ):
        body = "\n".join(part for part in (meeting.open_points, meeting.agenda, meeting.transcript) if part)
        results.append({
            "ref": f"V{meeting.pk}", "kind": "vergadering", "edition": meeting.edition.name,
            "title": meeting.title, "date": meeting.held_on,
            "snippet": snippet(body, terms), "text": _around(meeting, terms),
            "url": reverse("festival_meeting", args=[meeting.pk]),
        })
    for task in _ranked(
        Task.objects.filter(act__isnull=True).select_related("edition"), task_search_vector(), query, terms, ("title",)
    ):
        results.append({
            "ref": f"T{task.pk}", "kind": "taak", "edition": task.edition.name,
            "title": task.title, "date": task.due_date,
            "snippet": snippet(task.description, terms) if task.description else task.get_status_display(),
            "text": f"Status: {task.get_status_display()}. {task.description}",
            "url": reverse("festival_task", args=[task.pk]),
        })
    return results


def for_ai(results):
    """Om en om per soort, met een maximum per soort: zo komen ook taken bij
    de AI als er veel besluiten en vergaderingen zijn gevonden."""
    by_kind = {kind: [item for item in results if item["kind"] == kind][:limit] for kind, limit in AI_PER_KIND.items()}
    picked = []
    for index in range(max((len(items) for items in by_kind.values()), default=0)):
        for items in by_kind.values():
            if index < len(items):
                picked.append(items[index])
    return picked


def _around(meeting, terms, size=3000):
    """Voor de AI: de open punten en agenda, en uit lange notulen alleen de
    stukken rond de gevonden woorden. Staat het woord er niet letterlijk in,
    dan gaan er geen willekeurige notulen mee."""
    head = "\n".join(part for part in (meeting.open_points, meeting.agenda) if part)
    text = meeting.transcript or ""
    if len(text) <= size:
        return "\n".join(part for part in (head, text) if part)[: size * 2]
    lowered = text.lower()
    pieces = []
    for term in terms:
        at = lowered.find(term[:STEM])
        if at >= 0:
            pieces.append(text[max(0, at - 500):at + 500])
    return "\n…\n".join(part for part in (head, *pieces) if part)[: size * 2]
