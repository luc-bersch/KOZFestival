"""Grenzen die voorkomen dat één account de app kan vullen of vertragen.

Organisatieleden en de opbouwploeg zijn bekenden, maar een gestolen wachtwoord
of een op hol geslagen script is dat niet. De aantallen liggen ver boven
gewoon gebruik.
"""

from django.contrib import messages

from uren.rate_limits import RateLimit, enforce, user_identity

# Per account, per vijf minuten (instelbaar via de omgevingsvariabelen).
UPLOAD = RateLimit("festival_upload", "RATE_LIMIT_FESTIVAL_UPLOAD", 300)
WRITE = RateLimit("festival_write", "RATE_LIMIT_FESTIVAL_WRITE", 300)
# De agendalink (festival/agenda.py) is een open adres: per IP-adres per uur.
# Ruim, want een agenda-app ververst zelf en een festivalnetwerk deelt adressen.
AGENDA = RateLimit("festival_agenda", "RATE_LIMIT_FESTIVAL_AGENDA", 3600)
# De deellinks van de showdagen (festival/sharing.py), ook een open adres.
SHARED = RateLimit("festival_shared", "RATE_LIMIT_FESTIVAL_SHARED", 3600)

MAX_STEPS_PER_TASK = 100
MAX_COMMENTS_PER_TASK = 500
MAX_ITEMS_PER_BUILD_LIST = 300
MAX_ITEMS_PER_ACT = 200
MAX_RUN_ITEMS_PER_DAY = 300
MAX_CONTACTS = 1000
MAX_TASKS_PER_EDITION = 2000
MAX_TASK_LISTS = 40
MAX_CATEGORIES_PER_LIST = 40
MAX_DECISIONS_PER_EDITION = 2000
MAX_BUILD_LISTS_PER_EDITION = 300
MAX_ACTS_PER_EDITION = 300
MAX_PRINT_ITEMS = 500
# Alle foto's en pdf's samen. Ze staan in de database; zonder plafond kan
# één account die volschrijven en ligt de app plat.
MAX_STORED_BYTES = 2 * 1024 * 1024 * 1024
MAX_TEXT = 5000


def limited(request, rule):
    """Het 429-antwoord als dit account te snel gaat, anders ``None``."""
    return enforce(request, rule, user_identity(request))


def room_left(request, count, maximum, what):
    """Is er nog plek? Zo niet, dan staat de uitleg klaar als melding."""
    if count < maximum:
        return True
    messages.error(request, f"Hier passen hoogstens {maximum} {what}.")
    return False
