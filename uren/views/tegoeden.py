"""Tegoeden: eigen saldo en het tegoedenbeheer."""

import csv
import re
import secrets
import uuid

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models import (
    ProtectedError,
    Q,
)
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import SimpleLazyObject
from django.views.decorators.http import require_POST

from .. import iban as iban_tools
from ..audit import record_event
from ..credits import (
    CREDIT_TABLE_MARKER,
    render_credits_content,
    render_credits_page,
)
from ..credits_engine import (
    build_context,
    summarise,
)
from ..decorators import (
    active_operator_required,
    admin_required,
    volunteer_required,
)
from ..exports import export_credits, safe_spreadsheet_value
from ..forms import (
    AdminPayoutAccountForm,
    CreditAdjustmentForm,
    CreditConditionForm,
    CreditExclusionForm,
    CreditHandoutForm,
    CreditRuleForm,
    CreditsPageForm,
    CreditTypeForm,
    PayoutBatchForm,
    PayoutReversalForm,
    SpecialDayForm,
)
from ..models import (
    CreditCondition,
    CreditEntry,
    CreditPayoutBatch,
    CreditRule,
    CreditsPage,
    CreditType,
    PayoutAccount,
    PlatformSettings,
    SpecialDay,
    User,
)
from ..payouts import (
    BankRejectionRequired,
    claim_bank_file,
    create_batch,
    names_look_alike,
    payout_preview,
    record_handout,
    reverse_batch,
)
from ..rate_limits import (
    EXPORT,
    enforce,
    user_identity,
)
from ..rich_text import sanitize_credits_html
from ..security import (
    require_recent_passkey,
)
from ..sepa import build_credit_transfer
from ..services import (
    other_active_admin_exists,
)
from .common import (
    BALANCE_LIST_LIMIT,
    _booking_operation,
    _credits_admin_context,
    _deliver_export,
    _posted_action,
    _refuse_reversed_bank_file,
)


@active_operator_required
def credits(request):
    page = CreditsPage.objects.filter(pk=1).first()
    if not page:
        page = CreditsPage(pk=1)
    if not page.enabled and not request.user.is_admin:
        raise Http404
    summary = summarise(request.user)
    rendered = render_credits_content(
        sanitize_credits_html(page.content),
        summary.approved_minutes,
        page.calculation_rounding,
        page.display_rounding,
    )
    rendered = render_credits_page(
        rendered,
        summary=summary,
        page=page,
        user=request.user,
    )
    if not request.user.is_admin:
        # Een onbekende placeholder blijft voor beheerders zichtbaar staan (zo
        # zie je de tikfout); een vrijwilliger hoeft "%ONBEKEND" niet te lezen.
        rendered = re.sub(r"%[A-Z][A-Z0-9_]*(?:\|[a-z0-9]+)?", "", rendered)
    # %TEGOEDENTABEL bepaalt waar de tabel komt. Staat hij er niet, dan gaat de
    # tabel boven de tekst: die is de reden dat iemand de pagina opent.
    before, marker, after = rendered.partition(CREDIT_TABLE_MARKER)
    rows = [
        result
        for result in summary.results
        if result.credit_type.visible_on_page and result.worth_showing
    ]
    return render(
        request,
        "uren/credits.html",
        {
            "credits_page": page,
            "content_before": before,
            "content_after": after,
            "table_inline": bool(marker),
            "credit_rows": rows,
            "summary": summary,
        },
    )


@admin_required
def credits_edit(request):
    page, _ = CreditsPage.objects.get_or_create(pk=1)
    form = CreditsPageForm(request.POST or None, instance=page)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        page = form.save(commit=False)
        page.updated_by = request.user
        page.save()
        record_event(
            "credits.updated",
            target=page,
            details={
                "enabled": page.enabled,
                "display_rounding": page.display_rounding,
                "calculation_rounding": page.calculation_rounding,
            },
        )
        messages.success(request, "De pagina Tegoeden is bijgewerkt.")
        return redirect("credits_edit")
    return render(
        request,
        "uren/credits_edit.html",
        {
            "form": form,
            "credits_page": page,
            "credits_editor_html": sanitize_credits_html(form["content"].value()),
            "credit_types": CreditType.objects.filter(active=True),
            "special_days": SpecialDay.objects.filter(active=True),
            **_credits_admin_context("tekst"),
        },
    )


