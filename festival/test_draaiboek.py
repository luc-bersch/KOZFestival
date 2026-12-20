"""Het draaiboek: per dag wat er wanneer gebeurt, met de optredens ertussen."""

from datetime import date, datetime, time, timedelta

import pytest
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from festival import limits, views_runsheet, views_start
from festival.conftest import give, make_user
from festival.models import Act, Edition, EventDay, RunItem
from festival.views_runsheet import clock_key, festival_now, mark_states, pick_day, rows_for
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

SATURDAY = date(2027, 5, 8)


@pytest.fixture
def day(edition):
    return EventDay.objects.create(edition=edition, name="Zaterdag", date=SATURDAY, kind="show")


def row(day, start, title, **extra):
    return RunItem.objects.create(
        edition=day.edition, event_day=day, start_time=start, title=title, **extra
    )


def sheet(client, day=None, extra=""):
    url = reverse("festival_runsheet") + (f"?dag={day.pk}{extra}" if day else "")
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def at(monkeypatch, moment_day, hour, minute=0):
    """Doet alsof het dit tijdstip op de festivaldag is."""
    now = (moment_day, clock_key(time(hour, minute)))
    monkeypatch.setattr(views_runsheet, "festival_now", lambda: now)
    monkeypatch.setattr(views_start, "festival_now", lambda: now)


def test_the_festival_day_runs_past_midnight():
    assert clock_key(time(5, 0)) == 0
    assert clock_key(time(23, 0)) < clock_key(time(1, 0)) < clock_key(time(4, 59))
    zone = timezone.get_current_timezone()
    assert festival_now(datetime(2027, 5, 9, 1, 30, tzinfo=zone)) == (SATURDAY, clock_key(time(1, 30)))
    assert festival_now(datetime(2027, 5, 8, 14, 0, tzinfo=zone))[0] == SATURDAY


def test_organiser_builds_the_day(client, organiser, edition, day):
    url = reverse("festival_runsheet") + f"?dag={day.pk}"
    assert "Nog geen draaiboek voor Zaterdag" in sheet(client, day)
    for start, end, title in (
        ("23:30", "", "Laatste ronde"),
        ("13:00", "13:30", " Terrein open "),
        ("01:00", "", "Terrein leeg"),
    ):
        response = client.post(
            url,
            {"event_day": day.pk, "start_time": start, "end_time": end, "title": title,
             "location": "Entree", "owner": organiser.pk},
        )
        assert response.status_code == 302
    item = RunItem.objects.get(title="Terrein open")
    assert (item.edition, item.created_by, item.owner, item.end_time) == (
        edition, organiser, organiser, time(13, 30)
    )
    # Zonder tijd of zonder titel komt er niets bij.
    client.post(url, {"event_day": day.pk, "start_time": "", "title": "Zonder tijd"})
    client.post(url, {"event_day": day.pk, "start_time": "10:00", "title": "   "})
    assert RunItem.objects.count() == 3

    Act.objects.create(
        edition=edition, name="De Dijk", event_day=day, stage="Mainstage",
        arrival_time=time(18, 0), start_time=time(21, 30), end_time=time(22, 45),
    )
    assert [r.title for r in rows_for(day)] == [
        "Terrein open", "Aankomst De Dijk", "De Dijk", "Laatste ronde", "Terrein leeg",
    ]
    html = sheet(client, day)
    assert html.index("Terrein open") < html.index("Aankomst De Dijk") < html.index("Terrein leeg")
    assert "13:30" in html and "Mainstage" in html and "0 van 3 gedaan" in html
    act = Act.objects.get()
    assert f'href="{reverse("festival_act", args=[act.pk])}"' in html
    # Geen streep "Nu" op een andere dag dan vandaag.
    assert 'id="nu"' not in html


def test_ticking_off(client, organiser, day):
    item = row(day, time(13, 0), "Terrein open")
    url = reverse("festival_run_item_toggle", args=[item.pk])
    response = client.post(url)
    item.refresh_from_db()
    assert response["Location"] == f"{reverse('festival_runsheet')}?dag={day.pk}#regel-{item.pk}"
    assert item.done and item.done_by == organiser and item.done_at
    assert "1 van 1 gedaan" in sheet(client, day) and "Gedaan: Orga" in sheet(client, day)

    response = client.post(url, {"wie": "mij"})
    item.refresh_from_db()
    assert "wie=mij" in response["Location"]
    assert not item.done and item.done_by is None and item.done_at is None


