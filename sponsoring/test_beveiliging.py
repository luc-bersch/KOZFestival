"""Beveiliging van sponsoring en vrijkaarten.

Zelfde regel als ``festival/test_beveiliging.py``: faalt hier een test, dan
staat er een deur open. Los de oorzaak op en pas niet de test aan. In deze
schermen staan gegevens van personen (contactpersonen van sponsoren) en
bedragen, en er kan een factuur de deur uit gaan.
"""

import pytest
from django.urls import reverse

from festival.conftest import give, make_user
from sponsoring.conftest import make_deal
from sponsoring import services
from sponsoring.models import Deal, DealLine, FreeTicket, Package, Relation, TicketType
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db


def routes():
    """Alle routes van sponsoring, met ingevulde nepnummers."""
    from sponsoring import urls

    for pattern in urls.urlpatterns:
        kwargs = dict.fromkeys(pattern.pattern.converters, 999_999)
        yield pattern.name, reverse(pattern.name, kwargs=kwargs)


def test_every_route_sends_visitors_to_the_login_page(client):
    for name, url in routes():
        for method in (client.get, client.post):
            response = method(url)
            assert response.status_code in (302, 405), f"{name} is bereikbaar zonder login"
            if response.status_code == 302:
                assert response["Location"].startswith(reverse("login")), name
        assert 302 in (client.get(url).status_code, client.post(url).status_code), name


@pytest.mark.parametrize("module", [None, "opbouw", "bands"])
def test_every_route_refuses_an_account_without_the_organisation_module(client, module):
    user = make_user("buitenstaander")
    if module:
        give(user, module)
    client.force_login(user)
    for name, url in routes():
        for method in (client.get, client.post):
            assert method(url).status_code in (403, 405), f"{name} laat {module or 'een vrijwilliger'} toe"


def test_every_route_refuses_an_account_that_is_not_activated_yet(client):
    waiting = make_user("wachtend", status="pending")
    give(waiting)
    client.force_login(waiting)
    for name, url in routes():
        assert client.get(url).status_code in (403, 405), name


def test_the_routes_do_not_exist_on_the_visitor_host(client, settings, organiser):
    settings.VISITOR_HOST = "app.koz.test"
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "app.koz.test"]
    for name, url in routes():
        assert client.get(url, HTTP_HOST="app.koz.test").status_code == 404, name


def test_state_only_changes_through_post(client, organiser, edition, gold, bakery):
    deal = make_deal(edition, bakery, gold)
    line = deal.lines.get()
    row = FreeTicket.objects.create(edition=edition, name="Burgemeester", count=2)
    for name, pk in (
        ("sponsoring_deal_status", deal.pk),
        ("sponsoring_deal_delete", deal.pk),
        ("sponsoring_deal_invoice", deal.pk),
        ("sponsoring_line_add", deal.pk),
        ("sponsoring_line_delete", line.pk),
        ("sponsoring_package_delete", gold.pk),
        ("sponsoring_relation_merge", bakery.pk),
        ("sponsoring_relation_delete", bakery.pk),
        ("sponsoring_ticket_handed_out", row.pk),
        ("sponsoring_ticket_delete", row.pk),
    ):
        assert client.get(reverse(name, args=[pk])).status_code == 405, name
    for name in ("sponsoring_packages_copy", "sponsoring_relations_sync"):
        assert client.get(reverse(name)).status_code == 405, name
    assert Deal.objects.filter(pk=deal.pk, status="voorgesteld").exists()
    assert deal.lines.count() == 1
    assert Package.objects.filter(pk=gold.pk).exists()
    assert FreeTicket.objects.filter(pk=row.pk, handed_out=False).exists()


