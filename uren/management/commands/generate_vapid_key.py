"""Maak een VAPID-sleutelpaar voor web push."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from uren.push import generate_private_key_pem


class Command(BaseCommand):
    help = "Genereert een VAPID-privésleutel voor web push."

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            help="Pad om de sleutel naar weg te schrijven. Zonder dit gaat hij naar de uitvoer.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Overschrijf een bestaand bestand.",
        )

    def handle(self, *args, **options):
        pem = generate_private_key_pem()
        target = options.get("output")
        if not target:
            self.stdout.write(pem)
            self.stdout.write(
                self.style.WARNING(
                    "Bewaar deze sleutel als secret. Raak je hem kwijt, dan moeten "
                    "alle toestellen zich opnieuw aanmelden voor meldingen."
                )
            )
            return

        path = Path(target)
        if path.exists() and not options["force"]:
            raise CommandError(f"{path} bestaat al. Gebruik --force om te overschrijven.")
        path.write_text(pem)
        path.chmod(0o600)
        self.stdout.write(self.style.SUCCESS(f"VAPID-sleutel geschreven naar {path}."))