@admin_required
def credit_types(request):
    form = CreditTypeForm(request.POST or None, prefix="soort")
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        credit_type = form.save()
        record_event(
            "credits.type_created",
            target=credit_type,
            details={
                "key": credit_type.key,
                "name": credit_type.name,
                "unit": credit_type.unit,
            },
        )
        messages.success(request, f"Tegoedsoort ‘{credit_type.name}’ is aangemaakt.")
        return redirect("credit_types")
    return render(
        request,
        "uren/credits_types.html",
        {
            "form": form,
            "credit_types": CreditType.objects.all(),
            **_credits_admin_context("soorten"),
        },
    )


@admin_required
def credit_type_edit(request, type_id):
    credit_type = get_object_or_404(CreditType, pk=type_id)
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "name": credit_type.name,
        "unit": credit_type.unit,
        "payable": credit_type.payable,
        "annual_max": str(credit_type.annual_max) if credit_type.annual_max is not None else None,
        "active": credit_type.active,
    }
    form = CreditTypeForm(request.POST or None, instance=credit_type)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        credit_type = form.save()
        record_event(
            "credits.type_updated",
            target=credit_type,
            details={
                "key": credit_type.key,
                "old": old,
                "new": {
                    "name": credit_type.name,
                    "unit": credit_type.unit,
                    "payable": credit_type.payable,
                    "annual_max": (
                        str(credit_type.annual_max)
                        if credit_type.annual_max is not None else None
                    ),
                    "active": credit_type.active,
                },
            },
        )
        messages.success(request, "De tegoedsoort is bijgewerkt.")
        return redirect("credit_types")
    return render(
        request,
        "uren/credits_object_edit.html",
        {
            "title": "Tegoedsoort aanpassen",
            "intro": "",
            "form": form,
            "back_url": reverse("credit_types"),
            "back_label": "Soorten",
        },
    )


@require_POST
@admin_required
def credit_type_delete(request, type_id):
    require_recent_passkey(request)
    credit_type = get_object_or_404(CreditType, pk=type_id)
    details = {"key": credit_type.key, "name": credit_type.name}
    try:
        credit_type.delete()
    except ProtectedError:
        messages.error(
            request,
            f"‘{credit_type.name}’ is nog in gebruik en kan niet worden "
            "verwijderd. Zet de soort op inactief om hem uit te faseren.",
        )
        return redirect("credit_types")
    record_event("credits.type_deleted", details=details)
    messages.success(request, f"Tegoedsoort ‘{details['name']}’ is verwijderd.")
    return redirect("credit_types")


@admin_required
def special_days(request):
    form = SpecialDayForm(request.POST or None, prefix="dag")
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        day = form.save(commit=False)
        day.created_by = request.user
        day.save()
        record_event(
            "credits.specialday_created",
            target=day,
            details={
                "key": day.key,
                "name": day.name,
                "starts_at": day.starts_at.isoformat(),
                "ends_at": day.ends_at.isoformat(),
                "series": day.series_label,
            },
        )
        messages.success(request, f"Speciale dag ‘{day.name}’ is aangemaakt.")
        return redirect("special_days")
    return render(
        request,
        "uren/credits_days.html",
        {
            "form": form,
            "special_days": SpecialDay.objects.all(),
            **_credits_admin_context("dagen"),
        },
    )


@admin_required
def special_day_edit(request, day_id):
    day = get_object_or_404(SpecialDay, pk=day_id)
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "name": day.name,
        "starts_at": day.starts_at.isoformat(),
        "ends_at": day.ends_at.isoformat(),
        "series": day.series_label,
        "active": day.active,
    }
    form = SpecialDayForm(request.POST or None, instance=day)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        day = form.save()
        record_event(
            "credits.specialday_updated",
            target=day,
            details={
                "key": day.key,
                "old": old,
                "new": {
                    "name": day.name,
                    "starts_at": day.starts_at.isoformat(),
                    "ends_at": day.ends_at.isoformat(),
                    "series": day.series_label,
                    "active": day.active,
                },
            },
        )
        messages.success(request, "De speciale dag is bijgewerkt.")
        return redirect("special_days")
    return render(
        request,
        "uren/credits_object_edit.html",
        {
            "title": "Speciale dag aanpassen",
            "intro": "",
            "form": form,
            "back_url": reverse("special_days"),
            "back_label": "Speciale dagen",
        },
    )


