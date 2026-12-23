"""Jaarlijkse taken gaan vanzelf mee naar de volgende editie.

Een taak met ``yearly`` wordt bij een nieuwe editie overgenomen: titel,
toelichting, categorie, verantwoordelijke, prioriteit, stappen (weer open) en
bijlagen. Reacties en het logboek blijven bij het oude jaar.

De deadline schuift mee met het festival. Hemelvaart valt elk jaar anders, dus
"twee weken voor het festival" is niet "dezelfde datum een jaar later". Zodra
beide edities een showdag hebben, schuift de deadline met het verschil tussen
de eerste showdagen. Tot die tijd staat hij voorlopig een jaar verder.
"""

from dataclasses import dataclass
from datetime import date

from django.db import transaction

from .models import (
    BuildAttachment,
    BuildItem,
    BuildList,
    EventDay,
    Subtask,
    Task,
    TaskAttachment,
    TaskEvent,
)


def anchor(edition):
    """De eerste showdag van een editie, of None zolang die er niet is."""
    return (
        EventDay.objects.filter(edition=edition, kind=EventDay.Kind.SHOW)
        .order_by("date")
        .values_list("date", flat=True)
        .first()
    )


def _a_year_later(day):
    try:
        return day.replace(year=day.year + 1)
    except ValueError:  # 29 februari
        return date(day.year + 1, 2, 28)


def _shifted(source, target_anchor):
    """(nieuwe deadline, nog voorlopig?) voor een overgenomen taak."""
    if source.due_date is None:
        return None, False
    source_anchor = anchor(source.edition)
    if source_anchor and target_anchor:
        return source.due_date + (target_anchor - source_anchor), False
    return _a_year_later(source.due_date), True


def pending_yearly(edition):
    """Jaarlijkse taken uit andere edities die nog niet zijn overgenomen. Wat
    al eens is overgenomen telt niet meer mee, ook als de kopie daarna is
    verwijderd: verwijderd is verwijderd."""
    return (
        Task.objects.filter(yearly=True, carried_over=False, copies__isnull=True)
        .exclude(edition=edition)
        .select_related("edition", "event_day")
    )


@transaction.atomic
def copy_yearly_tasks(edition, actor=None):
    """Neemt alle openstaande jaarlijkse taken over in ``edition``.

    Idempotent: een taak die al een opvolger heeft, wordt niet nog eens
    overgenomen. Geeft het aantal nieuwe taken terug.
    """
    target_anchor = anchor(edition)
    days = {day.name.casefold(): day for day in edition.days.all()}
    count = 0
    for source in pending_yearly(edition):
        due_date, pending = _shifted(source, target_anchor)
        copy = Task.objects.create(
            edition=edition,
            title=source.title,
            phase=source.phase,
            description=source.description,
            category=source.category,
            task_list=source.task_list,
            assignee=source.assignee,
            contact=source.contact,
            priority=source.priority,
            yearly=True,
            source_task=source,
            due_date=due_date,
            due_shift_pending=pending,
            due_auto=due_date,
            event_day=days.get(source.event_day.name.casefold()) if source.event_day else None,
            created_by=actor,
        )
        Subtask.objects.bulk_create(
            Subtask(task=copy, title=step.title, position=step.position)
            for step in source.subtasks.all()
        )
        for attachment in source.attachments.all():
            TaskAttachment.objects.create(
                task=copy,
                kind=attachment.kind,
                name=attachment.name,
                data=bytes(attachment.data),
                thumbnail=bytes(attachment.thumbnail),
                size=attachment.size,
                uploaded_by=attachment.uploaded_by,
            )
        TaskEvent.objects.create(
            task=copy,
            actor=actor,
            kind=TaskEvent.Kind.CHANGE,
            text=f"Jaarlijkse taak, overgenomen uit {source.edition}",
        )
        source.carried_over = True
        source.save(update_fields=["carried_over"])
        count += 1
    return count


def pending_build_lists(edition):
    """Opbouwlijsten uit andere edities die nog nergens zijn overgenomen."""
    return (
        BuildList.objects.filter(yearly=True, carried_over=False, copies__isnull=True)
        .exclude(edition=edition)
        .select_related("edition", "event_day")
    )


