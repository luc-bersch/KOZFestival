from datetime import timedelta
from decimal import Decimal

from django import forms
from django.conf import settings
from django.contrib.auth.forms import UserCreationForm
from django.utils import timezone
from . import iban as iban_tools
from .services import manual_interval_issues
from .models import (
    AttendanceObservation,
    AuditEvent,
    CreditCondition,
    CreditRule,
    CreditsPage,
    CreditType,
    Kiosk,
    Location,
    NFCTag,
    PayoutAccount,
    PlatformSettings,
    Shift,
    SpecialDay,
    VolunteerBadge,
    TimeEntry,
    User,
)
from .rich_text import sanitize_credits_html
from .timeutils import UTCDateTimeField, elapsed, elapsed_minutes


class RegistrationForm(UserCreationForm):
    full_name = forms.CharField(label="Volledige naam", max_length=180)
    email = forms.EmailField(label="E-mailadres", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Gebruikersnaam"
        self.fields["password1"].label = "Wachtwoord"
        self.fields["password2"].label = "Wachtwoord herhalen"
        self.fields["username"].help_text = (
            "Maximaal 150 tekens; letters, cijfers en @/./+/-/_ zijn toegestaan."
        )
        self.fields["password1"].help_text = (
            "Gebruik minimaal 8 tekens en kies geen voorspelbaar, "
            "veelgebruikt of volledig numeriek wachtwoord."
        )
        self.fields["password2"].help_text = "Vul hetzelfde wachtwoord nogmaals in."

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "full_name", "email")

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip().casefold()
        if email and User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "Er bestaat al een account met dit e-mailadres."
            )
        return email or None


