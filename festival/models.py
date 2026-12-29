from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector
from django.db import models
from django.db.models import Q
from django.utils import timezone


# "Vraag het de app" (festival/ask.py) zoekt met deze uitdrukkingen. Er staat
# een GIN-index op precies dezelfde uitdrukking, zodat PostgreSQL niet elke
# keer alle notulen opnieuw hoeft te lezen. Pas je er een aan, dan volgt de
# index via een migratie.
def _vector(*weighted):
    vector = None
    for field, weight in weighted:
        part = SearchVector(field, weight=weight, config="dutch")
        vector = part if vector is None else vector + part
    return vector


def decision_search_vector():
    return _vector(("title", "A"), ("text", "B"))


def meeting_search_vector():
    return _vector(("title", "A"), ("open_points", "A"), ("agenda", "B"), ("transcript", "C"))


def task_search_vector():
    return _vector(("title", "A"), ("description", "B"))


class ModuleAccess(models.Model):
    """Tot welke modules van de festival-app een account toegang heeft.

    Eén rij per account en module. De module Uren staat hier niet in: dat is
    het bestaande recht "eigen uren" van de urenmodule. Een eigen tabel in
    plaats van velden op ``uren.User``, zodat de urenmodule los kan worden
    bijgewerkt en er later modules bij kunnen zonder migratie daar.
    """

    class Module(models.TextChoices):
        ORGANISATION = "organisatie", "Organisatie"
        BUILD = "opbouw", "Opbouw"
        BANDS = "bands", "Bands"
        MEDIA = "media", "Media"
        DESIGN = "vormgeving", "Vormgeving"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="module_access",
    )
    module = models.CharField(max_length=16, choices=Module.choices)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "module"], name="festival_one_access_per_module"
            )
        ]

    def __str__(self):
        return f"{self.user}: {self.get_module_display()}"


class Edition(models.Model):
    name = models.CharField("naam", max_length=80, unique=True)
    is_current = models.BooleanField(
        "huidige editie",
        default=False,
        help_text="Nieuwe taken en besluiten horen bij de huidige editie.",
    )

    class Meta:
        ordering = ["-name"]
        constraints = [
            models.UniqueConstraint(
                fields=["is_current"],
                condition=Q(is_current=True),
                name="festival_one_current_edition",
            )
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self.is_current:
            Edition.objects.exclude(pk=self.pk).filter(is_current=True).update(
                is_current=False
            )
        super().save(*args, **kwargs)

    def validate_constraints(self, exclude=None):
        # "Hoogstens één huidige editie" is geen invoerfout: save() zet de
        # vorige huidige editie vanzelf terug. Zonder dit weigerde het
        # formulier elke nieuwe huidige editie.
        return None

    @classmethod
    def current(cls):
        return cls.objects.filter(is_current=True).first()


class EventDay(models.Model):
    class Kind(models.TextChoices):
        BUILD = "opbouw", "Opbouw"
        SHOW = "show", "Showdag"
        TEARDOWN = "afbraak", "Afbraak"
        OTHER = "overig", "Overig"

    edition = models.ForeignKey(
        Edition, on_delete=models.CASCADE, related_name="days"
    )
    name = models.CharField("naam", max_length=80)
    date = models.DateField("datum")
    kind = models.CharField(
        "soort", max_length=12, choices=Kind.choices, default=Kind.SHOW
    )

    class Meta:
        ordering = ["date", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["edition", "name"], name="festival_day_name_per_edition"
            )
        ]

    def __str__(self):
        return self.name


class TaskList(models.Model):
    """Een takenlijst die de organisatie zelf aanmaakt, zoals Sponsoring of
    Productie. Een lijst hoort niet bij één editie: hij blijft elk jaar staan
    en toont de taken van de huidige editie. Elke lijst heeft zijn eigen
    categorieën (``Category.task_list``)."""

    name = models.CharField("naam", max_length=60, unique=True)
    description = models.CharField("waarvoor", max_length=200, blank=True)
    position = models.PositiveIntegerField(default=0, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "name"]

    def __str__(self):
        return self.name


class Category(models.Model):
    """Een categorie. Zonder lijst is hij algemeen: te gebruiken in elke
    takenlijst en bij besluiten (beheerders zetten die klaar onder Inrichting).
    Met een lijst hoort hij alleen daarbij."""

    name = models.CharField("naam", max_length=60)
    active = models.BooleanField("in gebruik", default=True)
    task_list = models.ForeignKey(
        TaskList,
        verbose_name="lijst",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.CASCADE,
        related_name="categories",
    )
    position = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["position", "name"]
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(
                fields=["task_list", "name"], name="festival_category_per_list"
            ),
            models.UniqueConstraint(
                fields=["name"],
                condition=models.Q(task_list__isnull=True),
                name="festival_category_general",
            ),
        ]

    def __str__(self):
        return self.name