@require_POST
@admin_required
def special_day_delete(request, day_id):
    require_recent_passkey(request)
    day = get_object_or_404(SpecialDay, pk=day_id)
    details = {"key": day.key, "name": day.name}
    try:
        day.delete()
    except ProtectedError:
        messages.error(
            request,
            f"‘{day.name}’ wordt nog door een tegoedregel gebruikt en kan niet "
            "worden verwijderd. Zet de dag op inactief om hem uit te faseren.",
        )
        return redirect("special_days")
    record_event("credits.specialday_deleted", details=details)
    messages.success(request, f"Speciale dag ‘{details['name']}’ is verwijderd.")
    return redirect("special_days")


@admin_required
def credit_rules(request):
    form = CreditRuleForm(request.POST or None, prefix="regel")
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        rule = form.save(commit=False)
        rule.created_by = request.user
        rule.save()
        form.save_m2m()
        record_event(
            "credits.rule_created",
            target=rule,
            details={
                "name": rule.name,
                "credit_type": rule.credit_type.key,
                "payout_kind": rule.payout_kind,
                "amount": str(rule.amount),
                "active": rule.active,
            },
        )
        messages.success(
            request,
            f"Regel ‘{rule.name}’ is aangemaakt en telt al mee."
            if rule.active
            else (
                f"Regel ‘{rule.name}’ is aangemaakt en staat nog uit. Voeg hieronder "
                "de voorwaarden toe en zet hem daarna aan."
            ),
        )
        return redirect("credit_rule_edit", rule_id=rule.pk)
    rules = (
        CreditRule.objects.select_related("credit_type", "hours_special_day")
        .prefetch_related("conditions__special_day")
        .all()
    )
    return render(
        request,
        "uren/credits_rules.html",
        {
            "form": form,
            "rules": rules,
            **_credits_admin_context("regels"),
        },
    )


@admin_required
def credit_rule_edit(request, rule_id):
    rule = get_object_or_404(
        CreditRule.objects.select_related("credit_type"), pk=rule_id
    )
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "name": rule.name,
        "amount": str(rule.amount),
        "active": rule.active,
    }
    action = _posted_action(request, "regel")
    rule_form = CreditRuleForm(
        request.POST if action == "regel" else None,
        instance=rule,
    )
    condition_form = CreditConditionForm(
        request.POST if action == "voorwaarde" else None,
        prefix="voorwaarde",
    )
    if request.method == "POST" and action == "regel" and rule_form.is_valid():
        require_recent_passkey(request)
        rule = rule_form.save()
        record_event(
            "credits.rule_updated",
            target=rule,
            details={
                "old": old,
                "new": {
                    "name": rule.name,
                    "amount": str(rule.amount),
                    "active": rule.active,
                },
            },
        )
        messages.success(request, "De regel is bijgewerkt.")
        return redirect("credit_rule_edit", rule_id=rule.pk)
    if request.method == "POST" and action == "voorwaarde" and condition_form.is_valid():
        require_recent_passkey(request)
        condition = condition_form.save(commit=False)
        condition.rule = rule
        condition.save()
        record_event(
            "credits.condition_created",
            target=condition,
            details={"rule": rule.name, "condition": condition.describe()},
        )
        messages.success(request, "De voorwaarde is toegevoegd.")
        return redirect("credit_rule_edit", rule_id=rule.pk)
    return render(
        request,
        "uren/credits_rule_edit.html",
        {
            "rule": rule,
            "form": rule_form,
            "condition_form": condition_form,
            "conditions": rule.conditions.select_related("special_day"),
            **_credits_admin_context("regels"),
        },
    )


