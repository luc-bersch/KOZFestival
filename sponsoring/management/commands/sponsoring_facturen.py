"""Haalt de stand op van de facturen in WeFact die nog niet af zijn.

WeFact meldt zelf niets (er zijn geen webhooks), dus de app vraagt het: is de
factuur verstuurd, is er betaald? De deal schuift mee naar Factuur verstuurd
of Betaald. Draait elk uur vanuit ``scripts/railway_start.sh``; zonder sleutel
of zonder open facturen doet het niets.

Eén onbereikbare factuur houdt de rest niet tegen; de fout staat dan bij de
deal. Gaat het vijf keer achter elkaar mis (verkeerde sleutel, WeFact plat),
dan stopt de ronde: het volgende uur opnieuw. Weigert WeFact de toegang, dan
stopt hij meteen.
"""

import logging
import time

from django.core.management.base import BaseCommand

from sponsoring import services, wefact
from sponsoring.models import Deal


logger = logging.getLogger(__name__)
MAX_FAILURES_IN_A_ROW = 5
# WeFact blokkeert een adres na 200 verzoeken per minuut, en alleen hun
# klantenservice haalt dat eraf (developer.wefact.com/limits).
PAUSE = 0.5


class Command(BaseCommand):
    help = "Werkt de stand bij van open facturen van sponsordeals (WeFact)."

    def handle(self, *args, **options):
        if not wefact.configured():
            return
        checked = failed = in_a_row = 0
        for index, deal in enumerate(services.open_invoice_deals()):
            if index:
                time.sleep(PAUSE)
            try:
                services.refresh_invoice(deal)
                checked += 1
                in_a_row = 0
            except wefact.WeFactDenied as error:
                # Niet doorgaan: elke geweigerde poging telt mee voor een blokkade.
                self.stdout.write(f"Facturen: de ronde stopt. {error}")
                failed += 1
                break
            except wefact.WeFactError as error:
                Deal.objects.filter(pk=deal.pk).update(invoice_error=str(error)[:300])
                failed += 1
                in_a_row += 1
            except Exception:  # noqa: BLE001 - één kapotte deal stopt de ronde niet
                logger.exception("sponsoring_facturen: deal %s", deal.pk)
                failed += 1
                in_a_row += 1
            if in_a_row >= MAX_FAILURES_IN_A_ROW:
                self.stdout.write("Facturen: te veel fouten achter elkaar, de ronde stopt.")
                break
        if checked or failed:
            self.stdout.write(f"Facturen bijgewerkt: {checked}, mislukt: {failed}")
