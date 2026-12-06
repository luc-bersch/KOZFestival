"""De vrijwilligersvergoeding voor de opbouwploeg.

De urenmodule rekent al tegoeden uit (``uren/credits_engine.py``). Dit bestand
richt die in voor KOZ en bewaakt de wettelijke grenzen:

- de opbouwploeg krijgt het wettelijke uurbedrag, en op een afbreekdag een vast
  bedrag in plaats daarvan;
- de KOZ-organisatie registreert alleen uren (zie ``access.crew_group``);
- de maxima per uur, maand en jaar staan per kalenderjaar in
  ``AllowanceLimits``. De app haalt ze bij de Belastingdienst op en legt ze
  als voorstel voor; een beheerder bevestigt ze.

Boven het maandmaximum wordt gewoon uitgekeerd; de beheerder krijgt een
waarschuwing en beslist zelf (keuze van KOZ, november 2026).
"""

import html
import re
import urllib.request
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from uren.credits_engine import duration_text
from uren.models import CreditCondition, CreditRule, CreditType, SpecialDay, TimeEntry

from .access import Module
from .models import AllowanceLimits, Edition, EventDay

SOURCE_URL = (
    "https://www.belastingdienst.nl/wps/wcm/connect/bldcontentnl/belastingdienst/"
    "zakelijk/bijzondere_regelingen/stichtingen_en_verenigingen/"
    "vrijwilligers-personeel-en-loonheffingen/vrijwilligersregeling"
)
TYPE_KEY = "uitbetaling"
HOURLY_RULE = "Uurvergoeding opbouwploeg"
TEARDOWN_AMOUNT = Decimal("100")
# Vanaf hoeveel uur op een afbreekdag het vaste bedrag geldt. Aan te passen
# onder Tegoeden, Regels.
TEARDOWN_MIN_HOURS = Decimal("1")
NOTIFY_KIND = "festival_vergoeding"
RETRY_AFTER = timedelta(hours=20)

# Buiten deze grenzen is een opgehaald bedrag vrijwel zeker verkeerd gelezen.
SANE = {
    "hourly": (Decimal("3"), Decimal("15")),
    "hourly_young": (Decimal("2"), Decimal("15")),
    "monthly": (Decimal("150"), Decimal("500")),
    "yearly": (Decimal("1500"), Decimal("5000")),
}
_EURO = r"€\s*([\d.]+(?:,\d{1,2})?)"
_PATTERNS = {
    "monthly": _EURO + r"\s*per maand",
    "yearly": _EURO + r"\s*per jaar",
    "hourly": _EURO + r"\s*als de vrijwilliger 21\s*jaar of ouder",
    "hourly_young": r"jonger zijn dan 21\s*jaar,? geldt een maximumuurloon van\s*" + _EURO,
}


# --- Bedragen ophalen --------------------------------------------------------


