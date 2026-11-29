"""Wat een beheerder zelf nog moet regelen om de installatie veilig te houden.

Dit zijn dingen die de app niet voor de eigenaar kan doen (variabelen in
Railway, controleren of het juiste adres wordt gezien) maar wel kan zien. Ze
staan op het scherm Inrichting, alleen voor beheerders.
"""

import os

from uren.middleware import request_ip


def checks(request):
    """Lijst van ``{"level": "warning" | "info", "text": ...}``."""
    items = []
    if os.environ.get("INITIAL_ADMIN_PASSWORD"):
        items.append(
            {
                "level": "warning",
                "text": "De variabele INITIAL_ADMIN_PASSWORD staat nog in de hosting. Haal hem daar "
                "weg en wijzig het wachtwoord van de eerste beheerder: wie de instellingen kan "
                "lezen, kent het nu.",
            }
        )
    from_database = [name for name in os.environ.get("KOZ_SECRETS_FROM_DATABASE", "").split(",") if name]
    if from_database:
        items.append(
            {
                "level": "warning",
                "text": f"De sleutel{'s' if len(from_database) > 1 else ''} {' en '.join(from_database)} "
                "staan in de database, naast de gegevens die ze beschermen. Zet ze als variabele in "
                "de hosting; zie docs/RAILWAY.md.",
            }
        )
    items.extend(_visitor_host(request))
    seen = request_ip(request) or "onbekend"
    reported = request.META.get("HTTP_X_REAL_IP", "").strip()
    text = f"De app ziet jou nu als {seen}."
    if reported and reported != seen:
        text += f" De hosting meldt {reported}."
    items.append(
        {
            "level": "info",
            "text": text + " Vergelijk dit met je eigen adres (zoek op 'wat is mijn ip'). Klopt het "
            "niet, dan werken de limieten per adres niet goed; geef het door aan wie de app beheert.",
        }
    )
    return items


def _visitor_host(request):
    """Het adres van de bezoekersapp (docs/BEZOEKERS.md)."""
    from django.conf import settings
    from django.http.request import split_domain_port

    host = settings.VISITOR_HOST
    if os.environ.get("VISITOR_HOST", "").strip() and not host:
        return [
            {
                "level": "warning",
                "text": "De variabele VISITOR_HOST is geen geldige hostnaam; de bezoekersapp staat "
                "daardoor uit. Zet alleen de naam, bijvoorbeeld app.koz-festival.nl.",
            }
        ]
    if not host:
        return [{"level": "info", "text": "De bezoekersapp staat uit (geen VISITOR_HOST)."}]
    crew, _ = split_domain_port(request.get_host())
    if host == crew:
        return [
            {
                "level": "warning",
                "text": "VISITOR_HOST is hetzelfde adres als de crew-app. Zet daar het adres van de "
                "bezoekersapp, anders is de crew-app onbereikbaar.",
            }
        ]
    return [{"level": "info", "text": f"De bezoekersapp staat aan op {host}."}]
