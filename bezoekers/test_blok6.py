"""Blok 6: een podium dat uitloopt (C18) en de uitbreiding van de speurtocht
(C17: tip voor de ouder en de podiumcode)."""

import json
from datetime import time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from bezoekers import hunt as hunt_logic
from bezoekers import push
from bezoekers.conftest import make_act, publish
from bezoekers.models import DELAY_MAX, Stage, VisitorPush
from bezoekers.models_hunt import Hunt, secret_hash
from festival.conftest import make_user
from uren.models import AuditEvent
from uren.push import generate_private_key_pem

pytestmark = pytest.mark.django_db

FCM = "https://fcm.googleapis.com/fcm/send/abc123"


def bundle(visitor):
    return json.loads(visitor.get("/api/inhoud.json").content)


def at(hour, minute=0):
    return timezone.make_aware(timezone.datetime(2027, 5, 8, hour, minute))


def delay(stage, minutes, since):
    Stage.objects.filter(pk=stage.pk).update(delay_minutes=minutes, delay_since=since)


# --- C18: podium loopt uit ---------------------------------------------------------


def test_a_delay_moves_what_still_plays_or_comes(visitor, saturday, mainstage):
    done = publish(make_act(saturday, name="Al klaar", start=time(18, 0), end=time(19, 0)), mainstage).act
    playing = publish(make_act(saturday, name="Speelt", start=time(20, 0), end=time(21, 0)), mainstage).act
    later = publish(make_act(saturday, name="Straks", start=time(21, 30), end=time(22, 30)), mainstage).act
    other = Stage.objects.create(edition=saturday.edition, name="Tent", color="#2ED3B7")
    elsewhere = publish(make_act(saturday, name="Tent", start=time(21, 30), end=time(22, 0)), other).act
    delay(mainstage, 15, at(20, 30))
    acts = {act["id"]: act for act in bundle(visitor)["acts"]}
    assert acts[done.pk]["delay"] == 0 and acts[done.pk]["start_label"] == "18:00"
    assert acts[playing.pk]["delay"] == 15 and acts[playing.pk]["end_label"] == "21:15"
    # Wat al speelt houdt zijn begin: het blijft "Nu" in de app.
    assert acts[playing.pk]["start_label"] == "20:00" and acts[playing.pk]["start"].startswith("2027-05-08T20:00")
    assert acts[later.pk]["start_label"] == "21:45" and acts[later.pk]["start"].startswith("2027-05-08T21:45")
    assert acts[elsewhere.pk]["delay"] == 0 and acts[elsewhere.pk]["start_label"] == "21:30"
    # Een act die op tijd is houdt zijn eindtijd.
    assert acts[elsewhere.pk]["end_label"] == "22:00"


def test_a_delay_noticed_after_the_planned_end_still_counts(visitor, saturday, mainstage):
    # Gepland 20:00-20:45, om 20:50 ziet de organisatie dat de band nog speelt.
    playing = publish(make_act(saturday, name="Speelt door", start=time(20, 0), end=time(20, 45)), mainstage).act
    delay(mainstage, 15, at(20, 50))
    (act,) = [item for item in bundle(visitor)["acts"] if item["id"] == playing.pk]
    assert act["start_label"] == "20:00" and act["end_label"] == "21:00" and act["delay"] == 15


def test_a_delay_at_changeover_moves_the_act_that_still_waits(visitor, saturday, mainstage):
    # A had om 20:00 klaar moeten zijn; om 20:05 speelt A nog en wacht B.
    first = publish(make_act(saturday, name="A", start=time(19, 0), end=time(20, 0)), mainstage).act
    waiting = publish(make_act(saturday, name="B", start=time(20, 0), end=time(21, 0)), mainstage).act
    delay(mainstage, 15, at(20, 5))
    acts = {act["id"]: act for act in bundle(visitor)["acts"]}
    assert acts[first.pk]["start_label"] == "19:00" and acts[first.pk]["end_label"] == "20:15"
    assert acts[waiting.pk]["start_label"] == "20:15" and acts[waiting.pk]["end_label"] == "21:15"


def test_an_act_without_an_end_time_also_moves(visitor, saturday, mainstage):
    later = publish(make_act(saturday, name="Zonder eind", start=time(22, 0), end=None), mainstage).act
    delay(mainstage, 10, at(21, 0))
    (act,) = [item for item in bundle(visitor)["acts"] if item["id"] == later.pk]
    assert act["start_label"] == "22:10" and act["delay"] == 10


