"""Rekenen met tijdstippen zoals ze werkelijk verstrijken.

Python trekt twee tijdzonebewuste datums met hetzelfde ``tzinfo``-object af op
*wandkloktijd*: ``ZoneInfo("Europe/Amsterdam")`` geeft voor 29 maart
00:30–04:30 dus vier uur, terwijl de klok om 02:00 naar 03:00 sprong en er drie
uur verstreken. Datums uit de database komen in UTC binnen en hebben er geen
last van; datums uit een formulier staan in de lokale tijdzone en wel (W-FB-01,
werkingsbeoordeling van 9 oktober 2026).

Daarom gaat elke duur via UTC, en zetten de formulieren hun tijdstippen direct
om naar UTC. Wat op het scherm staat, blijft lokale tijd: de weergave loopt via
``timezone.localtime``.
"""
from datetime import UTC

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone


def to_utc(value):
    """Hetzelfde moment in UTC; naïeve waarden en ``None`` blijven zoals ze zijn."""
    if value is None or timezone.is_naive(value):
        return value
    return value.astimezone(UTC)


def elapsed(started_at, ended_at):
    """Werkelijk verstreken tijd tussen twee momenten, als ``timedelta``."""
    return to_utc(ended_at) - to_utc(started_at)


def elapsed_minutes(started_at, ended_at):
    """Hele verstreken minuten, nooit negatief."""
    return max(0, int(elapsed(started_at, ended_at).total_seconds() // 60))


DST_GAP_MESSAGE = (
    "Dit tijdstip bestaat niet of komt twee keer voor door de overgang naar "
    "zomer- of wintertijd. Kies een tijd vóór 02:00 of vanaf 03:00."
)


class UTCDateTimeField(forms.DateTimeField):
    """Leest lokale tijd in en levert hetzelfde moment in UTC.

    Een niet-bestaand of dubbelzinnig tijdstip (het uur van de overgang zelf)
    weigert Django al bij het inlezen. Raden welke van de twee keer 02:30 er
    bedoeld is, scheelt een uur; dus blijft het een weigering, met een
    melding die zegt wat er aan de hand is.
    """

    def to_python(self, value):
        try:
            result = super().to_python(value)
        except ValidationError as exc:
            if getattr(exc, "code", None) == "ambiguous_timezone":
                raise ValidationError(DST_GAP_MESSAGE, code="ambiguous_timezone") from exc
            raise
        return to_utc(result)


# One date notation for the whole interface (screens, notifications, signals).
# Exports keep their own machine-friendly ``dd-mm-jjjj`` columns.
#
#   format_date      "za 14 jun"           ("za 14 jun 2025" in another year)
#   format_time      "14:05"
#   format_datetime  "za 14 jun, 14:05"
#   format_range     "za 14 jun, 14:05–18:30"
#                    "za 14 jun, 22:00 – zo 15 jun, 03:00" across midnight
def _local(value):
    if timezone.is_aware(value):
        return timezone.localtime(value)
    return value


def format_date(value, *, today=None):
    from django.utils.formats import date_format

    if value is None:
        return ""
    if hasattr(value, "hour"):
        value = _local(value)
    today = today or timezone.localdate()
    pattern = "D j b" if value.year == today.year else "D j b Y"
    return date_format(value, pattern)


def format_time(value):
    from django.utils.formats import time_format

    if value is None:
        return ""
    return time_format(_local(value), "H:i")


def format_datetime(value, *, today=None):
    if value is None:
        return ""
    return f"{format_date(value, today=today)}, {format_time(value)}"


def format_range(started_at, ended_at, *, today=None):
    if started_at is None:
        return ""
    if ended_at is None:
        return f"{format_datetime(started_at, today=today)} – nu"
    if _local(started_at).date() == _local(ended_at).date():
        return f"{format_datetime(started_at, today=today)}–{format_time(ended_at)}"
    return f"{format_datetime(started_at, today=today)} – {format_datetime(ended_at, today=today)}"


def local_day_pieces(started_at, ended_at):
    """Een tijdvak opgeknipt op lokale middernacht.

    Geeft per kalenderdag ``(begin, eind, datum)``, begin en eind in UTC. Een
    dienst van zaterdag 20:00 tot zondag 02:00 levert dus twee stukken op. De
    grens is middernacht in de lokale tijdzone, ook op de dag van een
    klokwissel (die dag duurt dan 23 of 25 uur).
    """
    from datetime import datetime, time, timedelta

    cursor = to_utc(started_at)
    end = to_utc(ended_at)
    while cursor < end:
        day = timezone.localtime(cursor).date()
        midnight = to_utc(
            timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))
        )
        piece_end = min(end, midnight)
        yield cursor, piece_end, day
        cursor = piece_end