def _amount(text):
    try:
        return Decimal(text.replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def parse(page, year):
    """De vier bedragen uit de pagina van de Belastingdienst, of ``None``.

    Liever niets dan iets verkeerds: de pagina moet het jaar noemen, alle vier
    de bedragen moeten gevonden zijn en binnen een geloofwaardige marge vallen.
    """
    text = html.unescape(re.sub(r"<[^>]*>", " ", page))
    text = re.sub(r"\s+", " ", text.replace("\xa0", " "))
    if f"In {year} " not in text:
        return None
    found = {}
    for name, pattern in _PATTERNS.items():
        match = re.search(pattern, text)
        value = _amount(match.group(1)) if match else None
        low, high = SANE[name]
        if value is None or not low <= value <= high:
            return None
        found[name] = value
    if found["hourly_young"] > found["hourly"] or found["monthly"] * 12 < found["yearly"]:
        return None
    return found


def fetch(year):
    """Haalt de bedragen voor ``year`` op. ``None`` als dat niet lukt of de
    pagina het jaar nog niet noemt. Stuurt niets mee over deze installatie."""
    request = urllib.request.Request(SOURCE_URL, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:  # noqa: S310 - vast https-adres
            page = response.read(2_000_000).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - geen netwerk is geen fout van de app
        return None
    return parse(page, year)


def confirmed(today=None):
    """De bevestigde bedragen die nu gelden: die van dit jaar, anders de
    laatste van daarvoor."""
    year = (today or timezone.localdate()).year
    rows = AllowanceLimits.objects.filter(confirmed_at__isnull=False)
    return rows.filter(year__lte=year).first() or rows.last()


def proposal(today=None):
    """Bedragen voor dit jaar die nog op bevestiging wachten."""
    year = (today or timezone.localdate()).year
    return AllowanceLimits.objects.filter(year=year, confirmed_at__isnull=True).first()


def check_new_year(today=None, fetcher=fetch):
    """Zorgt dat er voor het lopende jaar bedragen klaarstaan.

    Draait mee met de herinneringen. Lukt ophalen, dan staan de nieuwe bedragen
    klaar als voorstel; lukt het niet, dan staat het vorige jaar er als
    voorstel en proberen we het later opnieuw. Beheerders krijgen één melding.
    Geeft terug wat er gebeurde: ``""``, ``"voorstel"`` of ``"bijgewerkt"``.
    """
    today = today or timezone.localdate()
    now = timezone.now()
    row = AllowanceLimits.objects.filter(year=today.year).first()
    if row and (row.is_confirmed or row.fetched):
        return ""
    if row and row.checked_at and now - row.checked_at < RETRY_AFTER:
        return ""
    found = fetcher(today.year)
    if row:
        row.checked_at = now
        if found:
            for name, value in found.items():
                setattr(row, name, value)
            row.fetched = True
        row.save()
        return "bijgewerkt" if found else ""
    previous = AllowanceLimits.objects.filter(year__lt=today.year).first()
    values = found or (
        {name: getattr(previous, name) for name in SANE} if previous else None
    )
    if values is None:
        return ""
    AllowanceLimits.objects.create(
        year=today.year, fetched=bool(found), checked_at=now, **values
    )
    _notify_admins(today.year, bool(found))
    return "voorstel"


def _notify_admins(year, fetched):
    from uren.push import notify

    User = get_user_model()
    body = (
        f"De bedragen voor {year} zijn opgehaald bij de Belastingdienst. Controleer en bevestig ze."
        if fetched
        else f"De bedragen voor {year} konden niet worden opgehaald. Vul ze in en bevestig ze."
    )
    for admin in User.objects.filter(is_admin=True, status=User.Status.ACTIVE, is_active=True):
        notify(
            admin,
            kind=NOTIFY_KIND,
            title=f"Vrijwilligersvergoeding {year}",
            body=body,
            url=reverse("festival_allowance"),
        )


# --- Inrichten ---------------------------------------------------------------


def credit_type():
    return CreditType.objects.filter(key=TYPE_KEY).first()


def _day_window(day):
    start = timezone.make_aware(datetime.combine(day, time.min))
    return start, timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))


