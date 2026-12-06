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
    BuildDay,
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
        self.fields["username"].help_text = "Hiermee log je in. Bijvoorbeeld je voornaam, zonder spaties."
        self.fields["password1"].help_text = "Minstens 8 tekens, niet alleen cijfers."
        self.fields["password2"].help_text = ""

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
        self.warn_hours = settings.MANUAL_ENTRY_WARN_HOURS
        # Gevuld zodra de duur boven ``MANUAL_ENTRY_WARN_HOURS`` ligt en nog
        # niet is bevestigd: de tekst voor de bevestigingsstap.
        self.long_entry_warning = ""
        # Het pauzeveld bestaat alleen wanneer de organisatie pauzes gebruikt.
        platform = PlatformSettings.current()
        self.breaks_enabled = platform.breaks_enabled
        if self.breaks_enabled:
            automatic = bool(platform.auto_break_after_hours and platform.auto_break_minutes)
            self.fields["break_minutes"] = forms.IntegerField(
                label="Pauze in minuten",
                required=False,
                min_value=0,
                max_value=24 * 60,
                help_text=(
                    (
                        f"Tijd die niet meetelt. Leeg laten: vanaf "
                        f"{platform.auto_break_after_hours} uur gaat er "
                        f"automatisch {platform.auto_break_minutes} minuten af, "
                        "net als bij klokken. Vul 0 in als je geen pauze had."
                    )
                    if automatic and entry is None
                    else "Tijd die niet meetelt. Laat leeg of vul 0 in als je geen pauze had."
                ),
                widget=forms.NumberInput(attrs={"inputmode": "numeric", "step": 5}),
            )
        # Een uitzonderlijk lange registratie (een typefout als 08:00–04:00 is
        # snel gemaakt) vraagt eerst om bevestiging. Geen blokkade: aangevinkt
        # gaat hij gewoon naar beoordeling.
        self.fields["confirm_long"] = forms.BooleanField(
            label="Ja, deze tijden kloppen",
            required=False,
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
        elif (
            self.warn_hours
            and elapsed(started_at, ended_at) > timedelta(hours=self.warn_hours)
            and not cleaned.get("confirm_long")
        ):
            hours = elapsed_minutes(started_at, ended_at) / 60
            hours_text = f"{hours:.1f}".rstrip("0").rstrip(".").replace(".", ",")
            self.long_entry_warning = (
                f"Dit is een registratie van {hours_text} uur. Klopt dat? "
                "Vink dan ‘Ja, deze tijden kloppen’ aan en sla opnieuw op."
            )
            self.add_error("confirm_long", self.long_entry_warning)
        if override and not cleaned.get("override_reason", "").strip():
            self.add_error(
                "override_reason",
                "Leg vast waarom deze afwijking wordt toegestaan.",
            )
        return cleaned


class AdminEntryEditForm(ManualEntryForm):
    """Correctie door een beheerder, met een keuze voor de uitkomst.

    Een correctie keurde altijd goed. Soms wil een beheerder alleen een
    tikfout herstellen en de beoordeling aan een ander laten, of in één keer
    corrigeren en afwijzen.
    """

    APPROVE = "approve"
    PENDING = "pending"
    REJECT = "reject"

    outcome = forms.ChoiceField(
        label="Na het corrigeren",
        choices=(
            (APPROVE, "Goedkeuren"),
            (PENDING, "Beoordeling open laten"),
            (REJECT, "Afwijzen"),
        ),
        initial=APPROVE,
        required=False,
        widget=forms.RadioSelect,
    )
    rejection_reason = forms.CharField(
        label="Reden van afwijzen",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Een beheerder corrigeert juist de tijden; de bevestiging voor lange
        # registraties is voor vrijwilligers die zelf invoeren.
        self.fields.pop("confirm_long", None)
        self.warn_hours = 0

    def clean(self):
        cleaned = super().clean()
        # Zonder keuze (een ouder formulier, een script) blijft het gedrag van
        # vóór deze keuze: corrigeren en goedkeuren.
        cleaned["outcome"] = cleaned.get("outcome") or self.APPROVE
        if cleaned.get("outcome") == self.REJECT and not cleaned.get("rejection_reason", "").strip():
            self.add_error("rejection_reason", "Een reden is verplicht bij afwijzen.")
        return cleaned


class CreditsPageForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Aan/uit-instellingen zijn schakelaars (docs/UI.md).
        for name in ("enabled", "show_table", "show_earned", "show_paid", "show_balance", "show_next_milestone", "show_explanation"):
            if name in self.fields:
                self.fields[name].widget.attrs["role"] = "switch"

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
            "annual_max",
            "visible_on_page",
            "active",
            "sort_order",
        )
        labels = {
            "annual_max": "Jaarmaximum per persoon",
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

    # Bij een vaste eenheid vult de app enkelvoud en meervoud zelf in; alleen
    # bij een eigen eenheid moet de beheerder ze opgeven (productie-audit: een
    # placeholder "munten" leek al ingevuld, en het formulier weigerde stil).
    UNIT_WORDS = {
        CreditType.Unit.TICKET: ("ticket", "tickets"),
        CreditType.Unit.TOKEN: ("munt", "munten"),
        CreditType.Unit.MONEY: ("euro", "euro"),
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["key"]
        self.fields["unit_singular"].required = False
        self.fields["unit_plural"].required = False
        self.fields["unit_singular"].help_text = "Alleen bij een eigen eenheid."

    def clean(self):
        cleaned = super().clean()
        words = self.UNIT_WORDS.get(cleaned.get("unit"))
        if words:
            cleaned["unit_singular"] = cleaned.get("unit_singular") or words[0]
            cleaned["unit_plural"] = cleaned.get("unit_plural") or words[1]
        else:
            for name in ("unit_singular", "unit_plural"):
                if not cleaned.get(name):
                    self.add_error(name, "Vul dit in voor een eigen eenheid.")
        # De eenheid bepaalt twee dingen die een beheerder niet zelf hoeft te
        # onthouden: geld heeft altijd twee decimalen, en alleen geld kan naar
        # een bankrekening. Corrigeren in plaats van afkeuren scheelt een
        # foutmelding over iets wat maar één juiste waarde heeft.
        if cleaned.get("unit") == CreditType.Unit.MONEY:
            cleaned["decimals"] = 2
        else:
            cleaned["payable"] = False
        # Een jaarmaximum zonder bankopdracht begrenst niets: er is geen ronde
        # die het bewaakt.
        if not cleaned.get("payable"):
            cleaned["annual_max"] = None
        return cleaned


WEEKDAY_CHOICES = (
    ("0", "Ma"),
    ("1", "Di"),
    ("2", "Wo"),
    ("3", "Do"),
    ("4", "Vr"),
    ("5", "Za"),
    ("6", "Zo"),
)


class SpecialDayForm(forms.ModelForm):
    """Een tijdvenster waarvoor aparte tegoedregels gelden.

    Eén venster (begint om, eindigt om) of een reeks: op welke weekdagen, van
    welke tot welke datum, en elke keer van hoe laat tot hoe laat. Met
    ``repeat`` kiest de beheerder welke van de twee; de velden van de andere
    soort worden dan genegeerd.
    """

    repeat = forms.BooleanField(
        label="Herhalen",
        required=False,
        help_text="Bijvoorbeeld elke zaterdag van het opbouwseizoen.",
    )
    repeat_weekdays = forms.MultipleChoiceField(
        label="Op",
        choices=WEEKDAY_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = SpecialDay
        field_classes = {"starts_at": UTCDateTimeField, "ends_at": UTCDateTimeField}
        fields = (
            "key",
            "name",
            "starts_at",
            "ends_at",
            "repeat_from",
            "repeat_until",
            "daily_starts",
            "daily_ends",
            "description",
            "show_on_dashboard",
            "active",
        )
        labels = {
            "key": "Sleutel",
            "name": "Naam",
            "starts_at": "Begint om",
            "ends_at": "Eindigt om",
            "repeat_from": "Van",
            "repeat_until": "Tot en met",
            "daily_starts": "Elke keer van",
            "daily_ends": "Tot",
            "description": "Toelichting",
            "show_on_dashboard": "Tonen op het dashboard",
            "active": "In gebruik",
        }
        help_texts = {
            "starts_at": "Dag, maand, jaar en tijd.",
            "ends_at": "Dag, maand, jaar en tijd. Mag over middernacht lopen.",
            "repeat_from": "Dag, maand, jaar.",
            "repeat_until": "Dag, maand, jaar.",
            "daily_ends": "Een tijd vóór de begintijd betekent: tot de volgende dag.",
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
            "repeat_from": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "repeat_until": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "daily_starts": forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
            "daily_ends": forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
            "description": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Wie deze dag minimaal acht uur werkt, krijgt een vaste vergoeding.",
                }
            ),
        }

    SERIES_FIELDS = ("repeat_from", "repeat_until", "daily_starts", "daily_ends")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("starts_at", "ends_at"):
            self.fields[name].input_formats = ("%Y-%m-%dT%H:%M",)
            # Bij een reeks rekent de app begin en einde zelf uit.
            self.fields[name].required = False
        for name in ("repeat_from", "repeat_until"):
            self.fields[name].input_formats = ("%Y-%m-%d",)
        for name in ("daily_starts", "daily_ends"):
            self.fields[name].input_formats = ("%H:%M", "%H:%M:%S")
        # De volgorde waarin het formulier leest: eerst de keuze, dan de velden.
        order = ["key", "name", "repeat", "starts_at", "ends_at", "repeat_weekdays",
                 *self.SERIES_FIELDS, "description", "show_on_dashboard", "active"]
        self.order_fields(order)
        if not self.is_bound and self.instance.pk and self.instance.is_series:
            self.initial["repeat"] = True
            self.initial["repeat_weekdays"] = [
                str(number) for number in self.instance.weekday_numbers
            ]
        if self.instance.pk:
            del self.fields["key"]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("repeat"):
            weekdays = sorted({int(value) for value in cleaned.get("repeat_weekdays") or []})
            if not weekdays:
                self.add_error("repeat_weekdays", "Kies minstens één weekdag.")
            messages = {
                "repeat_from": "Vul de eerste dag van de reeks in.",
                "repeat_until": "Vul de laatste dag van de reeks in.",
                "daily_starts": "Vul in hoe laat het elke keer begint.",
                "daily_ends": "Vul in hoe laat het elke keer eindigt.",
            }
            for name, message in messages.items():
                if cleaned.get(name) is None and name not in self.errors:
                    self.add_error(name, message)
            if self.errors:
                return cleaned
            if cleaned["repeat_until"] < cleaned["repeat_from"]:
                self.add_error("repeat_until", "De laatste dag mag niet vóór de eerste liggen.")
                return cleaned
            if cleaned["daily_starts"] == cleaned["daily_ends"]:
                self.add_error("daily_ends", "Begin- en eindtijd mogen niet gelijk zijn.")
                return cleaned
            windows = SpecialDay.series_windows(
                set(weekdays), cleaned["repeat_from"], cleaned["repeat_until"],
                cleaned["daily_starts"], cleaned["daily_ends"],
            )
            if not windows:
                self.add_error(
                    "repeat_weekdays",
                    "Tussen deze data valt geen enkele gekozen weekdag.",
                )
                return cleaned
            self.instance.weekdays = ",".join(str(number) for number in weekdays)
            cleaned["starts_at"] = windows[0][0]
            cleaned["ends_at"] = windows[-1][1]
            return cleaned
        self.instance.weekdays = ""
        for name in self.SERIES_FIELDS:
            cleaned[name] = None
        starts_at = cleaned.get("starts_at")
        ends_at = cleaned.get("ends_at")
        if starts_at is None and "starts_at" not in self.errors:
            self.add_error("starts_at", "Vul in wanneer de dag begint.")
        if ends_at is None and "ends_at" not in self.errors:
            self.add_error("ends_at", "Vul in wanneer de dag eindigt.")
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
            "audience",
            "payout_kind",
            "amount",
            "min_hours_per_day",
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
            "audience": "Geldt voor",
            "payout_kind": "Uitkering",
            "amount": "Bedrag",
            "min_hours_per_day": "Minstens uren per dag",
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
            "min_hours_per_day": (
                "Alleen bij ‘Per gewerkte dag’: een kalenderdag telt mee vanaf "
                "dit aantal uren."
            ),
        }
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "€ 5,00 per gewerkt uur"}),
            "min_hours_per_day": forms.NumberInput(attrs={"step": "0.25", "min": "0", "max": "24"}),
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
        for name in ("amount", "max_amount", "min_hours_per_day"):
            value = getattr(self.instance, name, None)
            if value is not None and not self.is_bound:
                self.initial[name] = format(value.normalize(), "f")
        if not self.instance.pk:
            # Een nieuwe regel telt pas mee als de beheerder hem aanzet. Zo
            # kunnen eerst de voorwaarden erbij, zonder dat de regel intussen
            # al iedereen een tegoed geeft.
            self.fields["active"].initial = False
            self.initial["active"] = False
            self.fields["active"].help_text = (
                "Staat uit tot je hem aanzet. Voeg eerst de voorwaarden toe."
            )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("payout_kind") != CreditRule.Payout.PER_DAY:
            cleaned["min_hours_per_day"] = None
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
                "Dag, maand, jaar en tijd, binnen het venster van de speciale dag. "
                "Bij een reeks kies je een tijdstip in een van de keren; dezelfde "
                "kloktijd geldt dan voor elke keer."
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
    """Vastleggen dat een munt of ticket is uitgereikt.

    Geld staat er niet tussen: dat gaat alleen via een uitbetaalronde. Of het
    aantal binnen het saldo blijft, controleert ``payouts.record_handout`` onder
    de domeinlock; het formulier kent het saldo op het moment van opslaan niet.
    """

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
        field = self.fields["credit_type"]
        field.queryset = CreditType.objects.filter(active=True)
        # Alleen munten, tickets en eigen eenheden in de keuzelijst. De
        # queryset blijft breder, zodat een geldsoort die toch binnenkomt een
        # duidelijke melding krijgt in plaats van "geen geldige keuze".
        field.choices = [("", field.empty_label)] + [
            (item.pk, str(item))
            for item in field.queryset
            if item.handout_allowed
        ]

    def clean_credit_type(self):
        credit_type = self.cleaned_data["credit_type"]
        if not credit_type.handout_allowed:
            raise forms.ValidationError(
                f"{credit_type.name} is geld; dat gaat alleen via een "
                "uitbetaalronde (Tegoeden → Uitbetalen), niet via uitreiken."
            )
        return credit_type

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