class RiderKind(models.TextChoices):
    """Waar een riderregel over gaat; de regels staan zo bij de act gegroepeerd."""

    HOSPITALITY = "eten", "Eten en drinken"
    BACKSTAGE = "backstage", "Kleedkamer en backstage"
    TECH = "techniek", "Techniek en podium"
    OTHER = "overig", "Overig"


RIDER_CATEGORY = "Riders"


class Phase(models.TextChoices):
    """Bij welke lijst van de organisatie een taak hoort. Wat er tijdens bouw
    en breek moet gebeuren staat niet hier maar in de checklists
    (``BuildList``) en de riders."""

    BEFORE = "vooraf", "Vooraf"
    AFTER = "na", "Na afloop"


class Meeting(models.Model):
    """Een vergadering van de organisatie, met de notulen of transcriptie.

    De AI-dienst kan er een voorstel van maken (besluiten, acties, open
    punten); wat iemand overneemt, wordt een gewoon besluit of een taak met
    een verwijzing hierheen (festival/views_meetings.py)."""

    class Kind(models.TextChoices):
        MEETING = "vergadering", "Vergadering"
        # Een overleg met iemand van buiten (de stagebouwer, de gemeente). De
        # open punten daarvan horen niet op de agenda van de vergadering.
        TALK = "gesprek", "Gesprek"

    # Ruim genoeg voor de uitgeschreven opname van een vergadering van zes uur.
    MAX_TEXT = 400_000
    MAX_SUMMARY = 2000

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="meetings")
    title = models.CharField("onderwerp", max_length=120, default="Vergadering")
    held_on = models.DateField("datum", default=timezone.localdate)
    kind = models.CharField("soort", max_length=12, choices=Kind.choices, default=Kind.MEETING)
    contact = models.ForeignKey(
        "Contact", null=True, blank=True, on_delete=models.SET_NULL, related_name="meetings", verbose_name="contact"
    )
    # In een paar zinnen waar het over ging; een voorstel van de AI-dienst dat
    # iemand overneemt, of zelf getypt.
    summary = models.TextField("samenvatting", blank=True)
    transcript = models.TextField("notulen of transcriptie", blank=True)
    # Wat nog besproken moet worden, overgenomen uit het voorstel of zelf
    # getypt. Eén punt per regel; staat bij de volgende vergadering bovenaan.
    open_points = models.TextField("open punten", blank=True)
    # De agenda vooraf: klaargezet uit de open punten en acties van de vorige
    # keer (festival/meeting_agenda.py) en daarna vrij aan te vullen.
    agenda = models.TextField("agenda", blank=True)
    read_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-held_on", "-created_at"]
        indexes = [GinIndex(meeting_search_vector(), name="festival_meeting_search")]

    def __str__(self):
        return self.title

    def open_point_lines(self):
        return [line.strip() for line in self.open_points.splitlines() if line.strip()]

    @property
    def is_talk(self):
        return self.kind == self.Kind.TALK


class Recording(models.Model):
    """Eén doorlopend stuk geluidsopname van een vergadering.

    De browser stuurt de opname in kleine delen (``RecordingPart``), zodat er
    bij een lege batterij of een verbroken verbinding hooguit een paar
    seconden weg is. Begint iemand opnieuw (na een pauze van de telefoon of
    een herladen pagina), dan is dat een nieuw stuk. Een achtergrondlus
    (``festival_opnames``) stuurt elk stuk naar de uitschrijfdienst
    (festival/transcribe.py) en zet de tekst bij de notulen; daarna gaat het
    geluid hier en bij de dienst weg."""

    class State(models.TextChoices):
        RECORDING = "opnemen", "Wordt opgenomen"
        READY = "klaar", "Wacht op uitschrijven"
        SENT = "bezig", "Wordt uitgeschreven"
        DONE = "uitgeschreven", "Uitgeschreven"
        FAILED = "mislukt", "Mislukt"

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="recordings")
    mime = models.CharField(max_length=60)
    state = models.CharField(max_length=14, choices=State.choices, default=State.RECORDING)
    # Het kenmerk van de opdracht bij de uitschrijfdienst.
    job_id = models.CharField(max_length=80, blank=True)
    # Waar het geluid bij de dienst staat zodra het verstuurd is, en hoe vaak
    # de opdracht geven daarna mislukte: zo gaat het bestand maar één keer.
    upload_url = models.CharField(max_length=300, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    text = models.TextField(blank=True)
    error = models.CharField(max_length=200, blank=True)
    seconds = models.PositiveIntegerField(default=0)
    size = models.PositiveBigIntegerField(default=0)
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    changed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return f"Opname {self.pk}"


class RecordingPart(models.Model):
    """Een paar seconden geluid; alle delen achter elkaar zijn het bestand."""

    recording = models.ForeignKey(Recording, on_delete=models.CASCADE, related_name="parts")
    number = models.PositiveIntegerField()
    data = models.BinaryField()

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["recording", "number"], name="festival_recordingpart_once")
        ]