def test_now_marker_on_the_day_itself(client, organiser, day, monkeypatch):
    row(day, time(13, 0), "Terrein open", end_time=time(13, 30))
    row(day, time(14, 0), "Eerste band")
    row(day, time(16, 0), "Wisseling bar")
    row(day, time(1, 0), "Terrein leeg")
    rows = rows_for(day)
    mark_states(rows, clock_key(time(15, 0)))
    assert [(r.title, r.state, r.marker) for r in rows] == [
        ("Terrein open", "voorbij", False),
        ("Eerste band", "nu", True),  # zonder eindtijd: loopt tot de volgende begint
        ("Wisseling bar", "straks", False),
        ("Terrein leeg", "straks", False),
    ]

    at(monkeypatch, SATURDAY, 15, 0)
    html = sheet(client)  # zonder ?dag: vandaag
    assert html.count('id="nu"') == 1 and "Naar nu" in html
    assert html.index("Terrein open") < html.index('id="nu"') < html.index("Eerste band")
    assert "is-nu" in html and "is-voorbij" in html

    at(monkeypatch, SATURDAY, 2, 0)  # diep in de nacht: alles is geweest
    html = sheet(client, day)
    assert html.count('id="nu"') == 1 and html.index("Terrein leeg") < html.index('id="nu"')


def test_which_day_opens(edition):
    build = EventDay.objects.create(edition=edition, name="Opbouw", date=date(2027, 5, 3), kind="opbouw")
    friday = EventDay.objects.create(edition=edition, name="Vrijdag", date=date(2027, 5, 7), kind="show")
    saturday = EventDay.objects.create(edition=edition, name="Zaterdag", date=SATURDAY, kind="show")
    days = [build, friday, saturday]
    assert pick_day(days, "", date(2027, 1, 1)) == friday  # eerstvolgende showdag
    assert pick_day(days, "", date(2027, 5, 3)) == build  # vandaag gaat voor
    assert pick_day(days, "", SATURDAY) == saturday
    assert pick_day(days, "", date(2027, 6, 1)) == friday  # alles geweest: eerste showdag
    assert pick_day(days, str(saturday.pk), date(2027, 1, 1)) == saturday
    assert pick_day(days, "onzin", date(2027, 5, 7)) == friday
    assert pick_day([], "", SATURDAY) is None


def test_no_days_yet(client, organiser, edition):
    html = sheet(client)
    assert "Er zijn nog geen dagen" in html and "Regel toevoegen" not in html
    assert client.post(reverse("festival_runsheet"), {"title": "X", "start_time": "10:00"}).status_code == 200
    assert not RunItem.objects.exists()


def test_mine_filter(client, organiser, day):
    other = make_user("anders")
    give(other)
    row(day, time(13, 0), "Kassa openen", owner=organiser)
    row(day, time(14, 0), "Geluid testen", owner=other)
    html = sheet(client, day, "&wie=mij")
    assert "Kassa openen" in html and "Geluid testen" not in html
    RunItem.objects.filter(owner=organiser).delete()
    assert "niets op jouw naam" in sheet(client, day, "&wie=mij")


def test_edit_move_and_delete(client, organiser, edition, day):
    sunday = EventDay.objects.create(edition=edition, name="Zondag", date=date(2027, 5, 9), kind="show")
    item = row(day, time(13, 0), "Terrein open")
    edit = reverse("festival_run_item_edit", args=[item.pk])
    assert "Terrein open" in client.get(edit).content.decode()
    response = client.post(
        edit, {"event_day": sunday.pk, "start_time": "12:00", "title": "Terrein open", "note": "Kassa eerst"}
    )
    item.refresh_from_db()
    assert response["Location"] == f"{reverse('festival_runsheet')}?dag={sunday.pk}#regel-{item.pk}"
    assert (item.event_day, item.start_time, item.note) == (sunday, time(12, 0), "Kassa eerst")

    # Een dag van een andere editie is geen keuze.
    elsewhere = EventDay.objects.create(
        edition=Edition.objects.create(name="KOZ 2026"), name="Zaterdag", date=date(2026, 5, 16)
    )
    client.post(edit, {"event_day": elsewhere.pk, "start_time": "12:00", "title": "Terrein open"})
    item.refresh_from_db()
    assert item.event_day == sunday

    response = client.post(reverse("festival_run_item_delete", args=[item.pk]))
    assert response["Location"].endswith(f"?dag={sunday.pk}") and not RunItem.objects.exists()


def test_only_the_organisation(client, day):
    item = row(day, time(13, 0), "Terrein open")
    host = make_user("gastvrouw")
    give(host, "bands")
    builder = make_user("bouwer")
    give(builder, "opbouw")
    for user in (host, builder, make_user("vrijwilliger")):
        client.force_login(user)
        assert client.get(reverse("festival_runsheet")).status_code == 403
        assert client.get(reverse("festival_run_item_edit", args=[item.pk])).status_code == 403
        for name, pk in (
            ("festival_run_item_toggle", item.pk),
            ("festival_run_item_delete", item.pk),
            ("festival_run_copy", day.pk),
        ):
            assert client.post(reverse(name, args=[pk])).status_code == 403, name
        assert reverse("festival_runsheet") not in client.get(reverse("start")).content.decode()
    item.refresh_from_db()
    assert not item.done


