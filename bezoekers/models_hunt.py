"""De speurtocht van KOZ Kids: "Bouw de robot" (docs/BEZOEKERS.md).

Op het terrein staan borden met een QR-code; elk bord is een onderdeel van de
robot. Per bord en per niveau is er een opdracht. Het spel zelf speelt zich op
de telefoon af, zonder netwerk en zonder account: de server kent geen spelers
en geen voortgang. Alleen het uitgeven van de beloning wordt hier bewaard,
zodat de infostand een diploma niet twee keer beloont.
"""

import hashlib
import secrets
import unicodedata

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models

from festival.models import Edition

# Zonder tekens die op elkaar lijken (0/O, 1/I/L, 2/Z, 5/S, 8/B), want een
# kind typt de code soms over van het bord.
CODE_ALPHABET = "ACDEFHJKMNPRTUVWXY34679"
CODE_LENGTH = 5
LETTER = RegexValidator(r"^[A-Za-z]?$", "Eén letter, of leeg.")


def new_code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def diploma_code_ok(code):
    """Klopt het controleteken van een diplomacode? Zelfde som als
    diplomaCode() in kids.js: vijf tekens plus één controleteken. Wie de app
    leest kan een geldige code maken; het vangt verzonnen en verkeerd
    overgetypte codes."""
    if len(code) != 6 or any(ch not in CODE_ALPHABET for ch in code):
        return False
    total = sum((i + 1) * CODE_ALPHABET.index(ch) for i, ch in enumerate(code[:5]))
    return CODE_ALPHABET[total % len(CODE_ALPHABET)] == code[5]