@transaction.atomic
def copy_yearly_build_lists(edition, actor=None):
    """Zet de opbouwlijsten van vorig jaar klaar in ``edition``: dezelfde
    regels, allemaal weer open, met de foto's van hoe het hoort."""
    days = {day.name.casefold(): day for day in edition.days.all()}
    count = 0
    for source in pending_build_lists(edition):
        copy = BuildList.objects.create(
            edition=edition,
            title=source.title,
            kind=source.kind,
            description=source.description,
            lead=source.lead,
            yearly=True,
            source_list=source,
            event_day=days.get(source.event_day.name.casefold()) if source.event_day else None,
            created_by=actor,
        )
        BuildItem.objects.bulk_create(
            BuildItem(
                build_list=copy,
                kind=item.kind,
                text=item.text,
                amount=item.amount,
                note=item.note,
                position=item.position,
            )
            for item in source.items.all()
        )
        for attachment in source.attachments.all():
            BuildAttachment.objects.create(
                build_list=copy,
                kind=attachment.kind,
                name=attachment.name,
                data=bytes(attachment.data),
                thumbnail=bytes(attachment.thumbnail),
                size=attachment.size,
                uploaded_by=attachment.uploaded_by,
            )
        source.carried_over = True
        source.save(update_fields=["carried_over"])
        count += 1
    return count


@dataclass(frozen=True)
class Copied:
    tasks: int
    build_lists: int

    @property
    def total(self):
        return self.tasks + self.build_lists

    @property
    def sentence(self):
        parts = []
        if self.tasks:
            parts.append(f"{self.tasks} jaarlijkse ta{'ak' if self.tasks == 1 else 'ken'}")
        if self.build_lists:
            parts.append(
                f"{self.build_lists} checklist{'' if self.build_lists == 1 else 's'}"
            )
        return f"{' en '.join(parts)} overgenomen." if parts else ""


def copy_yearly(edition, actor=None):
    """Alles wat elk jaar terugkomt naar ``edition``: taken en opbouwlijsten."""
    return Copied(
        tasks=copy_yearly_tasks(edition, actor),
        build_lists=copy_yearly_build_lists(edition, actor),
    )


def pending_yearly_count(edition):
    return pending_yearly(edition).count() + pending_build_lists(edition).count()


def day_added(day):
    """Werkt overgenomen taken bij zodra de nieuwe editie een dag krijgt.

    Koppelt taken en opbouwlijsten aan de dag met dezelfde naam als vorig
    jaar, en zet voorlopige deadlines definitief zodra de eerste showdag
    bekend is. Een deadline die iemand intussen zelf heeft aangepast, blijft
    staan.
    """
    edition = day.edition
    BuildList.objects.filter(
        edition=edition,
        event_day__isnull=True,
        source_list__event_day__name__iexact=day.name,
    ).update(event_day=day)
    linked = Task.objects.filter(
        edition=edition,
        event_day__isnull=True,
        source_task__event_day__name__iexact=day.name,
    ).update(event_day=day)

    return {"gekoppeld": linked, "verschoven": refresh_deadlines(edition)}


def refresh_deadlines(edition):
    """Rekent de deadlines van overgenomen taken opnieuw uit.

    Nodig telkens als de showdagen van de editie veranderen: een dag erbij,
    een datum verbeterd, een dag weg. Wie eerst zaterdag invoert en daarna
    vrijdag, krijgt zo toch deadlines die op vrijdag zijn afgestemd. Een
    deadline die iemand zelf heeft aangepast (hij wijkt af van wat de app het
    laatst uitrekende) blijft staan. Geeft terug hoeveel deadlines verschoven.
    """
    target_anchor = anchor(edition)
    anchors = {}
    shifted = 0
    tasks = Task.objects.filter(edition=edition, source_task__isnull=False).select_related(
        "source_task__edition"
    )
    for task in tasks:
        source = task.source_task
        if source.due_date is None:
            continue
        # Taken van vóór dit veld: voorlopig en nog precies een jaar verder.
        legacy = (
            task.due_auto is None
            and task.due_shift_pending
            and task.due_date == _a_year_later(source.due_date)
        )
        if task.due_date != task.due_auto and not legacy:
            if task.due_shift_pending:
                task.due_shift_pending = False
                task.save(update_fields=["due_shift_pending"])
            continue
        if source.edition_id not in anchors:
            anchors[source.edition_id] = anchor(source.edition)
        source_anchor = anchors[source.edition_id]
        if source_anchor and target_anchor:
            due_date, pending = source.due_date + (target_anchor - source_anchor), False
        else:
            due_date, pending = _a_year_later(source.due_date), True
        if (due_date, pending, due_date) == (task.due_date, task.due_shift_pending, task.due_auto):
            continue
        shifted += task.due_date != due_date
        task.due_date = task.due_auto = due_date
        task.due_shift_pending = pending
        task.save(update_fields=["due_date", "due_auto", "due_shift_pending"])
    return shifted
