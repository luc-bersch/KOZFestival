"""Het inhoudspakket: alles wat de bezoekersapp nodig heeft, in één bestand.

De telefoon haalt dit één keer op en bewaart het, zodat timetable en kaart
zonder netwerk werken. Het is voor iedereen hetzelfde en bevat niets
persoonlijks, dus een CDN mag het uitserveren.

**Dit is de enige plek waar gegevens naar het publiek gaan.** Elk veld staat
hier bij naam; een nieuw veld op ``Act`` of ``EventDay`` komt dus nooit
vanzelf naar buiten. ``bezoekers/test_publiek.py`` bewaakt dat.

Niets is zichtbaar tot iemand het zichtbaar maakt: een dag heeft daarvoor een
``DayInfo`` met het vinkje aan nodig, een act een ``ActListing`` met het
vinkje aan, en de plattegrond (met haar punten) het vinkje op de kaart. De
afbeeldingen volgen dezelfde regels (``visible_listings``, ``visible_map``),
zodat een foto nooit te zien is van iets dat niet in het pakket staat.
"""

import hashlib
import json
from datetime import datetime, time, timedelta

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from festival.models import Edition, EventDay
from festival.views_runsheet import DAY_STARTS

from . import hunt as hunt_content
from .models import CROWD_MINUTES, ActListing, Farewell, InfoBlock, Poi, PublicApp, SiteMap, Stage

CACHE_KEY = "bezoekers:inhoud"
# Hoe lang een webproces het pakket onthoudt. Een wijziging in het beheer is
# dus binnen deze tijd (plus de cache van de telefoon) overal zichtbaar.
CACHE_SECONDS = 30


def _date(day, value):
    date = day.date
    if value.hour * 60 + value.minute < DAY_STARTS:
        date += timedelta(days=1)
    return date


def _moment(day, value, after=None):
    """Datum en tijd van een optreden. Wat vóór 05:00 begint hoort bij de
    nacht van de festivaldag en valt dus op de volgende kalenderdag.

    ``after`` is het begin waar dit einde bij hoort. Begint iets 's middags,
    's avonds of 's nachts en zou het einde in de ochtend vóór dat begin
    vallen (begin 04:30, einde 05:15; open van 14:00 tot 05:30), dan is het
    de ochtend erna. Al het andere blijft staan: dat is een tikfout, geen
    nacht."""
    if value is None:
        return None
    moment = datetime.combine(_date(day, value), value)
    if after is not None and value.hour < 12:
        begins_late = after.hour >= 12 or after.hour * 60 + after.minute < DAY_STARTS
        if begins_late and moment < datetime.combine(_date(day, after), after):
            moment += timedelta(days=1)
    return timezone.make_aware(moment).isoformat(timespec="minutes")


def _clock(value):
    return value.strftime("%H:%M") if value else None


# --- Wat zichtbaar is ----------------------------------------------------------


def visible_days(edition):
    """Showdagen die uitdrukkelijk zichtbaar zijn gemaakt."""
    return (
        EventDay.objects.filter(
            edition=edition, kind=EventDay.Kind.SHOW, visitor_info__published=True
        )
        .select_related("visitor_info")
        # De sfeerfoto is een blob; het pakket heeft alleen de hash nodig.
        .defer("visitor_info__image")
        .order_by("date", "name")
    )


def visible_listings(edition):
    """Acts die het publiek mag zien: zichtbaar gemaakt, op een zichtbare
    showdag en met een begintijd."""
    return ActListing.objects.filter(
        published=True,
        act__edition=edition,
        # Ook de dag zelf moet bij deze editie horen; één scheve regel mag het
        # pakket niet voor iedereen laten stuklopen.
        act__event_day__edition=edition,
        act__start_time__isnull=False,
        act__event_day__kind=EventDay.Kind.SHOW,
        act__event_day__visitor_info__published=True,
    )


def visible_map(edition):
    return SiteMap.objects.filter(edition=edition, published=True)


