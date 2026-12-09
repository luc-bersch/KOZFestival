"""Eén keer: taken klaarzetten voor na afloop van het festival.

Op verzoek van de eigenaar: wat er ná het evenement nog moet gebeuren, zoals
foto's delen met partijen die subsidie gaven en de factuur sturen. Dat zijn
gewone taken in de fase Na afloop (Backstage, Taken), zodat afvinken,
toewijzen en herinneringen er vanzelf bij horen. Ze komen elk jaar terug.

De deadline staat op twee weken na de laatste showdag, als die bekend is; de
organisatie past hem aan als dat anders moet. Een taak zonder eigenaar
herinnert de hele organisatie (festival/notify.py).

Draait bij elke start (scripts/railway_start.sh), maar doet alleen iets voor
de editie KOZ 2027, en elke groep taken één keer: zolang zijn regel niet in
het auditlog staat. Wie een taak daarna aanpast of weghaalt, houdt zijn eigen
versie.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction

from festival.models import Edition, EventDay, Phase, Task, TaskEvent
from uren.audit import record_event
from uren.models import AuditEvent

MARKER = "festival.auto_after_event_2027"
MARKER_WELZIJNSZORG = "festival.auto_after_event_2027_welzijnszorg"
EDITION = "KOZ 2027"

# Per auditregel de taken die daarbij horen.
BATCHES = {
    MARKER: [
        (
            "Foto's delen met ASML (subsidie)",
            "Stuur na afloop een foto van het festival naar community.engagement@asml.com, "
            "en plaats een bericht op social media met #supportedbyASML.\n\n"
            "Uit de toezegging van ASML:\n"
            "\"Ten slotte nodigen we u uit een foto van uw event/project/initiatief met ons te delen via "
            "community.engagement@asml.com! Als u een post plaatst op social media met #supportedbyASML "
            "kunnen wij, en onze volgers, zien wat voor mooie dingen u bereikt heeft.\"",
        ),
    ],
    MARKER_WELZIJNSZORG: [
        (
            "Stichting Welzijnszorg: foto en artikel KOZ Kids delen en factuur sturen",
            "Deel na afloop een foto en een kort artikel van de KOZ Kids-middag met Stichting "
            "Welzijnszorg, en stuur meteen de factuur van € 7.500 mee.\n\n"
            "Het mailadres volgt nog; zet het hier zodra het bekend is.",
        ),
    ],
}


class Command(BaseCommand):
    help = "Zet de taken voor na afloop één keer klaar (zie de uitleg in het bestand)."

    def handle(self, *args, **options):
        edition = Edition.current()
        if edition is None or edition.name != EDITION:
            return
        done = set(AuditEvent.objects.filter(action__in=BATCHES).values_list("action", flat=True))
        last_show = (
            EventDay.objects.filter(edition=edition, kind=EventDay.Kind.SHOW)
            .order_by("-date")
            .values_list("date", flat=True)
            .first()
        )
        due = last_show + timedelta(days=14) if last_show else None
        for marker, tasks in BATCHES.items():
            if marker in done:
                continue
            with transaction.atomic():
                created = 0
                for title, description in tasks:
                    if Task.objects.filter(edition=edition, title=title).exists():
                        continue
                    task = Task.objects.create(
                        edition=edition,
                        phase=Phase.AFTER,
                        title=title,
                        description=description,
                        due_date=due,
                        yearly=True,
                    )
                    TaskEvent.objects.create(
                        task=task, kind=TaskEvent.Kind.CHANGE, text="Taak klaargezet voor na afloop"
                    )
                    created += 1
                record_event(marker, target=edition, details={"tasks": created})
            self.stdout.write(f"Na afloop klaargezet: {created} taak")
