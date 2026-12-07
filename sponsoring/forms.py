"""De formulieren van sponsoring en vrijkaarten."""

import re
from decimal import Decimal

from django import forms
from django.core.validators import MaxLengthValidator

from festival.limits import MAX_TEXT

from .models import MAX_AMOUNT, AppLogo, Config, Deal, DealLine, FreeTicket, Package, Relation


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
            "benefits", "note", "app_logo", "active",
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

    def clean_app_logo(self):
        return self.cleaned_data.get("app_logo") or AppLogo.NONE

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
        help_text="JPG, PNG of WebP. Een doorzichtige achtergrond wordt wit. Dit logo staat in de bezoekersapp.",
    )
    remove_picture = forms.BooleanField(label="Logo weghalen", required=False)

    class Meta:
        model = Relation
        fields = ["contact_person", "email", "website", "picture", "remove_picture", "note"]
        widgets = {
            "email": forms.EmailInput(attrs={"autocomplete": "off"}),
            "note": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["note"].validators.append(MaxLengthValidator(MAX_TEXT))
        # Een adres zonder https:// ervoor krijgt https://, niet http://.
        self.fields["website"].assume_scheme = "https"
        if not self.instance.logo_hash:
            del self.fields["remove_picture"]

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
    """Een nieuwe deal: wie, en (als je wilt) meteen het eerste pakket."""

    relation = forms.ModelChoiceField(
        label="Sponsor", queryset=Relation.objects.none(), empty_label="Kies een relatie"
    )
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
        taken = Deal.objects.filter(edition=edition).values("relation_id")
        self.fields["relation"].queryset = Relation.objects.exclude(pk__in=taken)
        self.fields["package"].queryset = Package.objects.filter(edition=edition, active=True)


class DealEditForm(forms.ModelForm):
    class Meta:
        model = Deal
        fields = ["agreed_on", "free_tickets_override", "logo_received", "app_logo", "note"]
        widgets = {
            "agreed_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "note": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["note"].validators.append(MaxLengthValidator(MAX_TEXT))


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
    free_tickets = forms.IntegerField(
        label="Vrijkaarten", min_value=0, max_value=2000, initial=0, required=False
    )

    def clean_description(self):
        return " ".join(self.cleaned_data["description"].split())

    def clean_free_tickets(self):
        return self.cleaned_data["free_tickets"] or 0


class TicketLineForm(forms.Form):
    """Tickets die een sponsor erbij koopt: komen op de factuur tegen 9% btw
    en zijn geen vrijkaarten."""

    description = forms.CharField(label="Omschrijving", max_length=200, initial="Entreetickets")
    quantity = forms.IntegerField(label="Aantal tickets", min_value=1, max_value=5000)
    unit_price = MoneyField(label="Prijs per ticket excl. btw")

    def clean_description(self):
        return " ".join(self.cleaned_data["description"].split())


class LineEditForm(forms.ModelForm):
    class Meta:
        model = DealLine
        formfield_callback = _money
        fields = ["description", "quantity", "unit_price", "free_tickets"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.kind == DealLine.Kind.TICKETS:
            # Bijgekochte tickets zijn geen vrijkaarten.
            del self.fields["free_tickets"]

    def clean_description(self):
        return " ".join(self.cleaned_data["description"].split())


class FreeTicketForm(forms.ModelForm):
    """Een regel op de vrijkaartenlijst, met per showdag het aantal.

    Een regel die uit een deal komt volgt de deal: naam, aantal en categorie
    liggen daar vast. De verdeling over de dagen is hier wel te zetten."""

    class Meta:
        model = FreeTicket
        fields = ["category", "name", "count", "handed_out", "note"]

    def __init__(self, *args, days=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.days = list(days)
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
            current = {item.day_id: item.count for item in self.instance.days.all()}
        for day in self.days:
            self.fields[f"day_{day.pk}"] = forms.IntegerField(
                label=f"Waarvan voor {day.name}",
                min_value=0,
                max_value=2000,
                required=False,
                initial=current.get(day.pk) or None,
            )
        # Het vinkje en de notitie onderaan, na de dagen.
        for name in ("handed_out", "note"):
            self.fields[name] = self.fields.pop(name)

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def day_counts(self):
        return {day.pk: self.cleaned_data.get(f"day_{day.pk}") or 0 for day in self.days}

    def clean(self):
        cleaned = super().clean()
        total = self.instance.count if self.from_deal else cleaned.get("count")
        if total is not None and sum(self.day_counts().values()) > total:
            raise forms.ValidationError(
                f"Over de dagen zijn meer kaarten verdeeld dan het aantal ({total})."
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
            if self.user is None or not self.user.has_usable_password() or not self.user.check_password(password):
                self.password_refused = True
                self.add_error("password", "Vul je eigen wachtwoord in om versturen vanuit de app aan te zetten.")
        if data.get("invoice_mode") == Config.InvoiceMode.SEND and not data.get("sending_enabled"):
            self.add_error(
                "invoice_mode",
                "Vanzelf versturen kan alleen als versturen vanuit de app aan staat.",
            )
        return data
