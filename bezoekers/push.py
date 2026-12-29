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
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from uren.push import push_available, send_wakeup
from uren.rate_limits import VISITOR_PUSH_NEW, VISITOR_PUSH_NEW_TOTAL, hit
from uren.push_transport import validate_endpoint

from . import content
from .models import ActReminder, VisitorMessage, VisitorPush

logger = logging.getLogger(__name__)

REMIND_BEFORE = timedelta(minutes=15)
# Een herinnering die door een storing te laat zou komen, slaan we over. Ruim,
# want een groot bericht naar duizenden telefoons kan een ronde minuten ophouden
# (review 1 december 2026).
REMIND_WINDOW = timedelta(minutes=10)
# Een bericht dat zo lang over tijd is (app dicht, geen sleutel, storing) gaat
# niet alsnog naar iedereen: "regen op komst" van gisteren helpt niemand.
MESSAGE_TOO_LATE = timedelta(minutes=30)
# Hoe lang een bericht in /api/meldingen.json blijft staan.
MESSAGE_LIFETIME = timedelta(hours=6)
# Een abonnement dat zo lang niets van zich liet horen, ruimen we op.
STALE_AFTER = timedelta(days=120)
WORKERS = 24
MAX_ACTS = 200
# Dagen: een vaste grens, niet het aantal zichtbare dagen. Een telefoon die nog
# een net verborgen dag meestuurt, werd anders in zijn geheel geweigerd.
MAX_DAYS = 60
# Een plafond tegen nep-aanmeldingen (security-reviews 30 november en
# 1 december 2026): een verzonnen pushadres van Apple komt door de controle en
# elk bericht wekt iedereen. Dus per adres hoogstens zoveel nieuwe telefoons per
# uur (uren/rate_limits: VISITOR_PUSH_NEW, ruim voor gedeelde 4G-adressen), voor
# alle adressen samen zoveel per uur (VISITOR_PUSH_NEW_TOTAL) en zoveel in
# totaal. De tellers staan in de database, dus ze gelden voor alle processen
# samen. Een bestaande telefoon mag altijd bijwerken.
MAX_SUBSCRIPTIONS = getattr(settings, "VISITOR_PUSH_MAX", 30000)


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
    days = _ids(data.get("days", []), day_ids, MAX_DAYS)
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


def subscribe(edition, endpoint, days, acts, identity="onbekend"):
    """Aanmelden of bijwerken. False als er nu geen nieuwe telefoon bij mag."""
    # update() zet auto_now niet: seen_at zelf bijwerken, anders ruimt tidy()
    # een telefoon die net nog bijwerkte 120 dagen na aanmelden op.
    if VisitorPush.objects.filter(endpoint=endpoint).update(
        edition=edition, days=days, acts=acts, seen_at=timezone.now()
    ):
        return True
    if not _room_for_new(edition, identity):
        logger.warning("Pushaanmelding geweigerd: plafond voor nieuwe telefoons bereikt.")
        return False
    VisitorPush.objects.update_or_create(
        endpoint=endpoint, defaults={"edition": edition, "days": days, "acts": acts}
    )
    return True


def _room_for_new(edition, identity):
    if VisitorPush.objects.filter(edition=edition).count() >= MAX_SUBSCRIPTIONS:
        return False
    if not hit(VISITOR_PUSH_NEW, identity)[0]:
        return False
    return hit(VISITOR_PUSH_NEW_TOTAL, "alle")[0]


def unsubscribe(endpoint):
    VisitorPush.objects.filter(endpoint=endpoint).delete()


# --- Wat de telefoon ophaalt ---------------------------------------------------------


def feed(edition, now=None):
    """Recente berichten en de acts die zo beginnen. Voor iedereen hetzelfde;
    de telefoon kiest zelf wat bij zijn dagen en favorieten hoort.

    Niet onthouden: het versturen gebeurt in een ander proces dan de webserver,
    dus een onthouden feed kon na een bericht nog zonder dat bericht zijn en
    liet de telefoon "Er is nieuws" tonen (review 1 december 2026). De acts komen
    uit het onthouden pakket; de berichten zijn één kleine query."""
    return _feed(edition, now or timezone.now())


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
                "survey": message.survey,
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


def wake(subscriptions, message=None):
    """Wekt alle telefoons; ruimt abonnementen op die niet meer bestaan.
    Geeft het aantal geslaagde wekken terug. ``message`` (titel, tekst, adres)
    is voor de app uit de store, die de tekst zelf toont; een browser haalt
    hem op uit de feed."""
    items = list(subscriptions.only("pk", "endpoint"))
    if not items:
        return 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(lambda item: send_wakeup(item, timeout=3, message=message), items))
    gone = [item.pk for item, (_ok, remove) in zip(items, results, strict=True) if remove]
    if gone:
        VisitorPush.objects.filter(pk__in=gone).delete()
    return sum(1 for ok, _remove in results if ok)


def due_messages(edition, now=None):
    """Berichten van deze editie waarvan het tijdstip is aangebroken, één keer.
    Een bericht dat al te lang over tijd is, gaat niet meer uit."""
    now = now or timezone.now()
    late = VisitorMessage.objects.filter(
        edition=edition, sent_at__isnull=True, cancelled_at__isnull=True, send_at__lt=now - MESSAGE_TOO_LATE
    )
    for message in late:
        logger.warning("Pushbericht %s niet verstuurd: te laat (%s).", message.pk, message.send_at)
    late.update(cancelled_at=timezone.now())
    sent = []
    for message_id in VisitorMessage.objects.filter(
        edition=edition, sent_at__isnull=True, cancelled_at__isnull=True, send_at__lte=now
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
        message.recipients = wake(_audience(message.edition, message.day_id), (message.title, message.body, "#/nu"))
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
        reminder, created = ActReminder.objects.get_or_create(act_id=act["id"], defaults={"start": start})
        if not created:
            # Verschoven act: voor de nieuwe tijd opnieuw herinneren, één keer.
            # (Een regel van vóór dit veld heeft geen tijd: die telt als gedaan.)
            if reminder.start is None or reminder.start == start:
                continue
            claimed = ActReminder.objects.filter(pk=reminder.pk, start=reminder.start).update(
                start=start, sent_at=timezone.now()
            )
            if not claimed:
                continue  # een andere ronde was net eerder
        text = (f"Over een kwartier: {act['name']}", f"Begint om {act.get('start_label', '')}", f"#/act/{act['id']}")
        reminder.recipients = wake(VisitorPush.objects.filter(edition=edition, acts__contains=[act["id"]]), text)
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

    from . import feedback, lost, survey

    # Opruimen hoort er altijd bij, ook zonder pushsleutel: de feedback, en de
    # meldingen van verloren en gevonden voorwerpen (met een naam en nummer).
    # Eerst de meldingen met een naam en nummer: die mogen niet blijven
    # liggen doordat een andere opruimronde struikelt.
    lost.tidy()
    feedback_removed = feedback.tidy() + survey.tidy()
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
        # En de dag na de laatste dag de mini-enquête over het hele festival.
        survey.schedule(edition, now)
        result["messages"] = [message.pk for message in due_messages(edition, now)]
    return result
