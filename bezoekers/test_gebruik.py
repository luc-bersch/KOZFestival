"""Het anonieme gebruik van de bezoekersapp (bezoekers/usage.py)."""

import json
from datetime import datetime

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from bezoekers import usage
from bezoekers.conftest import VISITOR_HOST
from bezoekers.models import PublicApp, VisitorPresence, VisitorUsage
from festival.conftest import give, make_user

pytestmark = pytest.mark.django_db

SESSION = "a" * 32


def report(visitor, payload, **extra):
    body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
    extra.setdefault("content_type", "application/json")
    return Client().post("/api/gebruik", body, HTTP_HOST=VISITOR_HOST, **extra)


def total(kind, key=""):
    return sum(VisitorUsage.objects.filter(kind=kind, key=key).values_list("count", flat=True))


def at(hour, minute=0):
    return timezone.make_aware(datetime(2027, 5, 8, hour, minute))


# --- Wat de app mag sturen ---------------------------------------------------


def test_a_report_is_checked_against_fixed_lists():
    good = usage.clean({"s": SESSION, "n": 1, "d": 1, "v": {"kaart": 2, "anders": 1}, "a": {"favoriet": 1}, "t": 120})
    assert good["views"] == {"kaart": 2, "anders": 1} and good["seconds"] == 120 and good["first_today"]
    for bad in (
        [],
        {"s": SESSION, "x": 1},  # onbekend veld
        {"s": "kort"},
        {"s": "a" * 31 + "!"},  # alleen letters en cijfers
        {"s": SESSION, "v": {"geheim": 1}},  # onbekend scherm
        {"s": SESSION, "v": {"kaart": 0}},
        {"s": SESSION, "v": {"kaart": 201}},
        {"s": SESSION, "v": {"kaart": True}},
        {"s": SESSION, "a": {"inloggen": 1}},
        {"s": SESSION, "t": 901},
        {"s": SESSION, "t": -1},
        {"s": SESSION, "n": 2},
        {"s": SESSION, "v": "kaart"},
    ):
        with pytest.raises(usage.Invalid):
            usage.clean(bad)


# --- Optellen ----------------------------------------------------------------


def test_reports_add_up_without_anything_about_the_phone(edition):
    first = usage.clean({"s": SESSION, "n": 1, "d": 1, "f": 1, "v": {"nu": 1}, "t": 30})
    usage.record(edition, first, now=at(20, 1))
    later = usage.clean({"s": SESSION, "v": {"kaart": 2, "nu": 1}, "a": {"favoriet": 1}, "t": 120})
    usage.record(edition, later, now=at(20, 3))  # zelfde vijf minuten: telt niet nog eens als actief
    usage.record(edition, usage.clean({"s": SESSION, "t": 60}), now=at(20, 7))  # volgend venster wel
    usage.record(edition, usage.clean({"s": "b" * 32, "n": 1, "d": 1}), now=at(20, 8))

    assert total("actief") == 3
    assert (total("sessie"), total("toestel"), total("nieuw"), total("seconden")) == (2, 2, 1, 210)
    assert (total("scherm", "nu"), total("scherm", "kaart"), total("actie", "favoriet")) == (2, 2, 1)
    # De sessiecode staat alleen als hash, en niets anders over het toestel.
    assert SESSION not in str(list(VisitorPresence.objects.values_list("token_hash", flat=True)))
    fields = {field.name for field in VisitorUsage._meta.get_fields()}
    assert fields == {"id", "edition", "kind", "key", "bucket", "count"}


