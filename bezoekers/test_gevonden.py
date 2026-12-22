"""Verloren en gevonden voorwerpen (bezoekers/lost.py): de enige plek waar de
bezoekersapp gegevens van een persoon aanneemt. Wat de route aanneemt, wie het
ziet en wanneer het weggaat."""

import json
from datetime import datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from bezoekers import lost, push
from bezoekers.models import LostReport, PublicApp
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

# Zaterdag 8 mei 2027, 14:00 tot 01:00 (conftest.saturday).
START = timezone.make_aware(datetime(2027, 5, 8, 14, 0))
DURING = timezone.make_aware(datetime(2027, 5, 8, 20, 0))
END = timezone.make_aware(datetime(2027, 5, 9, 1, 0))
GOOD = {
    "kind": "verloren",
    "what": "Zwarte portemonnee",
    "where": "Bij de Mainstage",
    "when": "Zaterdag rond 22:00",
    "name": "Sanne",
    "contact": "06 12345678",
}


def send(visitor, payload, **extra):
    body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
    extra.setdefault("content_type", "application/json")
    return visitor.post("/api/gevonden", body, **extra)


@pytest.fixture
def clock(monkeypatch):
    def at(moment):
        monkeypatch.setattr(timezone, "now", lambda: moment)

    return at


def test_a_report_reaches_the_organisation_and_nobody_else(visitor, saturday, clock):
    clock(DURING)
    response = send(visitor, {**GOOD, "what": "  Zwarte\r\n portemonnee‮ "})
    assert response.status_code == 204 and not response.content
    assert "no-store" in response["Cache-Control"]
    report = LostReport.objects.get()
    assert (report.kind, report.what, report.name, report.contact) == (
        "verloren", "Zwarte portemonnee", "Sanne", "06 12345678",
    )
    # Niets over het toestel of het adres.
    assert {field.name for field in LostReport._meta.get_fields()} == {
        "id", "edition", "kind", "what", "where", "when", "name", "contact",
        "note", "handled_at", "handled_by", "created_at",
    }
    # Er komt niets van terug op het bezoekersadres, en niets in het auditlog.
    for path in ("/api/inhoud.json", "/"):
        body = visitor.get(path).content.decode()
        assert "portemonnee" not in body and "12345678" not in body and "Sanne" not in body
    assert visitor.get("/api/gevonden").status_code == 405
    assert not AuditEvent.objects.exists()


@pytest.mark.parametrize(
    "payload",
    [
        {**GOOD, "kind": "gestolen"},
        {**GOOD, "kind": None},
        {**GOOD, "kind": ["verloren"]},
        {**GOOD, "what": ""},
        {**GOOD, "what": "x"},
        {**GOOD, "what": "x" * 121},
        {**GOOD, "what": ["lijst"]},
        {**GOOD, "contact": ""},
        {**GOOD, "contact": "bel me maar"},
        {**GOOD, "contact": "12345"},
        {**GOOD, "name": "n" * 61},
        {**GOOD, "note": "van de organisatie"},
        {**GOOD, "handled_at": "2027-05-08"},
        {"what": "Sleutels", "contact": "06 12345678"},
        [GOOD],
        "geen json",
    ],
)
def test_wrong_reports_are_refused(visitor, saturday, clock, payload):
    clock(DURING)
    assert send(visitor, payload).status_code == 400
    assert not LostReport.objects.exists()


def test_an_email_address_is_enough_and_the_rest_may_be_empty(visitor, saturday, clock):
    clock(DURING)
    report = {"kind": "gevonden", "what": "Sleutelbos", "contact": "sanne@example.org"}
    assert send(visitor, report).status_code == 204
    saved = LostReport.objects.get()
    assert (saved.kind, saved.where, saved.when, saved.name) == ("gevonden", "", "", "")


def test_a_finder_may_stay_anonymous(visitor, saturday, clock):
    clock(DURING)
    assert send(visitor, {"kind": "gevonden", "what": "Blauwe jas"}).status_code == 204
    assert send(visitor, {"kind": "gevonden", "what": "Blauwe jas", "contact": "bel maar"}).status_code == 400
    assert send(visitor, {"kind": "verloren", "what": "Blauwe jas"}).status_code == 400
    assert LostReport.objects.get().contact == ""


