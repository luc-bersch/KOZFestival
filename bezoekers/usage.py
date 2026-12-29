"""Hoe de bezoekersapp gebruikt wordt: hoeveel telefoons hem nu open hebben,
hoe vaak en hoe lang hij gebruikt wordt, en welke schermen het meest.

Alles is een optelling (``VisitorUsage``): per vijf minuten, per uur of per
dag een aantal. Er komt geen toestel-id, geen adres en geen naam in de
database, en geen regel is terug te leiden naar een telefoon.

Een telefoon met de app open stuurt elke twee minuten, en als je hem
wegklikt, wat er sinds de vorige keer gebeurde (``POST /api/gebruik``):

- ``s``: een willekeurige code voor deze sessie. Die leeft alleen in het
  geheugen van de app, is na een half uur weg weer nieuw, en staat hier alleen
  als hash in ``VisitorPresence``, om een telefoon in hetzelfde kwartier van
  vijf minuten niet twee keer te tellen. Na een uur gaat die rij weg.
- ``n``: 1 bij het begin van een sessie; ``d``: 1 bij de eerste keer openen
  vandaag; ``f``: 1 bij de allereerste keer. Die twee laatste onthoudt de
  telefoon zelf, als datum op het toestel.
- ``v``: schermen die bekeken zijn, ``a``: dingen die gedaan zijn, elk met een
  aantal en alleen uit vaste lijsten.
- ``t``: hoeveel seconden de app in beeld was sinds de vorige keer.

Wie in de app onder Info *Gebruik anoniem meetellen* uitzet, stuurt niets.
"""

import hashlib
import random
from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Max, Q, Sum
from django.utils import timezone

from .models import VisitorPresence, VisitorUsage

MAX_BODY = 1024
WINDOW = timedelta(minutes=5)
# Schermen van de app (route() in app.js); al het andere telt als "anders".
SCREENS = {
    "nu": "Nu",
    "timetable": "Timetable",
    "schema": "Blokkenschema",
    "poster": "Mijn affiche",
    "act": "Een act",
    "kaart": "Kaart",
    "punt": "Een plek op de kaart",
    "plek": "Onze plek",
    "menu": "Menukaart",
    "info": "Info",
    "mijn": "Mijn gegevens",
    "liedboek": "Liedboek",
    "zoek": "Zoeken",
    "gevonden": "Verloren en gevonden",
    "feedback": "Feedback",
    "bedankt": "Bedankt",
    "hulp": "Hulp",
    "robot": "Speurtocht",
    "anders": "Anders",
}
ACTIONS = {
    "favoriet": "Favoriet toegevoegd",
    "meldingen": "Meldingen aangezet",
    "route": "Route gepland",
    "delen": "Plek gedeeld",
}


class Invalid(ValueError):
    pass


def _counts(value, allowed):
    if value in (None, {}):
        return {}
    if not isinstance(value, dict) or len(value) > len(allowed):
        raise Invalid("telling")
    result = {}
    for key, count in value.items():
        if key not in allowed or not isinstance(count, int) or isinstance(count, bool) or not 0 < count <= 200:
            raise Invalid("telling")
        result[key] = count
    return result


def _flag(value):
    if value in (None, 0):
        return False
    if value == 1:
        return True
    raise Invalid("vlag")


def clean(data):
    """Wat er van een melding overblijft, of ``Invalid``."""
    if not isinstance(data, dict) or set(data) - {"s", "n", "d", "f", "v", "a", "t"}:
        raise Invalid("velden")
    session = data.get("s")
    if not isinstance(session, str) or not 16 <= len(session) <= 64 or not session.isalnum():
        raise Invalid("sessie")
    seconds = data.get("t", 0)
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 0 <= seconds <= 900:
        raise Invalid("tijd")
    return {
        "session": session,
        "new_session": _flag(data.get("n")),
        "first_today": _flag(data.get("d")),
        "first_ever": _flag(data.get("f")),
        "views": _counts(data.get("v"), SCREENS),
        "actions": _counts(data.get("a"), ACTIONS),
        "seconds": seconds,
    }


