"""Beveiliging van de festival-app.

Elke test hier hoort bij een concreet risico uit de beveiligingsreview van
november 2026. Faalt er één, dan staat er een deur open: los de oorzaak op en
pas niet de test aan.
"""

import io
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import get_resolver, reverse
from django.utils import timezone
from PIL import Image

from festival import files, limits, notify
from festival.access import has_module, modules_of, set_module, sync_modules
from festival.conftest import give, make_user
from festival.models import (
    BuildList,
    Decision,
    ModuleAccess,
    Subtask,
    Task,
    TaskAttachment,
    TaskEvent,
)
from uren.models import AuditEvent, Invitation, Notification

pytestmark = pytest.mark.django_db


def festival_routes():
    """Alle routes van de festival-app, met ingevulde nepnummers."""
    from festival import urls

    for pattern in urls.urlpatterns:
        kwargs = dict.fromkeys(pattern.pattern.converters, 999999)
        yield pattern.name, reverse(pattern.name, kwargs=kwargs)
    yield "start", reverse("start")


# --- Toegang -----------------------------------------------------------------


def crew_routes():
    """De routes van de festival-app in de crew-app (voor vrijwilligers)."""
    from festival import urls_crew

    for pattern in urls_crew.urlpatterns:
        kwargs = dict.fromkeys(pattern.pattern.converters, 999999)
        yield pattern.name, reverse(pattern.name, kwargs=kwargs)


def test_crew_routes_ask_for_an_active_volunteer(client):
    for name, url in crew_routes():
        for method in (client.get, client.post):
            response = method(url)
            assert response.status_code in (302, 405), f"{name} is bereikbaar zonder login"
            if response.status_code == 302:
                assert response["Location"].startswith(reverse("login")), name
    client.force_login(make_user("wachtend", status="pending"))
    for name, url in crew_routes():
        for method in (client.get, client.post):
            assert method(url).status_code in (302, 403, 405), name
            assert method(url).status_code != 200, name
    client.force_login(make_user("geen-vrijwilliger", is_volunteer=False))
    for name, url in crew_routes():
        assert client.get(url).status_code in (403, 405), name


def test_every_route_sends_visitors_to_the_login_page(client):
    for name, url in festival_routes():
        for method in (client.get, client.post):
            response = method(url)
            # 405: de route kent deze methode niet en doet dus ook niets.
            assert response.status_code in (302, 405), f"{name} is bereikbaar zonder login"
            if response.status_code == 302:
                assert response["Location"].startswith(reverse("login")), name
        # Minstens een van beide methoden bestaat, en die vraagt om inloggen.
        assert 302 in (client.get(url).status_code, client.post(url).status_code), name


def test_every_route_refuses_an_account_without_the_module(client):
    client.force_login(make_user("vrijwilliger"))
    for name, url in festival_routes():
        if name == "start":
            continue
        for method in (client.get, client.post):
            # 405: de route bestaat alleen voor de andere methode. Nooit 200 of 404,
            # want dat zou verraden dat de pagina zonder recht is bereikt.
            assert method(url).status_code in (403, 405), f"{name} laat een buitenstaander toe"


def test_every_route_refuses_an_account_that_is_not_activated_yet(client):
    waiting = make_user("wachtend", status="pending")
    give(waiting)
    client.force_login(waiting)
    for name, url in festival_routes():
        assert client.get(url).status_code in (403, 405) or name == "start", name
    assert "Er staat nog niets" not in client.get(reverse("start")).content.decode()
    assert not has_module(waiting, "organisatie")


def test_setup_is_for_admins_only(client, organiser):
    for name in ("festival_setup",):
        assert client.get(reverse(name)).status_code == 403
    assert client.post(reverse("festival_setup"), {"action": "edition", "editie-name": "Nep"}).status_code == 403


def test_state_only_changes_through_post(client, organiser, edition):
    task = Task.objects.create(edition=edition, title="Blijft staan")
    step = Subtask.objects.create(task=task, title="Stap")
    for name, pk in (
        ("festival_task_status", task.pk),
        ("festival_task_assign", task.pk),
        ("festival_task_delete", task.pk),
        ("festival_subtask_toggle", step.pk),
        ("festival_subtask_delete", step.pk),
        ("festival_comment_add", task.pk),
        ("festival_attachment_add", task.pk),
    ):
        assert client.get(reverse(name, args=[pk])).status_code == 405, name
    assert Task.objects.filter(pk=task.pk, status="open").exists()
    assert Subtask.objects.filter(pk=step.pk, done=False).exists()