def test_text_is_escaped_everywhere(client, organiser, edition, days):
    evil = '<script>alert("x")</script>'
    package = Package.objects.create(
        edition=edition, number=1, name=evil, group=evil, price=1, benefits=evil, note=evil
    )
    relation = Relation.objects.create(name=evil, contact_person=evil, note=evil)
    deal = make_deal(edition, relation, package, status=Deal.Status.AGREED)
    Deal.objects.filter(pk=deal.pk).update(note=evil, invoice_error=evil)
    row = FreeTicket.objects.create(edition=edition, name=evil, count=1, note=evil)
    kind = TicketType.objects.create(edition=edition, name=evil, price=1)
    DealLine.objects.create(deal=deal, kind="tickets", **services.ticket_line_values(kind, 2, 100))
    services.sync_free_tickets(deal)
    pages = [
        reverse("sponsoring_home"),
        reverse("sponsoring_deals"),
        reverse("sponsoring_deal", args=[deal.pk]),
        reverse("sponsoring_line_edit", args=[deal.lines.first().pk]),
        reverse("sponsoring_line_edit", args=[deal.lines.last().pk]),
        reverse("sponsoring_packages"),
        reverse("sponsoring_package_edit", args=[package.pk]),
        reverse("sponsoring_relations"),
        reverse("sponsoring_relation_edit", args=[relation.pk]),
        reverse("sponsoring_ticket_types"),
        reverse("sponsoring_ticket_type_edit", args=[kind.pk]),
        reverse("sponsoring_tickets"),
        reverse("sponsoring_ticket_edit", args=[row.pk]),
    ]
    for url in pages:
        response = client.get(url)
        assert response.status_code == 200, url
        assert "<script>alert" not in response.content.decode(), url


def test_pages_have_no_inline_style_or_script(client, organiser, edition, gold, bakery, days):
    deal = make_deal(edition, bakery, gold, status=Deal.Status.AGREED)
    for url in (
        reverse("sponsoring_home"),
        reverse("sponsoring_deals"),
        reverse("sponsoring_deal", args=[deal.pk]),
        reverse("sponsoring_packages"),
        reverse("sponsoring_ticket_types"),
        reverse("sponsoring_relations"),
        reverse("sponsoring_settings"),
        reverse("sponsoring_import"),
        reverse("sponsoring_tickets"),
    ):
        html = client.get(url).content.decode()
        assert " style=" not in html, url
        assert "<style" not in html, url
        assert "<script>" not in html, url


def test_other_editions_are_out_of_reach(client, organiser, edition, gold, bakery):
    from festival.models import Edition

    old = Edition.objects.create(name="KOZ 2026")
    old_package = Package.objects.create(edition=old, number=1, name="Oud", price=100)
    old_deal = make_deal(old, bakery, old_package)
    old_row = FreeTicket.objects.create(edition=old, name="Vorig jaar", count=3)
    assert client.get(reverse("sponsoring_deal", args=[old_deal.pk])).status_code == 404
    assert client.post(reverse("sponsoring_deal_delete", args=[old_deal.pk])).status_code == 404
    assert client.get(reverse("sponsoring_package_edit", args=[old_package.pk])).status_code == 404
    assert client.get(reverse("sponsoring_ticket_edit", args=[old_row.pk])).status_code == 404
    # Een pakket van een andere editie kun je niet in een deal van nu zetten.
    deal = make_deal(edition, Relation.objects.create(name="Nieuw"))
    client.post(
        reverse("sponsoring_line_add", args=[deal.pk]),
        {"kind": "pakket", "pakket-package": old_package.pk, "pakket-quantity": 1},
    )
    assert deal.lines.count() == 0


def test_the_audit_log_holds_no_names_or_addresses(client, organiser, edition, gold, days):
    """Het auditlog is niet te wissen: er horen geen persoonsgegevens in."""
    relation = Relation.objects.create(name="Geheim BV", contact_person="Piet Geheim", email="piet@geheim.example")
    client.post(reverse("sponsoring_deals"), {"relation": relation.name, "package": gold.pk, "status": "toegezegd"})
    deal = Deal.objects.get()
    client.post(reverse("sponsoring_deal", args=[deal.pk]), {"note": "Belt liever na zessen", "logo_received": "on"})
    client.post(reverse("sponsoring_relation_edit", args=[relation.pk]), {"name": relation.name, "contact_person": "Piet G.", "email": ""})
    client.post(reverse("sponsoring_tickets"), {"category": "algemeen", "name": "Truus de Wit", "count": 2})
    client.post(reverse("sponsoring_deal_delete", args=[deal.pk]))
    events = AuditEvent.objects.filter(action__startswith="sponsoring.")
    assert events.count() >= 5
    for event in events:
        text = str(event.details)
        for secret in ("Geheim", "Piet", "piet@", "Truus", "zessen"):
            assert secret not in text, event.action


def test_writes_count_towards_the_limit_per_account(client, organiser, edition, monkeypatch):
    from festival import limits

    seen = []
    original = limits.limited

    def spy(request, rule):
        seen.append(rule)
        return original(request, rule)

    monkeypatch.setattr(limits, "limited", spy)
    client.post(reverse("sponsoring_tickets"), {"category": "algemeen", "name": "Iemand", "count": 1})
    assert seen == [limits.WRITE], "een schrijfactie van sponsoring telt niet mee voor de limiet"
