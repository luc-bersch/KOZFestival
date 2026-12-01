"""Eén keer: de vier teksten met [haken] invullen en zichtbaar maken (1 december 2026).

Op verzoek van de eigenaar. EHBO, Hulp nodig?, Kind kwijt? en Is er een
garderobe? krijgen de tekst uit ``bezoekers/texts.py``, die alleen noemt wat
zeker is: EHBO en garderobe staan op de kaart, lockers huur je via de
ticketshop (www.koz-festival.nl/faq). Een infostand of garderobeprijs staat
nergens, dus die noemen we niet.

Alleen een tekst waar nog iets tussen [haken] staat wordt vervangen; wie hem
al zelf invulde, houdt zijn tekst. Draait bij elke start
(scripts/railway_start.sh), maar doet alleen iets zolang er geen regel
``bezoekers.auto_help_texts_2027`` in het auditlog staat.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from bezoekers import content, texts
from bezoekers.models import InfoBlock
from festival.models import Edition
from uren.audit import record_event
from uren.models import AuditEvent

MARKER = "bezoekers.auto_help_texts_2027"

TITLES = ["EHBO", "Hulp nodig?", "Kind kwijt?", "Is er een garderobe?"]


class Command(BaseCommand):
    help = "Vult de teksten met [haken] één keer in en maakt ze zichtbaar (zie de uitleg in het bestand)."

    def handle(self, *args, **options):
        edition = Edition.current()
        if edition is None or edition.name != "KOZ 2027":
            return
        if AuditEvent.objects.filter(action=MARKER).exists():
            return
        new_text = {title: body for _, title, body in texts.STARTER_TEXTS if title in TITLES}
        filled = []
        with transaction.atomic():
            for block in InfoBlock.objects.filter(edition=edition, title__in=TITLES):
                if "[" not in block.body and "[" not in block.title:
                    continue
                block.body = new_text[block.title]
                block.published = True
                block.save(update_fields=["body", "published"])
                filled.append(block.title)
            record_event(MARKER, target=edition, details={"filled": filled})
        content.changed()
        self.stdout.write("Hulpteksten ingevuld: " + (", ".join(filled) or "geen"))