@transaction.atomic
def apply(limits, actor=None):
    """Zet de tegoedsoort en de regels klaar volgens de bevestigde bedragen.

    Veilig om te herhalen. Het uurbedrag en het jaarmaximum volgen altijd de
    bedragen; een afbreekregel die al bestaat blijft zoals de beheerder hem
    heeft gezet. Geeft een lijst met wat er veranderde.
    """
    done = []
    kind, created = CreditType.objects.get_or_create(
        key=TYPE_KEY,
        defaults={
            "name": "Vrijwilligersvergoeding", "unit": CreditType.Unit.MONEY,
            "unit_singular": "euro", "unit_plural": "euro", "decimals": 2,
            "payable": True, "sort_order": 60,
        },
    )
    if created:
        done.append("Tegoedsoort Vrijwilligersvergoeding aangemaakt.")
    if kind.annual_max != limits.yearly or not kind.active or not kind.payable:
        kind.annual_max, kind.active, kind.payable = limits.yearly, True, True
        kind.full_clean()
        kind.save()
        done.append(f"Jaarmaximum gezet op {kind.format_amount(limits.yearly)}.")

    hourly = CreditRule.objects.filter(
        credit_type=kind, audience=Module.BUILD, payout_kind=CreditRule.Payout.PER_HOUR
    ).first()
    if hourly is None:
        hourly = CreditRule(
            credit_type=kind, name=HOURLY_RULE, audience=Module.BUILD.value,
            payout_kind=CreditRule.Payout.PER_HOUR, amount=limits.hourly,
            hours_scope=CreditRule.HoursScope.ALL, order=20, active=True, created_by=actor,
        )
        hourly.full_clean()
        hourly.save()
        done.append(f"Uurvergoeding van {kind.format_amount(limits.hourly)} voor de opbouwploeg aangemaakt.")
    elif hourly.amount != limits.hourly:
        hourly.amount = limits.hourly
        hourly.full_clean()
        hourly.save()
        done.append(f"Uurvergoeding bijgewerkt naar {kind.format_amount(limits.hourly)}.")

    edition = Edition.current()
    days = EventDay.objects.filter(edition=edition, kind=EventDay.Kind.TEARDOWN) if edition else []
    for rule in stale_teardown_rules(kind, days):
        rule.active = False
        rule.save(update_fields=["active"])
        done.append(
            f"Vast bedrag op {timezone.localtime(rule.hours_special_day.starts_at):%d-%m-%Y} uitgezet: "
            "daar staat geen afbraakdag meer."
        )
    for day in days:
        start, end = _day_window(day.date)
        special, new_day = SpecialDay.objects.get_or_create(
            key=f"afbraak_{day.date:%Y%m%d}",
            defaults={"name": day.name[:80], "starts_at": start, "ends_at": end, "created_by": actor},
        )
        if not new_day and (special.starts_at, special.ends_at) != (start, end):
            continue  # door de beheerder aangepast venster: afblijven
        existing = CreditRule.objects.filter(credit_type=kind, hours_special_day=special).order_by("pk").first()
        if existing is not None:
            if not existing.active:
                # Uitgezet toen de afbraakdag hier wegging (hierboven), en nu
                # staat de dag er weer: dan hoort het vaste bedrag er ook weer.
                existing.active = True
                existing.save(update_fields=["active"])
                done.append(
                    f"Vast bedrag voor {day.name} ({day.date:%d-%m-%Y}) weer aangezet."
                )
            continue
        rule = CreditRule(
            credit_type=kind, name=f"Afbreekdag {day.name}"[:120], audience=Module.BUILD.value,
            payout_kind=CreditRule.Payout.FIXED, amount=TEARDOWN_AMOUNT,
            hours_scope=CreditRule.HoursScope.DAY, hours_special_day=special,
            consumes_hours=True, order=10, active=True, created_by=actor,
        )
        rule.full_clean()
        rule.save()
        CreditCondition.objects.create(
            rule=rule, kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
            special_day=special, threshold_hours=TEARDOWN_MIN_HOURS,
        )
        done.append(
            f"Vast bedrag van {kind.format_amount(TEARDOWN_AMOUNT)} voor {day.name} "
            f"({day.date:%d-%m-%Y}) aangemaakt."
        )
    return done


def stale_teardown_rules(kind, teardown_days):
    """Actieve afbreekregels op een dag die geen afbraakdag (meer) is.

    Ontstaat als een afbraakdag is verplaatst, verwijderd of van soort
    veranderd nadat de vergoeding was ingericht: wie op de oude datum een uur
    klokt, zou anders het vaste bedrag krijgen. Alleen dagen die nog moeten
    komen; wat geweest is, is al verdiend en blijft zoals het was.
    """
    keep = {f"afbraak_{day.date:%Y%m%d}" for day in teardown_days}
    return list(
        CreditRule.objects.filter(
            credit_type=kind,
            active=True,
            hours_special_day__key__startswith="afbraak_",
            hours_special_day__starts_at__gte=_day_window(timezone.localdate())[0],
        )
        .exclude(hours_special_day__key__in=keep)
        .select_related("hours_special_day")
    )


