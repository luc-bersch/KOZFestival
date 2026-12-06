"""Het scherm Vergoedingen: alleen voor beheerders.

Hier bevestigt een beheerder de wettelijke bedragen van het jaar, zet hij de
regels voor de opbouwploeg klaar, ziet hij wie boven het maandmaximum komt en
boekt hij een vast bedrag voor de organisatie. Het uitbetalen zelf (het
bankbestand) blijft bij Tegoeden, Uitbetalen in de urenmodule.
"""

import uuid
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone

from uren.audit import record_event
from uren.decorators import admin_required
from uren.models import CreditEntry
from uren.security import require_recent_passkey
from uren.services import other_active_admin_exists

from . import allowance, limits
from .models import AllowanceLimits

MAX_FLAT_AMOUNT = Decimal("2500")


class LimitsForm(forms.ModelForm):
    class Meta:
        model = AllowanceLimits
        fields = ["hourly", "hourly_young", "monthly", "yearly"]

    def clean(self):
        cleaned = super().clean()
        for name, (low, high) in allowance.SANE.items():
            value = cleaned.get(name)
            if value is not None and not low <= value <= high:
                self.add_error(name, f"Verwacht een bedrag tussen {low} en {high} euro.")
        return cleaned


class FlatAmountForm(forms.Form):
    amount = forms.DecimalField(
        label="Bedrag per persoon", min_value=Decimal("0.01"), max_value=MAX_FLAT_AMOUNT,
        decimal_places=2, widget=forms.NumberInput(attrs={"step": "0.01", "inputmode": "decimal"}),
    )
    reason = forms.CharField(
        label="Omschrijving", max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Onkostenvergoeding KOZ 2027"}),
    )
    operation = forms.UUIDField(widget=forms.HiddenInput)

    def clean_reason(self):
        return self.cleaned_data["reason"].strip()


def _book_flat_amount(request, form, kind):
    """Boekt hetzelfde bedrag als correctie bij elk gekozen organisatielid.

    Elke boeking krijgt een vaste identiteit, afgeleid van het formulier en het
    account: twee keer verzenden boekt dus niet twee keer.
    """
    chosen = set(request.POST.getlist("accounts"))
    people = [user for user in allowance.organisation_crew() if str(user.pk) in chosen]
    skip_self = other_active_admin_exists(request.user)
    booked = skipped = 0
    with transaction.atomic():
        for user in people:
            if user.pk == request.user.pk and skip_self:
                skipped += 1
                continue
            operation_id = uuid.uuid5(form.cleaned_data["operation"], str(user.pk))
            if CreditEntry.objects.filter(operation_id=operation_id).exists():
                continue
            entry = CreditEntry.objects.create(
                operation_id=operation_id, user=user, credit_type=kind,
                kind=CreditEntry.Kind.ADJUSTMENT, amount=form.cleaned_data["amount"],
                hours_cycle=user.current_hours_cycle, reason=form.cleaned_data["reason"],
                created_by=request.user,
            )
            record_event(
                "credits.adjustment_created",
                target=entry,
                details={
                    "account": user.get_full_name(), "credit_type": kind.key,
                    "amount": str(entry.amount), "reason": entry.reason,
                },
            )
            booked += 1
    return booked, skipped


