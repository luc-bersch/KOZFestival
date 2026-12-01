"""Pushmeldingen voor bezoekers.

Zoals bij de crew-app (uren/push.py) gaat er een push **zonder inhoud** naar de
pushdienst: die wekt alleen de service worker, die daarna zelf
``/api/meldingen.json`` ophaalt en laat zien wat voor deze telefoon is. Er gaat
dus niets over Google of Apple behalve "word wakker".

Drie soorten wekken:

- een bericht uit het beheer (``VisitorMessage``), voor iedereen of voor één dag;
- een herinnering een kwartier voor een favoriete act;
- verder niets: de telefoon kiest zelf wat hij laat zien.

Versturen gebeurt door ``manage.py bezoekers_meldingen`` (in het startscript
een lus van een halve minuut), met een handvol draden tegelijk, zodat ook
duizenden telefoons binnen een minuut gewekt zijn.
"""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from uren.push import push_available, send_wakeup
from uren.push_transport import validate_endpoint

from . import content
from .models import ActReminder, VisitorMessage, VisitorPush

logger = logging.getLogger(__name__)

REMIND_BEFORE = timedelta(minutes=15)
# Een herinnering die door een storing te laat zou komen, slaan we over.
REMIND_WINDOW = timedelta(minutes=4)
# Hoe lang een bericht in /api/meldingen.json blijft staan.
MESSAGE_LIFETIME = timedelta(hours=6)
# Een abonnement dat zo lang niets van zich liet horen, ruimen we op.
STALE_AFTER = timedelta(days=120)
WORKERS = 24
MAX_ACTS = 200
# Een plafond tegen nep-aanmeldingen (security-review 30 november 2026): een
# verzonnen pushadres van Apple komt door de controle en blijft 120 dagen staan,
# en elk bericht wekt iedereen. Dus hoogstens zoveel nieuwe telefoons per uur
# (voor alle adressen samen) en zoveel in totaal; een bestaande telefoon mag
# altijd bijwerken.
NEW_PER_HOUR = getattr(settings, "VISITOR_PUSH_NEW_PER_HOUR", 3000)
MAX_SUBSCRIPTIONS = getattr(settings, "VISITOR_PUSH_MAX", 30000)
# Wat de service worker na een wekker ophaalt: even onthouden, want na een
# bericht vragen duizenden telefoons het tegelijk.
FEED_CACHE_KEY = "bezoekers:meldingen"
FEED_CACHE_SECONDS = 15


class Invalid(ValueError):
    pass


# --- Aanmelden ---------------------------------------------------------------------


def clean(data, edition):
    """{endpoint, days, acts} uit wat de telefoon stuurt, of Invalid."""
    if not isinstance(data, dict) or set(data) - {"endpoint", "days", "acts"}:
        raise Invalid("onbekende velden")
    endpoint = data.get("endpoint")
    try:
        validate_endpoint(endpoint)
    except ValueError as exc:
        raise Invalid("pushadres") from exc
    day_ids = set(content.visible_days(edition).values_list("pk", flat=True))
    act_ids = set(content.visible_listings(edition).values_list("act_id", flat=True))
    days = _ids(data.get("days", []), day_ids, len(day_ids))
    acts = _ids(data.get("acts", []), act_ids, MAX_ACTS)
    return endpoint, days, acts