def window_start(moment):
    moment = timezone.localtime(moment)
    return moment.replace(minute=moment.minute - moment.minute % 5, second=0, microsecond=0)


def hour_start(moment):
    return timezone.localtime(moment).replace(minute=0, second=0, microsecond=0)


def day_start(moment):
    return timezone.localtime(moment).replace(hour=0, minute=0, second=0, microsecond=0)


def _add(edition, kind, bucket, key, amount):
    if not amount:
        return
    rows = VisitorUsage.objects.filter(edition=edition, kind=kind, key=key, bucket=bucket)
    if rows.update(count=F("count") + amount):
        return
    try:
        with transaction.atomic():
            VisitorUsage.objects.create(edition=edition, kind=kind, key=key, bucket=bucket, count=amount)
    except IntegrityError:
        rows.update(count=F("count") + amount)


def _seen_in_window(edition, session, window):
    """Telt deze sessie al mee in dit venster van vijf minuten? Zo niet, dan
    nu wel. De sessiecode staat alleen als hash in de database."""
    token = hashlib.sha256(f"{edition.pk}:{session}".encode()).hexdigest()
    updated = VisitorPresence.objects.filter(token_hash=token).exclude(window=window).update(window=window)
    if updated:
        return False
    try:
        with transaction.atomic():
            VisitorPresence.objects.create(token_hash=token, window=window)
    except IntegrityError:
        return True  # bestond al, met dit venster
    return False


def record(edition, report, now=None):
    now = now or timezone.now()
    window = window_start(now)
    hour = hour_start(now)
    day = day_start(now)
    if not _seen_in_window(edition, report["session"], window):
        _add(edition, VisitorUsage.Kind.ACTIVE, window, "", 1)
    _add(edition, VisitorUsage.Kind.SESSION, hour, "", int(report["new_session"]))
    _add(edition, VisitorUsage.Kind.DEVICE_DAY, day, "", int(report["first_today"]))
    _add(edition, VisitorUsage.Kind.NEW_DEVICE, hour, "", int(report["first_ever"]))
    _add(edition, VisitorUsage.Kind.SECONDS, hour, "", report["seconds"])
    for key, amount in report["views"].items():
        _add(edition, VisitorUsage.Kind.SCREEN, hour, key, amount)
    for key, amount in report["actions"].items():
        _add(edition, VisitorUsage.Kind.ACTION, hour, key, amount)
    # Zo nu en dan de oude sessiecodes weg: na een uur hebben ze geen nut meer.
    if random.random() < 0.02:  # noqa: S311 — geen beveiliging, alleen opruimen
        VisitorPresence.objects.filter(window__lt=now - timedelta(hours=1)).delete()


# --- Voor het beheer ---------------------------------------------------------


def active_now(edition, now=None):
    """Telefoons met de app open: wie in de laatste vijf minuten iets stuurde.
    Het huidige venster is net begonnen, dus het grootste van dit en het vorige."""
    now = now or timezone.now()
    windows = [window_start(now), window_start(now) - WINDOW]
    found = VisitorUsage.objects.filter(
        edition=edition, kind=VisitorUsage.Kind.ACTIVE, bucket__in=windows
    ).aggregate(top=Max("count"))["top"]
    return found or 0


