from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from .access import org_users
from .models import Category, Decision, Edition, EventDay, Subtask, Task

DATE = {"format": "%Y-%m-%d", "attrs": {"type": "date"}}


class _EditionScopedForm(forms.ModelForm):
    """Beperkt de keuzes voor eventdag en categorie tot wat bij de editie hoort
    en nog in gebruik is; een al gekozen waarde blijft kiesbaar."""

    def __init__(self, *args, edition, **kwargs):
        super().__init__(*args, **kwargs)
        self.edition = edition
        self.fields["event_day"].queryset = EventDay.objects.filter(edition=edition)
        self.fields["event_day"].empty_label = "Geen bepaalde dag"
        current = self.instance.category_id if self.instance.pk else None
        self.fields["category"].queryset = Category.objects.filter(
            Q(active=True) | Q(pk=current)
        )
        self.fields["category"].empty_label = "Geen categorie"


class TaskForm(_EditionScopedForm):
    class Meta:
        model = Task
        fields = [
            "title", "assignee", "due_date", "priority",
            "category", "event_day", "yearly", "description",
        ]
        widgets = {
            "due_date": forms.DateInput(**DATE),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current = self.instance.assignee_id if self.instance.pk else None
        users = org_users()
        if current:
            users = (users | get_user_model().objects.filter(pk=current)).distinct()
        self.fields["assignee"].queryset = users
        self.fields["assignee"].empty_label = "Nog niemand"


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
            "text": forms.Textarea(attrs={"rows": 4}),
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


class MemberAddForm(forms.Form):
    user = forms.ModelChoiceField(label="Account", queryset=None)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        User = get_user_model()
        self.fields["user"].queryset = User.objects.filter(
            status=User.Status.ACTIVE,
            is_active=True,
            is_admin=False,
            org_membership__isnull=True,
        ).order_by("full_name", "username")
