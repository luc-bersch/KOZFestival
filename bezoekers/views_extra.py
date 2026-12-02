"""Beheer van het bedankscherm na het festival, de partners en de routeknop."""

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from festival import limits
from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import no_edition
from uren.audit import record_event

from . import content, survey
from .forms import FarewellForm, SponsorForm
from .images import ACT_SIDE, jpeg_response, read_image
from .models import Farewell, PublicApp, Sponsor

MAX_SPONSORS = 60
LOGO_SIDE = 600


def _image(form, field, side):
    """De geüploade afbeelding als (bytes, hash, …), of None; een fout komt bij het veld."""
    upload = form.cleaned_data.get(field) if form.is_valid() else None
    if not upload:
        return None
    try:
        return read_image(upload, side)
    except ValidationError as exc:
        form.add_error(field, exc.messages[0])
        return None


# --- Na afloop -------------------------------------------------------------------


@org_required
def farewell_page(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    instance = Farewell.objects.filter(edition=edition).first() or Farewell(edition=edition)
    form = FarewellForm(request.POST or None, request.FILES or None, instance=instance)
    if request.method == "POST":
        photo = _image(form, "picture", ACT_SIDE * 2)
        if form.is_valid():
            farewell = form.save(commit=False)
            if photo:
                farewell.photo, farewell.photo_hash = photo[0], photo[1]
            elif form.cleaned_data.get("remove_picture"):
                farewell.photo, farewell.photo_hash = b"", ""
            farewell.save()
            changed = set(form.changed_data) - {"picture", "remove_picture"}
            if photo or form.cleaned_data.get("remove_picture"):
                changed.add("photo")
            record_event("bezoekers.farewell_changed", target=edition, details={"fields": sorted(changed)})
            content.changed()
            messages.success(request, "Opgeslagen.")
            return redirect("bezoekers_farewell")
    day = survey.last_day(edition)
    return render(
        request,
        "bezoekers/farewell.html",
        {
            "edition": edition,
            "form": form,
            "farewell": instance,
            "last_day": day,
            "ask_at": survey.ask_at(day) if day else None,
            "open_days": survey.OPEN_FOR.days,
        },
    )


@require_GET
@org_required
def farewell_photo(request, image_hash):
    farewell = get_object_or_404(Farewell, photo_hash=image_hash)
    return jpeg_response(farewell.photo)


# --- Partners ---------------------------------------------------------------------


def _save_sponsor(request, form, edition, created):
    logo = _image(form, "picture", LOGO_SIDE)
    if not form.is_valid():
        return None
    sponsor = form.save(commit=False)
    sponsor.edition = edition
    if logo:
        sponsor.logo, sponsor.logo_hash = logo[0], logo[1]
    sponsor.save()
    record_event(
        "bezoekers.sponsor_added" if created else "bezoekers.sponsor_changed",
        target=edition,
        details={"name": sponsor.name, "visible": sponsor.active},
    )
    content.changed()
    return sponsor


@org_required
def sponsors_page(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    form = SponsorForm(request.POST or None, request.FILES or None, prefix="partner")
    if request.method == "POST" and limits.room_left(
        request, Sponsor.objects.filter(edition=edition).count(), MAX_SPONSORS, "partners"
    ):
        if _save_sponsor(request, form, edition, created=True):
            messages.success(request, "Partner toegevoegd.")
            return redirect("bezoekers_sponsors")
    return render(
        request,
        "bezoekers/sponsors.html",
        {
            "edition": edition,
            "form": form,
            "open_form": request.method == "POST",
            "sponsors": Sponsor.objects.filter(edition=edition).defer("logo"),
        },
    )


@org_required
def sponsor_edit(request, sponsor_id):
    sponsor = get_object_or_404(Sponsor.objects.defer("logo"), pk=sponsor_id, edition=Edition.current())
    form = SponsorForm(request.POST or None, request.FILES or None, instance=sponsor)
    if request.method == "POST" and _save_sponsor(request, form, sponsor.edition, created=False):
        messages.success(request, "Opgeslagen.")
        return redirect("bezoekers_sponsors")
    return render(request, "bezoekers/sponsor_edit.html", {"form": form, "sponsor": sponsor})


@require_POST
@org_required
def sponsor_delete(request, sponsor_id):
    sponsor = get_object_or_404(Sponsor.objects.defer("logo"), pk=sponsor_id, edition=Edition.current())
    record_event("bezoekers.sponsor_deleted", target=sponsor.edition, details={"name": sponsor.name})
    sponsor.delete()
    content.changed()
    messages.success(request, "Partner verwijderd.")
    return redirect("bezoekers_sponsors")


@require_GET
@org_required
def sponsor_logo(request, sponsor_id, image_hash):
    sponsor = get_object_or_404(Sponsor, pk=sponsor_id, logo_hash=image_hash)
    return jpeg_response(sponsor.logo)


# --- Routeknop --------------------------------------------------------------------


class RouteForm(forms.ModelForm):
    class Meta:
        model = PublicApp
        fields = ["address"]
        help_texts = {"address": "Bijvoorbeeld Walsbergseweg, Deurne. Leeg: geen routeknop in de app."}


@require_POST
@org_required
def route_address(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    public_app, _created = PublicApp.objects.get_or_create(edition=edition)
    form = RouteForm(request.POST, instance=public_app)
    if form.is_valid():
        form.save()
        record_event("bezoekers.route_changed", target=edition, details={"address": public_app.address})
        content.changed()
        messages.success(request, "Routeknop opgeslagen.")
    else:
        messages.error(request, "Het adres is te lang.")
    return redirect("bezoekers_info")
