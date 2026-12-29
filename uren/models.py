import secrets
import uuid
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from . import iban as iban_tools
from .locking import serialised
from .timeutils import elapsed_minutes, to_utc


class OptionalEmailUserManager(UserManager):
    def _create_user(self, username, email, password, **extra_fields):
        return super()._create_user(username, email or None, password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("status", User.Status.ACTIVE)
        extra_fields.setdefault("is_admin", True)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self._create_user(username, email, password, **extra_fields)


class User(AbstractUser):
    LAST_ACTIVE_ADMIN_ERROR = (
        "Er moet altijd minimaal één actief adminaccount overblijven."
    )

    class Status(models.TextChoices):
        PENDING = "pending", "Wacht op activatie"
        ACTIVE = "active", "Actief"
        BLOCKED = "blocked", "Geblokkeerd"
        DELETED = "deleted", "Verwijderd"

    class PasskeyRequirement(models.TextChoices):
        INHERIT = "inherit", "Platformbeleid volgen"
        REQUIRED = "required", "Altijd verplicht"
        EXEMPT = "exempt", "Uitzondering voor eigen uren"

    email = models.EmailField("e-mailadres", unique=True, null=True, blank=True)
    full_name = models.CharField("volledige naam", max_length=180)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    is_volunteer = models.BooleanField("vrijwilliger", default=True)
    is_controller = models.BooleanField("controleur", default=False)
    is_admin = models.BooleanField("admin", default=False)
    passkey_requirement = models.CharField(
        "passkeyvereiste",
        max_length=16,
        choices=PasskeyRequirement.choices,
        default=PasskeyRequirement.INHERIT,
    )
    passkey_exemption_reason = models.TextField(
        "reden voor passkey-uitzondering",
        blank=True,
    )
    passkey_exempt_until = models.DateTimeField(
        "passkey-uitzondering geldig tot",
        null=True,
        blank=True,
    )
    passkey_policy_updated_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    passkey_policy_updated_at = models.DateTimeField(null=True, blank=True)
    badge_only = models.BooleanField(
        "werkt alleen met een pasje",
        default=False,
        help_text=(
            "Voor vrijwilligers zonder smartphone. Het account kan niet "
            "inloggen; klokken gaat uitsluitend via het leesstation."
        ),
    )
    credits_excluded = models.BooleanField(
        "verdient geen tegoeden",
        default=False,
    )
    credits_excluded_reason = models.TextField(
        "reden voor uitsluiting van tegoeden",
        blank=True,
    )
    current_hours_cycle = models.PositiveIntegerField(default=1, editable=False)
    hours_cycle_started_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )
    # Wanneer deze beheerder het overzicht voor het laatst opende. Het
    # overzicht laat zien wat er sinds dat moment is bijgekomen; beheerders
    # kijken niet elke dag (uren/overview.py).
    admin_overview_seen_at = models.DateTimeField(
        "overzicht laatst bekeken",
        null=True,
        blank=True,
        editable=False,
    )
    objects = OptionalEmailUserManager()
    REQUIRED_FIELDS = ["full_name"]

    @property
    def is_active_operator(self):
        return self.status == self.Status.ACTIVE and self.is_active

    @property
    def is_active_admin(self):
        return self.is_admin and self.status == self.Status.ACTIVE and self.is_active

    def _protect_last_active_admin(self):
        if not self.pk:
            return
        previous = type(self).objects.filter(pk=self.pk).values(
            "is_admin", "status", "is_active"
        ).first()
        previously_active_admin = bool(
            previous
            and previous["is_admin"]
            and previous["status"] == self.Status.ACTIVE
            and previous["is_active"]
        )
        if (
            previously_active_admin
            and not self.is_active_admin
            and not type(self).objects.exclude(pk=self.pk).filter(
                is_admin=True,
                status=self.Status.ACTIVE,
                is_active=True,
            ).exists()
        ):
            raise ValidationError(self.LAST_ACTIVE_ADMIN_ERROR)

    def clean(self):
        super().clean()
        self._protect_last_active_admin()

    @serialised
    def save(self, *args, **kwargs):
        previous = type(self).objects.filter(pk=self.pk).first() if self.pk else None
        self._protect_last_active_admin()
        self.email = self.email.strip().casefold() if self.email else None
        if self.status in (self.Status.BLOCKED, self.Status.DELETED):
            self.is_active = False
        elif self.status == self.Status.ACTIVE:
            self.is_active = True
        # De applicatierol geeft alleen toegang tot ons eigen beheer. Alleen
        # accounts die expliciet via createsuperuser/bootstrap zijn gemaakt
        # houden de afzonderlijke Django-beheerrechten.
        if not self.is_admin:
            self.is_staff = False
            self.is_superuser = False
        if kwargs.get("update_fields") is not None and not self.is_admin:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {
                "is_staff",
                "is_superuser",
            }
        if (
            kwargs.get("update_fields") is not None
            and "status" in kwargs["update_fields"]
        ):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"is_active"}
        # Een bewust gezet wachtwoord (set_password), niet het stille herberekenen
        # van de hash bij het inloggen: Django zet _password daarna weer op None.
        password_set = getattr(self, "_password", None) is not None
        result = super().save(*args, **kwargs)
        if previous is not None:
            # Gebruik de opgeslagen waarden: update_fields kan bewust maar een
            # deel van een (mogelijk verouderd) object opslaan. Ook een oude,
            # al geblokkeerde uitgever mag bij promoveren niets laten herleven.
            current = type(self).objects.get(pk=self.pk)
            now = timezone.now()
            if not previous.is_active_admin or not current.is_active_admin:
                Invitation.objects.filter(created_by=self, revoked_at__isnull=True).update(revoked_at=now)
                PasswordResetGrant.objects.filter(created_by=self, used_at__isnull=True).update(used_at=now)
                TagProvisioningToken.objects.filter(created_by=self, expires_at__gt=now).update(expires_at=now)
            if (previous.password != current.password or
                not previous.is_active_operator or not current.is_active_operator or
                previous.badge_only or current.badge_only):
                PasswordResetGrant.objects.filter(user=self, used_at__isnull=True).update(used_at=now)
            # Een passkey is ook een manier om in te loggen. Wie zijn wachtwoord
            # (laat) herstellen, of alleen nog een pasje heeft, houdt dus geen
            # passkey over die iemand anders met het oude wachtwoord kan hebben
            # gekoppeld.
            if (password_set and previous.password != current.password) or (
                current.badge_only and not previous.badge_only
            ):
                revoked = self.passkeys.filter(revoked_at__isnull=True).update(revoked_at=now)
                if revoked:
                    from .audit import record_event

                    record_event(
                        "passkey.revoked_with_password",
                        target=self,
                        details={"passkeys": revoked, "reason": "badge_only" if current.badge_only else "password"},
                    )
        return result

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                condition=Q(email__isnull=False),
                name="unique_user_email_case_insensitive",
            )
        ]

    def delete(self, *args, **kwargs):
        if self.is_active_admin and not type(self).objects.exclude(pk=self.pk).filter(
            is_admin=True,
            status=self.Status.ACTIVE,
            is_active=True,
        ).exists():
            raise ValidationError(self.LAST_ACTIVE_ADMIN_ERROR)
        return super().delete(*args, **kwargs)

    def __str__(self):
        # Keuzelijsten (rooster, filters, export) tonen de naam, niet de
        # gebruikersnaam (screenshotaudit 2 november 2026).
        return self.get_full_name() or self.username

    def get_full_name(self):
        return self.full_name or self.username


class Location(models.Model):
    name = models.CharField(max_length=120, unique=True)
    active = models.BooleanField(default=True)
    # Een werkplek waar ooit uren op zijn geklokt kan niet echt weg: die uren
    # verwijzen ernaar. Verwijderd betekent dan: uit elke lijst, de uren blijven.
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name


class Passkey(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="passkeys")
    name = models.CharField(max_length=100, default="Mijn passkey")
    credential_id = models.BinaryField(unique=True)
    public_key = models.BinaryField()
    sign_count = models.PositiveBigIntegerField(default=0)
    transports = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    @property
    def active(self):
        return self.revoked_at is None