class _SingleIbanErrorMixin:
    """Toon bij een ongeldig rekeningnummer één melding, niet twee.

    ``clean_iban`` weigert het nummer; daarna valideert het model zichzelf met
    een lege IBAN en voegde "Vul een rekeningnummer in" toe naast "Dit
    rekeningnummer klopt niet" (B9). Alleen de eerste is waar.
    """

    def _post_clean(self):
        before = self._errors.get("iban")
        snapshot = list(before) if before else None
        super()._post_clean()
        if snapshot is not None:
            self._errors["iban"] = self.error_class(snapshot)


class PayoutAccountForm(_SingleIbanErrorMixin, forms.ModelForm):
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


class PosterTextForm(forms.ModelForm):
    """De tekst op de poster bij de ingang."""

    class Meta:
        model = PlatformSettings
        fields = ("poster_title", "poster_lead", "poster_steps", "poster_foot_title", "poster_foot_text")
        labels = {
            "poster_title": "Kop",
            "poster_lead": "Intro",
            "poster_steps": "Stappen",
            "poster_foot_title": "Onderaan, vet",
            "poster_foot_text": "Onderaan",
        }
        help_texts = {
            "poster_title": "Een nieuwe regel blijft een nieuwe regel.",
            "poster_steps": "Eén stap per regel, hooguit vier.",
        }
        widgets = {
            "poster_title": forms.Textarea(attrs={"rows": 2}),
            "poster_lead": forms.Textarea(attrs={"rows": 2}),
            "poster_steps": forms.Textarea(attrs={"rows": 4}),
            "poster_foot_text": forms.Textarea(attrs={"rows": 2}),
        }

    def clean_poster_title(self):
        lines = [line.strip() for line in self.cleaned_data["poster_title"].splitlines() if line.strip()]
        if not lines:
            raise forms.ValidationError("Vul een kop in.")
        if len(lines) > 3:
            raise forms.ValidationError("Hooguit drie regels.")
        return "\n".join(lines)

    def clean_poster_steps(self):
        lines = [line.strip() for line in self.cleaned_data["poster_steps"].splitlines() if line.strip()]
        if not lines:
            raise forms.ValidationError("Zet er minstens één stap in.")
        if len(lines) > 4:
            raise forms.ValidationError("Hooguit vier stappen; de poster moet op één A4 passen.")
        if any(len(line) > 90 for line in lines):
            raise forms.ValidationError("Houd elke stap korter dan 90 tekens.")
        return "\n".join(lines)

    def clean(self):
        data = super().clean()
        for name in ("poster_lead", "poster_foot_title", "poster_foot_text"):
            if name in data:
                data[name] = " ".join(data[name].split())
        return data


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
                "Gebruik {platform}, {jaar} (van de uitvoerdatum), {naam} en "
                "{kenmerk}. Hoogstens 140 tekens na invullen; langer wordt "
                "ingekort."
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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Standaard de eerstvolgende werkdag; dan is één tik genoeg.
        day = timezone.localdate() + timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
        self.fields["execution_date"].initial = day.isoformat()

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
        if self.instance._state.adding:
            # Eén pasje per persoon: wie er al een heeft, staat niet in de lijst.
            self.fields["user"].queryset = self.fields["user"].queryset.exclude(
                pk__in=VolunteerBadge.objects.filter(
                    revoked_at__isnull=True, deleted_at__isnull=True
                ).values("user_id")
            )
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


