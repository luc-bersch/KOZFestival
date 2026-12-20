"""Sponsoring en vrijkaarten.

- ``Package``: een sponsorpakket van één editie (bedrag, tegenprestaties,
  vrijkaarten, aantal beschikbaar). Elk jaar opnieuw, met de pakketten van
  vorig jaar als basis.
- ``Relation``: een sponsor. Relaties komen uit WeFact (debiteuren) en horen
  niet bij één editie.
- ``Deal``: wat één relatie in één editie sponsort, met regels (``DealLine``):
  pakketten, maatwerk en bijgekochte tickets. De deal draagt de status en de
  WeFact-factuur.
- ``FreeTicket``: een regel op de lijst met vrijkaarten. Een toegezegde deal
  met vrijkaarten zet zijn regel daar zelf neer (``services.sync_free_tickets``).
- ``Config``: één rij met de instellingen (hoe facturen ontstaan).

Alle bedragen zijn exclusief btw. Pakketten en maatwerk gaan tegen het hoge
tarief, bijgekochte tickets tegen het lage (zie ``DealLine.vat_rate``).
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from festival.models import Edition

MONEY = {"max_digits": 9, "decimal_places": 2}
MAX_AMOUNT = Decimal("999999.99")
VAT_HIGH = Decimal("21")
VAT_LOW = Decimal("9")


class AppLogo(models.TextChoices):
    """Of het logo van de sponsor in de bezoekersapp staat (tegel "Mede
    mogelijk gemaakt door"), en hoe groot."""

    NONE = "nee", "Nee"
    NORMAL = "normaal", "Ja"
    LARGE = "groot", "Ja, groot en bovenaan"


APP_LOGO_RANK = {AppLogo.NONE: 0, AppLogo.NORMAL: 1, AppLogo.LARGE: 2}


class WebTier(models.TextChoices):
    """In welke categorie het logo van de sponsor op de website staat
    (koz-festival.nl/sponsors). De website haalt dit zelf op."""

    NONE = "nee", "Niet op de website"
    BRONZE = "brons", "Brons"
    SILVER = "zilver", "Zilver"
    GOLD = "goud", "Goud"
    MAIN = "hoofd", "Hoofdsponsor"
    STAGE = "stage", "Stagepartner"


WEB_TIER_RANK = {
    WebTier.NONE: 0, WebTier.BRONZE: 1, WebTier.SILVER: 2, WebTier.GOLD: 3, WebTier.MAIN: 4, WebTier.STAGE: 5,
}
# Onder het logo van een hoofdsponsor of stagepartner staat wat hij is, tenzij
# de deal een eigen tekst heeft ("Mainstage-partner").
WEB_TIER_LABEL = {WebTier.MAIN: "Hoofdsponsor", WebTier.STAGE: "Stagepartner"}
# Vanaf dit bedrag (excl. btw, zonder tickets) is een sponsor hoofdsponsor,
# zoals in de sponsorbrochure staat.
WEB_MAIN_FROM = Decimal("2500")


class Package(models.Model):
    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="sponsor_packages")
    number = models.PositiveSmallIntegerField(
        "nummer",
        validators=[MinValueValidator(1), MaxValueValidator(999)],
        help_text="Het nummer uit de brochure; bepaalt ook de volgorde.",
    )
    name = models.CharField("naam", max_length=120)
    group = models.CharField(
        "groep",
        max_length=60,
        blank=True,
        help_text="Bijvoorbeeld Crewshirts of Hoofdsponsor. Pakketten met dezelfde groep staan bij elkaar.",
    )
    price = models.DecimalField(
        "bedrag excl. btw",
        **MONEY,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(MAX_AMOUNT)],
    )
    benefits = models.TextField(
        "tegenprestaties",
        blank=True,
        help_text="Eén per regel, bijvoorbeeld: Logo op de website.",
    )
    free_tickets = models.PositiveSmallIntegerField(
        "vrijkaarten", default=0, validators=[MaxValueValidator(500)]
    )
    available = models.PositiveSmallIntegerField(
        "aantal beschikbaar",
        null=True,
        blank=True,
        validators=[MaxValueValidator(999)],
        help_text="Leeg = onbeperkt.",
    )
    note = models.CharField(
        "opmerking", max_length=200, blank=True, help_text="Bijvoorbeeld: gaat door vanaf 6 sponsoren."
    )
    app_logo = models.CharField(
        "logo in de bezoekersapp",
        max_length=8,
        choices=AppLogo.choices,
        default=AppLogo.NONE,
        help_text="Het logo van de sponsor op de tegel Mede mogelijk gemaakt door.",
    )
    web_tier = models.CharField(
        "plek op de website",
        max_length=8,
        choices=WebTier.choices,
        default=WebTier.NONE,
        help_text="De categorie op koz-festival.nl. Een deal vanaf € 2.500 (excl. btw, zonder tickets) is minstens Hoofdsponsor.",
    )
    active = models.BooleanField(
        "te kiezen bij een deal", default=True, help_text="Uit: het pakket blijft staan bij bestaande deals."
    )

    class Meta:
        ordering = ["number", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["edition", "number"], name="sponsoring_package_number_per_edition"
            )
        ]

    def __str__(self):
        return f"{self.number:02d} · {self.name}"

    @property
    def benefit_lines(self):
        return [line.strip() for line in self.benefits.splitlines() if line.strip()]


