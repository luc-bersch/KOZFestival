"""Contacten vanzelf bijhouden: een leverancier uit een verwerkte offerte of
factuur komt bij Contacten te staan.

Het verwerken gebeurt op de pc van de organisatie (de skill
koz-offerte-verwerken). Die stuurt de gegevens hierheen met een eigen sleutel
(``CONTACTEN_API_KEY``, alleen in de omgeving van Railway en op die pc). Met
die sleutel kan precies één ding: een contact toevoegen of een bestaand contact
aanvullen. Niets lezen, niets overschrijven, niets verwijderen; het antwoord
bevat geen gegevens van contacten.

Bij een bestaand contact (zelfde naam) worden alleen het label en waarvoor
aangevuld als die leeg zijn. Een contactpersoon, telefoonnummer, e-mailadres of
website die er nog niet stond, komt als regel in de notitie: zichtbaar voor de
organisatie, die het zelf overneemt. Zo kan niemand met een gelekte sleutel
ongemerkt een verkeerd adres bij een bestaande leverancier zetten. Wat via
deze weg is toegevoegd, is aan de notitie te herkennen.

Zonder sleutel van minstens 32 tekens bestaat dit adres niet (404).
"""

import hmac
import json

from django.conf import settings
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from uren import rate_limits
from uren.audit import record_event
from uren.locking import domain_transaction

from . import limits
from .forms import ContactForm
from .models import Contact

MIN_KEY_LENGTH = 32
MAX_BODY = 20_000
FIELDS = ("name", "kind", "label", "role", "person", "phone", "email", "website", "note")
# Wat bij een bestaand contact aangevuld mag worden als het daar nog leeg is.
FILLABLE = ("label", "role")
# Wat bij een bestaand contact alleen als regel in de notitie komt.
SUGGESTED = (("person", "contactpersoon"), ("phone", "telefoon"), ("email", "e-mail"), ("website", "website"))


def enabled():
    return len(settings.CONTACTEN_API_KEY) >= MIN_KEY_LENGTH


def _allowed(request):
    value = request.headers.get("Authorization", "")
    supplied = value[7:] if value.startswith("Bearer ") else ""
    return hmac.compare_digest(supplied.encode(), settings.CONTACTEN_API_KEY.encode())


def _refuse(text, status):
    return JsonResponse({"ok": False, "error": text}, status=status)


def _existing(name, email):
    """Geeft ``(contact, twijfel)``: het contact met dezelfde naam
    (rechtsvorm, hoofdletters en leestekens tellen niet mee). Staat alleen het
    e-mailadres al bij een contact met een andere naam, dan is het twijfel."""
    # Hier pas geladen: sponsoring bouwt op festival, niet andersom.
    from sponsoring.services import name_key

    key = name_key(name)
    same_email = False
    for contact in Contact.objects.only("pk", "name", "email", "note", *FILLABLE, *(f for f, _ in SUGGESTED)).order_by("pk"):
        if name_key(contact.name) == key:
            return contact, False
        if email and contact.email.casefold() == email.casefold():
            same_email = True
    return None, same_email


def _is_sponsor(name):
    """Staat dit bedrijf bij Sponsoring (Relaties)? Dan houd je het daar bij."""
    from sponsoring.services import find_relation

    return find_relation(name) is not None


def _today():
    return f"{timezone.localdate():%d-%m-%Y}"


def _answer(status):
    return JsonResponse({"ok": True, "status": status})


@csrf_exempt
@require_POST
def contact_push(request):
    if not enabled():
        raise Http404
    # Ook een goede sleutel telt mee: een lek mag de lijst niet vol kunnen zetten.
    allowed, retry_after = rate_limits.hit(rate_limits.CONTACT_API, rate_limits.ip_identity(request))
    if not allowed:
        response = _refuse("Te veel verzoeken. Probeer het later opnieuw.", 429)
        response["Retry-After"] = str(retry_after)
        return response
    if not _allowed(request):
        return _refuse("Geen toegang.", 403)
    if len(request.body) > MAX_BODY:
        return _refuse("Te veel gegevens.", 413)
    try:
        data = json.loads(request.body)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return _refuse("Stuur de gegevens als JSON.", 400)
    values = {key: data.get(key, "") for key in FIELDS}
    if any(not isinstance(value, str) for value in values.values()):
        return _refuse("Elk veld is een stukje tekst.", 400)
    values["kind"] = values["kind"] or Contact.Kind.SUPPLIER
    form = ContactForm(values)
    if not form.is_valid():
        return JsonResponse({"ok": False, "error": "Niet geldig.", "fields": sorted(form.errors)}, status=400)
    clean = form.cleaned_data
    # Vanaf hier pas het centrale slot: twee verzoeken tegelijk maken dan niet
    # twee keer hetzelfde contact.
    with domain_transaction():
        contact, doubt = _existing(clean["name"], clean["email"])
        if contact is None:
            if doubt:
                return _answer("mogelijk dubbel")
            if _is_sponsor(clean["name"]):
                return _answer("staat bij sponsoring")
            if Contact.objects.count() >= limits.MAX_CONTACTS:
                return _refuse("De lijst met contacten is vol.", 409)
            if not rate_limits.hit(rate_limits.CONTACT_API_NEW, "alle")[0]:
                return _refuse("Vandaag zijn er al veel contacten toegevoegd. Probeer het morgen opnieuw.", 429)
            contact = form.save(commit=False)
            mark = f"Toegevoegd bij het verwerken van een document ({_today()})."
            contact.note = f"{contact.note}\n{mark}".strip()[: limits.MAX_TEXT]
            contact.save()
            # Alleen het nummer: het auditlog is niet te wissen.
            record_event("festival.contact_created", target=contact, details={"via": "koppeling"})
            return _answer("toegevoegd")
        changed = [name for name in FILLABLE if clean[name] and not getattr(contact, name)]
        for name in changed:
            setattr(contact, name, clean[name])
        new = [
            f"{label} {clean[name]}"
            for name, label in SUGGESTED
            if clean[name] and not getattr(contact, name) and clean[name].casefold() not in contact.note.casefold()
        ]
        if clean["note"] and clean["note"].casefold() not in contact.note.casefold():
            new.append(clean["note"])
        if new:
            line = f"Uit een verwerkt document ({_today()}): " + "; ".join(new)
            note = f"{contact.note}\n{line}".strip()
            if len(note) <= limits.MAX_TEXT:
                contact.note = note
                changed.append("note")
        if not changed:
            return _answer("ongewijzigd")
        contact.updated_at = timezone.now()
        contact.save(update_fields=[*changed, "updated_at"])
        record_event("festival.contact_updated", target=contact, details={"fields": sorted(changed), "via": "koppeling"})
        return _answer("aangevuld")
