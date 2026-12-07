"""Tests bij de code- en beveiligingsreview van 28 november 2026.

Elke test hoort bij een fout of risico dat de review vond en dat de bestaande
tests misten: gelijktijdig afvinken, dagen die achteraf veranderen, de nacht
na een showdag, opslaan met een gekoppeld account, kapotte uploads, en de
grenzen die voorkomen dat één account de app kan vullen.
"""

import io
from datetime import date, time, timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from PIL import Image

from festival import allowance, files, limits, middleware, rollover, views_runsheet, views_start
from festival.conftest import give, make_user
from festival.models import (
    Act,
    AllowanceLimits,
    BuildItem,
    BuildList,
    Contact,
    Decision,
    Edition,
    EventDay,
    ModuleAccess,
    RunItem,
    Subtask,
    Task,
    TaskAttachment,
    TaskEvent,
)
from festival.views_runsheet import clock_key
from uren.models import CreditRule, User

pytestmark = pytest.mark.django_db

SATURDAY = date(2027, 5, 8)


@pytest.fixture
def day(edition):
    return EventDay.objects.create(edition=edition, name="Zaterdag", date=SATURDAY, kind="show")


def at(monkeypatch, moment_day, hour, minute=0):
    now = (moment_day, clock_key(time(hour, minute)))
    monkeypatch.setattr(views_runsheet, "festival_now", lambda: now)
    monkeypatch.setattr(views_start, "festival_now", lambda: now)


def second_client(module="organisatie"):
    other = make_user("tweede")
    give(other, module)
    client = Client()
    client.force_login(other)
    return client, other


# --- Afvinken: de bedoelde stand, niet "omklappen" ---------------------------


def test_two_people_ticking_the_same_row_leaves_it_ticked(client, organiser, edition, day):
    """Beide schermen tonen de regel als open; beiden tikken hem af. De tweede
    tik mag het vinkje van de eerste niet weghalen."""
    other_client, _ = second_client()
    build_list = BuildList.objects.create(edition=edition, title="Entree")
    build_item = BuildItem.objects.create(build_list=build_list, text="Hekken")
    task = Task.objects.create(edition=edition, title="Taak")
    step = Subtask.objects.create(task=task, title="Stap")
    run_item = RunItem.objects.create(edition=edition, event_day=day, start_time=time(13), title="Open")
    act = Act.objects.create(edition=edition, name="Band")
    rider = Task.objects.create(edition=edition, act=act, title="Handdoeken")

    cases = (
        (reverse("festival_build_item_toggle", args=[build_item.pk]), build_item, "done"),
        (reverse("festival_subtask_toggle", args=[step.pk]), step, "done"),
        (reverse("festival_run_item_toggle", args=[run_item.pk]), run_item, "done"),
    )
    # De twee vinkjes van een riderregel (een taak): ook daar wint de eerste.
    for name, status in (("festival_rider_item_arranged", "bezig"), ("festival_rider_item_ready", "klaar")):
        url = reverse(name, args=[rider.pk])
        assert client.post(url, {"done": "1"}).status_code == 302
        assert other_client.post(url, {"done": "1"}).status_code == 302
        rider.refresh_from_db()
        assert rider.status == status, url
    assert rider.completed_by == organiser
    for url, item, field in cases:
        assert client.post(url, {"done": "1"}).status_code == 302
        assert other_client.post(url, {"done": "1"}).status_code == 302
        item.refresh_from_db()
        assert getattr(item, field) is True, url
        assert getattr(item, f"{field}_by") == organiser, url  # de eerste blijft staan

        # Weghalen werkt net zo, ook dubbel.
        client.post(url, {"done": "0"})
        other_client.post(url, {"done": "0"})
        item.refresh_from_db()
        assert getattr(item, field) is False, url

    # Het logboek van de taak kreeg geen regels voor tikken die niets deden.
    assert TaskEvent.objects.filter(task=task).count() == 2


def test_the_page_sends_the_state_it_wants(client, organiser, edition):
    build_list = BuildList.objects.create(edition=edition, title="Entree")
    BuildItem.objects.create(build_list=build_list, text="Hekken")
    BuildItem.objects.create(build_list=build_list, text="Kassa", done=True)
    html = client.get(reverse("festival_build_list", args=[build_list.pk])).content.decode()
    assert html.count('name="done" value="1"') == 1 and html.count('name="done" value="0"') == 1