def test_state_only_changes_through_post(client, organiser, day):
    item = row(day, time(13, 0), "Terrein open")
    for name, pk in (
        ("festival_run_item_toggle", item.pk),
        ("festival_run_item_delete", item.pk),
        ("festival_run_copy", day.pk),
    ):
        assert client.get(reverse(name, args=[pk])).status_code == 405, name
    item.refresh_from_db()
    assert not item.done


def test_take_over_last_years_day(client, organiser, day):
    old = Edition.objects.create(name="KOZ 2026")
    old_day = EventDay.objects.create(edition=old, name="zaterdag", date=date(2026, 5, 16), kind="show")
    RunItem.objects.create(
        edition=old, event_day=old_day, start_time=time(13, 0), end_time=time(13, 30),
        title="Terrein open", location="Entree", owner=organiser, note="Kassa eerst",
        done=True, done_by=organiser, done_at=timezone.now(),
    )
    RunItem.objects.create(edition=old, event_day=old_day, start_time=time(23, 30), title="Laatste ronde")
    assert "Overnemen" in sheet(client, day) and "KOZ 2026" in sheet(client, day)

    copy = reverse("festival_run_copy", args=[day.pk])
    client.post(copy)
    copied = RunItem.objects.filter(event_day=day)
    assert list(copied.values_list("title", "location", "note", "done")) == [
        ("Terrein open", "Entree", "Kassa eerst", False),
        ("Laatste ronde", "", "", False),
    ]
    assert all(item.edition == day.edition and item.created_by == organiser for item in copied)
    assert copied.first().owner == organiser and copied.first().done_by is None

    # Niet nog eens, en het aanbod is weg zodra de dag eigen regels heeft.
    client.post(copy)
    assert copied.count() == 2 and RunItem.objects.filter(event_day=old_day).count() == 2
    assert "Overnemen" not in sheet(client, day)


def test_text_is_escaped(client, organiser, day, monkeypatch):
    evil = '<script>alert("x")</script>'
    row(day, time(13, 0), evil, location=evil, note=evil)
    Act.objects.create(edition=day.edition, name=evil, stage=evil, event_day=day, start_time=time(20, 0))
    at(monkeypatch, SATURDAY, 12, 0)
    for url in (reverse("start"), reverse("festival_runsheet")):
        html = client.get(url).content.decode()
        assert "<script>alert" not in html and "&lt;script&gt;" in html, url


def test_rows_are_capped(client, organiser, day, monkeypatch):
    monkeypatch.setattr(limits, "MAX_RUN_ITEMS_PER_DAY", 2)
    url = reverse("festival_runsheet") + f"?dag={day.pk}"
    for i in range(4):
        client.post(url, {"event_day": day.pk, "start_time": "10:00", "title": f"Regel {i}"})
    assert RunItem.objects.count() == 2


def test_ticking_is_rate_limited_per_account(client, organiser, day):
    item = row(day, time(13, 0), "Terrein open")
    with override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_FESTIVAL_WRITE=2):
        statuses = [
            client.post(reverse("festival_run_item_toggle", args=[item.pk])).status_code
            for _ in range(4)
        ]
    assert statuses == [302, 302, 429, 429]


def test_start_screen_on_the_day(client, organiser, day, monkeypatch):
    row(day, time(13, 0), "Terrein open", end_time=time(13, 30))
    row(day, time(16, 0), "Wisseling bar", location="Bar 1", owner=organiser)
    html = client.get(reverse("start")).content.decode()
    assert "Draaiboek vandaag" not in html  # het is nog geen festival
    assert f'href="{reverse("festival_runsheet")}"' in html

    at(monkeypatch, SATURDAY, 15, 0)
    html = client.get(reverse("start")).content.decode()
    block = html.split("Draaiboek vandaag", 1)[1].split("</section>", 1)[0]
    assert "Wisseling bar" in block and "Bar 1" in block and "Terrein open" not in block

    at(monkeypatch, SATURDAY, 23, 0)
    assert "Het draaiboek van vandaag is rond" in client.get(reverse("start")).content.decode()
    at(monkeypatch, SATURDAY + timedelta(days=1), 12, 0)
    assert "Draaiboek vandaag" not in client.get(reverse("start")).content.decode()


def test_tab_and_navigation(client, organiser, day):
    html = sheet(client, day)
    tabs = html.split('<nav class="tabs"', 1)[1].split("</nav>", 1)[0]
    assert f'href="{reverse("festival_runsheet")}" aria-current="page"' in tabs


