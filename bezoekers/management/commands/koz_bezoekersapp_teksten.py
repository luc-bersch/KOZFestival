"""Eén keer: de teksten en de speeltijden van de bezoekersapp (stap 4).

Op verzoek van de eigenaar (30 november 2026): de app uitbreiden en vullen
met wat er al bekend is, zonder op hem te wachten. Draait bij elke start
(scripts/railway_start.sh), maar doet alleen iets zolang er geen regel
``bezoekers.auto_texts_2027`` in het auditlog staat. Wat de organisatie daarna
verandert, blijft dus staan.

1. De teksten uit ``bezoekers/texts.py`` die er nog niet zijn komen erbij.
   Alleen de nieuwe teksten waar niets meer tussen [haken] staat worden
   zichtbaar; bestaande teksten blijven zoals ze zijn.
2. De speeltijden van KOZ-Cantus en KOZ-Tribute (www.koz-festival.nl, gelezen
   op 30 november 2026) als act, zichtbaar in de timetable. Een act die op die
   dag al bestaat (bij Bands) wordt niet dubbel aangemaakt; zijn tijden en
   omschrijving blijven zoals ze zijn. Podia die nog niet bestaan komen erbij,
   gekoppeld aan het gelijknamige punt op de kaart.
"""

from datetime import time

from django.core.management.base import BaseCommand
from django.db import transaction

from bezoekers import content, texts
from bezoekers.models import ActListing, InfoBlock, Poi, Stage
from festival.models import Act, Edition, EventDay
from uren.audit import record_event
from uren.models import AuditEvent

MARKER = "bezoekers.auto_texts_2027"

STAGES = {"Mainstage": "#FF4F81", "KOZ Groove": "#2ED3B7"}

# (showdag, podium, naam, begin, einde, omschrijving voor het publiek)
ACTS = [
    ("KOZ-Cantus", "Mainstage", "Cantuccini", time(20, 0), time(22, 30), "Cantusband"),
    ("KOZ-Cantus", "Mainstage", "K3 Tribute", time(23, 0), time(23, 30), ""),
    ("KOZ-Tribute", "Mainstage", "Ages of Rock", time(15, 30), time(16, 15), "Opener"),
    ("KOZ-Tribute", "Mainstage", "Little Lion Band", time(16, 50), time(17, 50), "Mumford & Sons-tribute"),
    ("KOZ-Tribute", "Mainstage", "Dowwen Hèze", time(18, 30), time(19, 30), "Rowwen Hèze-tribute"),
    ("KOZ-Tribute", "Mainstage", "Bad Medicine", time(20, 10), time(21, 10), "Bon Jovi-tribute"),
    ("KOZ-Tribute", "Mainstage", "Voltbeat", time(21, 50), time(22, 50), "Volbeat-tribute"),
    ("KOZ-Tribute", "Mainstage", "Straatwaarde", time(23, 30), time(1, 0), "Afsluiter"),
    ("KOZ-Tribute", "KOZ Groove", "Jut & Jul", time(15, 30), time(1, 0), "De hele dag"),
]


class Command(BaseCommand):
    help = "Zet de teksten en speeltijden van de bezoekersapp één keer klaar (zie de uitleg in het bestand)."

    def handle(self, *args, **options):
        edition = Edition.current()
        if edition is None or edition.name != "KOZ 2027":
            return
        if AuditEvent.objects.filter(action=MARKER).exists():
            return
        with transaction.atomic():
            before = set(InfoBlock.objects.filter(edition=edition).values_list("pk", flat=True))
            created = texts.seed_missing(edition)
            shown = []
            for block in InfoBlock.objects.filter(edition=edition).exclude(pk__in=before):
                if "[" in block.title or "[" in block.body:
                    continue
                block.published = True
                block.save(update_fields=["published"])
                shown.append(block.title)
            acts = self._acts(edition)
            record_event(
                MARKER,
                target=edition,
                details={"created": created, "visible": shown, "acts": acts},
            )
        content.changed()
        self.stdout.write(f"Teksten: {created} klaargezet, {len(shown)} zichtbaar. Acts: {acts}.")

    def _stage(self, edition, name):
        stage = Stage.objects.filter(edition=edition, name=name).first()
        if stage:
            return stage
        poi = Poi.objects.filter(edition=edition, name=name, category=Poi.Category.STAGE).first()
        return Stage.objects.create(edition=edition, name=name, color=STAGES[name], poi=poi, position=list(STAGES).index(name) + 1)

    def _acts(self, edition):
        added, listed = [], []
        for day_name, stage_name, name, start, end, description in ACTS:
            day = EventDay.objects.filter(edition=edition, name=day_name, kind=EventDay.Kind.SHOW).first()
            if day is None:
                continue
            stage = self._stage(edition, stage_name)
            act = Act.objects.filter(edition=edition, event_day=day, name__iexact=name).first()
            if act is None:
                act = Act.objects.create(
                    edition=edition, event_day=day, name=name, stage=stage_name, start_time=start, end_time=end
                )
                added.append(name)
            listing, new = ActListing.objects.get_or_create(
                act=act, defaults={"stage": stage, "description": description, "published": True}
            )
            if not new:
                changed = []
                if listing.stage_id is None:
                    listing.stage = stage
                    changed.append("stage")
                if not listing.description and description:
                    listing.description = description
                    changed.append("description")
                # Verborgen laten wat iemand bewust verborg.
                if changed:
                    listing.save(update_fields=changed)
            listed.append(name)
        return {"added": added, "listed": listed}