class Relation(models.Model):
    """Een sponsor. De gegevens komen uit WeFact; ``debtor_code`` is daar het
    debiteurnummer. Leeg = nog niet gekoppeld (bijvoorbeeld uit de Excel-import)."""

    name = models.CharField("bedrijf of naam", max_length=160)
    contact_person = models.CharField("contactpersoon", max_length=120, blank=True)
    email = models.EmailField("e-mail", blank=True)
    # Alleen hier bijgehouden; zo staat een sponsor ook met nummer in Contacten.
    phone = models.CharField("telefoon", max_length=40, blank=True)
    debtor_code = models.CharField("debiteurnummer in WeFact", max_length=40, blank=True)
    wefact_id = models.CharField(max_length=40, blank=True, editable=False)
    note = models.TextField("notitie", blank=True)
    # Alleen nodig voor een sponsor die nog niet in WeFact staat: bij de eerste
    # factuur maakt de app daar de klant mee aan (``services.ensure_debtor``).
    address = models.CharField("adres", max_length=120, blank=True, help_text="Straat en huisnummer.")
    zipcode = models.CharField("postcode", max_length=12, blank=True)
    city = models.CharField("plaats", max_length=80, blank=True)
    country = models.CharField(
        "land", max_length=2, default="NL", help_text="De code van twee letters, bijvoorbeeld NL of BE."
    )
    coc_number = models.CharField("KvK-nummer", max_length=20, blank=True)
    vat_number = models.CharField("btw-nummer", max_length=20, blank=True)
    website = models.URLField(
        "website", max_length=300, blank=True, help_text="Een tik op het logo in de bezoekersapp opent dit adres."
    )
    # De hash van het logo (``RelationLogo``); leeg = geen logo. Staat in het
    # adres van de afbeelding, zodat een nieuw logo meteen zichtbaar is.
    logo_hash = models.CharField(max_length=16, blank=True, editable=False)
    synced_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["debtor_code"],
                condition=~Q(debtor_code=""),
                name="sponsoring_relation_one_per_debtor",
            )
        ]

    def __str__(self):
        return self.name

    @property
    def linked(self):
        return bool(self.debtor_code)

    # Wat WeFact nodig heeft om een nette factuur te kunnen sturen.
    DEBTOR_FIELDS = (("address", "adres"), ("zipcode", "postcode"), ("city", "plaats"), ("email", "e-mail"))

    @property
    def missing_for_debtor(self):
        """De gegevens die nog ontbreken om deze sponsor als klant in WeFact
        aan te maken. Leeg voor wie daar al staat."""
        if self.linked:
            return []
        return [label for field, label in self.DEBTOR_FIELDS if not getattr(self, field)]


class RelationLogo(models.Model):
    """Het logo van een sponsor, verkleind tot JPEG (bezoekers/images.py).
    Een eigen tabel, zodat de afbeelding niet meekomt met elke lijst van
    relaties en deals. Eén plek: de bezoekersapp toont dit bij elke deal die
    er recht op geeft."""

    relation = models.OneToOneField(
        Relation, on_delete=models.CASCADE, primary_key=True, related_name="logo_file"
    )
    data = models.BinaryField()


