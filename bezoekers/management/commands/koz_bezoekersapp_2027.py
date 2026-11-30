"""Eén keer: de bezoekersapp van KOZ 2027 klaarzetten en openen.

Op verzoek van de eigenaar (29 november 2026), omdat het beheer toen niet
bereikbaar was. Draait bij elke start (scripts/railway_start.sh), maar doet
alleen iets zolang er geen regel ``bezoekers.auto_setup_2027`` in het auditlog
staat. Wat de organisatie daarna in het beheer verandert (een andere kaart, de
app weer dicht) blijft dus staan.

Wat er gebeurt, in één transactie:

1. De plattegrond uit ``bezoekers/kaartbestanden/kaart-2027.png`` (met hekken en de
   Harder-tent goed gedraaid), maar alleen als er nog geen kaart is of de kaart
   van vóór deze verbetering is. Zichtbaar.
2. De punten uit ``punten-2027.json``: een punt dat er al precies zo staat
   blijft; een uniek punt met dezelfde naam en soort schuift naar de nieuwe
   plek; de rest komt erbij. Er wordt niets verwijderd.
3. Showdagen klaarzetten als er nog geen zijn; acts met een begintijd zichtbaar.
4. Teksten zichtbaar, behalve die waar nog iets tussen [haken] staat.
5. De speurtocht: de posten uit het ontwerp klaarzetten als er nog geen zijn,
   en zichtbaar.
6. De app open.
"""

import json
from datetime import datetime
from datetime import timezone as dt_timezone
from decimal import Decimal
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand
from django.db import transaction

from bezoekers import content, programme
from bezoekers.images import MAP_SIDE, read_image
from bezoekers.models import ActListing, InfoBlock, Poi, PublicApp, SiteMap
from festival.models import Act, Edition, EventDay
from uren.audit import record_event
from uren.models import AuditEvent

# Niet "data": die mapnaam negeren .gitignore en .dockerignore.
DATA = Path(__file__).resolve().parents[2] / "kaartbestanden"
MARKER = "bezoekers.auto_setup_2027"
# Een kaart die vóór dit moment is geüpload, is de oude versie.
OLD_BEFORE = datetime(2026, 11, 29, 19, 0, tzinfo=dt_timezone.utc)


class Command(BaseCommand):
    help = "Zet de bezoekersapp van KOZ 2027 één keer klaar en open (zie de uitleg in het bestand)."

    def handle(self, *args, **options):
        edition = Edition.current()
        if edition is None or edition.name != "KOZ 2027":
            return
        if AuditEvent.objects.filter(action=MARKER).exists():
            return
        with transaction.atomic():
            report = {
                "map": self._map(edition),
                "pois": self._pois(edition),
                "days": programme.seed(edition),
                "acts": self._acts(edition),
                "texts": self._texts(edition),
                "hunt": self._hunt(edition),
                "opened": self._open(edition),
            }
            record_event(MARKER, target=edition, system=True, details=report)
        content.changed()
        self.stdout.write(f"Bezoekersapp 2027 klaargezet: {report}")

    def _map(self, edition):
        current = SiteMap.objects.filter(edition=edition).defer("image").first()
        if current and current.uploaded_at and current.uploaded_at >= OLD_BEFORE:
            if not current.published:
                current.published = True
                current.save(update_fields=["published"])
                return "zichtbaar gemaakt"
            return "nieuwer, niet vervangen"
        raw = (DATA / "kaart-2027.png").read_bytes()
        data, image_hash, width, height = read_image(SimpleUploadedFile("kaart-2027.png", raw), MAP_SIDE)
        SiteMap.objects.update_or_create(
            edition=edition,
            defaults={
                "image": data, "image_hash": image_hash, "width": width, "height": height,
                "uploaded_by": None, "published": True,
            },
        )
        return "vervangen" if current else "toegevoegd"

    def _pois(self, edition):
        points = json.loads((DATA / "punten-2027.json").read_text(encoding="utf-8"))
        added = moved = 0
        in_file = {}
        for point in points:
            key = (point["name"], point["category"])
            in_file[key] = in_file.get(key, 0) + 1
        for point in points:
            x, y = Decimal(str(point["x"])), Decimal(str(point["y"]))
            same = Poi.objects.filter(edition=edition, name=point["name"], category=point["category"])
            if same.filter(x=x, y=y).exists():
                continue
            # Alleen verschuiven als de naam zowel in het bestand als op de kaart
            # maar één keer voorkomt (KOZ Harder); bij meerdere bars weten we niet
            # welke welke is, dus dan komt het punt erbij.
            if in_file[(point["name"], point["category"])] == 1 and same.count() == 1:
                same.update(x=x, y=y)
                moved += 1
                continue
            Poi.objects.create(edition=edition, name=point["name"], category=point["category"], x=x, y=y)
            added += 1
        return {"moved": moved, "added": added}

    def _acts(self, edition):
        count = 0
        for act in Act.objects.filter(
            edition=edition, start_time__isnull=False, event_day__kind=EventDay.Kind.SHOW
        ):
            listing, _ = ActListing.objects.get_or_create(act=act)
            if not listing.published:
                listing.published = True
                listing.save(update_fields=["published"])
                count += 1
        return count

    def _texts(self, edition):
        count = 0
        for block in InfoBlock.objects.filter(edition=edition, published=False):
            if "[" in block.body or "[" in block.title:
                continue
            block.published = True
            block.save(update_fields=["published"])
            count += 1
        return count

    def _hunt(self, edition):
        from bezoekers.hunt import seed_example
        from bezoekers.models_hunt import Hunt

        hunt, _ = Hunt.objects.get_or_create(edition=edition)
        posts = seed_example(hunt)
        if not hunt.published and hunt.posts.exists():
            hunt.published = True
            hunt.save(update_fields=["published"])
        return {"posts": posts, "visible": hunt.published}

    def _open(self, edition):
        public_app, _ = PublicApp.objects.get_or_create(edition=edition)
        if public_app.is_open:
            return False
        public_app.is_open = True
        public_app.save(update_fields=["is_open"])
        return True
