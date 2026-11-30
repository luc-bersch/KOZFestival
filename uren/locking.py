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
            request.resolver_match.url_name not in {"login", "logout", "password_reset", "password_reset_confirm", "pub_count", "pub_push", "pub_push_stop", "passkey_login_options", "passkey_login_complete"}) or (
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