# --- Het pakket ----------------------------------------------------------------


def public_act_image(act_id, image_hash):
    return f"/media/act/{act_id}-{image_hash}.jpg"


def public_day_image(day_id, image_hash):
    return f"/media/dag/{day_id}-{image_hash}.jpg"


def public_map_image(image_hash):
    return f"/media/kaart-{image_hash}.jpg"


def public_farewell_image(image_hash):
    return f"/media/bedankt-{image_hash}.jpg"


def public_sponsor_image(sponsor_id, image_hash):
    return f"/media/partner/{sponsor_id}-{image_hash}.jpg"


def visible_sponsors(edition):
    """De sponsoren van de tegel "Mede mogelijk gemaakt door": wie een
    toegezegde deal heeft met recht op een logo (sponsoring/services.py).
    Geeft per sponsor de relatie en de maat."""
    from sponsoring import services

    return services.app_partners(edition)


# De koppen op koz-festival.nl/sponsors, in de volgorde van de pagina.
WEBSITE_TIERS = (
    ("stage", "Stagepartners"),
    ("hoofd", "Hoofdsponsoren"),
    ("goud", "Goud"),
    ("zilver", "Zilver"),
    ("brons", "Brons"),
)


def website_sponsors(edition):
    """De sponsoren voor de website, per categorie: wie een toegezegde deal
    heeft, een plek op de website en een logo (sponsoring/services.py). Los
    van de bezoekersapp: de website toont sponsoren ook als de app dicht is."""
    from sponsoring import services

    return services.web_sponsors(edition) if edition else []


def website_payload(edition, absolute):
    """Wat de website ophaalt. Alleen de naam, de website, het logo en de
    tekst eronder (Hoofdsponsor, Mainstage-partner); niets over de deal of
    het bedrag. ``absolute`` maakt van een pad een adres."""
    rows = website_sponsors(edition)
    return {
        "edition": edition.name if edition else None,
        "tiers": [
            {
                "key": key,
                "title": title,
                "sponsors": [
                    {
                        "name": row["relation"].name,
                        "url": _link(row["relation"].website),
                        "logo": absolute(public_sponsor_image(row["relation"].pk, row["relation"].logo_hash)),
                        "label": row["label"],
                    }
                    for row in rows
                    if row["tier"] == key
                ],
            }
            for key, title in WEBSITE_TIERS
        ],
    }


def visible_sponsor_logos(edition, app_open=True):
    """De logo's die naar buiten mogen: van wie op de tegel in de app staat
    (als de app open is) en van wie op de website staat."""
    from sponsoring.models import RelationLogo

    relations = {row["relation"].pk for row in website_sponsors(edition)}
    if app_open and edition:
        relations |= {row["relation"].pk for row in visible_sponsors(edition)}
    return RelationLogo.objects.filter(relation__in=relations)


def _link(url):
    """Alleen gewone webadressen naar buiten (geen javascript: of ftp:)."""
    return url if url.startswith(("https://", "http://")) else None


def _farewell(edition, image):
    from .survey import options

    form = Farewell.objects.filter(edition=edition).defer("photo").first() or Farewell(edition=edition)
    links = [
        {"kind": kind, "label": label, "url": _link(url)}
        for kind, label, url in (
            ("voorverkoop", "Tickets volgend jaar", form.presale_url),
            ("vrijwilliger", "Word vrijwilliger", form.volunteer_url),
            ("nieuwsbrief", "Schrijf je in voor de nieuwsbrief", form.newsletter_url),
        )
    ]
    return {
        "title": form.title,
        "body": form.body,
        "photo": image(form.photo_hash) if form.photo_hash else None,
        "links": [link for link in links if link["url"]],
        "next": form.next_date.isoformat() if form.next_date else None,
        "survey": (
            {"top": options(form.survey_top), "missed": options(form.survey_missed)} if form.survey_open else None
        ),
    }