def test_a_form_without_the_wanted_state_still_toggles(client, organiser, edition):
    build_list = BuildList.objects.create(edition=edition, title="Entree")
    item = BuildItem.objects.create(build_list=build_list, text="Hekken")
    url = reverse("festival_build_item_toggle", args=[item.pk])
    client.post(url)
    item.refresh_from_db()
    assert item.done
    client.post(url)
    item.refresh_from_db()
    assert not item.done


# --- Jaarlijkse taken als de dagen veranderen --------------------------------


@pytest.fixture
def carried(edition):
    """Een jaarlijkse taak, 16 dagen voor de eerste showdag (vrijdag 7 mei
    2027), overgenomen naar een nieuwe editie zonder dagen."""
    EventDay.objects.create(edition=edition, name="Vrijdag", date=date(2027, 5, 7), kind="show")
    source = Task.objects.create(
        edition=edition, title="Hekken bestellen", yearly=True, due_date=date(2027, 4, 21)
    )
    Edition.objects.update(is_current=False)
    new = Edition.objects.create(name="KOZ 2028", is_current=True)
    rollover.copy_yearly_tasks(new)
    return source, Task.objects.get(edition=new)


def test_show_days_added_in_reverse_order(client, admin, carried):
    _, copy = carried
    assert copy.due_date == date(2028, 4, 21) and copy.due_shift_pending
    setup = reverse("festival_setup")
    client.post(setup, {"action": "day", "dag-name": "Zaterdag", "dag-date": "2028-05-27", "dag-kind": "show"})
    client.post(setup, {"action": "day", "dag-name": "Vrijdag", "dag-date": "2028-05-26", "dag-kind": "show"})
    copy.refresh_from_db()
    # 16 dagen voor vrijdag 26 mei, niet voor de zaterdag die eerst werd ingevoerd.
    assert copy.due_date == date(2028, 5, 10) and not copy.due_shift_pending


def test_correcting_or_deleting_a_show_day_moves_the_deadline(client, admin, carried):
    _, copy = carried
    new = copy.edition
    friday = EventDay.objects.create(edition=new, name="Vrijdag", date=date(2028, 6, 26), kind="show")
    rollover.day_added(friday)
    copy.refresh_from_db()
    assert copy.due_date == date(2028, 6, 10)

    # Tikfout in de datum verbeterd.
    client.post(
        reverse("festival_day_edit", args=[friday.pk]),
        {"name": "Vrijdag", "date": "2028-05-26", "kind": "show"},
    )
    copy.refresh_from_db()
    assert copy.due_date == date(2028, 5, 10)

    # Dag weg: terug naar voorlopig een jaar verder.
    client.post(reverse("festival_day_delete", args=[friday.pk]))
    copy.refresh_from_db()
    assert copy.due_date == date(2028, 4, 21) and copy.due_shift_pending


def test_a_deadline_someone_changed_is_left_alone(client, admin, carried):
    _, copy = carried
    client.post(
        reverse("festival_task_edit", args=[copy.pk]),
        {"title": copy.title, "priority": copy.priority, "due_date": "2028-03-01"},
    )
    rollover.day_added(
        EventDay.objects.create(edition=copy.edition, name="Vrijdag", date=date(2028, 5, 26), kind="show")
    )
    copy.refresh_from_db()
    assert copy.due_date == date(2028, 3, 1) and not copy.due_shift_pending


def test_a_deleted_copy_does_not_come_back(client, carried, organiser, edition):
    source, copy = carried
    BuildList.objects.create(edition=edition, title="Entree", yearly=True)
    rollover.copy_yearly(copy.edition, organiser)
    assert rollover.pending_yearly_count(copy.edition) == 0

    client.post(reverse("festival_task_delete", args=[copy.pk]))
    BuildList.objects.filter(edition=copy.edition).delete()
    assert rollover.pending_yearly_count(copy.edition) == 0
    assert rollover.copy_yearly(copy.edition, organiser).total == 0
    source.refresh_from_db()
    assert source.carried_over


# --- Vergoeding: een afbraakdag die verschuift -------------------------------


