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
