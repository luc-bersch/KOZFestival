"""Contacten: leveranciers en andere contacten van buiten."""

import pytest
from django.test import override_settings
from django.urls import reverse

from festival import limits
from festival.conftest import give, make_user
from festival.models import Contact, Edition
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

LIST = "festival_contacts"


def page(client, query=""):
    return client.get(reverse(LIST) + query).content.decode()


def contact(name, **extra):
    return Contact.objects.create(name=name, **extra)


def test_adding_a_contact(client, organiser):
    response = client.post(
        reverse(LIST),
        {
            "name": "  Tentenbouw De Peel ",
            "kind": "leverancier",
            "role": "Tent en vloer",
            "person": "Jan Jansen",
            "phone": "06  12 34 56 78",
            "email": "jan@example.org",
            "website": "https://example.org",
            "on_day": "on",
            "owner": organiser.pk,
            "note": "Bouwt donderdag op",
        },
    )
    assert response.status_code == 302
    item = Contact.objects.get()
    assert item.name == "Tentenbouw De Peel" and item.phone == "06 12 34 56 78"
    assert item.created_by == organiser and item.owner == organiser and item.on_day

    html = page(client)
    assert "Tentenbouw De Peel" in html and "Tent en vloer · Jan Jansen" in html
    assert 'href="tel:0612345678"' in html and 'href="mailto:jan@example.org"' in html
    assert 'rel="noopener noreferrer"' in html and "Aanspreekpunt: Orga" in html


def test_only_a_name_is_needed(client, organiser):
    client.post(reverse(LIST), {"name": "Gemeente Deurne", "kind": "overheid"})
    html = page(client)
    assert "Gemeente Deurne" in html and "Gemeente en hulpdiensten" in html
    assert "tel:" not in html and "mailto:" not in html


def test_bad_phone_or_website_is_refused(client, organiser):
    for field, value in (
        ("phone", "bel maar <b>"),
        ("phone", "javascript:alert(1)"),
        ("website", "javascript:alert(1)"),
        ("website", "ftp://example.org/x"),
        ("email", "geen-adres"),
    ):
        response = client.post(reverse(LIST), {"name": "Fout", "kind": "overig", field: value})
        assert response.status_code == 200, (field, value)
    assert not Contact.objects.exists()


def test_grouped_by_kind_in_a_fixed_order(client, organiser):
    contact("Zeta Sponsor", kind="sponsor")
    contact("Brouwerij", kind="leverancier")
    contact("Aggregaten BV", kind="leverancier")
    html = page(client)
    order = [html.index(text) for text in ("Aggregaten BV", "Brouwerij", "Zeta Sponsor")]
    assert order == sorted(order)
    assert html.index('list-group">Leverancier') < html.index('list-group">Sponsor')
    # Alleen soorten die voorkomen krijgen een filter.
    chips = html.split('class="chips"', 1)[1].split("</div>", 1)[0]
    assert "soort=sponsor" in chips and "soort=pers" not in chips and "soort=dag" not in chips


def test_filter_on_kind_and_on_the_day(client, organiser):
    contact("Brouwerij", kind="leverancier")
    contact("EHBO-post", kind="overheid", on_day=True, phone="0493 123 456")
    contact("Sponsor X", kind="sponsor")

    html = page(client, "?soort=dag")
    assert "EHBO-post" in html and "Brouwerij" not in html and 'href="tel:0493123456"' in html
    html = page(client, "?soort=leverancier")
    assert "Brouwerij" in html and "EHBO-post" not in html and "Sponsor X" not in html
    # Een verzonnen soort toont gewoon alles.
    assert "Sponsor X" in page(client, "?soort=nep")


def test_search_looks_in_every_field(client, organiser):
    contact("Brouwerij", role="Bier en fris", person="Karin", phone="06 11", email="k@example.org", note="Levert woensdag")
    contact("Slager", note="Barbecue")
    for term in ("brouw", "fris", "karin", "06 11", "k@example", "woensdag"):
        html = page(client, f"?q={term}")
        assert "Brouwerij" in html and "Slager" not in html, term
    assert "Geen contact gevonden" in page(client, "?q=bestaatniet")
    assert "Slager" in page(client, "?soort=leverancier&q=barbe")


