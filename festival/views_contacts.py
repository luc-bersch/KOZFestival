"""Contacten: leveranciers, sponsors, instanties en wie je verder van buiten
nodig hebt, met wat ze leveren en hoe je ze bereikt.

De lijst hoort niet bij één editie en gaat dus elk jaar mee. Er staan gegevens
van personen in: alleen de organisatie ziet en bewerkt ze. Wie tijdens het
festival snel te bellen moet zijn, krijgt het vinkje "nodig op de festivaldag"
en staat onder Op de dag.
"""

from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from uren.audit import record_event

from . import contact_import as contact_import_rows
from . import limits
from .access import org_required
from .forms import ContactForm
from .models import Contact, Edition, dialable
from .shortcuts import NEW_IDS, back, search_term

KINDS = dict(Contact.Kind.choices)
KIND_ORDER = {key: index for index, key in enumerate(Contact.Kind.values)}


def search(items, query):
    """Zoekt in alles wat je van een contact kunt onthouden hebben."""
    return items.filter(
        Q(name__icontains=query)
        | Q(role__icontains=query)
        | Q(label__icontains=query)
        | Q(person__icontains=query)
        | Q(phone__icontains=query)
        | Q(email__icontains=query)
        | Q(note__icontains=query)
    )


class SponsorRow:
    """Een sponsor uit Sponsoring (Relaties), getoond als contact. Zo houd je
    een sponsor op één plek bij: aanpassen gaat naar de relatie."""

    kind = Contact.Kind.SPONSOR
    on_day = False
    owner = None
    role = "Sponsor"

    def __init__(self, relation):
        self.relation_id = relation.pk
        self.name = relation.name
        self.person = relation.contact_person
        self.phone = relation.phone
        self.email = relation.email
        self.website = relation.website
        self.note = ""
        self.phone_link = dialable(relation.phone)


def sponsors(query=""):
    """De sponsoren van de huidige editie, behalve wie al als contact (soort
    Sponsor) in de lijst staat."""
    # Hier pas geladen: sponsoring bouwt op festival, niet andersom.
    from sponsoring.models import Deal, Relation
    from sponsoring.services import name_key

    edition = Edition.current()
    if edition is None:
        return []
    items = Relation.objects.filter(
        deals__edition=edition
    ).exclude(deals__status=Deal.Status.LOST).distinct()
    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(contact_person__icontains=query)
            | Q(phone__icontains=query)
            | Q(email__icontains=query)
        )
    known = {
        name_key(name)
        for name in Contact.objects.filter(kind=Contact.Kind.SPONSOR).values_list("name", flat=True)
    }
    return [SponsorRow(item) for item in items if name_key(item.name) not in known]


QUICK_FIELDS = ("name", "kind", "person", "phone", "email")


@org_required
def contacts(request):
    form = ContactForm(request.POST or None, auto_id=NEW_IDS)
    if request.method == "POST":
        if form.is_valid() and limits.room_left(
            request, Contact.objects.count(), limits.MAX_CONTACTS, "contacten"
        ):
            contact = form.save(commit=False)
            contact.created_by = request.user
            contact.save()
            # Alleen het nummer van het contact: het auditlog is niet te wissen.
            record_event("festival.contact_created", target=contact)
            messages.success(request, f"Toegevoegd: {contact.name}")
            return back(request, "festival_contacts")

    query = search_term(request)
    kind = request.GET.get("soort", "")
    if kind not in KINDS and kind != "dag":
        kind = ""
    everything = Contact.objects.select_related("owner")
    items = everything
    if kind == "dag":
        items = items.filter(on_day=True)
    elif kind:
        items = items.filter(kind=kind)
    if query:
        items = search(items, query)

    groups = {}
    for item in items:
        groups.setdefault(item.kind, []).append(item)
    used = set(everything.values_list("kind", flat=True))
    all_sponsors = sponsors()
    if all_sponsors:
        used.add(Contact.Kind.SPONSOR)
    if kind in ("", Contact.Kind.SPONSOR):
        extra = sponsors(query) if query else all_sponsors
        if extra:
            rows = groups.setdefault(Contact.Kind.SPONSOR, [])
            rows.extend(extra)
            rows.sort(key=lambda row: row.name.casefold())
    return render(
        request,
        "festival/contacts.html",
        {
            "form": form,
            # Voor een nieuw contact is een naam en een nummer genoeg; de rest
            # staat achter Meer velden (open als daar een fout in zit).
            "main_fields": [form[name] for name in QUICK_FIELDS],
            "more_fields": [field for field in form if field.name not in QUICK_FIELDS],
            "more_open": any(field.errors for field in form if field.name not in QUICK_FIELDS),
            "query": query,
            "kind": kind,
            "groups": [
                {"heading": KINDS[key], "items": groups[key]}
                for key in sorted(groups, key=KIND_ORDER.get)
            ],
            "kinds": [(key, label) for key, label in KINDS.items() if key in used],
            "has_on_day": everything.filter(on_day=True).exists(),
            "total": everything.count() + len(all_sponsors),
        },
    )


