"""Wat het publiek van het festival te zien krijgt.

De gegevens van de organisatie (``festival``) en die voor het publiek staan
bewust in aparte tabellen. Een act heeft bij Bands een rider, een
contactpersoon en een telefoonnummer; wat daarvan naar buiten mag, staat hier
in ``ActListing`` en nergens anders. De publieke kant leest alleen uit
``bezoekers/content.py``, dat elk veld bij naam noemt.
"""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

from festival.models import Act, Edition, EventDay

HEX_COLOR = RegexValidator(r"^#[0-9A-Fa-f]{6}$", "Geef een kleur als #RRGGBB.")
PERCENT = [MinValueValidator(0), MaxValueValidator(100)]


class DayInfo(models.Model):
    """Wat het publiek over een showdag moet weten: de naam van het onderdeel
    (KOZ Kids, KOZ-Cantus) en wanneer het terrein open is."""

    event_day = models.OneToOneField(
        EventDay, on_delete=models.CASCADE, related_name="visitor_info"
    )
    title = models.CharField(
        "naam voor het publiek",
        max_length=60,
        blank=True,
        help_text="Bijvoorbeeld KOZ Kids. Leeg: de naam van de dag.",
    )
    opens = models.TimeField("open", null=True, blank=True)
    closes = models.TimeField("dicht", null=True, blank=True)
    # Een showdag zonder deze rij, of met het vinkje uit, is niet zichtbaar:
    # een dag die onder Inrichting wordt toegevoegd staat dus niet vanzelf op
    # internet, en wie alleen de openingstijden invult maakt hem niet per
    # ongeluk zichtbaar.
    published = models.BooleanField(
        "zichtbaar in de app",
        default=False,
        help_text="Uit: de dag en zijn optredens staan niet in de bezoekersapp.",
    )
    # De sfeerfoto van de dag: groot bovenaan Nu en op het kaartje van de dag.
    # Een door ons opnieuw gemaakte JPEG, net als de foto bij een act.
    image = models.BinaryField(blank=True, default=bytes, editable=False)
    image_hash = models.CharField(max_length=16, blank=True, editable=False)

    def __str__(self):
        return self.title or self.event_day.name


CROWD_MINUTES = 45


class Poi(models.Model):
    """Een punt op de plattegrond: een bar, de EHBO, een podium."""

    class Category(models.TextChoices):
        STAGE = "podium", "Podium"
        FOOD = "eten", "Eten en drinken"
        FACILITY = "voorziening", "Voorzieningen"
        ATTRACTION = "attractie", "Attracties"
        KIDS = "kids", "Kids"
        HELP = "hulp", "Hulp en veiligheid"
        OTHER = "overig", "Overig"

    class Crowd(models.TextChoices):
        QUIET = "rustig", "Rustig"
        BUSY = "druk", "Druk"
        FULL = "vol", "Heel druk"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="pois")
    name = models.CharField("naam", max_length=80)
    category = models.CharField(
        "soort", max_length=12, choices=Category.choices, default=Category.FACILITY
    )
    # De plek als percentage van de breedte en hoogte van de kaart, zodat een
    # punt blijft kloppen als de kaart op een ander formaat wordt getoond.
    x = models.DecimalField("van links (%)", max_digits=5, decimal_places=2, validators=PERCENT)
    y = models.DecimalField("van boven (%)", max_digits=5, decimal_places=2, validators=PERCENT)
    description = models.CharField("toelichting", max_length=300, blank=True)
    active = models.BooleanField("zichtbaar in de app", default=True)
    # Hoe druk het er nu is, met één tik gezet onder Drukte. Ouder dan
    # CROWD_MINUTES telt niet meer: liever niets dan een verouderd "rustig".
    crowd = models.CharField("drukte", max_length=6, choices=Crowd.choices, blank=True)
    crowd_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["category", "name", "pk"]

    def __str__(self):
        return self.name


