from pathlib import Path

from django.core.management.base import BaseCommand
from django.utils import timezone

from uren.models import PlatformSettings

BRANDING = Path(__file__).resolve().parents[2] / "branding"
NAME = "KOZ Festival"
SLOGAN = "Alles voor en achter de schermen van KOZ"
NAVY = "#211A4A"
# Namen en ondertitels die deze app zelf ooit als standaard heeft gezet. Alleen
# die worden vervangen; wat een beheerder zelf koos blijft staan.
OLD_NAMES = {"FeestBouwers", "KOZ Crew"}
OLD_SLOGANS = {"We gaan een feestje bouwen!", "De app van de KOZ-organisatie"}


class Command(BaseCommand):
    help = (
        "Zet naam, logo en app-pictogram op KOZ Festival. Idempotent; draait bij "
        "elke start na de migraties. Met --forceer ook over eigen instellingen heen."
    )

    def add_arguments(self, parser):
        parser.add_argument("--forceer", action="store_true")

    def handle(self, *args, forceer=False, **options):
        platform, _ = PlatformSettings.objects.get_or_create(
            pk=1, defaults={"name": NAME}
        )
        logo = (BRANDING / "koz-logo.png").read_bytes()
        icon = (BRANDING / "koz-pictogram.png").read_bytes()
        changed = []
        if forceer or platform.name in OLD_NAMES:
            if platform.name != NAME:
                platform.name = NAME
                changed.append("naam")
        if forceer or platform.slogan in OLD_SLOGANS:
            if platform.slogan != SLOGAN:
                platform.slogan = SLOGAN
                changed.append("ondertitel")
        if forceer or not bytes(platform.logo or b""):
            if bytes(platform.logo or b"") != logo:
                platform.logo = logo
                changed.append("logo")
            if bytes(platform.app_icon or b"") != icon:
                platform.app_icon = icon
                platform.icon_background = NAVY
                changed.append("pictogram")
        if not changed:
            self.stdout.write("KOZ-huisstijl staat al goed; niets gewijzigd.")
            return
        platform.branding_updated_at = timezone.now()
        platform.save()
        self.stdout.write(self.style.SUCCESS(f"KOZ-huisstijl gezet: {', '.join(changed)}."))
