"""Contacten: leveranciers, sponsors, instanties en wie je verder van buiten
nodig hebt, met wat ze leveren en hoe je ze bereikt.

De lijst hoort niet bij één editie en gaat dus elk jaar mee. Er staan gegevens
van personen in: alleen de organisatie ziet en bewerkt ze. Wie tijdens het
festival snel te bellen moet zijn, krijgt het vinkje "nodig op de festivaldag"
en staat onder Op de dag.
"""

from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from uren.audit import record_event

from . import limits
from .access import org_required
from .forms import ContactForm
from .models import Contact
from .shortcuts import NEW_IDS, back

KINDS = dict(Contact.Kind.choices)
KIND_ORDER = {key: index for index, key in enumerate(Contact.Kind.values)}


def search(items, query):
    """Zoekt in alles wat je van een contact kunt onthouden hebben."""
    return items.filter(
        Q(name__icontains=query)
        | Q(role__icontains=query)
        | Q(person__icontains=query)
        | Q(phone__icontains=query)
        | Q(email__icontains=query)
        | Q(note__icontains=query)
    )


@org_required
def contacts(request):
    form = ContactForm(request.POST or None, auto_id=NEW_IDS)
    if request.method == "POST":
        blocked = limits.limited(request, limits.WRITE)
        if blocked:
            return blocked
        if form.is_valid() and limits.room_left(
            request, Contact.objects.count(), limits.MAX_CONTACTS, "contacten"
        ):
            contact = form.save(commit=False)
            contact.created_by = request.user
            contact.save()
            messages.success(request, f"Toegevoegd: {contact.name}")
            return back(request, "festival_contacts")

    query = request.GET.get("q", "").strip()[:100]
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
    return render(
        request,
        "festival/contacts.html",
        {
            "form": form,
            "query": query,
            "kind": kind,
            "groups": [
                {"heading": KINDS[key], "items": groups[key]}
                for key in sorted(groups, key=KIND_ORDER.get)
            ],
            "kinds": [(key, label) for key, label in KINDS.items() if key in used],
            "has_on_day": everything.filter(on_day=True).exists(),
            "total": everything.count(),
        },
    )


@org_required
def contact_edit(request, contact_id):
    contact = get_object_or_404(Contact, pk=contact_id)
    form = ContactForm(request.POST or None, instance=contact)
    if request.method == "POST":
        blocked = limits.limited(request, limits.WRITE)
        if blocked:
            return blocked
        if form.is_valid():
            contact = form.save(commit=False)
            contact.updated_by = request.user
            contact.updated_at = timezone.now()
            contact.save()
            messages.success(request, "Het contact is bijgewerkt.")
            return redirect("festival_contacts")
    return render(
        request, "festival/contact_edit.html", {"form": form, "contact": contact}
    )


@require_POST
@org_required
def contact_delete(request, contact_id):
    contact = get_object_or_404(Contact, pk=contact_id)
    name = contact.name
    # Alleen de naam: het auditlog is niet te wissen, dus telefoonnummers en
    # e-mailadressen horen er niet in.
    record_event("festival.contact_deleted", target=contact, details={"name": name})
    contact.delete()
    messages.success(request, f"Verwijderd: {name}")
    return back(request, "festival_contacts")
