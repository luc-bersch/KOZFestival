from django.core.management.base import BaseCommand
from django.utils import timezone

from festival import activities, allowance, weekly
from festival.notify import send_reminders

QUIET_FROM = 22
QUIET_UNTIL = 8


class Command(BaseCommand):
    help = (
        "Stuurt herinneringen voor taken die binnen twee dagen klaar moeten zijn "
        "of te laat zijn, en haalt in een nieuw jaar de bedragen van de "
        "vrijwilligersvergoeding op. Veilig om elk uur te draaien."
    )

    def handle(self, *args, **options):
        # Draait elk uur. 's Nachts wekt hij niemand: wat dan zou gaan, gaat
        # bij de eerste ronde na acht uur.
        hour = timezone.localtime().hour
        if QUIET_FROM <= hour or hour < QUIET_UNTIL:
            self.stdout.write("Stille uren: geen herinneringen.")
            outcome = allowance.check_new_year()
            if outcome:
                self.stdout.write(f"Vrijwilligersvergoeding: {outcome}.")
            return
        result = send_reminders()
        self.stdout.write(
            f"Herinneringen: {result['bijna']} bijna, {result['te_laat']} te laat."
        )
        self.stdout.write(f"Activiteiten morgen: {activities.send_reminders()} herinnering(en).")
        try:
            self.stdout.write(f"Weekoverzicht: {weekly.send_weekly()} verstuurd.")
        except Exception as error:  # noqa: BLE001 - de rest van het uur moet door
            self.stderr.write(f"Weekoverzicht mislukt: {error.__class__.__name__}")
        outcome = allowance.check_new_year()
        if outcome:
            self.stdout.write(f"Vrijwilligersvergoeding: {outcome}.")