class AccountEmailForm(forms.Form):
    email = forms.EmailField(
        label="E-mailadres",
        required=False,
        widget=forms.EmailInput(
            attrs={
                "autocomplete": "email",
                "placeholder": "naam@voorbeeld.nl",
            }
        ),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if not self.is_bound:
            self.initial["email"] = user.email or ""

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip().casefold()
        if (
            email
            and User.objects.exclude(pk=self.user.pk)
            .filter(email__iexact=email)
            .exists()
        ):
            raise forms.ValidationError(
                "Dit e-mailadres wordt al door een ander account gebruikt."
            )
        return email or None


class ManualEntryForm(forms.Form):
    started_at = UTCDateTimeField(
        label="Begintijd",
        input_formats=("%Y-%m-%dT%H:%M",),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )
    ended_at = UTCDateTimeField(
        label="Eindtijd",
        input_formats=("%Y-%m-%dT%H:%M",),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )
    note = forms.CharField(
        label="Opmerking", required=False, widget=forms.Textarea(attrs={"rows": 3})
    )

    def __init__(
        self,
        *args,
        volunteer=None,
        entry=None,
        allow_override=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.volunteer = volunteer
        self.entry = entry
        self.allow_override = allow_override
        self.max_hours = settings.MANUAL_ENTRY_MAX_HOURS
        # Het pauzeveld bestaat alleen wanneer de organisatie pauzes gebruikt.
        self.breaks_enabled = PlatformSettings.current().breaks_enabled
        if self.breaks_enabled:
            self.fields["break_minutes"] = forms.IntegerField(
                label="Pauze in minuten",
                required=False,
                min_value=0,
                max_value=24 * 60,
                help_text=(
                    "Tijd die niet meetelt. Laat leeg of vul 0 in als je geen "
                    "pauze had."
                ),
                widget=forms.NumberInput(attrs={"inputmode": "numeric", "step": 5}),
            )
        if allow_override:
            self.fields["allow_conflict"] = forms.BooleanField(
                label="Toch opslaan als een tijdcontrole blokkeert",
                required=False,
            )
            self.fields["override_reason"] = forms.CharField(
                label="Verplichte reden bij een uitzondering",
                required=False,
                widget=forms.Textarea(attrs={"rows": 2}),
            )

    def clean(self):
        cleaned = super().clean()
        started_at = cleaned.get("started_at")
        ended_at = cleaned.get("ended_at")
        if not started_at or not ended_at:
            return cleaned
        if ended_at <= started_at:
            self.add_error("ended_at", "De eindtijd moet na de begintijd liggen.")
            return cleaned

        # Dezelfde regels als bij het opslaan, uit één bron. Het formulier toont
        # ze bij een veld; de service weigert erop. Twee eigen implementaties
        # lopen uiteen zodra er één regel bij komt.
        issues = (
            manual_interval_issues(
                user=self.volunteer,
                started_at=started_at,
                ended_at=ended_at,
                entry=self.entry,
            )
            if self.volunteer
            else []
        )

        pause = cleaned.get("break_minutes") or 0
        if pause and pause >= elapsed_minutes(started_at, ended_at):
            self.add_error(
                "break_minutes",
                "De pauze mag niet even lang of langer zijn dan de registratie zelf.",
            )

        override = bool(cleaned.get("allow_conflict")) if self.allow_override else False
        if issues and not override:
            self.add_error("ended_at", " ".join(issues))
        if override and not cleaned.get("override_reason", "").strip():
            self.add_error(
                "override_reason",
                "Leg vast waarom deze afwijking wordt toegestaan.",
            )
        return cleaned


class CreditsPageForm(forms.ModelForm):
    def clean_content(self):
        return sanitize_credits_html(self.cleaned_data.get("content", ""))

    class Meta:
        model = CreditsPage
        fields = (
            "enabled",
            "display_rounding",
            "calculation_rounding",
            "show_table",
            "show_earned",
            "show_paid",
            "show_balance",
            "show_explanation",
            "show_next_milestone",
            "content",
        )
        labels = {
            "enabled": "Tegoeden tonen in het portaal",
            "display_rounding": "Weergave van goedgekeurde uren",
            "calculation_rounding": "Afronding bij berekeningen",
            "show_table": "Tegoedentabel tonen",
            "show_earned": "Kolom Verdiend",
            "show_paid": "Kolom Uitgekeerd",
            "show_balance": "Kolom Saldo",
            "show_explanation": "Kolom Uitleg",
            "show_next_milestone": "Kolom Nog te gaan",
            "content": "Tekst op de pagina",
        }
        widgets = {
            "content": forms.Textarea(
                attrs={
                    "rows": 14,
                    "class": "rich-editor-source",
                    "placeholder": "Beschrijf hier welke tegoeden beschikbaar zijn en hoe vrijwilligers ze kunnen gebruiken.",
                }
            )
        }


class CreditTypeForm(forms.ModelForm):
    """Een tegoedsoort aanmaken of aanpassen.

    De sleutel staat na het aanmaken vast. Hij komt letterlijk in placeholders
    terecht (``%TEGOED_MUNTEN``); hem later hernoemen zou de tekst op de
    tegoedenpagina stilletjes stukmaken.
    """

    class Meta:
        model = CreditType
        fields = (
            "key",
            "name",
            "unit",
            "unit_singular",
            "unit_plural",
            "decimals",
            "combine",
            "payable",
            "visible_on_page",
            "active",
            "sort_order",
        )
        labels = {
            "key": "Sleutel",
            "name": "Naam",
            "unit": "Eenheid",
            "unit_singular": "Eenheid enkelvoud",
            "unit_plural": "Eenheid meervoud",
            "decimals": "Decimalen",
            "combine": "Bij meerdere regels",
            "payable": "Uitbetalen via een bankopdracht",
            "visible_on_page": "Tonen op de pagina Tegoeden",
            "active": "In gebruik",
            "sort_order": "Volgorde",
        }
        widgets = {
            "key": forms.TextInput(attrs={"placeholder": "munten"}),
            "name": forms.TextInput(attrs={"placeholder": "Munten"}),
            "unit_singular": forms.TextInput(attrs={"placeholder": "munt"}),
            "unit_plural": forms.TextInput(attrs={"placeholder": "munten"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["key"]

    def clean(self):
        cleaned = super().clean()
        # De eenheid bepaalt twee dingen die een beheerder niet zelf hoeft te
        # onthouden: geld heeft altijd twee decimalen, en alleen geld kan naar
        # een bankrekening. Corrigeren in plaats van afkeuren scheelt een
        # foutmelding over iets wat maar één juiste waarde heeft.
        if cleaned.get("unit") == CreditType.Unit.MONEY:
            cleaned["decimals"] = 2
        else:
            cleaned["payable"] = False
        return cleaned


class SpecialDayForm(forms.ModelForm):
    """Een tijdvenster waarvoor aparte tegoedregels gelden."""

    class Meta:
        model = SpecialDay
        field_classes = {"starts_at": UTCDateTimeField, "ends_at": UTCDateTimeField}
        fields = (
            "key",
            "name",
            "starts_at",
            "ends_at",
            "description",
            "show_on_dashboard",
            "active",
        )
        labels = {
            "key": "Sleutel",
            "name": "Naam",
            "starts_at": "Begint om",
            "ends_at": "Eindigt om",
            "description": "Toelichting",
            "show_on_dashboard": "Tonen op het dashboard",
            "active": "In gebruik",
        }
        help_texts = {
            "starts_at": "Dag, maand, jaar en tijd.",
            "ends_at": "Dag, maand, jaar en tijd. Mag over middernacht lopen.",
        }
        widgets = {
            "key": forms.TextInput(attrs={"placeholder": "opbouwdag"}),
            "name": forms.TextInput(attrs={"placeholder": "Opbouwdag"}),
            "starts_at": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}
            ),
            "ends_at": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}
            ),
            "description": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Wie deze dag minimaal acht uur werkt, krijgt een vaste vergoeding.",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("starts_at", "ends_at"):
            self.fields[name].input_formats = ("%Y-%m-%dT%H:%M",)
        if self.instance.pk:
            del self.fields["key"]

    def clean(self):
        cleaned = super().clean()
        starts_at = cleaned.get("starts_at")
        ends_at = cleaned.get("ends_at")
        if starts_at and ends_at and ends_at <= starts_at:
            self.add_error("ends_at", "De eindtijd moet na de begintijd liggen.")
        return cleaned


class CreditRuleForm(forms.ModelForm):
    """Een tegoedregel. De voorwaarden komen er op het aanpasscherm bij."""

    class Meta:
        model = CreditRule
        fields = (
            "name",
            "credit_type",
            "payout_kind",
            "amount",
            "max_amount",
            "hours_scope",
            "hours_special_day",
            "rounding",
            "condition_operator",
            "repeat_per_threshold",
            "consumes_hours",
            "excluded_special_days",
            "order",
            "notify_on_award",
            "valid_from",
            "valid_through",
            "active",
        )
        labels = {
            "name": "Naam",
            "credit_type": "Tegoedsoort",
            "payout_kind": "Uitkering",
            "amount": "Bedrag",
            "max_amount": "Hoogstens",
            "hours_scope": "Welke uren horen bij deze regel",
            "hours_special_day": "Speciale dag",
            "rounding": "Afronding van de uren",
            "condition_operator": "Voorwaarden gelden",
            "repeat_per_threshold": "Herhalen per drempel",
            "consumes_hours": "Verbruikt de meegetelde uren",
            "excluded_special_days": "Uren op deze dagen niet meetellen",
            "order": "Volgorde",
            "notify_on_award": "Melding sturen bij behalen",
            "valid_from": "Geldig vanaf",
            "valid_through": "Geldig tot en met",
            "active": "In gebruik",
        }
        help_texts = {
            # Het formaat van een native datumveld volgt de taal van de browser,
            # niet die van de pagina.
            "valid_from": "Dag, maand, jaar. Leeg betekent: vanaf nu.",
            "valid_through": "Dag, maand, jaar. Leeg betekent: zonder einddatum.",
        }
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "€ 5,00 per gewerkt uur"}),
            "valid_from": forms.DateInput(attrs={"type": "date"}),
            "valid_through": forms.DateInput(attrs={"type": "date"}),
            "excluded_special_days": forms.CheckboxSelectMultiple,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["credit_type"].queryset = CreditType.objects.filter(active=True)
        self.fields["credit_type"].empty_label = "Kies een tegoedsoort"
        days = SpecialDay.objects.all()
        self.fields["hours_special_day"].queryset = days
        self.fields["hours_special_day"].empty_label = "Geen — alle uren tellen mee"
        self.fields["excluded_special_days"].queryset = days
        for name in ("valid_from", "valid_through"):
            self.fields[name].input_formats = ("%Y-%m-%d",)
        # "2.5000" uit de database tonen als "2.5": de vier decimalen zijn
        # rekenprecisie, geen invoer van de beheerder.
        for name in ("amount", "max_amount"):
            value = getattr(self.instance, name, None)
            if value is not None and not self.is_bound:
                self.initial[name] = format(value.normalize(), "f")

    def clean(self):
        cleaned = super().clean()
        # Herhalen per drempel telt op één voorwaarde. Met nul is er niets om
        # op te tellen, met twee is "hoe vaak gehaald" niet eenduidig.
        if cleaned.get("repeat_per_threshold") and self.instance.pk:
            thresholds = self.instance.conditions.filter(
                kind__in=CreditCondition.HOUR_KINDS
            ).count()
            if thresholds != 1:
                self.add_error(
                    "repeat_per_threshold",
                    "Herhalen per drempel vraagt precies één voorwaarde over "
                    f"een aantal uren; deze regel heeft er {thresholds}.",
                )
        return cleaned