class Task(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        BUSY = "bezig", "Bezig"
        DONE = "klaar", "Klaar"

    class Priority(models.TextChoices):
        HIGH = "hoog", "Hoog"
        NORMAL = "normaal", "Normaal"
        LOW = "laag", "Laag"

    edition = models.ForeignKey(
        Edition, on_delete=models.CASCADE, related_name="tasks"
    )
    task_list = models.ForeignKey(
        TaskList,
        verbose_name="lijst",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tasks",
    )
    title = models.CharField("taak", max_length=160)
    phase = models.CharField(
        "wanneer", max_length=8, choices=Phase.choices, default=Phase.BEFORE
    )
    description = models.TextField("toelichting", blank=True)
    category = models.ForeignKey(
        Category,
        verbose_name="categorie",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tasks",
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="toegewezen aan",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="festival_tasks",
    )
    event_day = models.ForeignKey(
        EventDay,
        verbose_name="eventdag",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tasks",
    )
    # Een riderregel is een taak bij een act (categorie Riders): open, bezig
    # (geregeld) of klaar (het staat er). Verdwijnt de act, dan ook zijn rider.
    act = models.ForeignKey(
        "Act",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.CASCADE,
        related_name="tasks",
    )
    rider_kind = models.CharField(
        max_length=10, choices=RiderKind.choices, blank=True, editable=False
    )
    due_date = models.DateField("klaar vóór", null=True, blank=True)
    # Wie van buiten erbij helpt of erover gaat (de leverancier, de gemeente):
    # op de taak staat dan een knop om die persoon een vraag te sturen.
    contact = models.ForeignKey(
        "Contact",
        verbose_name="contact",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tasks",
        help_text="Wie van buiten hierbij helpt of erover gaat. Op de taak komt een knop om een vraag te sturen.",
    )
    # De vergadering waar deze actie werd afgesproken.
    meeting = models.ForeignKey(
        Meeting, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="tasks"
    )
    priority = models.CharField(
        "prioriteit", max_length=8, choices=Priority.choices, default=Priority.NORMAL
    )
    status = models.CharField(
        max_length=8, choices=Status.choices, default=Status.OPEN
    )
    yearly = models.BooleanField(
        "jaarlijkse taak",
        default=False,
        help_text="Komt elk jaar terug: bij een nieuwe editie staat deze taak er vanzelf weer.",
    )
    # De taak van de vorige editie waar deze uit is overgenomen
    # (festival/rollover.py). Zolang ``due_shift_pending`` aan staat is de
    # deadline voorlopig een jaar opgeschoven; zodra de showdagen van de nieuwe
    # editie bekend zijn, schuift hij mee met de festivaldatum.
    source_task = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="copies",
    )
    due_shift_pending = models.BooleanField(default=False, editable=False)
    # De deadline die de app zelf het laatst heeft uitgerekend. Staat de
    # deadline daar nog op, dan heeft niemand hem aangepast en mag hij mee
    # blijven schuiven als de showdagen veranderen.
    due_auto = models.DateField(null=True, blank=True, editable=False)
    # Al eens overgenomen naar een volgende editie. Wordt de kopie daar
    # verwijderd, dan komt deze taak niet opnieuw terug.
    carried_over = models.BooleanField(default=False, editable=False)
    # Voor welke deadline al een herinnering is verstuurd; verschuift de
    # deadline, dan volgt er vanzelf een nieuwe (festival/notify.py).
    reminded_soon_for = models.DateField(null=True, blank=True, editable=False)
    reminded_late_for = models.DateField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["edition", "status"]),
            GinIndex(task_search_vector(), name="festival_task_search"),
        ]

    def __str__(self):
        return self.title

    @property
    def is_done(self):
        return self.status == self.Status.DONE

    @property
    def is_overdue(self):
        return bool(
            self.due_date
            and not self.is_done
            and self.due_date < timezone.localdate()
        )

    def set_status(self, status, actor):
        """Zet de status en houdt bij wie de taak afrondde en wanneer."""
        self.status = status
        if status == self.Status.DONE:
            self.completed_by = actor
            self.completed_at = timezone.now()
        else:
            self.completed_by = None
            self.completed_at = None