def test_a_late_delay_does_not_reach_the_next_morning(visitor, saturday, mainstage):
    from bezoekers.models import DayInfo
    from festival.models import EventDay

    sunday = EventDay.objects.create(edition=saturday.edition, name="Zondag", date=saturday.date + timedelta(days=1), kind="show")
    DayInfo.objects.create(event_day=sunday, opens=time(10, 0), closes=time(20, 0), published=True)
    night = publish(make_act(saturday, name="Nacht", start=time(23, 30), end=time(0, 30)), mainstage).act
    morning = publish(make_act(sunday, name="Ochtend", start=time(11, 0), end=time(12, 0)), mainstage).act
    delay(mainstage, 20, at(23, 40))
    acts = {act["id"]: act for act in bundle(visitor)["acts"]}
    # Over middernacht schuift het mee, de ochtend erna niet meer.
    assert acts[night.pk]["end_label"] == "00:50" and acts[night.pk]["end"].startswith("2027-05-09T00:50")
    assert acts[morning.pk]["delay"] == 0 and acts[morning.pk]["start_label"] == "11:00"


def test_a_delay_does_not_reach_the_next_day(visitor, saturday, mainstage):
    from festival.models import EventDay

    sunday = EventDay.objects.create(edition=saturday.edition, name="Zondag", date=saturday.date + timedelta(days=1), kind="show")
    from bezoekers.models import DayInfo

    DayInfo.objects.create(event_day=sunday, opens=time(12, 0), closes=time(20, 0), published=True)
    tomorrow = publish(make_act(sunday, name="Morgen", start=time(14, 0), end=time(15, 0)), mainstage).act
    delay(mainstage, 30, at(20, 0))
    (act,) = [item for item in bundle(visitor)["acts"] if item["id"] == tomorrow.pk]
    assert act["delay"] == 0 and act["start_label"] == "14:00"


def test_the_reminder_follows_the_delay(settings, monkeypatch, visitor, edition, saturday, mainstage):
    settings.VAPID_PRIVATE_KEY = generate_private_key_pem()
    settings.VAPID_CONTACT = "https://crew.koz.test"
    woken = []
    monkeypatch.setattr(push, "send", lambda subscription, timeout=2: (woken.append(subscription.endpoint) or True, False), raising=False)
    monkeypatch.setattr(push, "wake", lambda subscriptions: len([woken.append(s.endpoint) for s in subscriptions]))
    act = publish(make_act(saturday, start=time(21, 30)), mainstage).act
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "fan", acts=[act.pk])
    delay(mainstage, 15, at(21, 0))
    # Op de oude tijd geen herinnering, op de nieuwe wel.
    assert push.tick(now=at(21, 30) - push.REMIND_BEFORE)["reminders"] == []
    assert push.tick(now=at(21, 45) - push.REMIND_BEFORE)["reminders"] == ["De Dijk"]
    assert woken == [FCM + "fan"]


def test_a_small_correction_sends_no_second_reminder(settings, monkeypatch, visitor, edition, saturday, mainstage):
    settings.VAPID_PRIVATE_KEY = generate_private_key_pem()
    settings.VAPID_CONTACT = "https://crew.koz.test"
    monkeypatch.setattr(push, "wake", lambda subscriptions: len(list(subscriptions)))
    act = publish(make_act(saturday, start=time(21, 30)), mainstage).act
    VisitorPush.objects.create(edition=edition, endpoint=FCM + "fan", acts=[act.pk])
    delay(mainstage, 5, at(21, 0))
    assert push.tick(now=at(21, 35) - push.REMIND_BEFORE)["reminders"] == ["De Dijk"]
    # 5 minuten erbij: geen tweede bericht. Een half uur erbij wel.
    delay(mainstage, 10, at(21, 0))
    assert push.tick(now=at(21, 40) - push.REMIND_BEFORE)["reminders"] == []
    delay(mainstage, 30, at(21, 0))
    assert push.tick(now=at(22, 0) - push.REMIND_BEFORE)["reminders"] == ["De Dijk"]
    # Weer terug naar 15: geen derde bericht.
    delay(mainstage, 15, at(21, 0))
    assert push.tick(now=at(21, 45) - push.REMIND_BEFORE)["reminders"] == []