def test_a_moved_teardown_day_takes_its_fixed_amount_along(edition):
    row = AllowanceLimits.objects.get(year=2026)
    sunday = EventDay.objects.create(edition=edition, name="Afbraak", date=date(2027, 5, 9), kind="afbraak")
    allowance.apply(row)
    kind = allowance.credit_type()

    def active_days():
        return sorted(
            CreditRule.objects.filter(
                credit_type=kind, active=True, hours_special_day__isnull=False
            ).values_list("hours_special_day__key", flat=True)
        )

    assert active_days() == ["afbraak_20270509"]
    sunday.date = date(2027, 5, 10)
    sunday.save()
    state = allowance.status()
    assert len(state["stale_rules"]) == 1 and len(state["missing_days"]) == 1

    changes = allowance.apply(row)
    assert any("uitgezet" in change for change in changes)
    assert active_days() == ["afbraak_20270510"]
    state = allowance.status()
    assert not state["stale_rules"] and not state["missing_days"]
    assert allowance.apply(row) == []  # herhalen verandert niets


# --- Na middernacht ----------------------------------------------------------


def test_bands_follow_the_festival_day_after_midnight(client, organiser, edition, day, monkeypatch):
    Act.objects.create(edition=edition, name="Nachtact", event_day=day, start_time=time(0, 30))
    Act.objects.create(edition=edition, name="Avondact", event_day=day, start_time=time(23, 0))
    Act.objects.create(edition=edition, name="Middagact", event_day=day, start_time=time(15, 0))
    html = client.get(reverse("festival_acts")).content.decode()
    assert html.index("Middagact") < html.index("Avondact") < html.index("Nachtact")

    # Zondag 00:05: het is nog de festivaldag van zaterdag.
    at(monkeypatch, SATURDAY, 0, 5)
    block = client.get(reverse("start")).content.decode().split("Alle bands", 1)[1].split("</section>", 1)[0]
    assert "Nachtact" in block and "Avondact" in block


def test_now_marker_follows_my_rows(client, organiser, day, monkeypatch):
    def row(start, title, owner=None):
        return RunItem.objects.create(
            edition=day.edition, event_day=day, start_time=start, title=title, owner=owner
        )

    row(time(12), "Mijn eerste", organiser)
    row(time(14), "Van een ander")
    row(time(16), "Mijn tweede", organiser)
    at(monkeypatch, SATURDAY, 15, 0)  # mijn eerste is voorbij, die van een ander loopt
    html = client.get(reverse("festival_runsheet") + f"?dag={day.pk}&wie=mij").content.decode()
    assert "Van een ander" not in html and "Naar nu" in html
    assert html.count('id="nu"') == 1
    assert html.index("Mijn eerste") < html.index('id="nu"') < html.index("Mijn tweede")

    at(monkeypatch, SATURDAY, 23, 0)
    html = client.get(reverse("festival_runsheet") + f"?dag={day.pk}&wie=mij").content.decode()
    assert html.count('id="nu"') == 1 and html.index("Mijn tweede") < html.index('id="nu"')


# --- Opslaan met een gekoppeld account ---------------------------------------


def test_saving_keeps_someone_who_lost_the_module(client, organiser, edition, day):
    gone = make_user("vertrokken")
    task = Task.objects.create(edition=edition, title="Taak", assignee=gone)
    build_list = BuildList.objects.create(edition=edition, title="Lijst", lead=gone)
    act = Act.objects.create(edition=edition, name="Band", host=gone)
    item = RunItem.objects.create(edition=edition, event_day=day, start_time=time(12), title="Regel", owner=gone)
    contact = Contact.objects.create(name="Contact", owner=gone)
    posts = (
        ("festival_task_edit", task, {"title": "Taak 2", "priority": "normaal", "assignee": gone.pk}, "assignee"),
        ("festival_build_list_edit", build_list, {"title": "Lijst 2", "lead": gone.pk}, "lead"),
        ("festival_act_edit", act, {"name": "Band 2", "host": gone.pk}, "host"),
        (
            "festival_run_item_edit",
            item,
            {"event_day": day.pk, "start_time": "12:00", "title": "Regel 2", "owner": gone.pk},
            "owner",
        ),
        ("festival_contact_edit", contact, {"name": "Contact 2", "kind": "overig", "owner": gone.pk}, "owner"),
    )
    for name, obj, data, field in posts:
        response = client.post(reverse(name, args=[obj.pk]), data)
        assert response.status_code == 302, (name, response.content.decode()[:300])
        obj.refresh_from_db()
        assert getattr(obj, field) == gone, name
        assert str(obj).endswith(" 2"), name


