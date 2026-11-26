"""Stappen, bijlagen, reacties, meldingen, zoeken en prioriteit bij taken."""

import io
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from festival import notify
from festival.models import OrgMember, Subtask, Task, TaskAttachment, TaskEvent
from festival.tests import edition, make_user, organiser  # noqa: F401 (fixtures)
from uren.models import Notification

pytestmark = pytest.mark.django_db


def photo(name="foto.png", size=(2400, 1200), mode="RGB"):
    out = io.BytesIO()
    colour = (200, 30, 40) if mode == "RGB" else (200, 30, 40, 120)
    Image.new(mode, size, colour).save(out, format="PNG")
    return SimpleUploadedFile(name, out.getvalue(), content_type="image/png")


@pytest.fixture
def task(organiser, edition):  # noqa: F811
    return Task.objects.create(edition=edition, title="Podium bouwen", created_by=organiser)


def test_detail_page_and_refusal_for_volunteers(client, organiser, task):  # noqa: F811
    assert client.get(reverse("festival_task", args=[task.pk])).status_code == 200
    client.force_login(make_user("buitenstaander"))
    assert client.get(reverse("festival_task", args=[task.pk])).status_code == 403


def test_subtasks_add_toggle_delete_and_progress(client, organiser, task):  # noqa: F811
    for title in ("Vloer leggen", "Dak erop"):
        client.post(reverse("festival_subtask_add", args=[task.pk]), {"title": title})
    first, second = Subtask.objects.order_by("position")
    assert (first.title, second.title) == ("Vloer leggen", "Dak erop")

    client.post(reverse("festival_subtask_toggle", args=[first.pk]))
    first.refresh_from_db()
    assert first.done and first.done_by == organiser and first.done_at
    task.assignee = organiser
    task.save()
    assert "1/2 stappen" in client.get(reverse("festival_tasks")).content.decode()
    assert ">1/2<" in client.get(reverse("festival_task", args=[task.pk])).content.decode()

    client.post(reverse("festival_subtask_toggle", args=[first.pk]))
    first.refresh_from_db()
    assert not first.done and first.done_by is None

    client.post(reverse("festival_subtask_delete", args=[second.pk]))
    assert Subtask.objects.count() == 1
    client.post(reverse("festival_subtask_add", args=[task.pk]), {"title": "  "})
    assert Subtask.objects.count() == 1


def test_photo_is_shrunk_and_served_only_to_the_organisation(client, organiser, task):  # noqa: F811
    response = client.post(
        reverse("festival_attachment_add", args=[task.pk]),
        {"files": [photo(), photo("doorzichtig.png", (300, 300), "RGBA")]},
    )
    assert response.status_code == 302
    big, small = TaskAttachment.objects.order_by("pk")
    stored = Image.open(io.BytesIO(bytes(big.data)))
    assert stored.format == "JPEG" and max(stored.size) == 1600
    assert max(Image.open(io.BytesIO(bytes(big.thumbnail))).size) == 400
    assert Image.open(io.BytesIO(bytes(small.data))).mode == "RGB"
    assert big.size == len(bytes(big.data)) and big.uploaded_by == organiser

    full = client.get(reverse("festival_attachment", args=[big.pk]))
    assert full["Content-Type"] == "image/jpeg"
    assert full["X-Content-Type-Options"] == "nosniff"
    assert client.get(reverse("festival_attachment_thumb", args=[big.pk])).status_code == 200
    assert "2 bijlagen" in client.get(reverse("festival_tasks") + "?toon=alle").content.decode()

    client.force_login(make_user("nieuwsgierig"))
    assert client.get(reverse("festival_attachment", args=[big.pk])).status_code == 403
    assert client.post(reverse("festival_attachment_delete", args=[big.pk])).status_code == 403
    assert TaskAttachment.objects.count() == 2


def test_pdf_is_a_download_and_other_files_are_refused(client, organiser, task):  # noqa: F811
    pdf = SimpleUploadedFile("plattegrond.pdf", b"%PDF-1.4 test", content_type="application/pdf")
    script = SimpleUploadedFile("kwaad.html", b"<script>alert(1)</script>", content_type="text/html")
    fake = SimpleUploadedFile("nep.jpg", b"geen plaatje", content_type="image/jpeg")
    client.post(reverse("festival_attachment_add", args=[task.pk]), {"files": [pdf, script, fake]})
    attachment = TaskAttachment.objects.get()
    assert attachment.kind == "pdf"
    served = client.get(reverse("festival_attachment", args=[attachment.pk]))
    assert served["Content-Type"] == "application/pdf"
    assert served["Content-Disposition"].startswith("attachment;")

    client.post(reverse("festival_attachment_delete", args=[attachment.pk]))
    assert not TaskAttachment.objects.exists()


