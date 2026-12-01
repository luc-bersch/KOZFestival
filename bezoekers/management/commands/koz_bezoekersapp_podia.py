"""Eén keer: de volgorde van de podia in de timetable (1 december 2026).

Op verzoek van de eigenaar staat Mainstage vooraan, daarna KOZ Harder en KOZ
Groove; andere podia volgen in hun oude volgorde. Draait bij elke start
(scripts/railway_start.sh), maar doet alleen iets zolang er geen regel
``bezoekers.auto_stages_2027`` in het auditlog staat. Wie daarna in het beheer
de volgorde verandert, houdt die.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from bezoekers import content
from bezoekers.models import Stage
from festival.models import Edition
from uren.audit import record_event
from uren.models import AuditEvent

MARKER = "bezoekers.auto_stages_2027"

ORDER = ["Mainstage", "KOZ Harder", "KOZ Groove"]


class Command(BaseCommand):
    help = "Zet Mainstage één keer vooraan in de timetable (zie de uitleg in het bestand)."

    def handle(self, *args, **options):
        edition = Edition.current()
        if edition is None or edition.name != "KOZ 2027":
            return
        if AuditEvent.objects.filter(action=MARKER).exists():
            return
        known = {name.lower(): index for index, name in enumerate(ORDER)}
        stages = list(Stage.objects.filter(edition=edition))
        stages.sort(key=lambda stage: (known.get(stage.name.lower(), len(ORDER)), stage.position, stage.name))
        with transaction.atomic():
            for position, stage in enumerate(stages, start=1):
                if stage.position != position:
                    stage.position = position
                    stage.save(update_fields=["position"])
            record_event(MARKER, target=edition, details={"order": [stage.name for stage in stages]})
        content.changed()
        self.stdout.write("Podia: " + ", ".join(stage.name for stage in stages))
