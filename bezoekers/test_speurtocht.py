"""De speurtocht van KOZ Kids: wat naar buiten gaat, het beheer en de beloning.

De toegang tot elke beheerroute (login, module, actief account) testen
test_beheer.py en de publieke routes test_publiek.py; de speurtocht heeft er
geen publieke route bij.
"""

import json
import re

import pytest
from django.urls import reverse

from bezoekers import hunt as hunt_logic
from bezoekers.conftest import make_map
from bezoekers.models import Poi
from bezoekers.models_hunt import (
    CODE_ALPHABET,
    Hunt,
    HuntPost,
    HuntReward,
    HuntTask,
    diploma_code_ok,
    normalise,
    secret_hash,
)
from bezoekers.views_hunt import board_url
from festival.models import Edition
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

POST_FIELDS = {"id", "number", "part", "place", "poi", "bonus", "code_hash", "parent_tip", "tasks"}
HUNT_FIELDS = {
    "title", "intro", "reward", "master_reward", "reward_place", "codeword_hash",
    "codeword_length", "stage_code_hash", "stage_when", "levels", "posts", "voice",
}


def bundle(visitor):
    return json.loads(visitor.get("/api/inhoud.json").content)


@pytest.fixture
def hunt(edition):
    hunt = Hunt.objects.create(edition=edition, published=True, codeword="ROBOT")
    hunt_logic.seed_example(hunt)
    return hunt


def task(hunt, number, level):
    return HuntTask.objects.get(post__hunt=hunt, post__number=number, level=level)


# --- Wat naar buiten gaat -------------------------------------------------------


def test_nothing_of_the_hunt_leaves_until_it_is_made_visible(visitor, edition):
    hunt = Hunt.objects.create(edition=edition)
    hunt_logic.seed_example(hunt)
    assert bundle(visitor)["hunt"] is None


def test_only_named_fields_leave_and_codes_stay_hashed(visitor, hunt):
    data = bundle(visitor)["hunt"]
    assert set(data) == HUNT_FIELDS
    assert len(data["posts"]) == 6
    for post in data["posts"]:
        assert set(post) == POST_FIELDS
        assert set(post["tasks"]) == {"robotje", "uitvinder", "meester"}
    raw = visitor.get("/api/inhoud.json").content.decode()
    # De codes op de borden, van de vereniging en het geheime woord staan er
    # alleen als hash in: die moet je echt ter plekke halen.
    for post in hunt.posts.all():
        assert f'"{post.code}"' not in raw
        assert secret_hash(post.code) in raw
    club = task(hunt, 5, "uitvinder")
    assert club.kind == HuntTask.Kind.CLUB
    assert data["posts"][4]["tasks"]["uitvinder"] == {
        "kind": "vereniging", "prompt": club.prompt, "hint": "", "letter": "", "code_hash": secret_hash("KOZ"),
    }
    assert "ROBOT" not in raw and data["codeword_hash"] == secret_hash("robot")
    assert data["codeword_length"] == 5


def test_inactive_posts_and_hidden_points_stay_out(visitor, hunt, edition):
    poi = Poi.objects.create(edition=edition, name="Reuzenrad", category="attractie", x=10, y=10)
    first = hunt.posts.get(number=1)
    first.poi = poi
    first.save()
    hunt.posts.filter(number=2).update(active=False)
    data = bundle(visitor)["hunt"]
    assert [post["number"] for post in data["posts"]] == [1, 3, 4, 5, 6]
    # Zonder zichtbare kaart geen punten, dus ook geen verwijzing ernaar.
    assert data["posts"][0]["poi"] is None
    make_map(edition)
    from bezoekers import content
    content.changed()
    assert bundle(visitor)["hunt"]["posts"][0]["poi"] == poi.pk


def test_a_closed_app_sends_no_hunt(visitor, hunt, edition):
    from bezoekers.models import PublicApp
    PublicApp.objects.filter(edition=edition).update(is_open=False)
    assert "hunt" not in bundle(visitor)


def test_answers_are_compared_the_same_way_as_in_the_app():
    # kids.js: normalize("NFKD"), kleine letters, alleen letters en cijfers.
    assert normalise("  Het Reuzenrad! ") == "hetreuzenrad"
    assert normalise("Café") == "cafe"
    assert secret_hash("k o z") == secret_hash("KOZ")


def test_the_app_page_loads_the_game_and_keeps_it_offline(visitor, hunt):
    page = visitor.get("/").content.decode()
    assert "/static/bezoekers/kids.js" in page and "/static/bezoekers/kids.css" in page
    assert page.index("kids.js") < page.index("app.js"), "kids.js moet vóór app.js laden"
    worker = visitor.get("/sw.js").content.decode()
    assert "bezoekers/kids.js" in worker and "bezoekers/kids.css" in worker


