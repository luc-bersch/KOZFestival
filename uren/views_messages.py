"""S6 "Bericht aan crew" (opstellen en lezen) en C10 "Jouw seizoen".

De logica staat in ``uren.crew_messages`` en ``uren.season_card``.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.http import require_safe

from . import crew_messages, season_card
from .audit import record_event
from .decorators import admin_required, volunteer_required
from .forms import CrewMessageForm
from .models import CrewMessage, CrewMessageRecipient
from .seasons import seasons_for
from .security import require_recent_passkey

HISTORY = 20


@admin_required
def crew_messages_admin(request):
    initial = {}
    day_id = request.GET.get("dag", "")
    if day_id.isdigit():
        initial = {"audience": CrewMessage.Audience.BUILD_DAY, "build_day": int(day_id)}
    form = CrewMessageForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        data = form.cleaned_data
        message = crew_messages.send(
            title=data["title"],
            body=data["body"],
            kind=data["audience"],
            build_day=data.get("build_day"),
            by_mail=data.get("by_mail", False),
            actor=request.user,
        )
        record_event(
            "crew.message_sent",
            target=message,
            details={"recipients": message.recipient_count, "by_mail": message.by_mail},
        )
        count = message.recipient_count
        if count:
            messages.success(request, f"Bericht verstuurd naar {count} {'persoon' if count == 1 else 'mensen'}.")
        else:
            messages.warning(request, "Er was niemand om het bericht naar te sturen.")
        return redirect("crew_messages_admin")
    history = list(crew_messages.with_counts(CrewMessage.objects.select_related("build_day"))[:HISTORY])
    return render(
        request,
        "uren/crew_messages.html",
        {"form": form, "history": history, "mail_on": crew_messages.mail_available()},
    )


@login_required
def crew_message(request, message_id):
    message = get_object_or_404(CrewMessage.objects.select_related("sent_by", "build_day"), pk=message_id)
    is_recipient = CrewMessageRecipient.objects.filter(message=message, user=request.user).exists()
    if not (is_recipient or request.user.is_active_admin):
        raise Http404
    return render(
        request,
        "uren/crew_message.html",
        {"message": message},
    )


# --- C10: Jouw seizoen -------------------------------------------------------


def _cycle(request):
    value = request.GET.get("seizoen", "")
    return int(value) if value.isdecimal() else None


@volunteer_required
def my_season(request):
    data = season_card.stats(request.user, _cycle(request))
    seasons = seasons_for(request.user)
    return render(
        request,
        "uren/my_season.html",
        {
            "card": data,
            "seasons": seasons if len(seasons) > 1 else [],
            "image_url": reverse("my_season_image")
            + ("" if data["season"].current else f"?seizoen={data['season'].cycle}"),
        },
    )


@volunteer_required
@require_safe
def my_season_image(request):
    data = season_card.stats(request.user, _cycle(request))
    if not data["hours"]:
        raise Http404
    response = HttpResponse(season_card.cached_image(request.user, data), content_type="image/png")
    response["Cache-Control"] = "private, max-age=300"
    name = slugify(f"{data['platform']} {data['season'].name}") or "seizoen"
    response["Content-Disposition"] = f'inline; filename="{name}.png"'
    return response