@admin_required
def allowance_page(request):
    today = timezone.localdate()
    current = allowance.confirmed(today)
    pending = allowance.proposal(today)
    kind = allowance.credit_type()
    action = request.POST.get("action", "") if request.method == "POST" else ""

    limits_form = LimitsForm(
        request.POST if action == "bedragen" else None, instance=pending or current, prefix="bedragen"
    )
    flat_form = FlatAmountForm(
        request.POST if action == "vast_bedrag" else None,
        prefix="vast", initial={"operation": uuid.uuid4()},
    )

    if request.method == "POST":
        require_recent_passkey(request)
        blocked = limits.limited(request, limits.WRITE)
        if blocked:
            return blocked

        if action == "ophalen":
            found = allowance.fetch(today.year)
            if found is None:
                messages.error(
                    request,
                    f"De Belastingdienst noemt de bedragen voor {today.year} nog niet, "
                    "of de pagina was niet te lezen. Vul ze zelf in.",
                )
            else:
                row = AllowanceLimits.objects.filter(year=today.year).first() or AllowanceLimits(year=today.year)
                if row.pk and row.is_confirmed:
                    # Bevestigde bedragen blijven gelden tot een beheerder
                    # andere bevestigt. Opnieuw ophalen haalt de bevestiging
                    # dus niet weg: dan zouden stil de bedragen van vorig jaar
                    # weer gelden.
                    if all(getattr(row, name) == value for name, value in found.items()):
                        AllowanceLimits.objects.filter(pk=row.pk).update(checked_at=timezone.now())
                        messages.success(
                            request, "De Belastingdienst noemt dezelfde bedragen als hier al bevestigd zijn."
                        )
                    else:
                        messages.warning(
                            request,
                            "De Belastingdienst noemt nu andere bedragen: "
                            f"{found['hourly']} per uur ({found['hourly_young']} onder de 21), "
                            f"{found['monthly']} per maand en {found['yearly']} per jaar. "
                            "De bevestigde bedragen blijven gelden; pas ze hieronder aan en bevestig ze.",
                        )
                    return redirect("festival_allowance")
                for name, value in found.items():
                    setattr(row, name, value)
                row.fetched, row.checked_at = True, timezone.now()
                row.confirmed_at = row.confirmed_by = None
                row.save()
                messages.success(request, "De bedragen zijn opgehaald. Controleer en bevestig ze.")
            return redirect("festival_allowance")

        if action == "bedragen" and limits_form.is_valid():
            row = limits_form.save(commit=False)
            if row.year != today.year:
                # De bedragen van een eerder jaar blijven staan; dit wordt de
                # rij van het lopende jaar.
                row.pk, row.year, row.fetched = None, today.year, False
            row.confirmed_at, row.confirmed_by = timezone.now(), request.user
            row.save()
            changes = allowance.apply(row, request.user)
            record_event(
                "festival.allowance_confirmed",
                target=row,
                details={
                    "year": row.year, "hourly": str(row.hourly), "monthly": str(row.monthly),
                    "yearly": str(row.yearly), "changes": changes,
                },
            )
            messages.success(request, f"De bedragen voor {row.year} zijn bevestigd. " + " ".join(changes))
            return redirect("festival_allowance")

        if action == "inrichten" and current:
            changes = allowance.apply(current, request.user)
            if changes:
                record_event("festival.allowance_applied", target=current, details={"changes": changes})
            messages.success(request, " ".join(changes) or "Alles stond al goed.")
            return redirect("festival_allowance")

        if action == "vast_bedrag" and flat_form.is_valid():
            if kind is None:
                messages.error(request, "Richt eerst de vergoeding in.")
            else:
                booked, skipped = _book_flat_amount(request, flat_form, kind)
                note = " Je eigen account is overgeslagen: dat boekt een andere beheerder." if skipped else ""
                if booked:
                    messages.success(
                        request,
                        f"{kind.format_amount(flat_form.cleaned_data['amount'])} geboekt bij "
                        f"{booked} {'persoon' if booked == 1 else 'personen'}. "
                        "Uitbetalen doe je onder Tegoeden, Uitbetalen." + note,
                    )
                else:
                    messages.error(request, "Er is niets geboekt. Kies minstens één persoon." + note)
                return redirect("festival_allowance")

    state = allowance.status()
    return render(
        request,
        "festival/allowance.html",
        {
            "today": today,
            "current": current,
            "pending": pending,
            "outdated": bool(current and current.year < today.year),
            "limits_form": limits_form,
            "flat_form": flat_form,
            "state": state,
            "ready": bool(state["hourly"]) and not state["missing_days"] and not state["stale_rules"],
            # Na een fout blijft staan wie er was aangevinkt; bij een vers
            # scherm staat iedereen aan.
            "flat_chosen": (
                {int(pk) for pk in request.POST.getlist("accounts") if pk.isdecimal()}
                if action == "vast_bedrag"
                else None
            ),
            "over": allowance.monthly_overview(current),
            "groups": allowance.group_hours(),
            "organisation": allowance.organisation_crew(),
            "open_form": action if action in ("bedragen", "vast_bedrag") else "",
            "source_url": allowance.SOURCE_URL,
            "teardown_amount": allowance.TEARDOWN_AMOUNT,
        },
    )
