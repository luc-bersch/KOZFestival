"""Blok 6: de uitbreiding van de speurtocht (C17): tip voor de ouder, en de
geheime code STROOM in plaats van ROBOT."""

import importlib
import json

import pytest
from django.apps import apps as django_apps

from bezoekers import hunt as hunt_logic
from bezoekers.models_hunt import Hunt, HuntTask

pytestmark = pytest.mark.django_db


def bundle(visitor):
    return json.loads(visitor.get("/api/inhoud.json").content)


@pytest.fixture
def hunt(edition):
    hunt = Hunt.objects.create(edition=edition, published=True)
    hunt_logic.seed_example(hunt)
    return hunt


def test_a_parent_tip_goes_with_the_post(visitor, hunt):
    hunt.posts.filter(number=1).update(parent_tip="Tel samen hardop.")
    posts = bundle(visitor)["hunt"]["posts"]
    assert posts[0]["parent_tip"] == "Tel samen hardop." and posts[1]["parent_tip"] == ""


def test_the_pack_has_no_stage_delay_or_stage_code(visitor, hunt):
    data = bundle(visitor)
    assert "stage_code_hash" not in data["hunt"] and "stage_when" not in data["hunt"]
    assert all("delay" not in act for act in data["acts"])


def letters(hunt):
    return "".join(
        HuntTask.objects.get(post__hunt=hunt, post__number=n, level="meester").letter for n in range(1, 7)
    )


def test_the_old_example_code_becomes_stroom(hunt):
    migration = importlib.import_module("bezoekers.migrations.0012_zonder_uitloop_en_podiumcode")
    # Zoals het oude voorbeeld stond: ROBOT, en het laatste bord zonder letter.
    for number, letter in enumerate(["R", "O", "B", "O", "T", ""], start=1):
        HuntTask.objects.filter(post__hunt=hunt, post__number=number, level="meester").update(letter=letter)
    Hunt.objects.filter(pk=hunt.pk).update(codeword="ROBOT")
    migration.robot_to_stroom(django_apps, None)
    hunt.refresh_from_db()
    assert hunt.codeword == "STROOM" and letters(hunt) == "STROOM"


def test_a_code_the_organisation_changed_stays(hunt):
    migration = importlib.import_module("bezoekers.migrations.0012_zonder_uitloop_en_podiumcode")
    for number, letter in enumerate(["R", "O", "B", "O", "T", "S"], start=1):
        HuntTask.objects.filter(post__hunt=hunt, post__number=number, level="meester").update(letter=letter)
    Hunt.objects.filter(pk=hunt.pk).update(codeword="ROBOT")
    migration.robot_to_stroom(django_apps, None)
    hunt.refresh_from_db()
    assert hunt.codeword == "ROBOT" and letters(hunt) == "ROBOTS"
