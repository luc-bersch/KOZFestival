"""De formulieren van sponsoring en vrijkaarten."""

import re
from decimal import Decimal

from django import forms
from django.core.validators import MaxLengthValidator
from django.db.models import Q

from festival.limits import MAX_TEXT
from uren import rate_limits

from . import services
from .models import (
    MAX_AMOUNT,
    AppLogo,
    Config,
    Deal,
    DealLine,
    FreeTicket,
    Package,
    Relation,
    TicketType,
    WebTier,
)


class MoneyField(forms.DecimalField):
    """Een bedrag zoals mensen het typen: ``700``, ``1.250`` of ``€ 2.500,00``."""

    widget = forms.TextInput

    def __init__(self, **kwargs):
        kwargs.setdefault("max_digits", 9)
        kwargs.setdefault("decimal_places", 2)
        kwargs.setdefault("min_value", Decimal("0"))
        kwargs.setdefault("max_value", MAX_AMOUNT)
        super().__init__(**kwargs)

    def widget_attrs(self, widget):
        # Geen number-veld: dat weigert de komma op de ene telefoon en de punt
        # op de andere.
        return {"inputmode": "decimal", "autocomplete": "off"}

    def to_python(self, value):
        if isinstance(value, str):
            value = value.replace("€", "").replace(" ", "").replace("\xa0", "").removesuffix(",-")
            if "," in value:
                value = value.replace(".", "").replace(",", ".")
            elif re.fullmatch(r"\d{1,3}(\.\d{3})+", value):
                value = value.replace(".", "")
        return super().to_python(value)

    def prepare_value(self, value):
        if isinstance(value, Decimal):
            return f"{value:.2f}".replace(".", ",")
        return value


def _money(db_field, **kwargs):
    if db_field.name in ("price", "unit_price"):
        return MoneyField(label=db_field.verbose_name.capitalize(), required=not db_field.blank)
    return db_field.formfield(**kwargs)


