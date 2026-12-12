"""De agendalink: bouwdagen en klussen van één vrijwilliger als iCalendar.

Een agenda-app op de telefoon haalt ``/agenda/<token>.ics`` zelf op, zonder
in te loggen. Het token is dus het enige slot: alleen de hash staat in de
database (``CalendarFeed``), de vrijwilliger ziet het token één keer, en
"Nieuwe link" maakt de oude meteen onbruikbaar.

Wat erin staat is alleen van de vrijwilliger zelf: de bouwdagen die hij heeft
ingevuld en de klussen waarvoor hij mee kan (niet de wachtlijst). Geen namen
van anderen.

Het bestand is met de hand geschreven volgens RFC 5545: tijden in UTC (``Z``),
tekst ge-escapet, regels gevouwen op 75 octets en CRLF als regeleinde.
"""

import secrets
from datetime import UTC, datetime, timedelta

from django.utils import timezone

from uren.models import Availability, User
from uren.planning import PART_LABELS
from uren.security import hash_token

from . import activities
from .models import Activity, CalendarFeed

PAST_DAYS = 30
AHEAD_WEEKS = 26
SESSION_KEY = "agenda_link_once"
NAME = "KOZ bouwdagen"
PRODID = "-//KOZ Festival//Agenda//NL"
DOMAIN = "koz-festival"
# Een klus met alleen een begintijd krijgt deze lengte in de agenda.
DEFAULT_ACTIVITY_LENGTH = timedelta(hours=2)


# --- Het token ---------------------------------------------------------------


def issue(user):
    """Maak een nieuw token voor ``user`` en geef het terug. Een bestaande link
    stopt daarmee meteen: zijn hash wordt overschreven."""
    token = secrets.token_urlsafe(32)
    feed, created = CalendarFeed.objects.update_or_create(user=user, defaults={"token_hash": hash_token(token)})
    return token, feed, created


def feed_for(token):
    """De ``CalendarFeed`` bij ``token``, alleen voor een actieve vrijwilliger."""
    if not token or len(token) > 128:
        return None
    feed = CalendarFeed.objects.select_related("user").filter(token_hash=hash_token(token)).first()
    if feed is None:
        return None
    user = feed.user
    if not (user.is_active and user.status == User.Status.ACTIVE and user.is_volunteer):
        return None
    return feed


# --- iCalendar ---------------------------------------------------------------


def escape(value):
    """Tekst volgens RFC 5545 §3.3.11."""
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\r", "\\n")
        .replace("\n", "\\n")
    )


def fold(line):
    """Vouw een regel op 75 octets (RFC 5545 §3.1), zonder een UTF-8-teken te
    splitsen. Een vervolgregel begint met een spatie, die meetelt."""
    out = []
    current = ""
    size = 0
    limit = 75
    for char in line:
        width = len(char.encode())
        if size + width > limit:
            out.append(current)
            current, size, limit = " ", 1, 75
        current += char
        size += width
    out.append(current)
    return out


def _utc(moment):
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _local(day, at):
    return timezone.make_aware(datetime.combine(day, at), timezone.get_current_timezone())


def _event(uid, start, end, summary, description="", location="", stamp=None, all_day=False):
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}"]
    if all_day:
        lines += [f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{end:%Y%m%d}"]
    else:
        lines += [f"DTSTART:{_utc(start)}", f"DTEND:{_utc(end)}"]
    lines.append(f"SUMMARY:{escape(summary)}")
    if description:
        lines.append(f"DESCRIPTION:{escape(description)}")
    if location:
        lines.append(f"LOCATION:{escape(location)}")
    lines += ["TRANSP:OPAQUE", "END:VEVENT"]
    return lines


def window(today=None):
    today = today or timezone.localdate()
    return today - timedelta(days=PAST_DAYS), today + timedelta(weeks=AHEAD_WEEKS)


def build_day_events(user, first, last, stamp):
    rows = Availability.objects.filter(
        volunteer=user, build_day__date__gte=first, build_day__date__lte=last
    ).select_related("build_day")
    for availability in rows:
        day = availability.build_day
        parts = availability.parts
        if not parts:
            continue
        start_time = day.part_times(parts[0])[0]
        end_time = day.part_times(parts[-1])[1]
        start = _local(day.date, start_time)
        end = _local(day.date, end_time)
        if end <= start:
            end = _local(day.date + timedelta(days=1), end_time)
        summary = f"Bouwdag · {day.label}" if day.label else "Bouwdag"
        lines = ["Je komt: " + ", ".join(PART_LABELS[part].lower() for part in parts)]
        meals = [name for name, chosen in (("lunch", availability.lunch), ("avondeten", availability.dinner)) if chosen]
        if meals:
            lines.append("Je eet mee: " + " en ".join(meals))
        if day.note:
            lines.append(day.note)
        yield _event(f"bouwdag-{availability.pk}@{DOMAIN}", start, end, summary, "\n".join(lines), stamp=stamp)


def activity_events(user, first, last, stamp):
    found = activities.with_signups(
        Activity.objects.filter(date__gte=first, date__lte=last, signups__volunteer=user).distinct()
    )
    for activity in found:
        if user.pk not in activities.going_ids(activity):
            continue  # Op de wachtlijst: nog geen afspraak.
        uid = f"klus-{activity.pk}@{DOMAIN}"
        if activity.start_time:
            start = _local(activity.date, activity.start_time)
            if activity.end_time:
                end = _local(activity.date, activity.end_time)
                if end <= start:
                    end = _local(activity.date + timedelta(days=1), activity.end_time)
            else:
                end = start + DEFAULT_ACTIVITY_LENGTH
            yield _event(uid, start, end, activity.title, activity.description, activity.location, stamp)
        else:
            yield _event(
                uid, activity.date, activity.date + timedelta(days=1), activity.title,
                activity.description, activity.location, stamp, all_day=True,
            )


def calendar(user, now=None):
    """Het hele ``.ics``-bestand voor ``user`` als tekst met CRLF."""
    now = now or timezone.now()
    stamp = _utc(now)
    first, last = window(timezone.localdate(now))
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape(NAME)}",
        "X-WR-TIMEZONE:Europe/Amsterdam",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
        "X-PUBLISHED-TTL:PT6H",
    ]
    for event in build_day_events(user, first, last, stamp):
        lines += event
    for event in activity_events(user, first, last, stamp):
        lines += event
    lines.append("END:VCALENDAR")
    folded = [part for line in lines for part in fold(line)]
    return "\r\n".join(folded) + "\r\n"