def test_next_never_leaves_the_site(client, organiser, edition):
    task = Task.objects.create(edition=edition, title="Taak")
    for evil in ("https://example.org/", "//example.org/", "javascript:alert(1)", "\\\\example.org"):
        response = client.post(
            reverse("festival_task_status", args=[task.pk]), {"status": "bezig", "next": evil}
        )
        assert response["Location"] == reverse("festival_tasks"), evil


def test_text_is_escaped_everywhere(client, organiser, edition):
    evil = '<script>alert("x")</script>'
    task = Task.objects.create(
        edition=edition, title=evil, description=evil, assignee=organiser
    )
    Subtask.objects.create(task=task, title=evil)
    TaskEvent.objects.create(task=task, kind="reactie", text=evil, actor=organiser)
    Decision.objects.create(edition=edition, title=evil, text=evil)
    BuildList.objects.create(edition=edition, title=evil, description=evil)
    for url in (
        reverse("start"),
        reverse("festival_home"),
        reverse("festival_tasks"),
        reverse("festival_task", args=[task.pk]),
        reverse("festival_decisions"),
        reverse("festival_build_lists"),
    ):
        assert "<script>alert" not in client.get(url).content.decode(), url


# --- Modules en uitnodigingen ------------------------------------------------


def test_a_group_link_cannot_hand_out_the_organisation(client, admin):
    """Een groepslink maakt meteen actieve accounts; de organisatie zou dan
    openliggen voor iedereen met de link."""
    response = client.post(
        reverse("invitation_create"),
        {"invite_type": "general", "label": "Poster", "max_uses": "25", "volunteer": "on", "organisatie": "on"},
    )
    assert response.status_code == 302 and not Invitation.objects.exists()

    client.post(
        reverse("invitation_create"),
        {"invite_type": "general", "label": "Opbouwploeg", "max_uses": "25", "volunteer": "on", "opbouw": "on"},
    )
    assert Invitation.objects.get().roles == ["volunteer", "opbouw"]
    page = client.get(reverse("admin_accounts") + "?uitnodigen=groep").content.decode()
    group_form = page.split('class="invite-general', 1)[1].split("</form>", 1)[0]
    assert 'name="opbouw"' in group_form and 'name="organisatie"' not in group_form


def test_module_changes_need_a_confirmed_device_and_land_in_the_audit_log(client):
    admin_user = make_user("baas", is_admin=True)
    person = make_user("piet")
    client.force_login(admin_user)
    url = reverse("account_activate", args=[person.pk])
    # Zonder zojuist bevestigd toestel: geweigerd.
    assert client.post(url, {"volunteer": "on", "organisatie": "on", "status": "active"}).status_code == 403
    assert not modules_of(person)

    from uren.tests.factories import mark_recent, passkey

    mark_recent(client, passkey(admin_user))
    client.post(url, {"volunteer": "on", "organisatie": "on", "opbouw": "on", "status": "active"})
    assert modules_of(person) == {"organisatie", "opbouw"}
    event = AuditEvent.objects.filter(action="account.modules_updated").latest("sequence")
    assert event.details == {"old": [], "new": ["opbouw", "organisatie"]}

    client.post(url, {"volunteer": "on", "status": "active"})
    assert not modules_of(person)
    assert AuditEvent.objects.filter(action="account.modules_updated").count() == 2


def test_module_helpers_reject_unknown_modules():
    user = make_user("piet")
    with pytest.raises(ValueError):
        set_module(user, "beheer", True)
    assert sync_modules(user, ["organisatie", "admin", "is_admin"]) == {
        "toegevoegd": ["organisatie"], "weggehaald": [],
    }
    assert set(ModuleAccess.objects.values_list("module", flat=True)) == {"organisatie"}
    user.refresh_from_db()
    assert not user.is_admin and not user.is_controller


def test_setup_no_longer_manages_members(client, admin):
    someone = make_user("iemand")
    client.post(reverse("festival_setup"), {"action": "member", "lid-user": someone.pk})
    assert not modules_of(someone)


