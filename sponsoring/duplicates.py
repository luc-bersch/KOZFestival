"""Dubbele sponsoren vinden en samenvoegen.

Twee relaties zijn **dezelfde** als hun naam gelijk is zonder hoofdletters,
leestekens en rechtsvorm (``services.name_key``: "Bakkerij Jansen B.V." is
"Bakkerij Jansen"). Ze **lijken op elkaar** bij dezelfde woorden in een
andere volgorde, een tikfout, of als de ene naam de andere bevat ("Rabobank"
en "Rabobank Peel Noord"). Dat laatste beslist een mens: de app voegt nooit
zelf iets samen.

Samenvoegen houdt één relatie over. De deals van de andere verhuizen mee; heeft
de blijvende relatie in dezelfde editie al een deal, dan gaan de regels van de
twee deals samen in één deal. Een deal met een factuur in WeFact verandert
daarbij nooit van bedrag: lukt het samenvoegen alleen door een gefactureerde
deal te veranderen, dan stopt het met een uitleg.
"""

from difflib import SequenceMatcher
from functools import lru_cache

from django.core.cache import cache

from uren.audit import record_event
from uren.locking import domain_transaction

from . import services
from .models import Deal, DealLine, FreeTicket, Relation, RelationLogo

# Hoe ver een deal is; bij samenvoegen geldt de verste stand.
STATUS_RANK = {
    Deal.Status.LOST: 0,
    Deal.Status.PROPOSED: 1,
    Deal.Status.AGREED: 2,
    Deal.Status.CONCEPT: 3,
    Deal.Status.INVOICED: 4,
    Deal.Status.PAID: 5,
}
# Onder deze lengte is "lijkt op" te grof (twee namen van vier letters lijken
# al snel op elkaar).
MIN_LOOK_ALIKE = 5
SIMILAR_RATIO = 0.88
# Woorden die in veel namen staan en dus niets zeggen over welk bedrijf het is.
COMMON_WORDS = {"van", "der", "den", "het", "the", "and", "voor", "bij"}
# Hoeveel groepen het overzicht hoogstens toont.
MAX_GROUPS = 100
# Velden van een relatie die de blijvende overneemt als hij ze zelf niet heeft.
FILL_FIELDS = (
    "contact_person",
    "email",
    "phone",
    "address",
    "zipcode",
    "city",
    "coc_number",
    "vat_number",
    "website",
)


class MergeProblem(Exception):
    """Samenvoegen kan niet; de tekst zegt waarom, voor de gebruiker."""


@lru_cache(maxsize=4096)
def key(name):
    return services.name_key(name)


@lru_cache(maxsize=4096)
def _starts(item_key):
    return frozenset(_buckets([item_key]))


def look_alike(a, b):
    """Lijken twee sleutels (``key``) op elkaar? Gelijk telt ook."""
    if not a or not b:
        return False
    if a == b:
        return True
    words_a, words_b = a.split(), b.split()
    if sorted(words_a) == sorted(words_b):
        return True
    shorter = min(a, b, key=len)
    if len(shorter) < MIN_LOOK_ALIKE:
        return False
    if set(words_a) <= set(words_b) or set(words_b) <= set(words_a):
        return True
    return SequenceMatcher(None, a, b).ratio() >= SIMILAR_RATIO


def _buckets(keys):
    """Alleen namen die een woordbegin delen, worden vergeleken: alles met
    alles is bij duizend relaties uit WeFact te traag."""
    buckets = {}
    for item_key in keys:
        words = [word for word in set(item_key.split()) if len(word) >= 3 and word not in COMMON_WORDS]
        for word in words or item_key.split()[:1]:
            buckets.setdefault(word[:3], set()).add(item_key)
    return buckets


def find_look_alikes(name, candidates):
    """De relaties uit ``candidates`` die op ``name`` lijken, maar niet
    dezelfde naam hebben (die vindt ``services.find_relation``)."""
    wanted = key(name)
    starts = _starts(wanted)
    found = []
    for relation in candidates:
        other = key(relation.name)
        if other == wanted or not starts & _starts(other):
            continue
        if look_alike(wanted, other):
            found.append(relation)
    return found


