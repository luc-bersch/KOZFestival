from decimal import Decimal

from django import forms
from django.core.validators import MaxLengthValidator
from django.db.models import Q

from festival.forms import TIME
from festival.limits import MAX_TEXT
from festival.models import EventDay

from . import menu
from .models import ActListing, DayInfo, Farewell, InfoBlock, LostReport, MenuItem, Poi, Stage

IMAGE_ACCEPT = "image/jpeg,image/png,image/webp"


def show_days(edition):
    return EventDay.objects.filter(edition=edition, kind=EventDay.Kind.SHOW)


class StageForm(forms.ModelForm):
    class Meta:
        model = Stage
        fields = ["name", "color", "poi", "position"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Mainstage"}),
            "color": forms.TextInput(attrs={"type": "color"}),
            "position": forms.NumberInput(attrs={"min": 0, "max": 99, "inputmode": "numeric"}),
        }

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.edition = edition
        self.fields["poi"].queryset = Poi.objects.filter(edition=edition)
        self.fields["poi"].empty_label = "Nog niet op de kaart"

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        clash = Stage.objects.filter(edition=self.edition, name__iexact=name)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("Er is al een podium met deze naam.")
        return name


# Waar de knop Luisteren heen mag: alleen de diensten zelf, nooit een
# willekeurig adres dat iemand in het beheer plakt.
LISTEN_HOSTS = {
    "open.spotify.com", "spotify.link",
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be",
}


def photo_fields(label="Foto"):
    return (
        forms.FileField(
            label=label,
            required=False,
            widget=forms.ClearableFileInput(attrs={"accept": IMAGE_ACCEPT}),
            help_text="JPG, PNG of WebP. Wordt verkleind opgeslagen.",
        ),
        forms.BooleanField(label="Foto weghalen", required=False),
    )


