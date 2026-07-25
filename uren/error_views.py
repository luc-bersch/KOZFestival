"""Foutpagina's die zoveel huisstijl tonen als op dat moment veilig kan.

Django rendert ``500.html`` standaard zonder request en dus zonder context
processors. Dat is de veilige keuze, want een serverfout wordt vaak juist
veroorzaakt door een onbereikbare database -- en de navigatiecontext doet
databasequery's. Het nadeel is dat de bezoeker dan nooit de ingestelde
platformnaam ziet, ook niet bij een gewone programmeerfout terwijl de
database prima werkt.

Deze handler probeert daarom eerst de versie met context en valt bij iedere
uitzondering terug op de statische pagina.
"""

import logging

from django.http import HttpResponseServerError
from django.template import loader


logger = logging.getLogger(__name__)

BRANDED_TEMPLATE = "uren/server_error.html"
SAFE_TEMPLATE = "500.html"


def server_error(request, template_name=SAFE_TEMPLATE):
    try:
        html = loader.render_to_string(BRANDED_TEMPLATE, request=request)
    except Exception:  # noqa: BLE001 - laatste vangnet; niets mag hier ontsnappen
        # Meestal betekent dit dat de database weg is. Dat is precies het geval
        # waarvoor de statische pagina bestaat.
        logger.warning(
            "Foutpagina met huisstijl kon niet worden gerenderd; "
            "statische versie gebruikt.",
            exc_info=True,
        )
        html = loader.render_to_string(template_name)
    return HttpResponseServerError(html)
