"""De deellinks van de showdagen (festival/sharing.py).

Het adres van een gedeelde pagina vraagt geen login. Faalt hier een test, dan
staat er een deur open: los de oorzaak op en pas niet de test aan.
"""

from datetime import date, time

import pytest
from django.test import Client
from django.urls import reverse

from festival.conftest import make_user
from festival.models import Act, Edition, EventDay, RunItem, ShareLink
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db

TAB = "festival_runsheet"


@pytest.fixture
def day(organiser):
    edition = Edition.current()
    return EventDay.objects.create(edition=edition, name="Zaterdag", date=date(2027, 6, 19), kind=EventDay.Kind.SHOW)


def line(day, kind, title, at=(21, 30), **extra):
    return RunItem.objects.create(
        edition=day.edition, event_day=day, kind=kind, start_time=time(*at), title=title, **extra
    )


def make_link(client, audience="media"):
    assert client.post(reverse("festival_share_create"), {"groep": audience}).status_code == 302
    return reverse("shared_days", args=[ShareLink.objects.get(audience=audience).token])


def fill(day):
    owner = make_user("Geheime Naam")
    line(day, RunItem.Kind.SHOT, "Confetti bij de finale", location="Mainstage", note="Links van het podium staan.", owner=owner)
    line(day, RunItem.Kind.CREW, "Kassa tellen", at=(20, 0), owner=owner)
    line(day, RunItem.Kind.PROGRAMME, "Kinderdisco", at=(19, 0))
    Act.objects.create(edition=day.edition, event_day=day, name="De Tributeband", start_time=time(22, 0), arrival_time=time(18, 0), host=owner)


def test_the_block_shows_a_link_per_group_on_every_tab(client, organiser, day):
    for query in ("", "?soort=programma", "?soort=shots"):
        html = client.get(reverse(TAB) + query).content.decode()
        assert html.count("Deellink maken") == 3 and "data-copy-link" not in html
    url = make_link(client)
    html = client.get(reverse(TAB) + "?soort=shots").content.decode()
    assert f'value="http://testserver{url}"' in html and html.count("data-copy-link") == 1
    assert html.count("Deellink maken") == 2 and "Nieuwe link" in html
    event = AuditEvent.objects.get(action="festival.share_link_created")
    assert event.details["audience"] == "media" and ShareLink.objects.get().token not in str(event.details)


def test_each_group_sees_its_own_lists_and_never_a_name(client, organiser, day):
    fill(day)
    pages = {audience: Client().get(make_link(client, audience)) for audience in ("media", "beveiliging", "organisatie")}
    media, security, crew = (pages[key].content.decode() for key in ("media", "beveiliging", "organisatie"))
    assert "Confetti bij de finale" in media and "Mainstage" in media and "Links van het podium" in media
    # De band staat nog niet in de bezoekersapp: alleen beveiliging ziet hem.
    assert "Kinderdisco" in media and "De Tributeband" not in media and "Kassa tellen" not in media
    assert "Kassa tellen" in security and "Aankomst De Tributeband" in security and "Kinderdisco" in security
    assert "Kinderdisco" in crew and "De Tributeband" not in crew
    assert "Confetti" not in crew and "Kassa tellen" not in crew and "Aankomst" not in crew
    for response in pages.values():
        html = response.content.decode()
        assert response.status_code == 200 and "Zaterdag" in html
        assert "Geheime Naam" not in html and "/organisatie/" not in html and "csrfmiddlewaretoken" not in html
        assert "no-store" in response["Cache-Control"] and "noindex" in response["X-Robots-Tag"]
        assert response["Referrer-Policy"] == "no-referrer"


def test_media_see_an_act_once_the_visitor_app_shows_it(client, organiser, day, monkeypatch):
    fill(day)
    url = make_link(client)
    act = Act.objects.get()
    from bezoekers import content

    assert "De Tributeband" not in Client().get(url).content.decode()

    class Shown:
        def values_list(self, *args, **kwargs):
            return [act.pk]

    monkeypatch.setattr(content, "visible_listings", lambda edition: Shown())
    html = Client().get(url).content.decode()
    assert "De Tributeband" in html and "Aankomst" not in html


def test_a_link_of_an_earlier_edition_stops_working(client, organiser, day):
    url = make_link(client)
    assert Client().get(url).status_code == 200
    Edition.objects.filter(pk=day.edition.pk).update(is_current=False)
    assert Client().get(url).status_code == 404


def test_someone_logged_in_sees_the_same_bare_page(client, organiser, day):
    fill(day)
    html = client.get(make_link(client, "beveiliging")).content.decode()
    assert "Kassa tellen" in html and "Geheime Naam" not in html
    assert 'class="nav-bar"' not in html and 'rel="manifest"' not in html and "/organisatie/" not in html


def test_the_page_behind_the_link_follows_every_change(client, organiser, day):
    url = make_link(client)
    assert "Er staat nog niets" in Client().get(url).content.decode()
    item = line(day, RunItem.Kind.SHOT, "Vuurwerk")
    assert "Vuurwerk" in Client().get(url).content.decode()
    item.title = "Vuurwerk om middernacht"
    item.save()
    assert "Vuurwerk om middernacht" in Client().get(url).content.decode()
    item.delete()
    assert "Vuurwerk" not in Client().get(url).content.decode()


def test_a_new_link_ends_the_old_one_and_stopping_ends_only_that_group(client, organiser, day):
    old = make_link(client)
    other = make_link(client, "beveiliging")
    new = make_link(client)
    assert old != new and ShareLink.objects.count() == 2
    assert Client().get(old).status_code == 404 and Client().get(new).status_code == 200
    assert AuditEvent.objects.filter(action="festival.share_link_renewed").count() == 1
    assert client.post(reverse("festival_share_stop"), {"groep": "media"}).status_code == 302
    assert Client().get(new).status_code == 404 and Client().get(other).status_code == 200
    assert AuditEvent.objects.filter(action="festival.share_link_removed").count() == 1


def test_a_wrong_token_a_wrong_group_and_a_write_get_nowhere(client, organiser, day):
    url = make_link(client)
    anon = Client()
    assert anon.get(reverse("shared_days", args=["x" * 43])).status_code == 404
    assert anon.get(reverse("shared_days", args=["x" * 200])).status_code == 404
    assert anon.post(url).status_code == 405
    # Maken, vernieuwen en stoppen kan alleen de organisatie.
    for name in ("festival_share_create", "festival_share_stop"):
        refused = anon.post(reverse(name), {"groep": "media"})
        assert refused.status_code == 302 and "/inloggen/" in refused["Location"]
        assert client.get(reverse(name)).status_code == 405
        assert client.post(reverse(name), {"groep": "iedereen"}).status_code == 404
    assert ShareLink.objects.count() == 1 and Client().get(url).status_code == 200


def test_the_shared_page_is_rate_limited(client, organiser, day, settings):
    url = make_link(client)
    settings.RATE_LIMIT_ENABLED = True
    settings.RATE_LIMIT_FESTIVAL_SHARED = 2
    anon = Client()
    assert [anon.get(url).status_code for _ in range(3)] == [200, 200, 429]


def test_it_does_not_wait_for_the_central_lock():
    from uren.locking import UNLOCKED_VIEWS

    assert "shared_days" in UNLOCKED_VIEWS