class Deal(models.Model):
    class Status(models.TextChoices):
        PROPOSED = "voorgesteld", "Voorgesteld"
        AGREED = "toegezegd", "Toegezegd"
        # Er staat een conceptfactuur in WeFact die nog niet is verstuurd.
        CONCEPT = "concept", "Factuur in concept"
        INVOICED = "gefactureerd", "Factuur verstuurd"
        PAID = "betaald", "Betaald"
        LOST = "afgevallen", "Afgevallen"

    # Vanaf deze standen telt een deal mee als verkocht en staan zijn
    # vrijkaarten op de lijst.
    CONFIRMED = (Status.AGREED, Status.CONCEPT, Status.INVOICED, Status.PAID)

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="sponsor_deals")
    relation = models.ForeignKey(
        Relation, verbose_name="sponsor", on_delete=models.PROTECT, related_name="deals"
    )
    status = models.CharField(
        "status", max_length=14, choices=Status.choices, default=Status.PROPOSED
    )
    agreed_on = models.DateField("datum toezegging", null=True, blank=True)
    free_tickets_override = models.PositiveSmallIntegerField(
        "vrijkaarten (zelf bepalen)",
        null=True,
        blank=True,
        validators=[MaxValueValidator(2000)],
        help_text="Leeg = het totaal uit de pakketten.",
    )
    logo_received = models.BooleanField("logo ontvangen", default=False)
    app_logo = models.CharField(
        "logo in de bezoekersapp",
        max_length=8,
        choices=[("", "Volgens de pakketten"), *AppLogo.choices],
        blank=True,
        default="",
        help_text="Alleen invullen om af te wijken van wat de pakketten zeggen.",
    )
    web_tier = models.CharField(
        "plek op de website",
        max_length=8,
        choices=[("", "Volgens de pakketten"), *WebTier.choices],
        blank=True,
        default="",
        help_text="Alleen invullen om af te wijken van wat de pakketten zeggen.",
    )
    web_label = models.CharField(
        "tekst onder het logo op de website",
        max_length=40,
        blank=True,
        default="",
        help_text="Bijvoorbeeld Mainstage-partner. Leeg laten: bij een hoofdsponsor of stagepartner staat dat er vanzelf.",
    )
    note = models.TextField("notitie", blank=True)

    # De factuur in WeFact. ``invoice_id`` is daar de Identifier; de code is
    # eerst een conceptnummer en na versturen het factuurnummer.
    invoice_id = models.CharField(max_length=40, blank=True, editable=False)
    invoice_code = models.CharField(max_length=60, blank=True, editable=False)
    invoice_status = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    invoice_amount = models.DecimalField(**MONEY, null=True, blank=True, editable=False)
    invoice_outstanding = models.DecimalField(**MONEY, null=True, blank=True, editable=False)
    invoice_checked_at = models.DateTimeField(null=True, blank=True, editable=False)
    invoice_error = models.CharField(max_length=300, blank=True, editable=False)
    # Gezet vlak voordat de app WeFact vraagt een factuur te maken of te
    # versturen, en weer leeg zodra de uitkomst vaststaat. Blijft het staan,
    # dan is niet bekend of WeFact het verzoek heeft uitgevoerd: de app doet
    # het dan niet nog een keer (``services.create_invoice``).
    invoice_busy_since = models.DateTimeField(null=True, blank=True, editable=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["relation__name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["edition", "relation"], name="sponsoring_one_deal_per_relation"
            )
        ]

    def __str__(self):
        return f"{self.relation} · {self.edition}"

    @property
    def confirmed(self):
        return self.status in self.CONFIRMED

    @property
    def has_invoice(self):
        return bool(self.invoice_id)

    @property
    def invoice_busy(self):
        return self.invoice_busy_since is not None

    @property
    def invoice_unknown(self):
        """Er is een factuur gevraagd, maar onbekend of WeFact hem heeft gemaakt."""
        return self.invoice_busy and not self.has_invoice

    @property
    def lines_locked(self):
        return self.has_invoice or self.invoice_busy

    @property
    def invoice_is_concept(self):
        return self.has_invoice and self.invoice_status == 0

    @property
    def invoice_is_void(self):
        """Gecrediteerd of vervallen in WeFact: er hoeft niets meer betaald."""
        return self.has_invoice and self.invoice_status in (8, 9)

    @property
    def invoice_detachable(self):
        return self.has_invoice and self.invoice_status in (0, None, 8, 9)

    @property
    def invoice_label(self):
        return INVOICE_STATES.get(self.invoice_status, "Onbekend") if self.has_invoice else ""


# De standen van een factuur in WeFact (veld Status).
INVOICE_STATES = {
    0: "Concept",
    2: "Verzonden",
    3: "Deels betaald",
    4: "Betaald",
    8: "Creditfactuur",
    9: "Vervallen",
}


class TicketType(models.Model):
    """Een soort ticket van deze editie (KOZ Cantus, KOZ Weekender, KOZ Kids
    kind). De prijs is de gewone verkoopprijs, inclusief 9% btw; een deal
    rekent daarmee, met korting of gratis."""

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="ticket_types")
    name = models.CharField("naam", max_length=60)
    price = models.DecimalField(
        "prijs incl. btw",
        **MONEY,
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("9999.99"))],
        help_text="De gewone verkoopprijs per ticket, inclusief 9% btw.",
    )
    position = models.PositiveSmallIntegerField("volgorde", default=0)
    active = models.BooleanField(
        "te kiezen", default=True, help_text="Uit: blijft staan waar hij al gebruikt is."
    )

    class Meta:
        ordering = ["position", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["edition", "name"], name="sponsoring_ticket_type_name")
        ]

    def __str__(self):
        return self.name