def build(
    edition,
    act_image=public_act_image,
    map_image=public_map_image,
    farewell_image=public_farewell_image,
    sponsor_image=public_sponsor_image,
    day_image=public_day_image,
):
    """Het pakket voor één editie, als gewone dict.

    De adressen van de afbeeldingen zijn die van het bezoekersadres; het
    voorbeeld in het beheer geeft zijn eigen adressen mee (views.preview).
    """
    # Op volgorde van openen: twee onderdelen op één datum (KOZ Kids 's middags,
    # KOZ-Cantus 's avonds) staan zo ook in de app in de goede volgorde.
    days = {
        day.pk: day
        for day in sorted(
            visible_days(edition),
            key=lambda day: (day.date, day.visitor_info.opens or time.min, day.name),
        )
    }

    acts = []
    used_stages = set()
    for listing in visible_listings(edition).select_related("act").defer("image"):
        act = listing.act
        day = days.get(act.event_day_id)
        if day is None:
            continue
        used_stages.add(listing.stage_id)
        acts.append(
            {
                "id": act.pk,
                "name": act.name,
                "day": day.pk,
                "stage": listing.stage_id,
                "start": _moment(day, act.start_time),
                "end": _moment(day, act.end_time, act.start_time),
                "start_label": _clock(act.start_time),
                "end_label": _clock(act.end_time),
                "description": listing.description,
                "image": act_image(act.pk, listing.image_hash) if listing.image_hash else None,
                # Van wie een tributeband de muziek speelt, en waar je alvast
                # kunt luisteren (alleen Spotify of YouTube, forms.LISTEN_HOSTS).
                "tribute": listing.tribute_of,
                "listen": listing.listen_url or None,
            }
        )
    acts.sort(key=lambda item: (item["start"], item["name"].casefold()))

    site_map = visible_map(edition).defer("image").first()
    # Zonder zichtbare kaart ook geen punten: een kaart in aanbouw kan plekken
    # tonen die niet voor het publiek zijn.
    pois = (
        list(Poi.objects.filter(edition=edition, active=True).prefetch_related("menu_items"))
        if site_map
        else []
    )
    poi_ids = {poi.pk for poi in pois}
    hunt = hunt_content.visible(edition)
    crowd_since = timezone.now() - timedelta(minutes=CROWD_MINUTES)
    public_app = PublicApp.objects.filter(edition=edition).first()

    return {
        "open": True,
        "edition": edition.name,
        "days": [
            {
                "id": day.pk,
                "name": day.visitor_info.title or day.name,
                "date": day.date.isoformat(),
                "opens": _moment(day, day.visitor_info.opens),
                "closes": _moment(day, day.visitor_info.closes, day.visitor_info.opens),
                "image": day_image(day.pk, day.visitor_info.image_hash) if day.visitor_info.image_hash else None,
            }
            for day in days.values()
        ],
        # Alleen podia waar een zichtbare act op staat.
        "stages": [
            {
                "id": stage.pk,
                "name": stage.name,
                "color": stage.color.upper(),
                "poi": stage.poi_id if stage.poi_id in poi_ids else None,
            }
            for stage in Stage.objects.filter(edition=edition)
            if stage.pk in used_stages
        ],
        "acts": acts,
        "map": (
            {
                "image": map_image(site_map.image_hash),
                "width": site_map.width,
                "height": site_map.height,
            }
            if site_map
            else None
        ),
        "pois": [
            {
                "id": poi.pk,
                "name": poi.name,
                "category": poi.category,
                "x": float(poi.x),
                "y": float(poi.y),
                "description": poi.description,
                # De menukaart van een kraam of bar; de prijs in munten.
                "menu": [
                    {
                        "name": item.name,
                        "price": float(item.price) if item.price is not None else None,
                        "note": item.note,
                        "vegetarian": item.vegetarian,
                        "alcohol_free": item.alcohol_free,
                    }
                    for item in poi.menu_items.all()
                ],
                # Alleen een recente drukte; de app laat hem na CROWD_MINUTES
                # zelf ook weer los (crowd_at), want het pakket kan blijven staan.
                **(
                    {"crowd": poi.crowd, "crowd_at": poi.crowd_at.isoformat(timespec="minutes")}
                    if poi.crowd and poi.crowd_at and poi.crowd_at >= crowd_since
                    else {"crowd": "", "crowd_at": None}
                ),
            }
            for poi in pois
        ],
        "categories": [
            {"id": value, "name": label} for value, label in Poi.Category.choices
        ],
        "info": [
            {"id": block.pk, "kind": block.kind, "title": block.title, "body": block.body}
            for block in InfoBlock.objects.filter(edition=edition, published=True)
        ],
        # De speurtocht van KOZ Kids (bezoekers/hunt.py), als hij zichtbaar is.
        "hunt": hunt_content.bundle(hunt, poi_ids) if hunt else None,
        # Waar de routeknop heen wijst (Info, Bereikbaarheid).
        "route": (public_app.address if public_app else "") or None,
        # Het bedankscherm na het festival (bezoekers/survey.py).
        "farewell": _farewell(edition, farewell_image),
        # Sponsoren met hun logo ("Mede mogelijk gemaakt door"). Alleen de
        # naam, de website en het logo; niets over de deal of het bedrag. Wie
        # nog geen logo heeft aangeleverd staat er nog niet.
        "sponsors": [
            {
                "id": row["relation"].pk,
                "name": row["relation"].name,
                "url": _link(row["relation"].website),
                "logo": sponsor_image(row["relation"].pk, row["relation"].logo_hash),
                "large": row["size"] == "groot",
            }
            for row in visible_sponsors(edition)
            if row["relation"].logo_hash
        ],
        # De noodmelding bovenaan elk scherm. "id" verandert bij elke nieuwe
        # melding, zodat wie de vorige wegtikte de nieuwe wel ziet.
        "alert": (
            {
                "id": public_app.alert_at.isoformat(timespec="microseconds"),
                "title": public_app.alert_title,
                "body": public_app.alert_body,
            }
            if public_app and public_app.alert_active and public_app.alert_at
            else None
        ),
    }