class Stage(models.Model):
    """Een podium, met de kleur waarin het in de timetable staat."""

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="stages")
    name = models.CharField("naam", max_length=60)
    color = models.CharField(
        "kleur", max_length=7, default="#FF4F81", validators=[HEX_COLOR]
    )
    poi = models.ForeignKey(
        Poi,
        verbose_name="plek op de kaart",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stages",
    )
    position = models.PositiveIntegerField("volgorde", default=0)

    class Meta:
        ordering = ["position", "name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["edition", "name"], name="bezoekers_stage_name_per_edition"
            )
        ]

    def __str__(self):
        return self.name


class ActListing(models.Model):
    """Hoe een act in de timetable van het publiek staat.

    De act zelf (naam, dag, tijden) komt uit Bands, zodat een tijd maar op één
    plek wordt bijgehouden. Zonder deze rij, of met ``published`` uit, bestaat
    de act voor het publiek niet.
    """

    act = models.OneToOneField(Act, on_delete=models.CASCADE, related_name="listing")
    stage = models.ForeignKey(
        Stage,
        verbose_name="podium",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="listings",
    )
    description = models.TextField("omschrijving voor het publiek", blank=True)
    tribute_of = models.CharField(
        "tribute van",
        max_length=80,
        blank=True,
        help_text="Bij een tributeband: van wie, bijvoorbeeld Bon Jovi. Anders leeg.",
    )
    listen_url = models.URLField(
        "link om te luisteren",
        max_length=300,
        blank=True,
        help_text="Link naar Spotify of YouTube. Bezoekers krijgen er een knop van bij de act.",
    )
    # Een door ons opnieuw gemaakte JPEG (bezoekers/images.py). De hash staat in
    # het adres van de afbeelding, zodat telefoons hem voorgoed mogen bewaren.
    image = models.BinaryField(blank=True, default=bytes, editable=False)
    image_hash = models.CharField(max_length=16, blank=True, editable=False)
    published = models.BooleanField("zichtbaar in de app", default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return str(self.act)


class SiteMap(models.Model):
    """De plattegrond van één editie: een afbeelding waar de punten op staan."""

    edition = models.OneToOneField(
        Edition, on_delete=models.CASCADE, related_name="site_map"
    )
    image = models.BinaryField(editable=False)
    image_hash = models.CharField(max_length=16, editable=False)
    width = models.PositiveIntegerField(editable=False)
    height = models.PositiveIntegerField(editable=False)
    # Een kaart in aanbouw kan plekken tonen die niet voor het publiek zijn
    # (kassa, backstage). Daarom begint zij verborgen; zolang zij verborgen
    # is, gaan ook de punten niet naar buiten.
    published = models.BooleanField("zichtbaar in de app", default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    uploaded_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Plattegrond {self.edition}"


class PublicApp(models.Model):
    """De schakelaar van de bezoekersapp voor één editie.

    Dicht: het publiek ziet "komt eraan", het inhoudspakket is leeg en de
    afbeeldingen bestaan niet. De organisatie bekijkt de app intussen als
    voorbeeld in het beheer. Wie haar opent of sluit staat in het auditlog.
    """

    edition = models.OneToOneField(
        Edition, on_delete=models.CASCADE, related_name="public_app"
    )
    is_open = models.BooleanField("open voor het publiek", default=False)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    changed_at = models.DateTimeField(auto_now=True)
    # De noodmelding: één bericht bovenaan elk scherm van de app (onweer,
    # ontruiming, een weg die dicht is). Uit: geen.
    alert_title = models.CharField("kop", max_length=60, blank=True)
    alert_body = models.CharField("tekst", max_length=300, blank=True)
    alert_active = models.BooleanField("noodmelding aan", default=False)
    alert_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Waar de routeknop in de app heen wijst (Google of Apple Kaarten).
    address = models.CharField(
        "adres voor de routeknop", max_length=120, blank=True, default="Walsbergseweg, Deurne"
    )

    def __str__(self):
        return f"Bezoekersapp {self.edition}"

    @classmethod
    def is_open_for(cls, edition):
        return bool(edition) and cls.objects.filter(edition=edition, is_open=True).exists()


class InfoBlock(models.Model):
    """Een tekst voor het publiek: praktische info, een veelgestelde vraag, de
    paklijst (in de app wordt elke regel met "- " iets om af te vinken) of
    hulp en nood.

    Platte tekst; een witregel begint een nieuwe alinea en een regel die met
    "- " begint wordt een opsomming. Geen HTML, dus niets om te ontsnappen of
    te misbruiken.
    """

    class Kind(models.TextChoices):
        INFO = "info", "Praktische info"
        FAQ = "vraag", "Veelgestelde vragen"
        PACKING = "paklijst", "Paklijst"
        SONG = "liedboek", "Liedboek"
        HELP = "nood", "Hulp en nood"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="info_blocks")
    kind = models.CharField("soort", max_length=8, choices=Kind.choices, default=Kind.INFO)
    title = models.CharField("kop", max_length=80)
    body = models.TextField("tekst", max_length=3000)
    position = models.PositiveIntegerField("volgorde", default=0)
    published = models.BooleanField("zichtbaar in de app", default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "position", "pk"]

    def __str__(self):
        return self.title


class VisitorCount(models.Model):
    """Tellingen uit de vragen bij de eerste start.

    Per vraag en antwoord alleen een aantal: geen toestel, geen tijdstip en
    geen combinatie van antwoorden, zodat geen regel naar een persoon leidt.
    """

    class Question(models.TextChoices):
        POSTCODE = "postcode", "Postcode"
        GROUP = "groep", "Groepsgrootte"
        DAY = "dag", "Dagen"
        AGE = "leeftijd", "Leeftijd"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="visitor_counts")
    question = models.CharField(max_length=10, choices=Question.choices)
    answer = models.CharField(max_length=20)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["question", "answer"]
        constraints = [
            models.UniqueConstraint(
                fields=["edition", "question", "answer"], name="bezoekers_count_per_answer"
            )
        ]

    def __str__(self):
        return f"{self.question}={self.answer}: {self.count}"


