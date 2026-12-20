"""Opnames van vergaderingen: van losse delen geluid naar tekst bij de notulen.

De schermen (festival/views_recording.py) bewaren alleen de delen. Deze module
doet de rest, aangeroepen door de lus ``festival_opnames``:

1. een stuk dat klaar is gaat naar de uitschrijfdienst (festival/transcribe.py);
2. is de dienst klaar, dan komt de tekst hier te staan en gaat het geluid weg;
3. zijn alle stukken van een vergadering uitgeschreven, dan komt de tekst
   onder de notulen en verdwijnen de stukken, ook bij de dienst.

Het auditlog krijgt alleen aantallen, nooit tekst of namen.
"""

from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Length
from django.utils import timezone

from uren.audit import record_event

from . import transcribe
from .models import Meeting, Recording, RecordingPart

State = Recording.State

MAX_PART_BYTES = 900 * 1024
MAX_BYTES_PER_MEETING = 600 * 1024 * 1024
MAX_PARTS = 6000
MAX_RECORDINGS_PER_MEETING = 30
# Wie vergeet op Stoppen te tikken (of wiens telefoon uitviel): na zo lang
# zonder nieuw deel schrijven we uit wat er is.
FORGOTTEN_AFTER = timedelta(hours=6)
# Een mislukt stuk blijft zo lang staan om het opnieuw te proberen.
FAILED_KEPT = timedelta(days=14)
# Zo vaak mag versturen mislukken voordat het stuk op Mislukt gaat (de lus
# draait elke twintig seconden: ruim een kwartier storing).
MAX_ATTEMPTS = 50
# Een opname waar zo kort geleden nog een deel bij kwam, loopt nu.
LIVE_WITHIN = timedelta(minutes=2)
UPLOAD_BLOCK = 200


def active_states():
    """Zolang een stuk zo staat, wachten de notulen nog op tekst."""
    return (State.RECORDING, State.READY, State.SENT)


def length(seconds):
    """"1 u 12 min", voor op het scherm."""
    minutes = max(round(seconds / 60), 1)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} u {minutes % 60:02d} min"


def summary(meeting, now=None):
    """Wat het scherm over de opname van deze vergadering moet weten."""
    now = now or timezone.now()
    items = list(meeting.recordings.select_related("started_by"))
    by = {state: [item for item in items if item.state == state] for state in State.values}
    waiting = by[State.RECORDING]
    live = [item for item in waiting if now - item.changed_at < LIVE_WITHIN]
    return {
        "waiting": waiting,
        "waiting_length": length(sum(item.seconds for item in waiting)),
        # Iemand neemt op dit moment op (op dit of een ander toestel).
        "live": bool(live),
        "live_by": (live[-1].started_by.get_full_name() or "") if live and live[-1].started_by else "",
        "busy": bool(by[State.READY] or by[State.SENT]),
        "failed": by[State.FAILED],
        "any": bool(items),
    }


def _parts(recording):
    """De delen op volgorde, in blokken zodat niet alles tegelijk in het
    geheugen staat."""
    numbers = list(recording.parts.order_by("number").values_list("number", flat=True))
    for at in range(0, len(numbers), UPLOAD_BLOCK):
        block = numbers[at : at + UPLOAD_BLOCK]
        for part in recording.parts.filter(number__in=block).order_by("number"):
            yield bytes(part.data)


def finish(meeting):
    """Stoppen: alles wat is opgenomen mag uitgeschreven worden. Een stuk
    zonder geluid verdwijnt. Geeft het aantal stukken terug."""
    count = 0
    with transaction.atomic():
        # Het slot wacht op een deel dat nog onderweg is (views_recording.py).
        for recording in meeting.recordings.select_for_update().filter(state=State.RECORDING):
            if recording.size:
                recording.state = State.READY
                recording.changed_at = timezone.now()
                recording.save(update_fields=["state", "changed_at"])
                count += 1
            else:
                recording.delete()
    return count


def discard(meeting, everything=False):
    """Gooit weg wat nog niet is uitgeschreven, ook bij de dienst. Wat al
    tekst is, blijft en komt bij de notulen; behalve met ``everything`` (de
    vergadering zelf gaat weg)."""
    count = 0
    items = meeting.recordings.all() if everything else meeting.recordings.exclude(state=State.DONE)
    for recording in items:
        if recording.job_id:
            transcribe.delete(recording.job_id)
        recording.delete()
        count += 1
    return count


def _fail(recording, message):
    Recording.objects.filter(pk=recording.pk).update(
        state=State.FAILED, error=str(message)[:200], changed_at=timezone.now()
    )


def _send(recording):
    """Stuurt het geluid (één keer) en geeft de opdracht. Geeft terug of de
    opdracht loopt."""
    try:
        if not recording.upload_url:
            size = recording.parts.aggregate(total=Sum(Length("data")))["total"] or 0
            if not size:
                _fail(recording, "Er zit geen geluid in dit stuk.")
                return False
            recording.upload_url = transcribe.upload(_parts(recording), size)
            Recording.objects.filter(pk=recording.pk).update(upload_url=recording.upload_url)
        job = transcribe.start(recording.upload_url)
    except transcribe.TranscribeError as error:
        # Een storing van even: de volgende ronde opnieuw. Blijft het mislukken,
        # dan ziet de organisatie het en kan ze het zelf opnieuw proberen.
        if error.permanent or recording.attempts + 1 >= MAX_ATTEMPTS:
            _fail(recording, error)
        else:
            Recording.objects.filter(pk=recording.pk).update(attempts=recording.attempts + 1)
        return False
    saved = Recording.objects.filter(pk=recording.pk, state=State.READY).update(
        job_id=job, state=State.SENT, changed_at=timezone.now()
    )
    if not saved:
        # Intussen weggegooid: dan mag er bij de dienst ook niets blijven staan.
        transcribe.delete(job)
        return False
    return True