def test_a_band_phone_number_must_be_dialable(client, organiser, edition):
    act = Act.objects.create(edition=edition, name="Band")
    url = reverse("festival_act_edit", args=[act.pk])
    assert client.post(url, {"name": "Band", "contact_phone": "bel <na> 18u"}).status_code == 200
    client.post(url, {"name": "Band", "contact_phone": "06-12 34 56 78"})
    act.refresh_from_db()
    assert act.contact_phone_link == "0612345678"
    assert 'href="tel:0612345678"' in client.get(reverse("festival_act", args=[act.pk])).content.decode()


# --- Uploads -----------------------------------------------------------------


def _png():
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), "red").save(buffer, "PNG")
    return buffer.getvalue()


def test_a_broken_photo_gives_a_message_not_an_error_page(client, organiser, edition, monkeypatch):
    task = Task.objects.create(edition=edition, title="Taak")
    url = reverse("festival_attachment_add", args=[task.pk])
    whole = _png()
    for name, data in (
        ("afgekapt.png", whole[: len(whole) // 2]),
        ("rommel.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 200),
        ("tekst.png", b"gewoon tekst"),
    ):
        assert client.post(url, {"files": [SimpleUploadedFile(name, data)]}).status_code == 302, name
    assert not TaskAttachment.objects.exists()

    # Ook als het omzetten zelf stukloopt, met welke fout dan ook.
    def explode(image):
        raise IndexError("kapotte EXIF")

    monkeypatch.setattr(files, "_as_jpegs", explode)
    assert client.post(url, {"files": [SimpleUploadedFile("goed.png", whole)]}).status_code == 302
    assert not TaskAttachment.objects.exists()


def test_thumbnails_do_not_load_the_whole_photo(client, organiser, edition, django_assert_num_queries):
    task = Task.objects.create(edition=edition, title="Taak")
    client.post(
        reverse("festival_attachment_add", args=[task.pk]),
        {"files": [SimpleUploadedFile("foto.png", _png())]},
    )
    attachment = TaskAttachment.objects.get()
    fetched = files.fetch(TaskAttachment, attachment.pk, thumbnail=True)
    assert "data" in fetched.get_deferred_fields()
    response = client.get(reverse("festival_attachment_thumb", args=[attachment.pk]))
    assert response.status_code == 200 and response["Content-Type"] == "image/jpeg"
    assert client.get(reverse("festival_attachment", args=[attachment.pk])).status_code == 200


def test_pdf_download_name_is_safe(client, organiser, edition):
    task = Task.objects.create(edition=edition, title="Taak")
    client.post(
        reverse("festival_attachment_add", args=[task.pk]),
        {"files": [SimpleUploadedFile('ri"der\r\nX: 1 café.pdf', b"%PDF-1.4 x")]},
    )
    response = client.get(reverse("festival_attachment", args=[TaskAttachment.objects.get().pk]))
    header = response["Content-Disposition"]
    assert header.startswith("attachment") and "\n" not in header and '"der' not in header


def test_storage_has_a_ceiling(client, organiser, edition, monkeypatch):
    task = Task.objects.create(edition=edition, title="Taak")
    url = reverse("festival_attachment_add", args=[task.pk])
    client.post(url, {"files": [SimpleUploadedFile("a.pdf", b"%PDF-1.4 " + b"x" * 500)]})
    monkeypatch.setattr(limits, "MAX_STORED_BYTES", 400)
    client.post(url, {"files": [SimpleUploadedFile("b.pdf", b"%PDF-1.4 y")]})
    assert TaskAttachment.objects.count() == 1


# --- Grenzen -----------------------------------------------------------------


def test_every_write_counts_towards_the_limit(client, organiser, edition):
    """De limiet zit in de toegangscontrole zelf, dus ook op schermen die er
    eerder geen hadden: taken, besluiten, stappen."""
    task = Task.objects.create(edition=edition, title="Taak")
    step = Subtask.objects.create(task=task, title="Stap")
    urls = (
        (reverse("festival_tasks"), {"title": "Nieuw", "priority": "normaal"}),
        (reverse("festival_decisions"), {"title": "Besluit", "text": "Tekst", "decided_on": "2027-01-01"}),
        (reverse("festival_subtask_toggle", args=[step.pk]), {}),
        (reverse("festival_task_status", args=[task.pk]), {"status": "bezig"}),
    )
    with override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_FESTIVAL_WRITE=len(urls)):
        assert [client.post(url, data).status_code for url, data in urls] == [302] * len(urls)
        # De limiet is op; nu weigert elk van deze schermen.
        assert [client.post(url, data).status_code for url, data in urls] == [429] * len(urls)
    # Lezen telt niet mee.
    with override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_FESTIVAL_WRITE=1):
        assert [client.get(reverse("festival_tasks")).status_code for _ in range(3)] == [200] * 3


def test_lists_have_a_ceiling_per_edition(client, organiser, edition, monkeypatch):
    for name in ("MAX_TASKS_PER_EDITION", "MAX_DECISIONS_PER_EDITION", "MAX_ACTS_PER_EDITION", "MAX_BUILD_LISTS_PER_EDITION"):
        monkeypatch.setattr(limits, name, 1)
    for _ in range(3):
        client.post(reverse("festival_tasks"), {"title": "Taak", "priority": "normaal"})
        client.post(reverse("festival_decisions"), {"title": "Besluit", "text": "Tekst", "decided_on": "2027-01-01"})
        client.post(reverse("festival_acts"), {"name": "Band"})
        client.post(reverse("festival_build_lists"), {"title": "Lijst"})
    assert (Task.objects.count(), Decision.objects.count(), Act.objects.count(), BuildList.objects.count()) == (1, 1, 1, 1)


def test_oversized_requests_are_refused_before_they_are_read(client, organiser, edition):
    task = Task.objects.create(edition=edition, title="Taak")
    too_big = str(middleware.DEFAULT_LIMIT + 1)
    # Ook zonder account en zonder geldig formulier: de inhoud wordt niet gelezen.
    anonymous = Client()
    assert anonymous.post(reverse("login"), data=b"x", content_type="text/plain", CONTENT_LENGTH=too_big).status_code == 413
    assert client.post(reverse("festival_tasks"), data=b"x", content_type="text/plain", CONTENT_LENGTH=too_big).status_code == 413
    # Waar foto's binnenkomen mag het groter, tot de grens van één upload.
    upload = reverse("festival_attachment_add", args=[task.pk])
    assert middleware.limit_for(upload) == middleware.UPLOAD_LIMIT
    assert middleware.limit_for(reverse("festival_contact_import")) == middleware.DEFAULT_LIMIT
    assert middleware.limit_for("/bestaat/niet/") == middleware.DEFAULT_LIMIT
    response = client.post(upload, data=b"x", content_type="text/plain", CONTENT_LENGTH=str(middleware.UPLOAD_LIMIT + 1))
    assert response.status_code == 413


# --- Privacy: een account dat wordt verwijderd -------------------------------


def test_a_deleted_account_is_taken_out_of_everything_that_runs(client, organiser, edition, day):
    person = make_user("jan")
    person.full_name = "Jan Jansen"
    person.save()
    give(person)
    give(person, "opbouw")
    open_task = Task.objects.create(edition=edition, title="Open", assignee=person)
    done_task = Task.objects.create(edition=edition, title="Klaar", assignee=person, status="klaar")
    build_list = BuildList.objects.create(edition=edition, title="Lijst", lead=person)
    act = Act.objects.create(edition=edition, name="Band", host=person)
    item = RunItem.objects.create(edition=edition, event_day=day, start_time=time(12), title="Regel", owner=person)
    contact = Contact.objects.create(name="Contact", owner=person)
    log = TaskEvent.objects.create(task=open_task, kind="wijziging", text="Toegewezen aan Jan Jansen", actor=organiser)
    comment = TaskEvent.objects.create(task=open_task, kind="reactie", text="Jan Jansen belt morgen", actor=organiser)
    step = Subtask.objects.create(task=done_task, title="Stap", done=True, done_by=person)

    # Zoals de urenmodule een account verwijdert.
    person.full_name = f"Verwijderd account {person.pk}"
    person.username = f"verwijderd-{person.pk}"
    person.status = User.Status.DELETED
    person.is_active = False
    person.save()

    assert not ModuleAccess.objects.filter(user=person).exists()
    for obj, field in ((open_task, "assignee"), (build_list, "lead"), (act, "host"), (item, "owner"), (contact, "owner")):
        obj.refresh_from_db()
        assert getattr(obj, field) is None, field
    done_task.refresh_from_db()
    step.refresh_from_db()
    assert done_task.assignee == person and step.done_by == person  # wat gedaan is, blijft
    log.refresh_from_db()
    comment.refresh_from_db()
    assert log.text == "Toegewezen aan een verwijderd account"
    assert comment.text == "Jan Jansen belt morgen"  # andermans woorden blijven

    # Een gewone wijziging aan een account doet niets van dit alles.
    give(organiser, "bands")
    organiser.full_name = "Andere Naam"
    organiser.save()
    assert ModuleAccess.objects.filter(user=organiser).count() == 2


def test_reminders_only_for_the_current_edition(organiser, edition):
    from festival import notify

    old = Edition.objects.create(name="KOZ 2020", is_current=False)
    yesterday = date.today() - timedelta(days=1)
    Task.objects.create(edition=old, title="Oud", assignee=organiser, due_date=yesterday)
    current = Task.objects.create(edition=edition, title="Nu", assignee=organiser, due_date=yesterday)
    notify.send_reminders()
    assert Task.objects.get(title="Oud").reminded_late_for is None
    current.refresh_from_db()
    assert current.reminded_late_for == yesterday


# --- Beveiligingsstatus voor beheerders --------------------------------------


def test_setup_shows_what_the_owner_still_has_to_do(client, admin, monkeypatch):
    html = client.get(reverse("festival_setup")).content.decode()
    block = html.split('id="beveiliging"', 1)[1]
    assert "De app ziet jou nu als 127.0.0.1" in block
    assert "INITIAL_ADMIN_PASSWORD" not in block and "staan in de database" not in block

    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", "geheim-geheim-geheim")
    monkeypatch.setenv("KOZ_SECRETS_FROM_DATABASE", "DJANGO_SECRET_KEY,NFC_MASTER_KEY")
    block = client.get(reverse("festival_setup")).content.decode().split('id="beveiliging"', 1)[1]
    assert "INITIAL_ADMIN_PASSWORD staat nog" in block
    assert "DJANGO_SECRET_KEY en NFC_MASTER_KEY" in block
    assert "geheim-geheim-geheim" not in block  # de waarde zelf komt nooit op het scherm


def test_new_passwords_need_twelve_characters():
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        validate_password("Kort-w8woor")  # elf tekens
    validate_password("Lang-genoeg-w8woord")


# --- Het adres van de bezoeker achter de hoster ------------------------------


def _seen_ip(**meta):
    from django.http import HttpResponse
    from django.test import RequestFactory

    from uren.middleware import TrustedProxyHeadersMiddleware, request_ip

    request = RequestFactory().get("/", **meta)
    TrustedProxyHeadersMiddleware(lambda req: HttpResponse())(request)
    return request_ip(request)


@override_settings(
    TRUST_PROXY_HEADERS=True, TRUSTED_PROXY_IPS=["100.64.0.0/10"], CLIENT_IP_META="HTTP_X_REAL_IP"
)
def test_the_hosters_header_gives_the_visitors_address():
    """Op Railway staat in X-Forwarded-For als laatste het adres van hun eigen
    rand; het adres van de bezoeker staat in X-Real-IP."""
    edge = {"REMOTE_ADDR": "100.64.0.5", "HTTP_X_FORWARDED_FOR": "89.98.199.252, 152.233.12.242"}
    assert _seen_ip(**edge, HTTP_X_REAL_IP="89.98.199.252") == "89.98.199.252"
    assert _seen_ip(**edge, HTTP_X_REAL_IP=" 2001:db8::1 ") == "2001:db8::1"
    # Ontbreekt de kop of staat er onzin in, dan telt de keten zoals voorheen.
    assert _seen_ip(**edge) == "152.233.12.242"
    assert _seen_ip(**edge, HTTP_X_REAL_IP="<script>") == "152.233.12.242"
    # Wie niet via de hoster komt, kan zich geen adres aanmeten.
    assert _seen_ip(REMOTE_ADDR="198.51.100.20", HTTP_X_REAL_IP="203.0.113.77") == "198.51.100.20"


@override_settings(TRUST_PROXY_HEADERS=True, TRUSTED_PROXY_IPS=["172.18.0.0/16"], CLIENT_IP_META="")
def test_without_that_header_the_forwarded_chain_counts():
    """Op een eigen server achter nginx verandert er niets."""
    assert (
        _seen_ip(REMOTE_ADDR="172.18.0.1", HTTP_X_FORWARDED_FOR="vervalst, 203.0.113.10", HTTP_X_REAL_IP="1.2.3.4")
        == "203.0.113.10"
    )