def test_the_door_checks_before_it_reads(visitor, saturday, clock, settings):
    from django.core.cache import cache

    clock(DURING)
    assert send(visitor, GOOD, content_type="text/plain").status_code == 415
    assert send(visitor, json.dumps({**GOOD, "where": "x" * 3000})).status_code == 413
    # Tot hier telde niets mee voor de limiet.
    settings.RATE_LIMIT_VISITOR_LOST = 1
    cache.clear()
    assert send(visitor, GOOD).status_code == 204
    again = send(visitor, GOOD)
    assert again.status_code == 429 and again["Retry-After"]
    assert LostReport.objects.count() == 1


def test_reporting_is_only_open_around_the_festival(visitor, saturday, clock):
    for moment, status in (
        (START - timedelta(days=8), 410),
        (START - timedelta(days=6), 204),
        (END + timedelta(days=13), 204),
        (END + timedelta(days=15), 410),
    ):
        clock(moment)
        assert send(visitor, GOOD).status_code == status, moment
    assert LostReport.objects.count() == 2


def test_a_closed_app_or_a_hidden_day_takes_no_reports(visitor, saturday, clock, edition):
    clock(DURING)
    saturday.visitor_info.published = False
    saturday.visitor_info.save()
    assert send(visitor, GOOD).status_code == 410
    PublicApp.objects.filter(edition=edition).update(is_open=False)
    assert send(visitor, GOOD).status_code == 404
    assert not LostReport.objects.exists()


def test_the_list_has_a_ceiling(visitor, saturday, clock, monkeypatch):
    clock(DURING)
    monkeypatch.setattr(lost, "MAX_OPEN", 1)
    assert send(visitor, GOOD).status_code == 204
    full = send(visitor, GOOD)
    assert full.status_code == 429 and full["Retry-After"] == "3600"
    assert LostReport.objects.count() == 1


def test_reports_go_a_month_after_the_last_day(saturday, edition, clock):
    LostReport.objects.create(edition=edition, kind="verloren", what="Jas", contact="06 12345678")
    LostReport.objects.create(edition=edition, kind="gevonden", what="Pet", handled_at=END)
    clock(END + timedelta(days=29))
    assert lost.tidy() == 0 and LostReport.objects.count() == 2
    clock(END + timedelta(days=31))
    # De opruimronde van de pushberichten neemt het mee, ook zonder pushsleutel.
    push.tick()
    assert not LostReport.objects.exists()


def test_without_show_days_old_reports_still_go(edition):
    report = LostReport.objects.create(edition=edition, kind="verloren", what="Jas", contact="06 12345678")
    LostReport.objects.filter(pk=report.pk).update(created_at=timezone.now() - timedelta(days=91))
    LostReport.objects.create(edition=edition, kind="verloren", what="Pet", contact="06 12345678")
    assert lost.tidy() == 1 and LostReport.objects.get().what == "Pet"


# --- Het beheer ------------------------------------------------------------------


def test_the_organisation_sees_handles_and_removes(client, organiser, edition, saturday):
    wallet = LostReport.objects.create(
        edition=edition, kind="verloren", what="Zwarte portemonnee", name="Sanne", contact="06 12345678"
    )
    LostReport.objects.create(edition=edition, kind="gevonden", what="Sleutelbos", contact="sanne@example.org")
    page = client.get(reverse("bezoekers_lost")).content.decode()
    assert "Zwarte portemonnee" in page
    assert 'href="tel:0612345678"' in page and 'href="mailto:sanne@example.org"' in page
    url = reverse("bezoekers_lost_handle", args=[wallet.pk])
    assert client.get(url).status_code == 405
    assert client.post(url, {"handled": "1", "note": "Opgehaald zaterdag"}).status_code == 302
    wallet.refresh_from_db()
    assert wallet.handled_at and wallet.handled_by == organiser and wallet.note == "Opgehaald zaterdag"
    assert "Opgehaald zaterdag" in client.get(reverse("bezoekers_lost")).content.decode()
    assert client.post(url, {"handled": "0", "note": "Opgehaald zaterdag"}).status_code == 302
    wallet.refresh_from_db()
    assert wallet.handled_at is None and wallet.handled_by is None
    assert client.post(reverse("bezoekers_lost_delete", args=[wallet.pk])).status_code == 302
    assert LostReport.objects.count() == 1
    # In het auditlog wat er gebeurde, nooit wat er in de melding stond.
    events = AuditEvent.objects.filter(action__startswith="bezoekers.lost_")
    assert events.count() == 3
    log = json.dumps([event.details for event in events])
    for secret in ("portemonnee", "Sanne", "12345678", "Opgehaald"):
        assert secret not in log


