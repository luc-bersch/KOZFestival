"""Shots voor fotografen: wie pakt wat, en de meldingen daarover.

De organisatie kent een shot toe op het tabblad *Shots en effecten* (een
account met de module Media, of een naam zonder account) en geeft hem een
prioriteit. Een fotograaf met een account ziet de shots onder *Shots*
(``views_media``), pakt een vrij shot zelf op en vinkt af wat gelukt is.

Een melding gaat alleen naar een fotograaf met een account, en nooit naar wie
de wijziging zelf deed. De melding staat in de app en wekt het toestel
(``uren.push.notify``).
"""

from django.urls import reverse

from uren.push import notify

from .access import can_see_media
from .models import RunItem

KIND = "festival_shot"
PRIORITY_ORDER = {RunItem.Priority.MUST: 0, RunItem.Priority.IMPORTANT: 1, RunItem.Priority.NICE: 2}
# Wat een fotograaf moet weten als het verandert.
WATCHED = ("event_day_id", "start_time", "end_time", "title", "location")


def snapshot(item):
    """De stand van een shot vóór een wijziging, voor ``after_save``."""
    return {"photographer_id": item.photographer_id, "kind": item.kind, **{name: getattr(item, name) for name in WATCHED}}


def _when(item):
    place = f" · {item.location}" if item.location else ""
    return f"{item.event_day.name} {item.start_time:%H:%M}{place}"


def _send(user, actor, title, body):
    # Wie de module niet meer heeft, krijgt ook geen titels meer toegestuurd.
    if user is None or user.pk == getattr(actor, "pk", None) or not user.is_active_operator or not can_see_media(user):
        return None
    return notify(user, kind=KIND, title=title[:120], body=body[:300], url=reverse("festival_media_shots"))


def after_save(item, actor, before=None):
    """Meldt wat er voor de fotograaf veranderde. ``before``: ``snapshot`` van
    vóór de wijziging, of ``None`` bij een nieuw shot."""
    was_shot = bool(before) and before["kind"] == RunItem.Kind.SHOT
    old_id = before["photographer_id"] if was_shot else None
    new_id = item.photographer_id if item.kind == RunItem.Kind.SHOT else None
    if old_id and old_id != new_id:
        from django.contrib.auth import get_user_model

        old = get_user_model().objects.filter(pk=old_id).first()
        _send(old, actor, "Shot niet meer voor jou", f"{item.title} ({_when(item)}) staat niet meer op jouw naam.")
    if not new_id:
        return
    if new_id != old_id:
        must = " Dit shot moet lukken." if item.priority == RunItem.Priority.MUST else ""
        _send(item.photographer, actor, "Shot voor jou", f"{item.title}: {_when(item)}.{must}")
    elif any(before[name] != getattr(item, name) for name in WATCHED):
        _send(item.photographer, actor, "Shot gewijzigd", f"{item.title}: nu {_when(item)}.")


def before_delete(item, actor):
    if item.kind == RunItem.Kind.SHOT and item.photographer_id:
        _send(item.photographer, actor, "Shot vervalt", f"{item.title} ({_when(item)}) gaat niet door.")