def test_the_camera_is_allowed_only_on_the_app_page(visitor, client, hunt):
    # Scannen van de borden in de app; nergens anders op het bezoekersadres,
    # en het crew-adres houdt zijn eigen regel.
    assert "camera=(self)" in visitor.get("/").headers["Permissions-Policy"]
    assert "camera=()" in visitor.get("/api/inhoud.json").headers["Permissions-Policy"]
    assert "camera=()" in client.get(reverse("login")).headers["Permissions-Policy"]


def test_the_location_is_allowed_only_on_the_app_page(visitor, client):
    # "Mijn fiets staat hier" bewaart de gps-plek op de telefoon; nergens anders.
    assert "geolocation=(self)" in visitor.get("/").headers["Permissions-Policy"]
    assert "geolocation=()" in visitor.get("/api/inhoud.json").headers["Permissions-Policy"]
    assert "geolocation=()" in client.get(reverse("login")).headers["Permissions-Policy"]


def test_the_iphone_scanner_is_self_hosted_and_offline(visitor, client, hunt):
    """Safari heeft geen BarcodeDetector: de app laadt de scanner van de
    crew-app, die zijn decoder in een worker (blob:) draait. Alleen de
    app-pagina mag dat, en de scanner en zijn worker werken offline."""
    page = visitor.get("/")
    assert "/static/uren/qr-scanner.umd.min" in page.content.decode()
    policy = page.headers["Content-Security-Policy"]
    assert "worker-src 'self' blob:" in policy and "script-src 'self';" in policy
    assert "unsafe" not in policy
    assert "blob:" not in visitor.get("/api/inhoud.json").headers["Content-Security-Policy"]
    assert "blob:" not in client.get(reverse("login")).headers["Content-Security-Policy"]
    worker = visitor.get("/sw.js").content.decode()
    assert "uren/qr-scanner.umd.min" in worker and "/static/uren/qr-scanner-worker.min.js" in worker


def test_the_voice_list_only_points_to_own_sound_files(visitor, hunt):
    from bezoekers import voice

    voices = bundle(visitor)["hunt"]["voice"]
    assert voices, "de ingesproken zinnen staan in het pakket"
    for name, url in voices.items():
        assert re.fullmatch(r"[0-9a-f]{16}", name)
        assert url.startswith("/static/bezoekers/stem/") and url.endswith(".mp3")
    # Zelfde sleutel als kids.js: sha256 van "koz-stem2:" en de tekst.
    assert voice.key(" Kijk eens omhoog. ") == voice.key("Kijk eens omhoog.")
    assert voice.key("Kijk eens omhoog.") in voices


def test_the_admin_warns_when_the_letters_cannot_form_the_code(client, organiser, hunt):
    page = client.get(reverse("bezoekers_hunt")).content.decode()
    assert "vormen dit woord niet" not in page
    HuntTask.objects.filter(pk=task(hunt, 3, "meester").pk).update(letter="X")
    assert "vormen dit woord niet" in client.get(reverse("bezoekers_hunt")).content.decode()


# --- Beheer ----------------------------------------------------------------------


def test_the_example_is_set_up_once_and_audited(client, organiser, edition):
    assert client.get(reverse("bezoekers_hunt")).status_code == 200
    client.post(reverse("bezoekers_hunt_seed"))
    hunt = Hunt.objects.get(edition=edition)
    assert hunt.posts.count() == 6 and HuntTask.objects.filter(post__hunt=hunt).count() == 18
    assert hunt.codeword == "ROBOT" and not hunt.published
    letters = "".join(task(hunt, n, "meester").letter for n in range(1, 6))
    assert letters == "ROBOT"
    client.post(reverse("bezoekers_hunt_seed"))
    assert hunt.posts.count() == 6
    assert AuditEvent.objects.filter(action="bezoekers.hunt_seeded").count() == 1


def test_making_it_visible_is_audited(client, organiser, edition):
    hunt = Hunt.objects.create(edition=edition)
    data = {"action": "speurtocht", "title": hunt.title, "intro": "", "reward": "", "master_reward": "",
            "reward_place": "", "codeword": "robot", "published": "on"}
    client.post(reverse("bezoekers_hunt"), data)
    hunt.refresh_from_db()
    assert hunt.published and hunt.codeword == "ROBOT"
    assert AuditEvent.objects.filter(action="bezoekers.hunt_visibility").count() == 1


def test_a_post_of_another_edition_does_not_exist_here(client, organiser):
    other = Hunt.objects.create(edition=Edition.objects.create(name="KOZ 2020"))
    post = HuntPost.objects.create(hunt=other, number=1, part="Kop")
    assert client.get(reverse("bezoekers_hunt_post", args=[post.pk])).status_code == 404
    assert client.post(reverse("bezoekers_hunt_post_delete", args=[post.pk])).status_code == 404
    assert HuntPost.objects.filter(pk=post.pk).exists()


