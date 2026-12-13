from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import render


def _pending_response(request):
    """Toon de wachtpagina in plaats van een kale 403 voor een nog niet
    geactiveerd account. Een geblokkeerd of verwijderd account kan niet
    inloggen en bereikt dit pad dus niet."""
    if request.headers.get("Accept", "").startswith("application/json") or request.path.startswith("/api/"):
        return JsonResponse(
            {
                "ok": False,
                "error": "Dit account is nog niet geactiveerd door een beheerder.",
            },
            status=403,
        )
    return render(request, "uren/account_pending.html", status=403)


def active_operator_required(view):
    """Alleen een door beheer geactiveerd account mag verder.

    Zonder deze poort kon een zelf geregistreerd account dat nog op activatie
    wacht al passkeys koppelen, zijn e-mailadres wijzigen, toestelherstel
    aanvragen en de pagina Tegoeden lezen.
    """

    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_active_operator:
            return _pending_response(request)
        return view(request, *args, **kwargs)

    return wrapped


def role_required(attribute):
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_active_operator:
                return _pending_response(request)
            if not getattr(request.user, attribute, False):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


volunteer_required = role_required("is_volunteer")
controller_required = role_required("is_controller")
admin_required = role_required("is_admin")


def crew_or_admin_required(view):
    """Wie meebouwt of het regelt: vrijwilligers en beheerders."""

    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_active_operator:
            return _pending_response(request)
        if not (request.user.is_volunteer or request.user.is_admin):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped
