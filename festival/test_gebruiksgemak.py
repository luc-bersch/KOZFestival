"""Gebruiksgemak: het startscherm van Backstage, zoeken in de bands, een
rider regel na regel intikken en de sponsoren in Contacten."""

import pytest
from django.test import Client, override_settings
from django.urls import reverse

from festival.conftest import give, make_user
from festival.models import Act, Contact
from sponsoring.models import Deal, Relation

pytestmark = pytest.mark.django_db

START = "/organisatie/backstage/"
STAGE = "backstage.koz.test"
CREW = "crew.koz.test"


# --- Het startscherm van Backstage -------------------------------------------


def test_the_backstage_start_lists_every_part(client, organiser):
    html = client.get(START).content.decode()
    # In het scherm zelf, niet in het menu ernaast.
    main = html.split('<main', 1)[1]
    for name in ("sponsoring_home", "sponsoring_tickets", "festival_contacts", "festival_runsheet",
                 "festival_acts", "bezoekers_timetable", "festival_decisions", "festival_design"):
        assert f'href="{reverse(name)}"' in main, name
    assert f'href="{reverse("festival_setup")}"' not in main
    # Ingedeeld als het menu: wat bij elkaar hoort staat onder één regel.
    for name in ("festival_home", "festival_activities", "festival_meetings"):
        assert f'href="{reverse(name)}"' in main, name
    assert f'href="{reverse("festival_runsheet")}?soort=shots"' in main
    assert main.count('class="item-link"') == 8


def test_the_backstage_start_gives_an_admin_one_row_for_beheer(client):
    admin = make_user("baas", is_admin=True)
    give(admin)
    client.force_login(admin)
    main = client.get(START).content.decode().split("<main", 1)[1]
    for name in ("admin_dashboard", "festival_setup", "bezoekers_timetable"):
        assert f'href="{reverse(name)}"' in main, name
    assert main.count('class="item-link"') == 8


def test_the_backstage_start_follows_the_modules(client):
    host = make_user("gastvrouw")
    give(host, "bands")
    client.force_login(host)
    main = client.get(START).content.decode().split("<main", 1)[1]
    assert f'href="{reverse("festival_acts")}"' in main
    assert f'href="{reverse("sponsoring_home")}"' not in main

    client.force_login(make_user("vrijwilliger"))
    assert client.get(START).status_code == 403


def test_on_backstage_the_tabs_are_gone_and_start_is_home():
    from festival.test_backstage import enter

    with override_settings(CREW_HOST=CREW, BACKSTAGE_HOST=STAGE, ALLOWED_HOSTS=[CREW, STAGE]):
        crew, stage = Client(HTTP_HOST=CREW), Client(HTTP_HOST=STAGE)
        user = make_user("orga")
        give(user)
        crew.force_login(user)
        enter(crew, stage, START)
        response = stage.get(START)
        assert response.status_code == 200
        html = response.content.decode()
        assert '<nav class="tabs"' not in stage.get(reverse("festival_contacts")).content.decode()
    bar = html.split('<nav class="nav-bar"', 1)[1].split("</nav>", 1)[0]
    assert f'href="{START}"' in bar and "Crew" not in bar
    assert f'class="drawer-brand" href="{START}"' in html


def test_without_backstage_the_tabs_stay(client, organiser):
    assert '<nav class="tabs"' in client.get(reverse("festival_contacts")).content.decode()


# --- Bands -------------------------------------------------------------------


def test_bands_can_be_searched(client, organiser, edition):
    for name in ("De Dijk", "Abba Tribute", "Queen Forever", "Guus Meeuwis Tribute", "Kensington", "Racoon"):
        Act.objects.create(edition=edition, name=name)
    html = client.get(reverse("festival_acts")).content.decode()
    assert 'name="q"' in html and "Racoon" in html
    html = client.get(reverse("festival_acts"), {"q": "tribute"}).content.decode()
    assert "Abba Tribute" in html and "Guus Meeuwis Tribute" in html and "Racoon" not in html
    assert "Geen band gevonden" in client.get(reverse("festival_acts"), {"q": "zzz"}).content.decode()


def test_after_a_rider_row_you_are_back_at_the_form(client, organiser, edition):
    act = Act.objects.create(edition=edition, name="De Dijk")
    response = client.post(
        reverse("festival_rider_item_add", args=[act.pk]), {"text": "Krat bier", "kind": "eten"}
    )
    assert response.status_code == 302 and response["Location"].endswith("#toevoegen")
    assert act.tasks.count() == 1


# --- Contacten ---------------------------------------------------------------