@require_POST
@admin_required
def credit_rule_toggle(request, rule_id):
    """Zet een regel aan of uit, zonder de rest van het formulier."""
    require_recent_passkey(request)
    rule = get_object_or_404(CreditRule, pk=rule_id)
    wanted = request.POST.get("active") in ("1", "true", "on")
    if rule.active != wanted:
        old = rule.active
        rule.active = wanted
        rule.save(update_fields=("active", "updated_at"))
        record_event(
            "credits.rule_updated",
            target=rule,
            details={
                "old": {"name": rule.name, "active": old},
                "new": {"name": rule.name, "active": wanted},
            },
        )
    messages.success(
        request,
        f"Regel ‘{rule.name}’ telt nu mee."
        if wanted
        else f"Regel ‘{rule.name}’ staat uit.",
    )
    target = request.POST.get("terug")
    if target == "lijst":
        return redirect("credit_rules")
    return redirect("credit_rule_edit", rule_id=rule.pk)


@require_POST
@admin_required
def credit_rule_delete(request, rule_id):
    require_recent_passkey(request)
    rule = get_object_or_404(CreditRule, pk=rule_id)
    details = {"name": rule.name, "credit_type": rule.credit_type.key}
    try:
        rule.delete()
    except ProtectedError:
        messages.error(
            request,
            f"‘{rule.name}’ is nog in gebruik en kan niet worden verwijderd. "
            "Zet de regel op inactief om hem uit te faseren.",
        )
        return redirect("credit_rules")
    record_event("credits.rule_deleted", details=details)
    messages.success(request, f"Regel ‘{details['name']}’ is verwijderd.")
    return redirect("credit_rules")


@require_POST
@admin_required
def credit_condition_delete(request, condition_id):
    require_recent_passkey(request)
    condition = get_object_or_404(
        CreditCondition.objects.select_related("rule"), pk=condition_id
    )
    rule = condition.rule
    details = {"rule": rule.name, "condition": condition.describe()}
    condition.delete()
    record_event("credits.condition_deleted", details=details)
    messages.success(request, "De voorwaarde is verwijderd.")
    return redirect("credit_rule_edit", rule_id=rule.pk)


@admin_required
def credit_balances(request):
    search = request.GET.get("zoek", "").strip()
    accounts = User.objects.exclude(status=User.Status.DELETED).order_by(
        "full_name", "username"
    )
    if search:
        accounts = accounts.filter(
            Q(full_name__icontains=search) | Q(username__icontains=search)
        )
    total = accounts.count()
    rows = []
    # Soorten, regels en dagen zijn voor iedereen hetzelfde; die hoeven niet per
    # rij opnieuw uit de database te komen.
    context = build_context()
    for account in accounts[:BALANCE_LIST_LIMIT].select_related("payout_account"):
        summary = summarise(account, context=context, with_pending=False)
        rows.append(
            {
                "account": account,
                "results": [
                    result
                    for result in summary.results
                    if result.has_history or result.balance
                ],
            }
        )
    return render(
        request,
        "uren/credits_balances.html",
        {
            "rows": rows,
            "search": search,
            "total": total,
            "limit": BALANCE_LIST_LIMIT,
            "truncated": total > BALANCE_LIST_LIMIT,
            **_credits_admin_context("saldi"),
        },
    )


