"""Contacten bijhouden met een eigen sleutel (festival/contact_api.py).

Dit adres vraagt geen login. Faalt hier een test, dan staat er een deur open:
los de oorzaak op en pas niet de test aan.
"""

import json

import pytest
from django.urls import reverse

from festival import limits
from festival.models import Contact
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

KEY = "k" * 40


@pytest.fixture
def key(settings):
    settings.CONTACTEN_API_KEY = KEY
    return KEY


def push(client, data, key=KEY, **extra):
    headers = {"HTTP_AUTHORIZATION": f"Bearer {key}"} if key is not None else {}
    body = data if isinstance(data, (str, bytes)) else json.dumps(data)
    return client.post(reverse("contact_push"), data=body, content_type="application/json", **headers, **extra)


def test_without_a_long_key_the_address_does_not_exist(client, settings):
    for value in ("", "te-kort"):
        settings.CONTACTEN_API_KEY = value
        assert push(client, {"name": "Tentenbouw De Peel"}, key=value).status_code == 404
    assert not Contact.objects.exists()


def test_a_wrong_or_missing_key_gets_nothing_done(client, key):
    for wrong in (None, "", "k" * 39, "x" * 40):
        assert push(client, {"name": "Tentenbouw De Peel"}, key=wrong).status_code == 403
    assert client.post(reverse("contact_push"), data="{}", content_type="application/json", HTTP_AUTHORIZATION=KEY).status_code == 403
    assert not Contact.objects.exists()


def test_it_only_takes_a_post_and_never_shows_contacts(client, key):
    Contact.objects.create(name="Tentenbouw De Peel", phone="0493 123456", person="Piet")
    assert client.get(reverse("contact_push"), HTTP_AUTHORIZATION=f"Bearer {KEY}").status_code == 405
    response = push(client, {"name": "Tentenbouw De Peel B.V.", "phone": "06 12345678"})
    assert response.json() == {"ok": True, "status": "ongewijzigd"}
    assert "Piet" not in response.content.decode() and "0493" not in response.content.decode()


def test_a_new_supplier_becomes_a_contact(client, key):
    response = push(
        client,
        {"name": " Tentenbouw De Peel ", "role": "Tent en vloer", "label": "Terrein", "email": "info@tentenbouw.example", "website": "tentenbouw.example", "note": "Uit offerte 2027-014."},
    )
    assert response.json() == {"ok": True, "status": "toegevoegd"}
    contact = Contact.objects.get()
    assert (contact.name, contact.kind, contact.label, contact.role) == ("Tentenbouw De Peel", "leverancier", "Terrein", "Tent en vloer")
    assert contact.website == "https://tentenbouw.example" and contact.created_by is None
    event = AuditEvent.objects.get(action="festival.contact_created")
    assert event.details == {"via": "koppeling"} and "Tentenbouw" not in json.dumps(event.details)


def test_an_existing_contact_is_completed_and_never_overwritten(client, key):
    contact = Contact.objects.create(name="Tentenbouw De Peel B.V.", phone="0493 123456", kind="overig", note="Vaste partner.")
    response = push(client, {"name": "tentenbouw de peel", "phone": "06 99999999", "person": "Piet", "email": "info@tentenbouw.example", "kind": "leverancier", "label": "Terrein"})
    assert response.json() == {"ok": True, "status": "aangevuld"}
    contact.refresh_from_db()
    # Het label wordt ingevuld; wie je belt of mailt verandert niet vanzelf,
    # dat staat als voorstel in de notitie.
    assert (contact.phone, contact.person, contact.email, contact.kind, contact.label) == ("0493 123456", "", "", "overig", "Terrein")
    assert contact.note.startswith("Vaste partner.\nUit een verwerkt document (")
    assert "contactpersoon Piet; e-mail info@tentenbouw.example" in contact.note and "06 99999999" not in contact.note
    assert Contact.objects.count() == 1
    # Dezelfde gegevens nog een keer: er verandert niets.
    assert push(client, {"name": "Tentenbouw De Peel", "person": "Piet", "label": "Anders"}).json()["status"] == "ongewijzigd"
    event = AuditEvent.objects.get(action="festival.contact_updated")
    assert event.details == {"fields": ["label", "note"], "via": "koppeling"}


