"""Wat bij elke start van de app op Railway moet gebeuren, in één proces.

Eerder stond in ``scripts/railway_start.sh`` een rij losse commando's: elk een
eigen Python-proces, samen een paar seconden extra per start. De meeste doen
maar één keer iets (een regel in het auditlog onthoudt dat). Dit commando roept
ze na elkaar aan in hetzelfde proces. Lukt er één niet, dan gaat de rest
gewoon door en start de app toch: niets hiervan is nodig om te kunnen
inloggen.

Een nieuwe eenmalige stap: schrijf hem als eigen commando dat zichzelf met een
auditregel onthoudt, en zet hem onderaan ``STEPS``.
"""

import logging

from django.core.management import call_command
from django.core.management.base import BaseCommand

log = logging.getLogger(__name__)

STEPS = [
    # Bij elke start: alleen wat de app zelf ooit als standaard zette.
    "koz_huisstijl",
    "koz_passkeybeleid",
    # Eén keer (onthouden in het auditlog).
    "koz_bezoekersapp_2027",
    "koz_bezoekersapp_teksten",
    "koz_bezoekersapp_podia",
    "koz_bezoekersapp_hulpteksten",
    "koz_bezoekersapp_bereikbaarheid",
    "koz_na_het_festival",
    "koz_sponsorpakketten_2027",
]


class Command(BaseCommand):
    help = "De vaste en eenmalige stappen bij het starten van de app."

    def handle(self, *args, **options):
        failed = []
        for name in STEPS:
            try:
                call_command(name, stdout=self.stdout, stderr=self.stderr)
            except Exception:  # noqa: BLE001 - één stap mag de start niet tegenhouden
                log.exception("Startstap %s mislukt", name)
                failed.append(name)
        if failed:
            self.stderr.write(f"Mislukt (de app start gewoon): {', '.join(failed)}")
        return None