@admin_required
def credit_balance_detail(request, user_id):
    account = get_object_or_404(
        User.objects.exclude(status=User.Status.DELETED), pk=user_id
    )
    action = _posted_action(request, "")
    adjustment_form = CreditAdjustmentForm(
        request.POST if action == "correctie" else None, prefix="correctie"
    )
    handout_form = CreditHandoutForm(
        request.POST if action == "uitreiken" else None, prefix="uitreiken"
    )
    exclusion_form = CreditExclusionForm(
        request.POST if action == "uitsluiting" else None,
        instance=account,
        prefix="uitsluiting",
    )

    # Functiescheiding (FB-002) ook voor geld: wie beheerder is, boekt niet op
    # het eigen saldo en keurt de eigen rekening niet goed zolang er een
    # andere beheerder is die dat kan doen.
    if (
        request.method == "POST"
        and account.pk == request.user.pk
        and action in ("correctie", "uitreiken", "uitbetaling_invullen", "uitbetaling_goedkeuren")
        and other_active_admin_exists(request.user)
    ):
        messages.error(request, "Dit legt een andere beheerder vast voor jouw eigen account.")
        return redirect("credit_balance_detail", user_id=account.pk)

    if request.method == "POST" and action == "correctie" and adjustment_form.is_valid():
        require_recent_passkey(request)
        operation_id, repeated = _booking_operation(request, account, CreditEntry.Kind.ADJUSTMENT,
            adjustment_form.cleaned_data["credit_type"], adjustment_form.cleaned_data["amount"], adjustment_form.cleaned_data["reason"])
        if repeated:
            return redirect("credit_balance_detail", user_id=account.pk)
        entry = CreditEntry.objects.create(
            operation_id=operation_id,
            user=account,
            credit_type=adjustment_form.cleaned_data["credit_type"],
            kind=CreditEntry.Kind.ADJUSTMENT,
            amount=adjustment_form.cleaned_data["amount"],
            hours_cycle=account.current_hours_cycle,
            reason=adjustment_form.cleaned_data["reason"],
            created_by=request.user,
        )
        record_event(
            "credits.adjustment_created",
            target=entry,
            details={
                "account": account.get_full_name(),
                "credit_type": entry.credit_type.key,
                "amount": str(entry.amount),
                "reason": entry.reason,
            },
        )
        messages.success(request, "De correctie is geboekt.")
        return redirect("credit_balance_detail", user_id=account.pk)

    if request.method == "POST" and action == "uitreiken" and handout_form.is_valid():
        require_recent_passkey(request)
        operation_id, repeated = _booking_operation(request, account, CreditEntry.Kind.PAYOUT,
            handout_form.cleaned_data["credit_type"], -handout_form.cleaned_data["amount"], handout_form.cleaned_data["reason"])
        if repeated:
            return redirect("credit_balance_detail", user_id=account.pk)
        try:
            entry = record_handout(
                account=account,
                credit_type=handout_form.cleaned_data["credit_type"],
                amount=handout_form.cleaned_data["amount"],
                reason=handout_form.cleaned_data["reason"],
                actor=request.user,
                operation_id=operation_id,
            )
        except ValidationError as exc:
            handout_form.add_error("amount", exc.messages)
        else:
            record_event(
                "credits.handout_recorded",
                target=entry,
                details={
                    "account": account.get_full_name(),
                    "credit_type": entry.credit_type.key,
                    "amount": str(-entry.amount),
                    "reason": entry.reason,
                },
            )
            messages.success(request, "Het uitreiken is vastgelegd.")
            return redirect("credit_balance_detail", user_id=account.pk)

    if request.method == "POST" and action == "uitbetaling_invullen":
        require_recent_passkey(request)
        payout = getattr(account, "payout_account", None)
        admin_payout_form = AdminPayoutAccountForm(request.POST, instance=payout)
        if admin_payout_form.is_valid():
            payout = admin_payout_form.save(commit=False)
            payout.user = account
            payout.filled_by = request.user
            if other_active_admin_exists(request.user):
                # Een rekeningnummer dat een beheerder voor een ander invult,
                # gaat pas mee na akkoord van een tweede beheerder: anders kan
                # één persoon geld naar een eigen rekening laten gaan.
                payout.check_status = PayoutAccount.Check.MISMATCH
                payout.checked_by = None
                payout.checked_at = None
            else:
                # De enige beheerder: diens bevestiging is de controle.
                payout.check_status = PayoutAccount.Check.VERIFIED
                payout.checked_by = request.user
                payout.checked_at = timezone.now()
            payout.save()
            record_event(
                "account.payout_filled_by_admin",
                target=account,
                details={
                    "iban_laatste_vier": iban_tools.last_digits(payout.iban),
                    "holder_name": payout.holder_name,
                },
            )
            messages.success(
                request,
                f"De uitbetaalgegevens van {account.get_full_name()} zijn "
                "vastgelegd.",
            )
            return redirect("credit_balance_detail", user_id=account.pk)
    else:
        admin_payout_form = AdminPayoutAccountForm(
            instance=getattr(account, "payout_account", None)
        )

    if request.method == "POST" and action in ("uitbetaling_goedkeuren", "uitbetaling_afkeuren"):
        require_recent_passkey(request)
        payout = getattr(account, "payout_account", None)
        if payout is None:
            messages.error(request, "Dit account heeft geen uitbetaalgegevens.")
            return redirect("credit_balance_detail", user_id=account.pk)
        if not secrets.compare_digest(request.POST.get("payout_fingerprint", ""), payout.fingerprint):
            messages.error(request, "De uitbetaalgegevens zijn gewijzigd. Beoordeel de actuele gegevens opnieuw.")
            return redirect("credit_balance_detail", user_id=account.pk)
        approved = action == "uitbetaling_goedkeuren"
        if approved and payout.filled_by_id == request.user.pk and other_active_admin_exists(request.user):
            messages.error(request, "Je hebt deze gegevens zelf ingevuld; een andere beheerder keurt ze goed.")
            return redirect("credit_balance_detail", user_id=account.pk)
        payout.check_status = (
            PayoutAccount.Check.VERIFIED if approved else PayoutAccount.Check.MISMATCH
        )
        # ``filled_by`` blijft staan, ook bij blokkeren: anders kon de
        # beheerder die het nummer zelf invulde het eerst blokkeren en daarna
        # in zijn eentje goedkeuren, en was de tweede beheerder omzeild.
        payout.checked_by = request.user
        payout.checked_at = timezone.now()
        payout.save(update_fields=("check_status", "checked_by", "checked_at", "updated_at"))
        record_event(
            "account.payout_verified" if approved else "account.payout_rejected",
            target=account,
            details={
                "iban_laatste_vier": iban_tools.last_digits(payout.iban),
                "holder_name": payout.holder_name,
            },
        )
        messages.success(
            request,
            "De uitbetaalgegevens zijn goedgekeurd."
            if approved
            else "De uitbetaalgegevens zijn afgekeurd.",
        )
        return redirect("credit_balance_detail", user_id=account.pk)

    if (
        request.method == "POST"
        and action == "uitsluiting"
        and exclusion_form.is_valid()
    ):
        require_recent_passkey(request)
        was_excluded = User.objects.filter(
            pk=account.pk, credits_excluded=True
        ).exists()
        account = exclusion_form.save()
        record_event(
            "account.credits_exclusion_updated",
            target=account,
            details={
                "was_excluded": was_excluded,
                "excluded": account.credits_excluded,
                "reason": account.credits_excluded_reason,
            },
        )
        messages.success(request, "De uitsluiting is opgeslagen.")
        return redirect("credit_balance_detail", user_id=account.pk)

    summary = summarise(account)
    return render(
        request,
        "uren/credits_balance_detail.html",
        {
            "account": account,
            "summary": summary,
            "booking_adjustment": str(uuid.uuid4()),
            "booking_handout": str(uuid.uuid4()),
            "payout": getattr(account, "payout_account", None),
            "admin_payout_form": admin_payout_form,
            "payout_required": PlatformSettings.current().payout_account_required,
            "name_matches": (
                names_look_alike(
                    account.payout_account.holder_name, account.get_full_name()
                )
                if hasattr(account, "payout_account")
                else None
            ),
            "adjustment_form": adjustment_form,
            "handout_form": handout_form,
            "exclusion_form": exclusion_form,
            "ledger": (
                CreditEntry.objects.filter(user=account)
                .select_related("credit_type", "created_by")[:50]
            ),
            **_credits_admin_context("saldi"),
        },
    )


