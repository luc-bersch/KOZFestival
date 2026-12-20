"""Schrijft opnames van vergaderingen uit (festival/recordings.py).

Op Railway draait dit als lus in scripts/railway_start.sh: ``--lus 20`` doet
elke twintig seconden een ronde. Zonder ``--lus`` precies één ronde.
"""

import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from festival import recordings


class Command(BaseCommand):
    help = "Stuur opnames naar de uitschrijfdienst en zet de tekst bij de notulen."

    def add_arguments(self, parser):
        parser.add_argument("--lus", type=int, default=0, help="elke zoveel seconden een ronde")

    def handle(self, *args, lus=0, **options):
        while True:
            close_old_connections()
            try:
                result = recordings.process()
                if any(result.values()):
                    self.stdout.write(f"festival_opnames: {result}")
            except Exception as exc:  # noqa: BLE001 - de lus mag niet stoppen
                # Alleen de soort fout: in de melding kan tekst uit een opname staan.
                self.stderr.write(f"festival_opnames: {type(exc).__name__}")
            if not lus:
                return
            time.sleep(lus)