def _ids(value, allowed, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise Invalid("lijst")
    if not all(isinstance(item, int) and not isinstance(item, bool) for item in value):
        raise Invalid("lijst")
    # Een act of dag die net verborgen is, laten we stil vallen in plaats van
    # het hele verzoek te weigeren.
    return sorted(set(value) & allowed)


def subscribe(edition, endpoint, days, acts):
    """Aanmelden of bijwerken. False als er nu geen nieuwe telefoon bij mag."""
    if VisitorPush.objects.filter(endpoint=endpoint).update(edition=edition, days=days, acts=acts):
        return True
    if not _room_for_new(edition):
        logger.warning("Pushaanmelding geweigerd: plafond voor nieuwe telefoons bereikt.")
        return False
    VisitorPush.objects.update_or_create(
        endpoint=endpoint, defaults={"edition": edition, "days": days, "acts": acts}
    )
    return True


def _room_for_new(edition):
    if VisitorPush.objects.filter(edition=edition).count() >= MAX_SUBSCRIPTIONS:
        return False
    key = f"bezoekers:push-nieuw:{int(time.time()) // 3600}"
    cache.add(key, 0, 3700)
    try:
        return cache.incr(key) <= NEW_PER_HOUR
    except ValueError:  # net verlopen
        cache.add(key, 1, 3700)
        return True


def unsubscribe(endpoint):
    VisitorPush.objects.filter(endpoint=endpoint).delete()


# --- Wat de telefoon ophaalt ---------------------------------------------------------


def feed(edition, now=None):
    """Recente berichten en de acts die zo beginnen. Voor iedereen hetzelfde;
    de telefoon kiest zelf wat bij zijn dagen en favorieten hoort. Zonder
    opgegeven tijd even onthouden (FEED_CACHE_SECONDS)."""
    if now is None:
        cached = cache.get(FEED_CACHE_KEY)
        if cached is not None:
            return cached
        result = _feed(edition, timezone.now())
        cache.set(FEED_CACHE_KEY, result, FEED_CACHE_SECONDS)
        return result
    return _feed(edition, now)


def _feed(edition, now):
    messages = VisitorMessage.objects.filter(
        edition=edition,
        sent_at__isnull=False,
        cancelled_at__isnull=True,
        sent_at__gte=now - MESSAGE_LIFETIME,
    ).order_by("sent_at", "pk")
    soon = []
    # Uit het onthouden pakket (content.current), niet elke keer opnieuw gebouwd.
    for act in json.loads(content.current()[0]).get("acts", []):
        start = _parse(act["start"])
        if start and now <= start <= now + REMIND_BEFORE + REMIND_WINDOW:
            soon.append({"id": act["id"], "name": act["name"], "stage": act["stage"], "start_label": act["start_label"]})
    return {
        "messages": [
            {
                "id": message.pk,
                "title": message.title,
                "body": message.body,
                "day": message.day_id,
                "feedback": message.feedback_day_id,
            }
            for message in messages
        ],
        "soon": soon,
    }


def _parse(value):
    from datetime import datetime

    return datetime.fromisoformat(value) if value else None


# --- Versturen -----------------------------------------------------------------------


def _audience(edition, day_id=None):
    subscriptions = VisitorPush.objects.filter(edition=edition)
    if day_id:
        subscriptions = subscriptions.filter(Q(days=[]) | Q(days__contains=[day_id]))
    return subscriptions


def wake(subscriptions):
    """Wekt alle telefoons; ruimt abonnementen op die niet meer bestaan.
    Geeft het aantal geslaagde wekken terug."""
    items = list(subscriptions.only("pk", "endpoint"))
    if not items:
        return 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(lambda item: send_wakeup(item, timeout=3), items))
    gone = [item.pk for item, (_ok, remove) in zip(items, results, strict=True) if remove]
    if gone:
        VisitorPush.objects.filter(pk__in=gone).delete()
    return sum(1 for ok, _remove in results if ok)


def due_messages(now=None):
    """Berichten waarvan het tijdstip is aangebroken, één keer."""
    now = now or timezone.now()
    sent = []
    for message_id in VisitorMessage.objects.filter(
        sent_at__isnull=True, cancelled_at__isnull=True, send_at__lte=now
    ).values_list("pk", flat=True):
        with transaction.atomic():
            message = (
                VisitorMessage.objects.select_for_update(skip_locked=True)
                .filter(pk=message_id, sent_at__isnull=True, cancelled_at__isnull=True)
                .first()
            )
            if message is None:
                continue
            # Eerst als verstuurd markeren: zo staat het bericht al in de feed
            # als de telefoons wakker worden.
            message.sent_at = timezone.now()
            message.save(update_fields=["sent_at"])
        cache.delete(FEED_CACHE_KEY)
        message.recipients = wake(_audience(message.edition, message.day_id))
        message.save(update_fields=["recipients"])
        sent.append(message)
    return sent


def due_reminders(edition, now=None):
    """Herinneringen voor acts die over ongeveer een kwartier beginnen."""
    now = now or timezone.now()
    done = []
    for act in content.build(edition)["acts"]:
        start = _parse(act["start"])
        if not start or not (now + REMIND_BEFORE - REMIND_WINDOW <= start <= now + REMIND_BEFORE):
            continue
        reminder, created = ActReminder.objects.get_or_create(act_id=act["id"])
        if not created:
            continue
        reminder.recipients = wake(VisitorPush.objects.filter(edition=edition, acts__contains=[act["id"]]))
        reminder.save(update_fields=["recipients"])
        done.append(act["name"])
    return done


def tidy():
    """Abonnementen die lang niets van zich lieten horen. Altijd op de echte
    klok, niet op een opgegeven tijdstip."""
    return VisitorPush.objects.filter(seen_at__lt=timezone.now() - STALE_AFTER).delete()[0]


def tick(now=None):
    """Eén ronde: berichten, herinneringen, opruimen. Zonder pushsleutel niets."""
    from festival.models import Edition

    from .models import PublicApp

    from . import feedback

    # Feedback opruimen hoort er altijd bij, ook zonder pushsleutel.
    feedback_removed = feedback.tidy()
    if not push_available():
        return {"available": False, "feedback_removed": feedback_removed}
    edition = Edition.current()
    result = {"available": True, "messages": [], "reminders": [], "removed": tidy(), "feedback_removed": feedback_removed}
    # Zolang de app dicht is, wacht een bericht: de telefoons zouden het niet
    # kunnen ophalen.
    if edition and PublicApp.is_open_for(edition):
        # Herinneringen eerst: die hebben een venster van een paar minuten, een
        # bericht kan een ronde wachten.
        result["reminders"] = due_reminders(edition, now)
        # De vraag na elke dag klaarzetten; verstuurd als een gewoon bericht.
        feedback.schedule(edition, now)
        result["messages"] = [message.pk for message in due_messages(now)]
    return result
