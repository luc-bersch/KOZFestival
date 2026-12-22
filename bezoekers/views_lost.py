"""Het beheer van de verloren en gevonden voorwerpen (bezoekers/lost.py).

De meldingen bevatten een naam en een telefoonnummer of e-mailadres. Ze staan
alleen hier; in het auditlog komt wat er gebeurde, nooit wat er in stond.
"""

from urllib.parse import quote

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import no_edition
from uren.audit import record_event

from . import lost
from .forms import LostNoteForm, LostReportForm
from .models import LostReport


def _contact_link(contact):
    """Een tik om te bellen of te mailen, als het er zo uitziet."""
    if "@" in contact and " " not in contact:
        # Alleen het adres: geen ?cc= of &body= die iemand erachter plakte.
        return f"mailto:{quote(contact, safe='@+')}"
    digits = "".join(char for char in contact if char.isdigit() or char == "+")
    return f"tel:{digits}" if len(digits) >= 6 else ""


@org_required
def lost_page(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    form = LostReportForm(request.POST or None, prefix="melding")
    if request.method == "POST" and form.is_valid():
        if LostReport.objects.filter(edition=edition).count() >= lost.MAX_TOTAL:
            form.add_error(None, "De lijst is vol. Haal eerst oude meldingen weg.")
        else:
            report = form.save(commit=False)
            report.edition = edition
            report.save()
            record_event("bezoekers.lost_added", target=report, details={"kind": report.kind})
            messages.success(request, "De melding staat op de lijst.")
            return redirect("bezoekers_lost")
    if request.method == "POST":
        messages.error(request, "Niet genoteerd. Kijk bij Zelf noteren wat er nog moet.")
    reports = list(LostReport.objects.filter(edition=edition).select_related("handled_by"))
    for report in reports:
        report.contact_link = _contact_link(report.contact)
    waiting = [report for report in reports if not report.handled_at]
    return render(
        request,
        "bezoekers/lost.html",
        {
            "edition": edition,
            "form": form,
            "groups": [
                {"title": "Verloren", "empty": "Niemand mist iets.", "reports": [r for r in waiting if r.kind == LostReport.Kind.LOST]},
                {"title": "Gevonden", "empty": "Niets dat op zijn eigenaar wacht.", "reports": [r for r in waiting if r.kind == LostReport.Kind.FOUND]},
            ],
            "handled": [report for report in reports if report.handled_at],
            "is_open": lost.is_open(edition),
            "keep_days": lost.KEEP_FOR.days,
        },
    )


@require_POST
@org_required
def lost_handle(request, report_id):
    """Afgehandeld zetten (met een korte notitie) of weer terugzetten."""
    report = get_object_or_404(LostReport, pk=report_id, edition=Edition.current())
    form = LostNoteForm(request.POST, instance=report)
    if not form.is_valid():
        messages.error(request, "De notitie is te lang (hoogstens 200 tekens). Er is niets veranderd.")
        return redirect("bezoekers_lost")
    form.save(commit=False)
    # Zonder keuze (Enter in het notitieveld, of Notitie bewaren) blijft de
    # melding waar hij staat.
    choice = request.POST.get("handled")
    if choice in {"0", "1"}:
        done = choice == "1"
        report.handled_at = timezone.now() if done else None
        report.handled_by = request.user if done else None
    report.save()
    if choice in {"0", "1"}:
        record_event("bezoekers.lost_handled", target=report, details={"kind": report.kind, "handled": done})
        messages.success(request, "Afgehandeld." if done else "De melding staat weer open.")
    else:
        messages.success(request, "De notitie is bewaard.")
    return redirect("bezoekers_lost")


@require_POST
@org_required
def lost_delete(request, report_id):
    report = get_object_or_404(LostReport, pk=report_id, edition=Edition.current())
    record_event("bezoekers.lost_deleted", target=report, details={"kind": report.kind})
    report.delete()
    messages.success(request, "De melding is weggehaald.")
    return redirect("bezoekers_lost")
