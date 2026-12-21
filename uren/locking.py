"""Domain transaction ordering: domain gate, account/entry rows, audit chain.

The gate deliberately serialises business mutations. At this installation's
scale correctness across clocking, accounting and retention is more important
than parallel writers. Reads and external delivery do not hold the gate.
"""

from contextlib import contextmanager
from functools import wraps

from django.db import connection, transaction
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import render


DOMAIN_LOCK = 734820

# Views die zelf vergrendelen wat ze vastleggen, of niets vastleggen dat
# volgorde nodig heeft. Daar hoort een view alleen bij als wachten op de
# centrale vergrendeling kwaad doet: inloggen, de open routes van de
# bezoekersapp (elke bezoeker zou anders in de rij staan achter de crew) en
# de schermen die WeFact aanroepen (een trage boekhouding mag het klokken niet
# ophouden; ``sponsoring/services.py`` vergrendelt per stap) en de uploads van
# foto's.
UNLOCKED_VIEWS = frozenset({
    "login", "logout", "password_reset", "password_reset_confirm",
    "passkey_login_options", "passkey_login_complete",
    "pub_count", "pub_push", "pub_push_stop", "pub_feedback", "pub_survey",
    # Open voor het internet (met een eigen sleutel): pas na de sleutelcontrole
    # vergrendelt ``festival/contact_api.py`` zelf.
    "contact_push",
    "shared_days",
    "sponsoring_deal_invoice", "sponsoring_deal_status", "sponsoring_relations_sync",
    # Foto's verkleinen duurt; alleen het vastleggen is vergrendeld
    # (``festival/files.py``).
    "festival_attachment_add", "festival_build_attachment_add", "festival_act_attachment_add",
    # Wachten op de AI-dienst duurt tot een minuut en legt zelf niets vast.
    "festival_rider_read", "sponsoring_relation_lookup", "festival_meeting_read",
    # Het .ics-bestand van de agendalink leest alleen (festival/agenda.py).
    "calendar_feed",
})


@contextmanager
def domain_transaction():
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [DOMAIN_LOCK])
        yield


def serialised(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with domain_transaction():
            return function(*args, **kwargs)
    return wrapped


def read_consistently(function):
    """Voor een berekening die alleen leest (een saldo, een overzicht).

    Binnen een lopende transactie doet zij wat ``serialised`` doet: de
    berekening hoort dan bij een wijziging en wacht op haar beurt. Daarbuiten
    (een scherm dat alleen toont) leest zij uit één momentopname van de
    database, zonder de centrale vergrendeling. Elke wijziging staat in haar
    geheel in één transactie, dus een momentopname ziet nooit een halve; en
    honderd telefoons die hun saldo verversen staan zo niet meer in dezelfde
    rij als het klokken."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        if connection.in_atomic_block or connection.vendor != "postgresql":
            with domain_transaction():
                return function(*args, **kwargs)
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            return function(*args, **kwargs)
    return wrapped


class DomainTransactionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        # Het moment van aankomst, vóór het wachten op de domeinlock. Een
        # kiosk-QR hoeft alleen vóór zijn deadline *aan te komen*; tijdens een
        # zware beheeractie wachtte een scan soms seconden op de lock en verliep
        # hij daardoor alsnog (W-FB-05/06). Het venster zelf verandert niet.
        from django.utils import timezone
        request.arrived_at = timezone.now()
        if (request.method not in {"GET", "HEAD", "OPTIONS"} and
            request.resolver_match.url_name not in UNLOCKED_VIEWS) or (
            request.resolver_match.url_name in {"nfc_tap", "qr_scan"}
        ):
            try:
                with domain_transaction():
                    if request.user.is_authenticated:
                        from .models import User
                        request.user = User.objects.get(pk=request.user.pk)
                    return view_func(request, *view_args, **view_kwargs)
            except ValidationError as exc:
                # Domain invariants (including missing legacy valuation terms)
                # are normal refusals. Roll back first, then report the reason.
                message = "; ".join(exc.messages)
                if request.path.startswith("/api/"):
                    return JsonResponse({"ok": False, "error": message}, status=400)
                return render(request, "uren/proof_error.html", {"error": message}, status=400)
        return None
