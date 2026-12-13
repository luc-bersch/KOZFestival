from django import forms

from .models import Poi
from .models_hunt import CODE_LENGTH, Hunt, HuntPost, HuntTask, diploma_code_ok, normalise


class HuntForm(forms.ModelForm):
    class Meta:
        model = Hunt
        fields = [
            "title", "intro", "reward", "master_reward", "reward_place", "codeword",
            "stage_code", "stage_when", "published",
        ]
        widgets = {
            "intro": forms.Textarea(attrs={"rows": 4, "maxlength": 600}),
            "stage_code": forms.TextInput(attrs={"autocapitalize": "characters", "spellcheck": "false"}),
        }

    def clean_codeword(self):
        word = self.cleaned_data["codeword"].strip().upper()
        if word and not word.isalpha():
            raise forms.ValidationError("Alleen letters, zonder spaties.")
        return word

    def clean_stage_code(self):
        word = self.cleaned_data["stage_code"].strip().upper()
        if word and not (word.isalpha() and 3 <= len(word) <= 12):
            raise forms.ValidationError("Eén woord van 3 tot 12 letters, zonder spaties.")
        if word and normalise(word) == normalise(self.cleaned_data.get("codeword", "")):
            raise forms.ValidationError("Kies een ander woord dan de geheime code.")
        return word


class PostForm(forms.ModelForm):
    class Meta:
        model = HuntPost
        fields = ["number", "part", "place", "poi", "code", "parent_tip", "bonus", "active"]
        widgets = {
            "number": forms.NumberInput(attrs={"min": 1, "max": 99, "inputmode": "numeric"}),
            "part": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld Antenne"}),
            "place": forms.TextInput(attrs={"placeholder": "Bijvoorbeeld bij het reuzenrad"}),
            "code": forms.TextInput(attrs={"autocapitalize": "characters", "spellcheck": "false"}),
        }

    def __init__(self, *args, hunt, **kwargs):
        super().__init__(*args, **kwargs)
        self.hunt = hunt
        self.fields["poi"].queryset = Poi.objects.filter(edition=hunt.edition)
        self.fields["poi"].empty_label = "Niet op de kaart"
        if not self.instance.pk:
            taken = set(hunt.posts.values_list("number", flat=True))
            self.initial.setdefault("number", next(n for n in range(1, 100) if n not in taken))

    def clean_number(self):
        number = self.cleaned_data["number"]
        if not 1 <= number <= 99:
            raise forms.ValidationError("Kies een nummer van 1 tot en met 99.")
        clash = self.hunt.posts.filter(number=number).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("Er is al een post met dit nummer.")
        return number

    def clean_code(self):
        code = "".join(ch for ch in self.cleaned_data["code"].upper() if ch.isalnum())
        if not 3 <= len(code) <= CODE_LENGTH:
            raise forms.ValidationError(f"Gebruik 3 tot {CODE_LENGTH} letters of cijfers.")
        if self.hunt.posts.filter(code=code).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Een ander bord heeft deze code al.")
        return code


class TaskForm(forms.ModelForm):
    """De opdracht voor één niveau. Elk niveau heeft zijn eigen prefix."""

    class Meta:
        model = HuntTask
        fields = ["kind", "prompt", "options", "answer", "hint", "letter"]
        widgets = {
            "prompt": forms.Textarea(attrs={"rows": 2, "maxlength": 400}),
            "options": forms.Textarea(attrs={"rows": 3, "maxlength": 400}),
            "letter": forms.TextInput(attrs={"maxlength": 1, "autocapitalize": "characters", "class": "short"}),
        }

    def __init__(self, *args, level, **kwargs):
        super().__init__(*args, prefix=level, **kwargs)
        self.level = level
        if level != HuntTask.Level.MEESTER:
            # De geheime code is alleen voor Meester-uitvinders.
            del self.fields["letter"]

    def clean(self):
        data = super().clean()
        kind = data.get("kind")
        answer = (data.get("answer") or "").strip()
        options = [line.strip() for line in (data.get("options") or "").splitlines() if line.strip()]
        K = HuntTask.Kind
        if kind in (K.CONFIRM, K.NUMBER, K.CHOICE, K.TEXT) and not (data.get("prompt") or "").strip():
            self.add_error("prompt", "Schrijf de opdracht op.")
        if kind == K.NUMBER:
            try:
                data["answer"] = str(int(answer))
            except ValueError:
                self.add_error("answer", "Vul het goede getal in.")
        elif kind == K.CHOICE:
            if not 2 <= len(options) <= 6:
                self.add_error("options", "Geef twee tot zes keuzes, elk op een eigen regel.")
            elif answer.casefold() not in [option.casefold() for option in options]:
                self.add_error("answer", "Het antwoord moet precies een van de keuzes zijn.")
        elif kind in (K.TEXT, K.CLUB):
            if not any(normalise(part) for part in answer.split("|")):
                self.add_error("answer", "Vul het goede antwoord in." if kind == K.TEXT else "Vul de code van de vereniging in.")
        if "letter" in data:
            data["letter"] = (data.get("letter") or "").strip().upper()
        return data


class RewardForm(forms.Form):
    code = forms.CharField(
        label="Code op het diploma",
        max_length=12,
        widget=forms.TextInput(
            attrs={"autocapitalize": "characters", "autocomplete": "off", "spellcheck": "false", "inputmode": "text"}
        ),
    )
    master = forms.BooleanField(label="Geheime code gekraakt (Meester-uitvinder)", required=False)

    def clean_code(self):
        code = "".join(ch for ch in self.cleaned_data["code"].upper() if ch.isalnum())
        if len(code) != 6:
            raise forms.ValidationError("Een diplomacode heeft 6 tekens.")
        if not diploma_code_ok(code):
            raise forms.ValidationError("Deze code klopt niet. Kijk nog eens goed op het diploma.")
        return code