@admin_required
def credit_payouts(request):
    platform = PlatformSettings.current()
    form = PayoutBatchForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        if not platform.payout_ready:
            messages.error(
                request,
                "Vul eerst de rekening van de vereniging in bij Beheer → Platform.",
            )
            return redirect("credit_payouts")
        try:
            batch, preview = create_batch(
                actor=request.user,
                execution_date=form.cleaned_data["execution_date"],
                platform=platform,
            )
        except (IntegrityError, ValueError) as exc:
            messages.error(
                request,
                f"De uitbetaalronde kon niet worden vastgelegd: {exc}",
            )
            return redirect("credit_payouts")
        if batch is None:
            messages.info(
                request,
                "Er staat op dit moment niemand klaar voor een uitbetaling.",
            )
            return redirect("credit_payouts")
        record_event(
            "credits.batch_created",
            target=batch,
            details={
                "reference": batch.reference,
                "lines": batch.lines.count(),
                "total": str(batch.total),
                "execution_date": batch.execution_date.isoformat(),
            },
        )
        messages.success(
            request,
            f"Uitbetaalronde {batch.reference} is vastgelegd. "
            "Haal het bankbestand hieronder op.",
        )
        return redirect("credit_payout_detail", batch_id=batch.pk)

    # Lui en via TemplateResponse: het overzicht (seconden rekenwerk bij
    # honderden saldi) wordt pas na de view opgebouwd, dus ná het loslaten van
    # de domeinlock die de middleware om elke POST zet. Een afgekeurd formulier
    # hield anders het klokken bij de ingang op (W-FB-05).
    preview = SimpleLazyObject(
        lambda: payout_preview(
            template=platform.payout_remittance_template,
            platform_name=platform.name,
        )
    )
    return TemplateResponse(
        request,
        "uren/credits_payouts.html",
        {
            "form": form,
            "preview": preview,
            "platform": platform,
            "batches": CreditPayoutBatch.objects.all()[:20],
            **_credits_admin_context("uitbetalen"),
        },
    )


