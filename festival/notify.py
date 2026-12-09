"""Meldingen over taken.

Gebruikt de meldingen van de urenmodule (``uren.push.notify``): de melding
staat altijd in de app en wekt het toestel als iemand pushberichten aan heeft.
"""

from datetime import timedelta

from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from uren.push import notify

from .access import is_org_member, org_users
from .models import Phase, Task

KIND = "festival_taak"
F_DUE = F("due_date")
SOON_DAYS = 2


def _send(task, user, title, body):
    # Wie niet meer bij de organisatie hoort, krijgt ook geen titels of
    # reacties meer toegestuurd van taken die nog op zijn naam staan.
    if user is None or not is_org_member(user):
        return None
    return notify(
        user,
        kind=KIND,
        title=title[:120],
        body=body[:300],
        url=reverse("festival_task", args=[task.pk]),
    )


def task_assigned(task, actor):
    """Iemand kreeg een taak. Wie zichzelf een taak geeft, hoort niets."""
    if task.assignee_id and task.assignee_id != getattr(actor, "pk", None):
        due = f" Klaar vóór {task.due_date:%d-%m-%Y}." if task.due_date else ""
        return _send(
            task,
            task.assignee,
            "Nieuwe taak voor jou",
            f"{actor} gaf je: {task.title}.{due}",
        )
    return None


def task_commented(task, actor, text):
    """Een reactie gaat naar de verantwoordelijke en naar wie de taak maakte."""
    sent = []
    for user in {task.assignee, task.created_by}:
        if user is not None and user.pk != getattr(actor, "pk", None):
            sent.append(_send(task, user, f"Reactie op: {task.title}", f"{actor}: {text}"))
    return [item for item in sent if item]


def send_reminders(today=None):
    """Herinnert aan taken die bijna of al te laat zijn. Eén keer per deadline.

    Bedoeld om elk uur of elke dag te draaien (beheercommando
    ``festival_herinneringen``); hoe vaak maakt niet uit.
    """
    today = today or timezone.localdate()
    open_tasks = (
        Task.objects.exclude(status=Task.Status.DONE)
        .filter(assignee__isnull=False, due_date__isnull=False, edition__is_current=True)
        .select_related("assignee")
    )
    late = soon = 0
    for task in open_tasks.filter(due_date__lt=today).exclude(reminded_late_for=F_DUE):
        if not _send(task, task.assignee, "Taak is te laat", f"{task.title} had op {task.due_date:%d-%m-%Y} klaar moeten zijn."):
            # Niets verstuurd (de persoon hoort niet meer bij de organisatie):
            # dan is er ook niet herinnerd.
            continue
        task.reminded_late_for = task.due_date
        task.save(update_fields=["reminded_late_for"])
        late += 1
    window = today + timedelta(days=SOON_DAYS)
    for task in open_tasks.filter(due_date__gte=today, due_date__lte=window).exclude(reminded_soon_for=F_DUE):
        when = "vandaag" if task.due_date == today else f"op {task.due_date:%d-%m-%Y}"
        if not _send(task, task.assignee, "Taak moet bijna klaar zijn", f"{task.title} moet {when} klaar zijn."):
            continue
        task.reminded_soon_for = task.due_date
        task.save(update_fields=["reminded_soon_for"])
        soon += 1
    everyone = _remind_everyone(today, window)
    return {"te_laat": late, "bijna": soon, "zonder_eigenaar": everyone}


def _remind_everyone(today, window):
    """Een taak voor na afloop zonder eigenaar mag niet stil blijven liggen:
    dan krijgt de hele organisatie de herinnering. Ook één keer per deadline."""
    loose = Task.objects.exclude(status=Task.Status.DONE).filter(
        assignee__isnull=True,
        due_date__isnull=False,
        edition__is_current=True,
        phase=Phase.AFTER,
        act__isnull=True,
    )
    people = None
    count = 0
    for task in loose.filter(due_date__lte=window):
        late = task.due_date < today
        field = "reminded_late_for" if late else "reminded_soon_for"
        if getattr(task, field) == task.due_date:
            continue
        if people is None:
            people = list(org_users())
        if late:
            title, body = "Taak na afloop is te laat", f"{task.title} had op {task.due_date:%d-%m-%Y} klaar moeten zijn. Niemand heeft hem nog opgepakt."
        else:
            when = "vandaag" if task.due_date == today else f"op {task.due_date:%d-%m-%Y}"
            title, body = "Taak na afloop moet bijna klaar zijn", f"{task.title} moet {when} klaar zijn. Niemand heeft hem nog opgepakt."
        if not [sent for sent in (_send(task, user, title, body) for user in people) if sent]:
            continue
        setattr(task, field, task.due_date)
        task.save(update_fields=[field])
        count += 1
    return count