def test_sponsors_of_this_edition_show_up_in_the_contacts(client, organiser, edition):
    bakery = Relation.objects.create(name="Bakkerij Jansen", contact_person="Jan", phone="06 12345678")
    Deal.objects.create(edition=edition, relation=bakery)
    lost = Relation.objects.create(name="Afhaker BV")
    Deal.objects.create(edition=edition, relation=lost, status=Deal.Status.LOST)
    Relation.objects.create(name="Alleen debiteur")  # staat in WeFact, is geen sponsor
    Contact.objects.create(name="Tentenbouwer", kind=Contact.Kind.SUPPLIER)

    html = client.get(reverse("festival_contacts")).content.decode()
    assert "Bakkerij Jansen" in html and "Uit Sponsoring" in html
    assert reverse("sponsoring_relation_edit", args=[bakery.pk]) in html
    assert 'href="tel:0612345678"' in html
    assert "Afhaker BV" not in html and "Alleen debiteur" not in html

    assert "Bakkerij Jansen" in client.get(reverse("festival_contacts"), {"soort": "sponsor"}).content.decode()
    assert "Bakkerij Jansen" not in client.get(reverse("festival_contacts"), {"soort": "leverancier"}).content.decode()
    assert "Bakkerij Jansen" in client.get(reverse("festival_contacts"), {"q": "jansen"}).content.decode()
    assert "Bakkerij Jansen" not in client.get(reverse("festival_contacts"), {"q": "tent"}).content.decode()


def test_a_sponsor_already_in_the_contacts_is_not_listed_twice(client, organiser, edition):
    bakery = Relation.objects.create(name="Bakkerij Jansen B.V.")
    Deal.objects.create(edition=edition, relation=bakery)
    Contact.objects.create(name="Bakkerij Jansen", kind=Contact.Kind.SPONSOR)
    html = client.get(reverse("festival_contacts")).content.decode()
    assert "Uit Sponsoring" not in html


# --- De rider laten uitlezen (festival/ai.py) --------------------------------


class Block:
    def __init__(self, **fields):
        self.__dict__.update(fields)