def summary(edition, start=None, end=None):
    """De optellingen over een periode (of alles)."""
    rows = VisitorUsage.objects.filter(edition=edition)
    if start is not None:
        rows = rows.filter(bucket__gte=start)
    if end is not None:
        rows = rows.filter(bucket__lt=end)
    totals = {
        kind: rows.filter(kind=kind).aggregate(total=Sum("count"))["total"] or 0
        for kind in VisitorUsage.Kind.values
    }
    peak = rows.filter(kind=VisitorUsage.Kind.ACTIVE).order_by("-count", "bucket").first()
    sessions = totals[VisitorUsage.Kind.SESSION]
    views = totals[VisitorUsage.Kind.SCREEN]

    def ranking(kind, labels):
        grouped = (
            rows.filter(kind=kind).values("key").annotate(total=Sum("count")).order_by("-total", "key")
        )
        top = max((row["total"] for row in grouped), default=0)
        return [
            {"label": labels.get(row["key"], row["key"]), "total": row["total"],
             "share": round(100 * row["total"] / top) if top else 0}
            for row in grouped
        ]

    return {
        "sessions": sessions,
        "devices": totals[VisitorUsage.Kind.DEVICE_DAY],
        "new_devices": totals[VisitorUsage.Kind.NEW_DEVICE],
        "minutes": round(totals[VisitorUsage.Kind.SECONDS] / 60),
        "minutes_per_session": round(totals[VisitorUsage.Kind.SECONDS] / 60 / sessions, 1) if sessions else 0,
        "screens_per_session": round(views / sessions, 1) if sessions else 0,
        "peak": peak.count if peak else 0,
        "peak_at": timezone.localtime(peak.bucket) if peak else None,
        "screens": ranking(VisitorUsage.Kind.SCREEN, SCREENS),
        "actions": ranking(VisitorUsage.Kind.ACTION, ACTIONS),
    }


def days(edition):
    """Per dag waarop de app gebruikt is: toestellen, sessies, minuten en de
    drukste vijf minuten. Nieuwste eerst."""
    rows = VisitorUsage.objects.filter(edition=edition).exclude(kind=VisitorUsage.Kind.SCREEN)
    result = {}
    for row in rows.exclude(kind=VisitorUsage.Kind.ACTION):
        day = timezone.localtime(row.bucket).date()
        entry = result.setdefault(day, {"day": day, "devices": 0, "sessions": 0, "seconds": 0, "peak": 0, "peak_at": None, "new": 0})
        if row.kind == VisitorUsage.Kind.DEVICE_DAY:
            entry["devices"] += row.count
        elif row.kind == VisitorUsage.Kind.SESSION:
            entry["sessions"] += row.count
        elif row.kind == VisitorUsage.Kind.SECONDS:
            entry["seconds"] += row.count
        elif row.kind == VisitorUsage.Kind.NEW_DEVICE:
            entry["new"] += row.count
        elif row.kind == VisitorUsage.Kind.ACTIVE and row.count > entry["peak"]:
            entry["peak"], entry["peak_at"] = row.count, timezone.localtime(row.bucket)
    for entry in result.values():
        entry["minutes"] = round(entry["seconds"] / 60)
    return sorted(result.values(), key=lambda entry: entry["day"], reverse=True)


def day_bounds(day):
    """Begin en eind van een kalenderdag, in de tijdzone van de app."""
    start = timezone.make_aware(datetime.combine(day, time.min))
    return start, start + timedelta(days=1)


def hours(edition, day):
    """Per uur van één dag: sessies, minuten en de drukste vijf minuten."""
    start, end = day_bounds(day)
    rows = VisitorUsage.objects.filter(edition=edition, bucket__gte=start, bucket__lt=end).filter(
        Q(kind=VisitorUsage.Kind.SESSION) | Q(kind=VisitorUsage.Kind.ACTIVE) | Q(kind=VisitorUsage.Kind.SECONDS)
    )
    slots = {hour: {"hour": hour, "sessions": 0, "peak": 0, "minutes": 0} for hour in range(24)}
    for row in rows:
        slot = slots[timezone.localtime(row.bucket).hour]
        if row.kind == VisitorUsage.Kind.SESSION:
            slot["sessions"] += row.count
        elif row.kind == VisitorUsage.Kind.SECONDS:
            slot["minutes"] += round(row.count / 60)
        else:
            slot["peak"] = max(slot["peak"], row.count)
    top = max((slot["peak"] for slot in slots.values()), default=0)
    for slot in slots.values():
        slot["share"] = round(100 * slot["peak"] / top) if top else 0
    first = next((h for h in range(24) if slots[h]["peak"] or slots[h]["sessions"]), None)
    last = next((h for h in range(23, -1, -1) if slots[h]["peak"] or slots[h]["sessions"]), None)
    if first is None:
        return []
    return [slots[h] for h in range(first, last + 1)]