class VisitorMessage(models.Model):
    """Een pushbericht voor bezoekers: weer, last call, een wijziging.

    De tekst zelf gaat niet via de pushdienst: die wekt alleen de telefoon,
    en de service worker haalt het bericht op uit /api/meldingen.json.
    """

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="visitor_messages")
    title = models.CharField("kop", max_length=60)
    body = models.CharField("tekst", max_length=180)
    # Leeg: iedereen. Anders alleen wie bij het aanzetten deze dag koos (of
    # geen dagen koos).
    day = models.ForeignKey(
        EventDay,
        verbose_name="alleen voor",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    send_at = models.DateTimeField("versturen om")
    sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    recipients = models.PositiveIntegerField(default=0, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Gezet: de vraag "hoe vond je het?" na deze dag (bezoekers/feedback.py);
    # een tik op de melding opent het formulier in de app.
    feedback_day = models.ForeignKey(
        EventDay, null=True, blank=True, on_delete=models.CASCADE, related_name="+", editable=False
    )
    # Gezet: de vraag over het hele festival, de dag na de laatste dag
    # (bezoekers/survey.py); een tik opent het bedankscherm.
    survey = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["-send_at", "-pk"]
        constraints = [
            # Eén vraag per dag, ook als twee rondes tegelijk lopen.
            models.UniqueConstraint(
                fields=["feedback_day"],
                condition=models.Q(feedback_day__isnull=False),
                name="bezoekers_one_feedback_question_per_day",
            ),
            models.UniqueConstraint(
                fields=["edition"],
                condition=models.Q(survey=True),
                name="bezoekers_one_survey_question_per_edition",
            ),
        ]

    def __str__(self):
        return self.title


class VisitorPush(models.Model):
    """Een telefoon die pushmeldingen wil. Geen account, geen naam: alleen het
    adres van de pushdienst, de gekozen dagen en de favoriete acts (voor de
    herinnering een kwartier vooraf)."""

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="visitor_pushes")
    endpoint = models.URLField(max_length=500, unique=True)
    days = models.JSONField(default=list, blank=True)
    acts = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    seen_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Pushabonnement {self.pk}"


class ActReminder(models.Model):
    """Voor welke act de herinnering al is verstuurd (één keer per act)."""

    act = models.OneToOneField(Act, on_delete=models.CASCADE, related_name="+")
    # Het begin waarvoor herinnerd is: schuift de act, dan komt er voor de
    # nieuwe tijd nog één herinnering.
    start = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(auto_now_add=True)
    recipients = models.PositiveIntegerField(default=0)
# De speurtocht van KOZ Kids staat in een eigen bestand.
from .models_hunt import Hunt, HuntPost, HuntReward, HuntTask  # noqa: E402, F401


class Feedback(models.Model):
    """Wat een bezoeker van een dag vond: een cijfer en twee korte teksten.

    Anoniem: geen toestel, geen adres, geen tijd op de minuut nodig. Na
    KEEP_FOR (bezoekers/feedback.py) gaat het weg.
    """

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="visitor_feedback")
    day = models.ForeignKey(EventDay, on_delete=models.CASCADE, related_name="+")
    score = models.PositiveSmallIntegerField("cijfer", validators=[MinValueValidator(1), MaxValueValidator(10)])
    good = models.CharField("wat was vet", max_length=500, blank=True)
    better = models.CharField("wat kan beter", max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["day", "created_at"], name="bezoekers_feedback_day_idx")]

    def __str__(self):
        return f"Feedback {self.pk}: {self.score}"


