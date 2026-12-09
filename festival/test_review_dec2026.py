"""Tests bij de review van december 2026 (tweede ronde): wat de eerdere tests
misten in de crew-app."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.urls import reverse
from PIL import Image

from festival import files, middleware
from festival.models import Task

pytestmark = pytest.mark.django_db


def photo(name="foto.png", size=(1200, 800)):
    buffer = io.BytesIO()
    Image.new("RGB", size, (20, 120, 200)).save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


def test_a_made_up_session_cookie_does_not_open_the_large_upload(client, organiser, edition, settings):
    """De ruime grens is voor wie is ingelogd. Een cookie met de goede naam en
    een verzonnen waarde is geen sessie."""
    task = Task.objects.create(edition=edition, title="Taak")
    upload = reverse("festival_attachment_add", args=[task.pk])
    big = str(middleware.DEFAULT_LIMIT + 1)
    stranger = Client()
    stranger.cookies[settings.SESSION_COOKIE_NAME] = "verzonnen"
    response = stranger.post(upload, data=b"x", content_type="text/plain", CONTENT_LENGTH=big)
    assert response.status_code == 413 and response["Connection"] == "close"
    # Wie echt is ingelogd, kan gewoon een foto toevoegen.
    client.post(upload, {"files": [photo()]})
    assert task.attachments.count() == 1


def test_photos_are_resized_before_the_gate_is_taken(client, organiser, edition, monkeypatch):
    """Verkleinen kost per foto al gauw een seconde: dat gebeurt zonder open
    transactie, zodat het klokken er niet op wacht."""
    task = Task.objects.create(edition=edition, title="Taak")
    depths = []
    resize = files.read_upload

    def watched(upload):
        depths.append(list(connection.savepoint_ids))
        return resize(upload)

    monkeypatch.setattr(files, "read_upload", watched)
    client.post(reverse("festival_attachment_add", args=[task.pk]), {"files": [photo("a.png"), photo("b.png")]})
    assert task.attachments.count() == 2
    assert depths == [[], []]


def test_the_cap_per_task_still_holds_when_counted_again(client, organiser, edition, monkeypatch):
    monkeypatch.setattr(files, "MAX_FILES_PER_OWNER", 2)
    task = Task.objects.create(edition=edition, title="Taak")
    url = reverse("festival_attachment_add", args=[task.pk])
    resize = files.read_upload

    def meanwhile(upload):
        # Terwijl deze foto wordt verkleind, voegt iemand anders er twee toe.
        if not task.attachments.exists():
            for name in ("x.pdf", "y.pdf"):
                task.attachments.create(kind="pdf", name=name, data=b"%PDF-1", thumbnail=b"", size=6)
        return resize(upload)

    monkeypatch.setattr(files, "read_upload", meanwhile)
    response = client.post(url, {"files": [photo()]}, follow=True)
    assert task.attachments.count() == 2
    assert "Hier passen hoogstens 2 bijlagen" in response.content.decode()


# --- Vergoedingen ---------------------------------------------------------------


def test_a_teardown_day_that_comes_back_gets_its_fixed_amount_back(edition):
    from datetime import date

    from festival import allowance
    from festival.models import AllowanceLimits, EventDay
    from uren.models import CreditRule

    row = AllowanceLimits.objects.get(year=2026)
    sunday = EventDay.objects.create(edition=edition, name="Afbraak", date=date(2027, 5, 9), kind="afbraak")
    allowance.apply(row)
    kind = allowance.credit_type()
    rule = CreditRule.objects.get(credit_type=kind, hours_special_day__key="afbraak_20270509")
    # De dag gaat weg (de regel wordt uitgezet) en komt daarna terug.
    sunday.date = date(2027, 5, 10)
    sunday.save()
    allowance.apply(row)
    rule.refresh_from_db()
    assert not rule.active
    sunday.date = date(2027, 5, 9)
    sunday.save()
    # Zolang de regel uit staat, is de dag niet ingericht.
    assert [day.pk for day in allowance.status()["missing_days"]] == [sunday.pk]
    changes = allowance.apply(row)
    rule.refresh_from_db()
    assert rule.active and any("weer aangezet" in change for change in changes)
    assert not allowance.status()["missing_days"]
    assert CreditRule.objects.filter(credit_type=kind, hours_special_day__key="afbraak_20270509").count() == 1


def test_fetching_again_never_takes_the_confirmation_away(client, admin, monkeypatch):
    from decimal import Decimal

    from django.utils import timezone

    from festival import allowance
    from festival.models import AllowanceLimits

    url = reverse("festival_allowance")
    amounts = {"hourly": Decimal("5.60"), "hourly_young": Decimal("3.40"), "monthly": Decimal("220"), "yearly": Decimal("2200")}
    client.post(url, {"action": "bedragen", **{f"bedragen-{name}": str(value) for name, value in amounts.items()}})
    year = timezone.localdate().year
    assert AllowanceLimits.objects.get(year=year).is_confirmed

    monkeypatch.setattr(allowance, "fetch", lambda year: dict(amounts))
    response = client.post(url, {"action": "ophalen"}, follow=True)
    assert "dezelfde bedragen" in response.content.decode()
    assert AllowanceLimits.objects.get(year=year).is_confirmed

    other = {**amounts, "hourly": Decimal("5.90")}
    monkeypatch.setattr(allowance, "fetch", lambda year: dict(other))
    response = client.post(url, {"action": "ophalen"}, follow=True)
    row = AllowanceLimits.objects.get(year=year)
    assert row.is_confirmed and row.hourly == Decimal("5.60")
    assert "andere bedragen" in response.content.decode() and "5.90" in response.content.decode()
    assert allowance.confirmed().pk == row.pk


# --- Herinneringen --------------------------------------------------------------


def test_a_reminder_that_was_not_sent_is_not_marked_as_sent(organiser, edition):
    from datetime import timedelta

    from django.utils import timezone

    from festival import notify
    from festival.conftest import give, make_user
    from festival.models import ModuleAccess
    from uren.models import Notification

    outsider = make_user("weg")
    yesterday = timezone.localdate() - timedelta(days=1)
    task = Task.objects.create(edition=edition, title="Laat", assignee=outsider, due_date=yesterday)
    assert notify.send_reminders() == {"te_laat": 0, "bijna": 0, "zonder_eigenaar": 0}
    task.refresh_from_db()
    assert task.reminded_late_for is None
    # Hoort hij er (weer) bij, dan komt de herinnering alsnog.
    give(outsider)
    assert notify.send_reminders() == {"te_laat": 1, "bijna": 0, "zonder_eigenaar": 0}
    assert Notification.objects.filter(user=outsider).count() == 1
    assert ModuleAccess.objects.filter(user=outsider).exists()


def test_a_new_assignee_is_reminded_about_the_same_deadline(client, organiser, edition):
    from datetime import timedelta

    from django.utils import timezone

    from festival import notify
    from festival.conftest import give, make_user
    from uren.models import Notification

    other = make_user("ander")
    give(other)
    yesterday = timezone.localdate() - timedelta(days=1)
    task = Task.objects.create(edition=edition, title="Laat", assignee=organiser, due_date=yesterday)
    assert notify.send_reminders()["te_laat"] == 1
    client.post(reverse("festival_task_edit", args=[task.pk]), {
        "title": "Laat", "assignee": other.pk, "due_date": yesterday.isoformat(), "priority": "normaal",
    })
    task.refresh_from_db()
    assert task.assignee == other and task.reminded_late_for is None
    assert notify.send_reminders()["te_laat"] == 1
    assert Notification.objects.filter(user=other, title="Taak is te laat").count() == 1


# --- Een verwijderd account ------------------------------------------------------


def test_forgetting_a_name_leaves_longer_names_alone(organiser, edition):
    from festival.conftest import make_user
    from festival.models import TaskEvent
    from festival.privacy import FORGOTTEN, forget_account

    person = make_user("jan")
    task = Task.objects.create(edition=edition, title="Taak")
    own = TaskEvent.objects.create(task=task, kind="wijziging", text="Toegewezen aan Jan", actor=organiser)
    other = TaskEvent.objects.create(task=task, kind="wijziging", text="Toegewezen aan Janssen", actor=organiser)
    both = TaskEvent.objects.create(task=task, kind="wijziging", text="Van Jan naar Jannie (Jan)", actor=organiser)
    forget_account(person, "Jan")
    for event in (own, other, both):
        event.refresh_from_db()
    assert own.text == f"Toegewezen aan {FORGOTTEN}"
    assert other.text == "Toegewezen aan Janssen"
    assert both.text == f"Van {FORGOTTEN} naar Jannie ({FORGOTTEN})"