class CreditConditionForm(forms.ModelForm):
    """Een voorwaarde bij een regel."""

    class Meta:
        model = CreditCondition
        fields = ("kind", "special_day", "threshold_hours", "moment")
        labels = {
            "kind": "Voorwaarde",
            "special_day": "Speciale dag",
            "threshold_hours": "Aantal uren",
            "moment": "Moment",
        }
        help_texts = {
            "moment": (
                "Dag, maand, jaar en tijd, binnen het venster van de speciale dag."
            ),
        }
        widgets = {
            "moment": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["special_day"].queryset = SpecialDay.objects.all()
        self.fields["special_day"].empty_label = "Geen — geldt voor de hele periode"
        self.fields["kind"].choices = [
            ("", "Kies een voorwaarde") if value == "" else (value, label)
            for value, label in self.fields["kind"].choices
        ]
        self.fields["moment"].input_formats = ("%Y-%m-%dT%H:%M",)


class CreditAdjustmentForm(forms.Form):
    """Een handmatige correctie. Mag beide kanten op, maar nooit zonder reden."""

    credit_type = forms.ModelChoiceField(
        label="Tegoedsoort",
        queryset=CreditType.objects.none(),
        empty_label="Kies een tegoedsoort",
    )
    amount = forms.DecimalField(
        label="Bedrag",
        max_digits=12,
        decimal_places=4,
        help_text="Negatief om af te boeken, bijvoorbeeld -2.",
    )
    reason = forms.CharField(
        label="Reden",
        max_length=300,
        widget=forms.TextInput(
            attrs={"placeholder": "Bijvoorbeeld: extra munt als compensatie"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["credit_type"].queryset = CreditType.objects.filter(active=True)

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount == 0:
            raise forms.ValidationError("Een correctie van nul verandert niets.")
        return amount

    def clean(self):
        return _check_precision(super().clean(), self)


def _check_precision(cleaned, form):
    """An amount finer than the credit type's unit leaves a remainder after
    payout (10,005 euro pays out 10,01 and leaves -0,01)."""
    credit_type = cleaned.get("credit_type")
    amount = cleaned.get("amount")
    if credit_type is not None and amount is not None and amount != credit_type.quantize(amount):
        decimals = credit_type.decimals
        form.add_error(
            "amount",
            "Gebruik hele eenheden voor deze soort."
            if not decimals
            else f"Gebruik hoogstens {decimals} cijfer{'s' if decimals != 1 else ''} achter de komma.",
        )
    return cleaned


class CreditHandoutForm(forms.Form):
    """Vastleggen dat een tegoed is uitgereikt of uitbetaald."""

    credit_type = forms.ModelChoiceField(
        label="Tegoedsoort",
        queryset=CreditType.objects.none(),
        empty_label="Kies een tegoedsoort",
    )
    amount = forms.DecimalField(
        label="Aantal",
        max_digits=12,
        decimal_places=4,
        min_value=Decimal("0.0001"),
    )
    reason = forms.CharField(
        label="Toelichting",
        max_length=300,
        required=False,
        widget=forms.TextInput(
            attrs={"placeholder": "Bijvoorbeeld: opgehaald bij de balie"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["credit_type"].queryset = CreditType.objects.filter(active=True)

    def clean(self):
        return _check_precision(super().clean(), self)


class CreditExclusionForm(forms.ModelForm):
    """Dit account verdient geen tegoeden."""

    class Meta:
        model = User
        fields = ("credits_excluded", "credits_excluded_reason")
        labels = {
            "credits_excluded": "Dit account verdient geen tegoeden",
            "credits_excluded_reason": "Reden",
        }
        widgets = {
            "credits_excluded_reason": forms.TextInput(
                attrs={"placeholder": "Bijvoorbeeld: bestuurslid, neemt niets aan"}
            ),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("credits_excluded") and not cleaned.get(
            "credits_excluded_reason"
        ):
            self.add_error(
                "credits_excluded_reason",
                "Leg vast waarom dit account geen tegoeden verdient.",
            )
        if not cleaned.get("credits_excluded"):
            cleaned["credits_excluded_reason"] = ""
        return cleaned


class PayoutAccountForm(forms.ModelForm):
    """Uitbetaalgegevens die iemand zelf invult."""

    confirmed = forms.BooleanField(
        label="Deze rekening staat op de naam die hierboven staat",
        help_text="Een beheerder controleert dit voordat er iets wordt overgemaakt.",
    )

    class Meta:
        model = PayoutAccount
        fields = ("holder_name", "iban")
        labels = {
            "holder_name": "Tenaamstelling",
            "iban": "Rekeningnummer (IBAN)",
        }
        widgets = {
            "holder_name": forms.TextInput(
                attrs={"autocomplete": "name", "placeholder": "Vera Vrijwilliger"}
            ),
            "iban": forms.TextInput(
                attrs={"autocomplete": "off", "placeholder": "NL91 ABNA 0417 1643 00"}
            ),
        }

    def __init__(self, *args, account_name="", **kwargs):
        super().__init__(*args, **kwargs)
        self.account_name = account_name
        if not self.is_bound and not self.instance.pk and account_name:
            self.initial["holder_name"] = account_name

    def clean_iban(self):
        value = self.cleaned_data.get("iban", "")
        try:
            return iban_tools.validate(value)
        except iban_tools.IBANError as error:
            raise forms.ValidationError(str(error)) from error

    def clean_holder_name(self):
        from .sepa import sepa_text

        value = self.cleaned_data.get("holder_name", "")
        # The bank file only carries Latin letters, digits and a few signs.
        # A name in another script would end up empty and block the payout.
        if value and len(sepa_text(value).strip()) < 2:
            raise forms.ValidationError(
                "Schrijf de naam in Latijnse letters, zoals hij op je bankpas staat."
            )
        return value


class PayoutSettingsForm(forms.ModelForm):
    """De rekening waarvandaan de vereniging uitbetaalt."""

    class Meta:
        model = PlatformSettings
        fields = (
            "payout_debtor_name",
            "payout_debtor_iban",
            "payout_debtor_bic",
            "payout_remittance_template",
            "sepa_format",
            "payout_account_required",
        )
        labels = {
            "payout_account_required": "Rekeningnummer verplicht voor vrijwilligers",
            "payout_debtor_name": "Naam op de rekening",
            "payout_debtor_iban": "Rekeningnummer (IBAN)",
            "payout_debtor_bic": "BIC (meestal niet nodig)",
            "payout_remittance_template": "Omschrijving op het afschrift",
            "sepa_format": "Formaat van het bankbestand",
        }
        help_texts = {
            "payout_remittance_template": (
                "Gebruik {naam}, {periode} en {kenmerk} om die gegevens in te vullen."
            ),
        }

    def clean_payout_debtor_iban(self):
        value = self.cleaned_data.get("payout_debtor_iban", "").strip()
        if not value:
            return ""
        try:
            return iban_tools.validate(value)
        except iban_tools.IBANError as error:
            raise forms.ValidationError(str(error)) from error

    def clean(self):
        cleaned = super().clean()
        # Half ingevuld is erger dan leeg: het bestand zou dan wel gemaakt
        # worden en bij de bank stranden.
        name = cleaned.get("payout_debtor_name", "").strip()
        iban = cleaned.get("payout_debtor_iban", "")
        if bool(name) != bool(iban):
            self.add_error(
                "payout_debtor_iban" if name else "payout_debtor_name",
                "Vul naam én rekeningnummer in, of laat beide leeg.",
            )
        return cleaned


class PayoutBatchForm(forms.Form):
    """Een uitbetaalronde aanmaken."""

    execution_date = forms.DateField(
        label="Gewenste uitvoerdatum",
        help_text="Dag, maand, jaar.",
        widget=forms.DateInput(attrs={"type": "date"}),
        input_formats=("%Y-%m-%d",),
    )

    def clean_execution_date(self):
        value = self.cleaned_data["execution_date"]
        if value < timezone.localdate():
            raise forms.ValidationError(
                "De uitvoerdatum mag niet in het verleden liggen."
            )
        return value


class PayoutReversalForm(forms.Form):
    reason = forms.CharField(
        label="Waarom wordt deze ronde teruggedraaid?",
        max_length=300,
        widget=forms.TextInput(
            attrs={"placeholder": "Bijvoorbeeld: bestand door de bank geweigerd"}
        ),
    )
    # Alleen getoond als het bankbestand al is opgehaald. De controle zelf zit
    # in ``reverse_batch``; dit veld is de bevestiging die daar gevraagd wordt.
    bank_rejected = forms.BooleanField(
        label=(
            "De bank heeft het bestand aantoonbaar geweigerd of de opdracht is "
            "ingetrokken. Het opgehaalde bestand wordt niet meer ingediend."
        ),
        required=False,
    )

    def __init__(self, *args, batch=None, **kwargs):
        super().__init__(*args, **kwargs)
        if batch is not None and batch.file_downloaded_at is None:
            del self.fields["bank_rejected"]

    def clean_bank_rejected(self):
        return bool(self.cleaned_data.get("bank_rejected"))


class VolunteerBadgeForm(forms.ModelForm):
    """Een pasje uitgeven aan een vrijwilliger."""

    class Meta:
        model = VolunteerBadge
        fields = ("user", "label")
        labels = {"user": "Vrijwilliger", "label": "Opdruk"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = (
            User.objects.filter(is_volunteer=True)
            .exclude(status=User.Status.DELETED)
            .order_by("full_name", "username")
        )
        self.fields["user"].empty_label = "Kies een vrijwilliger"
        # ``_state.adding`` en niet ``pk``: het model heeft een UUID met een
        # default, dus een nieuw exemplaar draagt al een sleutel en ``pk`` is
        # nooit leeg.
        if not self.is_bound and self.instance._state.adding:
            self.initial.setdefault("label", self.suggested_label())

    @staticmethod
    def suggested_label():
        """Het eerstvolgende vrije nummer, zodat niemand hoeft te tellen."""
        used = set(
            VolunteerBadge.objects.filter(
                deleted_at__isnull=True, label__regex=r"^Pasje \d+$"
            ).values_list("label", flat=True)
        )
        numbers = {int(label.split()[1]) for label in used}
        number = 1
        while number in numbers:
            number += 1
        return f"Pasje {number:03d}"

    def clean_user(self):
        account = self.cleaned_data["user"]
        bestaand = VolunteerBadge.objects.filter(
            user=account, revoked_at__isnull=True, deleted_at__isnull=True
        )
        if not self.instance._state.adding:
            bestaand = bestaand.exclude(pk=self.instance.pk)
        if bestaand.exists():
            raise forms.ValidationError(
                f"{account.get_full_name()} heeft al een geldig pasje "
                f"(‘{bestaand.first().label}’). Trek dat eerst in."
            )
        return account


class BadgeRevokeForm(forms.Form):
    reason = forms.CharField(
        label="Waarom wordt dit pasje ingetrokken?",
        max_length=200,
        widget=forms.TextInput(
            attrs={"placeholder": "Bijvoorbeeld: kwijtgeraakt op de opbouwdag"}
        ),
    )


class AdminPayoutAccountForm(forms.ModelForm):
    """Uitbetaalgegevens die een beheerder namens iemand anders invult.

    Bedoeld voor wie niet kan inloggen. De beheerder neemt de gegevens over van
    een bankpas of afschrift en bevestigt dat; die bevestiging ís hier de
    controle, want de vrijwilliger kan zelf niets opgeven.
    """

    confirmed = forms.BooleanField(
        label="Ik heb deze gegevens overgenomen van een bankpas of afschrift",
    )

    class Meta:
        model = PayoutAccount
        fields = ("holder_name", "iban")
        labels = {
            "holder_name": "Tenaamstelling",
            "iban": "Rekeningnummer (IBAN)",
        }
        widgets = {
            "iban": forms.TextInput(
                attrs={"autocomplete": "off", "placeholder": "NL91 ABNA 0417 1643 00"}
            ),
        }

    def clean_iban(self):
        value = self.cleaned_data.get("iban", "")
        try:
            return iban_tools.validate(value)
        except iban_tools.IBANError as error:
            raise forms.ValidationError(str(error)) from error

    def clean_holder_name(self):
        from .sepa import sepa_text

        value = self.cleaned_data.get("holder_name", "")
        # The bank file only carries Latin letters, digits and a few signs.
        # A name in another script would end up empty and block the payout.
        if value and len(sepa_text(value).strip()) < 2:
            raise forms.ValidationError(
                "Schrijf de naam in Latijnse letters, zoals hij op je bankpas staat."
            )
        return value


class PlatformSettingsForm(forms.ModelForm):
    class Meta:
        model = PlatformSettings
        fields = ("name", "slogan")
        labels = {
            "name": "Platformnaam",
            "slogan": "Slogan",
        }


class BrandingForm(forms.Form):
    """Logo and app icon. Files are checked and re-encoded in ``clean``."""

    logo = forms.FileField(
        label="Logo",
        required=False,
        help_text="PNG, JPG of WebP, maximaal 1 MB. Staat in de kop, op de kiosk en op afdrukken.",
        widget=forms.ClearableFileInput(attrs={"accept": "image/png,image/jpeg,image/webp"}),
    )
    app_icon = forms.FileField(
        label="App-pictogram (optioneel)",
        required=False,
        help_text="Vierkant werkt het best. Leeg laten: het logo wordt gebruikt.",
        widget=forms.ClearableFileInput(attrs={"accept": "image/png,image/jpeg,image/webp"}),
    )
    icon_background = forms.RegexField(
        label="Achtergrond van het pictogram",
        regex=r"^#[0-9A-Fa-f]{6}$",
        error_messages={"invalid": "Gebruik een kleurcode zoals #F5F0DC."},
        widget=forms.TextInput(attrs={"type": "color"}),
    )
    remove_logo = forms.BooleanField(label="Logo verwijderen", required=False)
    remove_app_icon = forms.BooleanField(label="App-pictogram verwijderen", required=False)

    def clean_logo(self):
        from .branding import normalise_logo

        upload = self.cleaned_data.get("logo")
        return normalise_logo(upload) if upload else None

    def clean_app_icon(self):
        from .branding import normalise_logo

        upload = self.cleaned_data.get("app_icon")
        return normalise_logo(upload) if upload else None


class BreakSettingsForm(forms.ModelForm):
    """Pauzeregels. Staat de hoofdschakelaar uit, dan verdwijnt het
    pauzeveld ook uit het urenformulier."""

    class Meta:
        model = PlatformSettings
        fields = ("breaks_enabled", "auto_break_after_hours", "auto_break_minutes")
        labels = {
            "breaks_enabled": "Pauzes gebruiken",
            "auto_break_after_hours": "Automatisch pauze aftrekken vanaf (uren)",
            "auto_break_minutes": "Af te trekken pauze (minuten)",
        }

    def clean(self):
        cleaned = super().clean()
        # Een leeg veld betekent hetzelfde als 0: geen automatische aftrek.
        after = cleaned["auto_break_after_hours"] = (
            cleaned.get("auto_break_after_hours") or 0
        )
        minutes = cleaned["auto_break_minutes"] = (
            cleaned.get("auto_break_minutes") or 0
        )
        if not cleaned.get("breaks_enabled"):
            # Uit is uit: de automatische aftrek gaat mee uit, zodat er geen
            # verborgen instelling achterblijft die later onverwacht aanslaat.
            cleaned["auto_break_after_hours"] = 0
            cleaned["auto_break_minutes"] = 0
            return cleaned
        if after and not minutes:
            self.add_error(
                "auto_break_minutes",
                "Vul in hoeveel minuten er moeten worden afgetrokken, of zet de grens op 0.",
            )
        if minutes and not after:
            self.add_error(
                "auto_break_after_hours",
                "Vul in vanaf hoeveel uren er pauze wordt afgetrokken, of zet de minuten op 0.",
            )
        return cleaned


class PasskeyPolicyForm(forms.ModelForm):
    emergency_confirmation = forms.CharField(
        label="Bevestiging voor noodstand",
        required=False,
        help_text="Typ exact PASSKEYS UIT om de noodstand te activeren.",
    )

    class Meta:
        model = PlatformSettings
        fields = ("passkey_policy", "passkey_policy_reason")
        labels = {
            "passkey_policy": "Platformbeleid",
            "passkey_policy_reason": "Reden",
        }
        widgets = {
            "passkey_policy": forms.RadioSelect,
            "passkey_policy_reason": forms.Textarea(attrs={"rows": 3}),
        }

    def clean(self):
        cleaned = super().clean()
        policy = cleaned.get("passkey_policy")
        reason = cleaned.get("passkey_policy_reason", "").strip()
        if policy != PlatformSettings.PasskeyPolicy.REQUIRED and len(reason) < 10:
            self.add_error(
                "passkey_policy_reason",
                "Leg in minimaal 10 tekens vast waarom het beleid wordt versoepeld.",
            )
        if (
            policy == PlatformSettings.PasskeyPolicy.DISABLED
            and cleaned.get("emergency_confirmation", "").strip() != "PASSKEYS UIT"
        ):
            self.add_error(
                "emergency_confirmation",
                "Typ exact PASSKEYS UIT om deze noodstand te bevestigen.",
            )
        cleaned["passkey_policy_reason"] = (
            "" if policy == PlatformSettings.PasskeyPolicy.REQUIRED else reason
        )
        return cleaned


class PasskeyUserPolicyForm(forms.ModelForm):
    passkey_exempt_until = UTCDateTimeField(
        label="Uitzondering geldig tot",
        required=False,
        input_formats=("%Y-%m-%dT%H:%M",),
        widget=forms.DateTimeInput(
            format="%Y-%m-%dT%H:%M",
            attrs={"type": "datetime-local"},
        ),
    )

    class Meta:
        model = User
        fields = (
            "passkey_requirement",
            "passkey_exemption_reason",
            "passkey_exempt_until",
        )
        labels = {
            "passkey_requirement": "Vereiste",
            "passkey_exemption_reason": "Reden voor uitzondering",
        }
        widgets = {
            "passkey_exemption_reason": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, platform_policy=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Bij elk ander platformbeleid dan "flexibel" wordt deze instelling
        # door passkey_required() genegeerd. Een bedienbaar veld dat niets
        # doet is misleidend, dus zetten we het uit.
        self.effective_here = (
            platform_policy is None
            or platform_policy == PlatformSettings.PasskeyPolicy.FLEXIBLE
        )
        if not self.effective_here:
            for field in self.fields.values():
                field.disabled = True
        if self.instance.is_admin or self.instance.is_controller:
            self.fields["passkey_requirement"].choices = (
                (
                    User.PasskeyRequirement.INHERIT,
                    User.PasskeyRequirement.INHERIT.label,
                ),
                (
                    User.PasskeyRequirement.REQUIRED,
                    User.PasskeyRequirement.REQUIRED.label,
                ),
            )

    def clean(self):
        cleaned = super().clean()
        requirement = cleaned.get("passkey_requirement")
        reason = cleaned.get("passkey_exemption_reason", "").strip()
        exempt_until = cleaned.get("passkey_exempt_until")
        if requirement == User.PasskeyRequirement.EXEMPT:
            if self.instance.is_admin or self.instance.is_controller:
                self.add_error(
                    "passkey_requirement",
                    "Beheerders en controleurs kunnen geen uitzondering krijgen.",
                )
            if len(reason) < 10:
                self.add_error(
                    "passkey_exemption_reason",
                    "Leg in minimaal 10 tekens vast waarom deze uitzondering nodig is.",
                )
            if exempt_until and exempt_until <= timezone.now():
                self.add_error(
                    "passkey_exempt_until",
                    "Kies een tijdstip in de toekomst.",
                )
        else:
            cleaned["passkey_exemption_reason"] = ""
            cleaned["passkey_exempt_until"] = None
        return cleaned


class ShiftForm(forms.ModelForm):
    class Meta:
        model = Shift
        field_classes = {"starts_at": UTCDateTimeField, "ends_at": UTCDateTimeField}
        fields = ("volunteer", "location", "starts_at", "ends_at", "note")
        labels = {
            "volunteer": "Vrijwilliger",
            "location": "Werkplek",
            "starts_at": "Begint om",
            "ends_at": "Eindigt om",
            "note": "Toelichting",
        }
        widgets = {
            "starts_at": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}
            ),
            "ends_at": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}
            ),
            "note": forms.TextInput(
                attrs={"placeholder": "Bijvoorbeeld: bar links, samen met Sanne"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("starts_at", "ends_at"):
            self.fields[name].input_formats = ("%Y-%m-%dT%H:%M",)
        self.fields["volunteer"].queryset = (
            User.objects.filter(is_volunteer=True)
            .exclude(status=User.Status.DELETED)
            .order_by("full_name", "username")
        )
        # Zonder dit toont Django "---------" als lege keuze.
        self.fields["volunteer"].empty_label = "Kies een vrijwilliger"
        self.fields["location"].queryset = Location.objects.filter(
            active=True
        ).order_by("name")
        self.fields["location"].empty_label = "Kies een werkplek"

    def clean(self):
        cleaned = super().clean()
        starts_at = cleaned.get("starts_at")
        ends_at = cleaned.get("ends_at")
        volunteer = cleaned.get("volunteer")
        if not starts_at or not ends_at:
            return cleaned
        if ends_at <= starts_at:
            self.add_error("ends_at", "De eindtijd moet na de begintijd liggen.")
            return cleaned
        if elapsed(starts_at, ends_at) > timedelta(hours=settings.SHIFT_MAX_HOURS):
            self.add_error(
                "ends_at",
                f"Een dienst mag maximaal {settings.SHIFT_MAX_HOURS} uur duren.",
            )
        if volunteer:
            candidate = Shift(
                volunteer=volunteer, starts_at=starts_at, ends_at=ends_at
            )
            if self.instance.pk:
                candidate.pk = self.instance.pk
            clash = candidate.overlaps_queryset().select_related("location").first()
            if clash:
                self.add_error(
                    "starts_at",
                    "Deze vrijwilliger staat op dat moment al ingepland bij "
                    f"{clash.location.name} "
                    f"({timezone.localtime(clash.starts_at):%d-%m %H:%M}"
                    f"–{timezone.localtime(clash.ends_at):%H:%M}).",
                )
        return cleaned


class ShiftFilterForm(forms.Form):
    volunteer = forms.ModelChoiceField(
        label="Vrijwilliger",
        queryset=User.objects.none(),
        required=False,
        empty_label="Iedereen",
    )
    location = forms.ModelChoiceField(
        label="Werkplek",
        queryset=Location.objects.none(),
        required=False,
        empty_label="Alle werkplekken",
    )
    period = forms.ChoiceField(
        label="Periode",
        required=False,
        choices=(
            ("upcoming", "Vanaf nu"),
            ("today", "Vandaag"),
            ("past", "Geweest"),
            ("all", "Alles"),
        ),
        initial="upcoming",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["volunteer"].queryset = (
            User.objects.filter(is_volunteer=True)
            .exclude(status=User.Status.DELETED)
            .order_by("full_name", "username")
        )
        self.fields["location"].queryset = Location.objects.order_by("name")


class AuditFilterForm(forms.Form):
    """Filters voor het auditlog. Alle velden optioneel."""

    actor = forms.ModelChoiceField(
        label="Uitgevoerd door",
        queryset=User.objects.none(),
        required=False,
        empty_label="Iedereen",
    )
    action = forms.ChoiceField(label="Soort actie", required=False, choices=())
    date_from = forms.DateField(
        label="Vanaf datum",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_through = forms.DateField(
        label="Tot en met",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    search = forms.CharField(
        label="Zoeken in actie of doel",
        required=False,
        max_length=80,
        widget=forms.TextInput(attrs={"placeholder": "bijvoorbeeld: passkey"}),
    )

    # De groepen zijn vast. Ze werden eerder per paginaweergave uit de tabel
    # gedestilleerd met een DISTINCT over alle vastgelegde acties -- bij een
    # bewaartermijn van jaren een volledige indexscan over de grootste tabel,
    # voor een lijst die nooit verandert. ``AuditEvent.action_label`` bevat
    # dezelfde voorvoegsels en is de bron voor de weergave.
    ACTION_GROUPS = (
        ("account", "Accounts"),
        ("android", "Android-app"),
        ("attendance", "Aanwezigheidschecks"),
        ("audit", "Auditketen"),
        ("authentication", "In- en uitloggen"),
        ("badge", "Pasjes"),
        ("clock", "Klokken"),
        ("credits", "Tegoeden"),
        ("entry", "Urenbeoordeling"),
        ("export", "Downloads"),
        ("kiosk", "QR-schermen"),
        ("location", "Werkplekken"),
        ("manual", "Zelf ingevoerde uren"),
        ("nfc", "NFC-stickers"),
        ("passkey", "Toestellen"),
        ("platform", "Platform"),
        ("privacy", "Bewaartermijnen"),
        ("qr", "QR-scans"),
        ("security", "Beveiligingsbeleid"),
        ("shift", "Rooster"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Een JOIN met DISTINCT over alle gebruikerskolommen werd een sortering
        # van de hele audittabel. Deze subquery leest alleen de geïndexeerde
        # actorkolom.
        self.fields["actor"].queryset = (
            User.objects.filter(
                pk__in=AuditEvent.objects.exclude(actor__isnull=True)
                .values("actor_id")
                .distinct()
            )
            .order_by("full_name", "username")
        )
        self.fields["action"].choices = [
            ("", "Alle acties"),
            *self.ACTION_GROUPS,
        ]

    def clean(self):
        cleaned = super().clean()
        date_from = cleaned.get("date_from")
        date_through = cleaned.get("date_through")
        if date_from and date_through and date_through < date_from:
            self.add_error(
                "date_through", "De einddatum mag niet vóór de begindatum liggen."
            )
        return cleaned


class RoundStartForm(forms.Form):
    location = forms.ModelChoiceField(
        label="Locatie",
        queryset=Location.objects.none(),
        empty_label="Kies een werkplek",
    )

    def __init__(self, *args, busy_location_ids=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].queryset = (
            Location.objects.filter(active=True)
            .exclude(pk__in=list(busy_location_ids))
            .order_by("name")
        )
        # De standaardmelding "Deze keuze is niet beschikbaar" verklaart niets.
        # Deze zegt wat er aan de hand is en wat je kunt doen.
        self.fields["location"].error_messages["invalid_choice"] = (
            "Deze werkplek is niet beschikbaar. Mogelijk heb je er al een "
            "lopende check; hervat die dan hierboven."
        )


class ObservationForm(forms.Form):
    outcome = forms.ChoiceField(
        label="Uitkomst", choices=AttendanceObservation.Outcome.choices
    )
    note = forms.CharField(label="Opmerking", required=False)
    clock_out = forms.BooleanField(label="Direct uitklokken", required=False)


class RejectionForm(forms.Form):
    reason = forms.CharField(
        label="Reden van afwijzing", widget=forms.Textarea(attrs={"rows": 3})
    )


class ExportFilterForm(forms.Form):
    date_from = forms.DateField(
        label="Vanaf datum",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_through = forms.DateField(
        label="Tot en met",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    volunteer = forms.ModelChoiceField(
        label="Vrijwilliger",
        queryset=User.objects.none(),
        required=False,
        empty_label="Alle vrijwilligers",
    )
    status = forms.ChoiceField(
        label="Status",
        required=False,
        choices=(("", "Alle statussen"), *TimeEntry.Status.choices),
    )
    source = forms.ChoiceField(
        label="Ingevoerd via",
        required=False,
        choices=(("", "Alle bronnen"), *TimeEntry.Source.choices),
    )
    location = forms.ModelChoiceField(
        label="In- of uitkloklocatie",
        queryset=Location.objects.none(),
        required=False,
        empty_label="Alle locaties",
    )
    risk = forms.ChoiceField(
        label="Aandachtspunt",
        required=False,
        choices=(
            ("", "Alle registraties"),
            ("with", "Alleen met aandachtspunt"),
            ("without", "Alleen zonder aandachtspunt"),
        ),
    )
    hours_cycle = forms.ChoiceField(
        label="Urenperiode",
        required=False,
        choices=(
            ("current", "Huidige urenperiode"),
            ("previous", "Eerdere urenperioden"),
            ("all", "Alle urenperioden"),
        ),
        initial="current",
    )
    include_credits = forms.BooleanField(
        label="Tegoeden meenemen",
        required=False,
        initial=True,
        help_text="Excel krijgt een extra tabblad; CSV heeft een eigen knop.",
    )
    credit_type = forms.ModelChoiceField(
        label="Tegoedsoort",
        queryset=CreditType.objects.none(),
        required=False,
        empty_label="Alle tegoedsoorten",
    )
    file_type = forms.ChoiceField(
        label="Bestandsformaat",
        choices=(("xlsx", "Excel (.xlsx)"), ("csv", "CSV (.csv)")),
        initial="xlsx",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["volunteer"].queryset = (
            User.objects.filter(time_entries__isnull=False)
            .distinct()
            .order_by("full_name", "username")
        )
        self.fields["location"].queryset = Location.objects.order_by("name")
        self.fields["credit_type"].queryset = CreditType.objects.filter(active=True)

    def selected_credit_types(self):
        chosen = self.cleaned_data.get("credit_type")
        return [chosen] if chosen else None

    def clean(self):
        cleaned = super().clean()
        date_from = cleaned.get("date_from")
        date_through = cleaned.get("date_through")
        if date_from and date_through and date_through < date_from:
            self.add_error(
                "date_through", "De einddatum mag niet vóór de begindatum liggen."
            )
        return cleaned


class LocationForm(forms.ModelForm):
    class Meta:
        model = Location
        fields = ("name",)
        labels = {"name": "Naam"}


class LocationEditForm(forms.ModelForm):
    class Meta:
        model = Location
        fields = ("name", "active")
        labels = {"name": "Naam", "active": "Deze locatie kan worden gebruikt"}


class KioskForm(forms.ModelForm):
    class Meta:
        model = Kiosk
        fields = ("name", "location", "clock_mode", "reads_badges")
        labels = {
            "name": "Naam",
            "location": "Locatie",
            "clock_mode": "Wat gebeurt er bij scannen?",
            "reads_badges": "Leest ook pasjes",
        }


class NFCTagForm(forms.ModelForm):
    class Meta:
        model = NFCTag
        fields = ("name", "location", "clock_mode")
        labels = {
            "name": "Naam",
            "location": "Locatie",
            "clock_mode": "Wat gebeurt er bij scannen?",
        }