class DealLine(models.Model):
    class Kind(models.TextChoices):
        PACKAGE = "pakket", "Pakket"
        CUSTOM = "maatwerk", "Maatwerk"
        TICKETS = "tickets", "Tickets"

    deal = models.ForeignKey(Deal, on_delete=models.CASCADE, related_name="lines")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.PACKAGE)
    package = models.ForeignKey(
        Package,
        verbose_name="pakket",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="lines",
    )
    description = models.CharField("omschrijving", max_length=200)
    quantity = models.PositiveSmallIntegerField(
        "aantal", default=1, validators=[MinValueValidator(1), MaxValueValidator(5000)]
    )
    unit_price = models.DecimalField(
        "bedrag per stuk excl. btw",
        **MONEY,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(MAX_AMOUNT)],
    )
    free_tickets = models.PositiveSmallIntegerField(
        "vrijkaarten", default=0, validators=[MaxValueValidator(2000)]
    )
    # Een regel met tickets van één soort. ``tickets`` is het aantal kaarten;
    # ``quantity`` is dan 1 en ``unit_price`` het hele bedrag exclusief btw,
    # zodat het bedrag inclusief btw op de cent klopt. ``discount`` is de
    # korting in procenten; 100 is gratis, en dan zijn het vrijkaarten.
    ticket_type = models.ForeignKey(
        TicketType, null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )
    tickets = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(5000)])
    discount = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(100)])

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return self.description

    @property
    def is_ticket_line(self):
        return self.kind == self.Kind.TICKETS and self.tickets > 0

    @property
    def is_gift(self):
        return self.is_ticket_line and self.discount == 100

    @property
    def amount(self):
        return self.unit_price * self.quantity

    @property
    def vat_rate(self):
        """Tickets gaan tegen het lage tarief, de rest tegen het hoge."""
        return VAT_LOW if self.kind == self.Kind.TICKETS else VAT_HIGH


class FreeTicket(models.Model):
    class Category(models.TextChoices):
        GENERAL = "algemeen", "Algemeen"
        SPONSOR = "sponsoring", "Sponsoring"
        VOLUNTEER = "vrijwilligers", "Vrijwilligers"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="free_tickets")
    category = models.CharField(
        "categorie", max_length=14, choices=Category.choices, default=Category.GENERAL
    )
    name = models.CharField("voor wie", max_length=160)
    count = models.PositiveSmallIntegerField(
        "aantal", validators=[MinValueValidator(1), MaxValueValidator(2000)]
    )
    # Gevuld bij een regel die uit een deal komt; die regel volgt de deal.
    deal = models.OneToOneField(
        Deal, null=True, blank=True, editable=False, on_delete=models.CASCADE, related_name="ticket_row"
    )
    handed_out = models.BooleanField("uitgegeven", default=False)
    note = models.CharField("notitie", max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category", "name", "pk"]

    def __str__(self):
        return f"{self.name} ({self.count})"


class FreeTicketType(models.Model):
    """Hoeveel van de kaarten van een regel van welke ticketsoort zijn."""

    ticket = models.ForeignKey(FreeTicket, on_delete=models.CASCADE, related_name="types")
    ticket_type = models.ForeignKey(TicketType, on_delete=models.PROTECT, related_name="free_rows")
    count = models.PositiveSmallIntegerField(validators=[MaxValueValidator(2000)])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["ticket", "ticket_type"], name="sponsoring_ticket_type_once")
        ]


class Config(models.Model):
    """De instellingen van sponsoring: altijd één rij (``Config.load()``)."""

    class InvoiceMode(models.TextChoices):
        MANUAL = "handmatig", "Handmatig: ik maak de factuur zelf met de knop"
        CONCEPT = "concept", "Bij toezegging vanzelf een conceptfactuur in WeFact"
        SEND = "versturen", "Bij toezegging vanzelf een factuur maken en versturen"

    invoice_mode = models.CharField(
        "facturen", max_length=10, choices=InvoiceMode.choices, default=InvoiceMode.MANUAL
    )
    # Standaard uit: de app maakt dan alleen concepten, die je in WeFact
    # nakijkt en daar verstuurt. Zo gaat er nooit per ongeluk een factuur de
    # deur uit. Alleen een beheerder zet dit aan.
    sending_enabled = models.BooleanField(
        "facturen versturen vanuit de app",
        default=False,
        help_text="Uit: de app maakt alleen conceptfacturen; versturen doe je in WeFact zelf.",
    )
    relations_synced_at = models.DateTimeField(null=True, blank=True, editable=False)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    @property
    def effective_mode(self):
        """Wat er bij een toezegging echt gebeurt: zonder ``sending_enabled``
        wordt versturen een concept."""
        if self.invoice_mode == self.InvoiceMode.SEND and not self.sending_enabled:
            return self.InvoiceMode.CONCEPT
        return self.invoice_mode
