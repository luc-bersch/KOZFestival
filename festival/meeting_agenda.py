"""C14: de agenda voor de volgende vergadering klaarzetten.

Zonder AI: de open punten van de vorige vergadering, de acties die nog niet
klaar zijn en de deadlines van de komende twee weken, als platte tekst die
iemand daarna vrij aanvult. Met AI (``ai.tidy_agenda``) kan die tekst worden
geordend en voorzien van tijden; ook dat is een voorstel dat je eerst ziet.
"""

from datetime import timedelta

from django.utils import timezone

from .models import Meeting, Task

DEADLINE_DAYS = 14
MAX_LINES = 60


def open_actions(edition):
    """Acties uit vergaderingen die nog niet klaar zijn: de eerste vraag van
    elke vergadering is "wat is er van de vorige keer?". Acties uit een
    gesprek met iemand van buiten staan bij Taken en bij dat gesprek."""
    return (
        Task.objects.filter(edition=edition, meeting__kind=Meeting.Kind.MEETING)
        .exclude(status=Task.Status.DONE)
        .select_related("assignee", "meeting")
        .order_by("due_date", "meeting__held_on", "pk")
    )


def previous_with_points(edition, before=None):
    """De laatste vergadering met open punten, vóór ``before`` als die er is.
    Zo verdwijnen ze niet zodra iemand de nieuwe vergadering al aanmaakt."""
    found = Meeting.objects.filter(edition=edition).exclude(open_points="").defer("transcript")
    # Een gesprek met iemand van buiten heeft zijn eigen draad: het vorige
    # gesprek met hetzelfde contact. Op de agenda van de vergadering komt het niet.
    if before is not None and before.is_talk:
        if before.contact_id is None:
            return None
        found = found.filter(kind=Meeting.Kind.TALK, contact_id=before.contact_id)
    else:
        found = found.filter(kind=Meeting.Kind.MEETING)
    if before is not None:
        found = found.filter(held_on__lte=before.held_on).exclude(pk=before.pk)
    return found.first()


def _person(task):
    if task.assignee is None:
        return "nog niemand"
    return task.assignee.get_full_name() or task.assignee.username


def _due(task):
    return f", vóór {task.due_date:%d-%m}" if task.due_date else ""


def draft(edition, today=None):
    """De agenda als tekst: genummerde punten, met een streepje per regel
    eronder."""
    today = today or timezone.localdate()
    previous = previous_with_points(edition)
    actions = list(open_actions(edition)[:MAX_LINES])
    deadlines = list(
        Task.objects.filter(
            edition=edition,
            meeting__isnull=True,
            due_date__isnull=False,
            due_date__lte=today + timedelta(days=DEADLINE_DAYS),
        )
        .exclude(status=Task.Status.DONE)
        .select_related("assignee")
        .order_by("due_date", "pk")[:MAX_LINES]
    )
    parts = [("Opening en mededelingen", [])]
    if previous is not None:
        parts.append(
            (f"Open punten van de vorige keer ({previous.title}, {previous.held_on:%d-%m})", previous.open_point_lines())
        )
    if actions:
        parts.append(("Acties van de vorige keer", [f"{task.title} ({_person(task)}{_due(task)})" for task in actions]))
    if deadlines:
        parts.append(
            ("Deadlines komende twee weken", [f"{task.title} ({_person(task)}{_due(task)})" for task in deadlines])
        )
    parts.append(("Rondvraag en sluiting", []))
    lines = []
    for number, (title, rows) in enumerate(parts, start=1):
        lines.append(f"{number}. {title}")
        lines.extend(f"   - {row}" for row in rows)
    return "\n".join(lines)