def test_the_same_email_under_another_name_changes_nothing(client, key):
    Contact.objects.create(name="Administratiekantoor Deurne", email="info@kantoor.example")
    response = push(client, {"name": "Heel Ander Bedrijf", "email": "INFO@kantoor.example", "website": "https://fout.example"})
    assert response.json() == {"ok": True, "status": "mogelijk dubbel"}
    contact = Contact.objects.get()
    assert (contact.name, contact.website, contact.note) == ("Administratiekantoor Deurne", "", "")


def test_a_sponsor_stays_with_sponsoring(client, key):
    from sponsoring.models import Relation

    Relation.objects.create(name="Bakkerij Jansen B.V.")
    assert push(client, {"name": "Bakkerij Jansen"}).json() == {"ok": True, "status": "staat bij sponsoring"}
    assert not Contact.objects.exists()


def test_new_contacts_are_capped_per_day_and_recognisable(client, key, settings):
    settings.RATE_LIMIT_ENABLED = True
    settings.RATE_LIMIT_CONTACT_API_NEW = 1
    assert push(client, {"name": "Een"}).json()["status"] == "toegevoegd"
    assert "Toegevoegd bij het verwerken van een document" in Contact.objects.get().note
    assert push(client, {"name": "Twee"}).status_code == 429
    assert push(client, {"name": "Een", "label": "Drank"}).json()["status"] == "aangevuld"
    assert Contact.objects.count() == 1


def test_it_does_not_wait_for_the_central_lock_before_the_key_check():
    from uren.locking import UNLOCKED_VIEWS

    assert "contact_push" in UNLOCKED_VIEWS


def test_rubbish_is_refused(client, key, monkeypatch):
    assert push(client, "geen json").status_code == 400
    assert push(client, ["lijst"]).status_code == 400
    assert push(client, {"name": ""}).json()["fields"] == ["name"]
    assert push(client, {"name": "X", "phone": {"a": 1}}).status_code == 400
    assert push(client, {"name": "X", "kind": "beheerder"}).json()["fields"] == ["kind"]
    assert push(client, {"name": "X", "website": "javascript:alert(1)"}).json()["fields"] == ["website"]
    assert push(client, {"name": "X", "label": "l" * 41}).json()["fields"] == ["label"]
    assert push(client, {"name": "X", "note": "n" * 30_000}).status_code == 413
    assert push(client, "[" * 5000).status_code == 400
    assert push(client, b"\xff\xfe").status_code == 400
    # Wat het formulier niet kent, doet niets: geen vinkje "op de dag", geen aanspreekpunt.
    assert push(client, {"name": "Echt Bedrijf", "on_day": "on", "owner": "1", "id": 5}).json()["status"] == "toegevoegd"
    contact = Contact.objects.get()
    assert contact.on_day is False and contact.owner is None
    monkeypatch.setattr(limits, "MAX_CONTACTS", 1)
    assert push(client, {"name": "Nog een"}).status_code == 409


def test_it_is_rate_limited_even_with_the_right_key(client, key, settings):
    settings.RATE_LIMIT_ENABLED = True
    settings.RATE_LIMIT_CONTACT_API = 2
    assert push(client, {"name": "Een"}).status_code == 200
    assert push(client, {"name": "Twee"}, key="x" * 40).status_code == 403
    response = push(client, {"name": "Drie"})
    assert response.status_code == 429 and "Retry-After" in response
    assert Contact.objects.count() == 1


def test_the_label_shows_in_the_list_and_is_searchable(client, organiser):
    Contact.objects.create(name="Drankenhandel Jansen", label="Drank")
    Contact.objects.create(name="Geluid en Licht")
    html = client.get(reverse("festival_contacts")).content.decode()
    assert '<span class="tag neutral contact-label">Drank</span>' in html
    assert "contact-label" in html
    found = client.get(reverse("festival_contacts") + "?q=drank").content.decode()
    assert "Drankenhandel Jansen" in found
    response = client.post(reverse("festival_contacts"), {"name": "Nieuw", "kind": "leverancier", "label": "  Vergunning  "})
    assert response.status_code == 302 and Contact.objects.get(name="Nieuw").label == "Vergunning"