def status():
    """Wat er nu is ingericht, voor het scherm Vergoedingen."""
    kind = credit_type()
    rules = (
        list(
            CreditRule.objects.filter(credit_type=kind, audience=Module.BUILD)
            .select_related("hours_special_day", "credit_type")
            .order_by("order", "pk")
        )
        if kind
        else []
    )
    edition = Edition.current()
    teardown_days = (
        list(EventDay.objects.filter(edition=edition, kind=EventDay.Kind.TEARDOWN))
        if edition
        else []
    )
    # Een uitgezette regel betaalt niets uit en telt dus niet als ingericht.
    covered = {
        rule.hours_special_day.key for rule in rules if rule.hours_special_day_id and rule.active
    }
    return {
        "type": kind,
        "rules": rules,
        "hourly": next((r for r in rules if r.payout_kind == CreditRule.Payout.PER_HOUR), None),
        "teardown_days": teardown_days,
        "missing_days": [d for d in teardown_days if f"afbraak_{d.date:%Y%m%d}" not in covered],
        "stale_rules": stale_teardown_rules(kind, teardown_days) if kind else [],
    }


# --- Groepen en het maandmaximum ---------------------------------------------


def _active_users():
    User = get_user_model()
    return User.objects.filter(status=User.Status.ACTIVE, is_active=True)


def build_crew():
    """De opbouwploeg: module Opbouw, niet bij de organisatie en geen beheerder."""
    return (
        _active_users()
        .filter(module_access__module=Module.BUILD, is_admin=False)
        .exclude(module_access__module=Module.ORGANISATION)
        .order_by("full_name", "username")
        .distinct()
    )


def organisation_crew():
    return (
        _active_users()
        .filter(Q(module_access__module=Module.ORGANISATION) | Q(is_admin=True))
        .order_by("full_name", "username")
        .distinct()
    )


def _approved(users):
    return TimeEntry.objects.filter(
        volunteer__in=users,
        status=TimeEntry.Status.APPROVED,
        ended_at__isnull=False,
        practice=False,
    )


def group_hours():
    """Goedgekeurde uren in de lopende urenperiode, per groep."""
    from django.db.models import F, Sum

    rows = []
    for label, users in (("Opbouwploeg", build_crew()), ("KOZ-organisatie", organisation_crew())):
        people = list(users)
        minutes = (
            _approved(people)
            .filter(hours_cycle=F("volunteer__current_hours_cycle"))
            .aggregate(total=Sum("stored_duration_minutes"))["total"]
            or 0
        )
        rows.append(
            {"label": label, "people": len(people), "hours_label": duration_text(minutes)}
        )
    return rows


def monthly_overview(limits):
    """Per lid van de opbouwploeg wat de regels per kalendermaand opleveren.

    Alleen maanden boven het maandmaximum van dat jaar komen terug. De
    berekening is die van de urenmodule, losgelaten op de uren van één maand.
    """
    from uren.credits_engine import build_context, summarise

    kind = credit_type()
    if kind is None or limits is None:
        return []
    context = build_context(credit_types=[kind])
    by_year = {row.year: row.monthly for row in AllowanceLimits.objects.filter(confirmed_at__isnull=False)}
    over = []
    for user in build_crew():
        starts = _approved([user]).filter(hours_cycle=user.current_hours_cycle).values_list(
            "started_at", flat=True
        )
        months = sorted({(m.year, m.month) for m in map(timezone.localtime, starts)})
        for year, month in months:

            def in_month(entry, year=year, month=month):
                local = timezone.localtime(entry.started_at)
                return (local.year, local.month) == (year, month)

            summary = summarise(
                user, context=context, with_pending=False, ledger=False, entry_filter=in_month
            )
            earned = next(
                (r.earned for r in summary.results if r.credit_type.pk == kind.pk), Decimal(0)
            )
            maximum = by_year.get(year, limits.monthly)
            if earned > maximum:
                over.append(
                    {
                        "user": user, "year": year, "month": month, "earned": earned,
                        "maximum": maximum, "label": f"{month:02d}-{year}",
                        "earned_label": kind.format_amount(earned),
                        "maximum_label": kind.format_amount(maximum),
                    }
                )
    return over