def _collect(recording):
    try:
        state, text = transcribe.fetch(recording.job_id)
    except transcribe.TranscribeError as error:
        if error.permanent:
            _fail(recording, error)
        return False
    if state == transcribe.BUSY:
        return False
    if state == transcribe.FAILED:
        _fail(recording, "De dienst kon dit stuk niet uitschrijven. Probeer het opnieuw.")
        return False
    with transaction.atomic():
        saved = Recording.objects.filter(pk=recording.pk, state=State.SENT).update(
            text=text, state=State.DONE, changed_at=timezone.now()
        )
        if saved:
            RecordingPart.objects.filter(recording=recording).delete()
    return bool(saved)


def _pages(text, room):
    """Knipt de tekst op alinea's in stukken: het eerste hoogstens ``room``
    tekens, de volgende hoogstens ``Meeting.MAX_TEXT``."""
    pages, page = [], ""
    for paragraph in text.split("\n\n"):
        limit = room if not pages else Meeting.MAX_TEXT
        while len(paragraph) > Meeting.MAX_TEXT:
            # Eén alinea die nergens past (komt in de praktijk niet voor).
            paragraph, extra = paragraph[: Meeting.MAX_TEXT], paragraph[Meeting.MAX_TEXT :]
            pages.append(page)
            pages.append(paragraph)
            page, paragraph = "", extra
            limit = Meeting.MAX_TEXT
        joined = f"{page}\n\n{paragraph}" if page else paragraph
        if len(joined) <= limit:
            page = joined
        else:
            pages.append(page)
            page = paragraph
    pages.append(page)
    return pages


def _merge(meeting):
    """Zet de tekst van de uitgeschreven stukken onder de notulen en ruimt op.
    Past het niet (een vergadering van meer dan zes uur), dan komt de rest in
    een vervolgvergadering: er gaat geen tekst verloren."""
    done = list(meeting.recordings.filter(state=State.DONE))
    texts = [item.text.strip() for item in done if item.text.strip()]
    seconds = sum(item.seconds for item in done)
    extra = 0
    with transaction.atomic():
        fresh = Meeting.objects.select_for_update().get(pk=meeting.pk)
        if texts:
            block = f"Uitgeschreven opname ({length(seconds)})\n\n" + "\n\n".join(texts)
            before = fresh.transcript.rstrip()
            room = Meeting.MAX_TEXT - len(before) - 2 if before else Meeting.MAX_TEXT
            first, *rest = _pages(block, max(room, 0))
            fresh.transcript = f"{before}\n\n{first}".strip() if first else before
            fresh.save(update_fields=["transcript"])
            for index, page in enumerate((page for page in rest if page), start=2):
                Meeting.objects.create(
                    edition=fresh.edition,
                    title=f"{fresh.title[:105]} (vervolg {index})",
                    held_on=fresh.held_on,
                    transcript=page,
                    created_by=fresh.created_by,
                )
                extra += 1
        jobs = [item.job_id for item in done if item.job_id]
        Recording.objects.filter(pk__in=[item.pk for item in done]).delete()
        record_event(
            "festival.meeting_transcribed",
            target=fresh,
            details={
                "recordings": len(done),
                "minutes": seconds // 60,
                "chars": sum(len(t) for t in texts),
                "extra_meetings": extra,
            },
        )
    for job in jobs:
        transcribe.delete(job)
    return bool(texts)


def process(now=None):
    """Eén ronde van de lus. Geeft terug wat er gebeurde, in aantallen."""
    now = now or timezone.now()
    result = {"sent": 0, "collected": 0, "merged": 0, "forgotten": 0, "expired": 0}
    if not transcribe.enabled():
        return result
    result["forgotten"] = Recording.objects.filter(
        state=State.RECORDING, size__gt=0, changed_at__lt=now - FORGOTTEN_AFTER
    ).update(state=State.READY, changed_at=now)
    Recording.objects.filter(state=State.RECORDING, size=0, changed_at__lt=now - FORGOTTEN_AFTER).delete()
    for recording in Recording.objects.filter(state=State.FAILED, changed_at__lt=now - FAILED_KEPT):
        if recording.job_id:
            transcribe.delete(recording.job_id)
        recording.delete()
        result["expired"] += 1
    for recording in Recording.objects.filter(state=State.READY):
        result["sent"] += _send(recording)
    for recording in Recording.objects.filter(state=State.SENT):
        result["collected"] += _collect(recording)
    # Een mislukt stuk houdt de rest niet tegen: wat tekst is, komt erbij.
    ready = (
        Meeting.objects.filter(recordings__state=State.DONE)
        .exclude(recordings__state__in=active_states())
        .distinct()
    )
    for meeting in ready:
        result["merged"] += _merge(meeting)
    return result
