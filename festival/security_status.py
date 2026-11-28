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
