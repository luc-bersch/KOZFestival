"""Bewaartermijn van de organisatiegegevens (M5, december 2026).

Contacten, artiestengegevens, notulen, reacties en bijlagen blijven
``PRIVACY_ORG_RETENTION_YEARS`` (standaard 2) jaar na de laatste editie waarin
ze gebruikt zijn. Een editie telt als voorbij wanneer haar laatste eventdag
langer dan die termijn geleden is; een editie zonder dagen of de huidige
editie blijft altijd staan.

Wat er dan weggaat:
- bij artiesten: contactpersoon, telefoon, bijzonderheden en de bijlagen
  (rider, stageplot);
- bij taken: de bijlagen en de reacties;
- bij vergaderingen: de notulen en de open punten;
- vrijkaarten die niet bij een sponsordeal horen (de namen van ontvangers).

Los van een editie: contacten die al zo lang niet zijn aangepast (behalve
wie bij "op de dag" staat), en sponsorrelaties zonder een enkele deal. Een
contact hangt niet aan een editie, dus "gebruikt" is hier "aangepast"; de
beheerder ziet de namen en kan er een bewaren (``keep``), dat telt als
aanpassen. Deals blijven: ze horen bij de boekhouding (zeven jaar) en vallen
niet onder deze termijn.

De opruimknop staat onder Inrichting. Eerst ziet de beheerder wat er weggaat;
pas na bevestigen gaat het weg. Het log bewaart alleen de aantallen.
"""

from dataclasses import dataclass, field
from datetime import date

from django.conf import settings
from django.db import transaction
from django.db.models import Max, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from sponsoring.models import FreeTicket, Relation

from .models import Act, ActAttachment, Contact, Edition, Meeting, TaskAttachment, TaskEvent


def cutoff(today=None):
    """De datum vóór welke iets verlopen is."""
    today = today or timezone.localdate()
    years = settings.PRIVACY_ORG_RETENTION_YEARS
    try:
        return today.replace(year=today.year - years)
    except ValueError:  # 29 februari
        return date(today.year - years, 2, 28)


def expired_editions(today=None):
    limit = cutoff(today)
    return list(
        Edition.objects.filter(is_current=False)
        .annotate(last_day=Max("days__date"))
        .filter(last_day__lt=limit)
    )


@dataclass
class Plan:
    editions: list = field(default_factory=list)
    contact_rows: list = field(default_factory=list)
    relation_rows: list = field(default_factory=list)
    acts: int = 0
    act_files: int = 0
    task_files: int = 0
    comments: int = 0
    meetings: int = 0
    tickets: int = 0
    contacts: int = 0
    relations: int = 0

    COUNTED = ("acts", "act_files", "task_files", "comments", "meetings", "tickets", "contacts", "relations")

    @property
    def total(self):
        return sum(getattr(self, name) for name in self.COUNTED)

    def counts(self):
        return {name: getattr(self, name) for name in self.COUNTED}


def _querysets(today=None):
    editions = expired_editions(today)
    limit = cutoff(today)
    acts = Act.objects.filter(edition__in=editions).filter(
        ~Q(contact_name="") | ~Q(contact_phone="") | ~Q(description="")
    )
    return editions, {
        "acts": acts,
        "act_files": ActAttachment.objects.filter(act__edition__in=editions),
        "task_files": TaskAttachment.objects.filter(task__edition__in=editions),
        "comments": TaskEvent.objects.filter(task__edition__in=editions, kind=TaskEvent.Kind.COMMENT),
        "meetings": Meeting.objects.filter(edition__in=editions).filter(~Q(transcript="") | ~Q(open_points="") | ~Q(summary="")),
        "tickets": FreeTicket.objects.filter(edition__in=editions, deal__isnull=True),
        "contacts": Contact.objects.annotate(changed=Coalesce("updated_at", "created_at"))
        .filter(changed__date__lt=limit, on_day=False)
        # Gemeente en hulpdiensten blijven: die heb je elk jaar nodig.
        .exclude(kind=Contact.Kind.AUTHORITY)
        .order_by("name"),
        # Alleen eigen relaties: een debiteur uit WeFact komt bij de volgende
        # koppeling gewoon terug, en WeFact is daar de bron.
        "relations": Relation.objects.filter(
            created_at__date__lt=limit, deals__isnull=True, debtor_code="", wefact_id=""
        ).order_by("name"),
    }


NAMES_SHOWN = 50


def plan(today=None):
    editions, sets = _querysets(today)
    found = Plan(editions=editions, **{name: rows.count() for name, rows in sets.items()})
    # Wie er los van een editie weggaat, met naam: daar kan een vaste
    # leverancier tussen zitten die gewoon nooit is aangepast.
    found.contact_rows = list(sets["contacts"].only("pk", "name")[:NAMES_SHOWN])
    found.relation_rows = list(sets["relations"].only("pk", "name")[:NAMES_SHOWN])
    return found


def keep(kind, pk, user):
    """Een contact of sponsorrelatie bewaren: telt als aangepast, dus de
    termijn begint opnieuw. Geeft de naam terug, of None."""
    now = timezone.now()
    if kind == "contact":
        item = Contact.objects.filter(pk=pk).first()
        if item:
            Contact.objects.filter(pk=pk).update(updated_at=now, updated_by=user)
    elif kind == "relatie":
        item = Relation.objects.filter(pk=pk).first()
        if item:
            # Een relatie heeft geen "aangepast"; de aanmaakdatum is hier het
            # enige ijkpunt voor de termijn.
            Relation.objects.filter(pk=pk).update(created_at=now)
    else:
        item = None
    return item.name if item else None


@transaction.atomic
def run(today=None):
    # Hoort in dezelfde transactie als de auditgebeurtenis: de view roept dit
    # binnen transaction.atomic aan.
    """Ruimt op en geeft terug wat er weg is (zelfde vorm als ``plan``)."""
    editions, sets = _querysets(today)
    done = Plan(editions=editions)
    done.acts = sets["acts"].update(contact_name="", contact_phone="", description="")
    done.meetings = sets["meetings"].update(transcript="", open_points="", summary="")
    for name in ("act_files", "task_files", "comments", "tickets", "contacts", "relations"):
        # Tel de rijen zelf: delete() telt ook wat er vanzelf mee weggaat.
        found = sets[name]
        setattr(done, name, found.count())
        found.delete()
    return done
