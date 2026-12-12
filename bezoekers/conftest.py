"""Gedeelde bouwstenen voor de tests van de bezoekersapp."""

import io
import json
from datetime import date, time

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from bezoekers.models import ActListing, DayInfo, Stage
from festival.conftest import admin, edition, organiser  # noqa: F401
from festival.models import Act, EventDay

VISITOR_HOST = "app.koz.test"
SATURDAY = date(2027, 5, 8)


@pytest.fixture(autouse=True)
def _fresh_content():
    """Het inhoudspakket wordt per proces onthouden; elke test begint leeg."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def visitor(client, settings, db):
    """Een bezoeker op het bezoekersadres: geen account, eigen hostnaam. De app
    staat open; test_app.py test de dichte app apart."""
    from bezoekers.models import PublicApp
    from festival.models import Edition

    current = Edition.current()
    if current:
        PublicApp.objects.update_or_create(edition=current, defaults={"is_open": True})
    settings.VISITOR_HOST = VISITOR_HOST
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, VISITOR_HOST]

    class Visitor:
        def get(self, path, **extra):
            return client.get(path, HTTP_HOST=VISITOR_HOST, **extra)

        def post(self, path, data=None, **extra):
            return client.post(path, data or {}, HTTP_HOST=VISITOR_HOST, **extra)

        def count(self, payload, **extra):
            body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
            extra.setdefault("content_type", "application/json")
            return client.post("/api/telling", body, HTTP_HOST=VISITOR_HOST, **extra)

    return Visitor()


@pytest.fixture
def saturday(edition):  # noqa: F811
    day, _ = EventDay.objects.get_or_create(
        edition=edition, name="KOZ-Festival", defaults={"date": SATURDAY, "kind": "show"}
    )
    DayInfo.objects.get_or_create(
        event_day=day, defaults={"opens": time(14, 0), "closes": time(1, 0), "published": True}
    )
    return day


@pytest.fixture
def mainstage(edition):  # noqa: F811
    return Stage.objects.create(edition=edition, name="Mainstage", color="#FF4F81")


def make_act(day, name="De Dijk", start=time(21, 30), end=time(22, 45), **extra):
    return Act.objects.create(
        edition=day.edition, event_day=day, name=name, start_time=start, end_time=end, **extra
    )


def publish(act, stage=None, **extra):
    return ActListing.objects.create(act=act, stage=stage, published=True, **extra)


def make_map(edition, published=True, size=(1200, 800)):  # noqa: F811
    from bezoekers.images import MAP_SIDE, read_image
    from bezoekers.models import SiteMap

    data, image_hash, width, height = read_image(image_upload(size=size), MAP_SIDE)
    return SiteMap.objects.create(
        edition=edition, image=data, image_hash=image_hash, width=width,
        height=height, published=published,
    )


def image_upload(name="kaart.png", size=(1200, 800), fmt="PNG"):
    out = io.BytesIO()
    Image.new("RGB", size, (30, 20, 60)).save(out, format=fmt)
    return SimpleUploadedFile(name, out.getvalue(), content_type="image/png")


@pytest.fixture
def koz_policy(db):
    """Het passkeybeleid van KOZ: optioneel. Zonder gekoppeld toestel gaat een
    bericht aan alle bezoekers dan met alleen de bevestigingsvraag (M3)."""
    from uren.models import PlatformSettings

    PlatformSettings.objects.update_or_create(pk=1, defaults={"passkey_policy": PlatformSettings.PasskeyPolicy.OPTIONAL})
