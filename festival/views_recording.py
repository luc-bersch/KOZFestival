"""Een vergadering opnemen en laten uitschrijven.

De browser neemt op (festival/static/festival/opname.js) en stuurt het geluid
om de paar seconden in een klein deel hierheen. Na Stoppen schrijft een
achtergrondlus het uit (festival/recordings.py) en komt de tekst onder de
notulen. Het geluid zelf is nergens terug te luisteren of te downloaden.
"""

from django.contrib import messages
from django.core.exceptions import RequestDataTooBig
from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.db.models.functions import Greatest
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from uren.audit import record_event

from . import recordings, transcribe
from .access import org_required
from .models import Meeting, Recording, RecordingPart

State = Recording.State
MIME_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789/;=-. ,")


def _refuse(text, status):
    return JsonResponse({"ok": False, "error": text}, status=status)


@require_POST
@org_required
def recording_start(request, meeting_id):
    """Begint een nieuw stuk opname en geeft het nummer ervan terug."""
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    if not transcribe.enabled():
        return _refuse("Opnemen staat nog niet aan.", 409)
    mime = request.POST.get("mime", "").strip().lower()[:60]
    if not mime.startswith("audio/") or set(mime) - MIME_CHARS:
        return _refuse("Dit soort opname kennen we niet.", 400)
    if meeting.recordings.filter(state__in=(State.READY, State.SENT)).exists():
        return _refuse("De vorige opname wordt nog uitgeschreven. Wacht tot die klaar is.", 409)
    if meeting.recordings.count() >= recordings.MAX_RECORDINGS_PER_MEETING:
        return _refuse("Er staan te veel losse stukken opname bij deze vergadering.", 409)
    recording = Recording.objects.create(meeting=meeting, mime=mime, started_by=request.user)
    record_event("festival.recording_started", target=meeting, details={})
    return JsonResponse({"ok": True, "id": recording.pk})


@require_POST
@org_required
def recording_part(request, meeting_id, recording_id, number):
    """Bewaart één deel. Twee keer hetzelfde deel sturen (na een haperende
    verbinding) bewaart het één keer."""
    get_object_or_404(Recording, pk=recording_id, meeting_id=meeting_id)
    if number >= recordings.MAX_PARTS:
        return _refuse("De opname is te lang.", 413)
    try:
        data = request.body
    except RequestDataTooBig:
        return _refuse("Dit deel is te groot.", 413)
    if not data:
        return _refuse("Leeg deel.", 400)
    if len(data) > recordings.MAX_PART_BYTES:
        return _refuse("Dit deel is te groot.", 413)
    used = Recording.objects.filter(meeting_id=meeting_id).aggregate(total=Sum("size"))["total"] or 0
    if used + len(data) > recordings.MAX_BYTES_PER_MEETING:
        return _refuse("De opname is te groot.", 413)
    raw = request.GET.get("s", "")
    seconds = min(int(raw), 24 * 3600) if raw.isdecimal() and len(raw) <= 6 else 0
    try:
        with transaction.atomic():
            # Op slot tot het deel erin staat: Stoppen wacht daarop, zodat er
            # na het afsluiten niets meer bij komt.
            recording = Recording.objects.select_for_update().filter(pk=recording_id).first()
            if recording is None or recording.state != State.RECORDING:
                return _refuse("Deze opname is al afgesloten.", 409)
            if RecordingPart.objects.filter(recording=recording, number=number).exists():
                return JsonResponse({"ok": True})  # dit deel was er al
            RecordingPart.objects.create(recording=recording, number=number, data=data)
            Recording.objects.filter(pk=recording.pk).update(
                size=F("size") + len(data),
                seconds=Greatest(F("seconds"), seconds),
                changed_at=timezone.now(),
            )
    except IntegrityError:
        pass  # dit deel was er al
    return JsonResponse({"ok": True})


@require_POST
@org_required
def recording_alive(request, meeting_id, recording_id):
    """Een seintje van de browser dat de opname nog loopt, ook in een pauze:
    zo ziet een ander dat er wordt opgenomen en sluit de app hem niet zelf af."""
    updated = Recording.objects.filter(pk=recording_id, meeting_id=meeting_id, state=State.RECORDING).update(
        changed_at=timezone.now()
    )
    if not updated:
        return _refuse("Deze opname is al afgesloten.", 409)
    return JsonResponse({"ok": True})


@require_POST
@org_required
def recording_finish(request, meeting_id):
    """Stoppen: wat is opgenomen gaat naar de uitschrijfdienst."""
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    count = recordings.finish(meeting)
    if count:
        record_event("festival.recording_finished", target=meeting, details={"recordings": count})
        messages.success(
            request,
            "De opname is bewaard en wordt uitgeschreven. De tekst komt vanzelf onder de notulen; "
            "bij een lange vergadering duurt dat een kwartier tot een half uur.",
        )
    else:
        messages.warning(request, "Er is geen geluid opgenomen.")
    if request.GET.get("antwoord") == "kort":
        # Voor het opnamescript: dat laadt de pagina daarna zelf opnieuw.
        return JsonResponse({"ok": True})
    return redirect("festival_meeting", meeting.pk)


@require_POST
@org_required
def recording_retry(request, meeting_id):
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    count = 0
    for recording in meeting.recordings.filter(state=State.FAILED):
        if recording.job_id:
            transcribe.delete(recording.job_id)
        recording.job_id = ""
        recording.upload_url = ""
        recording.attempts = 0
        recording.error = ""
        recording.state = State.READY
        recording.changed_at = timezone.now()
        recording.save(update_fields=["job_id", "upload_url", "attempts", "error", "state", "changed_at"])
        count += 1
    if count:
        record_event("festival.recording_retried", target=meeting, details={"recordings": count})
        messages.success(request, "We proberen het opnieuw.")
    return redirect("festival_meeting", meeting.pk)


@require_POST
@org_required
def recording_discard(request, meeting_id):
    """Gooit weg wat nog niet is uitgeschreven. Wat al tekst is, komt gewoon
    bij de notulen."""
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    count = recordings.discard(meeting)
    if count:
        record_event("festival.recording_discarded", target=meeting, details={"recordings": count})
        messages.success(request, "De opname is weggegooid.")
    return redirect("festival_meeting", meeting.pk)


@require_GET
@org_required
def recording_status(request, meeting_id):
    """Het blokje "wordt uitgeschreven", elke twintig seconden ververst. Is
    het klaar, dan laadt de pagina opnieuw en staat de tekst er."""
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    state = recordings.summary(meeting)
    response = render(request, "festival/_recording_busy.html", {"meeting": meeting, "recording": state})
    if not state["busy"]:
        response["HX-Refresh"] = "true"
    return response