class AdminPayoutAccountForm(_SingleIbanErrorMixin, forms.ModelForm):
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
            "auto_break_after_hours": "Vanaf (uren werk)",
            "auto_break_minutes": "Pauze (minuten)",
        }
        widgets = {"breaks_enabled": forms.CheckboxInput(attrs={"role": "switch"})}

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


# Verder vooruit herhalen is vrijwel zeker een vergissing in het jaartal.
REPEAT_MAX_DAYS = 366


class NewShiftForm(ShiftForm):
    """Het dienstformulier bij aanmaken, met "herhaal wekelijks tot"."""

    repeat_until = forms.DateField(
        label="Herhaal wekelijks tot en met",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Leeg laten voor één dienst. Wat zou botsen, wordt overgeslagen en gemeld.",
    )

    def clean(self):
        cleaned = super().clean()
        until = cleaned.get("repeat_until")
        starts_at = cleaned.get("starts_at")
        if until and starts_at:
            first_day = timezone.localtime(starts_at).date()
            if until < first_day:
                self.add_error("repeat_until", "Deze datum ligt vóór de dienst.")
            elif (until - first_day).days > REPEAT_MAX_DAYS:
                self.add_error("repeat_until", "Herhaal maximaal een jaar vooruit.")
        return cleaned


class _PartTimesMixin:
    """Begin- en eindtijd per dagdeel: allebei of geen van beide."""

    PART_FIELDS = (
        ("morning", "Ochtend"),
        ("afternoon", "Middag"),
        ("evening", "Avond"),
    )

    def _setup_part_times(self):
        from .planning import DEFAULT_PART_TIMES

        for part, label in self.PART_FIELDS:
            default_start, default_end = DEFAULT_PART_TIMES[part]
            for edge, moment in (("start", default_start), ("end", default_end)):
                name = f"{part}_{edge}"
                field = self.fields[name]
                field.required = False
                field.widget = forms.TimeInput(
                    format="%H:%M",
                    attrs={"type": "time", "placeholder": moment.strftime("%H:%M")},
                )
                field.label = f"{label} {'vanaf' if edge == 'start' else 'tot'}"
                field.help_text = f"Standaard {moment:%H:%M}"

    def _clean_part_times(self, cleaned):
        for part, label in self.PART_FIELDS:
            start = cleaned.get(f"{part}_start")
            end = cleaned.get(f"{part}_end")
            if bool(start) != bool(end):
                self.add_error(
                    f"{part}_end" if start else f"{part}_start",
                    f"Vul voor de {label.lower()} zowel een begin- als een eindtijd in, of geen van beide.",
                )
            elif start and end and start == end:
                self.add_error(f"{part}_end", "De eindtijd moet na de begintijd liggen.")
        return cleaned

    def part_times(self):
        return {
            f"{part}_{edge}": self.cleaned_data.get(f"{part}_{edge}")
            for part, _label in self.PART_FIELDS
            for edge in ("start", "end")
        }


