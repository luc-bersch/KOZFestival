from django.core.management.base import BaseCommand

from festival import allowance
from festival.notify import send_reminders


class Command(BaseCommand):
    help = (
        "Stuurt herinneringen voor taken die binnen twee dagen klaar moeten zijn "
        "of te laat zijn, en haalt in een nieuw jaar de bedragen van de "
        "vrijwilligersvergoeding op. Veilig om elk uur te draaien."
    )

    def handle(self, *args, **options):
        result = send_reminders()
        self.stdout.write(
            f"Herinneringen: {result['bijna']} bijna, {result['te_laat']} te laat."
        )
        outcome = allowance.check_new_year()
        if outcome:
            self.stdout.write(f"Vrijwilligersvergoeding: {outcome}.")
