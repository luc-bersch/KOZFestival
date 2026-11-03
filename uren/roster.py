"""Filling the roster in bulk: CSV import and copying shifts to other days.

Planning a hundred volunteers one form at a time costs hundreds of clicks per
event (W-FB-20). An import reads a spreadsheet the organisation already keeps;
copying repeats a day that looks the same as another.

Both follow the rules of the single-shift form (``ShiftForm``): a shift lasts
at most ``SHIFT_MAX_HOURS``, ends after it starts, does not fall in the hour of
a daylight saving switch, and does not overlap another shift of the same
volunteer. An import is all-or-nothing: the administrator sees every row with
its problem first, and nothing is saved until all rows are right. Copying
skips what would clash and reports it.
"""
import csv
import io
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from .audit import record_event
from .models import Location, Shift, User
from .timeutils import DST_GAP_MESSAGE, elapsed, format_range, to_utc

MAX_IMPORT_ROWS = 2000
MAX_IMPORT_BYTES = 512 * 1024

# Accepted header names per column, lowercase. The first is the one in the
# example file; the others are what people tend to type.
COLUMNS = {
    "volunteer": ("vrijwilliger", "naam", "gebruikersnaam", "e-mail", "email"),
    "location": ("werkplek", "locatie", "plek"),
    "date": ("datum", "dag"),
    "start": ("begin", "start", "van", "begint"),
    "end": ("eind", "einde", "tot", "eindigt"),
    "note": ("toelichting", "opmerking", "notitie"),
}
REQUIRED = ("volunteer", "location", "date", "start", "end")

EXAMPLE_CSV = (
    "vrijwilliger;werkplek;datum;begin;eind;toelichting\r\n"
    "Sanne Stal;Bar;14-06-2027;18:00;23:00;Bar links\r\n"
    "sanne@example.org;Bar;15-06-2027;22:00;03:00;Nachtdienst, eindigt de volgende dag\r\n"
)


@dataclass
class RosterRow:
    line: int
    raw: dict
    volunteer: User | None = None
    location: Location | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    note: str = ""
    errors: list = field(default_factory=list)

    @property
    def when_label(self):
        return format_range(self.starts_at, self.ends_at) if self.starts_at else ""


@dataclass
class RosterImport:
    rows: list
    errors: list  # problems with the file as a whole

    @property
    def valid(self):
        return not self.errors and self.rows and not any(row.errors for row in self.rows)

    @property
    def error_count(self):
        return len(self.errors) + sum(1 for row in self.rows if row.errors)


class _Semicolon(csv.excel):
    # Dutch Excel saves CSV with semicolons.
    delimiter = ";"


def _decode(data):
    # Excel's "Unicode text" export is UTF-16 with a byte order mark.
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _parse_date(value):
    value = value.strip()
    for pattern in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    return None


def _parse_time(value):
    value = value.strip().replace(".", ":")
    for pattern in ("%H:%M", "%H:%M:%S", "%H"):
        try:
            return datetime.strptime(value, pattern).time()
        except ValueError:
            continue
    return None


def _aware(day, moment):
    """Local wall time to an aware moment; refuses the DST switch hour."""
    naive = datetime.combine(day, moment)
    zone = timezone.get_current_timezone()
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    # Non-existent (spring) or ambiguous (autumn) wall times differ by fold.
    if first.utcoffset() != second.utcoffset():
        return None
    return to_utc(first)


class _People:
    """Look a volunteer up by username, e-mail address or exact full name."""

    def __init__(self):
        people = User.objects.filter(is_volunteer=True).exclude(status=User.Status.DELETED)
        self.by_key = {}
        self.ambiguous = set()
        for person in people:
            keys = {person.username.lower(), person.get_full_name().strip().lower()}
            if person.email:
                keys.add(person.email.lower())
            for key in keys:
                if key in self.by_key and self.by_key[key].pk != person.pk:
                    self.ambiguous.add(key)
                self.by_key[key] = person

    def find(self, value):
        key = " ".join(value.split()).lower()
        if key in self.ambiguous:
            return None, f"Er zijn meerdere vrijwilligers met de naam “{value}”. Gebruik de gebruikersnaam of het e-mailadres."
        person = self.by_key.get(key)
        if not person:
            return None, f"Vrijwilliger “{value}” is niet gevonden."
        return person, None


