"""C16 "Vraag het de app": zoeken in besluiten, vergaderingen en taken, en
desgewenst een antwoord in gewone taal (festival/ask.py, festival/ai.py)."""

from django.contrib import messages
from django.shortcuts import render

from uren import rate_limits
from uren.audit import record_event

from . import ai, ask as finder
from .access import org_required

MAX_QUESTION = ai.MAX_QUESTION_CHARS


@org_required
def ask(request):
    """GET ``?q=`` zoekt. POST met ``q`` vraagt daarnaast de AI om een
    antwoord dat alleen steunt op wat er gevonden is."""
    source = request.POST if request.method == "POST" else request.GET
    question = " ".join(source.get("q", "").split())[:MAX_QUESTION]
    results = finder.search(question) if question else []
    answer = None
    if request.method == "POST" and question:
        if not ai.enabled():
            messages.error(request, "De AI-koppeling staat nog niet aan.")
        elif not results:
            messages.info(request, "Er is niets gevonden om de vraag mee te beantwoorden. Probeer andere woorden.")
        elif not rate_limits.hit(rate_limits.AI_CALL, f"account:{request.user.pk}")[0]:
            messages.error(request, "Je hebt de AI dit uur al vaak iets gevraagd. Probeer het later opnieuw.")
        else:
            try:
                answer = ai.answer_question(question, finder.for_ai(results))
            except ai.AIError as error:
                messages.error(request, str(error))
            else:
                # Alleen aantallen: de vraag zelf kan van alles bevatten.
                record_event("festival.question_answered", details={"sources": len(results), "refs": len(answer["refs"])})
                by_ref = {item["ref"]: item for item in results}
                answer["sources"] = [by_ref[ref] for ref in answer["refs"]]
    return render(
        request,
        "festival/ask.html",
        {"question": question, "results": results, "answer": answer, "ai_on": ai.enabled(), "max_question": MAX_QUESTION},
    )