class PasskeyPairing(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="passkey_pairings",
    )
    source_passkey = models.ForeignKey(
        Passkey,
        on_delete=models.PROTECT,
        related_name="pairings",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    @property
    def usable(self):
        return (
            self.used_at is None
            and self.expires_at > timezone.now()
            and self.source_passkey.revoked_at is None
        )


class PasskeyRecovery(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Wacht op beheerder"
        APPROVED = "approved", "Goedgekeurd"
        USED = "used", "Gebruikt"
        REJECTED = "rejected", "Afgewezen"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="passkey_recoveries")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    token_hash = models.CharField(max_length=64, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    used_at = models.DateTimeField(null=True, blank=True)


class CreditsPage(models.Model):
    class DisplayRounding(models.TextChoices):
        DECIMAL = "decimal", "Met maximaal twee decimalen"
        DOWN = "down", "Naar beneden op hele uren"
        UP = "up", "Naar boven op hele uren"

    class CalculationRounding(models.TextChoices):
        EXACT = "exact", "Niet afronden"
        DOWN = "down", "Naar beneden op hele uren"
        UP = "up", "Naar boven op hele uren"

    enabled = models.BooleanField(default=False)
    display_rounding = models.CharField(
        max_length=8,
        choices=DisplayRounding.choices,
        default=DisplayRounding.DECIMAL,
    )
    calculation_rounding = models.CharField(
        max_length=8,
        choices=CalculationRounding.choices,
        default=CalculationRounding.EXACT,
    )
    content = models.TextField(blank=True)
    # Welke kolommen de tegoedentabel toont. Niet iedere organisatie wil
    # bijvoorbeeld laten zien wat er al is uitgekeerd.
    show_table = models.BooleanField("tegoedentabel tonen", default=True)
    show_earned = models.BooleanField("kolom Verdiend", default=True)
    show_paid = models.BooleanField("kolom Uitgekeerd", default=True)
    show_balance = models.BooleanField("kolom Saldo", default=True)
    show_explanation = models.BooleanField("kolom Uitleg", default=True)
    show_next_milestone = models.BooleanField("kolom Nog te gaan", default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    updated_at = models.DateTimeField(auto_now=True)


class CreditType(models.Model):
    """Een soort tegoed: een ticket, een munt, een uitbetaling in geld of iets
    wat de organisatie zelf bedenkt.

    Bewust rijen en geen keuzelijst in code. Welke tickets er bestaan verschilt
    per evenement, en een nieuw soort tegoed hoort geen migratie te vragen.
    De sleutel is beperkt tot kleine letters, cijfers en liggende streepjes,
    omdat hij letterlijk in placeholders terechtkomt (``%TEGOED_MUNTEN``).
    """

    KEY_VALIDATOR = RegexValidator(
        r"^[a-z][a-z0-9_]*$",
        "Gebruik alleen kleine letters, cijfers en liggende streepjes, "
        "beginnend met een letter.",
    )

    class Unit(models.TextChoices):
        TICKET = "ticket", "Ticket"
        TOKEN = "token", "Munt"
        MONEY = "money", "Geld"
        CUSTOM = "custom", "Eigen eenheid"

    class Combine(models.TextChoices):
        SUM = "sum", "Alle regels bij elkaar optellen"
        HIGHEST = "highest", "Alleen de hoogste regel telt"

    key = models.SlugField(
        "sleutel",
        max_length=40,
        unique=True,
        validators=[KEY_VALIDATOR],
        help_text="Komt terug in placeholders, bijvoorbeeld %TEGOED_MUNTEN.",
    )
    name = models.CharField("naam", max_length=80)
    unit = models.CharField(
        "eenheid",
        max_length=10,
        choices=Unit.choices,
        default=Unit.TOKEN,
    )
    unit_singular = models.CharField("eenheid enkelvoud", max_length=30)
    unit_plural = models.CharField("eenheid meervoud", max_length=30)
    decimals = models.PositiveSmallIntegerField(
        "decimalen",
        default=0,
        help_text="Geld heeft er altijd twee; tickets en munten meestal geen.",
    )
    combine = models.CharField(
        "meerdere regels",
        max_length=10,
        choices=Combine.choices,
        default=Combine.SUM,
    )
    payable = models.BooleanField(
        "uitbetalen via een bankopdracht",
        default=False,
        help_text="Alleen mogelijk bij de eenheid Geld.",
    )
    # Een grens per persoon per kalenderjaar, over alle regels en rondes heen.
    # Bedoeld voor de belastingvrije vrijwilligersvergoeding: wat erboven
    # uitkomt wordt niet verdiend en gaat niet mee in een uitbetaalronde.
    annual_max = models.DecimalField(
        "jaarmaximum",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Hoogstens per persoon per kalenderjaar, bijvoorbeeld de "
            "belastingvrije vrijwilligersvergoeding. Leeg betekent geen maximum."
        ),
    )
    visible_on_page = models.BooleanField(
        "tonen op de pagina Tegoeden",
        default=True,
    )
    active = models.BooleanField("in gebruik", default=True)
    sort_order = models.PositiveSmallIntegerField("volgorde", default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sort_order", "name")
        verbose_name = "tegoedsoort"
        verbose_name_plural = "tegoedsoorten"

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.unit == self.Unit.MONEY:
            # Twee decimalen is geen voorkeur maar een eis: een SEPA-bedrag
            # heeft er precies twee, en een tegoed dat afwijkt zou bij het
            # uitbetalen stilletjes worden afgerond.
            if self.decimals != 2:
                raise ValidationError(
                    {"decimals": "Een tegoed in geld heeft altijd twee decimalen."}
                )
        elif self.payable:
            raise ValidationError(
                {
                    "payable": (
                        "Uitbetalen via een bankopdracht kan alleen bij de "
                        "eenheid Geld."
                    )
                }
            )
        if self.decimals > 4:
            raise ValidationError({"decimals": "Maximaal vier decimalen."})
        if self.annual_max is not None:
            if not self.payable:
                raise ValidationError(
                    {
                        "annual_max": (
                            "Een jaarmaximum hoort bij geld dat via een "
                            "bankopdracht wordt uitbetaald."
                        )
                    }
                )
            if self.annual_max <= 0:
                raise ValidationError(
                    {"annual_max": "Het jaarmaximum moet groter dan nul zijn."}
                )
        if self.key and self.key.endswith("_voluit"):
            # %TEGOED_X_VOLUIT toont het bedrag mét eenheid. Een sleutel die
            # zelf op _voluit eindigt maakt die twee placeholders ononderscheidbaar.
            raise ValidationError(
                {"key": "Een sleutel mag niet op ‘_voluit’ eindigen."}
            )

    @property
    def handout_allowed(self):
        """Mag dit tegoed aan de balie worden uitgereikt?

        Geld nooit: dat gaat alleen via een uitbetaalronde, zodat het
        jaarmaximum, de rekeningcontrole en het bankbestand niet te omzeilen
        zijn.
        """
        return self.unit != self.Unit.MONEY and not self.payable

    @property
    def quantum(self):
        return Decimal(1).scaleb(-self.decimals)

    def quantize(self, value):
        """Rond af op het aantal decimalen van deze soort.

        Halve eenheden gaan naar boven: bij geld is dat de gangbare afspraak,
        en bij munten en tickets komt een half stuk nooit voor omdat de regels
        zelf al op hele eenheden afronden.
        """
        return Decimal(value).quantize(self.quantum, rounding=ROUND_HALF_UP)

    def format_number(self, value):
        return f"{self.quantize(value):f}".replace(".", ",")

    def format_amount(self, value):
        """Bedrag met eenheid, zoals het op het scherm en in de export staat."""
        number = self.format_number(value)
        if self.unit == self.Unit.MONEY:
            return f"€ {number}"
        label = (
            self.unit_singular
            if abs(self.quantize(value)) == 1
            else self.unit_plural
        )
        return f"{number} {label}".strip()


WEEKDAY_NAMES = (
    "maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag",
)
MONTH_ABBREVIATIONS = (
    "jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec",
)


def _dutch_list(items):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} en {items[-1]}"


def _short_date(value, *, year=True):
    text = f"{value.day} {MONTH_ABBREVIATIONS[value.month - 1]}"
    return f"{text} {value.year}" if year else text


class SpecialDay(models.Model):
    """Een venster in de tijd waarvoor aparte tegoedregels gelden.

    Een venster en geen kalenderdatum: een opbouwdag loopt van donderdag 20:00
    tot vrijdag 04:00, en met een datum zou de helft van die uren op de
    verkeerde dag vallen.

    Een speciale dag kan ook een reeks zijn: "elke zaterdag van 5 september
    tot en met 28 november, 09:00–18:00". Elke keer is dan een eigen venster
    (``windows``). ``starts_at`` en ``ends_at`` worden bij een reeks berekend:
    het begin van de eerste en het einde van de laatste keer. Zo blijven de
    sortering, de status en het dashboard werken zonder dat ze van reeksen
    hoeven te weten.
    """

    KEY_VALIDATOR = CreditType.KEY_VALIDATOR
    # Ruim een jaar dagelijks. Meer is vrijwel zeker een tikfout in een datum,
    # en elke keer kost rekenwerk bij elke berekening.
    MAX_OCCURRENCES = 400

    key = models.SlugField(
        "sleutel",
        max_length=40,
        unique=True,
        validators=[KEY_VALIDATOR],
        help_text="Komt terug in placeholders, bijvoorbeeld %UREN_OP_OPBOUWDAG.",
    )
    name = models.CharField("naam", max_length=80)
    starts_at = models.DateTimeField("begint om")
    ends_at = models.DateTimeField("eindigt om")
    # Reeks. Leeg betekent één venster van starts_at tot ends_at.
    weekdays = models.CharField(
        "herhalen op",
        max_length=20,
        blank=True,
        default="",
        help_text="Weekdagen als cijfers, 0 is maandag. Leeg voor één venster.",
    )
    repeat_from = models.DateField("eerste dag van de reeks", null=True, blank=True)
    repeat_until = models.DateField("laatste dag van de reeks", null=True, blank=True)
    daily_starts = models.TimeField("begint elke keer om", null=True, blank=True)
    daily_ends = models.TimeField(
        "eindigt elke keer om",
        null=True,
        blank=True,
        help_text="Vóór de begintijd betekent: de volgende dag.",
    )
    description = models.TextField(
        "toelichting",
        blank=True,
        help_text="Zichtbaar voor vrijwilligers op het dashboard.",
    )
    show_on_dashboard = models.BooleanField(
        "tonen op het dashboard",
        default=True,
    )
    active = models.BooleanField("in gebruik", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("starts_at", "id")
        verbose_name = "speciale dag"
        verbose_name_plural = "speciale dagen"

    def __str__(self):
        return self.name

    @property
    def is_series(self):
        return bool(self.weekdays)

    @property
    def weekday_numbers(self):
        numbers = set()
        for part in (self.weekdays or "").split(","):
            part = part.strip()
            if part.isdecimal() and int(part) < 7:
                numbers.add(int(part))
        return sorted(numbers)

    @staticmethod
    def series_windows(weekdays, repeat_from, repeat_until, daily_starts, daily_ends):
        """Alle vensters van een reeks, in UTC, op volgorde.

        Elke keer begint op de lokale kloktijd ``daily_starts``; ligt
        ``daily_ends`` daarvóór, dan loopt het venster over middernacht. Via de
        lokale tijdzone, zodat 09:00 ook na de overgang naar wintertijd 09:00
        blijft.
        """
        if not (weekdays and repeat_from and repeat_until and daily_starts and daily_ends):
            return []
        if repeat_until < repeat_from or daily_starts == daily_ends:
            return []
        if (repeat_until - repeat_from).days > SpecialDay.MAX_OCCURRENCES * 7:
            return []
        result = []
        day = repeat_from
        while day <= repeat_until:
            if day.weekday() in weekdays:
                end_day = day if daily_ends > daily_starts else day + timedelta(days=1)
                result.append((
                    to_utc(timezone.make_aware(datetime.combine(day, daily_starts))),
                    to_utc(timezone.make_aware(datetime.combine(end_day, daily_ends))),
                ))
            day += timedelta(days=1)
        return result

    def windows(self):
        """De vensters van deze dag: één, of één per keer bij een reeks."""
        if not self.is_series:
            if self.starts_at is None or self.ends_at is None:
                return []
            return [(to_utc(self.starts_at), to_utc(self.ends_at))]
        signature = (
            self.weekdays,
            self.repeat_from,
            self.repeat_until,
            self.daily_starts,
            self.daily_ends,
            timezone.get_current_timezone_name(),
        )
        cached = self.__dict__.get("_windows_cache")
        if cached and cached[0] == signature:
            return cached[1]
        result = self.series_windows(
            set(self.weekday_numbers),
            self.repeat_from,
            self.repeat_until,
            self.daily_starts,
            self.daily_ends,
        )
        self.__dict__["_windows_cache"] = (signature, result)
        return result

    def _apply_series_envelope(self):
        windows = self.windows()
        if windows:
            self.starts_at = windows[0][0]
            self.ends_at = windows[-1][1]

    def clean(self):
        super().clean()
        if self.is_series:
            errors = {}
            for name, message in (
                ("repeat_from", "Vul de eerste dag van de reeks in."),
                ("repeat_until", "Vul de laatste dag van de reeks in."),
                ("daily_starts", "Vul in hoe laat het elke keer begint."),
                ("daily_ends", "Vul in hoe laat het elke keer eindigt."),
            ):
                if getattr(self, name) is None:
                    errors[name] = message
            if not self.weekday_numbers:
                errors["weekdays"] = "Kies minstens één weekdag."
            if errors:
                raise ValidationError(errors)
            if self.repeat_until < self.repeat_from:
                raise ValidationError(
                    {"repeat_until": "De laatste dag mag niet vóór de eerste liggen."}
                )
            if self.daily_starts == self.daily_ends:
                raise ValidationError(
                    {"daily_ends": "Begin- en eindtijd mogen niet gelijk zijn."}
                )
            if (self.repeat_until - self.repeat_from).days > self.MAX_OCCURRENCES * 7:
                raise ValidationError(
                    {"repeat_until": "Deze reeks is te lang; kies een kortere periode."}
                )
            windows = self.windows()
            if not windows:
                raise ValidationError(
                    {"weekdays": "Tussen deze data valt geen enkele gekozen weekdag."}
                )
            if len(windows) > self.MAX_OCCURRENCES:
                raise ValidationError(
                    {
                        "repeat_until": (
                            f"Deze reeks heeft {len(windows)} keer; hoogstens "
                            f"{self.MAX_OCCURRENCES} kan."
                        )
                    }
                )
            self._apply_series_envelope()
            return
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError(
                {"ends_at": "De eindtijd moet na de begintijd liggen."}
            )

    def save(self, *args, **kwargs):
        if self.is_series:
            self._apply_series_envelope()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {
                    "starts_at", "ends_at",
                }
        elif kwargs.get("update_fields") is None:
            self.repeat_from = self.repeat_until = None
            self.daily_starts = self.daily_ends = None
        return super().save(*args, **kwargs)

    @property
    def series_label(self):
        """Bijvoorbeeld "elke zaterdag van 5 sep t/m 28 nov 2026, 09:00–18:00"."""
        if not self.is_series:
            return ""
        days = _dutch_list(WEEKDAY_NAMES[number] for number in self.weekday_numbers)
        first, last = self.repeat_from, self.repeat_until
        period = ""
        if first and last:
            same_year = first.year == last.year
            period = (
                f" van {_short_date(first, year=not same_year)} t/m {_short_date(last)}"
            )
        times = ""
        if self.daily_starts and self.daily_ends:
            times = f", {self.daily_starts:%H:%M}–{self.daily_ends:%H:%M}"
            if self.daily_ends < self.daily_starts:
                times += " (tot de volgende dag)"
        return f"elke {days}{period}{times}"

    @property
    def occurrence_count(self):
        return len(self.windows())

    @property
    def window_label(self):
        from .timeutils import format_range

        if self.is_series:
            return self.series_label
        return format_range(self.starts_at, self.ends_at)

    @property
    def state(self):
        now = timezone.now()
        if self.ends_at <= now:
            return "past"
        if self.starts_at <= now:
            return "running"
        return "upcoming"

    @property
    def state_label(self):
        return {
            "past": "Geweest",
            "running": "Bezig",
            "upcoming": "Komt eraan",
        }[self.state]

    def contains(self, moment):
        """Valt dit moment binnen een van de vensters?"""
        moment = to_utc(moment)
        return any(start <= moment <= end for start, end in self.windows())

    def moment_in_occurrence(self, moment, occurrence_start):
        """Hetzelfde kloktijdstip, maar dan bij de keer die op ``occurrence_start`` begint.

        Een voorwaarde als "ingeklokt vóór 09:30" legt bij een reeks één
        tijdstip vast, in een van de keren. Voor elke andere keer geldt
        dezelfde lokale kloktijd; valt die vóór de begintijd, dan hoort hij bij
        de dag erna (een venster over middernacht).
        """
        if not self.is_series or moment is None or self.daily_starts is None:
            return moment
        wall = timezone.localtime(moment).time().replace(tzinfo=None)
        day = timezone.localtime(occurrence_start).date()
        if wall < self.daily_starts:
            day += timedelta(days=1)
        return to_utc(timezone.make_aware(datetime.combine(day, wall)))

    def overlap_minutes(self, started_at, ended_at):
        """Hoeveel hele minuten van dit tijdvak binnen de vensters vallen."""
        if not started_at or not ended_at:
            return 0
        total = 0
        for window_start, window_end in self.windows():
            start = max(to_utc(started_at), window_start)
            end = min(to_utc(ended_at), window_end)
            if end > start:
                total += elapsed_minutes(start, end)
        return total


class CreditRule(models.Model):
    """Eén manier om een tegoed te verdienen.

    Een regel keert een vast bedrag uit of een bedrag per uur, eventueel onder
    voorwaarden. Wat een regel uitkeert kan hij "verbruiken": de uren die hij
    meetelde verdwijnen dan uit de pot voor de regels eronder. Zo levert een
    speciale dag met een vaste vergoeding niet óók nog het gewone uurtarief op.
    """

    class Payout(models.TextChoices):
        FIXED = "fixed", "Vast bedrag"
        PER_HOUR = "per_hour", "Bedrag per uur"
        PER_DAY = "per_day", "Per gewerkte dag met minstens X uur"

    class HoursScope(models.TextChoices):
        ALL = "all", "Alle uren in de urenperiode"
        DAY = "day", "Alleen uren binnen een speciale dag"

    class Operator(models.TextChoices):
        ALL = "all", "Alle voorwaarden"
        ANY = "any", "Minstens één voorwaarde"

    class Rounding(models.TextChoices):
        EXACT = "exact", "Niet afronden"
        DOWN = "down", "Naar beneden op hele uren"
        UP = "up", "Naar boven op hele uren"

    credit_type = models.ForeignKey(
        CreditType,
        on_delete=models.PROTECT,
        related_name="rules",
        verbose_name="tegoedsoort",
    )
    name = models.CharField("naam", max_length=120)
    payout_kind = models.CharField(
        "uitkering",
        max_length=10,
        choices=Payout.choices,
        default=Payout.PER_HOUR,
    )
    amount = models.DecimalField(
        "bedrag",
        max_digits=10,
        decimal_places=4,
        help_text=(
            "Bij een bedrag per uur: de vergoeding voor één uur. Per gewerkte "
            "dag: de vergoeding voor één dag."
        ),
    )
    # Alleen bij Payout.PER_DAY: vanaf hoeveel uur op één kalenderdag die dag
    # meetelt.
    min_hours_per_day = models.DecimalField(
        "minstens uren per dag",
        max_digits=4,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Een dag telt mee vanaf dit aantal uren, bijvoorbeeld 4.",
    )
    max_amount = models.DecimalField(
        "hoogstens",
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Plafond voor deze regel. Leeg betekent geen plafond.",
    )
    hours_scope = models.CharField(
        "welke uren horen bij deze regel",
        max_length=8,
        choices=HoursScope.choices,
        default=HoursScope.ALL,
    )
    hours_special_day = models.ForeignKey(
        SpecialDay,
        on_delete=models.PROTECT,
        related_name="scoped_rules",
        null=True,
        blank=True,
        verbose_name="speciale dag",
    )
    condition_operator = models.CharField(
        "voorwaarden gelden",
        max_length=4,
        choices=Operator.choices,
        default=Operator.ALL,
    )
    repeat_per_threshold = models.BooleanField(
        "herhalen per drempel",
        default=False,
        help_text="Elke keer dat de drempel opnieuw gehaald wordt, keert de regel opnieuw uit.",
    )
    consumes_hours = models.BooleanField(
        "verbruikt de meegetelde uren",
        default=False,
        help_text="De uren die deze regel meetelt, tellen niet meer mee voor regels die lager staan.",
    )
    # Voor wie de regel geldt. De groepen komen uit de festival-app
    # (festival/access.py: crew_group): de opbouwploeg krijgt een
    # vrijwilligersvergoeding, de organisatie registreert alleen.
    audience = models.CharField(
        "geldt voor",
        max_length=12,
        blank=True,
        default="",
        choices=(("", "Iedereen"), ("opbouw", "Alleen de opbouwploeg"), ("organisatie", "Alleen de KOZ-organisatie")),
    )
    excluded_special_days = models.ManyToManyField(
        SpecialDay,
        related_name="excluding_rules",
        blank=True,
        verbose_name="uren op deze dagen niet meetellen",
    )
    rounding = models.CharField(
        "afronding van de uren",
        max_length=8,
        choices=Rounding.choices,
        default=Rounding.EXACT,
    )
    order = models.PositiveSmallIntegerField(
        "volgorde",
        default=0,
        help_text="Lager staat hoger in de rij en verbruikt dus als eerste.",
    )
    notify_on_award = models.BooleanField(
        "melding sturen bij behalen",
        default=False,
    )
    valid_from = models.DateField("geldig vanaf", null=True, blank=True)
    valid_through = models.DateField("geldig tot en met", null=True, blank=True)
    active = models.BooleanField("in gebruik", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("credit_type__sort_order", "order", "id")
        verbose_name = "tegoedregel"
        verbose_name_plural = "tegoedregels"

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        errors = {}
        if self.hours_scope == self.HoursScope.DAY and not self.hours_special_day_id:
            errors["hours_special_day"] = (
                "Kies de speciale dag waarvan de uren bij deze regel horen."
            )
        if self.hours_scope == self.HoursScope.ALL and self.hours_special_day_id:
            errors["hours_special_day"] = (
                "Deze regel telt alle uren; laat de speciale dag leeg."
            )
        if self.amount is not None and self.amount <= 0:
            errors["amount"] = "Een regel moet iets uitkeren."
        if (
            self.max_amount is not None
            and self.amount is not None
            and self.max_amount < self.amount
            and self.payout_kind == self.Payout.FIXED
        ):
            errors["max_amount"] = (
                "Het plafond ligt onder het vaste bedrag; dan keert de regel "
                "nooit het volle bedrag uit."
            )
        if (
            self.valid_from
            and self.valid_through
            and self.valid_through < self.valid_from
        ):
            errors["valid_through"] = "De einddatum mag niet vóór de begindatum liggen."
        if self.repeat_per_threshold and self.payout_kind != self.Payout.FIXED:
            errors["repeat_per_threshold"] = (
                "Herhalen per drempel hoort bij een vast bedrag. Een bedrag per "
                "uur of per dag schaalt al mee met de uren."
            )
        if self.payout_kind == self.Payout.PER_DAY:
            if self.min_hours_per_day is None:
                errors["min_hours_per_day"] = (
                    "Vul in vanaf hoeveel uren een dag meetelt."
                )
            elif not Decimal(0) < self.min_hours_per_day <= Decimal(24):
                errors["min_hours_per_day"] = (
                    "Kies een aantal uren groter dan nul en hoogstens 24."
                )
        elif self.min_hours_per_day is not None:
            errors["min_hours_per_day"] = (
                "Het aantal uren per dag hoort bij een uitkering per gewerkte dag."
            )
        if errors:
            raise ValidationError(errors)

    def applies_on(self, moment):
        """Geldt deze regel op dit moment?"""
        if not self.active:
            return False
        day = timezone.localtime(moment).date()
        if self.valid_from and day < self.valid_from:
            return False
        if self.valid_through and day > self.valid_through:
            return False
        return True

    @property
    def threshold_condition(self):
        """De voorwaarde waar ``repeat_per_threshold`` op telt.

        Bewust één: met twee drempels zou "hoe vaak is dit gehaald" geen
        eenduidig antwoord hebben. De validatie in het formulier bewaakt dat.
        """
        for condition in self.conditions.all():
            if condition.kind in (
                CreditCondition.Kind.MIN_HOURS_TOTAL,
                CreditCondition.Kind.MIN_HOURS_ON_DAY,
            ):
                return condition
        return None

    @property
    def payout_label(self):
        amount = self.credit_type.format_amount(self.amount)
        if self.payout_kind == self.Payout.PER_HOUR:
            return f"{amount} per uur"
        if self.payout_kind == self.Payout.PER_DAY:
            return (
                f"{amount} per gewerkte dag van minstens "
                f"{_hours_label(self.min_hours_per_day)}"
            )
        return amount


class CreditCondition(models.Model):
    """Een voorwaarde bij een tegoedregel.

    Voorwaarden kijken naar wat iemand écht gewerkt heeft, niet naar wat er na
    verbruik van een eerdere regel nog over is. Anders zou "minimaal vijftien
    uur gehaald" ineens onwaar worden zodra een dagvergoeding acht van die uren
    opsoupeerde.
    """

    class Kind(models.TextChoices):
        MIN_HOURS_TOTAL = "min_total", "Minimaal aantal uren in de urenperiode"
        MIN_HOURS_ON_DAY = "min_day", "Minimaal aantal uren op een speciale dag"
        CLOCK_IN_BEFORE = "in_before", "Ingeklokt vóór een moment"
        CLOCK_OUT_AFTER = "out_after", "Uitgeklokt ná een moment"

    DAY_KINDS = (Kind.MIN_HOURS_ON_DAY, Kind.CLOCK_IN_BEFORE, Kind.CLOCK_OUT_AFTER)
    HOUR_KINDS = (Kind.MIN_HOURS_TOTAL, Kind.MIN_HOURS_ON_DAY)
    MOMENT_KINDS = (Kind.CLOCK_IN_BEFORE, Kind.CLOCK_OUT_AFTER)

    rule = models.ForeignKey(
        CreditRule,
        on_delete=models.CASCADE,
        related_name="conditions",
    )
    kind = models.CharField("voorwaarde", max_length=12, choices=Kind.choices)
    special_day = models.ForeignKey(
        SpecialDay,
        on_delete=models.PROTECT,
        related_name="conditions",
        null=True,
        blank=True,
        verbose_name="speciale dag",
    )
    threshold_hours = models.DecimalField(
        "aantal uren",
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
    )
    moment = models.DateTimeField(
        "moment",
        null=True,
        blank=True,
        help_text="Een absoluut tijdstip binnen het venster van de speciale dag.",
    )

    class Meta:
        ordering = ("id",)
        verbose_name = "voorwaarde"
        verbose_name_plural = "voorwaarden"

    def __str__(self):
        return self.describe()

    def clean(self):
        super().clean()
        errors = {}
        if self.kind in self.DAY_KINDS and not self.special_day_id:
            errors["special_day"] = "Kies de speciale dag waar deze voorwaarde over gaat."
        if self.kind == self.Kind.MIN_HOURS_TOTAL and self.special_day_id:
            errors["special_day"] = "Deze voorwaarde gaat over de hele urenperiode."
        if self.kind in self.HOUR_KINDS:
            if self.threshold_hours is None:
                errors["threshold_hours"] = "Vul in vanaf hoeveel uren dit geldt."
            elif self.threshold_hours <= 0:
                errors["threshold_hours"] = "Het aantal uren moet groter dan nul zijn."
        elif self.threshold_hours is not None:
            errors["threshold_hours"] = "Deze voorwaarde gaat niet over een aantal uren."
        if self.kind in self.MOMENT_KINDS:
            if self.moment is None:
                errors["moment"] = "Vul het tijdstip in."
            elif self.special_day_id and not self.special_day.contains(self.moment):
                # Een moment buiten het venster is óf altijd waar óf nooit, en
                # in beide gevallen is het niet wat de beheerder bedoelde. Bij
                # een reeks telt de kloktijd; die moet in een van de keren vallen.
                errors["moment"] = (
                    "Het tijdstip moet binnen het venster van de speciale dag liggen "
                    f"({self.special_day.window_label})."
                )
        elif self.moment is not None:
            errors["moment"] = "Deze voorwaarde gaat niet over een tijdstip."
        if errors:
            raise ValidationError(errors)

    def describe(self):
        if self.kind == self.Kind.MIN_HOURS_TOTAL:
            return f"minimaal {_hours_label(self.threshold_hours)} in de urenperiode"
        day = self.special_day.name if self.special_day_id else "een speciale dag"
        if self.kind == self.Kind.MIN_HOURS_ON_DAY:
            if self.special_day_id and self.special_day.is_series:
                return f"minimaal {_hours_label(self.threshold_hours)} per keer op {day}"
            return f"minimaal {_hours_label(self.threshold_hours)} op {day}"
        moment = timezone.localtime(self.moment) if self.moment else None
        stamp = f"{moment:%d-%m %H:%M}" if moment else "het gekozen tijdstip"
        if moment and self.special_day_id and self.special_day.is_series:
            # Bij een reeks geldt de kloktijd voor elke keer.
            stamp = f"{moment:%H:%M}"
        if self.kind == self.Kind.CLOCK_IN_BEFORE:
            return f"ingeklokt vóór {stamp} op {day}"
        return f"uitgeklokt ná {stamp} op {day}"


def _hours_label(hours):
    if hours is None:
        return "onbekend aantal uur"
    text = f"{Decimal(hours).normalize():f}".replace(".", ",")
    return f"{text} uur"


class CreditEntry(models.Model):
    """Het grootboek: alles wat níét uit de regels volgt.

    Bevriezen, corrigeren en uitkeren zijn alle drie hetzelfde: een ondertekend
    bedrag op een moment, met een reden en een auteur. Drie tabellen zouden drie
    keer dezelfde optelling en drie keer dezelfde bewaarregels vragen.

    Regels worden niet gewijzigd. Een fout wordt rechtgezet met een tegenboeking,
    zodat de geschiedenis leesbaar blijft in plaats van te verdwijnen.
    """

    class Kind(models.TextChoices):
        FROZEN = "frozen", "Bevroren bij het op nul zetten van de uren"
        ADJUSTMENT = "adjustment", "Handmatige correctie"
        PAYOUT = "payout", "Uitgekeerd"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="credit_entries",
    )
    credit_type = models.ForeignKey(
        CreditType,
        on_delete=models.PROTECT,
        related_name="entries",
    )
    kind = models.CharField(max_length=12, choices=Kind.choices)
    # Ondertekend: uitkeren is negatief, een correctie mag beide kanten op.
    amount = models.DecimalField(max_digits=12, decimal_places=4)
    hours_cycle = models.PositiveIntegerField()
    reason = models.TextField("reden", blank=True)
    batch_line = models.ForeignKey(
        "CreditPayoutBatchLine",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="entries",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    operation_id = models.UUIDField(null=True, blank=True, unique=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [
            models.Index(
                fields=("user", "credit_type"),
                name="credit_entry_user_type_idx",
            ),
        ]
        verbose_name = "grootboekregel"
        verbose_name_plural = "grootboekregels"

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount} ({self.credit_type_id})"

    def save(self, *args, **kwargs):
        if self.pk and CreditEntry.objects.filter(pk=self.pk).exists():
            raise ValidationError(
                "Grootboekregels worden niet gewijzigd. Boek een correctie."
            )
        return super().save(*args, **kwargs)

    @property
    def amount_label(self):
        prefix = "+" if self.amount > 0 else ""
        return f"{prefix}{self.credit_type.format_amount(self.amount)}"


class PayoutAccount(models.Model):
    """De rekening waarop iemand een tegoed in geld uitbetaald wil krijgen.

    Een eigen model en geen velden op ``User``: een rekeningnummer heeft eigen
    rechten, een eigen bewaartermijn en een eigen plek in het auditlog, en
    verdwijnt bij het verwijderen van een account terwijl de historische uren
    geanonimiseerd blijven staan.

    De naam bij het nummer wordt zelf opgegeven en door een beheerder
    gecontroleerd. Offline is die combinatie niet te verifiëren; zie
    ``uren.payouts`` voor het signaal dat een beheerder erop wijst.
    """

    class Check(models.TextChoices):
        # Het uitgangspunt. Of een naam bij een rekeningnummer hoort is
        # buiten een bank om niet vast te stellen; die verantwoordelijkheid
        # ligt bij degene die het opgeeft, niet bij een beheerder die het
        # onmogelijk kan nakijken.
        SELF_DECLARED = "self_declared", "Door de vrijwilliger opgegeven"
        # Hier is wél iets te beoordelen: niet of het nummer klopt, maar of we
        # geld naar een ander dan de vrijwilliger willen overmaken.
        MISMATCH = "mismatch", "Naam wijkt af — beoordelen"
        VERIFIED = "verified", "Akkoord door beheer"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="payout_account",
    )
    # 70 tekens is de grens die een SEPA-opdracht aan een naam stelt.
    holder_name = models.CharField("tenaamstelling", max_length=70)
    iban = models.CharField("rekeningnummer", max_length=34)
    bic = models.CharField("BIC", max_length=11, blank=True)
    in_sepa = models.BooleanField(default=True, editable=False)
    check_status = models.CharField(
        max_length=16,
        choices=Check.choices,
        default=Check.SELF_DECLARED,
    )
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    checked_at = models.DateTimeField(null=True, blank=True)
    # Ingevuld door een beheerder in plaats van door de vrijwilliger zelf. Dat
    # gebeurt voor wie niet kan inloggen, en het hoort zichtbaar te blijven:
    # niemand heeft deze gegevens dan zelf bevestigd.
    filled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "uitbetaalgegevens"
        verbose_name_plural = "uitbetaalgegevens"

    def __str__(self):
        return f"{self.holder_name} ({self.iban_formatted})"

    def clean(self):
        super().clean()
        try:
            self.iban = iban_tools.validate(self.iban)
        except iban_tools.IBANError as error:
            raise ValidationError({"iban": str(error)}) from error
        if not self.holder_name.strip():
            raise ValidationError({"holder_name": "Vul de tenaamstelling in."})

    def save(self, *args, **kwargs):
        self.iban = iban_tools.normalise(self.iban)
        self.in_sepa = iban_tools.in_sepa(self.iban)
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"in_sepa"}
        return super().save(*args, **kwargs)

    @property
    def iban_formatted(self):
        return iban_tools.formatted(self.iban)

    @property
    def status_label(self):
        if self.check_status == self.Check.VERIFIED:
            if self.filled_by_id:
                return "ingevuld door beheer"
            return "akkoord door beheer"
        if self.check_status == self.Check.MISMATCH and self.filled_by_id:
            if self.checked_by_id:
                return "geblokkeerd door beheer"
            return "wacht op een tweede beheerder"
        if self.check_status == self.Check.MISMATCH:
            return "naam wijkt af — beoordelen"
        return "door de vrijwilliger opgegeven"

    @property
    def payable(self):
        """Mag hier een SEPA-opdracht naartoe?

        Zelf opgegeven is genoeg. Alleen een tenaamstelling die afwijkt van de
        accountnaam wacht op een beheerder, en dan gaat het niet over de vraag
        of het nummer klopt maar of we geld naar een ander willen overmaken.
        """
        return self.in_sepa and self.check_status in (
            self.Check.SELF_DECLARED,
            self.Check.VERIFIED,
        )

    @property
    def blocking_reason(self):
        """Waarom deze rekening niet in een batch mag — leeg als hij wel mag."""
        if not self.in_sepa:
            return "rekening buiten de SEPA-zone; handmatig overmaken"
        if self.check_status == self.Check.MISMATCH and self.filled_by_id:
            if self.checked_by_id:
                return "door een beheerder ingevuld en daarna geblokkeerd"
            return "door een beheerder ingevuld; wacht op akkoord van een andere beheerder"
        if self.check_status == self.Check.MISMATCH:
            return "tenaamstelling wijkt af van de accountnaam en is nog niet beoordeeld"
        return ""

    @property
    def fingerprint(self):
        import hashlib
        import json
        return hashlib.sha256(json.dumps(
            [self.pk, self.holder_name, self.iban, self.updated_at.isoformat()],
            separators=(",", ":"),
        ).encode()).hexdigest()


class FinancialPolicyVersion(models.Model):
    """Immutable calculation terms, independent of editable administration."""

    digest = models.CharField(max_length=64, unique=True)
    terms = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Een historische waardering is onveranderbaar.")
        return super().save(*args, **kwargs)


class FinancialPolicyCreditType(models.Model):
    policy = models.ForeignKey(FinancialPolicyVersion, on_delete=models.CASCADE)
    credit_type = models.ForeignKey(CreditType, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("policy", "credit_type"), name="unique_policy_credit_type")]


class FinancialPeriod(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    hours_cycle = models.PositiveIntegerField()
    policy = models.ForeignKey(FinancialPolicyVersion, null=True, on_delete=models.PROTECT)
    earned = models.JSONField(default=dict)
    retained_inputs = models.JSONField(default=dict)
    credits_excluded = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=("user", "hours_cycle"), name="unique_financial_period",
        )]