TOP_OPTIONS = "\n".join(
    [
        "De line-up",
        "De sfeer",
        "Eten en drinken",
        "De bars",
        "Het terrein en de aankleding",
        "De crew en beveiliging",
        "Prijs en kwaliteit",
    ]
)
MISSED_OPTIONS = "\n".join(
    [
        "Meer bekende acts",
        "Kortere rijen bij de bar",
        "Meer keuze in eten",
        "Meer toiletten",
        "Meer plekken om te zitten",
        "Meer overdekking",
        "Niets, het was top",
    ]
)


class Farewell(models.Model):
    """Het bedankscherm na het festival: een foto, een paar knoppen
    (voorverkoop, vrijwilliger worden, nieuwsbrief), aftellen naar de volgende
    editie en de mini-enquête over het hele festival (bezoekers/survey.py).
    Een knop zonder adres staat er niet."""

    edition = models.OneToOneField(Edition, on_delete=models.CASCADE, related_name="farewell")
    title = models.CharField("kop", max_length=60, default="Bedankt en tot volgend jaar!")
    body = models.CharField("tekst", max_length=300, blank=True)
    photo = models.BinaryField(blank=True, default=bytes, editable=False)
    photo_hash = models.CharField(max_length=16, blank=True, editable=False)
    presale_url = models.URLField("voorverkoop", max_length=300, blank=True, help_text="Leeg: geen knop.")
    volunteer_url = models.URLField("vrijwilliger worden", max_length=300, blank=True, help_text="Leeg: geen knop.")
    newsletter_url = models.URLField("nieuwsbrief", max_length=300, blank=True, help_text="Leeg: geen knop.")
    next_date = models.DateField(
        "eerste dag volgende editie", null=True, blank=True, help_text="Ingevuld: de app telt af."
    )
    survey_open = models.BooleanField(
        "mini-enquête", default=True, help_text="Een cijfer voor het hele festival, wat was top en wat miste je."
    )
    survey_top = models.TextField(
        "keuzes bij 'wat was top?'", max_length=1000, default=TOP_OPTIONS, help_text="Eén per regel, hooguit 12."
    )
    survey_missed = models.TextField(
        "keuzes bij 'wat miste je?'", max_length=1000, default=MISSED_OPTIONS, help_text="Eén per regel, hooguit 12."
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Na afloop {self.edition}"


class FestivalRating(models.Model):
    """Eén antwoord op de mini-enquête: een cijfer en welke keuzes. Anoniem:
    geen toestel, geen adres."""

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="visitor_ratings")
    score = models.PositiveSmallIntegerField("cijfer", validators=[MinValueValidator(1), MaxValueValidator(10)])
    top = models.JSONField(default=list, blank=True)
    missed = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["edition", "created_at"], name="bezoekers_rating_idx")]


