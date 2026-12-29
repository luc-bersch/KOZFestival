from datetime import timedelta

from django import forms
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.validators import (
    MaxLengthValidator,
    MaxValueValidator,
    MinValueValidator,
    RegexValidator,
    URLValidator,
)
from django.db.models import F, Q
from django.utils import timezone

from .access import band_users, build_users, media_users, org_users
from .limits import MAX_TEXT
from .models import (
    Meeting,
    Act,
    Activity,
    BuildItem,
    BuildList,
    Category,
    Contact,
    Decision,
    Edition,
    EventDay,
    Phase,
    PrintItem,
    RiderKind,
    RunItem,
    Subtask,
    Task,
    TaskList,
)

DATE = {"format": "%Y-%m-%d", "attrs": {"type": "date"}}


def keeping(users, current):
    """De kiesbare accounts, plus wie er nu al gekozen is. Zo blijft iemand
    staan die de module intussen kwijt is, en verdwijnt die niet stilletjes
    bij het opslaan."""
    if not current:
        return users
    return (
        get_user_model()
        .objects.filter(Q(pk__in=users.values("pk")) | Q(pk=current))
        .order_by("full_name", "username")
    )


class _EditionScopedForm(forms.ModelForm):
    """Beperkt de keuzes voor eventdag en categorie tot wat bij de editie hoort
    en nog in gebruik is; een al gekozen waarde blijft kiesbaar."""

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.edition = edition
        self.fields["event_day"].queryset = EventDay.objects.filter(edition=edition)
        self.fields["event_day"].empty_label = "Geen bepaalde dag"
        current = self.instance.category_id if self.instance.pk else None
        self.fields["category"].queryset = self.categories().filter(
            Q(active=True) | Q(pk=current)
        )
        self.fields["category"].empty_label = "Geen categorie"
        # Lange teksten begrenzen, ook als iemand het formulier omzeilt.
        for name in ("description", "text"):
            if name in self.fields:
                self.fields[name].validators.append(MaxLengthValidator(MAX_TEXT))


    def categories(self):
        """Welke categorieën dit formulier aanbiedt. Standaard alleen de
        algemene; categorieën van een takenlijst horen bij taken."""
        return Category.objects.filter(task_list__isnull=True)


