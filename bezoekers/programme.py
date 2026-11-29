"""De startgegevens van een editie: de onderdelen met hun openingstijden.

Geen migratie: een beheerder zet ze met één knop klaar (Bezoekersapp,
Timetable), en alleen zolang de editie nog geen showdagen heeft. Zo komt er
nooit ongevraagd een dag bij in een editie die al is ingericht.
"""

from datetime import date, time

from festival.models import EventDay

from .models import DayInfo

# Het programma uit de map "Bezoekers app" naast de repo (README.md).
# Donderdag heeft twee onderdelen met elk een eigen publiek; daarom zijn het
# twee showdagen.
PROGRAMMES = {
    "KOZ 2027": [
        ("KOZ Kids", date(2027, 5, 6), time(14, 0), time(18, 0)),
        ("KOZ-Cantus", date(2027, 5, 6), time(19, 0), time(0, 0)),
        ("KOZ-Tribute", date(2027, 5, 7), time(15, 30), time(1, 0)),
        ("KOZ-Festival", date(2027, 5, 8), time(14, 0), time(1, 0)),
    ],
}


def available_for(edition):
    """Kan het programma van deze editie nog worden klaargezet?"""
    return bool(
        edition
        and edition.name in PROGRAMMES
        and not EventDay.objects.filter(edition=edition, kind=EventDay.Kind.SHOW).exists()
    )


def seed(edition):
    """Maakt de showdagen aan, zichtbaar en met hun openingstijden. Geeft het
    aantal aangemaakte showdagen terug. Een gelijknamige dag van een andere
    soort (bijvoorbeeld een opbouwdag) blijft zoals hij is."""
    if not available_for(edition):
        return 0
    created = 0
    for name, day, opens, closes in PROGRAMMES[edition.name]:
        event_day, new = EventDay.objects.get_or_create(
            edition=edition, name=name, defaults={"date": day, "kind": EventDay.Kind.SHOW}
        )
        if new:
            DayInfo.objects.create(event_day=event_day, opens=opens, closes=closes, published=True)
            created += 1
    return created
