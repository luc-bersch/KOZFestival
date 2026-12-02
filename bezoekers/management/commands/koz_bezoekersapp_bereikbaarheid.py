"""Eén keer: de tekst Bereikbaarheid aanvullen met de trein (2 december 2026).

Op verzoek van de eigenaar. De nieuwe tekst staat in ``bezoekers/texts.py``:
auto, fiets en trein (station Deurne), met een tip om je fiets of auto op de
kaart te zetten. Onder de tekst zet de app zelf de knoppen Route en
OV-reisplanner (9292).

Alleen een tekst die nog precies de oude opzet is wordt vervangen; wie hem al
zelf aanpaste, houdt zijn tekst. De zichtbaarheid blijft zoals hij was. Draait
bij elke start (scripts/railway_start.sh), maar doet alleen iets zolang er geen
regel ``bezoekers.auto_travel_text_2027`` in het auditlog staat.

Daarnaast (later op 2 december 2026): de tip "zet op de kaart waar je fiets of
auto staat" werd "tik hieronder op Mijn fiets staat hier", want de app bewaart
die plek nu met de gps. Alleen waar de oude tipregel letterlijk nog staat; wie
hem aanpaste of weghaalde, houdt zijn tekst. Doet daarna niets meer.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from bezoekers import content, texts
from bezoekers.models import InfoBlock
from festival.models import Edition
from uren.audit import record_event
from uren.models import AuditEvent

MARKER = "bezoekers.auto_travel_text_2027"
TITLE = "Bereikbaarheid"


class Command(BaseCommand):
    help = "Vult de tekst Bereikbaarheid één keer aan met de trein (zie de uitleg in het bestand)."

    def handle(self, *args, **options):
        edition = Edition.current()
        if edition is None or edition.name != "KOZ 2027":
            return
        self.update_tip(edition)
        if AuditEvent.objects.filter(action=MARKER).exists():
            return
        new_body = next(body for _, title, body in texts.STARTER_TEXTS if title == TITLE)
        updated = 0
        with transaction.atomic():
            for block in InfoBlock.objects.filter(edition=edition, title=TITLE):
                if block.body.strip() != texts.OLD_TRAVEL:
                    continue
                block.body = new_body
                block.save(update_fields=["body"])
                updated += 1
            record_event(MARKER, target=edition, details={"updated": updated})
        content.changed()
        self.stdout.write(f"Bereikbaarheid aangevuld: {updated}")

    def update_tip(self, edition):
        updated = 0
        for block in InfoBlock.objects.filter(edition=edition, title=TITLE, body__contains=texts.OLD_TRAVEL_TIP):
            block.body = block.body.replace(texts.OLD_TRAVEL_TIP, texts.TRAVEL_TIP)
            block.save(update_fields=["body"])
            updated += 1
        if updated:
            content.changed()
            self.stdout.write(f"Tip bij Bereikbaarheid bijgewerkt: {updated}")