def relation_groups(edition=None):
    """Groepen van relaties die dezelfde zijn of op elkaar lijken.

    Elke groep is een lijst relaties (de voorgestelde blijver eerst) met per
    groep of de namen precies gelijk zijn. Twee relaties die allebei in WeFact
    staan met een ander debiteurnummer horen er ook bij: die moeten eerst in
    WeFact samen, dat zegt het overzicht erbij."""
    relations = list(Relation.objects.order_by("pk"))
    by_key = {}
    for relation in relations:
        by_key.setdefault(key(relation.name), []).append(relation)
    parent = {item_key: item_key for item_key in by_key}

    def root(item_key):
        while parent[item_key] != item_key:
            parent[item_key] = parent[parent[item_key]]
            item_key = parent[item_key]
        return item_key

    for bucket in _buckets(by_key).values():
        ordered = sorted(bucket)
        for index, first in enumerate(ordered):
            for second in ordered[index + 1 :]:
                if root(first) != root(second) and look_alike(first, second):
                    parent[root(second)] = root(first)
    grouped = {}
    for item_key, members in by_key.items():
        grouped.setdefault(root(item_key), []).extend(members)
    groups = []
    for members in grouped.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda relation: (not relation.debtor_code, relation.pk))
        groups.append(
            {
                "relations": members,
                "same": len({key(relation.name) for relation in members}) == 1,
                "debtors": len({relation.debtor_code for relation in members if relation.debtor_code}),
            }
        )
    groups.sort(key=lambda group: group["relations"][0].name.lower())
    return groups


COUNT_KEY = "sponsoring:dubbele-relaties"


def group_count():
    """Het aantal groepen voor de melding op Relaties, een paar minuten
    bewaard: het hele overzicht bij elk bezoek is bij duizend relaties
    onnodig werk."""
    count = cache.get(COUNT_KEY)
    if count is None:
        count = len(relation_groups())
        cache.set(COUNT_KEY, count, 300)
    return count


def forget_count():
    cache.delete(COUNT_KEY)


def _combine(first, second, limit=None):
    """Twee notities onder elkaar, zonder een tekst dubbel op te nemen."""
    first, second = (first or "").strip(), (second or "").strip()
    if not second or second in first:
        combined = first
    elif not first or first in second:
        combined = second
    else:
        combined = f"{first}\n{second}"
    return combined[:limit] if limit else combined


def _identity(line):
    return (line.kind, line.package_id, line.description.strip().lower(), line.quantity, line.unit_price)