class CreditPayoutBatch(models.Model):
    """Eén uitbetaalronde: het bestand dat naar de bank gaat.

    Er is bewust geen conceptstatus. Het overzicht vóór het aanmaken ís het
    concept; zodra een ronde bestaat, zijn de bedragen van het saldo af. Een
    half afgemaakte ronde die wél in de app staat maar niet bij de bank is
    precies hoe er twee keer betaald wordt.
    """

    class Status(models.TextChoices):
        FINAL = "final", "Definitief"
        REVERSED = "reversed", "Teruggedraaid"
        SETTLED = "settled", "Door de bank uitgevoerd"

    reference = models.CharField("kenmerk", max_length=35, unique=True)
    # Het bankbestand eist een unieke MsgId van hoogstens 35 tekens.
    message_id = models.CharField(max_length=35, unique=True)
    execution_date = models.DateField("uitvoerdatum")
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.FINAL,
    )
    # Momentopname van de rekening van de vereniging: een latere wijziging mag
    # niet met terugwerkende kracht veranderen wat er is aangeboden.
    debtor_name = models.CharField(max_length=70)
    debtor_iban = models.CharField(max_length=34)
    debtor_bic = models.CharField(max_length=11, blank=True)
    sepa_format = models.CharField(max_length=20)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    reversal_reason = models.TextField(blank=True)
    # Een ronde waarvan het bankbestand al is opgehaald kan bij de bank liggen.
    # Terugdraaien vraagt dan een expliciete bevestiging dat de bank het bestand
    # heeft geweigerd; anders staat hetzelfde geld twee keer uit.
    file_downloaded_at = models.DateTimeField(null=True, blank=True)
    reversal_bank_rejected = models.BooleanField(default=False)
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "uitbetaalronde"
        verbose_name_plural = "uitbetaalrondes"

    def __str__(self):
        return self.reference

    @property
    def reversed(self):
        return self.status == self.Status.REVERSED

    @property
    def total(self):
        return sum(
            (line.amount for line in self.lines.all()), start=Decimal("0.00")
        )

    @property
    def total_label(self):
        return f"€ {self.total:.2f}".replace(".", ",")


