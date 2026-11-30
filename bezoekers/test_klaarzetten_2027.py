"""Het eenmalige klaarzetten van de bezoekersapp 2027 (koz_bezoekersapp_2027)."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from bezoekers.conftest import make_act, make_map
from bezoekers.models import ActListing, InfoBlock, Poi, PublicApp, SiteMap
from festival.models import EventDay
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db


def run():
    call_command("koz_bezoekersapp_2027")


def test_it_sets_everything_up_and_opens_once(edition):
    InfoBlock.objects.create(edition=edition, title="KOZ Kids", body="Donderdag")
    InfoBlock.objects.create(edition=edition, title="Munten", body="[Invullen]")
    run()
    site = SiteMap.objects.get(edition=edition)
    assert site.published and site.width > 1000
    assert Poi.objects.filter(edition=edition).count() == 25
    assert EventDay.objects.filter(edition=edition, kind="show").count() == 4
    assert PublicApp.is_open_for(edition)
    assert list(InfoBlock.objects.filter(published=True).values_list("title", flat=True)) == ["KOZ Kids"]
    assert AuditEvent.objects.filter(action="bezoekers.auto_setup_2027").count() == 1
    from bezoekers.models_hunt import Hunt

    hunt = Hunt.objects.get(edition=edition)
    assert hunt.published and hunt.posts.count() == 6

    # Daarna zet de organisatie de app dicht: een herstart opent haar niet weer.
    PublicApp.objects.update(is_open=False)
    run()
    assert not PublicApp.is_open_for(edition)
    assert AuditEvent.objects.filter(action="bezoekers.auto_setup_2027").count() == 1


def test_an_old_map_is_replaced_and_moved_points_follow(edition):
    old = make_map(edition, published=False)
    # Vast vóór de grens van het commando; "gisteren" viel vanaf 30 november erna.
    from bezoekers.management.commands.koz_bezoekersapp_2027 import OLD_BEFORE
    SiteMap.objects.filter(pk=old.pk).update(uploaded_at=OLD_BEFORE - timedelta(days=1))
    harder = Poi.objects.create(edition=edition, name="KOZ Harder", category="podium", x=10, y=10)
    own = Poi.objects.create(edition=edition, name="Eigen punt", category="overig", x=1, y=1)
    run()
    site = SiteMap.objects.get(edition=edition)
    assert site.image_hash != old.image_hash and site.published
    harder.refresh_from_db()
    assert (float(harder.x), float(harder.y)) != (10.0, 10.0)
    assert Poi.objects.filter(pk=own.pk).exists()
    assert Poi.objects.filter(name="KOZ Harder").count() == 1


def test_a_newer_map_is_kept(edition, monkeypatch):
    from bezoekers.management.commands import koz_bezoekersapp_2027 as command

    monkeypatch.setattr(command, "OLD_BEFORE", timezone.now() - timedelta(hours=1))
    newer = make_map(edition, published=False)
    run()
    site = SiteMap.objects.get(edition=edition)
    assert site.image_hash == newer.image_hash and site.published


def test_acts_with_a_time_become_visible(edition, saturday):
    timed = make_act(saturday, name="Met tijd")
    untimed = make_act(saturday, name="Zonder tijd", start=None, end=None)
    run()
    assert ActListing.objects.get(act=timed).published
    assert not ActListing.objects.filter(act=untimed, published=True).exists()


def test_another_edition_is_left_alone(edition):
    from festival.models import Edition

    Edition.objects.create(name="KOZ 2028", is_current=True)
    run()
    assert not AuditEvent.objects.filter(action="bezoekers.auto_setup_2027").exists()
    assert not PublicApp.objects.filter(is_open=True).exists()
