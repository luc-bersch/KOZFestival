"""Eén keer: de takenlijst "Na het festival" klaarzetten (6 december 2026).

Op verzoek van de eigenaar: een checklist in het organisatiedeel voor wat er ná
het evenement nog moet gebeuren, zoals foto's delen met partijen die subsidie
gaven. Dat is een gewone takenlijst (Taken, lijst "Na het festival"), zodat
afvinken, toewijzen, herinneringen en "jaarlijkse taak" er vanzelf bij horen.

De eerste taak komt uit de toezegging van ASML. De deadline staat voorlopig op
twee weken na de laatste showdag, als die bekend is; de organisatie past hem
aan als dat anders moet.

Draait bij elke start (scripts/railway_start.sh), maar doet alleen iets voor
de editie KOZ 2027 en zolang er geen regel ``festival.auto_after_event_2027``
in het auditlog staat. Wie de lijst of de taak daarna aanpast of weghaalt,
houdt zijn eigen versie.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Max

from festival.models import Edition, EventDay, Task, TaskEvent, TaskList
from uren.audit import record_event
from uren.models import AuditEvent

MARKER = "festival.auto_after_event_2027"
EDITION = "KOZ 2027"
LIST_NAME = "Na het festival"
LIST_DESCRIPTION = "Wat er na afloop nog moet gebeuren: verantwoorden, bedanken en afronden."

TASKS = [
    (
        "Foto's delen met ASML (subsidie)",
        "Stuur na afloop een foto van het festival naar community.engagement@asml.com, "
        "en plaats een bericht op social media met #supportedbyASML.\n\n"
        "Uit de toezegging van ASML:\n"
        "\"Ten slotte nodigen we u uit een foto van uw event/project/initiatief met ons te delen via "
        "community.engagement@asml.com! Als u een post plaatst op social media met #supportedbyASML "
        "kunnen wij, en onze volgers, zien wat voor mooie dingen u bereikt heeft.\"",
    ),
]


class Command(BaseCommand):
    help = "Zet de takenlijst 'Na het festival' één keer klaar (zie de uitleg in het bestand)."

    def handle(self, *args, **options):
        edition = Edition.current()
        if edition is None or edition.name != EDITION:
            return
        if AuditEvent.objects.filter(action=MARKER).exists():
            return
        last_show = (
            EventDay.objects.filter(edition=edition, kind=EventDay.Kind.SHOW)
            .order_by("-date")
            .values_list("date", flat=True)
            .first()
        )
        due = last_show + timedelta(days=14) if last_show else None
        with transaction.atomic():
            task_list = TaskList.objects.filter(name__iexact=LIST_NAME).first()
            if task_list is None:
                position = (TaskList.objects.aggregate(last=Max("position"))["last"] or 0) + 1
                task_list = TaskList.objects.create(
                    name=LIST_NAME, description=LIST_DESCRIPTION, position=position
                )
            created = 0
            for title, description in TASKS:
                if Task.objects.filter(edition=edition, task_list=task_list, title=title).exists():
                    continue
                task = Task.objects.create(
                    edition=edition,
                    task_list=task_list,
                    title=title,
                    description=description,
                    due_date=due,
                )
                TaskEvent.objects.create(
                    task=task, kind=TaskEvent.Kind.CHANGE, text="Taak klaargezet bij de lijst Na het festival"
                )
                created += 1
            record_event(MARKER, target=edition, details={"tasks": created})
        self.stdout.write(f"Na het festival klaargezet: {created} taak")