def normalise(text):
    """Hoe een antwoord vergeleken wordt: zonder hoofdletters, accenten,
    spaties en leestekens. "Het Reuzenrad!" en "reuzenrad" zijn dan niet
    gelijk, "Reuzenrad" en "reuzenrad " wel."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def secret_hash(value):
    """De vorm waarin een code van een bord of een vereniging in het pakket
    staat. Geen echte beveiliging (de codes zijn kort), wel genoeg om ze niet
    gewoon uit het pakket te kunnen lezen. De app rekent hetzelfde uit."""
    return hashlib.sha256(f"koz-robot:{normalise(value)}".encode()).hexdigest()


class Hunt(models.Model):
    """De speurtocht van één editie, met de schakelaar voor het publiek."""

    edition = models.OneToOneField(Edition, on_delete=models.CASCADE, related_name="hunt")
    title = models.CharField("naam", max_length=60, default="Bouw de robot")
    intro = models.TextField(
        "uitleg voor de kinderen",
        max_length=600,
        blank=True,
        default="Zoek de robotborden op het terrein. Bij elk bord krijg je een opdracht. "
        "Doe je hem goed, dan krijg je een onderdeel van de robot. Heb je ze allemaal? "
        "Dan is je robot klaar en haal je je beloning bij de infostand.",
    )
    reward = models.CharField(
        "beloning", max_length=160, blank=True, default="Een robotsticker en een extra ranja."
    )
    master_reward = models.CharField(
        "extra voor wie de geheime code kraakt",
        max_length=160,
        blank=True,
        default="Een button 'Meester-uitvinder'.",
    )
    codeword = models.CharField(
        "geheime code (Meester-uitvinder)",
        max_length=12,
        blank=True,
        help_text="Het woord dat de letters van de posten samen vormen, bijvoorbeeld ROBOT.",
    )
    reward_place = models.CharField(
        "waar de beloning ligt", max_length=80, blank=True, default="de infostand"
    )
    stage_code = models.CharField(
        "podiumcode",
        max_length=12,
        blank=True,
        help_text="Een woord dat het kinderpodium op vaste tijden omroept. Wie het intypt, "
        "krijgt een extra voor zijn robot. Leeg: geen podiumcode.",
    )
    stage_when = models.CharField(
        "wanneer de podiumcode klinkt",
        max_length=100,
        blank=True,
        default="Luister bij het kinderpodium: daar roepen ze hem een paar keer om.",
    )
    published = models.BooleanField("zichtbaar in de app", default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.title} ({self.edition})"


class HuntPost(models.Model):
    """Eén bord op het terrein, dus één onderdeel van de robot."""

    hunt = models.ForeignKey(Hunt, on_delete=models.CASCADE, related_name="posts")
    number = models.PositiveSmallIntegerField("nummer")
    part = models.CharField("onderdeel", max_length=40, help_text="Bijvoorbeeld Antenne of Linkerarm.")
    place = models.CharField("plek op het terrein", max_length=60, blank=True)
    poi = models.ForeignKey(
        "bezoekers.Poi",
        verbose_name="punt op de kaart",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    code = models.CharField(
        "code op het bord",
        max_length=CODE_LENGTH,
        default=new_code,
        help_text="Staat onder de QR-code, voor wie niet kan scannen.",
    )
    bonus = models.BooleanField(
        "gouden tandwiel (bonus)",
        default=False,
        help_text="Een extra goed verstopt bord. Telt niet mee voor een complete robot.",
    )
    active = models.BooleanField("doet mee", default=True)
    parent_tip = models.CharField(
        "tip voor de ouder",
        max_length=200,
        blank=True,
        help_text="Waar je het samen over kunt hebben, of hoe je helpt zonder het antwoord te verklappen.",
    )

    class Meta:
        ordering = ["bonus", "number", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["hunt", "number"], name="bezoekers_hunt_post_number"),
            models.UniqueConstraint(fields=["hunt", "code"], name="bezoekers_hunt_post_code"),
        ]

    def __str__(self):
        return f"{self.number}. {self.part}"


class HuntTask(models.Model):
    """De opdracht bij een bord voor één niveau."""

    class Level(models.TextChoices):
        ROBOTJE = "robotje", "Robotje (0–5 jaar, samen met een ouder)"
        UITVINDER = "uitvinder", "Uitvinder (6–8 jaar)"
        MEESTER = "meester", "Meester-uitvinder (9–12 jaar)"

    class Kind(models.TextChoices):
        SCAN = "scan", "Scan het bord en klaar"
        CONFIRM = "doe", "Doe-opdracht, de ouder bevestigt (zoek iets, beweeg, luister)"
        NUMBER = "getal", "Getal invullen (tellen, som)"
        CHOICE = "keuze", "Meerkeuze (ook tandwiel-logica, kaartlezen)"
        TEXT = "woord", "Woord invullen (raadsel)"
        PUZZLE = "puzzel", "Schuifpuzzel"
        MEMORY = "memory", "Memory"
        CLUB = "vereniging", "Vereniging-code (de vereniging geeft een code)"

    post = models.ForeignKey(HuntPost, on_delete=models.CASCADE, related_name="tasks")
    level = models.CharField("niveau", max_length=10, choices=Level.choices)
    kind = models.CharField("soort opdracht", max_length=10, choices=Kind.choices, default=Kind.SCAN)
    prompt = models.TextField("opdracht", max_length=400, blank=True)
    options = models.TextField(
        "keuzes",
        max_length=400,
        blank=True,
        help_text="Bij meerkeuze: elke keuze op een eigen regel, hoogstens zes.",
    )
    answer = models.CharField(
        "antwoord",
        max_length=80,
        blank=True,
        help_text="Bij woord: meerdere goede antwoorden scheiden met |. Bij meerkeuze: de goede keuze.",
    )
    hint = models.CharField("hint (na 2 keer fout)", max_length=200, blank=True)
    letter = models.CharField(
        "letter voor de geheime code", max_length=1, blank=True, validators=[LETTER]
    )

    class Meta:
        ordering = ["post", "level"]
        constraints = [
            models.UniqueConstraint(fields=["post", "level"], name="bezoekers_hunt_task_level"),
        ]

    def __str__(self):
        return f"{self.post} · {self.get_level_display()}"

    def option_list(self):
        return [line.strip() for line in self.options.splitlines() if line.strip()][:6]


class HuntReward(models.Model):
    """Een uitgegeven beloning, op de code van het diploma. Zo krijgt een
    diploma er maar één. Er staat niets in dat naar een kind leidt: de code
    maakt de telefoon zelf willekeurig aan."""

    hunt = models.ForeignKey(Hunt, on_delete=models.CASCADE, related_name="rewards")
    code = models.CharField("diplomacode", max_length=8)
    level = models.CharField("niveau", max_length=10, choices=HuntTask.Level.choices, blank=True)
    master = models.BooleanField("geheime code gekraakt", default=False)
    issued_at = models.DateTimeField(auto_now_add=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-issued_at"]
        constraints = [
            models.UniqueConstraint(fields=["hunt", "code"], name="bezoekers_hunt_reward_code"),
        ]

    def __str__(self):
        return self.code