def test_removed_member_gets_no_more_notifications(organiser, edition):
    former = make_user("oud")
    access = give(former)
    task = Task.objects.create(
        edition=edition, title="Geheim plan", assignee=former, created_by=former,
        due_date=timezone.localdate() - timedelta(days=1),
    )
    access.delete()
    notify.task_commented(task, organiser, "Vertrouwelijke reactie")
    notify.send_reminders()
    assert not Notification.objects.filter(user=former).exists()


# --- Uploads -----------------------------------------------------------------


def png(size, mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, size, (10, 20, 30)).save(out, format="PNG")
    return out.getvalue()


def test_oversized_and_disguised_files_are_refused():
    from django.core.exceptions import ValidationError

    huge = SimpleUploadedFile("groot.png", png((6000, 5000)), content_type="image/png")
    with pytest.raises(ValidationError):
        files.read_upload(huge)  # 30 megapixel: boven de grens, vóór het uitpakken

    for name, body in (
        ("script.jpg", b"<html><script>alert(1)</script>"),
        ("leeg.png", b""),
        ("plaatje.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"),
        ("archief.zip", b"PK\x03\x04"),
    ):
        with pytest.raises(ValidationError):
            files.read_upload(SimpleUploadedFile(name, body))

    big_pdf = SimpleUploadedFile("dik.pdf", b"%PDF-" + b"0" * files.MAX_PDF_BYTES)
    with pytest.raises(ValidationError):
        files.read_upload(big_pdf)


def test_stored_photo_is_a_clean_jpeg_without_metadata():
    source = Image.new("RGB", (3000, 2000), (200, 30, 40))
    exif = Image.Exif()
    exif[0x010F] = "Geheime camera"  # Make
    out = io.BytesIO()
    source.save(out, format="JPEG", exif=exif)
    kind, data, thumb = files.read_upload(SimpleUploadedFile("vakantie.jpg", out.getvalue()))
    stored = Image.open(io.BytesIO(data))
    assert kind == "foto" and stored.format == "JPEG" and max(stored.size) == files.IMAGE_SIDE
    assert not stored.getexif() and b"Geheime camera" not in data
    assert max(Image.open(io.BytesIO(thumb)).size) == files.THUMB_SIDE


def test_a_pdf_named_like_a_web_page_downloads_as_pdf(client, organiser, edition):
    task = Task.objects.create(edition=edition, title="Taak")
    evil = SimpleUploadedFile('x".html\r\nX-Kwaad: 1', b"%PDF-<script>alert(1)</script>")
    client.post(reverse("festival_attachment_add", args=[task.pk]), {"files": [evil]})
    attachment = TaskAttachment.objects.get()
    response = client.get(reverse("festival_attachment", args=[attachment.pk]))
    disposition = response["Content-Disposition"]
    assert disposition.startswith("attachment;") and disposition.endswith('.pdf"')
    assert "\r" not in disposition and "\n" not in disposition and "X-Kwaad" not in response
    assert response["Content-Type"] == "application/pdf"
    assert response["X-Content-Type-Options"] == "nosniff"
    # De strikte Content-Security-Policy van het platform geldt ook hier.
    assert "script-src 'self'" in response["Content-Security-Policy"]


def test_attachments_per_task_are_capped(client, organiser, edition, monkeypatch):
    monkeypatch.setattr(files, "MAX_FILES_PER_OWNER", 3)
    task = Task.objects.create(edition=edition, title="Taak")
    url = reverse("festival_attachment_add", args=[task.pk])

    def pdfs(count):
        return [SimpleUploadedFile(f"{i}.pdf", b"%PDF-1") for i in range(count)]

    client.post(url, {"files": pdfs(2)})
    client.post(url, {"files": pdfs(2)})  # zou op 4 uitkomen: geweigerd, niets erbij
    assert task.attachments.count() == 2
    client.post(url, {"files": pdfs(1)})
    assert task.attachments.count() == 3
    client.post(url, {"files": pdfs(files.MAX_FILES_PER_UPLOAD + 1)})
    assert task.attachments.count() == 3


