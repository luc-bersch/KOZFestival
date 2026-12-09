"""Wat een beheerder zelf nog moet regelen om de installatie veilig te houden.

Dit zijn dingen die de app niet voor de eigenaar kan doen (variabelen in
Railway, controleren of het juiste adres wordt gezien) maar wel kan zien. Ze
staan op het scherm Inrichting, alleen voor beheerders.
"""

import os

from festival import backstage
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
    items.extend(_crew_host(request))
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


def _crew_host(request):
    """Het eigen adres van de crew-app en de oude adressen die doorverwijzen
    (festival/hosts.py)."""
    from django.conf import settings
    from django.http.request import split_domain_port

    if not settings.CREW_HOST:
        if os.environ.get("CREW_HOST", "").strip():
            return [{"level": "warning", "text": "De variabele CREW_HOST is geen geldige hostnaam of gelijk aan VISITOR_HOST; er wordt niet doorverwezen."}]
        return []
    items = []
    here, _ = split_domain_port(request.get_host())
    if here != settings.CREW_HOST and here != settings.BACKSTAGE_HOST:
        items.append({"level": "warning", "text": f"Je gebruikt de app op {here}, maar het crew-adres is {settings.CREW_HOST}."})
    if not backstage.covers(settings.PASSKEY_RP_ID):
        items.append({"level": "warning", "text": f"PASSKEY_RP_ID is {settings.PASSKEY_RP_ID}; zet daar {backstage.passkey_domain()}, anders werken passkeys niet op elk adres."})
    old = ", ".join(settings.CREW_OLD_HOSTS) or "geen"
    items.append({"level": "info", "text": f"De crew-app staat op {settings.CREW_HOST}. Doorverwijzing vanaf: {old}."})
    if settings.BACKSTAGE_HOST:
        items.append({"level": "info", "text": f"Backstage (de organisatie) staat op {settings.BACKSTAGE_HOST}; inloggen gaat via het crew-adres."})
    elif os.environ.get("BACKSTAGE_HOST", "").strip():
        items.append({"level": "warning", "text": "De variabele BACKSTAGE_HOST is geen geldige hostnaam, gelijk aan een ander adres, of CREW_HOST ontbreekt; Backstage staat daardoor uit."})
    return items