def test_deleting_a_day_takes_its_run_sheet_along(client, admin, day):
    row(day, time(13, 0), "Terrein open")
    row(day, time(14, 0), "Eerste band")
    assert "Het draaiboek van deze dag verdwijnt" in client.get(
        reverse("festival_day_edit", args=[day.pk])
    ).content.decode()
    client.post(reverse("festival_day_delete", args=[day.pk]))
    assert not RunItem.objects.exists()
    assert AuditEvent.objects.get(action="festival.day_deleted").details["run_items"] == 2


def test_showdagen_splits_the_day_in_programme_and_shots(client, organiser, edition, day):
    client.force_login(organiser)
    row(day, time(12, 0), "Poort open")
    row(day, time(15, 0), "Springkussen open", kind="programma")
    row(day, time(22, 0), "Confetti bij de finale", kind="shot")
    Act.objects.create(
        edition=edition, event_day=day, name="Queen Tribute",
        start_time=time(21, 0), arrival_time=time(18, 0),
    )

    # Het draaiboek houdt alles, met erbij wat voor regel het is.
    everything = sheet(client, day)
    for text in ("Poort open", "Springkussen open", "Confetti bij de finale", "Aankomst Queen Tribute"):
        assert text in everything
    assert '<span class="tag neutral">Shot</span>' in everything

    programme = sheet(client, day, "&soort=programma")
    assert "Springkussen open" in programme and "Queen Tribute" in programme
    for text in ("Poort open", "Confetti", "Aankomst Queen Tribute"):
        assert text not in programme
    assert "<h1 class=\"top-bar-title\">Programma</h1>" in programme

    shots = sheet(client, day, "&soort=shots")
    assert "Confetti bij de finale" in shots and "data-print" in shots
    for text in ("Poort open", "Springkussen open", "Queen Tribute"):
        assert text not in shots
    # De dagknoppen blijven op hetzelfde tabblad.
    assert f"?dag={day.pk}&amp;soort=shots" in shots or f"?dag={day.pk}&soort=shots" in shots

    # Een nieuwe regel krijgt de soort van het tabblad en komt daar terug.
    url = reverse("festival_runsheet") + f"?dag={day.pk}&soort=shots"
    assert 'value="shot" selected' in client.get(url).content.decode()
    response = client.post(
        url, {"event_day": day.pk, "kind": "shot", "start_time": "23:00", "title": "Vuurwerk"}
    )
    assert response.status_code == 302 and "soort=shots" in response.url
    assert RunItem.objects.get(title="Vuurwerk").kind == "shot"
    # Een onbekende soort is gewoon het draaiboek.
    assert "Poort open" in sheet(client, day, "&soort=iets")


def test_you_stay_on_the_tab_you_were_on(client, organiser, day):
    client.force_login(organiser)
    shot = row(day, time(22, 0), "Confetti", kind="shot", owner=organiser)
    edit = reverse("festival_run_item_edit", args=[shot.pk])
    data = {"event_day": day.pk, "kind": "shot", "start_time": "22:05", "title": "Confetti"}
    # Vanuit het draaiboek blijf je in het draaiboek, met het filter erbij.
    assert "soort" not in client.post(edit + "?wie=mij", data).url
    assert "wie=mij" in client.post(edit + "?wie=mij", data).url
    assert "soort=shots" in client.post(edit + "?soort=shots", data).url
    # Wordt het een gewone regel, dan staat hij niet meer bij de shots.
    assert "soort" not in client.post(edit + "?soort=shots", {**data, "kind": "draaiboek"}).url
    page = client.get(edit + "?soort=programma&wie=mij").content.decode()
    assert f"?dag={day.pk}&amp;soort=programma&amp;wie=mij" in page
    response = client.post(
        reverse("festival_run_item_delete", args=[shot.pk]), {"soort": "programma", "wie": "mij"}
    )
    assert "soort" not in response.url and "wie=mij" in response.url


def test_taking_over_keeps_the_kind(client, organiser, day):
    client.force_login(organiser)
    old = Edition.objects.create(name="KOZ 2026")
    before = EventDay.objects.create(edition=old, name="Zaterdag", date=date(2026, 5, 9), kind="show")
    RunItem.objects.create(edition=old, event_day=before, start_time=time(22, 0), title="Confetti", kind="shot")
    client.post(reverse("festival_run_copy", args=[day.pk]))
    assert RunItem.objects.get(event_day=day).kind == "shot"


def test_without_backstage_the_parts_are_still_one_tap_away(client, organiser, day):
    client.force_login(organiser)
    html = sheet(client, day, "&soort=iets")
    parts = html.split('aria-label="Onderdeel van de showdagen"', 1)[1].split("</div>", 1)[0]
    assert "soort=programma" in parts and "soort=shots" in parts
    assert f'href="{reverse("festival_runsheet")}" aria-current="true"' in parts