def test_steps_and_comments_are_capped(client, organiser, edition, monkeypatch):
    monkeypatch.setattr(limits, "MAX_STEPS_PER_TASK", 2)
    monkeypatch.setattr(limits, "MAX_COMMENTS_PER_TASK", 2)
    task = Task.objects.create(edition=edition, title="Taak")
    for i in range(4):
        client.post(reverse("festival_subtask_add", args=[task.pk]), {"title": f"Stap {i}"})
        client.post(reverse("festival_comment_add", args=[task.pk]), {"text": f"Reactie {i}"})
    assert task.subtasks.count() == 2
    assert task.events.filter(kind="reactie").count() == 2


def test_long_texts_are_refused_on_the_server(client, organiser, edition):
    too_long = "x" * (limits.MAX_TEXT + 1)
    client.post(reverse("festival_tasks"), {"title": "Taak", "priority": "normaal", "description": too_long})
    client.post(
        reverse("festival_decisions"),
        {"title": "Besluit", "text": too_long, "decided_on": "2026-11-28"},
    )
    assert not Task.objects.exists() and not Decision.objects.exists()


@override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_FESTIVAL_UPLOAD=2, RATE_LIMIT_FESTIVAL_WRITE=3)
def test_uploads_and_writes_are_rate_limited_per_account(client, organiser, edition):
    task = Task.objects.create(edition=edition, title="Taak")
    upload = reverse("festival_attachment_add", args=[task.pk])
    statuses = [
        client.post(upload, {"files": [SimpleUploadedFile("a.pdf", b"%PDF-1")]}).status_code
        for _ in range(4)
    ]
    assert statuses == [302, 302, 429, 429]
    comment = reverse("festival_comment_add", args=[task.pk])
    statuses = [client.post(comment, {"text": "hoi"}).status_code for _ in range(5)]
    assert statuses == [302, 302, 302, 429, 429]
    assert task.attachments.count() == 2 and task.events.filter(kind="reactie").count() == 3


# --- Spoor in het auditlog ---------------------------------------------------


def test_deleting_and_rewriting_leaves_a_trail(client, organiser, edition):
    decision = Decision.objects.create(edition=edition, title="Bierprijs", text="Blijft 1,99")
    client.post(
        reverse("festival_decision_edit", args=[decision.pk]),
        {"title": "Bierprijs", "text": "Wordt 2,50", "decided_on": "2026-11-28"},
    )
    changed = AuditEvent.objects.get(action="festival.decision_updated")
    # De tekst zelf staat niet in het log (C6, december 2026), wel dat hij
    # veranderde: de vingerafdruk verschilt.
    assert changed.actor == organiser and changed.details["old"]["text"] != changed.details["new"]["text"]
    assert "1,99" not in str(changed.details) and "2,50" not in str(changed.details)
    client.post(reverse("festival_decision_delete", args=[decision.pk]))
    deleted = AuditEvent.objects.get(action="festival.decision_deleted")
    assert deleted.details["title"] == "Bierprijs" and "2,50" not in str(deleted.details)

    task = Task.objects.create(edition=edition, title="Weg ermee")
    client.post(reverse("festival_task_delete", args=[task.pk]))
    assert AuditEvent.objects.get(action="festival.task_deleted").details["title"] == "Weg ermee"


# --- Instellingen voor productie --------------------------------------------


def test_railway_refuses_to_start_with_the_development_key(monkeypatch):
    import importlib

    from django.core.exceptions import ImproperlyConfigured

    import feestbouwers.settings as project_settings

    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    monkeypatch.delenv("DJANGO_SECRET_KEY", raising=False)
    monkeypatch.delenv("DJANGO_SECRET_KEY_FILE", raising=False)
    try:
        with pytest.raises(ImproperlyConfigured):
            importlib.reload(project_settings)
        monkeypatch.setenv("DJANGO_SECRET_KEY", "een-echte-sleutel-voor-de-test")
        importlib.reload(project_settings)
    finally:
        monkeypatch.undo()
        importlib.reload(project_settings)


def test_the_festival_routes_are_all_covered_by_this_file():
    """Een nieuwe route zonder naam ontsnapt aan de toegangstests hierboven."""
    from festival import urls

    assert all(pattern.name for pattern in urls.urlpatterns)
    assert get_resolver().reverse_dict.getlist("start")