@admin_required
def credit_payout_detail(request, batch_id):
    batch = get_object_or_404(
        CreditPayoutBatch.objects.prefetch_related("lines__user"), pk=batch_id
    )
    if request.method == "POST" and request.POST.get("actie") == "bank_uitgevoerd":
        require_recent_passkey(request)
        if batch.status == CreditPayoutBatch.Status.FINAL and not batch.file_downloaded_at:
            messages.error(request, "Download eerst het bankbestand; pas daarna kan de bank de ronde uitvoeren.")
        elif batch.status == CreditPayoutBatch.Status.FINAL:
            batch.status = CreditPayoutBatch.Status.SETTLED
            batch.settled_at = timezone.now()
            batch.save(update_fields=("status", "settled_at"))
            record_event("credits.batch_settled", target=batch)
        return redirect("credit_payout_detail", batch_id=batch.pk)
    return render(
        request,
        "uren/credits_payout_detail.html",
        {
            "batch": batch,
            "lines": batch.lines.all(),
            "reversal_form": PayoutReversalForm(batch=batch),
            **_credits_admin_context("uitbetalen"),
        },
    )


@admin_required
def credit_payout_file(request, batch_id):
    """Het bankbestand, elke keer opnieuw opgebouwd uit de vastgelegde regels.

    Het bevat de rekeningnummers van alle vrijwilligers tegelijk en komt daarom
    nooit op schijf te staan. Een teruggedraaide ronde levert het niet meer op:
    haar bedragen staan weer op het saldo en gaan mee in de volgende ronde, dus
    een tweede uitvoerbaar bestand voor hetzelfde geld mag niet bestaan.
    """
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    batch = get_object_or_404(CreditPayoutBatch, pk=batch_id)
    # Ophalen legt vast dat het bestand is gedownload. Dat mag alleen vanaf
    # de eigen pagina (of het adres zelf intikken) gebeuren, niet via een link
    # op een andere site waar een beheerder op klikt.
    if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
        messages.error(request, "Haal het bankbestand op met de knop op deze pagina.")
        return redirect("credit_payout_detail", batch_id=batch.pk)
    if batch.reversed:
        return _refuse_reversed_bank_file(request, batch)
    try:
        require_recent_passkey(request)
    except PermissionDenied:
        messages.error(
            request,
            "Bevestig met de schermvergrendeling van je toestel en probeer het opnieuw.",
        )
        return redirect("credit_payout_detail", batch_id=batch.pk)
    lines = list(batch.lines.all())
    if any(not line.iban for line in lines):
        return HttpResponse("Deze ronde is geanonimiseerd en is geen uitvoerbare bankopdracht meer.", status=410)
    # Onder de rijvergrendeling opnieuw kijken: een terugdraaiing die net vóór
    # deze regel binnenkwam, wint.
    claimed = claim_bank_file(batch)
    if claimed is None:
        return _refuse_reversed_bank_file(request, batch)
    payload = build_credit_transfer(claimed, lines, created_at=claimed.created_at)
    record_event(
        "credits.batch_downloaded",
        target=claimed,
        details={"reference": claimed.reference, "lines": len(lines)},
    )
    response = HttpResponse(payload, content_type="application/xml")
    response["Content-Disposition"] = (
        f'attachment; filename="{claimed.reference}.xml"'
    )
    return response