def test_now_and_the_summaries(edition):
    for index in range(4):
        usage.record(edition, usage.clean({"s": f"{index:032d}", "n": 1, "d": 1, "v": {"timetable": 1}, "t": 300}), now=at(21, 2))
    usage.record(edition, usage.clean({"s": "c" * 32, "n": 1, "v": {"kaart": 3}}), now=at(14, 0))

    assert usage.active_now(edition, now=at(21, 4)) == 4
    assert usage.active_now(edition, now=at(21, 7)) == 4  # het vorige venster telt nog mee
    assert usage.active_now(edition, now=at(21, 15)) == 0

    figures = usage.summary(edition)
    assert (figures["sessions"], figures["devices"], figures["peak"]) == (5, 4, 4)
    assert figures["peak_at"].hour == 21 and figures["minutes"] == 20
    assert figures["minutes_per_session"] == 4.0 and figures["screens_per_session"] == 1.4
    assert [row["label"] for row in figures["screens"]] == ["Timetable", "Kaart"]

    [day] = usage.days(edition)
    assert (day["devices"], day["sessions"], day["peak"], day["peak_at"].hour) == (4, 5, 4, 21)
    hours = usage.hours(edition, day["day"])
    assert [slot["hour"] for slot in hours] == list(range(14, 22))
    assert hours[-1]["peak"] == 4 and hours[-1]["share"] == 100 and hours[0]["sessions"] == 1


def test_old_session_codes_are_cleaned_up(edition, monkeypatch):
    usage.record(edition, usage.clean({"s": SESSION}), now=at(10))
    monkeypatch.setattr(usage.random, "random", lambda: 0.0)
    usage.record(edition, usage.clean({"s": "b" * 32}), now=at(12))
    assert VisitorPresence.objects.count() == 1


# --- De route ----------------------------------------------------------------


def test_the_route_takes_a_report(visitor, edition):
    assert report(visitor, {"s": SESSION, "n": 1, "v": {"nu": 1}}).status_code == 204
    assert total("sessie") == 1 and total("scherm", "nu") == 1


def test_the_route_is_small_json_only_and_checked(visitor, edition):
    assert report(visitor, {"s": SESSION}, content_type="text/plain").status_code == 415
    assert report(visitor, json.dumps({"s": SESSION, "x": "y" * 2000})).status_code == 413
    assert report(visitor, {"s": SESSION, "v": {"geheim": 1}}).status_code == 400
    assert report(visitor, "{kapot").status_code == 400
    assert Client().get("/api/gebruik", HTTP_HOST=VISITOR_HOST).status_code == 405
    assert not VisitorUsage.objects.exists()


def test_the_route_is_closed_with_the_app(visitor, edition):
    PublicApp.objects.filter(edition=edition).update(is_open=False)
    assert report(visitor, {"s": SESSION, "n": 1}).status_code == 404
    assert not VisitorUsage.objects.exists()


def test_the_route_has_a_limit_per_address(visitor, edition, settings):
    settings.RATE_LIMIT_ENABLED = True
    settings.RATE_LIMIT_VISITOR_USAGE = 2
    statuses = [report(visitor, {"s": SESSION, "n": 1}).status_code for _ in range(4)]
    assert statuses == [204, 204, 429, 429]


def test_the_route_does_not_exist_on_the_crew_address(edition):
    assert Client().post("/api/gebruik", "{}", content_type="application/json").status_code in (302, 403, 404)


# --- Het scherm voor de organisatie ------------------------------------------


def test_the_organisation_sees_the_usage(client, organiser, edition):
    usage.record(edition, usage.clean({"s": SESSION, "n": 1, "d": 1, "v": {"kaart": 2}, "a": {"meldingen": 1}, "t": 90}))
    html = client.get(reverse("bezoekers_usage")).content.decode()
    assert "Gebruik van de app" in html and "Kaart" in html and "Meldingen aangezet" in html
    assert 'hx-trigger="every 30s"' in html
    nobody = make_user("bouwer")
    give(nobody, "opbouw")
    client.force_login(nobody)
    assert client.get(reverse("bezoekers_usage")).status_code == 403


def test_an_empty_edition_shows_an_empty_page(client, organiser, edition):
    html = client.get(reverse("bezoekers_usage") + "?dag=onzin").content.decode()
    assert "Nog geen gebruik gemeten" in html