class CreditPayoutBatchLine(models.Model):
    """Eén overboeking binnen een ronde.

    Naam, rekeningnummer en bedrag staan hier als kopie. Verandert iemand later
    zijn rekening, dan blijft zichtbaar wat er destijds is aangeboden.
    """

    batch = models.ForeignKey(
        CreditPayoutBatch,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="payout_lines",
    )
    credit_type = models.ForeignKey(
        CreditType,
        on_delete=models.PROTECT,
        related_name="payout_lines",
    )
    holder_name = models.CharField(max_length=70)
    iban = models.CharField(max_length=34)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    end_to_end_id = models.CharField(max_length=35, unique=True)
    remittance_info = models.CharField(max_length=140)

    class Meta:
        ordering = ("id",)
        verbose_name = "uitbetaalregel"
        verbose_name_plural = "uitbetaalregels"

    def __str__(self):
        return f"{self.holder_name} {self.amount}"

    @property
    def amount_label(self):
        return f"€ {self.amount:.2f}".replace(".", ",")

    @property
    def iban_formatted(self):
        return iban_tools.formatted(self.iban)


class CreditAwardNotice(models.Model):
    """Bewijs dat er al een melding is gestuurd voor deze regel.

    Zonder deze rij zou elke goedkeuring dezelfde mijlpaal opnieuw melden. De
    urenperiode staat erbij: gaat de teller op nul, dan is het volgende keer
    weer nieuws.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="credit_award_notices",
    )
    rule = models.ForeignKey(
        CreditRule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="award_notices",
    )
    # Immutable logical identity from the policy snapshot. The optional live
    # relation may disappear, but deduplication must survive rule deletion.
    rule_identity = models.PositiveBigIntegerField()
    hours_cycle = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "rule_identity", "hours_cycle"),
                name="unique_credit_award_notice",
            )
        ]


# "{periode}" leverde "periode 1" op: voor een ontvanger betekenisloos. Naam van
# het platform plus het jaar van de uitvoerdatum zegt wél waar het geld vandaan
# komt, bijvoorbeeld "Vrijwilligersvergoeding KOZ Crew 2026".
REMITTANCE_DEFAULT = "Vrijwilligersvergoeding {platform} {jaar}"
REMITTANCE_LEGACY_DEFAULT = "Vrijwilligersvergoeding {periode} - {naam}"


POSTER_DEFAULTS = {
    "poster_title": "Eerste keer\ncrew?",
    "poster_lead": "Zet de app in twee minuten op je telefoon. Daarna klok je met één scan in en uit.",
    "poster_steps": (
        "Scan deze code met je camera\n"
        "Maak je account en kies Zet op beginscherm\n"
        "Koppel je telefoon met je vingerafdruk of gezicht"
    ),
    "poster_foot_title": "Lukt het niet?",
    "poster_foot_text": "Loop even binnen bij de crewbalie. Zonder smartphone krijg je daar een pasje.",
}


class PlatformSettings(models.Model):
    class PasskeyPolicy(models.TextChoices):
        REQUIRED = "required", "Verplicht voor iedereen"
        FLEXIBLE = "flexible", "Uitzonderingen voor vrijwilligers toestaan"
        DISABLED = "disabled", "Noodstand: passkeyvereiste uit"
        # Voor KOZ (november 2026): inloggen met een wachtwoord is genoeg,
        # een passkey is een extra die iedereen zelf mag kiezen. Anders dan
        # de noodstand is dit een gewone, blijvende stand zonder waarschuwing.
        OPTIONAL = "optional", "Optioneel: niemand hoeft een passkey"

    name = models.CharField(max_length=80, default="FeestBouwers")
    slogan = models.CharField(
        max_length=160,
        default="We gaan een feestje bouwen!",
    )
    # Hoofdschakelaar voor de hele pauzefunctie. Staat die uit, dan is er geen
    # pauzeveld bij het invoeren van uren en wordt er nooit iets afgetrokken.
    breaks_enabled = models.BooleanField(
        "pauzes gebruiken",
        default=False,
    )
    # Automatische pauzeaftrek. Standaard 0 = uit, zodat bestaande totalen niet
    # verschuiven zolang een organisatie hier niets voor kiest.
    auto_break_after_hours = models.PositiveSmallIntegerField(
        "pauze aftrekken vanaf",
        default=0,
        blank=True,
        help_text="Vanaf hoeveel aaneengesloten uren wordt automatisch pauze afgetrokken? 0 schakelt dit uit.",
    )
    auto_break_minutes = models.PositiveSmallIntegerField(
        "af te trekken pauze in minuten",
        default=0,
        blank=True,
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    updated_at = models.DateTimeField(auto_now=True)
    passkey_policy = models.CharField(
        "passkeybeleid",
        max_length=16,
        choices=PasskeyPolicy.choices,
        default=PasskeyPolicy.REQUIRED,
    )
    passkey_policy_reason = models.TextField(
        "reden voor aangepast passkeybeleid",
        blank=True,
    )
    passkey_policy_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    passkey_policy_updated_at = models.DateTimeField(null=True, blank=True)
    # Het adres (PASSKEY_RP_ID) waarvoor de gekoppelde passkeys gelden. Verandert
    # het adres, dan werken ze niet meer en trekt koz_passkeybeleid ze in.
    passkey_rp_id = models.CharField(max_length=253, blank=True)
    # Wanneer dat adres voor het laatst veranderde. Passkeys van daarvoor
    # tellen niet als "eerder gekoppeld": wie er een had, koppelt gewoon
    # opnieuw, zonder herstel via een beheerder.
    passkey_rp_changed_at = models.DateTimeField(null=True, blank=True)
    # De rekening waarvandaan wordt betaald. Staat in beheer en niet in de
    # omgevingsvariabelen: een penningmeester hoort hier zelf bij te kunnen.
    payout_debtor_name = models.CharField(
        "naam op de rekening van de vereniging",
        max_length=70,
        blank=True,
    )
    payout_debtor_iban = models.CharField(
        "rekeningnummer van de vereniging",
        max_length=34,
        blank=True,
    )
    payout_debtor_bic = models.CharField("BIC", max_length=11, blank=True)
    payout_remittance_template = models.CharField(
        "omschrijving op het afschrift",
        max_length=140,
        # 140 tekens is de grens van een SEPA-omschrijving (Ustrd).
        default=REMITTANCE_DEFAULT,
    )
    payout_account_required = models.BooleanField(
        "rekeningnummer verplicht voor vrijwilligers",
        default=False,
        help_text=(
            "Klokken en uren indienen blijven altijd werken; de tegoedenpagina "
            "en de downloads wachten tot het is ingevuld."
        ),
    )
    sepa_format = models.CharField(
        "formaat van het bankbestand",
        max_length=20,
        choices=(
            ("pain.001.001.03", "pain.001.001.03 (overal geaccepteerd)"),
            ("pain.001.001.09", "pain.001.001.09 (nieuwere versie)"),
        ),
        default="pain.001.001.03",
    )

    # De tekst op de poster bij de ingang (Crew → Poster). Een regeleinde in
    # de kop blijft staan; de stappen staan elk op een eigen regel.
    poster_title = models.CharField(
        "kop", max_length=60, default=POSTER_DEFAULTS["poster_title"],
        db_default=POSTER_DEFAULTS["poster_title"],
    )
    poster_lead = models.CharField(
        "intro", max_length=200, blank=True, default=POSTER_DEFAULTS["poster_lead"],
        db_default=POSTER_DEFAULTS["poster_lead"],
    )
    poster_steps = models.TextField(
        "stappen", max_length=400, default=POSTER_DEFAULTS["poster_steps"],
        db_default=POSTER_DEFAULTS["poster_steps"],
    )
    poster_foot_title = models.CharField(
        "onderaan, vet", max_length=60, blank=True, default=POSTER_DEFAULTS["poster_foot_title"],
        db_default=POSTER_DEFAULTS["poster_foot_title"],
    )
    poster_foot_text = models.CharField(
        "onderaan", max_length=200, blank=True, default=POSTER_DEFAULTS["poster_foot_text"],
        db_default=POSTER_DEFAULTS["poster_foot_text"],
    )

    # Own logo and app icon (uren/branding.py). PNG bytes, normalised on upload.
    logo = models.BinaryField("logo", blank=True, default=bytes, db_default=b"", editable=False)
    app_icon = models.BinaryField(
        "app-pictogram", blank=True, default=bytes, db_default=b"", editable=False
    )
    icon_background = models.CharField(
        "achtergrond van het pictogram",
        max_length=7,
        default="#F5F0DC",
        db_default="#F5F0DC",
        validators=[
            RegexValidator(r"^#[0-9A-Fa-f]{6}$", "Gebruik een kleurcode zoals #F5F0DC.")
        ],
    )
    branding_updated_at = models.DateTimeField(null=True, blank=True, editable=False)
    practice_started_at = models.DateTimeField(null=True, blank=True)
    practice_started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # Bewezen uren -- in én uit bij een klokpunt, zonder aandachtspunt --
    # keuren bij het afsluiten vanzelf goed (services.proven_approval_blockers).
    # Uit betekent: ook die gaan naar beoordeling.
    auto_approve_proven = models.BooleanField(
        "bewezen uren automatisch goedkeuren",
        default=True,
        db_default=True,
        help_text=(
            "In én uit via kiosk-QR, pasje of NFC, zonder aandachtspunt. "
            "Zelf ingevoerde, aangepaste en automatisch gestopte uren worden "
            "altijd beoordeeld."
        ),
    )
    # Eén-tik-klokken (de grote knop, zonder klokpunt) keurt vanzelf goed,
    # behalve bij een uitzondering (services.manual_clock_approval). Uit
    # betekent: handmatig geklokte uren gaan allemaal naar beoordeling.
    auto_approve_manual_clock = models.BooleanField(
        "handmatig geklokte uren automatisch goedkeuren",
        default=False,
        db_default=False,
        help_text=(
            "Met de grote klokknop in- en uitgeklokt. Uitzonderingen blijven "
            "staan voor beoordeling: veel meer uren dan de rest van de crew, "
            "een te lange dienst, of eerder afgewezen uren."
        ),
    )
    # Het seizoen is de urenperiode zoals vrijwilligers die kennen: de
    # opbouw van drie à vier maanden. Leeg = "Seizoen <jaartal van de start>".
    season_name = models.CharField(
        "naam van het seizoen",
        max_length=80,
        blank=True,
        default="",
        db_default="",
    )
    season_ends_on = models.DateField(
        "seizoen loopt tot",
        null=True,
        blank=True,
        help_text="Alleen ter informatie, bijvoorbeeld als standaard einddatum van uitnodigingslinks.",
    )

    @property
    def payout_ready(self):
        return bool(self.payout_debtor_name and self.payout_debtor_iban)

    @property
    def has_logo(self):
        # Without loading the deferred bytes: the upload stamps the version.
        return self.branding_updated_at is not None and type(self).objects.filter(
            pk=self.pk
        ).exclude(logo=b"").exists()

    @property
    def branding_version(self):
        stamp = self.branding_updated_at
        return int(stamp.timestamp()) if stamp else 0

    @property
    def practice_active(self):
        return self.practice_started_at is not None

    @property
    def poster_step_list(self):
        return [line.strip() for line in self.poster_steps.splitlines() if line.strip()]

    @property
    def poster_is_default(self):
        return all(getattr(self, name) == value for name, value in POSTER_DEFAULTS.items())

    @classmethod
    def current(cls):
        # The logo and icon bytes are only read by the image views; every page
        # calls this, often more than once, so they stay in the database.
        return cls.objects.defer("logo", "app_icon").filter(pk=1).first() or cls(
            pk=1,
            name=settings.PASSKEY_RP_NAME,
        )

    def automatic_break_for(self, gross_minutes):
        """Hoeveel pauze wordt er automatisch afgetrokken bij deze brutoduur?

        Nooit zoveel dat er een negatieve of nul-duur overblijft: een dienst
        die precies de grens raakt houdt altijd tijd over.
        """
        if not self.breaks_enabled:
            return 0
        if not self.auto_break_after_hours or not self.auto_break_minutes:
            return 0
        if gross_minutes < self.auto_break_after_hours * 60:
            return 0
        return min(self.auto_break_minutes, max(0, gross_minutes - 1))


class RequestRateLimit(models.Model):
    """Small, shared fixed-window counter for security-sensitive endpoints."""

    scope = models.CharField(max_length=48)
    identity_hash = models.CharField(max_length=64)
    window = models.PositiveBigIntegerField()
    count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("scope", "identity_hash", "window"),
                name="unique_request_rate_limit_window",
            )
        ]
        indexes = [
            models.Index(
                fields=("scope", "window"),
                name="rate_limit_scope_window_idx",
            )
        ]


class WorkerHeartbeat(models.Model):
    """Last successful maintenance cycle, used by health checks and monitoring."""

    name = models.CharField(max_length=40, primary_key=True)
    last_seen_at = models.DateTimeField()
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_retention_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)
    # Periodieke controle van de auditketen tegen het externe ankerpunt.
    last_audit_check_at = models.DateTimeField(null=True, blank=True)
    audit_error = models.CharField(max_length=500, blank=True)


class PasswordResetGrant(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="password_reset_grants",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    @property
    def usable(self):
        return (
            self.used_at is None and self.expires_at > timezone.now()
            and User.objects.filter(pk=self.created_by_id, is_admin=True,
                status=User.Status.ACTIVE, is_active=True).exists()
            and User.objects.filter(pk=self.user_id, status=User.Status.ACTIVE,
                is_active=True, badge_only=False).exists()
        )


class Invitation(models.Model):
    token_hash = models.CharField(max_length=64, unique=True)
    label = models.CharField(max_length=120, blank=True)
    email = models.EmailField(null=True, blank=True)
    roles = models.JSONField(default=list)
    multi_use = models.BooleanField(default=False)
    use_count = models.PositiveIntegerField(default=0)
    # Hoeveel accounts deze link hoogstens mag aanmaken. Een algemene link maakt
    # accounts die meteen ACTIEF zijn -- er komt geen beheerder meer aan te pas.
    # Zonder bovengrens is dat een sterkere vorm van de openbare registratie die
    # elders juist bewust uitstaat: één gelekte link levert onbeperkt werkende
    # accounts op. ``None`` betekent onbeperkt en bestaat alleen nog voor links
    # die van vóór deze grens dateren.
    max_uses = models.PositiveIntegerField(null=True, blank=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def usable(self):
        return (
            self.used_at is None
            and self.revoked_at is None
            and self.expires_at > timezone.now()
            and (self.max_uses is None or self.use_count < self.max_uses)
            and User.objects.filter(pk=self.created_by_id, is_admin=True,
                status=User.Status.ACTIVE, is_active=True).exists()
        )

    @property
    def remaining_uses(self):
        """Hoeveel accounts deze link nog kan aanmaken; ``None`` is onbeperkt."""
        if self.max_uses is None:
            return None
        return max(0, self.max_uses - self.use_count)

    @property
    def role_labels(self):
        labels = {
            "volunteer": "eigen uren",
            "controller": "aanwezigheid controleren",
            "admin": "beheren",
            "organisatie": "taken en besluiten",
            "opbouw": "checklists",
            "bands": "bands",
        }
        return [labels.get(role, role) for role in self.roles]

    @property
    def roles_sentence(self):
        """De rollen als zin: "je eigen uren bijhouden en aanwezigheid controleren".

        "Na activatie kun je: eigen uren." las als een losse opsomming (UI-FB-34).
        """
        phrases = {
            "volunteer": "je eigen uren bijhouden",
            "controller": "aanwezigheid controleren",
            "admin": "het platform beheren",
        }
        parts = [phrases.get(role, role) for role in self.roles]
        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0]
        return ", ".join(parts[:-1]) + " en " + parts[-1]


class ClockMode(models.TextChoices):
    TOGGLE = "toggle", "In- en uitklokken"
    CLOCK_IN = "clock_in", "Alleen inklokken"
    CLOCK_OUT = "clock_out", "Alleen uitklokken"


class NFCTag(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="nfc_tags")
    clock_mode = models.CharField(max_length=16, choices=ClockMode.choices, default=ClockMode.TOGGLE)
    uid = models.CharField(max_length=32, unique=True, null=True, blank=True)
    encrypted_key = models.BinaryField(blank=True, default=bytes)
    last_counter = models.PositiveBigIntegerField(default=0)
    # Wanneer de server de vorige tap van deze sticker accepteerde. Een SUN-URL
    # is niet aan een tijdstip gebonden; hoe lang de sticker stil lag is de
    # enige maat voor hoe oud een geopende URL hooguit kan zijn (FB-004).
    last_tap_at = models.DateTimeField(null=True, blank=True)
    key_version = models.PositiveSmallIntegerField(default=1)
    key_generation = models.PositiveBigIntegerField(default=1)
    active = models.BooleanField(default=True)
    configured_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class Kiosk(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="kiosks")
    clock_mode = models.CharField(max_length=16, choices=ClockMode.choices, default=ClockMode.TOGGLE)
    # Hetzelfde apparaat kan beide publieken bedienen: een QR voor wie een
    # telefoon heeft, een leesveld voor wie een pasje heeft.
    reads_badges = models.BooleanField(
        "leest pasjes",
        default=False,
        help_text="Vraagt Chrome op Android; andere browsers kunnen geen NFC lezen.",
    )
    enrollment_token_hash = models.CharField(max_length=64, blank=True)
    enrollment_expires_at = models.DateTimeField(null=True, blank=True)
    credential_hash = models.CharField(max_length=64, blank=True)
    enrolled_at = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.name


class VolunteerBadge(models.Model):
    """Een pasje waarmee een vrijwilliger op locatie klokt.

    Dezelfde chip als de stickers aan de muur — NTAG 424 DNA met SUN/SDM — maar
    met een omgekeerde betekenis: de sticker bewijst een plek, dit pasje bewijst
    een persoon. Daarmee is het een toonbewijs: wie het in handen heeft, klokt
    als die persoon. De presentieronde is het tegenwicht, niet het pasje zelf.

    Bedoeld voor vrijwilligers zonder smartphone, die anders geen enkele
    klokroute hebben.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="badges",
        verbose_name="vrijwilliger",
    )
    label = models.CharField(
        "opdruk",
        max_length=40,
        help_text="Wat er op de kaart staat, bijvoorbeeld ‘Pasje 042’.",
    )
    uid = models.CharField(max_length=32, unique=True, null=True, blank=True)
    encrypted_key = models.BinaryField(blank=True, default=bytes)
    last_counter = models.PositiveBigIntegerField(default=0)
    key_version = models.PositiveSmallIntegerField(default=1)
    key_generation = models.PositiveBigIntegerField(default=1)
    active = models.BooleanField("in gebruik", default=True)
    configured_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField("reden van intrekken", max_length=200, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("label", "id")
        verbose_name = "pasje"
        verbose_name_plural = "pasjes"
        constraints = [
            # Eén geldig pasje per persoon. Een tweede kaart die ook nog werkt
            # is een reservesleutel waar niemand van weet; een vervanger hoort
            # de oude in te trekken.
            models.UniqueConstraint(
                fields=("user",),
                condition=Q(revoked_at__isnull=True, deleted_at__isnull=True),
                name="one_active_badge_per_volunteer",
            ),
            # De opdruk is waar een mens het pasje aan herkent; twee kaarten met
            # hetzelfde nummer maken teruggeven en intrekken een gok.
            models.UniqueConstraint(
                fields=("label",),
                condition=Q(deleted_at__isnull=True),
                name="unique_badge_label",
            ),
        ]

    def __str__(self):
        return self.label

    @property
    def usable(self):
        return bool(
            self.active
            and not self.revoked_at
            and not self.deleted_at
            and self.uid
            and self.encrypted_key
        )

    @property
    def status_label(self):
        if self.deleted_at:
            return "Verwijderd"
        if self.revoked_at:
            return "Ingetrokken"
        if not self.active:
            return "Uitgeschakeld"
        if not self.configured_at:
            return "Nog niet beschreven"
        return "In gebruik"


class AttendanceProof(models.Model):
    class Source(models.TextChoices):
        NFC = "nfc", "NFC"
        QR = "qr", "QR-kiosk"
        BADGE = "badge", "Pasje"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=8, choices=Source.choices)
    session_key_hash = models.CharField(max_length=64)
    location = models.ForeignKey(Location, on_delete=models.PROTECT)
    clock_mode = models.CharField(max_length=16, choices=ClockMode.choices)
    tag = models.ForeignKey(NFCTag, null=True, blank=True, on_delete=models.PROTECT)
    kiosk = models.ForeignKey(Kiosk, null=True, blank=True, on_delete=models.PROTECT)
    badge = models.ForeignKey(
        VolunteerBadge, null=True, blank=True, on_delete=models.PROTECT
    )
    counter = models.PositiveBigIntegerField(null=True, blank=True)
    # Alleen bij NFC: hoe lang de sticker stillag vóór deze tap, en hoeveel
    # tellerstanden er tussen de vorige geaccepteerde tap en deze zitten. Een
    # sprong groter dan één betekent dat iemand de sticker uitlas zonder de URL
    # (meteen) te openen.
    idle_seconds = models.PositiveBigIntegerField(null=True, blank=True)
    counter_gap = models.PositiveBigIntegerField(null=True, blank=True)
    key_generation = models.PositiveBigIntegerField(default=1)
    window = models.PositiveBigIntegerField(null=True, blank=True)
    nonce = models.CharField(max_length=64, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("kiosk", "user", "window"),
                condition=Q(source="qr"),
                name="unique_qr_window_per_user",
            ),
            models.UniqueConstraint(
                fields=("tag", "key_generation", "counter"),
                condition=Q(source="nfc"),
                name="unique_nfc_counter",
            ),
            # Zelfde bescherming als bij een sticker: één tellerstand van een
            # pasje kan maar één keer een bewijs opleveren.
            models.UniqueConstraint(
                fields=("badge", "key_generation", "counter"),
                condition=Q(source="badge"),
                name="unique_badge_counter",
            ),
        ]

    @property
    def usable(self):
        return self.consumed_at is None and self.expires_at > timezone.now()