@admin_required
def credit_payout_overview(request, batch_id):
    """Een overzicht van een ronde dat bij geen enkele bank in te dienen is.

    Bedoeld als bewijs van wat er is aangeboden, vooral bij een teruggedraaide
    ronde. Geen pain.001 en geen volledige rekeningnummers: sommige banken
    lezen ook CSV-batches in, en met alleen de laatste cijfers kan dat niet.
    """
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    batch = get_object_or_404(CreditPayoutBatch, pk=batch_id)
    lines = list(batch.lines.select_related("user"))
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="{batch.reference}-overzicht.csv"'
    )
    response.write("\ufeff")
    writer = csv.writer(response, dialect="excel", delimiter=";")
    banner = (
        "TERUGGEDRAAID - dit is geen bankopdracht"
        if batch.reversed
        else "Overzicht - dit is geen bankopdracht"
    )
    writer.writerow([banner, batch.reference, batch.get_status_display()])
    writer.writerow(["Vrijwilliger", "Tenaamstelling", "Rekening (laatste cijfers)", "Bedrag", "Omschrijving"])
    for line in lines:
        writer.writerow([
            safe_spreadsheet_value(line.user.get_full_name()),
            safe_spreadsheet_value(line.holder_name),
            f"...{iban_tools.last_digits(line.iban)}" if line.iban else "",
            f"{line.amount:.2f}".replace(".", ","),
            safe_spreadsheet_value(line.remittance_info),
        ])
    record_event(
        "credits.batch_overview_downloaded",
        target=batch,
        details={"reference": batch.reference, "status": batch.status, "lines": len(lines)},
    )
    return response


@require_POST
@admin_required
def credit_payout_reverse(request, batch_id):
    require_recent_passkey(request)
    batch = get_object_or_404(CreditPayoutBatch, pk=batch_id)
    form = PayoutReversalForm(request.POST, batch=batch)
    if not form.is_valid():
        messages.error(request, "Vul een reden in om de ronde terug te draaien.")
        return redirect("credit_payout_detail", batch_id=batch.pk)
    try:
        reversed_now = reverse_batch(
            batch,
            actor=request.user,
            reason=form.cleaned_data["reason"],
            bank_rejected=form.cleaned_data.get("bank_rejected", False),
        )
    except BankRejectionRequired as exc:
        messages.error(request, str(exc))
        return redirect("credit_payout_detail", batch_id=batch.pk)
    if not reversed_now:
        batch.refresh_from_db()
        messages.info(
            request,
            "Deze ronde was al teruggedraaid."
            if batch.status == CreditPayoutBatch.Status.REVERSED
            else "Deze ronde kan niet worden teruggedraaid.",
        )
        return redirect("credit_payout_detail", batch_id=batch.pk)
    record_event(
        "credits.batch_reversed",
        target=batch,
        details={
            "reference": batch.reference,
            "reason": form.cleaned_data["reason"],
            "bank_rejected": form.cleaned_data.get("bank_rejected", False),
        },
    )
    messages.success(
        request,
        f"Ronde {batch.reference} is teruggedraaid. De saldi staan er weer.",
    )
    return redirect("credit_payout_detail", batch_id=batch.pk)


@volunteer_required
def own_credits_export(request, file_type):
    """De eigen tegoeden als los bestand, net als de eigen uren."""
    if file_type not in ("csv", "xlsx"):
        raise Http404
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    return _deliver_export(
        request,
        lambda: export_credits(request, [request.user], file_type),
        reverse("credits"),
    )
