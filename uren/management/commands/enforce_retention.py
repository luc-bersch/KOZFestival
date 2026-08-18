from django.core.management.base import BaseCommand

from uren.retention import enforce_retention, retention_preview


class Command(BaseCommand):
    help = "Past de ingestelde privacy-bewaartermijnen toe."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon aantallen zonder gegevens te verwijderen.",
        )

    def handle(self, *args, **options):
        if options["dry_run"]:
            result = retention_preview()
            self.stdout.write(
                "Bewaartermijncontrole: "
                f"{result['entries']} urenregistratie(s), "
                f"{result['revisions']} revisie(s), "
                f"{result['observations']} observatie(s), "
                f"{result['participants']} deelnemer(s), "
                f"{result['credit_entries']} grootboekregel(s), "
                f"{result['payout_batches']} uitbetaalronde(s) en "
                f"{result['audit_events']} auditregel(s) zouden worden verwijderd."
            )
            return

        result = enforce_retention()
        self.stdout.write(
            self.style.SUCCESS(
                "Bewaartermijn toegepast: "
                f"{result['entries']} urenregistratie(s), "
                f"{result['credit_entries']} grootboekregel(s), "
                f"{result['payout_batches']} uitbetaalronde(s), "
                f"{result['audit_events']} auditregel(s)."
            )
        )
