"""Bewaartermijn en privacytekst (M4 en M5, december 2026)."""

from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from festival import retention
from festival.models import Act, ActAttachment, Contact, Edition, EventDay, Meeting, Task, TaskEvent
from sponsoring.models import FreeTicket, Relation
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db


def old_and_new():
    today = timezone.localdate()
    old = Edition.objects.create(name="2023")
    EventDay.objects.create(edition=old, name="Zaterdag", date=today - timedelta(days=3 * 365))
    new = Edition.objects.create(name="2026", is_current=False)
    EventDay.objects.create(edition=new, name="Zaterdag", date=today - timedelta(days=200))
    return old, new


def fill(edition, tag):
    act = Act.objects.create(edition=edition, name=f"Band {tag}", contact_name="Piet", contact_phone="0612345678")
    ActAttachment.objects.create(act=act, name="rider.pdf", kind="pdf", data=b"%PDF", size=4)
    task = Task.objects.create(edition=edition, title=f"Taak {tag}")
    TaskEvent.objects.create(task=task, kind=TaskEvent.Kind.COMMENT, text="Bel Piet")
    Meeting.objects.create(edition=edition, title="Overleg", transcript="Piet zegt ja", open_points="Parkeren")
    FreeTicket.objects.create(edition=edition, name="Tante Truus", count=2)
    return act


def test_only_what_is_older_than_two_years_goes(client, admin):
    old, new = old_and_new()
    old_act, new_act = fill(old, "oud"), fill(new, "nieuw")
    stale = Contact.objects.create(name="Oude tentverhuur")
    Contact.objects.filter(pk=stale.pk).update(created_at=timezone.now() - timedelta(days=3 * 365))
    Contact.objects.create(name="Nieuwe tentverhuur")
    lonely = Relation.objects.create(name="Nooit gesponsord")
    from_wefact = Relation.objects.create(name="Debiteur uit WeFact", debtor_code="DB100")
    Relation.objects.filter(pk__in=[lonely.pk, from_wefact.pk]).update(created_at=timezone.now() - timedelta(days=3 * 365))
    for name, extra in (("Brandweer", {"kind": Contact.Kind.AUTHORITY}), ("Op de dag", {"on_day": True})):
        kept = Contact.objects.create(name=name, **extra)
        Contact.objects.filter(pk=kept.pk).update(created_at=timezone.now() - timedelta(days=3 * 365))

    found = retention.plan()
    assert [e.name for e in found.editions] == ["2023"]
    assert found.counts() == {
        "acts": 1, "act_files": 1, "task_files": 0, "comments": 1,
        "meetings": 1, "tickets": 1, "contacts": 1, "relations": 1,
    }
    html = client.get(reverse("festival_setup")).content.decode()
    assert "Opruimen" in html and "Tante Truus" not in html
    # De namen van wat helemaal weggaat staan erbij, met Bewaren.
    assert "Oude tentverhuur" in html and "Nooit gesponsord" in html

    client.post(reverse("festival_setup"), {"action": "retention"})
    old_act.refresh_from_db()
    new_act.refresh_from_db()
    assert old_act.contact_name == "" and not old_act.attachments.exists()
    assert new_act.contact_name == "Piet" and new_act.attachments.exists()
    assert not TaskEvent.objects.filter(task__edition=old).exists()
    assert Meeting.objects.get(edition=old).transcript == ""
    assert Meeting.objects.get(edition=new).transcript == "Piet zegt ja"
    assert list(FreeTicket.objects.values_list("name", flat=True)) == ["Tante Truus"]
    assert sorted(Contact.objects.values_list("name", flat=True)) == ["Brandweer", "Nieuwe tentverhuur", "Op de dag"]
    assert not Relation.objects.filter(pk=lonely.pk).exists()
    assert Relation.objects.filter(pk=from_wefact.pk).exists()
    event = AuditEvent.objects.get(action="festival.retention_run")
    assert event.details["acts"] == 1 and "Piet" not in str(event.details)
    assert retention.plan().total == 0


def test_the_current_edition_and_one_without_days_stay(admin):
    today = timezone.localdate()
    current = Edition.objects.create(name="2027", is_current=True)
    EventDay.objects.create(edition=current, name="Oud", date=today - timedelta(days=5 * 365))
    Edition.objects.create(name="Zonder dagen")
    assert retention.expired_editions() == []


def test_leap_day_cutoff():
    assert retention.cutoff(date(2028, 2, 29)) == date(2026, 2, 28)


def test_only_an_admin_can_clean_up(client, organiser):
    response = client.post(reverse("festival_setup"), {"action": "retention"})
    assert response.status_code in (302, 403) and not AuditEvent.objects.filter(action="festival.retention_run").exists()


def test_the_privacy_page_names_the_services_and_the_term(client, organiser):
    html = client.get(reverse("privacy")).content.decode()
    for word in ("Railway", "Anthropic", "WeFact", "Apple, Google en Mozilla", "2 jaar"):
        assert word in html


def test_keeping_a_contact_restarts_its_term(client, admin):
    old = Contact.objects.create(name="Vaste leverancier")
    Contact.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=3 * 365))
    assert retention.plan().contacts == 1
    client.post(reverse("festival_setup"), {"action": "retention_keep", "kind": "contact", "id": str(old.pk)})
    assert retention.plan().contacts == 0
    client.post(reverse("festival_setup"), {"action": "retention"})
    assert Contact.objects.filter(pk=old.pk).exists()


def test_with_a_phone_linked_cleaning_up_needs_it(client, db):
    from festival.conftest import make_user
    from uren.models import PlatformSettings
    from uren.tests.factories import passkey

    PlatformSettings.objects.update_or_create(pk=1, defaults={"passkey_policy": PlatformSettings.PasskeyPolicy.OPTIONAL})
    boss = make_user("baas2", is_admin=True)
    passkey(boss)
    client.force_login(boss)
    old, _new = old_and_new()
    fill(old, "oud")
    response = client.post(reverse("festival_setup"), {"action": "retention"})
    assert response.status_code == 403
    assert Act.objects.get(edition=old).contact_name == "Piet"
