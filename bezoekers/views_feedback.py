"""Het beheer van de feedback na een dag (bezoekers/feedback.py)."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import no_edition
from uren.audit import record_event

from . import feedback, survey
from .models import Feedback


@org_required
def feedback_page(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    return render(
        request,
        "bezoekers/feedback.html",
        {
            "edition": edition,
            "days": feedback.summary(edition),
            "festival": survey.summary(edition),
            "keep_days": feedback.KEEP_FOR.days,
        },
    )


@require_POST
@org_required
def feedback_delete(request, feedback_id):
    """Een antwoord weghalen, bijvoorbeeld als er toch een naam in staat."""
    answer = get_object_or_404(Feedback, pk=feedback_id, edition=Edition.current())
    record_event("bezoekers.feedback_deleted", target=answer.day, details={"score": answer.score})
    answer.delete()
    messages.success(request, "Het antwoord is weggehaald.")
    return redirect("bezoekers_feedback")