def test_editing_and_deleting(client, organiser):
    item = contact("Brouwerij", phone="06 11 11 11 11", email="k@example.org")
    url = reverse("festival_contact_edit", args=[item.pk])
    assert "Brouwerij" in client.get(url).content.decode()
    client.post(url, {"name": "Brouwerij Bavaria", "kind": "sponsor", "phone": "+31 6 22 22 22 22"})
    item.refresh_from_db()
    assert (item.name, item.kind, item.email) == ("Brouwerij Bavaria", "sponsor", "")
    assert item.updated_by == organiser and item.updated_at and item.phone_link == "+31622222222"

    delete = reverse("festival_contact_delete", args=[item.pk])
    assert client.get(delete).status_code == 405 and Contact.objects.exists()
    client.post(delete)
    assert not Contact.objects.exists()
    # In het auditlog staat geen naam, nummer of adres.
    assert AuditEvent.objects.get(action="festival.contact_updated").details == {
        "fields": ["email", "kind", "name", "phone"]
    }
    assert AuditEvent.objects.get(action="festival.contact_deleted").details == {
        "kind": "sponsor"
    }


def test_only_the_organisation_sees_contacts(client):
    item = contact("Brouwerij", phone="06 11 11 11 11")
    for module in ("opbouw", "bands"):
        user = make_user(f"alleen-{module}")
        give(user, module)
        client.force_login(user)
        assert client.get(reverse(LIST)).status_code == 403
        assert client.get(reverse("festival_contact_edit", args=[item.pk])).status_code == 403
        assert client.post(reverse("festival_contact_delete", args=[item.pk])).status_code == 403
        assert client.post(reverse(LIST), {"name": "Nep", "kind": "overig"}).status_code == 403
        assert "Contacten" not in client.get(reverse("start")).content.decode()
    assert Contact.objects.count() == 1


def test_contacts_survive_a_new_edition(client, organiser):
    contact("Brouwerij")
    Edition.objects.update(is_current=False)
    Edition.objects.create(name="KOZ 2028", is_current=True)
    assert "Brouwerij" in page(client)
    # Ook zonder editie blijft de lijst bereikbaar.
    Edition.objects.all().delete()
    assert "Brouwerij" in page(client)


def test_text_is_escaped(client, organiser):
    evil = '<script>alert("x")</script>'
    contact(evil, role=evil, person=evil, phone=evil, note=evil, website='https://example.org/"><script>alert(1)</script>')
    for query in ("", "?q=" + evil):
        html = page(client, query)
        assert "<script>alert" not in html and "&lt;script&gt;" in html
    assert 'href="tel:"' not in html


def test_contacts_are_capped(client, organiser, monkeypatch):
    monkeypatch.setattr(limits, "MAX_CONTACTS", 2)
    for i in range(4):
        client.post(reverse(LIST), {"name": f"Contact {i}", "kind": "overig"})
    assert Contact.objects.count() == 2


def test_adding_is_rate_limited_per_account(client, organiser):
    with override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_FESTIVAL_WRITE=2):
        statuses = [
            client.post(reverse(LIST), {"name": f"Contact {i}", "kind": "overig"}).status_code
            for i in range(4)
        ]
    assert statuses == [302, 302, 429, 429]


def test_next_never_leaves_the_site(client, organiser):
    response = client.post(
        reverse(LIST), {"name": "Brouwerij", "kind": "overig", "next": "https://example.org/"}
    )
    assert response["Location"] == reverse(LIST)


def test_tab_and_start_screen(client, organiser):
    html = page(client)
    tabs = html.split('<nav class="tabs"', 1)[1].split("</nav>", 1)[0]
    assert f'href="{reverse(LIST)}" aria-current="page"' in tabs
    assert "Nog geen contacten" in html
    assert f'href="{reverse(LIST)}"' in client.get(reverse("start")).content.decode()