def parse_roster_csv(data):
    """Read and check a roster file. Nothing is saved."""
    if len(data) > MAX_IMPORT_BYTES:
        return RosterImport(rows=[], errors=["Het bestand is te groot (maximaal 512 kB)."])
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=";,\t")
    except csv.Error:
        dialect = _Semicolon
    if "\x00" in text:
        return RosterImport(rows=[], errors=["Het bestand is niet te lezen. Sla het in Excel op als CSV (puntkomma)."])
    reader = csv.reader(io.StringIO(text), dialect)
    try:
        return _parse_rows(reader)
    except csv.Error:
        return RosterImport(
            rows=[], errors=["Het bestand is niet te lezen. Sla het in Excel op als CSV (puntkomma)."]
        )


def _parse_rows(reader):
    try:
        header = next(reader)
    except StopIteration:
        return RosterImport(rows=[], errors=["Het bestand is leeg."])
    positions = {}
    for index, name in enumerate(header):
        name = name.strip().lower()
        for column, names in COLUMNS.items():
            if name in names and column not in positions:
                positions[column] = index
    missing = [COLUMNS[column][0] for column in REQUIRED if column not in positions]
    if missing:
        return RosterImport(
            rows=[],
            errors=[
                "Deze kolommen ontbreken: "
                + ", ".join(missing)
                + ". Gebruik het voorbeeldbestand als begin."
            ],
        )

    people = _People()
    locations = {
        location.name.strip().lower(): location
        for location in Location.objects.filter(active=True)
    }
    rows = []
    for line, values in enumerate(reader, start=2):
        if not any(value.strip() for value in values):
            continue
        if len(rows) >= MAX_IMPORT_ROWS:
            return RosterImport(
                rows=rows, errors=[f"Meer dan {MAX_IMPORT_ROWS} regels; splits het bestand."]
            )

        def cell(column, values=values):
            index = positions.get(column)
            return values[index].strip() if index is not None and index < len(values) else ""

        row = RosterRow(line=line, raw={column: cell(column) for column in COLUMNS})
        row.note = cell("note")[:200]
        if not row.raw["volunteer"]:
            row.errors.append("Vrijwilliger ontbreekt.")
        else:
            row.volunteer, problem = people.find(row.raw["volunteer"])
            if problem:
                row.errors.append(problem)
        row.location = locations.get(" ".join(row.raw["location"].split()).lower())
        if not row.location:
            row.errors.append(f"Werkplek “{row.raw['location']}” bestaat niet of is niet in gebruik.")
        day = _parse_date(row.raw["date"])
        start = _parse_time(row.raw["start"])
        end = _parse_time(row.raw["end"])
        if not day:
            row.errors.append(f"Datum “{row.raw['date']}” is niet te lezen. Schrijf bijvoorbeeld 14-06-2027.")
        if not start:
            row.errors.append(f"Begintijd “{row.raw['start']}” is niet te lezen. Schrijf bijvoorbeeld 18:00.")
        if not end:
            row.errors.append(f"Eindtijd “{row.raw['end']}” is niet te lezen. Schrijf bijvoorbeeld 23:00.")
        if day and start and end:
            # An end before the start means the shift runs past midnight.
            end_day = day + timedelta(days=1) if end <= start else day
            row.starts_at = _aware(day, start)
            row.ends_at = _aware(end_day, end)
            if row.starts_at is None or row.ends_at is None:
                row.errors.append(DST_GAP_MESSAGE)
            elif elapsed(row.starts_at, row.ends_at) > timedelta(hours=settings.SHIFT_MAX_HOURS):
                row.errors.append(f"Een dienst mag maximaal {settings.SHIFT_MAX_HOURS} uur duren.")
        rows.append(row)

    if not rows:
        return RosterImport(rows=[], errors=["Het bestand bevat geen diensten."])
    _check_overlaps(rows)
    return RosterImport(rows=rows, errors=[])