_PART_TIME_FIELDS = (
    "morning_start",
    "morning_end",
    "afternoon_start",
    "afternoon_end",
    "evening_start",
    "evening_end",
)


class BuildDayForm(_PartTimesMixin, forms.ModelForm):
    """Eén bouwdag of een reeks: ``first`` t/m ``last`` op de gekozen weekdagen."""

    first = forms.DateField(
        label="Datum",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    last = forms.DateField(
        label="Herhalen tot en met",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Leeg laten voor één dag.",
    )
    weekdays = forms.MultipleChoiceField(
        label="Op",
        required=False,
        choices=(),
        widget=forms.CheckboxSelectMultiple,
    )
    field_order = ("first", "last", "weekdays", "label", "note", *_PART_TIME_FIELDS)

    class Meta:
        model = BuildDay
        fields = ("label", "note", *_PART_TIME_FIELDS)
        labels = {"label": "Omschrijving", "note": "Toelichting"}
        widgets = {
            "label": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld: Decorbouw"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .planning import WEEKDAY_CHOICES

        self.fields["weekdays"].choices = WEEKDAY_CHOICES
        self._setup_part_times()

    def clean(self):
        from .planning import MAX_SERIES_DAYS, MAX_SERIES_SPAN_DAYS, series_dates

        cleaned = self._clean_part_times(super().clean())
        first = cleaned.get("first")
        last = cleaned.get("last")
        weekdays = cleaned.get("weekdays") or []
        if not first:
            return cleaned
        if first < timezone.localdate():
            self.add_error("first", "Deze datum is al geweest.")
            return cleaned
        if not last or last == first:
            cleaned["dates"] = [first]
            return cleaned
        if last < first:
            self.add_error("last", "Deze datum ligt vóór de eerste dag.")
            return cleaned
        if (last - first).days > MAX_SERIES_SPAN_DAYS:
            self.add_error("last", "Een reeks kan maximaal een jaar beslaan.")
            return cleaned
        if not weekdays:
            self.add_error("weekdays", "Kies op welke dagen van de week.")
            return cleaned
        dates = series_dates(first, last, weekdays)
        if not dates:
            self.add_error("weekdays", "Er valt geen enkele gekozen weekdag in deze periode.")
        elif len(dates) > MAX_SERIES_DAYS:
            self.add_error("last", f"Maximaal {MAX_SERIES_DAYS} dagen tegelijk.")
        cleaned["dates"] = dates
        return cleaned


class BuildDayEditForm(_PartTimesMixin, forms.ModelForm):
    """Eén bouwdag aanpassen: datum, omschrijving en tijden."""

    class Meta:
        model = BuildDay
        fields = ("date", "label", "note", *_PART_TIME_FIELDS)
        labels = {"date": "Datum", "label": "Omschrijving", "note": "Toelichting"}
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "label": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld: Decorbouw"}),
        }
        error_messages = {
            "date": {"unique": "Op deze datum staat al een bouwdag."},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._setup_part_times()

    def clean(self):
        cleaned = self._clean_part_times(super().clean())
        day = cleaned.get("date")
        if (
            day
            and day < timezone.localdate()
            and (not self.instance.pk or day != self.instance.date)
        ):
            self.add_error("date", "Deze datum is al geweest.")
        return cleaned


class AvailabilityForm(forms.Form):
    """Wat een vrijwilliger op één bouwdag kan. Geen dagdeel = wissen."""

    parts = forms.MultipleChoiceField(
        label="Dagdelen",
        required=False,
        choices=(
            ("morning", "Ochtend"),
            ("afternoon", "Middag"),
            ("evening", "Avond"),
            ("all", "Hele dag"),
        ),
        widget=forms.CheckboxSelectMultiple,
    )
    note = forms.CharField(
        label="Opmerking",
        required=False,
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Bijvoorbeeld: kan pas na 10:00"}),
    )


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
        ("bezoekers", "Bezoekersapp: timetable en plattegrond"),
        ("clock", "Klokken"),
        ("credits", "Tegoeden"),
        ("entry", "Urenbeoordeling"),
        ("export", "Downloads"),
        ("festival", "Festival: taken, lijsten en vergoedingen"),
        ("kiosk", "QR-schermen"),
        ("location", "Werkplekken"),
        ("manual", "Zelf ingevoerde uren"),
        ("nfc", "NFC-stickers"),
        ("passkey", "Toestellen"),
        ("planning", "Bouwdagen"),
        ("platform", "Platform"),
        ("practice", "Oefenmodus"),
        ("privacy", "Bewaartermijnen"),
        ("qr", "QR-scans"),
        ("security", "Beveiligingsbeleid"),
        ("shift", "Rooster"),
        ("sponsoring", "Sponsoring en vrijkaarten"),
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


class SeasonSettingsForm(forms.ModelForm):
    """Naam en einddatum van het seizoen, en de automatische goedkeuring."""

    class Meta:
        model = PlatformSettings
        fields = (
            "season_name",
            "season_ends_on",
            "auto_approve_proven",
            "auto_approve_manual_clock",
        )
        labels = {
            "season_name": "Naam van het huidige seizoen",
            "season_ends_on": "Seizoen loopt tot",
            "auto_approve_proven": "Bewezen uren automatisch goedkeuren",
            "auto_approve_manual_clock": "Klokknop-uren automatisch goedkeuren, behalve uitzonderingen",
        }
        help_texts = {
            "season_name": "Bijvoorbeeld ‘Seizoen 2026’. Leeg: het jaartal van de start.",
        }
        widgets = {
            "season_ends_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }


class SeasonCloseForm(forms.Form):
    """Seizoen afsluiten: alle urentellers op nul, met een bevestiging."""

    season_name = forms.CharField(
        label="Naam van het seizoen dat je afsluit",
        max_length=80,
    )
    next_season_name = forms.CharField(
        label="Naam van het nieuwe seizoen",
        max_length=80,
        required=False,
        help_text="Bijvoorbeeld het jaar van het volgende festival.",
    )
    confirm = forms.BooleanField(
        label=(
            "Ik heb de uren geëxporteerd en begrijp dat iedereen opnieuw op nul "
            "begint. Eerdere uren blijven alleen-lezen zichtbaar."
        ),
    )

    def clean(self):
        cleaned = super().clean()
        old = (cleaned.get("season_name") or "").strip().casefold()
        new = (cleaned.get("next_season_name") or "").strip().casefold()
        if old and new and old == new:
            # Twee seizoenen met dezelfde naam waren voor vrijwilligers niet
            # uit elkaar te houden ("Seizoen 2026" en "Seizoen 2026 (1)").
            self.add_error("next_season_name", "Kies een andere naam dan het seizoen dat je afsluit.")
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
        help_text="Dag, maand, jaar.",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_through = forms.DateField(
        label="Tot en met",
        required=False,
        help_text="Dag, maand, jaar.",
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
        label="Seizoen",
        required=False,
        choices=(
            ("current", "Huidig seizoen"),
            ("previous", "Eerdere seizoenen"),
            ("all", "Alle seizoenen"),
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
        labels = {"name": "Naam", "active": "In gebruik"}


class KioskForm(forms.ModelForm):
    class Meta:
        model = Kiosk
        fields = ("name", "location", "clock_mode", "reads_badges")
        labels = {
            "name": "Naam",
            "location": "Werkplek",
            "clock_mode": "Wat gebeurt er bij scannen?",
            "reads_badges": "Leest ook pasjes",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].empty_label = "Kies een werkplek"


class NFCTagForm(forms.ModelForm):
    class Meta:
        model = NFCTag
        fields = ("name", "location", "clock_mode")
        labels = {
            "name": "Naam",
            "location": "Werkplek",
            "clock_mode": "Wat gebeurt er bij scannen?",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].empty_label = "Kies een werkplek"
