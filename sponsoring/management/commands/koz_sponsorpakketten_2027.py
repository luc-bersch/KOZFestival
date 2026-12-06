"""Eén keer: de sponsorpakketten van 2027 klaarzetten (6 december 2026).

Op verzoek van de eigenaar, uit de sponsorbrochure van KOZ 2027: de twintig
vaste pakketten met hun bedrag (exclusief btw), tegenprestaties, vrijkaarten
en het aantal dat er van beschikbaar is. Maatwerk en KOZ Kids hebben geen
vaste prijs; die leg je per deal vast als maatwerk.

Draait bij elke start (scripts/railway_start.sh), maar doet alleen iets voor
de editie KOZ 2027, zolang die nog geen pakketten heeft en er geen regel
``sponsoring.auto_packages_2027`` in het auditlog staat. Wie de pakketten
daarna aanpast of weghaalt, houdt zijn eigen versie.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from festival.models import Edition
from sponsoring.models import Package
from uren.audit import record_event
from uren.models import AuditEvent

MARKER = "sponsoring.auto_packages_2027"
EDITION = "KOZ 2027"

TOWER = "Vermelding op de sponsortoren en de website"
TOUR = "Uitnodiging voor de rondleiding en sponsorborrel"
SHIRT = "Crewshirts"
SITE = "Op het terrein"
MAIN = "Hoofdsponsor"

# nummer, naam, groep, bedrag, vrijkaarten, aantal beschikbaar, tegenprestaties, opmerking
PACKAGES = [
    (1, "Brons", "Pakket", 300, 2, None, ["Naamsvermelding op de website", "Vermelding op de sponsortoren"], ""),
    (
        2, "Zilver", "Pakket", 475, 4, None,
        ["Logo op de website", "Vermelding op de sponsortoren", "Vermelding in het KOZ Cantus-boekje"], "",
    ),
    (
        3, "Goud", "Pakket", 700, 5, None,
        [
            "Logo op de website",
            "Vermelding op de sponsortoren",
            "Vermelding op alle entreetickets",
            "Rondleiding en sponsorborrel op vrijdagmiddag 7 mei",
        ],
        "",
    ),
    (4, "Crewshirt Cantus + Tribute - mouw", SHIRT, 400, 4, 2, [], ""),
    (5, "Crewshirt Cantus + Tribute - achterkant", SHIRT, 500, 4, 3, [], ""),
    (6, "Crewshirt Cantus + Tribute - voorkant", SHIRT, 650, 4, 3, [], ""),
    (7, "Crewshirt Festival - mouw", SHIRT, 500, 4, 2, [], ""),
    (8, "Crewshirt Festival - achterkant", SHIRT, 650, 4, 3, [], ""),
    (9, "Crewshirt Festival - voorkant", SHIRT, 750, 5, 3, [], ""),
    (10, "Toiletsponsor", SITE, 1000, 5, 1, [], ""),
    (11, "Reuzenradsponsor", SITE, 1250, 5, 12, [], "Gaat door vanaf 6 sponsoren."),
    (12, "Weekend-bandje", SITE, 1500, 5, 2, [], ""),
    (13, "Muntautomaatsponsor", SITE, 2000, 8, 1, [], ""),
    (14, "Festival-bandje", MAIN, 2500, 10, 2, [], ""),
    (15, "Munten", MAIN, 2500, 10, 2, [], ""),
    (16, "Fotobooth", MAIN, 3000, 10, 1, [], ""),
    (17, "Hang out-sponsor", MAIN, 3000, 10, 1, [], ""),
    (18, "KOZ Groove stage-sponsor", MAIN, 3500, 10, 1, [], ""),
    (19, "Terreinbarsponsor", MAIN, 4000, 10, 1, [], ""),
    (20, "KOZ Harder stage-sponsor", MAIN, 5000, 10, 1, [], ""),
]


def packages(edition):
    for number, name, group, price, tickets, available, benefits, note in PACKAGES:
        if number >= 4:
            # Geldt voor alle pakketten vanaf de crewshirts.
            benefits = [*benefits, TOWER, TOUR]
        yield Package(
            edition=edition,
            number=number,
            name=name,
            group=group,
            price=Decimal(price),
            free_tickets=tickets,
            available=available,
            benefits="\n".join(benefits),
            note=note,
        )


class Command(BaseCommand):
    help = "Zet de sponsorpakketten van KOZ 2027 één keer klaar (zie de uitleg in het bestand)."

    def handle(self, *args, **options):
        edition = Edition.current()
        if edition is None or edition.name != EDITION:
            return
        if AuditEvent.objects.filter(action=MARKER).exists():
            return
        with transaction.atomic():
            created = 0
            if not Package.objects.filter(edition=edition).exists():
                created = len(Package.objects.bulk_create(packages(edition)))
            record_event(MARKER, target=edition, details={"created": created})
        self.stdout.write(f"Sponsorpakketten 2027 klaargezet: {created}")