@org_required
def contact_edit(request, contact_id):
    contact = get_object_or_404(Contact, pk=contact_id)
    form = ContactForm(request.POST or None, instance=contact)
    if request.method == "POST":
        if form.is_valid():
            contact = form.save(commit=False)
            contact.updated_by = request.user
            contact.updated_at = timezone.now()
            if form.changed_data:
                record_event(
                    "festival.contact_updated",
                    target=contact,
                    details={"fields": sorted(form.changed_data)},
                )
            contact.save()
            messages.success(request, "Het contact is bijgewerkt.")
            return redirect("festival_contacts")
    talks = contact.meetings.defer("transcript").order_by("-held_on", "-pk")[:30]
    return render(
        request, "festival/contact_edit.html", {"form": form, "contact": contact, "talks": talks}
    )


@require_POST
@org_required
def contact_delete(request, contact_id):
    contact = get_object_or_404(Contact, pk=contact_id)
    name = contact.name
    # Geen naam, nummer of adres: het auditlog is niet te wissen, en bij een
    # eenmanszaak is de naam een persoonsnaam. Wel de soort, om te kunnen tellen.
    record_event("festival.contact_deleted", target=contact, details={"kind": contact.kind})
    contact.delete()
    messages.success(request, f"Verwijderd: {name}")
    return back(request, "festival_contacts")


@org_required
def contact_import(request):
    """Contacten inlezen uit Excel of CSV: uploaden, per regel zien wat er
    gebeurt, en pas na bevestigen opslaan."""
    parsed, problem = None, ""
    if request.method == "POST":
        if request.POST.get("action") == "import":
            rows = contact_import_rows.load_payload(request.POST.get("payload", ""), request.user)
            if rows is None:
                messages.error(request, "Deze controle is verlopen. Lees het bestand opnieuw in.")
                return redirect("festival_contact_import")
            room = limits.MAX_CONTACTS - Contact.objects.count()
            added = contact_import_rows.save(rows, actor=request.user, room=max(room, 0))
            if added:
                messages.success(
                    request, f"{added} contact{'en' if added != 1 else ''} toegevoegd."
                )
            else:
                messages.error(request, "Er is niets toegevoegd: de lijst is vol of alles stond er al.")
            return redirect("festival_contacts")
        # De uploadlimiet telt de toegangscontrole al (festival/access.py).
        upload = request.FILES.get("file")
        if upload is None:
            problem = "Kies een Excel- of CSV-bestand."
        elif upload.size > contact_import_rows.MAX_BYTES:
            problem = "Het bestand is groter dan 500 kB. Splits het in delen."
        else:
            try:
                parsed = contact_import_rows.read(upload.read(), upload.name)
            except contact_import_rows.ImportProblem as error:
                problem = str(error)
    return render(
        request,
        "festival/contact_import.html",
        {
            "parsed": parsed,
            "problem": problem,
            "payload": parsed.payload_for(request.user) if parsed else "",
        },
    )


@org_required
def contact_example(request):
    response = HttpResponse(
        contact_import_rows.EXAMPLE_CSV.encode("utf-8-sig"),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = 'attachment; filename="contacten-voorbeeld.csv"'
    return response
