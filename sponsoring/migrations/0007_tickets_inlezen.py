"""Gegevens bij 0006, apart van het schema (Postgres weigert een
schemawijziging in dezelfde transactie als rijen met wachtende triggers).

- Een toegezegde deal met een conceptfactuur krijgt de status "Factuur in
  concept".
- De huidige editie krijgt de ticketsoorten met de early-birdprijzen van de
  website (inclusief btw). KOZ Kids heeft daar geen prijs: die staat op nul
  tot iemand hem invult.
- De verdeling van vrijkaarten over showdagen wordt een verdeling over
  ticketsoorten: de soort die bij de dag hoort.
"""

from decimal import Decimal

from django.db import migrations

TYPES = [
    ("KOZ Kids kind", "0"),
    ("KOZ Kids ouder", "0"),
    ("KOZ Cantus", "45.00"),
    ("KOZ Tribute", "31.00"),
    ("KOZ Festival", "32.00"),
    ("KOZ Weekender", "87.00"),
]
DAY_WORDS = ("cantus", "tribute", "festival", "kids", "weekender")
WEEKDAY_WORDS = {3: "cantus", 4: "tribute", 5: "festival", 6: "kids"}


def _seed(TicketType, edition_id):
    for position, (name, price) in enumerate(TYPES, start=1):
        TicketType.objects.get_or_create(
            edition_id=edition_id, name=name, defaults={"price": Decimal(price), "position": position}
        )


def _type_for(TicketType, day):
    kinds = list(TicketType.objects.filter(edition_id=day.edition_id).order_by("position", "pk"))
    name = day.name.lower()
    words = [word for word in DAY_WORDS if word in name] or [WEEKDAY_WORDS.get(day.date.weekday(), "")]
    for word in words:
        for kind in kinds:
            if word and word in kind.name.lower():
                return kind
    # Een dag waar geen soort bij past: niets raakt kwijt, de dag wordt een
    # eigen soort (uit, zodat hij niet tussen de keuzes staat).
    return TicketType.objects.get_or_create(
        edition_id=day.edition_id, name=day.name[:60], defaults={"position": 99, "active": False}
    )[0]


def forwards(apps, schema_editor):
    Deal = apps.get_model("sponsoring", "Deal")
    TicketType = apps.get_model("sponsoring", "TicketType")
    FreeTicketDay = apps.get_model("sponsoring", "FreeTicketDay")
    FreeTicketType = apps.get_model("sponsoring", "FreeTicketType")
    Edition = apps.get_model("festival", "Edition")

    Deal.objects.filter(status="toegezegd", invoice_status=0).exclude(invoice_id="").update(status="concept")

    editions = set(Edition.objects.filter(is_current=True).values_list("pk", flat=True))
    editions |= set(FreeTicketDay.objects.values_list("ticket__edition_id", flat=True))
    for edition_id in editions:
        _seed(TicketType, edition_id)

    counts = {}
    for item in FreeTicketDay.objects.select_related("day"):
        kind = _type_for(TicketType, item.day)
        counts[(item.ticket_id, kind.pk)] = counts.get((item.ticket_id, kind.pk), 0) + item.count
    FreeTicketType.objects.bulk_create(
        [
            FreeTicketType(ticket_id=ticket_id, ticket_type_id=type_id, count=min(count, 32767))
            for (ticket_id, type_id), count in counts.items()
        ]
    )


def backwards(apps, schema_editor):
    Deal = apps.get_model("sponsoring", "Deal")
    Deal.objects.filter(status="concept").update(status="toegezegd")


class Migration(migrations.Migration):
    dependencies = [("sponsoring", "0006_tickets_en_klant")]

    operations = [migrations.RunPython(forwards, backwards)]