def closed(edition):
    """Wat het publiek krijgt zolang de app dicht is: alleen dat zij dicht is."""
    return {"open": False, "edition": edition.name if edition else None}


def _dump(data):
    return json.dumps(
        data, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode()


def current():
    """(json-bytes, etag, open) van de huidige editie; kort onthouden per proces."""
    cached = cache.get(CACHE_KEY)
    if cached is not None:
        return cached
    edition = Edition.current()
    data = build(edition) if PublicApp.is_open_for(edition) else closed(edition)
    # De versie is de hash van de inhoud en zit ook in het pakket zelf, zodat
    # de app kan zien of zij al de nieuwste inhoud heeft.
    version = hashlib.sha256(_dump(data)).hexdigest()[:16]
    result = (_dump({**data, "version": version}), f'"{version}"', bool(data.get("open")))
    cache.set(CACHE_KEY, result, CACHE_SECONDS)
    return result


def is_open():
    """Of de app open is, volgens hetzelfde onthouden pakket. De voorpagina en
    het pakket zijn het zo altijd eens; anders kreeg een telefoon net na het
    openen de app maar een dicht pakket."""
    return current()[2]


def changed():
    """Na een wijziging in het beheer: dit proces toont meteen het nieuwe
    pakket. De andere webprocessen volgen binnen ``CACHE_SECONDS``.

    Ook ná de commit nog een keer: een bezoeker die tijdens de transactie het
    pakket opvraagt, zou anders de oude inhoud opnieuw onthouden. Dat telt het
    zwaarst bij iets dat juist van de app af moet.
    """
    cache.delete(CACHE_KEY)
    transaction.on_commit(lambda: cache.delete(CACHE_KEY))
