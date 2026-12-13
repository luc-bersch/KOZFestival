"""Tijdens het festival: de noodmelding en de drukte per plek.

Allebei gaan via het inhoudspakket naar het publiek (``content.py``) en
eindigen dus met ``content.changed()``. De app haalt het pakket op als je haar
opent en daarna elke paar minuten; voor iets wat iedereen meteen moet weten
is er daarnaast de pushmelding (Meldingen).
"""

from datetime import timedelta

from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import no_edition
from uren.audit import record_event

from . import content
from .guard import guarded
from .models import CROWD_MINUTES, DELAY_CHOICES, Poi, PublicApp, Stage

# De plekken waar drukte iets zegt: eten en drinken, voorzieningen (toiletten,
# munten) en attracties. Een podium of de EHBO hoort hier niet.
CROWD_CATEGORIES = [Poi.Category.FOOD, Poi.Category.FACILITY, Poi.Category.ATTRACTION, Poi.Category.KIDS]


class AlertForm(forms.ModelForm):
    class Meta:
        model = PublicApp
        fields = ["alert_title", "alert_body"]
        labels = {"alert_title": "Kop", "alert_body": "Tekst"}
        widgets = {"alert_body": forms.Textarea(attrs={"rows": 3, "maxlength": 300})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["alert_title"].required = True
        self.fields["alert_title"].widget.attrs["placeholder"] = "Onweer op komst"
        self.fields["alert_body"].widget.attrs["placeholder"] = "Ga naar de tent bij de ingang en volg de aanwijzingen van de crew."


@require_POST
@org_required
def alert(request):
    """Zet de noodmelding aan (met kop en tekst) of uit."""
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    public_app, _ = PublicApp.objects.get_or_create(edition=edition)
    if request.POST.get("action") == "uit":
        if public_app.alert_active:
            public_app.alert_active = False
            public_app.changed_by = request.user
            public_app.save()
            record_event("bezoekers.alert_off", target=public_app, details={"title": public_app.alert_title})
            content.changed()
        messages.success(request, "De noodmelding staat uit.")
        return redirect("bezoekers_app")
    form = AlertForm(request.POST, instance=public_app)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return redirect("bezoekers_app")
    if not guarded(request):
        return redirect("bezoekers_app")
    public_app = form.save(commit=False)
    public_app.alert_active = True
    public_app.alert_at = timezone.now()
    public_app.changed_by = request.user
    public_app.save()
    record_event(
        "bezoekers.alert_on",
        target=public_app,
        details={"title": public_app.alert_title, "app_open": public_app.is_open},
    )
    content.changed()
    messages.success(
        request,
        "De noodmelding staat aan. Telefoons die de app open hebben zien hem binnen een paar minuten;"
        " stuur voor iedereen ook een pushmelding.",
    )
    return redirect("bezoekers_app")


def _crowd_pois(edition):
    return Poi.objects.filter(edition=edition, active=True, category__in=CROWD_CATEGORIES)


@org_required
def crowd(request):
    """Eén scherm voor de telefoon: per plek met één tik rustig, druk of heel druk."""
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    since = timezone.now() - timedelta(minutes=CROWD_MINUTES)
    pois = list(_crowd_pois(edition))
    for poi in pois:
        poi.current = poi.crowd if poi.crowd and poi.crowd_at and poi.crowd_at >= since else ""
    return render(
        request,
        "bezoekers/drukte.html",
        {
            "pois": pois,
            "choices": Poi.Crowd.choices,
            "minutes": CROWD_MINUTES,
            "app_open": content.is_open(),
            "stages": _delay_stages(edition),
            "delay_choices": DELAY_CHOICES,
        },
    )


def _delay_stages(edition):
    """De podia met zichtbare optredens, met de uitloop die vandaag geldt
    (``current``). Zonder optredens geen knoppen."""
    stages = list(Stage.objects.filter(edition=edition, listings__published=True).distinct())
    for stage in stages:
        stage.current = stage.active_delay()
    return stages


@require_POST
@org_required
def stage_delay(request, stage_id):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    # C18: een podium dat uitloopt. Knoppen met een totaal in plaats van een
    # getal intypen of optellen: wie naast het podium staat heeft één hand
    # vrij, en een dubbele tik verandert dan niets.
    # Kort vastzetten: twee tikken tegelijk mogen elkaar niet overschrijven.
    with transaction.atomic():
        stage = get_object_or_404(Stage.objects.select_for_update(), edition=edition, pk=stage_id)
        try:
            minutes = int(request.POST.get("minuten", ""))
        except ValueError:
            minutes = -1
        if minutes != 0 and minutes not in DELAY_CHOICES:
            messages.error(request, "Kies hoeveel minuten het podium uitloopt.")
            return redirect("bezoekers_crowd")
        # "Op tijd" ruimt altijd op, ook een vergeten uitloop van gisteren.
        if minutes == stage.active_delay() and (minutes or not stage.delay_minutes):
            # Dubbele tik, of een collega was net eerder: niets te doen.
            return redirect(reverse("bezoekers_crowd") + f"#podium-{stage.pk}")
        if minutes and not stage.active_delay():
            # Vanaf nu: wat al voorbij is, schuift niet meer op.
            stage.delay_since = timezone.now()
        stage.delay_minutes = minutes
        if not minutes:
            stage.delay_since = None
        stage.save(update_fields=["delay_minutes", "delay_since"])
    record_event("bezoekers.stage_delay", target=stage, details={"minutes": minutes})
    content.changed()
    if minutes:
        messages.success(request, f"{stage.name} loopt {minutes} minuten uit. De app en de herinneringen schuiven mee.")
    else:
        messages.success(request, f"{stage.name} loopt weer op tijd.")
    return redirect(reverse("bezoekers_crowd") + f"#podium-{stage.pk}")


@require_POST
@org_required
def crowd_set(request, poi_id):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    poi = get_object_or_404(_crowd_pois(edition), pk=poi_id)
    value = request.POST.get("crowd", "")
    if value not in Poi.Crowd.values and value != "":
        messages.error(request, "Kies rustig, druk of heel druk.")
        return redirect("bezoekers_crowd")
    poi.crowd = value
    poi.crowd_at = timezone.now() if value else None
    poi.save(update_fields=["crowd", "crowd_at"])
    record_event("bezoekers.crowd", target=poi, details={"name": poi.name, "crowd": value or "onbekend"})
    content.changed()
    label = dict(Poi.Crowd.choices).get(value, "niet bekend")
    messages.success(request, f"{poi.name}: {label.lower()}.")
    return redirect(reverse("bezoekers_crowd") + f"#punt-{poi.pk}")