class DayInfoForm(forms.ModelForm):
    photo, remove_photo = photo_fields("Sfeerfoto")

    field_order = ["title", "opens", "closes", "photo", "remove_photo", "published"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["photo"].help_text = (
            "Niet verplicht. Staat op het kaartje van de dag en groot bovenaan Nu als het die dag is "
            "of de eerstvolgende. Liggend, zonder tekst erin. JPG, PNG of WebP."
        )
        if not self.instance.image_hash:
            del self.fields["remove_photo"]

    class Meta:
        model = DayInfo
        fields = ["title", "opens", "closes", "published"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld KOZ Kids"}),
            "opens": forms.TimeInput(**TIME),
            "closes": forms.TimeInput(**TIME),
        }


class _ActTimesMixin:
    """De velden die bij Bands horen maar hier ook in te vullen zijn, zodat
    de timetable op één scherm te maken is."""

    def _setup_act_fields(self, edition):
        self.fields["event_day"].queryset = show_days(edition)
        self.fields["event_day"].empty_label = "Nog geen dag"
        self.fields["stage"].queryset = Stage.objects.filter(edition=edition)
        self.fields["stage"].empty_label = "Nog geen podium"


class ActAddForm(_ActTimesMixin, forms.Form):
    """Een nieuwe act, meteen met zijn plek in de timetable. De act staat
    daarna ook bij Bands, waar de rider en de contactgegevens bij komen."""

    name = forms.CharField(
        label="Naam",
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Naam van de band of artiest"}),
    )
    event_day = forms.ModelChoiceField(label="Dag", queryset=EventDay.objects.none(), required=False)
    stage = forms.ModelChoiceField(label="Podium", queryset=Stage.objects.none(), required=False)
    start_time = forms.TimeField(label="Begin", required=False, widget=forms.TimeInput(**TIME))
    end_time = forms.TimeField(label="Einde", required=False, widget=forms.TimeInput(**TIME))

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self._setup_act_fields(edition)

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class ListingForm(_ActTimesMixin, forms.ModelForm):
    name = forms.CharField(label="Naam", max_length=120)
    event_day = forms.ModelChoiceField(label="Dag", queryset=EventDay.objects.none(), required=False)
    start_time = forms.TimeField(label="Begin", required=False, widget=forms.TimeInput(**TIME))
    end_time = forms.TimeField(label="Einde", required=False, widget=forms.TimeInput(**TIME))
    photo = forms.FileField(
        label="Foto",
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": IMAGE_ACCEPT}),
        help_text="JPG, PNG of WebP. Wordt verkleind opgeslagen.",
    )
    remove_photo = forms.BooleanField(label="Foto weghalen", required=False)

    field_order = [
        "name", "event_day", "stage", "start_time", "end_time",
        "tribute_of", "description", "listen_url", "photo", "remove_photo", "published",
    ]

    class Meta:
        model = ActListing
        fields = ["stage", "tribute_of", "description", "listen_url", "published"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4, "maxlength": MAX_TEXT})}

    def __init__(self, *args, act, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["listen_url"].assume_scheme = "https"
        self.act = act
        self._setup_act_fields(act.edition)
        if act.event_day_id:
            # Een act die bij Bands op een andere dag staat (bijvoorbeeld een
            # opbouwdag) houdt die dag tot iemand hem hier verplaatst.
            self.fields["event_day"].queryset = EventDay.objects.filter(
                Q(pk=act.event_day_id) | Q(edition=act.edition, kind=EventDay.Kind.SHOW)
            )
        self.fields["description"].validators.append(MaxLengthValidator(MAX_TEXT))
        # Ook bij een ingevuld formulier: ``changed_data`` vergelijkt hiermee,
        # en het auditlog noemt alleen wat echt veranderde.
        for name in ("name", "event_day", "start_time", "end_time"):
            self.initial[name] = getattr(act, name)
        if self.instance.stage_id is None and act.stage:
            # Nog geen podium in de timetable: neem dat van Bands over, zodat
            # opslaan het daar niet leegmaakt.
            stage = Stage.objects.filter(edition=act.edition, name__iexact=act.stage.strip()).first()
            if stage is not None:
                self.initial["stage"] = stage.pk
        if not self.instance.image_hash:
            del self.fields["remove_photo"]

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean(self):
        data = super().clean()
        if data.get("published") and not (data.get("event_day") and data.get("start_time")):
            self.add_error(
                "published",
                "Zichtbaar maken kan pas als de dag en de begintijd zijn ingevuld.",
            )
        return data

    def clean_listen_url(self):
        from urllib.parse import urlsplit

        url = self.cleaned_data.get("listen_url", "").strip()
        if not url:
            return ""
        parts = urlsplit(url)
        # Niets waar een browser een ander adres in leest dan wij: geen
        # naam@, geen poort, geen backslash of spatie.
        odd = "@" in parts.netloc or ":" in parts.netloc or "\\" in url or any(c.isspace() for c in url)
        if odd or parts.scheme != "https" or (parts.hostname or "").lower() not in LISTEN_HOSTS:
            raise forms.ValidationError("Plak een link van Spotify of YouTube die met https:// begint.")
        return url

    def save_act(self):
        """Schrijft naam, dag, tijden en podium terug naar de act van Bands.
        Het podium staat daar als naam; geen podium hier is daar ook leeg
        (``bezoekers/signals.py`` houdt het andersom gelijk)."""
        act = self.act
        data = self.cleaned_data
        act.name = data["name"]
        act.event_day = data["event_day"]
        act.start_time = data["start_time"]
        act.end_time = data["end_time"]
        act.stage = data["stage"].name if data.get("stage") else ""
        act.save(update_fields=["name", "event_day", "start_time", "end_time", "stage"])
        return act


class MapForm(forms.Form):
    image = forms.FileField(
        label="Plattegrond",
        widget=forms.ClearableFileInput(attrs={"accept": IMAGE_ACCEPT}),
        help_text="JPG, PNG of WebP, hoogstens 12 MB. De punten blijven op hun plek staan.",
    )


class PoiImportForm(forms.Form):
    """Een lijst punten in één keer, als JSON: ``[{"name": .., "category": ..,
    "x": .., "y": ..}, ...]`` met x en y als percentage van de kaart. Bedoeld
    voor de punten die uit de terreintekening komen."""

    MAX_BYTES = 200_000

    file = forms.FileField(
        label="Bestand met punten",
        widget=forms.ClearableFileInput(attrs={"accept": "application/json,.json"}),
        help_text="Een .json-bestand. Punten die er al staan worden overgeslagen.",
    )

    def clean_file(self):
        import json

        upload = self.cleaned_data["file"]
        if upload.size > self.MAX_BYTES:
            raise forms.ValidationError("Het bestand is te groot.")
        try:
            rows = json.loads(upload.read().decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise forms.ValidationError("Dit is geen geldig JSON-bestand.") from exc
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise forms.ValidationError("Het bestand moet een lijst met punten zijn.")
        if not rows:
            raise forms.ValidationError("Er staan geen punten in het bestand.")
        points = []
        for number, row in enumerate(rows, start=1):
            # Elk punt gaat door hetzelfde formulier als een met de hand
            # ingevoerd punt; alleen de bekende velden tellen.
            form = PoiForm(
                {
                    "name": row.get("name", ""),
                    "category": row.get("category", ""),
                    "x": row.get("x", ""),
                    "y": row.get("y", ""),
                    "description": row.get("description", ""),
                    "active": "on",
                }
            )
            if not form.is_valid():
                field, errors = next(iter(form.errors.items()))
                raise forms.ValidationError(
                    f"Punt {number} klopt niet ({form.fields[field].label}): {errors[0]}"
                )
            points.append(form.cleaned_data)
        return points


class PoiForm(forms.ModelForm):
    class Meta:
        model = Poi
        fields = ["name", "category", "x", "y", "description", "active"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld EHBO"}),
            "x": forms.NumberInput(attrs={"min": 0, "max": 100, "step": "0.1", "inputmode": "decimal", "data-map-x": ""}),
            "y": forms.NumberInput(attrs={"min": 0, "max": 100, "step": "0.1", "inputmode": "decimal", "data-map-y": ""}),
            "description": forms.TextInput(),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()



class InfoBlockForm(forms.ModelForm):
    class Meta:
        model = InfoBlock
        fields = ["kind", "title", "body", "position", "published"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Munten en betalen"}),
            "body": forms.Textarea(attrs={"rows": 8, "maxlength": 3000}),
            "position": forms.NumberInput(attrs={"min": 0, "max": 99, "inputmode": "numeric"}),
        }
        help_texts = {
            "body": "Platte tekst. Een witregel begint een nieuwe alinea; een regel die met '- ' begint wordt een opsomming.",
        }

    def clean_body(self):
        body = self.cleaned_data["body"].replace("\r\n", "\n").strip()
        if len(body) > 3000:
            raise forms.ValidationError("Hoogstens 3000 tekens.")
        return body


class MessageForm(forms.Form):
    """Een pushbericht voor bezoekers. Leeg tijdstip: meteen."""

    title = forms.CharField(label="Kop", max_length=60, widget=forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Regen op komst"}))
    body = forms.CharField(
        label="Tekst", max_length=180, widget=forms.Textarea(attrs={"rows": 3, "maxlength": 180})
    )
    day = forms.ModelChoiceField(label="Voor", queryset=EventDay.objects.none(), required=False, empty_label="Iedereen")
    send_at = forms.DateTimeField(
        label="Versturen om",
        required=False,
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        help_text="Leeg laten: meteen (binnen een halve minuut).",
    )

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        from .content import visible_days

        self.fields["day"].queryset = visible_days(edition)
        self.fields["day"].label_from_instance = lambda day: day.visitor_info.title or day.name

    def clean_send_at(self):
        from django.utils import timezone

        value = self.cleaned_data.get("send_at")
        if value and value < timezone.now() - timezone.timedelta(minutes=1):
            raise forms.ValidationError("Dat tijdstip is al voorbij.")
        return value


def _https(form):
    """Een adres zonder https:// ervoor krijgt https://, niet http://."""
    for field in form.fields.values():
        if isinstance(field, forms.URLField):
            field.assume_scheme = "https"


class FarewellForm(forms.ModelForm):
    """Het bedankscherm na het festival en de mini-enquête (bezoekers/survey.py)."""

    picture = forms.FileField(
        label="Foto",
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": IMAGE_ACCEPT}),
        help_text="Een vette foto van dit jaar. JPG, PNG of WebP; wordt verkleind opgeslagen.",
    )
    remove_picture = forms.BooleanField(label="Foto weghalen", required=False)

    class Meta:
        model = Farewell
        fields = [
            "title", "body", "picture", "remove_picture", "presale_url", "volunteer_url", "newsletter_url",
            "next_date", "survey_open", "survey_top", "survey_missed",
        ]
        widgets = {
            "body": forms.Textarea(attrs={"rows": 3}),
            "next_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "survey_top": forms.Textarea(attrs={"rows": 7}),
            "survey_missed": forms.Textarea(attrs={"rows": 7}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _https(self)
        if not self.instance.photo_hash:
            del self.fields["remove_picture"]

    def _web(self, name):
        url = self.cleaned_data.get(name, "")
        if url and not url.startswith(("https://", "http://")):
            raise forms.ValidationError("Geef een webadres dat met https:// begint.")
        return url

    def clean_presale_url(self):
        return self._web("presale_url")

    def clean_volunteer_url(self):
        return self._web("volunteer_url")

    def clean_newsletter_url(self):
        return self._web("newsletter_url")

    def _options(self, name):
        from .survey import MAX_OPTIONS, options

        text = self.cleaned_data.get(name, "")
        if len([line for line in text.splitlines() if line.strip()]) > MAX_OPTIONS:
            raise forms.ValidationError(f"Hooguit {MAX_OPTIONS} keuzes.")
        if self.cleaned_data.get("survey_open", True) and not options(text):
            raise forms.ValidationError("Zet er minstens één keuze in.")
        return "\n".join(options(text))

    def clean_survey_top(self):
        return self._options("survey_top")

    def clean_survey_missed(self):
        return self._options("survey_missed")


class CoinField(forms.DecimalField):
    """Een prijs in munten. Een komma mag ook: 2,5 is twee en een halve munt."""

    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip().replace(",", ".")
        value = super().to_python(value)
        # 2,50 is gewoon 2,5: de nul achteraan is geen tweede decimaal.
        if value is not None and value.is_finite() and value == value.quantize(Decimal("0.1")):
            value = value.quantize(Decimal("0.1"))
        return value


class MenuItemForm(forms.ModelForm):
    price = CoinField(
        label="Prijs in munten",
        required=False,
        min_value=0,
        max_value=99,
        max_digits=4,
        decimal_places=1,
        error_messages={
            "invalid": "Vul een getal in, bijvoorbeeld 2 of 2,5.",
            "max_decimal_places": "Gebruik hele of halve munten, bijvoorbeeld 2 of 2,5.",
            "max_digits": "Gebruik hele of halve munten, bijvoorbeeld 2 of 2,5.",
            "max_whole_digits": "Dat is te veel: hoogstens 99 munten.",
        },
        widget=forms.TextInput(attrs={"inputmode": "decimal", "placeholder": "Bijvoorbeeld 2,5"}),
        help_text="Leeg als de prijs nog niet bekend is.",
    )

    class Meta:
        model = MenuItem
        fields = ["name", "price", "note", "vegetarian", "alcohol_free"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Friet met mayonaise"}),
            "note": forms.TextInput(),
        }

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean_note(self):
        return " ".join(self.cleaned_data["note"].split())


class MenuItemEditForm(MenuItemForm):
    class Meta(MenuItemForm.Meta):
        fields = [*MenuItemForm.Meta.fields, "position"]
        widgets = {
            **MenuItemForm.Meta.widgets,
            "position": forms.NumberInput(attrs={"min": 0, "max": 999, "inputmode": "numeric"}),
        }
        help_texts = {"position": "Een lager getal staat hoger op de kaart."}


class MenuUploadForm(forms.Form):
    file = forms.FileField(
        label="Menukaart",
        widget=forms.ClearableFileInput(attrs={"accept": menu.ACCEPT}),
        help_text="Een pdf, een foto van de kaart, of een lijst uit Excel.",
    )


class LostNoteForm(forms.ModelForm):
    class Meta:
        model = LostReport
        fields = ["note"]
        widgets = {"note": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld: ligt bij de info-balie"})}


class LostReportForm(forms.ModelForm):
    """Een melding die de organisatie zelf noteert, bijvoorbeeld iets wat bij
    de bar is afgegeven."""

    class Meta:
        model = LostReport
        fields = ["kind", "what", "where", "when", "name", "contact"]
        widgets = {
            "kind": forms.RadioSelect,
            "what": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld zwarte portemonnee"}),
            "where": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld bij de Mainstage"}),
            "when": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld vrijdag rond 22:00"}),
        }
        labels = {"name": "Naam (mag leeg)", "contact": "Telefoon of e-mail (mag leeg)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = LostReport.Kind.choices
        self.fields["kind"].initial = LostReport.Kind.FOUND