def test_comment_notifies_the_others_but_not_the_writer(client, organiser, task):  # noqa: F811
    colleague = make_user("collega")
    OrgMember.objects.create(user=colleague)
    task.assignee = colleague
    task.save()

    client.post(reverse("festival_comment_add", args=[task.pk]), {"text": " Hekken zijn besteld. "})
    event = TaskEvent.objects.get(kind=TaskEvent.Kind.COMMENT)
    assert event.text == "Hekken zijn besteld." and event.actor == organiser
    note = Notification.objects.get()
    assert note.user == colleague and note.url == reverse("festival_task", args=[task.pk])
    page = client.get(reverse("festival_task", args=[task.pk])).content.decode()
    assert "Hekken zijn besteld." in page

    client.post(reverse("festival_comment_add", args=[task.pk]), {"text": "   "})
    assert TaskEvent.objects.filter(kind=TaskEvent.Kind.COMMENT).count() == 1


def test_assignment_notifies_and_edits_land_in_the_log(client, organiser, task):  # noqa: F811
    colleague = make_user("collega")
    OrgMember.objects.create(user=colleague)
    client.post(
        reverse("festival_task_edit", args=[task.pk]),
        {"title": task.title, "assignee": colleague.pk, "priority": "hoog", "due_date": "2027-05-01"},
    )
    task.refresh_from_db()
    assert (task.assignee, task.priority) == (colleague, "hoog")
    assert Notification.objects.filter(user=colleague, title="Nieuwe taak voor jou").count() == 1
    log = " | ".join(TaskEvent.objects.values_list("text", flat=True))
    assert "Toegewezen aan Collega" in log
    assert "Prioriteit: hoog" in log and "01-05-2027" in log

    # Zichzelf een taak geven levert geen melding op.
    client.post(
        reverse("festival_tasks"),
        {"title": "Eigen klus", "assignee": organiser.pk, "priority": "normaal"},
    )
    assert Task.objects.filter(title="Eigen klus").exists()
    assert not Notification.objects.filter(user=organiser).exists()


def test_reminders_go_out_once_per_deadline(organiser, edition):  # noqa: F811
    today = timezone.localdate()
    late = Task.objects.create(
        edition=edition, title="Te laat", assignee=organiser, due_date=today - timedelta(days=1)
    )
    soon = Task.objects.create(
        edition=edition, title="Morgen", assignee=organiser, due_date=today + timedelta(days=1)
    )
    Task.objects.create(
        edition=edition, title="Ver weg", assignee=organiser, due_date=today + timedelta(days=30)
    )
    Task.objects.create(
        edition=edition, title="Al klaar", assignee=organiser,
        due_date=today - timedelta(days=3), status="klaar",
    )
    Task.objects.create(edition=edition, title="Van niemand", due_date=today)

    assert notify.send_reminders() == {"te_laat": 1, "bijna": 1}
    assert notify.send_reminders() == {"te_laat": 0, "bijna": 0}
    assert Notification.objects.filter(user=organiser).count() == 2

    soon.due_date = today + timedelta(days=2)
    soon.save()
    assert notify.send_reminders() == {"te_laat": 0, "bijna": 1}
    late.refresh_from_db()
    assert late.reminded_late_for == late.due_date


def test_search_and_priority_order(client, organiser, edition):  # noqa: F811
    Task.objects.create(edition=edition, title="Laag ding", assignee=organiser, priority="laag")
    Task.objects.create(edition=edition, title="Hoog ding", assignee=organiser, priority="hoog")
    with_step = Task.objects.create(edition=edition, title="Iets anders", assignee=organiser)
    Subtask.objects.create(task=with_step, title="Aggregaat huren")

    page = client.get(reverse("festival_tasks")).content.decode()
    assert page.index("Hoog ding") < page.index("Iets anders") < page.index("Laag ding")

    found = client.get(reverse("festival_tasks") + "?q=aggregaat").content.decode()
    assert "Iets anders" in found and "Hoog ding" not in found
    missing = client.get(reverse("festival_tasks") + "?q=xyz").content.decode()
    assert "Geen taak gevonden" in missing
