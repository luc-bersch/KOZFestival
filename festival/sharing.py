"""Showdagen delen met mensen zonder account: een geheim adres per groep.

De organisatie maakt onderaan Showdagen een deellink per groep. Wie de link
heeft, ziet de lijsten van die groep voor alle dagen van de editie, altijd
zoals ze op dat moment in Showdagen staan: een wijziging is er meteen. De link
vernieuwen maakt de oude ongeldig; stoppen haalt hem weg.

Wat een groep ziet, staat in ``PARTS``. Wat er per regel naar buiten gaat,
staat in ``_line``: de tijd, wat, waar en de toelichting. Nooit wie van de
organisatie het doet, nooit of iets is afgevinkt. Alleen media zien bij een
shot de prioriteit en de naam van de fotograaf. Media en crew zien alleen optredens die ook in de
bezoekersapp zichtbaar zijn; beveiliging ziet alles.
"""

import secrets

from django.conf import settings
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from uren import rate_limits
from uren.audit import record_event

from . import limits
from .access import org_required
from .models import Edition, RunItem, ShareLink

Audience = ShareLink.Audience
# Per groep: welke lijsten, in deze volgorde. De sleutels zijn de tabbladen
# van Showdagen ("" is het hele draaiboek).
PARTS = {
    Audience.MEDIA: ("shots", "programma"),
    Audience.SECURITY: ("programma", ""),
    Audience.CREW: ("programma",),
}
PART_TITLES = {"shots": "Shots en effecten", "programma": "Programma", "": "Draaiboek"}
WHAT = {
    Audience.MEDIA: "de shots en effecten en het programma",
    Audience.SECURITY: "het programma en het draaiboek",
    Audience.CREW: "het programma",
}


def link(request, share):
    """Het volledige adres. Met Backstage staat de gedeelde pagina op de
    crew-host: Backstage zelf vraagt altijd een login."""
    path = reverse("shared_days", args=[share.token])
    if settings.BACKSTAGE_HOST and settings.CREW_HOST:
        return f"https://{settings.CREW_HOST}{path}"
    return request.build_absolute_uri(path)


def cards(request, edition):
    """Het blok "Delen" onderaan Showdagen: per groep de link, als die er is."""
    found = {share.audience: share for share in ShareLink.objects.filter(edition=edition)}
    return [
        {
            "audience": value,
            "label": label,
            "what": WHAT[value],
            "url": link(request, found[value]) if value in found else "",
        }
        for value, label in Audience.choices
    ]


def _line(row, audience):
    line = {"start": row.start, "end": row.end, "title": row.title, "location": row.location, "note": row.note}
    if audience == Audience.MEDIA and row.kind == RunItem.Kind.SHOT:
        # Fotografen zonder account zien hier wie welk shot pakt.
        line["priority"] = row.item.priority
        line["taken_by"] = row.item.taken_by or "nog vrij"
    return line


def days_for(edition, audience):
    """Per dag de lijsten van deze groep. Een dag zonder regels valt weg."""
    # Hier pas geladen: views_runsheet toont het blok "Delen" en laadt dit bestand.
    from .views_runsheet import in_view, rows_for

    announced = None
    if audience != Audience.SECURITY:
        # Media en crew zien alleen optredens die ook in de bezoekersapp staan:
        # een verrassingsact of een band onder voorbehoud lekt zo niet uit.
        from bezoekers.content import visible_listings

        announced = set(visible_listings(edition).values_list("act_id", flat=True))
    result = []
    for day in edition.days.all():
        rows = [
            row for row in rows_for(day) if announced is None or row.act is None or row.act.pk in announced
        ]
        parts = [
            {"title": PART_TITLES[part], "lines": [_line(row, audience) for row in rows if in_view(row, part)]}
            for part in PARTS[audience]
        ]
        parts = [part for part in parts if part["lines"]]
        if parts:
            result.append({"day": day, "parts": parts})
    return result


def _back(request):
    view = request.POST.get("soort", "")
    query = f"?soort={view}" if view in ("programma", "shots") else ""
    return redirect(f"{reverse('festival_runsheet')}{query}#delen")


def _audience(request):
    value = request.POST.get("groep", "")
    if value not in Audience.values:
        raise Http404
    return value


@require_POST
@org_required
def share_create(request):
    """Maakt de deellink van een groep, of een nieuwe als er al een is (de
    oude stopt)."""
    blocked = limits.limited(request, limits.WRITE)
    if blocked:
        return blocked
    audience = _audience(request)
    edition = Edition.current()
    if edition is None:
        raise Http404
    share, created = ShareLink.objects.update_or_create(
        edition=edition,
        audience=audience,
        defaults={"token": secrets.token_urlsafe(32), "created_by": request.user},
    )
    # Alleen nummers en de groep: het auditlog is niet te wissen, het token
    # hoort er niet in.
    record_event(
        "festival.share_link_created" if created else "festival.share_link_renewed",
        target=share,
        details={"edition_id": edition.pk, "audience": audience},
    )
    messages.success(
        request,
        "De deellink is gemaakt." if created else "Er is een nieuwe deellink. De oude werkt niet meer.",
    )
    return _back(request)


@require_POST
@org_required
def share_stop(request):
    blocked = limits.limited(request, limits.WRITE)
    if blocked:
        return blocked
    audience = _audience(request)
    edition = Edition.current()
    share = ShareLink.objects.filter(edition=edition, audience=audience).first() if edition else None
    if share is not None:
        record_event(
            "festival.share_link_removed", target=share, details={"edition_id": edition.pk, "audience": audience}
        )
        share.delete()
        messages.success(request, "Het delen is gestopt. De link werkt niet meer.")
    return _back(request)


@require_safe
def shared(request, token):
    """De gedeelde pagina. Geen login: het token is het slot. Een onbekend of
    vervangen token krijgt 404."""
    blocked = rate_limits.enforce(request, limits.SHARED, rate_limits.ip_identity(request))
    if blocked:
        return blocked
    if not token or len(token) > 64:
        raise Http404
    share = ShareLink.objects.select_related("edition").filter(token=token).first()
    # Een link van een vorige editie werkt niet meer: hij staat dan ook niet
    # meer in het blok "Delen", dus niemand zou hem nog kunnen stoppen.
    if share is None or not share.edition.is_current:
        raise Http404
    response = render(
        request,
        "festival/shared_days.html",
        {
            "edition": share.edition,
            "audience": share.get_audience_display(),
            "days": days_for(share.edition, share.audience),
            "hide_navigation": True,
            "no_install": True,
        },
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    return response