class TimeEntry(models.Model):
    class Source(models.TextChoices):
        NFC = "nfc", "NFC"
        QR = "qr", "QR-kiosk"
        BADGE = "badge", "Pasje"
        MANUAL = "manual", "Handmatig"

    class Status(models.TextChoices):
        OPEN = "open", "Actief"
        PENDING = "pending", "Te beoordelen"
        APPROVED = "approved", "Goedgekeurd"
        REJECTED = "rejected", "Afgewezen"

    class Assurance(models.TextChoices):
        PASSKEY = "passkey", "Met passkey bevestigd"
        SESSION = "session", "Zonder passkey bevestigd"
        BADGE = "badge", "Met pasje bevestigd"

    volunteer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="time_entries")
    hours_cycle = models.PositiveIntegerField(default=1, editable=False, db_index=True)
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=12, choices=Source.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    start_location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    end_location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    start_proof = models.OneToOneField(AttendanceProof, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    end_proof = models.OneToOneField(AttendanceProof, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    note = models.TextField(blank=True)
    rejection_reason = models.TextField(blank=True)
    risks = models.JSONField(default=list, blank=True)
    auto_closed = models.BooleanField(default=False)
    # Registered while practice mode was on. Never counts for credits, payouts
    # or exports, and is deleted when the practice ends (see uren/practice.py).
    practice = models.BooleanField("oefening", default=False, db_default=False, editable=False)
    # Afgeronde duur in hele minuten, bijgehouden bij het opslaan. Zonder deze
    # kolom moet elke urensom alle rijen naar Python halen; met de kolom kan
    # PostgreSQL optellen. De waarde is exact dezelfde afronding per registratie
    # als de oude berekening, zodat totalen en exports niet verschuiven.
    stored_duration_minutes = models.PositiveIntegerField(
        default=0,
        editable=False,
    )
    # Pauze die niet meetelt. 0 betekent geen pauze; de automatische aftrek uit
    # PlatformSettings wordt bij het afsluiten als concrete waarde ingevuld,
    # zodat achteraf zichtbaar blijft wat er precies is afgetrokken.
    break_minutes = models.PositiveIntegerField(
        "pauze in minuten",
        default=0,
    )
    assurance = models.CharField(
        "bevestigingsniveau",
        max_length=12,
        choices=Assurance.choices,
        default=Assurance.PASSKEY,
    )
    submitted_by_passkey = models.ForeignKey(Passkey, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-started_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("volunteer",),
                condition=Q(ended_at__isnull=True),
                name="one_open_entry_per_volunteer",
            ),
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True) | Q(ended_at__gt=models.F("started_at")),
                name="entry_end_after_start",
            ),
        ]

    @staticmethod
    def minutes_between(started_at, ended_at):
        # Via UTC: een duur over een zomer-/wintertijdovergang is de werkelijk
        # verstreken tijd, niet het verschil op de wandklok (W-FB-01).
        return elapsed_minutes(started_at, ended_at)

    @property
    def gross_duration_minutes(self):
        """Duur van begin tot eind, zonder pauze eraf."""
        if self.ended_at is None:
            return self.minutes_between(self.started_at, timezone.now())
        return self.minutes_between(self.started_at, self.ended_at)

    @property
    def duration_minutes(self):
        """Duur die meetelt: bruto min de vastgelegde pauze."""
        return max(0, self.gross_duration_minutes - (self.break_minutes or 0))

    @property
    def duration_label(self):
        """Leesbare duur, dezelfde notatie als de urentotalen.

        Ruwe minuten ("420 min") zijn slecht te schatten en botsten met de
        samenvatting bovenaan hetzelfde scherm, die al "7 u" toonde.
        """
        hours, minutes = divmod(self.duration_minutes, 60)
        if not hours:
            return f"{minutes} min"
        if not minutes:
            return f"{hours} u"
        return f"{hours} u {minutes:02d} min"

    @property
    def status_label(self):
        return {
            self.Status.OPEN: "Lopend",
            self.Status.PENDING: "In beoordeling",
            self.Status.APPROVED: "Goedgekeurd",
            self.Status.REJECTED: "Afgewezen",
        }.get(self.status, self.get_status_display())

    @property
    def source_label(self):
        if "handmatig_geklokt" in self.risks:
            start_label = {
                self.Source.NFC: "NFC-sticker",
                self.Source.QR: "QR-scherm",
                self.Source.BADGE: "Pasje",
                self.Source.MANUAL: "Handmatig",
            }.get(self.source, self.get_source_display())
            if not self.ended_at:
                return f"{start_label} gestart"
            if self.end_proof_id:
                # Elke bron een eigen label. Een pasje viel hier eerder onder
                # "QR-scherm", tot in de export toe (FB-008).
                end_label = {
                    AttendanceProof.Source.NFC: "NFC-sticker",
                    AttendanceProof.Source.QR: "QR-scherm",
                    AttendanceProof.Source.BADGE: "Pasje",
                }.get(self.end_proof.source, self.end_proof.get_source_display())
            elif "uitgeklokt_door_controleur" in self.risks:
                end_label = "controleur"
            elif "automatisch_afgesloten" in self.risks:
                end_label = "automatisch"
            else:
                end_label = "handmatig"
            return f"{start_label} → {end_label}"
        return {
            self.Source.NFC: "NFC-sticker",
            self.Source.QR: "QR-scherm",
            self.Source.BADGE: "Pasje",
            self.Source.MANUAL: "Zelf ingevoerd",
        }.get(self.source, self.get_source_display())

    @property
    def risk_labels(self):
        labels = {
            "handmatig_geklokt": "handmatig in- of uitgeklokt",
            "handmatig_aangepast": "tijden achteraf zelf aangepast",
            "niet_aangetroffen": "niet gevonden bij aanwezigheidscheck",
            "uitgeklokt_door_controleur": "uitgeklokt tijdens aanwezigheidscheck",
            "uitgeklokt_door_beheer": "uitgeklokt door een beheerder",
            "automatisch_afgesloten": "automatisch afgesloten",
            "nfc_na_stilte": "NFC-tap na een lange stilte op die sticker",
            "langer_dan_normaal": "langer dan een normale dienst",
            "gedeelde_qr_code": "meerdere accounts op dezelfde QR-code",
            "door_beheer_aangepast": "tijden aangepast door beheer",
            "meer_dan_crew_vandaag": "veel meer uren dan de rest van de crew die dag",
            "meer_dan_crew_deze_week": "veel meer uren dan de rest van de crew deze week",
            "eerder_afgewezen": "kort geleden uren afgewezen",
        }
        return [labels.get(risk, risk.replace("_", " ")) for risk in self.risks]

    def clean(self):
        if self.ended_at and self.ended_at <= self.started_at:
            raise ValidationError("De eindtijd moet na de begintijd liggen.")

    def save(self, *args, financial_actor=None, financial_reason="", **kwargs):
        # Houd de opgeslagen duur altijd synchroon met de tijden, ook wanneer
        # een aanroeper alleen ``ended_at`` in ``update_fields`` opneemt.
        self.stored_duration_minutes = 0 if self.ended_at is None else self.duration_minutes
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and {
            "started_at",
            "ended_at",
            "break_minutes",
        } & set(update_fields):
            kwargs["update_fields"] = set(update_fields) | {"stored_duration_minutes"}
        if self._state.adding:
            # Het accountslot ordent een nieuwe registratie ten opzichte van
            # een gelijktijdige urenreset. Zo valt een registratie altijd
            # volledig in de oude óf de nieuwe urenperiode.
            with transaction.atomic():
                self.hours_cycle = (
                    User.objects.select_for_update()
                    .values_list("current_hours_cycle", flat=True)
                    .get(pk=self.volunteer_id)
                )
                # Eén plek voor alle klokpaden (QR, NFC, pasje, handmatig):
                # wat tijdens de oefenmodus ontstaat én na het begin van de
                # oefening begint, is een oefening. Echte uren van vóór de
                # oefening die iemand nu pas doorgeeft, blijven echt.
                practice_since = (
                    PlatformSettings.objects.filter(pk=1)
                    .values_list("practice_started_at", flat=True)
                    .first()
                )
                self.practice = bool(
                    practice_since and to_utc(self.started_at) >= to_utc(practice_since)
                )
                return super().save(*args, **kwargs)
        from .locking import domain_transaction
        with domain_transaction():
            financial_fields = {"started_at", "ended_at", "break_minutes", "status"}
            written = financial_fields if update_fields is None else financial_fields & set(update_fields)
            previous = type(self).objects.filter(pk=self.pk).values(
                "volunteer_id", "hours_cycle", *financial_fields,
            ).first()
            if previous and (previous["volunteer_id"] != self.volunteer_id or previous["hours_cycle"] != self.hours_cycle):
                raise ValidationError("De eigenaar en urenperiode van bestaande uren mogen niet wijzigen.")
            changed = previous and any(previous[name] != getattr(self, name) for name in written)
            result = super().save(*args, **kwargs)
            if changed and self.hours_cycle != User.objects.values_list("current_hours_cycle", flat=True).get(pk=self.volunteer_id):
                # Also cover late attendance observations and re-approvals, not
                # only the administrator's time-edit form. Discard a potentially
                # pre-reset cached owner before historical revaluation.
                self._state.fields_cache.pop("volunteer", None)
                from .accounting import correct_closed_period
                from .middleware import current_request
                request = current_request.get()
                actor = financial_actor or (getattr(request, "user", None) if request else None)
                correct_closed_period(self, actor=actor,
                    reason=financial_reason or "Beoordeling of tijden van afgesloten uren aangepast")
            return result