class PackageForm(forms.ModelForm):
    class Meta:
        model = Package
        formfield_callback = _money
        fields = [
            "number", "name", "group", "price", "free_tickets", "available",
            "benefits", "note", "app_logo", "web_tier", "active",
        ]
        widgets = {
            "benefits": forms.Textarea(attrs={"rows": 4, "maxlength": 2000}),
            "group": forms.TextInput(attrs={"list": "pakketgroepen"}),
        }

    def __init__(self, *args, edition=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.edition = edition or getattr(self.instance, "edition", None)
        self.fields["benefits"].validators.append(MaxLengthValidator(2000))
        # Niets gekozen is "nee": een formulier van vóór dit veld blijft werken.
        self.fields["app_logo"].required = False
        self.fields["web_tier"].required = False

    def clean_app_logo(self):
        return self.cleaned_data.get("app_logo") or AppLogo.NONE

    def clean_web_tier(self):
        return self.cleaned_data.get("web_tier") or WebTier.NONE

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean_number(self):
        number = self.cleaned_data["number"]
        clash = Package.objects.filter(edition=self.edition, number=number).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("Dit nummer is al in gebruik bij een ander pakket.")
        return number


class RelationForm(forms.ModelForm):
    picture = forms.FileField(
        label="Logo",
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        help_text="JPG, PNG of WebP. Een doorzichtige achtergrond wordt wit. Dit logo staat op de website en in de bezoekersapp, zodra de deal is toegezegd.",
    )
    remove_picture = forms.BooleanField(label="Logo weghalen", required=False)

    class Meta:
        model = Relation
        fields = [
            "name", "contact_person", "email", "phone", "address", "zipcode", "city", "country",
            "coc_number", "vat_number", "website", "picture", "remove_picture", "note",
        ]
        widgets = {
            "email": forms.EmailInput(attrs={"autocomplete": "off"}),
            "phone": forms.TextInput(attrs={"type": "tel", "autocomplete": "off"}),
            "note": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    # Staat de sponsor in WeFact, dan komen naam en adres daarvandaan.
    OWN_ONLY = ("name", "address", "zipcode", "city", "country", "coc_number", "vat_number")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["note"].validators.append(MaxLengthValidator(MAX_TEXT))
        if self.instance.linked:
            for name in self.OWN_ONLY:
                del self.fields[name]
        else:
            self.fields["country"].required = False
        # Een adres zonder https:// ervoor krijgt https://, niet http://.
        self.fields["website"].assume_scheme = "https"
        if not self.instance.logo_hash:
            del self.fields["remove_picture"]

    def clean_phone(self):
        return " ".join(self.cleaned_data["phone"].split())

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        other = services.find_relation(name)
        if other is not None and other.pk != self.instance.pk:
            raise forms.ValidationError("Er is al een relatie met deze naam.")
        return name

    def clean_country(self):
        country = (self.cleaned_data.get("country") or "NL").strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise forms.ValidationError("Geef de landcode van twee letters, bijvoorbeeld NL.")
        return country

    def clean_zipcode(self):
        return " ".join(self.cleaned_data.get("zipcode", "").upper().split())

    def clean_website(self):
        url = self.cleaned_data.get("website", "")
        if url and not url.startswith(("https://", "http://")):
            raise forms.ValidationError("Geef een webadres dat met https:// begint.")
        return url


class MergeForm(forms.Form):
    """Een relatie uit de Excel koppelen aan de relatie uit WeFact die
    hetzelfde bedrijf is."""

    target = forms.ModelChoiceField(
        label="Dit is in WeFact",
        queryset=Relation.objects.none(),
        empty_label="Kies de relatie uit WeFact",
    )

    def __init__(self, *args, relation, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target"].queryset = Relation.objects.exclude(debtor_code="").exclude(pk=relation.pk)
        self.fields["target"].label_from_instance = lambda item: f"{item.name} ({item.debtor_code})"


class DealForm(forms.Form):
    """Een nieuwe deal: wie, en (als je wilt) meteen het eerste pakket.

    De sponsor is een zoekveld: typen laat de bekende relaties zien. Een naam
    die er nog niet is, wordt een nieuwe relatie."""

    relation = forms.CharField(
        label="Sponsor",
        max_length=160,
        widget=forms.TextInput(
            attrs={"list": "sponsor-namen", "autocomplete": "off", "placeholder": "Typ om te zoeken"}
        ),
        help_text="Staat de sponsor er niet bij? Typ de naam en hij wordt aangemaakt.",
    )
    # Alleen voor een nieuwe sponsor; het scherm toont ze pas dan.
    contact_person = forms.CharField(label="Contactpersoon", max_length=120, required=False)
    email = forms.EmailField(label="E-mail", required=False)
    package = forms.ModelChoiceField(
        label="Pakket", queryset=Package.objects.none(), required=False, empty_label="Later kiezen"
    )
    status = forms.ChoiceField(
        label="Status",
        choices=[(Deal.Status.PROPOSED, "Voorgesteld"), (Deal.Status.AGREED, "Toegezegd")],
        initial=Deal.Status.PROPOSED,
    )

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.edition = edition
        # De bestaande relatie met de getypte naam; None is een nieuwe sponsor.
        self.existing = None
        self.fields["package"].queryset = Package.objects.filter(edition=edition, active=True)

    def clean_relation(self):
        name = " ".join(self.cleaned_data["relation"].split())
        if not name:
            raise forms.ValidationError("Vul de naam van de sponsor in.")
        self.existing = services.find_relation(name)
        if self.existing and Deal.objects.filter(edition=self.edition, relation=self.existing).exists():
            raise forms.ValidationError(f"{self.existing.name} heeft al een deal in deze editie.")
        return name


class DealEditForm(forms.ModelForm):
    class Meta:
        model = Deal
        fields = ["agreed_on", "logo_received", "app_logo", "web_tier", "web_label", "note"]
        widgets = {
            "agreed_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "note": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["note"].validators.append(MaxLengthValidator(MAX_TEXT))


class FreeTicketsForm(forms.ModelForm):
    """Hoeveel vrijkaarten de sponsor bij zijn pakketten krijgt. Leeg is wat de
    pakketten geven."""

    class Meta:
        model = Deal
        fields = ["free_tickets_override"]

    def __init__(self, *args, default=0, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["free_tickets_override"]
        field.label = "Aantal vrijkaarten"
        field.help_text = f"Leeg laten is wat de pakketten geven: {default}."
        field.widget.attrs["placeholder"] = str(default)


class PackageLineForm(forms.Form):
    package = forms.ModelChoiceField(
        label="Pakket", queryset=Package.objects.none(), empty_label="Kies een pakket"
    )
    quantity = forms.IntegerField(label="Aantal", min_value=1, max_value=50, initial=1)

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["package"].queryset = Package.objects.filter(edition=edition, active=True)
        self.fields["package"].label_from_instance = (
            lambda item: f"{item} · € {item.price:.0f}".replace(".", ",")
        )


class CustomLineForm(forms.Form):
    description = forms.CharField(
        label="Omschrijving",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "Bijvoorbeeld: banner bij de ingang"}),
    )
    unit_price = MoneyField(label="Bedrag excl. btw")

    def clean_description(self):
        return " ".join(self.cleaned_data["description"].split())


class TicketLineForm(forms.Form):
    """Tickets van één soort bij een deal: tegen de gewone prijs, met korting
    of gratis. Betaalde tickets komen op de factuur tegen 9% btw; gratis
    tickets zijn vrijkaarten."""

    NORMAL, DISCOUNT, FREE = "normaal", "korting", "gratis"

    ticket_type = forms.ModelChoiceField(
        label="Ticket", queryset=TicketType.objects.none(), empty_label="Kies een ticket"
    )
    count = forms.IntegerField(label="Aantal", min_value=1, max_value=2000, initial=1)
    mode = forms.ChoiceField(
        label="Prijs",
        choices=[(NORMAL, "Gewone prijs"), (DISCOUNT, "Met korting"), (FREE, "Gratis (vrijkaarten)")],
        initial=NORMAL,
        widget=forms.RadioSelect,
    )
    discount = forms.IntegerField(
        label="Korting in procenten",
        min_value=1,
        max_value=99,
        required=False,
        help_text="Alleen bij 'Met korting'. Bijvoorbeeld 20.",
    )

    def __init__(self, *args, edition, line=None, **kwargs):
        if line is not None and line.ticket_type_id:
            mode = self.FREE if line.discount == 100 else self.DISCOUNT if line.discount else self.NORMAL
            kwargs.setdefault(
                "initial",
                {
                    "ticket_type": line.ticket_type_id,
                    "count": line.tickets,
                    "mode": mode,
                    "discount": line.discount if mode == self.DISCOUNT else None,
                },
            )
        super().__init__(*args, **kwargs)
        chosen = Q(active=True)
        if line is not None and line.ticket_type_id:
            chosen |= Q(pk=line.ticket_type_id)
        self.fields["ticket_type"].queryset = TicketType.objects.filter(chosen, edition=edition)
        self.fields["ticket_type"].label_from_instance = (
            lambda item: f"{item.name} · € {item.price:.2f}".replace(".", ",")
        )

    def clean(self):
        data = super().clean()
        if data.get("mode") == self.DISCOUNT and not data.get("discount"):
            self.add_error("discount", "Vul in hoeveel procent korting.")
        if data.get("ticket_type") and data.get("count") and data["ticket_type"].price * data["count"] > MAX_AMOUNT:
            self.add_error("count", "Dit bedrag is te groot voor één regel. Verdeel het over meer regels.")
        return data

    def values(self):
        """Wat er op de regel komt te staan."""
        data = self.cleaned_data
        discount = {self.NORMAL: 0, self.FREE: 100}.get(data["mode"], data.get("discount") or 0)
        return services.ticket_line_values(data["ticket_type"], data["count"], discount)


class TicketTypeForm(forms.ModelForm):
    class Meta:
        model = TicketType
        formfield_callback = _money
        fields = ["name", "price", "position", "active"]

    def __init__(self, *args, edition=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.edition = edition or getattr(self.instance, "edition", None)

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        clash = TicketType.objects.filter(edition=self.edition, name__iexact=name).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("Deze ticketsoort staat er al.")
        return name


class LineEditForm(forms.ModelForm):
    class Meta:
        model = DealLine
        formfield_callback = _money
        # Vrijkaarten staan bij de deal onder Tickets, niet per regel.
        fields = ["description", "quantity", "unit_price"]

    def clean_description(self):
        return " ".join(self.cleaned_data["description"].split())


class FreeTicketForm(forms.ModelForm):
    """Een regel op de vrijkaartenlijst, met per ticketsoort het aantal.

    Een regel die uit een deal komt volgt de deal: naam, aantal en categorie
    liggen daar vast. De verdeling over de ticketsoorten is hier wel te zetten."""

    class Meta:
        model = FreeTicket
        fields = ["category", "name", "count", "handed_out", "note"]

    def __init__(self, *args, kinds=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.kinds = list(kinds)
        self.from_deal = bool(self.instance.pk and self.instance.deal_id)
        if self.from_deal:
            for name in ("category", "name", "count"):
                del self.fields[name]
        else:
            # Sponsoring komt uit de deals; met de hand voeg je die niet toe.
            self.fields["category"].choices = [
                choice
                for choice in FreeTicket.Category.choices
                if choice[0] != FreeTicket.Category.SPONSOR
                or self.instance.category == FreeTicket.Category.SPONSOR
            ]
        current = {}
        if self.instance.pk:
            current = {item.ticket_type_id: item.count for item in self.instance.types.all()}
        for kind in self.kinds:
            self.fields[f"type_{kind.pk}"] = forms.IntegerField(
                label=f"Waarvan {kind.name}",
                min_value=0,
                max_value=2000,
                required=False,
                initial=current.get(kind.pk) or None,
            )
        # Het vinkje en de notitie onderaan, na de soorten.
        for name in ("handed_out", "note"):
            self.fields[name] = self.fields.pop(name)

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def type_counts(self):
        return {kind.pk: self.cleaned_data.get(f"type_{kind.pk}") or 0 for kind in self.kinds}

    def clean(self):
        cleaned = super().clean()
        total = self.instance.count if self.from_deal else cleaned.get("count")
        if total is not None and sum(self.type_counts().values()) > total:
            raise forms.ValidationError(
                f"Over de ticketsoorten zijn meer kaarten verdeeld dan het aantal ({total})."
            )
        return cleaned


class ConfigForm(forms.ModelForm):
    # Versturen aanzetten is de stap waarna een factuur echt de deur uit kan.
    # Een sessie die open is blijven staan is daarvoor niet genoeg: het vraagt
    # het wachtwoord van de beheerder zelf.
    password = forms.CharField(
        label="Je wachtwoord",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
        help_text="Alleen nodig om versturen vanuit de app aan te zetten.",
    )

    class Meta:
        model = Config
        fields = ["sending_enabled", "invoice_mode"]
        widgets = {"invoice_mode": forms.RadioSelect}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.was_enabled = bool(self.instance.sending_enabled)
        self.password_refused = False

    def clean(self):
        data = super().clean()
        if data.get("sending_enabled") and not self.was_enabled:
            password = data.get("password") or ""
            # Dezelfde rem als op inloggen: een sessie die open is blijven
            # staan mag hier het wachtwoord niet kunnen raden.
            allowed = self.user is not None and rate_limits.hit(
                rate_limits.LOGIN_ACCOUNT, "versturen:" + rate_limits.account_identity(self.user.get_username())
            )[0]
            if not allowed:
                self.password_refused = True
                self.add_error("password", "Te vaak geprobeerd. Probeer het over een kwartier opnieuw.")
            elif not self.user.has_usable_password() or not self.user.check_password(password):
                self.password_refused = True
                self.add_error("password", "Vul je eigen wachtwoord in om versturen vanuit de app aan te zetten.")
        if data.get("invoice_mode") == Config.InvoiceMode.SEND and not data.get("sending_enabled"):
            self.add_error(
                "invoice_mode",
                "Vanzelf versturen kan alleen als versturen vanuit de app aan staat.",
            )
        return data