class Decision(models.Model):
    edition = models.ForeignKey(
        Edition, on_delete=models.CASCADE, related_name="decisions"
    )
    title = models.CharField("onderwerp", max_length=160)
    text = models.TextField("besluit")
    meeting = models.ForeignKey(
        Meeting, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="decisions"
    )
    decided_on = models.DateField("besloten op", default=timezone.localdate)
    event_day = models.ForeignKey(
        EventDay,
        verbose_name="geldt voor eventdag",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decisions",
    )
    category = models.ForeignKey(
        Category,
        verbose_name="categorie",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decisions",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-decided_on", "-created_at"]
        indexes = [GinIndex(decision_search_vector(), name="festival_decision_search")]

    def __str__(self):
        return self.title


class Subtask(models.Model):
    """Een regel van het afvinklijstje binnen een taak."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="subtasks")
    title = models.CharField("stap", max_length=160)
    done = models.BooleanField(default=False)
    done_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    done_at = models.DateTimeField(null=True, blank=True)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "pk"]

    def __str__(self):
        return self.title


class StoredFile(models.Model):
    """Een foto of pdf waarvan de bytes in de database staan.

    Gedeelde velden voor bijlagen bij taken en bij opbouwlijsten. Inlezen,
    verkleinen en serveren staat in ``festival/files.py``.
    """

    class Kind(models.TextChoices):
        IMAGE = "foto", "Foto"
        PDF = "pdf", "Pdf"

    kind = models.CharField(max_length=4, choices=Kind.choices)
    name = models.CharField(max_length=160)
    data = models.BinaryField()
    thumbnail = models.BinaryField(blank=True, default=bytes)
    size = models.PositiveIntegerField()
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        ordering = ["uploaded_at", "pk"]

    def __str__(self):
        return self.name

    @property
    def is_image(self):
        return self.kind == self.Kind.IMAGE


class TaskAttachment(StoredFile):
    """Foto of pdf bij een taak.

    De bytes staan in de database, net als het logo van het platform: zo gaan
    ze mee in de gewone back-up en heeft de webcontainer geen schrijfbare
    schijf nodig. Foto's worden bij het uploaden verkleind (festival/files.py),
    dus een bijlage is zelden groter dan een paar honderd kB.
    """

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="attachments")

    class Meta(StoredFile.Meta):
        pass


class TaskEvent(models.Model):
    """Het logboek van een taak: reacties en wat er veranderde, in één rij."""

    class Kind(models.TextChoices):
        COMMENT = "reactie", "Reactie"
        CHANGE = "wijziging", "Wijziging"

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    text = models.TextField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return self.text[:60]

    @property
    def is_comment(self):
        return self.kind == self.Kind.COMMENT


class BuildList(models.Model):
    """Een checklist voor bouw of breek: wat er nodig is en wat er moet gebeuren op één plek.

    Bijvoorbeeld "Mainstage" of "Entree". De organisatie zet de lijst klaar,
    de opbouwploeg vinkt af op het terrein.
    """

    class Kind(models.TextChoices):
        BUILD = "opbouw", "Opbouw"
        TEARDOWN = "afbraak", "Afbraak"

    edition = models.ForeignKey(
        Edition, on_delete=models.CASCADE, related_name="build_lists"
    )
    title = models.CharField("naam", max_length=120)
    kind = models.CharField("soort", max_length=8, choices=Kind.choices, default=Kind.BUILD)
    description = models.TextField("toelichting", blank=True)
    event_day = models.ForeignKey(
        EventDay,
        verbose_name="opbouwdag",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="build_lists",
    )
    lead = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="aanspreekpunt",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    yearly = models.BooleanField(
        "elk jaar opnieuw",
        default=True,
        help_text="Bij een nieuwe editie staat deze lijst er weer, met alle regels open.",
    )
    source_list = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="copies",
    )
    # Al eens overgenomen; een verwijderde kopie komt niet opnieuw terug.
    carried_over = models.BooleanField(default=False, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["title", "pk"]

    def __str__(self):
        return self.title


class BuildItem(models.Model):
    """Een regel op een opbouwlijst: iets dat er moet zijn of moet gebeuren."""

    class Kind(models.TextChoices):
        NEEDED = "nodig", "Nodig"
        TODO = "doen", "Doen"

    build_list = models.ForeignKey(
        BuildList, on_delete=models.CASCADE, related_name="items"
    )
    kind = models.CharField("soort", max_length=5, choices=Kind.choices, default=Kind.TODO)
    text = models.CharField("wat", max_length=200)
    amount = models.CharField("hoeveel", max_length=40, blank=True)
    note = models.CharField("opmerking", max_length=200, blank=True)
    done = models.BooleanField(default=False)
    done_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    done_at = models.DateTimeField(null=True, blank=True)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["kind", "position", "pk"]

    def __str__(self):
        return self.text


class BuildAttachment(StoredFile):
    """Foto of pdf bij een opbouwlijst: hoe het eruit hoort te zien, een
    tekening, een pakbon."""

    build_list = models.ForeignKey(
        BuildList, on_delete=models.CASCADE, related_name="attachments"
    )

    class Meta(StoredFile.Meta):
        pass


class Act(models.Model):
    """Een band of artiest op het festival, met de rider als afvinklijst.

    De organisatie zet de act en de riderregels klaar. Een riderregel is een
    taak (``Task.act``, categorie Riders) en staat dus ook tussen de taken.
    Bij de act vink je in twee stappen af: vooraf *geregeld* (de taak staat
    op bezig) en op de dag zelf *klaar*.
    """

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="acts")
    name = models.CharField("naam", max_length=120)
    event_day = models.ForeignKey(
        EventDay,
        verbose_name="showdag",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="acts",
    )
    stage = models.CharField("podium", max_length=60, blank=True)
    arrival_time = models.TimeField("aankomst", null=True, blank=True)
    start_time = models.TimeField("begin optreden", null=True, blank=True)
    end_time = models.TimeField("einde optreden", null=True, blank=True)
    people = models.PositiveSmallIntegerField("aantal personen", null=True, blank=True)
    contact_name = models.CharField("contactpersoon", max_length=80, blank=True)
    contact_phone = models.CharField("telefoon", max_length=30, blank=True)
    host = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="begeleider",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    description = models.TextField("bijzonderheden", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_time", "name", "pk"]

    def __str__(self):
        return self.name

    @property
    def contact_phone_link(self):
        return dialable(self.contact_phone)


def dialable(phone):
    """Een telefoonnummer zoals een toestel het kiest: cijfers en een plus."""
    return "".join(ch for ch in phone if ch.isdigit() or ch == "+")


class ActAttachment(StoredFile):
    """De rider zelf, een stageplot of een foto bij een act."""

    act = models.ForeignKey(Act, on_delete=models.CASCADE, related_name="attachments")

    class Meta(StoredFile.Meta):
        pass


class RunItem(models.Model):
    """Een regel in het draaiboek van één dag: wat er op welk tijdstip gebeurt,
    waar, en wie het doet. De optredens staan er niet in: die komen uit de
    module Bands en worden er op het scherm tussen gezet."""

    class Kind(models.TextChoices):
        CREW = "draaiboek", "Draaiboek, voor de crew"
        PROGRAMME = "programma", "Programma, ook op het terrein"
        SHOT = "shot", "Shot of effect, voor fotografen"

    class Priority(models.TextChoices):
        MUST = "moet", "Moet"
        IMPORTANT = "belangrijk", "Belangrijk"
        NICE = "leuk", "Leuk"

    edition = models.ForeignKey(
        Edition, on_delete=models.CASCADE, related_name="run_items"
    )
    kind = models.CharField("soort", max_length=12, choices=Kind.choices, default=Kind.CREW)
    event_day = models.ForeignKey(
        EventDay, verbose_name="dag", on_delete=models.CASCADE, related_name="run_items"
    )
    start_time = models.TimeField("begin")
    end_time = models.TimeField("einde", null=True, blank=True)
    title = models.CharField("wat", max_length=160)
    location = models.CharField("waar", max_length=80, blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="wie",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    note = models.TextField("toelichting", blank=True)
    # Alleen bij een shot: hoe zwaar hij telt en welke fotograaf hem pakt. Dat
    # is een account met de module Media, of een naam zonder account.
    priority = models.CharField(
        "prioriteit", max_length=12, choices=Priority.choices, default=Priority.IMPORTANT
    )
    photographer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="fotograaf",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    photographer_name = models.CharField("fotograaf zonder account", max_length=80, blank=True)
    done = models.BooleanField(default=False)
    done_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    done_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_time", "pk"]
        indexes = [models.Index(fields=["event_day", "start_time"])]

    def __str__(self):
        return self.title

    def set_done(self, done, actor):
        self.done = done
        self.done_by = actor if done else None
        self.done_at = timezone.now() if done else None

    @property
    def taken_by(self):
        """De naam van de fotograaf van dit shot, of leeg."""
        return str(self.photographer) if self.photographer_id else self.photographer_name

    @property
    def is_free(self):
        return not self.photographer_id and not self.photographer_name


class Contact(models.Model):
    """Een leverancier, sponsor, instantie of ander contact van buiten.

    Contacten horen niet bij één editie: de tentenbouwer van dit jaar is die
    van volgend jaar. Er staan gegevens van personen in, dus alleen de
    organisatie ziet ze."""

    class Kind(models.TextChoices):
        SUPPLIER = "leverancier", "Leverancier"
        SPONSOR = "sponsor", "Sponsor"
        AUTHORITY = "overheid", "Gemeente en hulpdiensten"
        ARTIST = "artiest", "Artiesten en boekers"
        PRESS = "pers", "Pers en media"
        OTHER = "overig", "Overig"

    name = models.CharField("naam of bedrijf", max_length=160)
    kind = models.CharField(
        "soort", max_length=20, choices=Kind.choices, default=Kind.SUPPLIER
    )
    role = models.CharField("waarvoor", max_length=120, blank=True)
    # Een vrij labeltje naast de soort, bijvoorbeeld "Drank" of "Techniek".
    label = models.CharField("label", max_length=40, blank=True)
    person = models.CharField("contactpersoon", max_length=120, blank=True)
    phone = models.CharField("telefoon", max_length=40, blank=True)
    email = models.EmailField("e-mail", blank=True)
    website = models.URLField("website", blank=True)
    on_day = models.BooleanField(
        "nodig op de festivaldag",
        default=False,
        help_text="Staat dan onder Op de dag, voor wie je tijdens het festival snel moet kunnen bellen.",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ons aanspreekpunt",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    note = models.TextField("notitie", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name

    @property
    def phone_link(self):
        """Het nummer zoals een telefoon het kiest: alleen cijfers en een plus."""
        return dialable(self.phone)


class AllowanceLimits(models.Model):
    """De wettelijke maxima van de vrijwilligersvergoeding in één kalenderjaar.

    De Belastingdienst stelt ze elk jaar opnieuw vast. De app haalt ze op
    (festival/allowance.py) en zet ze hier als voorstel neer; ze gelden pas
    nadat een beheerder ze heeft bevestigd.
    """

    year = models.PositiveSmallIntegerField("jaar", unique=True)
    hourly = models.DecimalField("per uur, vanaf 21 jaar", max_digits=6, decimal_places=2)
    hourly_young = models.DecimalField("per uur, jonger dan 21", max_digits=6, decimal_places=2)
    monthly = models.DecimalField("per maand", max_digits=8, decimal_places=2)
    yearly = models.DecimalField("per jaar", max_digits=8, decimal_places=2)
    # Kwamen de bedragen van de site van de Belastingdienst, of zijn ze
    # overgenomen van het jaar ervoor omdat ophalen niet lukte?
    fetched = models.BooleanField(default=False, editable=False)
    checked_at = models.DateTimeField(null=True, blank=True, editable=False)
    confirmed_at = models.DateTimeField(null=True, blank=True, editable=False)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        ordering = ["-year"]

    def __str__(self):
        return f"Vrijwilligersvergoeding {self.year}"

    @property
    def is_confirmed(self):
        return self.confirmed_at is not None


class HandoffNonce(models.Model):
    """Een uitgegeven overstapkaartje (``festival/backstage.py``). Het
    crew-adres legt het hier vast als het een kaartje maakt; Backstage streept
    het af bij de eerste aankomst, geslaagd of niet. Een kaartje dat hier niet
    staat of al is afgestreept, geldt niet. ``session_key`` is de sessie op het
    crew-adres waar het kaartje bij hoort: de sessie op Backstage leeft zolang
    die bestaat. Rijen ouder dan een uur worden opgeruimd; het kaartje zelf
    geldt één minuut."""

    nonce = models.CharField(max_length=64, primary_key=True)
    session_key = models.CharField(max_length=40)
    used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.nonce[:8]


class Activity(models.Model):
    """Een klus waarvoor de organisatie mensen zoekt, los van de bouwdagen:
    "5 januari panelen maken, 5 mensen nodig". Vrijwilligers schrijven zich in
    de crew-app in; wie er niet meer bij past, komt op de wachtlijst en schuift
    vanzelf door als er plek vrijkomt (``festival/activities.py``)."""

    title = models.CharField("wat", max_length=120)
    date = models.DateField("datum")
    start_time = models.TimeField("van", null=True, blank=True)
    end_time = models.TimeField("tot", null=True, blank=True)
    location = models.CharField("waar", max_length=120, blank=True)
    description = models.TextField("toelichting", blank=True)
    needed = models.PositiveSmallIntegerField("mensen nodig", default=5)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", models.F("start_time").asc(nulls_first=True), "title"]
        constraints = [
            models.CheckConstraint(
                condition=Q(needed__gte=1) & Q(needed__lte=200), name="festival_activity_needed"
            )
        ]

    def __str__(self):
        return self.title


class ActivitySignup(models.Model):
    """Iemand die zich voor een activiteit heeft ingeschreven. De volgorde van
    inschrijven beslist: de eerste ``needed`` gaan mee, de rest wacht."""

    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, related_name="signups")
    volunteer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="activity_signups"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # De herinnering de dag ervoor is verstuurd.
    reminded = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["activity", "volunteer"], name="festival_one_signup_each")
        ]

    def __str__(self):
        return f"{self.volunteer_id} @ {self.activity_id}"


class CalendarFeed(models.Model):
    """De agendalink van een vrijwilliger: een geheim adres waarmee de agenda
    op de telefoon de eigen bouwdagen en klussen ophaalt (``festival/agenda.py``).
    Alleen de hash van het token staat hier; het token zelf ziet de
    vrijwilliger één keer, direct na het maken."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="calendar_feed"
    )
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"agenda van {self.user_id}"