def _check_overlaps(rows):
    """Against the existing roster and against other rows of the same file."""
    planned = [row for row in rows if row.volunteer and row.starts_at and row.ends_at and not row.errors]
    for row in planned:
        clash = (
            Shift(volunteer=row.volunteer, starts_at=row.starts_at, ends_at=row.ends_at)
            .overlaps_queryset()
            .select_related("location")
            .first()
        )
        if clash:
            row.errors.append(
                f"Overlapt een bestaande dienst bij {clash.location.name} "
                f"({format_range(clash.starts_at, clash.ends_at)})."
            )
    by_person = {}
    for row in planned:
        by_person.setdefault(row.volunteer.pk, []).append(row)
    for same_person in by_person.values():
        same_person.sort(key=lambda row: row.starts_at)
        for earlier, later in zip(same_person, same_person[1:], strict=False):
            if later.starts_at < earlier.ends_at:
                later.errors.append(f"Overlapt regel {earlier.line} van dezelfde vrijwilliger.")


def import_roster(parsed, *, actor):
    if not parsed.valid:
        raise ValueError("Het rooster bevat nog fouten.")
    created = []
    with transaction.atomic():
        for row in parsed.rows:
            shift = Shift.objects.create(
                volunteer=row.volunteer,
                location=row.location,
                starts_at=row.starts_at,
                ends_at=row.ends_at,
                note=row.note,
                created_by=actor,
            )
            record_event(
                "shift.created",
                actor=actor,
                target=shift,
                details={
                    "volunteer": shift.volunteer_id,
                    "location": shift.location.name,
                    "starts_at": shift.starts_at.isoformat(),
                    "ends_at": shift.ends_at.isoformat(),
                    "source": "import",
                },
            )
            created.append(shift)
        record_event("shift.imported", actor=actor, details={"count": len(created)})
    return created


@dataclass
class CopyResult:
    created: list = field(default_factory=list)
    skipped: list = field(default_factory=list)  # (shift, target_day, reason)


def _moved(moment, days):
    """The same local wall time ``days`` later, so 18:00 stays 18:00 across DST."""
    local = timezone.localtime(moment)
    return _aware(local.date() + timedelta(days=days), local.time().replace(tzinfo=None))


def copy_shifts(shifts, target_days, *, actor, source="copy"):
    """Copy shifts to other days, keeping volunteer, place and wall-clock times.

    ``source`` lands in the audit details: ``copy`` for copying a day,
    ``repeat`` for "herhaal wekelijks".
    """
    result = CopyResult()
    with transaction.atomic():
        for shift in shifts:
            source_day = timezone.localtime(shift.starts_at).date()
            for target_day in sorted(set(target_days)):
                delta = (target_day - source_day).days
                if delta == 0:
                    continue
                starts_at = _moved(shift.starts_at, delta)
                ends_at = _moved(shift.ends_at, delta)
                if starts_at is None or ends_at is None:
                    result.skipped.append((shift, target_day, DST_GAP_MESSAGE))
                    continue
                # The same rules as the single-shift form.
                if elapsed(starts_at, ends_at) > timedelta(hours=settings.SHIFT_MAX_HOURS):
                    result.skipped.append((shift, target_day, "langer dan de maximale dienstduur"))
                    continue
                if not shift.location.active:
                    result.skipped.append((shift, target_day, "werkplek is niet meer in gebruik"))
                    continue
                if shift.volunteer.status == User.Status.DELETED or not shift.volunteer.is_volunteer:
                    result.skipped.append((shift, target_day, "account is geen actieve vrijwilliger"))
                    continue
                candidate = Shift(
                    volunteer=shift.volunteer,
                    location=shift.location,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    note=shift.note,
                    created_by=actor,
                )
                if candidate.overlaps_queryset().exists():
                    result.skipped.append((shift, target_day, "overlapt een andere dienst"))
                    continue
                candidate.save()
                record_event(
                    "shift.created",
                    actor=actor,
                    target=candidate,
                    details={
                        "volunteer": candidate.volunteer_id,
                        "location": candidate.location.name,
                        "starts_at": candidate.starts_at.isoformat(),
                        "ends_at": candidate.ends_at.isoformat(),
                        "source": source,
                        "copied_from": shift.pk,
                    },
                )
                result.created.append(candidate)
    return result


