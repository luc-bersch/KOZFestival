"""Verstuurt pushmeldingen voor bezoekers (bezoekers/push.py).

Op Railway draait dit als lus in scripts/railway_start.sh: ``--lus 30`` doet
elke halve minuut een ronde. Zonder ``--lus`` precies één ronde.
"""

import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from bezoekers import push


class Command(BaseCommand):
    help = "Verstuur geplande berichten en herinneringen naar bezoekers."

    def add_arguments(self, parser):
        parser.add_argument("--lus", type=int, default=0, help="elke zoveel seconden een ronde")

    def handle(self, *args, lus=0, **options):
        while True:
            close_old_connections()
            try:
                result = push.tick()
                if result.get("messages") or result.get("reminders"):
                    self.stdout.write(f"bezoekers_meldingen: {result}")
            except Exception as exc:  # noqa: BLE001 - de lus mag niet stoppen
                self.stderr.write(f"bezoekers_meldingen: {type(exc).__name__}: {exc}")
            if not lus:
                return
            time.sleep(lus)