class Notification(models.Model):
    """Bericht aan één gebruiker.

    Staat los van web push: de melding is altijd in de app te lezen, ook
    wanneer iemand geen pushtoestemming heeft gegeven of de push niet aankomt.
    """

    class Kind(models.TextChoices):
        ENTRY_APPROVED = "entry_approved", "Uren goedgekeurd"
        ENTRY_REJECTED = "entry_rejected", "Uren afgewezen"
        STILL_CLOCKED_IN = "still_clocked_in", "Nog ingeklokt"
        AUTO_CLOSED = "auto_closed", "Automatisch uitgeklokt"
        ADMIN_ACCESS = "admin_access", "Beheertoegang gewijzigd"
        SHIFT_REMINDER = "shift_reminder", "Dienst begint binnenkort"
        SHIFT_PLANNED = "shift_planned", "Ingepland"
        CREDIT_AWARDED = "credit_awarded", "Tegoed behaald"
        PASSKEY_ADDED = "passkey_added", "Telefoon gekoppeld"
        CREW_MESSAGE = "crew_message", "Bericht van de organisatie"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    kind = models.CharField(max_length=32, choices=Kind.choices)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=300)
    url = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [
            models.Index(fields=("user", "read_at"), name="notification_user_read_idx"),
        ]

    def __str__(self):
        return f"{self.kind} -> {self.user_id}"


class PushSubscription(models.Model):
    """Een pushabonnement van één browser.

    Alleen het endpoint wordt gebruikt: de berichten die wij versturen bevatten
    geen inhoud, dus er is geen sleutelmateriaal nodig om te versleutelen.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
    )
    endpoint = models.URLField(max_length=500, unique=True)
    user_agent = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.endpoint[:60]


class PushDelivery(models.Model):
    subscription = models.OneToOneField(PushSubscription, on_delete=models.CASCADE)
    generation = models.PositiveIntegerField(default=1)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    lease_until = models.DateTimeField(null=True)


class Shift(models.Model):
    """Een geplande dienst.

    De app wist tot nu toe wel wat er gebeurd is, maar niet wat er had moeten
    gebeuren. Zonder rooster is een vrijwilliger die niet komt opdagen
    onzichtbaar: die laat simpelweg geen registratie achter.
    """

    volunteer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="shifts",
    )
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="shifts")
    starts_at = models.DateTimeField("begint om")
    ends_at = models.DateTimeField("eindigt om")
    note = models.CharField("toelichting", max_length=200, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("starts_at", "id")
        indexes = [
            models.Index(fields=("volunteer", "starts_at"), name="shift_volunteer_start_idx"),
            models.Index(fields=("starts_at",), name="shift_start_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=models.F("starts_at")),
                name="shift_end_after_start",
            )
        ]

    def __str__(self):
        return f"{self.volunteer_id} @ {self.location_id} {self.starts_at:%d-%m %H:%M}"

    @property
    def cancelled(self):
        return self.cancelled_at is not None

    @property
    def duration_minutes(self):
        return TimeEntry.minutes_between(self.starts_at, self.ends_at)

    @property
    def duration_label(self):
        hours, minutes = divmod(self.duration_minutes, 60)
        if not hours:
            return f"{minutes} min"
        if not minutes:
            return f"{hours} u"
        return f"{hours} u {minutes:02d} min"

    @property
    def state(self):
        now = timezone.now()
        if self.cancelled_at:
            return "cancelled"
        if self.ends_at <= now:
            return "past"
        if self.starts_at <= now:
            return "running"
        return "upcoming"

    @property
    def state_label(self):
        return {
            "cancelled": "Geannuleerd",
            "past": "Geweest",
            "running": "Bezig",
            "upcoming": "Gepland",
        }[self.state]

    def overlaps_queryset(self):
        """Diensten van dezelfde vrijwilliger die deze dienst overlappen."""
        queryset = Shift.objects.filter(
            volunteer_id=self.volunteer_id,
            cancelled_at__isnull=True,
            starts_at__lt=self.ends_at,
            ends_at__gt=self.starts_at,
        )
        if self.pk:
            queryset = queryset.exclude(pk=self.pk)
        return queryset

    def clean(self):
        super().clean()
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError("De eindtijd moet na de begintijd liggen.")


class BuildDay(models.Model):
    """Een open bouwdag: een dag waarop er gebouwd wordt.

    Het opbouwseizoen bestaat uit tientallen losse dagen, vaak in het weekend
    of 's avonds. Op een bouwdag kunnen vrijwilligers aangeven wanneer ze
    kunnen en of ze mee-eten (``Availability``). Lunch is er altijd;
    avondeten alleen als ``dinner`` aan staat. De tijden per dagdeel zijn
    optioneel: leeg betekent de standaardtijden uit
    ``uren.planning.DEFAULT_PART_TIMES``.
    """

    date = models.DateField("datum", unique=True)
    label = models.CharField(
        "omschrijving",
        max_length=80,
        blank=True,
        help_text="Bijvoorbeeld: Decorbouw",
    )
    note = models.CharField("toelichting", max_length=200, blank=True)
    morning_start = models.TimeField("ochtend vanaf", null=True, blank=True)
    morning_end = models.TimeField("ochtend tot", null=True, blank=True)
    afternoon_start = models.TimeField("middag vanaf", null=True, blank=True)
    afternoon_end = models.TimeField("middag tot", null=True, blank=True)
    evening_start = models.TimeField("avond vanaf", null=True, blank=True)
    evening_end = models.TimeField("avond tot", null=True, blank=True)
    dinner = models.BooleanField("er is avondeten", default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("date",)

    def __str__(self):
        from .timeutils import format_date

        return f"{format_date(self.date)}{f' · {self.label}' if self.label else ''}"

    def part_times(self, part):
        """Begin- en eindtijd (``time``) van een dagdeel op deze dag.

        Een eindtijd die niet na de begintijd ligt, valt op de volgende dag
        (avond tot 01:00).
        """
        from .planning import DEFAULT_PART_TIMES

        default_start, default_end = DEFAULT_PART_TIMES[part]
        return (
            getattr(self, f"{part}_start") or default_start,
            getattr(self, f"{part}_end") or default_end,
        )


class Availability(models.Model):
    """Wanneer een vrijwilliger op een bouwdag kan.

    Een rij bestaat alleen zolang er minstens één dagdeel gekozen is; wissen
    verwijdert de rij, en daarmee ook de maaltijden (``lunch``, ``dinner``).
    """

    volunteer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="availabilities",
    )
    build_day = models.ForeignKey(
        BuildDay,
        on_delete=models.CASCADE,
        related_name="availabilities",
    )
    morning = models.BooleanField("ochtend", default=False)
    afternoon = models.BooleanField("middag", default=False)
    evening = models.BooleanField("avond", default=False)
    lunch = models.BooleanField("eet mee: lunch", default=False)
    dinner = models.BooleanField("eet mee: avondeten", default=False)
    note = models.CharField("opmerking", max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("build_day__date", "volunteer__full_name")
        constraints = [
            models.UniqueConstraint(
                fields=("volunteer", "build_day"),
                name="unique_availability_per_day",
            ),
            models.CheckConstraint(
                condition=Q(morning=True) | Q(afternoon=True) | Q(evening=True),
                name="availability_has_a_part",
            ),
        ]

    def __str__(self):
        return f"{self.volunteer_id} @ {self.build_day_id}: {self.parts_label}"

    @property
    def parts(self):
        """De gekozen dagdelen, in de volgorde van de dag."""
        from .planning import PART_KEYS

        return [part for part in PART_KEYS if getattr(self, part)]

    @property
    def whole_day(self):
        return self.morning and self.afternoon and self.evening

    @property
    def parts_label(self):
        """"Hele dag" of bijvoorbeeld "Ochtend, middag"."""
        from .planning import PART_LABELS

        if self.whole_day:
            return "Hele dag"
        return ", ".join(PART_LABELS[part].lower() for part in self.parts).capitalize()

class HoursSeason(models.Model):
    """Een afgesloten seizoen (urenperiode) van één account.

    De urenperiode is per account een teller (``User.current_hours_cycle``);
    deze rij geeft een afgesloten periode haar naam en grenzen, zodat
    vrijwilligers hun vorige seizoenen terugzien. Alleen een label: de uren
    zelf staan met hun ``hours_cycle`` in ``TimeEntry`` en veranderen niet.
    Ontbreekt de rij (een reset van vóór 2.0), dan leidt ``uren.seasons`` de
    gegevens af uit de registraties.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="hours_seasons",
    )
    cycle = models.PositiveIntegerField()
    name = models.CharField("naam", max_length=80)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField()
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        ordering = ("-cycle",)
        constraints = [
            models.UniqueConstraint(
                fields=("user", "cycle"), name="one_hours_season_per_cycle"
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.user_id})"


class TimeEntryRevision(models.Model):
    entry = models.ForeignKey(TimeEntry, on_delete=models.PROTECT, related_name="revisions")
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    old_values = models.JSONField()
    new_values = models.JSONField()
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class AttendanceRound(models.Model):
    controller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    location = models.ForeignKey(Location, on_delete=models.PROTECT)
    started_at = models.DateTimeField(auto_now_add=True)
    roster_frozen_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("controller", "location"),
                condition=Q(completed_at__isnull=True),
                name="one_open_round_per_controller_location",
            )
        ]