class MenuItem(models.Model):
    """Wat je bij een kraam of bar kunt krijgen, met de prijs in munten.

    Hoort bij een punt op de plattegrond; het publiek ziet de kaart bij dat
    punt en onder Eten en drinken (``bezoekers/content.py``).
    """

    poi = models.ForeignKey(Poi, on_delete=models.CASCADE, related_name="menu_items")
    name = models.CharField("wat", max_length=80)
    price = models.DecimalField(
        "prijs in munten",
        max_digits=4,
        decimal_places=1,
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(99)],
        help_text="Hele of halve munten, bijvoorbeeld 2 of 2,5. Leeg als de prijs nog niet bekend is.",
    )
    note = models.CharField(
        "toelichting", max_length=120, blank=True, help_text="Bijvoorbeeld: met friet, of 0,5 liter."
    )
    vegetarian = models.BooleanField("vegetarisch", default=False)
    alcohol_free = models.BooleanField("alcoholvrij", default=False)
    position = models.PositiveSmallIntegerField("volgorde", default=0)

    class Meta:
        ordering = ["position", "name", "pk"]

    def __str__(self):
        return self.name


class LostReport(models.Model):
    """Een melding van een bezoeker: iets verloren of iets gevonden.

    Het enige in de bezoekersapp met gegevens van een persoon (een naam en een
    telefoonnummer of e-mailadres om terug te bellen). Alleen de organisatie
    ziet de meldingen; een maand na het festival gaan ze weg
    (``bezoekers/lost.py``). Er staat niets van in het inhoudspakket.
    """

    class Kind(models.TextChoices):
        LOST = "verloren", "Verloren"
        FOUND = "gevonden", "Gevonden"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="lost_reports")
    kind = models.CharField("soort", max_length=8, choices=Kind.choices)
    what = models.CharField("wat", max_length=120)
    where = models.CharField("waar ongeveer", max_length=120, blank=True)
    when = models.CharField("wanneer ongeveer", max_length=80, blank=True)
    name = models.CharField("naam", max_length=60, blank=True)
    contact = models.CharField("telefoon of e-mail", max_length=120, blank=True)
    note = models.CharField("notitie van de organisatie", max_length=200, blank=True)
    handled_at = models.DateTimeField(null=True, blank=True, editable=False)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_kind_display()}: melding {self.pk}"


class VisitorUsage(models.Model):
    """Hoe de app gebruikt wordt, als optelling (``bezoekers/usage.py``).

    Per soort een aantal per vijf minuten (actief), per uur (sessies, nieuwe
    toestellen, seconden, schermen, acties) of per dag (toestellen). Geen
    toestel, geen adres, geen combinatie: geen regel leidt naar een persoon.
    """

    class Kind(models.TextChoices):
        ACTIVE = "actief", "Toestellen met de app open (per 5 minuten)"
        SESSION = "sessie", "Sessies"
        DEVICE_DAY = "toestel", "Toestellen per dag"
        NEW_DEVICE = "nieuw", "Nieuwe toestellen"
        SECONDS = "seconden", "Seconden in beeld"
        SCREEN = "scherm", "Schermen"
        ACTION = "actie", "Acties"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="visitor_usage")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    key = models.CharField(max_length=20, blank=True)
    bucket = models.DateTimeField()
    count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["bucket", "kind", "key"]
        constraints = [
            models.UniqueConstraint(fields=["edition", "kind", "key", "bucket"], name="bezoekers_usage_once")
        ]
        indexes = [models.Index(fields=["edition", "kind", "bucket"])]

    def __str__(self):
        return f"{self.kind}/{self.key} {self.bucket}: {self.count}"


class VisitorPresence(models.Model):
    """Welke sessie al meetelt in het huidige venster van vijf minuten. Alleen
    een hash van een code die de app per sessie verzint; na een uur weg."""

    token_hash = models.CharField(max_length=64, unique=True)
    window = models.DateTimeField(db_index=True)

    def __str__(self):
        return f"aanwezig {self.window}"
