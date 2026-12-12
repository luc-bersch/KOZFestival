"""Wat alle bezoekers bereikt (M3, december 2026).

Een pushbericht, de noodmelding en de app openzetten vragen de
schermvergrendeling van je toestel, als je er een hebt gekoppeld. Zo kan een
gestolen wachtwoord alleen geen valse melding naar duizenden telefoons
sturen. Uitzetten (noodmelding uit, app dicht) blijft zonder: dat moet in een
noodgeval snel kunnen, en het bereikt niemand met een nieuw bericht.

Let op: onder het beleid "verplicht" of "flexibel" vraagt dit iedereen om een
toestel. Zet het beleid alleen terug als de organisatie toestellen heeft.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied

from uren.security import passkey_required, require_recent_passkey

BROADCAST_PURPOSE = "visitor_broadcast"


def broadcast_guard(request):
    require_recent_passkey(request, purpose=BROADCAST_PURPOSE, consume=True)


def broadcast_needs_passkey(user):
    return passkey_required(user, purpose=BROADCAST_PURPOSE)


def guarded(request, form=None):
    """broadcast_guard, maar met een gewone melding in plaats van een kale
    foutpagina: een getypt bericht blijft dan staan."""
    try:
        broadcast_guard(request)
    except PermissionDenied as exc:
        if form is not None:
            form.add_error(None, str(exc))
        else:
            messages.error(request, str(exc))
        return False
    return True