class AttendanceRoundParticipant(models.Model):
    round = models.ForeignKey(
        AttendanceRound,
        on_delete=models.PROTECT,
        related_name="participants",
    )
    volunteer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
    )
    entry = models.ForeignKey(TimeEntry, on_delete=models.PROTECT)
    captured_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("round", "volunteer"),
                name="one_participant_per_round",
            ),
            models.UniqueConstraint(
                fields=("round", "entry"),
                name="one_participant_entry_per_round",
            ),
        ]


class AttendanceObservation(models.Model):
    class Outcome(models.TextChoices):
        PRESENT = "present", "Aanwezig"
        NOT_FOUND = "not_found", "Niet aangetroffen"
        NOT_CHECKED = "not_checked", "Niet gecontroleerd"

    round = models.ForeignKey(AttendanceRound, on_delete=models.PROTECT, related_name="observations")
    volunteer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    entry = models.ForeignKey(TimeEntry, on_delete=models.PROTECT)
    outcome = models.CharField(max_length=16, choices=Outcome.choices)
    note = models.TextField(blank=True)
    checked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("round", "volunteer"), name="one_observation_per_round")
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Een controlewaarneming is onveranderbaar.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Een controlewaarneming is onveranderbaar.")


class AuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Geen ``auto_now_add``: ``record_event`` zet het tijdstip zelf, omdat het
    # vanaf hashversie 2 in de hash zit. ``auto_now_add`` zou die waarde bij het
    # opslaan stil overschrijven.
    occurred_at = models.DateTimeField(default=timezone.now, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=80, db_index=True)
    target_type = models.CharField(max_length=80, blank=True)
    target_id = models.CharField(max_length=80, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    details = models.JSONField(default=dict)
    event_hash = models.CharField(max_length=64, unique=True)
    previous_hash = models.CharField(max_length=64, blank=True)
    # Strictly monotonic chain position assigned under the audit advisory lock.
    # ``occurred_at`` alone is not a safe chain order: two events can share a
    # microsecond and the UUID primary key sorts randomly, which would let
    # verification reconstruct the chain in the wrong order.
    # Geen ``db_index``: de unieke constraint hieronder levert de index al, en
    # twee indexen op dezelfde kolom is werk bij elke schrijfactie zonder winst.
    sequence = models.BigIntegerField(default=0, editable=False)
    # 1: hash over voorganger, actie, actor, doel en details.
    # 2: daarbovenop ketenpositie en tijdstip (FB-003, audit 2026-10-08).
    hash_version = models.PositiveSmallIntegerField(default=2, editable=False)

    class Meta:
        # De ketenpositie is de enige betrouwbare volgorde: ``occurred_at`` kan
        # per microseconde botsen en de UUID-sleutel sorteert willekeurig.
        ordering = ("-sequence",)
        constraints = [
            # De volgorde van de keten hangt volledig aan deze kolom. De
            # advisory lock in ``record_event`` serialiseert het toekennen, maar
            # dat is een afspraak binnen de applicatie; twee gelijke posities
            # zouden ``verify_audit`` een willekeurige volgorde geven en de
            # controle stil onbetrouwbaar maken. De database dwingt het nu af.
            models.UniqueConstraint(
                fields=("sequence",),
                name="unique_audit_sequence",
            )
        ]

    # De volledige actiekaart als klasseattribuut, zodat het auditfilter zijn
    # groepen ertegen kan controleren zonder de tabel te bevragen.
    action_label_map = {
        "authentication.login": "Ingelogd",
        "authentication.logout": "Afgemeld",
        "authentication.failed": "Inloggen mislukt",
        "account.registered": "Account aangevraagd",
        "account.initial_admin_created": "Eerste beheerder aangemaakt",
        "account.invitation_created": "Uitnodiging gemaakt",
        "account.invitation_revoked": "Uitnodiging ingetrokken",
        "account.invitation_accepted": "Uitnodiging gebruikt",
        "account.activated": "Account geactiveerd",
        "account.access_updated": "Toegang aangepast",
        "account.deleted": "Account verwijderd",
        "account.hours_reset": "Seizoen afgesloten voor één account",
        "account.hours_reset_all": "Seizoen voor iedereen afgesloten",
        "account.season_closed": "Seizoen afgesloten",
        "account.password_reset_created": "Wachtwoordherstel gemaakt",
        "account.password_reset_completed": "Wachtwoord gewijzigd",
        "account.email_updated": "E-mailadres aangepast",
        "passkey.registered": "Toestel gekoppeld",
        "passkey.pairing_created": "Koppellink voor toestel gemaakt",
        "passkey.pairing_completed": "Toestel via koppellink gekoppeld",
        "passkey.revoked": "Toestel losgekoppeld",
        "passkey.verified": "Identiteit bevestigd",
        "passkey.recovery_requested": "Herstel van toestel aangevraagd",
        "passkey.recovery_approved": "Herstel van toestel goedgekeurd",
        "passkey.recovery_rejected": "Herstel van toestel afgewezen",
        "passkey.recovery_completed": "Herstel van toestel afgerond",
        "security.passkey_policy_updated": "Passkeybeleid aangepast",
        "account.passkey_login": "Ingelogd met een passkey",
        "passkey.revoked_with_password": "Passkeys ingetrokken na nieuw wachtwoord of pasjeshouder",
        "passkey.revoked_new_address": "Passkeys ingetrokken na een nieuw adres van de app",
        "security.passkey_exception_updated": "Passkeybeleid voor account aangepast",
        "clock.in": "Ingeklokt",
        "clock.out": "Uitgeklokt",
        "clock.manual_in": "Handmatig ingeklokt",
        "clock.manual_out": "Handmatig uitgeklokt",
        "clock.auto_closed": "Registratie automatisch gestopt",
        "clock.duplicate_ignored": "Dubbele scan genegeerd",
        "manual.submitted": "Uren toegevoegd",
        "manual.updated": "Uren aangepast",
        "entry.approved": "Uren goedgekeurd",
        "entry.admin_clocked_out": "Uitgeklokt door een beheerder",
        "account.badge_person_created": "Account voor pasjeshouder aangemaakt",
        "entry.auto_approved": "Bewezen uren automatisch goedgekeurd",
        "entry.approved_reverted": "Goedgekeurde uren alsnog afgewezen",
        "entry.admin_corrected_pending": "Uren gecorrigeerd, beoordeling blijft open",
        "entry.self_approved": "Eigen uren goedgekeurd (enige beheerder, met reden)",
        "entry.self_approval_refused": "Eigen uren goedkeuren geweigerd",
        "entry.bulk_approved": "Uren in bulk goedgekeurd",
        "entry.rejected": "Uren afgewezen",
        "entry.admin_corrected": "Uren gecorrigeerd",
        "attendance.round_started": "Aanwezigheidscheck gestart",
        "attendance.round_completed": "Aanwezigheidscheck afgerond",
        "attendance.round_cancelled": "Aanwezigheidscheck geannuleerd",
        "attendance.observed": "Aanwezigheid vastgelegd",
        "export.created": "Bestand gedownload",
        "location.created": "Werkplek toegevoegd",
        "location.updated": "Werkplek aangepast",
        "location.deleted": "Werkplek verwijderd",
        "kiosk.created": "QR-scherm toegevoegd",
        "kiosk.updated": "QR-scherm aangepast",
        "kiosk.revoked": "QR-scherm uitgeschakeld",
        "kiosk.reenrollment_created": "Nieuwe koppellink voor QR-scherm gemaakt",
        "kiosk.deleted": "QR-scherm verwijderd",
        "kiosk.enrolled": "QR-scherm gekoppeld",
        "nfc.tag_created": "NFC-sticker toegevoegd",
        "nfc.tag_updated": "NFC-sticker aangepast",
        "nfc.tag_revoked": "NFC-sticker uitgeschakeld",
        "nfc.tag_deleted": "NFC-sticker verwijderd",
        "nfc.provisioned": "NFC-sticker ingesteld",
        "nfc.provisioning_started": "Instellen van NFC-sticker gestart",
        "nfc.provisioning_claimed": "NFC-sticker aangeraakt voor instelling",
        "nfc.test_tap_validated": "NFC-sticker getest en geactiveerd",
        "badge.created": "Pasje aangemaakt",
        "badge.updated": "Pasje aangepast",
        "badge.revoked": "Pasje ingetrokken",
        "badge.deleted": "Pasje verwijderd",
        "badge.provisioning_started": "Instellen van pasje gestart",
        "badge.provisioning_claimed": "Pasje aangeraakt voor instelling",
        "badge.test_tap_validated": "Pasje getest en geactiveerd",
        "badge.tap_bound": "Pasjestap geaccepteerd",
        "badge.unknown_rejected": "Onbekend pasje geweigerd",
        "badge.revoked_rejected": "Ingetrokken pasje geweigerd",
        "badge.replay_rejected": "Herhaalde pasjestap geweigerd",
        "badge.mac_rejected": "Ongeldige pasjestap geweigerd",
        "badge.inactive_account_rejected": "Pasje van een niet-actief account geweigerd",
        "android.apk_downloaded": "NFC-beheerapp gedownload",
        "nfc.tap_bound": "NFC-scan geaccepteerd",
        "nfc.unknown_rejected": "Onbekende NFC-scan geweigerd",
        "nfc.revoked_rejected": "Uitgeschakelde NFC-sticker geweigerd",
        "nfc.replay_rejected": "Herhaalde NFC-scan geweigerd",
        "nfc.mac_rejected": "Ongeldige NFC-scan geweigerd",
        "qr.scan_bound": "QR-scan geaccepteerd",
        "credits.updated": "Pagina Tegoeden aangepast",
        "credits.type_created": "Tegoedsoort toegevoegd",
        "credits.type_updated": "Tegoedsoort aangepast",
        "credits.type_deleted": "Tegoedsoort verwijderd",
        "credits.rule_created": "Tegoedregel toegevoegd",
        "credits.rule_updated": "Tegoedregel aangepast",
        "credits.rule_deleted": "Tegoedregel verwijderd",
        "credits.condition_created": "Voorwaarde toegevoegd",
        "credits.condition_deleted": "Voorwaarde verwijderd",
        "credits.adjustment_created": "Tegoed handmatig gecorrigeerd",
        "credits.handout_recorded": "Tegoed uitgereikt",
        "credits.frozen_on_reset": "Tegoeden bevroren bij urenreset",
        "account.credits_exclusion_updated": "Uitsluiting van tegoeden aangepast",
        "account.badge_only_updated": "Alleen-met-pasje aangepast",
        "account.payout_updated": "Uitbetaalgegevens aangepast",
        "account.payout_verified": "Uitbetaalgegevens goedgekeurd",
        "account.payout_rejected": "Uitbetaalgegevens afgekeurd",
        "account.payout_removed": "Uitbetaalgegevens verwijderd",
        "account.payout_filled_by_admin": "Uitbetaalgegevens ingevuld door beheer",
        "platform.payout_requirement_updated": "Verplichting rekeningnummer aangepast",
        "credits.batch_created": "Uitbetaalronde aangemaakt",
        "credits.batch_downloaded": "Bankbestand opgehaald",
        "credits.batch_download_refused": "Bankbestand van teruggedraaide ronde geweigerd",
        "credits.batch_overview_downloaded": "Overzicht van uitbetaalronde gedownload",
        "credits.batch_reversed": "Uitbetaalronde teruggedraaid",
        "credits.batch_settled": "Bankuitvoering van uitbetaalronde bevestigd",
        "credits.specialday_created": "Speciale dag toegevoegd",
        "credits.specialday_updated": "Speciale dag aangepast",
        "credits.specialday_deleted": "Speciale dag verwijderd",
        "platform.updated": "Platformgegevens aangepast",
        "platform.poster_updated": "Tekst van de poster aangepast",
        "platform.branding_updated": "Logo en app-pictogram aangepast",
        "platform.season_updated": "Seizoensinstellingen aangepast",
        "practice.started": "Oefenmodus gestart",
        "practice.ended": "Oefenmodus beëindigd en oefenuren gewist",
        "platform.breaks_updated": "Pauzeregels aangepast",
        "platform.payout_updated": "Uitbetaalrekening aangepast",
        "privacy.retention_enforced": "Bewaartermijn toegepast",
        "audit.chain_upgraded": "Auditketen naar hashversie 2 met tijdstippen",
        "audit.checkpoint_reset": "Ankerpunt van de auditketen opnieuw gezet",
        "shift.created": "Dienst ingepland",
        "shift.updated": "Dienst aangepast",
        "shift.cancelled": "Dienst geannuleerd",
        "shift.repeated": "Dienst wekelijks herhaald",
        "planning.buildday_created": "Bouwdag toegevoegd",
        "planning.buildday_updated": "Bouwdag aangepast",
        "planning.buildday_deleted": "Bouwdag verwijderd",
        "crew.message_sent": "Bericht aan de crew verstuurd",
        "media.build_photo_added": "Foto of video van de opbouw toegevoegd",
        "media.build_photo_deleted": "Foto of video van de opbouw verwijderd",
        "account.modules_updated": "Modules van een account aangepast",
        "festival.task_deleted": "Taak verwijderd",
        "festival.task_list_deleted": "Takenlijst verwijderd",
        "festival.auto_after_event_2027": "Takenlijst Na het festival automatisch klaargezet",
        "festival.auto_after_event_2027_welzijnszorg": "Taak Welzijnszorg voor na afloop automatisch klaargezet",
        "festival.activity_created": "Activiteit opengezet",
        "festival.activity_changed": "Activiteit aangepast",
        "festival.activity_deleted": "Activiteit weggehaald",
        "festival.activity_signup_removed": "Iemand afgemeld voor een activiteit",
        "festival.calendar_feed_created": "Agendalink gemaakt",
        "festival.calendar_feed_renewed": "Agendalink vernieuwd",
        "festival.calendar_feed_removed": "Agendalink ontkoppeld",
        "festival.contact_created": "Contact toegevoegd",
        "festival.contact_updated": "Contact aangepast",
        "festival.contact_deleted": "Contact verwijderd",
        "festival.print_item_deleted": "Drukwerk verwijderd",
        "festival.print_items_imported": "Drukwerk geïmporteerd",
        "festival.contacts_imported": "Contacten geïmporteerd",
        "festival.decision_updated": "Besluit aangepast",
        "festival.decision_deleted": "Besluit verwijderd",
        "festival.retention_run": "Oude organisatiegegevens opgeruimd",
        "festival.retention_kept": "Contact bewaard bij opruimen",
        "festival.build_list_deleted": "Checklist verwijderd",
        "festival.act_deleted": "Band verwijderd",
        "festival.rider_read": "Rider uitgelezen door de AI-dienst",
        "festival.meeting_created": "Vergadering toegevoegd",
        "festival.meeting_changed": "Vergadering aangepast",
        "festival.meeting_deleted": "Vergadering verwijderd",
        "festival.meeting_text_removed": "Notulen van een vergadering verwijderd",
        "festival.meeting_read": "Notulen uitgelezen door de AI-dienst",
        "festival.meeting_imported": "Voorstel uit notulen overgenomen",
        "festival.agenda_tidied": "Vergaderagenda geordend door de AI-dienst",
        "festival.question_answered": "Vraag beantwoord door de AI-dienst",
        "festival.week_mail": "Weekoverzicht per mail aan- of uitgezet",
        "festival.allowance_confirmed": "Bedragen vrijwilligersvergoeding bevestigd",
        "festival.allowance_applied": "Regels vrijwilligersvergoeding bijgewerkt",
        "festival.backstage_entered": "Overgestapt naar Backstage",
        "festival.edition_created": "Editie toegevoegd",
        "festival.edition_updated": "Editie aangepast",
        "festival.day_deleted": "Eventdag verwijderd",
        "bezoekers.programme_seeded": "Showdagen van het programma klaargezet",
        "bezoekers.act_visibility": "Act zichtbaar gemaakt of verborgen in de bezoekersapp",
        "bezoekers.day_acts_published": "Alle acts van een dag zichtbaar gemaakt",
        "bezoekers.day_visibility": "Dag zichtbaar gemaakt of verborgen in de bezoekersapp",
        "bezoekers.map_uploaded": "Plattegrond geüpload",
        "bezoekers.map_visibility": "Plattegrond zichtbaar gemaakt of verborgen",
        "bezoekers.pois_imported": "Punten op de plattegrond geïmporteerd",
        "bezoekers.public_changed": "Iets aangepast wat het publiek in de bezoekersapp ziet",
        "bezoekers.stage_deleted": "Podium verwijderd",
        "bezoekers.poi_deleted": "Punt op de plattegrond verwijderd",
        "bezoekers.app_opened": "Bezoekersapp opengezet voor het publiek",
        "bezoekers.app_closed": "Bezoekersapp dichtgezet voor het publiek",
        "bezoekers.info_visibility": "Tekst in de bezoekersapp zichtbaar gemaakt of verborgen",
        "bezoekers.info_deleted": "Tekst in de bezoekersapp verwijderd",
        "bezoekers.info_seeded": "Teksten voor de bezoekersapp klaargezet",
        "bezoekers.message_created": "Pushbericht voor bezoekers klaargezet",
        "bezoekers.auto_setup_2027": "Bezoekersapp 2027 automatisch klaargezet en geopend",
        "bezoekers.message_cancelled": "Pushbericht voor bezoekers niet verstuurd",
        "bezoekers.hunt_visibility": "Speurtocht zichtbaar gemaakt of verborgen in de bezoekersapp",
        "bezoekers.hunt_seeded": "Posten van de speurtocht klaargezet",
        "bezoekers.hunt_post_deleted": "Post van de speurtocht verwijderd",
        "bezoekers.hunt_reward": "Beloning van de speurtocht uitgegeven",
        "bezoekers.alert_on": "Noodmelding in de bezoekersapp aangezet",
        "bezoekers.alert_off": "Noodmelding in de bezoekersapp uitgezet",
        "bezoekers.crowd": "Drukte van een plek in de bezoekersapp gezet",
        # Bestaat niet meer (uitloop per podium, 12-2026); oude regels blijven leesbaar.
        "bezoekers.stage_delay": "Uitloop van een podium in de bezoekersapp gezet",
        "bezoekers.auto_texts_2027": "Teksten van de bezoekersapp automatisch klaargezet",
        "bezoekers.auto_stages_2027": "Volgorde van de podia automatisch klaargezet",
        "bezoekers.auto_help_texts_2027": "Hulpteksten van de bezoekersapp automatisch ingevuld",
        "bezoekers.auto_travel_text_2027": "Tekst Bereikbaarheid automatisch aangevuld",
        "bezoekers.feedback_deleted": "Feedback van een bezoeker weggehaald",
        "bezoekers.farewell_changed": "Bedankscherm na het festival aangepast",
        "bezoekers.sponsor_added": "Partner toegevoegd aan de bezoekersapp",
        "bezoekers.sponsor_changed": "Partner in de bezoekersapp aangepast",
        "bezoekers.sponsor_deleted": "Partner uit de bezoekersapp verwijderd",
        "bezoekers.route_changed": "Adres van de routeknop aangepast",

        "sponsoring.deal_created": "Sponsordeal toegevoegd",
        "sponsoring.deal_updated": "Sponsordeal aangepast",
        "sponsoring.deal_deleted": "Sponsordeal verwijderd",
        "sponsoring.deal_status": "Status van een sponsordeal gewijzigd",
        "sponsoring.deals_imported": "Sponsordeals ingelezen uit Excel",
        "sponsoring.line_added": "Regel toegevoegd aan een sponsordeal",
        "sponsoring.line_updated": "Regel van een sponsordeal aangepast",
        "sponsoring.line_deleted": "Regel van een sponsordeal weggehaald",
        "sponsoring.invoice_created": "Factuur van een sponsordeal gemaakt in WeFact",
        "sponsoring.invoice_sent": "Factuur van een sponsordeal verstuurd",
        "sponsoring.invoice_detached": "Factuur van een sponsordeal losgekoppeld",
        "sponsoring.package_created": "Sponsorpakket toegevoegd",
        "sponsoring.package_updated": "Sponsorpakket aangepast",
        "sponsoring.package_deleted": "Sponsorpakket verwijderd",
        "sponsoring.packages_copied": "Sponsorpakketten overgenomen van een eerdere editie",
        "sponsoring.auto_packages_2027": "Sponsorpakketten van 2027 automatisch klaargezet",
        "sponsoring.relation_created": "Nieuwe sponsor aangemaakt bij een deal",
        "sponsoring.relation_lookup": "Bedrijfsgegevens opgezocht door de AI-dienst",
        "sponsoring.debtor_created": "Sponsor als klant aangemaakt in WeFact",
        "sponsoring.debtor_linked": "Sponsor gekoppeld aan een bestaande klant in WeFact",
        "sponsoring.ticket_type_created": "Ticketsoort toegevoegd",
        "sponsoring.ticket_type_updated": "Ticketsoort aangepast",
        "sponsoring.ticket_type_deleted": "Ticketsoort verwijderd",
        "sponsoring.ticket_types_copied": "Ticketsoorten overgenomen van een eerdere editie",
        "sponsoring.relation_updated": "Relatie aangepast",
        "sponsoring.relation_merged": "Relaties samengevoegd",
        "sponsoring.relation_deleted": "Relatie weggehaald",
        "sponsoring.relations_synced": "Relaties opgehaald uit WeFact",
        "sponsoring.settings_updated": "Instelling voor facturen van sponsoring gewijzigd",
        "sponsoring.sending_refused": "Versturen van facturen aanzetten geweigerd: wachtwoord klopte niet",
        "sponsoring.ticket_created": "Vrijkaarten toegevoegd",
        "sponsoring.ticket_updated": "Vrijkaarten aangepast",
        "sponsoring.ticket_handed_out": "Vrijkaarten uitgegeven of teruggezet",
        "sponsoring.ticket_deleted": "Vrijkaarten verwijderd",

        "shift.imported": "Rooster geïmporteerd",
    }

    @property
    def action_label(self):
        return self.action_label_map.get(
            self.action, self.action.replace(".", " · ").replace("_", " ")
        )

    @property
    def target_label(self):
        labels = {
            "uren.user": "account",
            "uren.invitation": "uitnodiging",
            "uren.passwordresetgrant": "wachtwoordherstel",
            "uren.passkey": "toestel",
            "uren.passkeypairing": "toestelkoppeling",
            "uren.passkeyrecovery": "toestelherstel",
            "uren.timeentry": "urenregistratie",
            "uren.attendanceproof": "aanwezigheidsbewijs",
            "uren.attendanceround": "aanwezigheidscheck",
            "uren.attendanceobservation": "aanwezigheidsuitkomst",
            "uren.location": "werkplek",
            "uren.kiosk": "QR-scherm",
            "uren.nfctag": "NFC-sticker",
            "uren.volunteerbadge": "pasje",
            "uren.creditspage": "pagina Tegoeden",
            "uren.credittype": "tegoedsoort",
            "uren.creditrule": "tegoedregel",
            "uren.creditcondition": "voorwaarde",
            "uren.creditentry": "grootboekregel",
            "uren.payoutaccount": "uitbetaalgegevens",
            "uren.creditpayoutbatch": "uitbetaalronde",
            "uren.specialday": "speciale dag",
            "uren.platformsettings": "platform",
            "uren.shift": "dienst",
            "uren.buildday": "bouwdag",

            "uren.hoursseason": "seizoen",
        }
        return labels.get(self.target_type, "")

    def save(self, *args, **kwargs):
        if self.pk and AuditEvent.objects.filter(pk=self.pk).exists():
            raise ValidationError("Auditregels zijn append-only.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Auditregels zijn append-only.")


class AuditChainAnchor(models.Model):
    """Verifiable head of the audit prefix removed by the retention policy."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    previous_hash = models.CharField(max_length=64, blank=True)
    pruned_count = models.PositiveBigIntegerField(default=0)
    pruned_through_at = models.DateTimeField(null=True, blank=True)
    # Highest chain sequence removed by the retention policy, so a new event can
    # continue the monotonic sequence even after every stored event is pruned.
    last_sequence = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)


class ActionIdempotency(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    key = models.CharField(max_length=80)
    result_entry = models.ForeignKey(TimeEntry, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("user", "key"), name="unique_clock_idempotency")
        ]


class TagProvisioningToken(models.Model):
    """Een instelsessie voor één chip: een sticker óf een pasje.

    Bewust één model en één URL voor allebei. De beheerapp krijgt een token en
    een SDM-URL en schrijft wat hem gegeven wordt; zou een pasje een eigen
    eindpunt krijgen, dan vroeg dat een nieuwe APK, een handtekeningcontrole en
    een App Links-uitrol voor precies dezelfde handeling.
    """

    token_hash = models.CharField(max_length=64, unique=True)
    tag = models.ForeignKey(NFCTag, null=True, blank=True, on_delete=models.CASCADE)
    badge = models.ForeignKey(
        "VolunteerBadge",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    nonce = models.CharField(max_length=48, default=secrets.token_urlsafe)
    claimed_uid = models.CharField(max_length=32, blank=True)
    encrypted_new_key = models.BinaryField(blank=True, default=bytes)
    transition = models.ForeignKey("TagKeyTransition", null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(tag__isnull=False, badge__isnull=True)
                    | Q(tag__isnull=True, badge__isnull=False)
                ),
                name="provisioning_token_targets_one_chip",
            )
        ]

    @property
    def target(self):
        return self.tag or self.badge


class TagKeyTransition(models.Model):
    """Persistent physical key transition; short-lived tokens only authorise it."""

    tag = models.ForeignKey(NFCTag, null=True, on_delete=models.PROTECT)
    badge = models.ForeignKey(VolunteerBadge, null=True, on_delete=models.PROTECT)
    uid = models.CharField(max_length=14)
    encrypted_old_key = models.BinaryField()
    encrypted_new_key = models.BinaryField()
    factory_keys = models.BooleanField()
    key_version = models.PositiveSmallIntegerField()
    key_generation = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True)
    validated_counter = models.PositiveBigIntegerField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=(Q(tag__isnull=False, badge__isnull=True) | Q(tag__isnull=True, badge__isnull=False)), name="transition_one_chip"),
            models.UniqueConstraint(fields=("tag",), condition=Q(completed_at__isnull=True), name="one_pending_tag_transition"),
            models.UniqueConstraint(fields=("badge",), condition=Q(completed_at__isnull=True), name="one_pending_badge_transition"),
            models.UniqueConstraint(fields=("uid",), condition=Q(completed_at__isnull=True), name="one_pending_physical_transition"),
        ]



class CrewMessage(models.Model):
    """S6: een bericht van de beheerder aan de crew, of aan wie er op een
    bouwdag komt. Iedereen krijgt een melding in de app (met push); wie een
    mailadres heeft, krijgt het ook per mail. De mails gaan via de worker
    (``uren.crew_messages.deliver_mail``), niet in het verzoek zelf."""

    class Audience(models.TextChoices):
        EVERYONE = "iedereen", "Iedereen van de crew"
        BUILD_DAY = "bouwdag", "Wie komt op een bouwdag"

    title = models.CharField("onderwerp", max_length=120)
    body = models.TextField("bericht")
    audience = models.CharField(max_length=10, choices=Audience.choices)
    build_day = models.ForeignKey(
        "BuildDay", null=True, blank=True, on_delete=models.SET_NULL, related_name="messages"
    )
    by_mail = models.BooleanField(default=True)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.title


class CrewMessageRecipient(models.Model):
    """Wie een bericht kreeg, en hoe het met de mail staat. Bepaalt ook wie
    het bericht mag lezen."""

    class Mail(models.TextChoices):
        NONE = "", "Geen mail"
        PENDING = "wacht", "Wacht"
        SENDING = "bezig", "Bezig"
        SENT = "verstuurd", "Verstuurd"
        FAILED = "mislukt", "Mislukt"

    message = models.ForeignKey(CrewMessage, on_delete=models.CASCADE, related_name="recipients")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    mail = models.CharField(max_length=10, choices=Mail.choices, blank=True, default="")
    attempts = models.PositiveSmallIntegerField(default=0)
    claimed_at = models.DateTimeField(null=True, blank=True)
    mailed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("message", "user"), name="crew_message_once_per_user"),
        ]
        indexes = [models.Index(fields=("mail",), name="crew_message_mail_state")]



class BuildPhoto(models.Model):
    """C12: een foto of video van de opbouw. Het bestand staat in de bucket
    (``uren.media_store``); hier staan de gegevens en een klein voorbeeld."""

    class Kind(models.TextChoices):
        PHOTO = "foto", "Foto"
        VIDEO = "video", "Video"

    build_day = models.ForeignKey(
        "BuildDay", null=True, blank=True, on_delete=models.SET_NULL, related_name="photos"
    )
    day = models.DateField("dag")
    kind = models.CharField(max_length=5, choices=Kind.choices)
    key = models.CharField(max_length=200, unique=True, editable=False)
    content_type = models.CharField(max_length=60)
    name = models.CharField(max_length=160, blank=True)
    size = models.BigIntegerField(default=0)
    thumbnail = models.BinaryField(blank=True, default=bytes, editable=False)
    ready = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-day", "-created_at")
        indexes = [models.Index(fields=("ready", "day"), name="build_photo_ready_day")]

    def __str__(self):
        return self.name or self.key