def _merge_deals(keep, drop):
    """De regels van ``drop`` naar ``keep``; daarna is ``drop`` weg. Een deal
    met een factuur verandert niet van bedrag."""
    keep_lines, drop_lines = keep.lines.exists(), drop.lines.exists()
    if keep.lines_locked and drop.lines_locked:
        raise MergeProblem(
            f"Beide hebben een deal in {keep.edition} met een factuur. Die voeg je niet samen; "
            "koppel eerst een van de facturen los."
        )
    if drop.lines_locked and keep_lines:
        raise MergeProblem(
            f"Beide hebben een deal in {keep.edition} en die van {drop.relation} is al "
            "gefactureerd. Haal eerst de pakketten weg bij de andere deal."
        )
    if keep.lines_locked and drop_lines:
        raise MergeProblem(
            f"Beide hebben een deal in {keep.edition} en die van {keep.relation} is al "
            "gefactureerd. Haal eerst de pakketten weg bij de andere deal."
        )
    if drop.lines_locked:
        # De gefactureerde deal blijft; de lege andere gaat weg.
        keep, drop = drop, keep
        keep.relation = drop.relation
    counts_keep, counts_drop = services.ticket_counts(keep), services.ticket_counts(drop)
    if keep.free_tickets_override is not None or drop.free_tickets_override is not None:
        keep.free_tickets_override = counts_keep["tickets_base"] + counts_drop["tickets_base"]
    if not keep.lines_locked:
        # Hetzelfde pakket voor hetzelfde bedrag in beide deals is één keer
        # verkocht, niet twee keer.
        have = {_identity(line) for line in keep.lines.all()}
        for line in drop.lines.all():
            identity = _identity(line)
            if line.kind != DealLine.Kind.TICKETS and identity in have:
                have.discard(identity)
                continue
            line.deal = keep
            line.save(update_fields=["deal"])
    if STATUS_RANK.get(drop.status, 0) > STATUS_RANK.get(keep.status, 0) and not keep.has_invoice:
        keep.status = drop.status
    if drop.agreed_on and (keep.agreed_on is None or drop.agreed_on < keep.agreed_on):
        keep.agreed_on = drop.agreed_on
    keep.logo_received = keep.logo_received or drop.logo_received
    keep.app_logo = keep.app_logo or drop.app_logo
    keep.note = _combine(keep.note, drop.note, 5000)
    # Wat er bij de vrijkaarten van de verdwijnende deal stond (uitgegeven,
    # de verdeling over de soorten, de notitie) gaat mee.
    old_row = FreeTicket.objects.filter(deal=drop).first()
    old_note = old_row.note if old_row else ""
    old_handed = bool(old_row and old_row.handed_out)
    old_types = dict(old_row.types.values_list("ticket_type", "count")) if old_row else {}
    drop.delete()
    keep.save()
    row = services.sync_free_tickets(keep)
    if row is not None:
        changed = []
        if old_note:
            row.note = _combine(row.note, old_note, 300)
            changed.append("note")
        if old_handed and not row.handed_out:
            row.handed_out = True
            changed.append("handed_out")
        if changed:
            row.save(update_fields=changed)
        if old_types:
            counts = dict(row.types.values_list("ticket_type", "count"))
            for type_id, count in old_types.items():
                counts[type_id] = counts.get(type_id, 0) + count
            if sum(counts.values()) <= row.count:
                services.set_type_counts(row, counts)
    return keep


def merge_relations(keep, drops, *, actor=None):
    """Voegt ``drops`` samen in ``keep``. Alles of niets."""
    drops = [relation for relation in drops if relation.pk != keep.pk]
    if not drops:
        raise MergeProblem("Kies minstens één andere relatie om samen te voegen.")
    codes = {relation.debtor_code for relation in [keep, *drops] if relation.debtor_code}
    if len(codes) > 1:
        raise MergeProblem(
            "Meer dan één van deze relaties staat als aparte klant in WeFact. "
            "Voeg ze eerst in WeFact samen en haal de relaties opnieuw op."
        )
    if codes and not keep.debtor_code:
        raise MergeProblem("De relatie die in WeFact staat, moet blijven.")
    moved = merged = 0
    with domain_transaction():
        keep = Relation.objects.select_for_update().get(pk=keep.pk)
        for drop in drops:
            drop = Relation.objects.select_for_update().get(pk=drop.pk)
            for deal in list(drop.deals.select_for_update()):
                existing = Deal.objects.select_for_update().filter(relation=keep, edition=deal.edition).first()
                if existing is None:
                    deal.relation = keep
                    deal.save(update_fields=["relation", "updated_at"])
                    services.sync_free_tickets(deal)
                    moved += 1
                else:
                    survivor = _merge_deals(existing, deal)
                    if survivor.relation_id != keep.pk:
                        survivor.relation = keep
                        survivor.save(update_fields=["relation", "updated_at"])
                    merged += 1
            for field in FILL_FIELDS:
                if not getattr(keep, field) and getattr(drop, field):
                    setattr(keep, field, getattr(drop, field))
            keep.note = _combine(keep.note, drop.note)
            if not keep.logo_hash and drop.logo_hash and RelationLogo.objects.filter(relation=drop).exists():
                RelationLogo.objects.update_or_create(
                    relation=keep, defaults={"data": bytes(drop.logo_file.data)}
                )
                keep.logo_hash = drop.logo_hash
            drop.delete()
        keep.save()
        record_event(
            "sponsoring.relation_merged",
            actor=actor,
            target=keep,
            details={"deals": moved, "merged_deals": merged, "relations": len(drops)},
        )
    return keep
