"""De agendalink (``festival/agenda.py``): aanmaken, vernieuwen en ontkoppelen
in de crew-app, en het ``.ics``-bestand zelf op een open adres."""

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from uren import rate_limits
from uren.audit import record_event
from uren.decorators import volunteer_required

from . import agenda, limits
from .models import CalendarFeed


def _back():
    return redirect(f"{reverse('availability')}#agenda")


def card(request):
    """Wat de kaart "In je agenda" op "Wanneer kun je?" nodig heeft. Het token
    staat hoogstens één weergave in de sessie: daarna is het weg."""
    token = request.session.pop(agenda.SESSION_KEY, None)
    context = {"linked": CalendarFeed.objects.filter(user=request.user).exists()}
    if token:
        https = request.build_absolute_uri(reverse("calendar_feed", args=[token]))
        context["https_url"] = https
        context["webcal_url"] = "webcal://" + https.split("://", 1)[1]
    return context


def _issue(request, action):
    token, feed, created = agenda.issue(request.user)
    request.session[agenda.SESSION_KEY] = token
    record_event(action, target=feed, details={"user_id": request.user.pk, "feed_id": feed.pk})
    return created


@require_POST
@volunteer_required
def calendar_feed_create(request):
    blocked = limits.limited(request, limits.WRITE)
    if blocked:
        return blocked
    if CalendarFeed.objects.filter(user=request.user).exists():
        messages.info(request, "Je agenda is al gekoppeld. Kies Nieuwe link voor een nieuw adres.")
        return _back()
    _issue(request, "festival.calendar_feed_created")
    messages.success(request, "Je agendalink staat klaar. Voeg hem nu toe: hij is later niet meer op te vragen.")
    return _back()


@require_POST
@volunteer_required
def calendar_feed_renew(request):
    blocked = limits.limited(request, limits.WRITE)
    if blocked:
        return blocked
    if not CalendarFeed.objects.filter(user=request.user).exists():
        messages.info(request, "Er was nog geen agendalink; maak er eerst een.")
        return _back()
    _issue(request, "festival.calendar_feed_renewed")
    messages.success(request, "Nieuwe agendalink gemaakt. De oude werkt niet meer.")
    return _back()


@require_POST
@volunteer_required
def calendar_feed_remove(request):
    blocked = limits.limited(request, limits.WRITE)
    if blocked:
        return blocked
    feed = CalendarFeed.objects.filter(user=request.user).first()
    if feed is not None:
        record_event(
            "festival.calendar_feed_removed", target=feed, details={"user_id": request.user.pk, "feed_id": feed.pk}
        )
        feed.delete()
        messages.success(request, "Je agenda is ontkoppeld. De link werkt niet meer.")
    request.session.pop(agenda.SESSION_KEY, None)
    return _back()


@require_safe
def calendar_feed(request, token):
    """Het ``.ics``-bestand. Geen login: het token is het slot. Een onbekend
    token en een account dat niet (meer) meedoet krijgen hetzelfde 404."""
    blocked = rate_limits.enforce(request, limits.AGENDA, rate_limits.ip_identity(request))
    if blocked:
        return blocked
    feed = agenda.feed_for(token)
    if feed is None:
        raise Http404
    response = HttpResponse(agenda.calendar(feed.user), content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'inline; filename="koz-bouwdagen.ics"'
    response["Cache-Control"] = "private, max-age=900"
    response["X-Robots-Tag"] = "noindex"
    return response