def test_the_organisation_sets_a_delay_with_buttons(client, organiser, visitor, saturday, mainstage):
    publish(make_act(saturday), mainstage)
    page = client.get(reverse("bezoekers_crowd"))
    assert "Loopt een podium uit?" in page.content.decode()
    url = reverse("bezoekers_stage_delay", args=[mainstage.pk])
    client.post(url, {"minuten": "15"})
    mainstage.refresh_from_db()
    assert mainstage.delay_minutes == 15 and mainstage.delay_since is not None
    since = mainstage.delay_since
    # Een dubbele tik verandert niets en schrijft niets.
    client.post(url, {"minuten": "15"})
    client.post(url, {"minuten": "20"})
    mainstage.refresh_from_db()
    # Bijstellen houdt het begin van de uitloop vast.
    assert mainstage.delay_minutes == 20 and mainstage.delay_since == since
    client.post(url, {"minuten": str(DELAY_MAX)})
    for nonsense in ("7", "veel", "-5", str(DELAY_MAX + 15)):
        assert client.post(url, {"minuten": nonsense}).status_code == 302
    mainstage.refresh_from_db()
    assert mainstage.delay_minutes == DELAY_MAX
    client.post(url, {"minuten": "0"})
    mainstage.refresh_from_db()
    assert mainstage.delay_minutes == 0 and mainstage.delay_since is None
    details = [event.details for event in AuditEvent.objects.filter(action="bezoekers.stage_delay").order_by("occurred_at")]
    # Alleen het aantal minuten, geen namen; dubbel of onzin schrijft niets.
    assert details == [{"minutes": 15}, {"minutes": 20}, {"minutes": DELAY_MAX}, {"minutes": 0}]


def test_a_delay_from_yesterday_counts_as_on_time(client, organiser, saturday, mainstage):
    publish(make_act(saturday), mainstage)
    delay(mainstage, 15, timezone.now() - timedelta(days=1))
    mainstage.refresh_from_db()
    assert mainstage.active_delay() == 0
    assert "Op tijd" in client.get(reverse("bezoekers_crowd")).content.decode()
    # Een nieuwe tik begint een nieuwe uitloop, vanaf nu.
    client.post(reverse("bezoekers_stage_delay", args=[mainstage.pk]), {"minuten": "15"})
    mainstage.refresh_from_db()
    assert mainstage.active_delay() == 15 and mainstage.delay_since > timezone.now() - timedelta(minutes=1)


def test_only_the_organisation_sets_a_delay(client, mainstage):
    url = reverse("bezoekers_stage_delay", args=[mainstage.pk])
    assert client.post(url, {"minuten": "15"}).status_code == 302  # naar inloggen
    client.force_login(make_user("opbouwer"))
    assert client.post(url, {"minuten": "15"}).status_code in (302, 403)
    assert client.get(url).status_code in (302, 403, 405)
    mainstage.refresh_from_db()
    assert mainstage.delay_minutes == 0
    assert not AuditEvent.objects.filter(action="bezoekers.stage_delay").exists()


# --- C17: de speurtocht ----------------------------------------------------------


@pytest.fixture
def hunt(edition):
    hunt = Hunt.objects.create(edition=edition, published=True, codeword="ROBOT", stage_code="KNALPOT")
    hunt_logic.seed_example(hunt)
    return hunt


def test_the_stage_code_only_leaves_as_a_hash(visitor, hunt):
    raw = visitor.get("/api/inhoud.json").content.decode()
    data = json.loads(raw)["hunt"]
    assert "KNALPOT" not in raw.upper()
    assert data["stage_code_hash"] == secret_hash("knalpot")
    assert data["stage_when"]
    Hunt.objects.filter(pk=hunt.pk).update(stage_code="")
    from bezoekers import content

    content.changed()
    data = bundle(visitor)["hunt"]
    assert data["stage_code_hash"] is None and data["stage_when"] == ""


def test_a_parent_tip_goes_with_the_post(visitor, hunt):
    hunt.posts.filter(number=1).update(parent_tip="Tel samen hardop.")
    posts = bundle(visitor)["hunt"]["posts"]
    assert posts[0]["parent_tip"] == "Tel samen hardop." and posts[1]["parent_tip"] == ""


def test_the_stage_code_is_one_word_and_not_the_codeword(client, organiser, hunt):
    from bezoekers.forms_hunt import HuntForm

    base = {"title": hunt.title, "intro": "", "reward": "", "master_reward": "", "reward_place": "", "codeword": "ROBOT", "stage_when": ""}
    assert HuntForm({**base, "stage_code": "kna lpot"}, instance=hunt).errors["stage_code"]
    assert HuntForm({**base, "stage_code": "robot"}, instance=hunt).errors["stage_code"]
    form = HuntForm({**base, "stage_code": "knalpot"}, instance=hunt)
    assert form.is_valid(), form.errors
    assert form.cleaned_data["stage_code"] == "KNALPOT"