def shifts_on(day):
    """Active shifts that start on a local calendar day."""
    start = _aware(day, time.min) or timezone.make_aware(datetime.combine(day, time(1)))
    end = _aware(day + timedelta(days=1), time.min)
    return Shift.objects.filter(
        Q(starts_at__gte=start) & Q(starts_at__lt=end), cancelled_at__isnull=True
    ).select_related("volunteer", "location")


def parse_days(value):
    """'14-06-2027, 15-06-2027' or ISO dates, from a form field."""
    days = []
    for part in value.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        day = _parse_date(part)
        if day is None:
            raise ValueError(f"Datum “{part}” is niet te lezen.")
        days.append(day)
    return days


# More is almost certainly a mistake; a season of weekends is about 35 days.
MAX_COPY_DAYS = 100


def parse_day_list(values):
    """Target days from several ``<input type="date" name="target_days">``.

    Each value may itself still be a list ("15-06-2027, 16-06-2027", the old
    free-text field). Empty inputs are ignored, duplicates removed.
    """
    days = set()
    for value in values:
        days.update(parse_days(value or ""))
    if len(days) > MAX_COPY_DAYS:
        raise ValueError(f"Kies maximaal {MAX_COPY_DAYS} dagen tegelijk.")
    return sorted(days)


def roster_days(shifts, *, days=None):
    """Shifts grouped per local calendar day, with staffing counts.

    ``days`` (a list of dates) makes every one of those days appear, also
    without shifts: the week view shows all seven. Without it only days with
    shifts appear, in the order of ``shifts``.

    Each day: ``date``, ``shifts``, ``shift_count`` and ``people_count``
    (cancelled shifts are listed but not counted), ``locations`` (per place:
    ``location``, ``shift_count``, ``people_count``), ``build_day`` (or None)
    and ``is_today``.
    """
    from .models import BuildDay

    grouped = {}
    for day in days or ():
        grouped[day] = []
    for shift in shifts:
        grouped.setdefault(timezone.localtime(shift.starts_at).date(), []).append(shift)
    build_days = {
        build_day.date: build_day
        for build_day in BuildDay.objects.filter(date__in=list(grouped)).annotate(
            available=Count("availabilities")
        )
    }
    today = timezone.localdate()
    result = []
    for day, day_shifts in grouped.items():
        active = [shift for shift in day_shifts if not shift.cancelled_at]
        places = {}
        for shift in active:
            entry = places.setdefault(
                shift.location_id, {"location": shift.location, "shifts": 0, "people": set()}
            )
            entry["shifts"] += 1
            entry["people"].add(shift.volunteer_id)
        result.append(
            {
                "date": day,
                "is_today": day == today,
                "shifts": day_shifts,
                "shift_count": len(active),
                "people_count": len({shift.volunteer_id for shift in active}),
                "locations": [
                    {
                        "location": entry["location"],
                        "shift_count": entry["shifts"],
                        "people_count": len(entry["people"]),
                    }
                    for entry in sorted(places.values(), key=lambda item: item["location"].name)
                ],
                "build_day": build_days.get(day),
            }
        )
    return result