class ShareLink(models.Model):
    """Een deellink van de showdagen (``festival/sharing.py``): een geheim adres
    waarop mensen zonder account zien wat voor hun groep bedoeld is, altijd
    zoals het nu in Showdagen staat. Per editie hoogstens één link per groep.
    Het token staat hier leesbaar, zodat de organisatie de link later opnieuw
    kan kopiëren; er staat niets anders achter dan die lijsten."""

    class Audience(models.TextChoices):
        MEDIA = "media", "Media"
        SECURITY = "beveiliging", "Beveiliging"
        CREW = "organisatie", "Organisatie en crew"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="share_links")
    audience = models.CharField("voor", max_length=12, choices=Audience.choices)
    token = models.CharField(max_length=64, unique=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["edition", "audience"], name="festival_sharelink_once"),
        ]

    def __str__(self):
        return f"deellink {self.audience} {self.edition_id}"


class WeeklyMail(models.Model):
    """Het weekoverzicht van iemand van de organisatie (festival/weekly.py):
    of het ook per mail komt, en voor welke week het al is verstuurd. Die week
    zetten is ook de claim: wie hem als eerste zet, verstuurt."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="weekly_mail"
    )
    by_mail = models.BooleanField("ook per mail", default=True)
    last_week = models.CharField(max_length=8, blank=True, editable=False)

    def __str__(self):
        return f"weekoverzicht van {self.user_id}"


class PrintItem(models.Model):
    """Een regel van de bestellijst voor drukwerk: wat er bij TVE besteld wordt
    (een banner, een bord, een sticker), op welk formaat, in welk materiaal en
    hoe vaak. Zie docs/VORMGEVING.md.

    De bestandsnaam is de sleutel bij TVE: hun systeem koppelt een pdf aan een
    regel op de naam. Een ingevulde naam blijft letterlijk staan; is hij leeg,
    dan maakt de app hem uit naam, formaat, materiaal en aantal
    (``festival/drukwerk/naming.py``).

    Met ``design_needed`` en een ``template`` maakt de app het ontwerp zelf, in
    de huisstijl (``festival/drukwerk/render.py``). Zonder template is het werk
    voor de vormgever.
    """

    class Status(models.TextChoices):
        BLOCKED = "niet_starten", "Kan niet starten"
        READY = "kan_starten", "Kan starten"
        DONE = "gereed", "Gereed"
        ORDERED = "besteld", "Besteld"

    class Template(models.TextChoices):
        BOARD = "bord", "Bord met regels (dranklijst, huisregels)"
        SIGN = "pictogram", "Grote tekst met pictogram (uitgang, niet roken)"
        COINS = "munten", "Muntlijst"
        NUMBERS = "nummers", "Genummerde reeks (fietsenstalling)"
        PATTERN = "patroon", "KOZ herhaald (DJ-booth)"
        TIMETABLE = "timetable", "Timetable van een dag"

    class Icon(models.TextChoices):
        EXIT_RIGHT = "uitgang_rechts", "Uitgang naar rechts"
        EXIT_LEFT = "uitgang_links", "Uitgang naar links"
        ARROW_RIGHT = "pijl_rechts", "Pijl naar rechts"
        ARROW_LEFT = "pijl_links", "Pijl naar links"
        NO_SMOKING = "niet_roken", "Verboden te roken"
        BIKE = "fiets", "Fiets"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="print_items")
    name = models.CharField("naam", max_length=120)
    group = models.CharField(
        "onderdeel", max_length=60, blank=True, help_text="Bijvoorbeeld Stages of Veiligheid."
    )
    filename = models.CharField(
        "bestandsnaam",
        max_length=160,
        blank=True,
        help_text="Laat leeg, dan maakt de app hem uit naam, formaat, materiaal en aantal.",
    )
    deadline = models.DateField("deadline", null=True, blank=True)
    status = models.CharField(
        "status", max_length=14, choices=Status.choices, default=Status.BLOCKED
    )
    checked = models.CharField("controle KOZ", max_length=120, blank=True)
    note = models.TextField("opmerking", blank=True)
    width = models.PositiveIntegerField("breedte (mm)", null=True, blank=True)
    height = models.PositiveIntegerField("hoogte (mm)", null=True, blank=True)
    size_note = models.CharField(
        "formaat in woorden", max_length=60, blank=True, help_text="Als er nog geen maat is, zoals 'zie bijlage'."
    )
    quantity = models.PositiveIntegerField("aantal", null=True, blank=True)
    quantity_note = models.CharField("aantal in woorden", max_length=60, blank=True)
    material = models.CharField("materiaal", max_length=14, blank=True)
    material_other = models.CharField(
        "ander materiaal", max_length=40, blank=True, help_text="Wat TVE niet automatisch verwerkt, zoals sticker."
    )
    area = models.CharField(
        "area", max_length=40, blank=True, help_text="Komt bij een gezoomde banner in een rood vlak achter op de zoom."
    )
    order = models.CharField("bestelling", max_length=120, blank=True)
    design_needed = models.BooleanField("ontwerp nodig", default=False)
    template = models.CharField("ontwerp", max_length=12, choices=Template.choices, blank=True)
    title = models.CharField("grote tekst", max_length=80, blank=True, help_text="Leeg: de naam.")
    content = models.TextField(
        "tekst op het ontwerp",
        blank=True,
        help_text="Een regel per regel. 'Bier | 1' zet de 1 rechts met puntjes ertussen; een lege regel begint een nieuw blok.",
    )
    icon = models.CharField("pictogram", max_length=16, choices=Icon.choices, blank=True)
    event_day = models.ForeignKey(
        EventDay, verbose_name="dag", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        help_text="Voor een timetable: de bands van deze dag.",
    )
    position = models.PositiveIntegerField(default=0, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, editable=False, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["group", "position", "name", "pk"]
        indexes = [models.Index(fields=["edition", "status"])]

    def __str__(self):
        return self.name

    @property
    def auto_filename(self):
        from .drukwerk.naming import make_filename

        return make_filename(self.name, self.width, self.height, self.material, self.quantity)

    @property
    def effective_filename(self):
        return self.filename or self.auto_filename

    @property
    def filename_problems(self):
        from .drukwerk.naming import problems

        if not self.material and not self.filename:
            # Geen materiaal van TVE (een sticker, een ticket): dan gaat het niet
            # door hun automatische verwerking en is er niets te controleren.
            return []
        return problems(self.effective_filename, self.width, self.height, self.material, self.quantity)

    @property
    def size_label(self):
        if self.width and self.height:
            return f"{self.width} × {self.height} mm"
        return self.size_note

    @property
    def quantity_label(self):
        if self.quantity:
            return f"{self.quantity}×" + (f" ({self.quantity_note})" if self.quantity_note else "")
        return self.quantity_note

    @property
    def material_label(self):
        return self.material or self.material_other

    @property
    def can_render(self):
        return bool(self.template and self.width and self.height)
