"""Vergaderingen: notulen bewaren en er besluiten, acties en open punten uit
halen.

De AI-dienst (``festival/ai.py``) doet alleen een voorstel. Wat iemand
aanvinkt en overneemt, gaat door dezelfde controles als een besluit of taak
die je zelf maakt, en houdt een verwijzing naar de vergadering.
"""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from uren import rate_limits
from uren.audit import record_event
from uren.locking import domain_transaction

from . import ai, limits, notify, recordings, transcribe
from .access import org_required, org_users
from .forms import AgendaForm, MeetingForm, OpenPointsForm, ProposedActionForm, ProposedDecisionForm
from .meeting_agenda import draft as meeting_agenda_draft
from .meeting_agenda import open_actions as _open_actions
from .meeting_agenda import previous_with_points as _previous_with_points
from .models import Contact, Decision, Edition, Meeting, Phase, Task
from .shortcuts import NEW_IDS, as_id, no_edition, to_anchor
from .views_tasks import QUICK_WHO, log, people_for

MAX_MEETINGS_PER_EDITION = 300


@org_required
def meetings(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    # Vanaf een contact: het formulier staat open, met dat contact al gekozen.
    contact = Contact.objects.filter(pk=as_id(request.GET.get("contact"))).first()
    initial = {}
    if contact is not None:
        initial = {
            "contact": contact.pk,
            "kind": Meeting.Kind.TALK,
            "title": f"Gesprek met {contact.name}"[:160],
            "held_on": timezone.localdate(),
        }
    form = MeetingForm(request.POST or None, auto_id=NEW_IDS, initial=initial)
    # De agenda maak je met Agenda maken en de samenvatting komt uit het
    # uitlezen; hier alleen notulen.
    del form.fields["agenda"]
    del form.fields["summary"]
    if (
        request.method == "POST"
        and form.is_valid()
        and limits.room_left(
            request, Meeting.objects.filter(edition=edition).count(), MAX_MEETINGS_PER_EDITION, "vergaderingen"
        )
    ):
        meeting = form.save(commit=False)
        meeting.edition = edition
        meeting.created_by = request.user
        meeting.save()
        record_event("festival.meeting_created", target=meeting, details={"chars": len(meeting.transcript)})
        messages.success(request, "Het gesprek is opgeslagen." if meeting.is_talk else "De vergadering is opgeslagen.")
        return redirect("festival_meeting", meeting.pk)
    everything = Meeting.objects.filter(edition=edition).defer("transcript").select_related("contact")
    show = request.GET.get("soort", "")
    if show not in Meeting.Kind.values:
        show = ""
    items = list(everything.filter(kind=show) if show else everything)
    return render(
        request,
        "festival/meetings.html",
        {
            "form": form,
            "open_form": contact is not None,
            "items": items,
            "show": show,
            "filters": (("", "Alles"), (Meeting.Kind.MEETING, "Vergaderingen"), (Meeting.Kind.TALK, "Gesprekken")),
            "last": _previous_with_points(edition),
            "open_actions": _open_actions(edition),
        },
    )


@org_required
def meeting_detail(request, meeting_id):
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    # Twee formulieren op één pagina: alleen het verstuurde krijgt de gegevens,
    # zodat een fout in het ene het andere niet leeg laat lijken.
    posted_points = request.method == "POST" and "punten-open_points" in request.POST
    posted_meeting = request.method == "POST" and not posted_points
    form = MeetingForm(request.POST if posted_meeting else None, instance=meeting, prefix="vergadering")
    points = OpenPointsForm(request.POST if posted_points else None, instance=meeting, prefix="punten")
    if meeting.is_talk:
        points.fields["open_points"].help_text = "Eén punt per regel. Staat bij het volgende gesprek met dit contact bovenaan."
    if request.method == "POST":
        target = points if posted_points else form
        if target.is_valid():
            target.save()
            record_event(
                "festival.meeting_changed",
                target=meeting,
                details={"fields": sorted(target.changed_data)},
            )
            messages.success(request, "Opgeslagen.")
            return redirect("festival_meeting", meeting.pk)
    return render(
        request,
        "festival/meeting_detail.html",
        {
            "meeting": meeting,
            "form": form,
            "points": points,
            "decisions": meeting.decisions.order_by("pk"),
            "actions": meeting.tasks.select_related("assignee").order_by("status", "due_date", "pk"),
            "ai_on": ai.enabled(),
            "record_on": transcribe.enabled(),
            "recording": recordings.summary(meeting),
            "previous": _previous_with_points(meeting.edition, before=meeting),
            "people": people_for(request.user),
            # Intikken hoort bij deze editie; een overleg van vorig jaar is om te lezen.
            "can_add": meeting.edition_id == getattr(Edition.current(), "pk", None),
            "quick_who": request.session.get(QUICK_WHO),
        },
    )


@require_POST
@org_required
def meeting_decision_add(request, meeting_id):
    """Een besluit intikken op de pagina van het overleg zelf: het onderwerp
    en, als je wilt, wat er besloten is."""
    meeting = get_object_or_404(Meeting, pk=meeting_id, edition=Edition.current())
    title = " ".join(request.POST.get("title", "").replace("\x00", "").split())[:160]
    text = request.POST.get("text", "").replace("\x00", "").strip()[: limits.MAX_TEXT]
    if not title:
        messages.error(request, "Typ eerst waar het besluit over gaat.")
    elif Decision.objects.filter(meeting=meeting, title=title).exists():
        messages.info(request, "Dat besluit staat er al.")
    elif limits.room_left(
        request, Decision.objects.filter(edition=meeting.edition).count(), limits.MAX_DECISIONS_PER_EDITION, "besluiten"
    ):
        Decision.objects.create(
            edition=meeting.edition,
            meeting=meeting,
            title=title,
            text=text or title,
            decided_on=meeting.held_on,
            created_by=request.user,
        )
        messages.success(request, f"Besluit genoteerd: {title}")
    return to_anchor("festival_meeting", meeting.pk, "besluiten")


@require_POST
@org_required
def meeting_read(request, meeting_id):
    """Laat de AI-dienst de notulen lezen en toont het voorstel. Er wordt hier
    niets opgeslagen behalve een regel in het auditlog (alleen aantallen)."""
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    if not ai.enabled():
        messages.error(request, "De AI-koppeling staat nog niet aan.")
        return redirect("festival_meeting", meeting.pk)
    if not rate_limits.hit(rate_limits.AI_CALL, f"account:{request.user.pk}")[0]:
        messages.error(request, "Je hebt dit uur al vaak iets laten uitlezen. Probeer het later opnieuw.")
        return redirect("festival_meeting", meeting.pk)
    people = [(user.pk, user.get_full_name() or user.username) for user in org_users()]
    try:
        found = ai.read_minutes(meeting.transcript, meeting.held_on, people)
    except ai.AIError as error:
        messages.error(request, str(error))
        return redirect("festival_meeting", meeting.pk)
    with domain_transaction():
        Meeting.objects.filter(pk=meeting.pk).update(read_at=timezone.now())
        record_event(
            "festival.meeting_read",
            target=meeting,
            details={key: len(value) for key, value in found.items() if key != "summary"},
        )
    if not any(found.values()):
        messages.warning(request, "Er is geen besluit, actie of open punt gevonden.")
        return redirect("festival_meeting", meeting.pk)
    known_decisions = {title.casefold() for title in meeting.decisions.values_list("title", flat=True)}
    known_actions = {title.casefold() for title in meeting.tasks.values_list("title", flat=True)}
    known_points = {line.casefold() for line in meeting.open_point_lines()}
    for item in found["decisions"]:
        item["known"] = item["title"].casefold() in known_decisions
    for item in found["actions"]:
        item["known"] = item["title"].casefold() in known_actions
    points = [{"text": text, "known": text.casefold() in known_points} for text in found["open_points"]]
    return render(
        request,
        "festival/meeting_read.html",
        {
            "meeting": meeting,
            "decisions": found["decisions"],
            "actions": found["actions"],
            "points": points,
            "summary": found["summary"],
            "people": org_users(),
        },
    )


def _picked(request, prefix, limit):
    """De nummers die zijn aangevinkt, zonder rommel."""
    seen = []
    for value in request.POST.getlist(prefix)[:limit]:
        if value.isdecimal() and len(value) <= 3 and value not in seen:
            seen.append(value)
    return seen


@require_POST
@org_required
def meeting_import(request, meeting_id):
    """Neemt over wat is aangevinkt: besluiten, acties (taken onder Vooraf)
    en open punten. Wat er bij deze vergadering al staat (zelfde titel), komt
    er niet nog een keer bij: dubbel versturen of twee keer overnemen maakt
    geen dubbele taken en meldingen."""
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    edition = meeting.edition
    added = {"besluit": 0, "actie": 0, "punt": 0}
    skipped = already = 0

    decision_titles = {t.casefold() for t in meeting.decisions.values_list("title", flat=True)}
    picked = _picked(request, "besluit", ai.MAX_DECISIONS)
    room = limits.MAX_DECISIONS_PER_EDITION - Decision.objects.filter(edition=edition).count()
    if len(picked) > room:
        messages.error(request, "Er passen geen besluiten meer bij in deze editie.")
        picked = picked[: max(room, 0)]
    for index in picked:
        form = ProposedDecisionForm(
            {"title": request.POST.get(f"besluit-{index}-title", ""), "text": request.POST.get(f"besluit-{index}-text", "")}
        )
        if not form.is_valid():
            skipped += 1
            continue
        if form.cleaned_data["title"].casefold() in decision_titles:
            already += 1
            continue
        Decision.objects.create(
            edition=edition,
            meeting=meeting,
            title=form.cleaned_data["title"],
            text=form.cleaned_data["text"],
            decided_on=meeting.held_on,
            created_by=request.user,
        )
        decision_titles.add(form.cleaned_data["title"].casefold())
        added["besluit"] += 1

    task_titles = {t.casefold() for t in meeting.tasks.values_list("title", flat=True)}
    picked = _picked(request, "actie", ai.MAX_ACTIONS)
    room = limits.MAX_TASKS_PER_EDITION - Task.objects.filter(edition=edition).count()
    if len(picked) > room:
        messages.error(request, "Er passen geen taken meer bij in deze editie.")
        picked = picked[: max(room, 0)]
    for index in picked:
        data = {name: request.POST.get(f"actie-{index}-{name}", "") for name in ("title", "assignee", "due_date", "note")}
        form = ProposedActionForm(data, held_on=meeting.held_on)
        if not form.is_valid() and "assignee" in form.errors:
            # Iemand die niet (meer) bij de organisatie hoort: de actie komt
            # er wel, zonder persoon.
            data["assignee"] = ""
            form = ProposedActionForm(data, held_on=meeting.held_on)
        if not form.is_valid():
            skipped += 1
            continue
        clean = form.cleaned_data
        if clean["title"].casefold() in task_titles:
            already += 1
            continue
        note = f"Afgesproken in de vergadering van {meeting.held_on:%d-%m-%Y} ({meeting.title})."
        if clean["note"]:
            note = f"{clean['note']}\n\n{note}"
        task = Task.objects.create(
            edition=edition,
            meeting=meeting,
            phase=Phase.BEFORE,
            title=clean["title"],
            description=note,
            assignee=clean["assignee"],
            due_date=clean["due_date"],
            created_by=request.user,
        )
        log(task, request.user, "Taak aangemaakt uit een vergadering")
        notify.task_assigned(task, request.user)
        task_titles.add(clean["title"].casefold())
        added["actie"] += 1

    lines = meeting.open_point_lines()
    known = {line.casefold() for line in lines}
    for index in _picked(request, "punt", ai.MAX_OPEN_POINTS):
        text = " ".join(request.POST.get(f"punt-{index}", "").split())[:200]
        if not text:
            skipped += 1
        elif text.casefold() in known:
            already += 1
        else:
            lines.append(text)
            known.add(text.casefold())
            added["punt"] += 1
    if added["punt"]:
        combined = "\n".join(lines)
        if len(combined) <= limits.MAX_TEXT:
            meeting.open_points = combined
            meeting.save(update_fields=["open_points"])
        else:
            skipped += added["punt"]
            added["punt"] = 0
            messages.warning(request, "De open punten passen niet meer; ruim er eerst een paar op.")

    summary = 0
    if request.POST.get("samenvatting") == "1":
        text = request.POST.get("samenvatting-tekst", "").replace("\x00", "").replace("\r\n", "\n").strip()
        if len(text) > Meeting.MAX_SUMMARY:
            messages.warning(request, f"De samenvatting is niet overgenomen: hij mag hoogstens {Meeting.MAX_SUMMARY} tekens zijn.")
        elif text:
            if text != meeting.summary:
                meeting.summary = text
                meeting.save(update_fields=["summary"])
            summary = 1

    record_event(
        "festival.meeting_imported",
        target=meeting,
        details={
            "decisions": added["besluit"], "tasks": added["actie"], "open_points": added["punt"], "summary": summary,
        },
    )
    parts = [
        f"{count} {word if count == 1 else plural}"
        for count, word, plural in (
            (added["besluit"], "besluit", "besluiten"),
            (added["actie"], "actie", "acties"),
            (added["punt"], "open punt", "open punten"),
        )
        if count
    ]
    if summary:
        parts.append("de samenvatting")
    if parts:
        messages.success(request, "Overgenomen: " + ", ".join(parts) + ".")
    elif not already:
        messages.warning(request, "Er is niets overgenomen.")
    if already:
        messages.info(request, f"{already} stond{'en' if already != 1 else ''} er al en {'is' if already == 1 else 'zijn'} overgeslagen.")
    if skipped:
        messages.warning(
            request,
            f"{skipped} niet overgenomen: controleer de tekst (niet leeg, niet te lang) en de datum. "
            "Je kunt ze ook zelf toevoegen bij Taken of Besluiten.",
        )
    return redirect("festival_meeting", meeting.pk)


@require_POST
@org_required
def meeting_text_remove(request, meeting_id):
    """De notulen zelf weghalen; besluiten en taken blijven staan."""
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    meeting.transcript = ""
    meeting.save(update_fields=["transcript"])
    record_event("festival.meeting_text_removed", target=meeting, details={})
    messages.success(request, "De notulen zijn verwijderd. Besluiten en acties blijven staan.")
    return redirect("festival_meeting", meeting.pk)


@require_POST
@org_required
def meeting_delete(request, meeting_id):
    """De vergadering weg; besluiten en taken blijven, zonder verwijzing."""
    meeting = get_object_or_404(Meeting, pk=meeting_id)
    # Ook wat er nog van een opname bij de uitschrijfdienst staat.
    recordings.discard(meeting, everything=True)
    record_event(
        "festival.meeting_deleted",
        target=meeting,
        details={"held_on": str(meeting.held_on), "decisions": meeting.decisions.count(), "tasks": meeting.tasks.count()},
    )
    word = "Het gesprek" if meeting.is_talk else "De vergadering"
    meeting.delete()
    messages.success(request, f"{word} is verwijderd. Besluiten en acties blijven staan.")
    return redirect("festival_meetings")


# --- C14: de agenda voor de volgende vergadering --------------------------------


@org_required
def meeting_agenda(request):
    """Zet de agenda klaar uit de open punten, acties en deadlines. Je vult
    hem zelf aan; met de AI-koppeling aan kun je hem laten ordenen (een
    voorstel, nog niet bewaard). Opslaan maakt de nieuwe vergadering."""
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    if request.method == "POST":
        form = AgendaForm(request.POST)
    else:
        form = AgendaForm(initial={"agenda": meeting_agenda_draft(edition)})
    before = ""
    if request.method == "POST" and form.is_valid():
        if request.POST.get("action") == "ai":
            if not ai.enabled():
                messages.error(request, "De AI-koppeling staat nog niet aan.")
            elif not rate_limits.hit(rate_limits.AI_CALL, f"account:{request.user.pk}")[0]:
                messages.error(request, "Je hebt de AI dit uur al vaak iets gevraagd. Probeer het later opnieuw.")
            else:
                try:
                    tidied = ai.tidy_agenda(form.cleaned_data["agenda"])
                except ai.AIError as error:
                    messages.error(request, str(error))
                else:
                    record_event("festival.agenda_tidied", details={"lines": tidied.count("\n") + 1})
                    before = form.cleaned_data["agenda"]
                    data = request.POST.copy()
                    data["agenda"] = tidied
                    form = AgendaForm(data)
                    form.is_valid()
                    messages.info(request, "De AI heeft de agenda geordend. Kijk hem na en vergelijk met je eigen versie hieronder.")
        elif limits.room_left(
            request, Meeting.objects.filter(edition=edition).count(), MAX_MEETINGS_PER_EDITION, "vergaderingen"
        ):
            meeting = Meeting.objects.create(
                edition=edition,
                title=form.cleaned_data["title"],
                held_on=form.cleaned_data["held_on"],
                agenda=form.cleaned_data["agenda"],
                created_by=request.user,
            )
            record_event("festival.meeting_created", target=meeting, details={"chars": 0, "agenda": True})
            messages.success(request, "De agenda staat bij de nieuwe vergadering.")
            return redirect("festival_meeting", meeting.pk)
    return render(request, "festival/meeting_agenda.html", {"form": form, "ai_on": ai.enabled(), "before": before})