class TaskForm(_EditionScopedForm):
    class Meta:
        model = Task
        fields = [
            "title", "phase", "task_list", "category", "assignee", "contact", "due_date", "priority",
            "event_day", "yearly", "description",
        ]
        widgets = {
            "due_date": forms.DateInput(**DATE),
            "description": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current = self.instance.assignee_id if self.instance.pk else None
        users = org_users()
        users = keeping(users, current)
        self.fields["assignee"].queryset = users
        self.fields["assignee"].empty_label = "Nog niemand"
        self.fields["contact"].queryset = Contact.objects.order_by("name")
        self.fields["contact"].empty_label = "Geen"
        self.fields["task_list"].empty_label = "Geen lijst"
        # Wie het niet kiest (snel toevoegen, een oud formulier), houdt wat er
        # al stond: een nieuwe taak is van vooraf.
        self.fields["phase"].required = False
        self.fields["category"].label_from_instance = lambda category: (
            f"{category.task_list} · {category.name}" if category.task_list_id else category.name
        )
        self.fields["category"].help_text = (
            "Kies je een categorie van een lijst, dan komt de taak vanzelf in die lijst."
        )

    def categories(self):
        # Algemene categorieën eerst, dan per lijst.
        return Category.objects.select_related("task_list").order_by(
            F("task_list__position").asc(nulls_first=True), "task_list__name", "position", "name"
        )

    def clean(self):
        data = super().clean()
        if not data.get("phase"):
            data["phase"] = self.instance.phase or Phase.BEFORE
        category = data.get("category")
        # De categorie bepaalt de lijst: zo kan een taak nooit in lijst A staan
        # met een categorie van lijst B.
        if category is not None and category.task_list_id:
            data["task_list"] = category.task_list
        if data.get("phase") == Phase.AFTER:
            # Lijsten delen de actielijst van vooraf in; na afloop is één lijst.
            data["task_list"] = None
            if category is not None and category.task_list_id:
                data["category"] = None
        return data


class SubtaskForm(forms.ModelForm):
    class Meta:
        model = Subtask
        fields = ["title"]
        widgets = {"title": forms.TextInput(attrs={"placeholder": "Stap toevoegen"})}


class CommentForm(forms.Form):
    text = forms.CharField(
        label="Reactie",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Schrijf een reactie"}),
    )

    def clean_text(self):
        return self.cleaned_data["text"].strip()


class DecisionForm(_EditionScopedForm):
    class Meta:
        model = Decision
        fields = ["title", "text", "decided_on", "event_day", "category"]
        widgets = {
            "decided_on": forms.DateInput(**DATE),
            "text": forms.Textarea(attrs={"rows": 4, "maxlength": MAX_TEXT}),
        }


class EditionForm(forms.ModelForm):
    class Meta:
        model = Edition
        fields = ["name", "is_current"]


class EventDayForm(forms.ModelForm):
    class Meta:
        model = EventDay
        fields = ["name", "date", "kind"]
        widgets = {"date": forms.DateInput(**DATE)}

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.edition = edition

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        clash = EventDay.objects.filter(
            edition=self.instance.edition, name__iexact=name
        ).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("Deze editie heeft al een dag met die naam.")
        return name


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name", "active"]

    def clean_name(self):
        return unique_category_name(self.cleaned_data["name"], self.instance)


def unique_category_name(name, instance):
    """Een categorienaam die binnen zijn lijst (of binnen de algemene) nog
    niet bestaat; hoofdletters maken niet uit."""
    name = " ".join(name.split())
    clash = Category.objects.filter(
        task_list_id=instance.task_list_id, name__iexact=name
    ).exclude(pk=instance.pk)
    if clash.exists():
        raise forms.ValidationError("Deze categorie bestaat hier al.")
    return name


class TaskListForm(forms.ModelForm):
    class Meta:
        model = TaskList
        fields = ["name", "description"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Sponsoring"}),
            "description": forms.TextInput(attrs={"placeholder": "Kort, voor wie de lijst niet kent"}),
        }

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if TaskList.objects.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Er is al een lijst met deze naam.")
        return name


class ListCategoryForm(forms.ModelForm):
    """Een categorie binnen één takenlijst."""

    class Meta:
        model = Category
        fields = ["name"]
        widgets = {"name": forms.TextInput(attrs={"placeholder": "Categorie toevoegen"})}

    def __init__(self, *args, task_list, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.task_list = task_list

    def clean_name(self):
        return unique_category_name(self.cleaned_data["name"], self.instance)


class BuildListForm(forms.ModelForm):
    class Meta:
        model = BuildList
        fields = ["title", "kind", "event_day", "lead", "yearly", "description"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Mainstage of Entree"}),
            "description": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["event_day"].queryset = EventDay.objects.filter(edition=edition)
        self.fields["event_day"].empty_label = "Geen bepaalde dag"
        self.fields["event_day"].label = "Dag"
        self.fields["kind"].required = False
        current = self.instance.lead_id if self.instance.pk else None
        users = build_users()
        users = keeping(users, current)
        self.fields["lead"].queryset = users
        self.fields["lead"].empty_label = "Niemand"
        self.fields["description"].validators.append(MaxLengthValidator(MAX_TEXT))

    def clean_kind(self):
        return self.cleaned_data.get("kind") or self.instance.kind or BuildList.Kind.BUILD


class BuildItemForm(forms.ModelForm):
    class Meta:
        model = BuildItem
        fields = ["kind", "text", "amount", "note"]
        widgets = {
            "kind": forms.RadioSelect,
            "text": forms.TextInput(attrs={"placeholder": "Wat"}),
            "amount": forms.TextInput(attrs={"placeholder": "Hoeveel, bv. 12 stuks"}),
            "note": forms.TextInput(attrs={"placeholder": "Opmerking, bv. waar het ligt"}),
        }

    def clean_text(self):
        return self.cleaned_data["text"].strip()


TIME = {"format": "%H:%M", "attrs": {"type": "time"}}


class ActForm(forms.ModelForm):
    class Meta:
        model = Act
        fields = [
            "name", "event_day", "stage", "arrival_time", "start_time", "end_time",
            "people", "contact_name", "contact_phone", "host", "description",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Naam van de band of artiest"}),
            "stage": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Mainstage"}),
            "arrival_time": forms.TimeInput(**TIME),
            "start_time": forms.TimeInput(**TIME),
            "end_time": forms.TimeInput(**TIME),
            "people": forms.NumberInput(attrs={"min": 1, "max": 200, "inputmode": "numeric"}),
            "contact_phone": forms.TextInput(attrs={"type": "tel", "autocomplete": "off"}),
            "description": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["event_day"].queryset = EventDay.objects.filter(edition=edition)
        self.fields["event_day"].empty_label = "Nog geen dag"
        current = self.instance.host_id if self.instance.pk else None
        users = band_users()
        users = keeping(users, current)
        self.fields["host"].queryset = users
        self.fields["host"].empty_label = "Niemand"
        self.fields["description"].validators.append(MaxLengthValidator(MAX_TEXT))
        self.fields["contact_phone"].validators.append(PHONE)
        self._stage_choices(edition)

    def _stage_choices(self, edition):
        """Staan er podia in de bezoekersapp, dan kies je daaruit: zo is het
        podium bij Bands en in de timetable hetzelfde (S10)."""
        stages = apps.get_model("bezoekers", "Stage")
        names = list(stages.objects.filter(edition=edition).order_by("position", "name").values_list("name", flat=True))
        if not names:
            return
        current = self.instance.stage if self.instance.pk else ""
        if current and current.lower() not in {name.lower() for name in names}:
            names.append(current)
        else:
            current = next((name for name in names if name.lower() == current.lower()), current)
            self.initial["stage"] = current
        self.fields["stage"] = forms.ChoiceField(
            label=self.fields["stage"].label,
            required=False,
            choices=[("", "Nog geen podium"), *[(name, name) for name in names]],
            help_text="De podia uit de bezoekersapp. Een wijziging komt ook in de timetable.",
        )

    def clean_name(self):
        return self.cleaned_data["name"].strip()


SHOT_FIELDS = ("priority", "photographer", "photographer_name")


class RunItemForm(forms.ModelForm):
    class Meta:
        model = RunItem
        fields = [
            "event_day", "kind", "start_time", "end_time", "title", "location", "owner",
            "priority", "photographer", "photographer_name", "note",
        ]
        widgets = {
            "photographer_name": forms.TextInput(attrs={"placeholder": "Naam"}),
            "start_time": forms.TimeInput(**TIME),
            "end_time": forms.TimeInput(**TIME),
            "title": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Terrein open"}),
            "location": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Entree"}),
            "note": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["event_day"].queryset = EventDay.objects.filter(edition=edition)
        self.fields["event_day"].empty_label = None
        current = self.instance.owner_id if self.instance.pk else None
        users = org_users()
        users = keeping(users, current)
        self.fields["owner"].queryset = users
        self.fields["owner"].empty_label = "Niemand in het bijzonder"
        self.fields["note"].validators.append(MaxLengthValidator(MAX_TEXT))
        self.fields["kind"].required = False
        self.fields["kind"].help_text = (
            "Programma en shots staan ook in het draaiboek. Bij een shot kies je na het opslaan"
            " de prioriteit en de fotograaf."
        )
        # Prioriteit en fotograaf horen alleen bij een shot.
        kind = self.instance.kind if self.instance.pk else self.initial.get("kind")
        if kind != RunItem.Kind.SHOT:
            for name in SHOT_FIELDS:
                del self.fields[name]
        else:
            current = self.instance.photographer_id if self.instance.pk else None
            self.fields["photographer"].queryset = keeping(media_users(), current)
            self.fields["photographer"].empty_label = "Nog niemand"
            self.fields["priority"].required = False
            self.fields["owner"].label = "Wie van de organisatie"
            self.fields["photographer_name"].help_text = (
                "Alleen als de fotograaf geen account heeft. Kies je hierboven een account, dan vervalt deze naam."
            )

    def clean_kind(self):
        return self.cleaned_data.get("kind") or RunItem.Kind.CREW

    def clean_priority(self):
        return self.cleaned_data.get("priority") or RunItem.Priority.IMPORTANT

    def clean_photographer_name(self):
        return " ".join(self.cleaned_data.get("photographer_name", "").split())

    def clean(self):
        data = super().clean()
        if data.get("kind") != RunItem.Kind.SHOT:
            # Wordt een shot een gewone regel, dan vervalt wat alleen bij een shot hoort.
            self.instance.priority = RunItem.Priority.IMPORTANT
            self.instance.photographer = None
            self.instance.photographer_name = ""
            for name in SHOT_FIELDS:
                data.pop(name, None)
        elif data.get("photographer"):
            # Een account gaat voor een losse naam.
            data["photographer_name"] = ""
        return data

    def save(self, commit=True):
        item = super().save(commit=False)
        # Een andere fotograaf begint met een shot dat nog open staat.
        if self.instance.pk and "photographer" in self.changed_data or "photographer_name" in self.changed_data:
            item.set_done(False, None)
        if commit:
            item.save()
        return item

    def clean_title(self):
        return self.cleaned_data["title"].strip()


class RiderItemForm(forms.Form):
    """Een riderregel. Hij wordt een taak bij de act (views_bands)."""

    kind = forms.ChoiceField(label="Soort", choices=RiderKind.choices, initial=RiderKind.HOSPITALITY)
    text = forms.CharField(
        label="Wat", max_length=110, widget=forms.TextInput(attrs={"placeholder": "Wat"})
    )
    amount = forms.CharField(
        label="Hoeveel",
        max_length=40,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Hoeveel, bv. 2 kratten"}),
    )
    note = forms.CharField(
        label="Opmerking",
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Opmerking, bv. merk of allergie"}),
    )

    def clean_text(self):
        text = " ".join(self.cleaned_data["text"].replace("\x00", "").split())
        if not text:
            raise forms.ValidationError("Vul in wat de band nodig heeft.")
        return text

    def clean_amount(self):
        return " ".join(self.cleaned_data["amount"].replace("\x00", "").split())

    def title(self):
        text, amount = self.cleaned_data["text"], self.cleaned_data["amount"]
        return f"{text} · {amount}" if amount else text


PHONE = RegexValidator(
    r"^\+?[0-9 ()./-]{3,39}$",
    "Vul een telefoonnummer in met alleen cijfers, spaties en eventueel een plus.",
)


def _contact_field(db_field, **kwargs):
    # Wie "voorbeeld.nl" typt, bedoelt https.
    if db_field.name == "website":
        kwargs["assume_scheme"] = "https"
    return db_field.formfield(**kwargs)


class ContactForm(forms.ModelForm):
    class Meta:
        model = Contact
        formfield_callback = _contact_field
        fields = [
            "name", "kind", "label", "role", "person", "phone", "email", "website",
            "on_day", "owner", "note",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld de tentenbouwer"}),
            "label": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Drank of Techniek"}),
            "role": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld tent en vloer"}),
            "phone": forms.TextInput(attrs={"type": "tel", "autocomplete": "off"}),
            "email": forms.EmailInput(attrs={"autocomplete": "off"}),
            "website": forms.URLInput(attrs={"placeholder": "https://"}),
            "note": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current = self.instance.owner_id if self.instance.pk else None
        users = org_users()
        users = keeping(users, current)
        self.fields["owner"].queryset = users
        self.fields["owner"].empty_label = "Niemand in het bijzonder"
        self.fields["phone"].validators.append(PHONE)
        # Een website is een link waar iemand op tikt: alleen gewone webadressen.
        self.fields["website"].validators.append(URLValidator(schemes=["http", "https"]))
        self.fields["note"].validators.append(MaxLengthValidator(MAX_TEXT))

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean_label(self):
        return " ".join(self.cleaned_data["label"].split())

    def clean_phone(self):
        return " ".join(self.cleaned_data["phone"].split())


class ActivityForm(forms.ModelForm):
    announce = forms.BooleanField(
        label="Meld het aan alle vrijwilligers",
        required=False,
        help_text="Ze krijgen een melding in de app en op hun telefoon.",
    )

    class Meta:
        model = Activity
        fields = ["title", "date", "start_time", "end_time", "location", "needed", "description"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Panelen maken"}),
            "date": forms.DateInput(**DATE),
            "start_time": forms.TimeInput(**TIME),
            "end_time": forms.TimeInput(**TIME),
            "location": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld de loods"}),
            "needed": forms.NumberInput(attrs={"min": 1, "max": 200}),
            "description": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["needed"].validators += [MinValueValidator(1), MaxValueValidator(200)]
        self.fields["description"].validators.append(MaxLengthValidator(MAX_TEXT))
        if self.instance.pk:
            # Alleen bij openzetten: een aanpassing meldt het al aan wie meedoet.
            del self.fields["announce"]

    def clean_title(self):
        return " ".join(self.cleaned_data["title"].split())

    def clean_date(self):
        date = self.cleaned_data["date"]
        # Ook bij aanpassen: in het verleden kan niemand zich nog afmelden.
        if date < timezone.localdate() and (not self.instance.pk or "date" in self.changed_data):
            raise forms.ValidationError("Kies een dag vanaf vandaag.")
        return date


class AgendaForm(forms.Form):
    """C14: de agenda voor de volgende vergadering."""

    MAX_AGENDA = 20_000

    title = forms.CharField(label="Onderwerp", max_length=120, initial="Vergadering")
    held_on = forms.DateField(
        label="Datum", widget=forms.DateInput(**DATE), initial=lambda: timezone.localdate() + timedelta(days=7)
    )
    agenda = forms.CharField(
        label="Agenda",
        max_length=MAX_AGENDA,
        widget=forms.Textarea(attrs={"rows": 16, "maxlength": MAX_AGENDA}),
        help_text="Klaargezet uit de open punten, acties en deadlines. Vul aan wat je wilt bespreken.",
    )

    def clean_agenda(self):
        return self.cleaned_data["agenda"].replace("\x00", "").replace("\r\n", "\n").strip()


class MeetingForm(forms.ModelForm):
    class Meta:
        model = Meeting
        fields = ["title", "held_on", "kind", "contact", "summary", "agenda", "transcript"]
        widgets = {
            "held_on": forms.DateInput(**DATE),
            "summary": forms.Textarea(attrs={"rows": 4, "maxlength": Meeting.MAX_SUMMARY}),
            "agenda": forms.Textarea(attrs={"rows": 6, "maxlength": AgendaForm.MAX_AGENDA}),
            "transcript": forms.Textarea(
                attrs={"rows": 10, "maxlength": Meeting.MAX_TEXT, "placeholder": "Plak hier de notulen of de transcriptie"}
            ),
        }
        help_texts = {
            "transcript": "Uit Teams, Zoom, de opname-app van je telefoon of gewoon getypt.",
            "kind": "Een gesprek is een overleg met iemand van buiten, zoals de stagebouwer.",
            "contact": "Met wie het gesprek was. Kies je een contact, dan is het een gesprek en staat het ook bij dat contact.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["contact"].queryset = Contact.objects.order_by("name")
        self.fields["contact"].empty_label = "Geen"
        self.fields["kind"].required = False
        # Een agenda hoort bij een vergadering (Agenda maken).
        if self.instance.pk and self.instance.is_talk and not self.instance.agenda:
            del self.fields["agenda"]

    def clean_kind(self):
        # Een formulier zonder dit veld verandert de soort niet.
        return self.cleaned_data.get("kind") or self.instance.kind or Meeting.Kind.MEETING

    def clean(self):
        data = super().clean()
        # Met een contact erbij is het een gesprek: zo blijven de open punten
        # van de vergadering onder elkaar.
        if data.get("contact"):
            data["kind"] = Meeting.Kind.TALK
        return data

    def clean_summary(self):
        text = self.cleaned_data["summary"].replace("\x00", "").replace("\r\n", "\n").strip()
        if len(text) > Meeting.MAX_SUMMARY:
            raise forms.ValidationError(f"Hoogstens {Meeting.MAX_SUMMARY} tekens.")
        return text

    def clean_agenda(self):
        text = self.cleaned_data.get("agenda", "").replace("\x00", "").replace("\r\n", "\n").strip()
        if len(text) > AgendaForm.MAX_AGENDA:
            raise forms.ValidationError(f"De agenda mag hoogstens {AgendaForm.MAX_AGENDA} tekens zijn.")
        return text

    def clean_transcript(self):
        # Een browser stuurt regeleinden als twee tekens; maxlength telt er één.
        text = self.cleaned_data["transcript"].replace("\x00", "").replace("\r\n", "\n").strip()
        if len(text) > Meeting.MAX_TEXT:
            raise forms.ValidationError(f"Hoogstens {Meeting.MAX_TEXT:,} tekens.".replace(",", "."))
        return text


class OpenPointsForm(forms.ModelForm):
    class Meta:
        model = Meeting
        fields = ["open_points"]
        widgets = {"open_points": forms.Textarea(attrs={"rows": 4, "maxlength": MAX_TEXT})}
        help_texts = {"open_points": "Eén punt per regel. Staat bij de volgende vergadering bovenaan."}

    def clean_open_points(self):
        text = self.cleaned_data["open_points"].strip()
        if len(text) > MAX_TEXT:
            raise forms.ValidationError(f"Hoogstens {MAX_TEXT} tekens.")
        return text


class ProposedDecisionForm(forms.Form):
    """Een besluit uit het voorstel, zoals het na nakijken terugkomt."""

    title = forms.CharField(max_length=160)
    text = forms.CharField(max_length=MAX_TEXT)


class ProposedActionForm(forms.Form):
    """Een actie uit het voorstel: wordt een taak onder Vooraf."""

    title = forms.CharField(max_length=160)
    assignee = forms.ModelChoiceField(queryset=None, required=False)
    due_date = forms.DateField(required=False)
    note = forms.CharField(max_length=500, required=False)

    def __init__(self, *args, held_on=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.held_on = held_on
        self.fields["assignee"].queryset = org_users()

    def clean_due_date(self):
        due = self.cleaned_data["due_date"]
        if due and self.held_on and due < self.held_on - timezone.timedelta(days=7):
            raise forms.ValidationError("Die datum ligt voor de vergadering.")
        return due


class PrintItemForm(forms.ModelForm):
    """Eén regel van de bestellijst drukwerk (festival/views_design.py)."""

    material = forms.ChoiceField(
        label="Materiaal",
        required=False,
        help_text="Zoals TVE het in de bestandsnaam wil zien. Bij een plaat (forex, dibond) 3 mm afloop, bij doek 1 cm.",
    )

    class Meta:
        model = PrintItem
        fields = [
            "name", "group", "status", "deadline", "width", "height", "size_note",
            "quantity", "quantity_note", "material", "material_other", "area", "filename",
            "note", "checked", "order",
            "design_needed", "template", "title", "icon", "content", "event_day",
        ]
        widgets = {
            "deadline": forms.DateInput(**DATE),
            "width": forms.NumberInput(attrs={"min": 1, "max": 100000, "inputmode": "numeric"}),
            "height": forms.NumberInput(attrs={"min": 1, "max": 100000, "inputmode": "numeric"}),
            "quantity": forms.NumberInput(attrs={"min": 1, "max": 10000, "inputmode": "numeric"}),
            "note": forms.Textarea(attrs={"rows": 3, "maxlength": MAX_TEXT}),
            "content": forms.Textarea(attrs={"rows": 6, "maxlength": MAX_TEXT}),
            "filename": forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
        }

    def __init__(self, *args, edition, **kwargs):
        from .drukwerk.naming import MATERIALS

        super().__init__(*args, **kwargs)
        self.fields["material"].choices = [("", "Geen of ander materiaal")] + [(m, m) for m in MATERIALS]
        self.fields["event_day"].queryset = EventDay.objects.filter(edition=edition)
        self.fields["event_day"].empty_label = "Geen dag"
        self.fields["template"].empty_label = None
        self.fields["template"].choices = [("", "Door de vormgever")] + list(self.fields["template"].choices)[1:]
        self.fields["icon"].choices = [("", "Geen pictogram")] + list(self.fields["icon"].choices)[1:]
        for name in ("note", "content"):
            self.fields[name].validators.append(MaxLengthValidator(MAX_TEXT))

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean_filename(self):
        # Letterlijk overnemen; alleen spaties aan begin en eind weg. Wat er
        # verder aan schort, meldt de lijst als waarschuwing.
        name = self.cleaned_data["filename"].strip()
        if "/" in name or "\\" in name:
            raise forms.ValidationError("Een bestandsnaam zonder map, dus zonder / of \\.")
        return name

    def clean(self):
        data = super().clean()
        if bool(data.get("width")) != bool(data.get("height")):
            self.add_error("height", "Vul breedte en hoogte allebei in, of geen van beide.")
        if data.get("material") and data.get("material_other"):
            data["material_other"] = ""
        return data