def test_the_organisation_notes_a_found_item_itself(client, organiser, edition):
    data = {
        "melding-kind": "gevonden", "melding-what": "Blauwe jas", "melding-where": "Bij de bar",
        "melding-when": "", "melding-name": "", "melding-contact": "",
    }
    assert client.post(reverse("bezoekers_lost"), data).status_code == 302
    report = LostReport.objects.get()
    assert (report.kind, report.what, report.contact) == ("gevonden", "Blauwe jas", "")
    assert AuditEvent.objects.get(action="bezoekers.lost_added").details == {"kind": "gevonden"}


def test_text_from_outside_is_shown_as_text(client, organiser, edition):
    LostReport.objects.create(
        edition=edition, kind="verloren", what="<script>alert(1)</script>", contact="javascript:alert(1)@x"
    )
    page = client.get(reverse("bezoekers_lost")).content.decode()
    assert "<script>alert(1)" not in page and "&lt;script&gt;" in page
    assert 'href="javascript:' not in page


def test_a_report_of_another_edition_is_out_of_reach(client, organiser, edition):
    from festival.models import Edition

    old = Edition.objects.create(name="KOZ 2020", is_current=False)
    report = LostReport.objects.create(edition=old, kind="verloren", what="Oud", contact="06 12345678")
    assert client.post(reverse("bezoekers_lost_delete", args=[report.pk])).status_code == 404
    assert client.post(reverse("bezoekers_lost_handle", args=[report.pk]), {"handled": "1"}).status_code == 404
    assert "Oud" not in client.get(reverse("bezoekers_lost")).content.decode()


def test_hiding_the_days_afterwards_does_not_stretch_the_month(saturday, edition, clock):
    LostReport.objects.create(edition=edition, kind="verloren", what="Jas", contact="06 12345678")
    saturday.visitor_info.published = False
    saturday.visitor_info.save()
    clock(END + timedelta(days=32))
    assert lost.tidy() == 1


def test_a_typo_does_not_use_up_the_shared_limit(visitor, saturday, clock, settings):
    settings.RATE_LIMIT_VISITOR_LOST = 1
    clock(DURING)
    for _ in range(3):
        assert send(visitor, {**GOOD, "contact": "geen"}).status_code == 400
    assert send(visitor, GOOD).status_code == 204
    assert send(visitor, GOOD).status_code == 429


def test_a_note_alone_leaves_the_report_open(client, organiser, edition):
    report = LostReport.objects.create(edition=edition, kind="gevonden", what="Pet")
    url = reverse("bezoekers_lost_handle", args=[report.pk])
    # Enter in het notitieveld stuurt geen keuze mee.
    assert client.post(url, {"note": "Ligt bij de info"}).status_code == 302
    report.refresh_from_db()
    assert report.note == "Ligt bij de info" and report.handled_at is None
    assert not AuditEvent.objects.filter(action="bezoekers.lost_handled").exists()
    client.post(url, {"note": "x" * 201, "handled": "1"})
    report.refresh_from_db()
    assert report.note == "Ligt bij de info" and report.handled_at is None


def test_a_mail_link_is_only_the_address(client, organiser, edition):
    LostReport.objects.create(edition=edition, kind="gevonden", what="Pet", contact="a@b.nl?cc=x@y.nl&body=hoi")
    page = client.get(reverse("bezoekers_lost")).content.decode()
    assert 'href="mailto:a@b.nl%3Fcc%3Dx@y.nl%26body%3Dhoi"' in page