class FakeClaude:
    """Staat in voor de client van Anthropic: onthoudt de verzoeken en geeft
    de klaargezette antwoorden terug."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []
        self.beta = self
        self.messages = self

    def create(self, **request):
        self.requests.append(request)
        return self.answers.pop(0)


def answer(*blocks, stop_reason="end_turn"):
    return Block(content=list(blocks), stop_reason=stop_reason)


@pytest.fixture
def claude(monkeypatch, settings):
    from festival import ai

    settings.ANTHROPIC_API_KEY = "test-sleutel"

    def install(*answers):
        fake = FakeClaude(*answers)
        monkeypatch.setattr(ai, "_client", lambda: fake)
        return fake

    return install


def rider_answer(*items):
    import json

    return answer(Block(type="text", text=json.dumps({"items": list(items)})))


@pytest.fixture
def band(edition):
    from festival.models import ActAttachment

    act = Act.objects.create(edition=edition, name="De Dijk")
    ActAttachment.objects.create(act=act, kind="pdf", name="rider.pdf", data=b"%PDF-1.4 rider", size=14)
    ActAttachment.objects.create(act=act, kind="foto", name="plot.jpg", data=b"\xff\xd8 foto", size=7)
    return act


def test_the_rider_is_read_and_shown_as_a_proposal(client, organiser, band, claude):
    from uren.models import AuditEvent

    fake = claude(
        rider_answer(
            {"kind": "eten", "text": "Warme maaltijd", "amount": "6 personen", "note": "1 vegetarisch"},
            {"kind": "techniek", "text": "Drumriser 2x2 m", "amount": "", "note": ""},
            {"kind": "verzonnen", "text": "<b>Handdoeken</b>", "amount": "8", "note": ""},
            {"kind": "eten", "text": "", "amount": "", "note": ""},
        )
    )
    band.tasks.create(edition=band.edition, title="Drumriser 2x2 m", act=band)
    response = client.post(reverse("festival_rider_read", args=[band.pk]))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Warme maaltijd · 6 personen" in html and "1 vegetarisch" in html
    assert "&lt;b&gt;Handdoeken&lt;/b&gt;" in html and "<b>Handdoeken" not in html
    assert "Staat er al" in html and "3 regels gevonden in 2 bestanden" in html
    assert band.tasks.count() == 1  # nog niets opgeslagen

    request = fake.requests[0]
    kinds = [block["type"] for block in request["messages"][0]["content"]]
    assert kinds == ["document", "image", "text"]
    assert request["output_config"]["format"]["type"] == "json_schema"
    event = AuditEvent.objects.filter(action="festival.rider_read").latest("sequence")
    assert event.details == {"files": 2, "items": 3}


def test_only_ticked_proposals_become_rider_rows(client, organiser, band):
    response = client.post(
        reverse("festival_rider_import", args=[band.pk]),
        {
            "use": ["0", "2", "x", "9"],
            "kind-0": "eten", "text-0": "Warme maaltijd", "amount-0": "6 personen", "note-0": "1 vegetarisch",
            "kind-1": "eten", "text-1": "Niet aangevinkt", "amount-1": "", "note-1": "",
            "kind-2": "techniek", "text-2": "Drumriser", "amount-2": "", "note-2": "",
            "kind-9": "bestaat-niet", "text-9": "Ongeldige soort", "amount-9": "", "note-9": "",
        },
    )
    assert response.status_code == 302
    rows = {task.title: task for task in band.tasks.all()}
    assert set(rows) == {"Warme maaltijd · 6 personen", "Drumriser"}
    assert rows["Warme maaltijd · 6 personen"].rider_kind == "eten"
    assert rows["Warme maaltijd · 6 personen"].description == "1 vegetarisch"
    assert rows["Drumriser"].rider_kind == "techniek"


def test_reading_the_rider_is_for_the_organisation_and_needs_the_key(client, band, claude):
    host = make_user("gastvrouw")
    give(host, "bands")
    client.force_login(host)
    claude()  # elke aanroep zou hier stuklopen
    assert client.post(reverse("festival_rider_read", args=[band.pk])).status_code == 403
    assert client.post(reverse("festival_rider_import", args=[band.pk]), {"use": "0"}).status_code == 403
    assert "Rider uitlezen" not in client.get(reverse("festival_act", args=[band.pk])).content.decode()


def test_without_a_key_there_is_no_button_and_no_call(client, organiser, band):
    assert "Rider uitlezen" not in client.get(reverse("festival_act", args=[band.pk])).content.decode()
    response = client.post(reverse("festival_rider_read", args=[band.pk]))
    assert response.status_code == 302  # _no_real_ai bewaakt dat er niets is verstuurd


def test_reading_riders_is_limited_per_account(client, organiser, band, claude, settings):
    settings.RATE_LIMIT_ENABLED = True
    settings.RATE_LIMIT_AI_CALL = 1
    fake = claude(rider_answer({"kind": "eten", "text": "Water", "amount": "", "note": ""}))
    assert client.post(reverse("festival_rider_read", args=[band.pk])).status_code == 200
    response = client.post(reverse("festival_rider_read", args=[band.pk]), follow=True)
    assert "al vaak" in response.content.decode() and len(fake.requests) == 1


def test_a_failing_ai_service_gives_a_plain_sentence(client, organiser, band, claude):
    claude(answer(Block(type="text", text="geen json")))
    response = client.post(reverse("festival_rider_read", args=[band.pk]), follow=True)
    assert "geen bruikbaar antwoord" in response.content.decode()
    claude(answer(stop_reason="refusal"))
    response = client.post(reverse("festival_rider_read", args=[band.pk]), follow=True)
    assert "wilde dit niet verwerken" in response.content.decode()


def test_the_key_never_reaches_a_page_or_the_audit_log(client, organiser, band, claude):
    from uren.models import AuditEvent

    claude(rider_answer({"kind": "eten", "text": "Water", "amount": "", "note": ""}))
    html = client.post(reverse("festival_rider_read", args=[band.pk])).content.decode()
    assert "test-sleutel" not in html
    assert not any("test-sleutel" in str(event.details) for event in AuditEvent.objects.all())


@pytest.mark.django_db
def test_sub_pages_keep_the_tabs_of_their_section(client, organiser):
    """Op een onderliggende pagina blijf je zien waar je bent en kun je met één
    tik naar een ander tabblad. In een dialoog staan de tabbladen niet
    (``page-only`` wordt daar weggelaten, static/uren/ui.js)."""
    from festival.models import Edition, Meeting

    import re

    with_tabs = re.compile(r'<div class="page-only print-hide">\s*<nav class="tabs')
    meeting = Meeting.objects.create(edition=Edition.current(), title="Proef")
    assert with_tabs.search(client.get(reverse("festival_meeting", args=[meeting.pk])).content.decode())
    assert with_tabs.search(client.get(reverse("festival_meeting_agenda")).content.decode())
    assert with_tabs.search(client.get(reverse("festival_contact_import")).content.decode())
