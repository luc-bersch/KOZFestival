"""De startgegevens van een editie: de onderdelen met hun openingstijden.

Geen migratie: een beheerder zet ze met één knop klaar (Bezoekersapp,
Timetable), en alleen zolang de editie nog geen showdagen heeft. Zo komt er
nooit ongevraagd een dag bij in een editie die al is ingericht.
"""

from datetime import date, time

from festival.models import EventDay

from .models import DayInfo

# Bezoekers app/README.md. Donderdag heeft twee onderdelen met elk een eigen
# publiek; daarom zijn het twee showdagen.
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
    """Maakt de showdagen met hun openingstijden aan. Geeft het aantal terug."""
    if not available_for(edition):
        return 0
    rows = PROGRAMMES[edition.name]
    for name, day, opens, closes in rows:
        event_day, _ = EventDay.objects.get_or_create(
            edition=edition, name=name, defaults={"date": day, "kind": EventDay.Kind.SHOW}
        )
        if event_day.kind == EventDay.Kind.SHOW:
            DayInfo.objects.get_or_create(
                event_day=event_day, defaults={"opens": opens, "closes": closes}
            )
    return len(rows)