def edit_data(post, **levels):
    data = {"number": post.number, "part": post.part, "place": post.place, "poi": "", "code": post.code, "active": "on"}
    for level in ("robotje", "uitvinder", "meester"):
        values = {"kind": "scan", "prompt": "", "options": "", "answer": "", "hint": "", "letter": ""}
        values.update(levels.get(level, {}))
        data.update({f"{level}-{key}": value for key, value in values.items()})
    return data


def test_tasks_are_checked_before_they_reach_children(client, organiser, hunt):
    post = hunt.posts.get(number=1)
    url = reverse("bezoekers_hunt_post", args=[post.pk])
    bad = edit_data(post, uitvinder={"kind": "keuze", "prompt": "Welke kleur?", "options": "Rood\nBlauw", "answer": "Groen"})
    assert "precies een van de keuzes" in client.post(url, bad).content.decode()
    bad = edit_data(post, uitvinder={"kind": "getal", "prompt": "Hoeveel?", "answer": "veel"})
    assert "het goede getal" in client.post(url, bad).content.decode()
    good = edit_data(post, uitvinder={"kind": "getal", "prompt": "Hoeveel?", "answer": " 012 "}, meester={"letter": "r"})
    assert client.post(url, good).status_code == 302
    assert task(hunt, 1, "uitvinder").answer == "12"
    assert task(hunt, 1, "meester").letter == "R"
    # De speurtocht is zichtbaar: de wijziging staat in het auditlog, zonder tekst.
    event = AuditEvent.objects.filter(action="bezoekers.public_changed").last()
    assert "uitvinder.answer" in event.details["fields"] and "Hoeveel" not in json.dumps(event.details)


def test_board_codes_are_unique_and_readable(client, organiser, hunt):
    first, second = hunt.posts.all()[:2]
    data = edit_data(first)
    data["code"] = second.code.lower()
    assert "heeft deze code al" in client.post(reverse("bezoekers_hunt_post", args=[first.pk]), data).content.decode()


def test_boards_and_stamp_card_print_without_inline_code(client, organiser, hunt, settings):
    settings.VISITOR_HOST = "app.koz.test"
    boards = client.get(reverse("bezoekers_hunt_boards")).content.decode()
    post = hunt.posts.get(number=1)
    assert boards.count('class="board"') == 6
    assert f"Code: <strong>{post.code}</strong>" in boards
    assert "data:image/svg+xml;base64," in boards
    stamps = client.get(reverse("bezoekers_hunt_stamps")).content.decode()
    assert "1. Antenne" in stamps
    for page in (boards, stamps):
        assert not re.search(r"\sstyle=", page)
        assert not re.search(r"<script(?![^>]*\ssrc=)", page)
    assert board_url(post) == f"https://app.koz.test/#/robot/bord/{post.code}"


# --- Beloning --------------------------------------------------------------------


def diploma(body="ACD34"):
    """Een geldige diplomacode, zoals diplomaCode() in kids.js hem maakt."""
    total = sum((i + 1) * CODE_ALPHABET.index(ch) for i, ch in enumerate(body))
    return body + CODE_ALPHABET[total % len(CODE_ALPHABET)]


def test_a_made_up_diploma_code_is_refused(client, organiser, hunt):
    code = diploma()
    assert diploma_code_ok(code)
    wrong = code[:5] + next(ch for ch in CODE_ALPHABET if ch != code[5])
    assert not diploma_code_ok(wrong)
    response = client.post(reverse("bezoekers_hunt_reward"), {"code": wrong})
    assert "klopt niet" in response.content.decode()
    assert not HuntReward.objects.exists()


def test_a_diploma_gets_one_reward(client, organiser, hunt):
    url = reverse("bezoekers_hunt_reward")
    code = diploma()
    typed = f"{code[:3].lower()}-{code[3:]}"
    first = client.post(url, {"code": typed}).content.decode()
    assert "Geef de beloning" in first
    assert HuntReward.objects.get(hunt=hunt).code == code
    second = client.post(url, {"code": code, "master": "on"}).content.decode()
    assert "Al beloond" in second
    assert HuntReward.objects.filter(hunt=hunt).count() == 1
    assert AuditEvent.objects.filter(action="bezoekers.hunt_reward").count() == 1
    assert "Code op het diploma" in client.get(url + "?code=XYZ").content.decode()


def test_a_reward_code_must_look_like_a_diploma_code(client, organiser, hunt):
    response = client.post(reverse("bezoekers_hunt_reward"), {"code": "ab"})
    assert "6 tekens" in response.content.decode()
    assert not HuntReward.objects.exists()
