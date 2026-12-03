"""Eén-tik-klokken: vanzelf goedgekeurd, behalve bij een uitzondering.

Management by exception: wie met de grote knop klokt, wacht niet op een
beheerder. Alleen wie opvalt (veel meer uren dan de rest van de crew, een te
lange dienst, kort geleden afgewezen uren) blijft staan voor beoordeling, met
het aandachtspunt erbij.
"""

from datetime import UTC, datetime, timedelta

import pytest
from django.urls import reverse
from freezegun import freeze_time

from uren.models import AuditEvent, PlatformSettings, TimeEntry
from uren.services import clock_manually

from .factories import mark_recent, passkey, user

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 7, 23, 18, 0, tzinfo=UTC)


def switch_on(value=True):
    platform = PlatformSettings.current()
    platform.auto_approve_manual_clock = value
    platform.save()


def open_manual(account, hours):
    return TimeEntry.objects.create(
        volunteer=account,
        started_at=NOW - timedelta(hours=hours),
        source=TimeEntry.Source.MANUAL,
        status=TimeEntry.Status.OPEN,
        risks=["handmatig_geklokt"],
    )


def clock_out(account, key="uit"):
    entry, _ = clock_manually(
        user=account, passkey=None, expected_action="out", idempotency_key=key
    )
    entry.refresh_from_db()
    return entry


def crew(count, *, start, hours, prefix="crew"):
    """``count`` collega's met elk één goedgekeurde dienst."""
    for number in range(count):
        colleague = user(username=f"{prefix}{number}", full_name=f"Collega {number}")
        TimeEntry.objects.create(
            volunteer=colleague,
            started_at=start,
            ended_at=start + timedelta(hours=hours),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )


@freeze_time(NOW)
def test_switched_off_everything_still_goes_to_review():
    vera = user()
    open_manual(vera, 4)
    entry = clock_out(vera)
    assert entry.status == TimeEntry.Status.PENDING


@freeze_time(NOW)
def test_an_ordinary_shift_is_approved_by_the_app_not_by_a_person():
    switch_on()
    vera = user()
    open_manual(vera, 4)
    entry = clock_out(vera)
    assert entry.status == TimeEntry.Status.APPROVED
    assert entry.approved_by_id is None and entry.approved_at is not None
    event = AuditEvent.objects.get(action="entry.auto_approved", target_id=str(entry.pk))
    assert event.actor_id is None
    assert event.details["rule"] == "handmatig_zonder_uitzondering"


@freeze_time(NOW)
def test_a_normal_day_among_the_crew_is_approved():
    switch_on()
    crew(5, start=NOW - timedelta(hours=9), hours=4)
    vera = user()
    open_manual(vera, 5)
    assert clock_out(vera).status == TimeEntry.Status.APPROVED


@freeze_time(NOW)
def test_far_more_hours_than_the_crew_that_day_waits_for_review():
    switch_on()
    crew(5, start=NOW - timedelta(hours=9), hours=4)
    vera = user()
    open_manual(vera, 11)
    entry = clock_out(vera)
    assert entry.status == TimeEntry.Status.PENDING
    assert "meer_dan_crew_vandaag" in entry.risks
    assert "veel meer uren dan de rest van de crew die dag" in entry.risk_labels
    event = AuditEvent.objects.get(action="clock.manual_out")
    assert event.details["exceptions"] == ["meer_dan_crew_vandaag"]


@freeze_time(NOW)
def test_far_more_hours_than_the_crew_this_week_waits_for_review():
    switch_on()
    # De crew werkte eerder deze week tien uur per persoon; vandaag niemand,
    # dus de dagvergelijking heeft te weinig mensen en telt niet mee.
    crew(5, start=NOW - timedelta(days=3), hours=10)
    vera = user()
    for day in (2, 3, 4):
        TimeEntry.objects.create(
            volunteer=vera,
            started_at=NOW - timedelta(days=day, hours=8),
            ended_at=NOW - timedelta(days=day),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
    open_manual(vera, 6)
    entry = clock_out(vera)
    assert entry.status == TimeEntry.Status.PENDING
    assert entry.risks == ["handmatig_geklokt", "meer_dan_crew_deze_week"]


@freeze_time(NOW)
def test_too_few_colleagues_means_no_comparison():
    switch_on()
    crew(4, start=NOW - timedelta(hours=9), hours=2)
    vera = user()
    open_manual(vera, 10)
    assert clock_out(vera).status == TimeEntry.Status.APPROVED


@freeze_time(NOW)
def test_a_shift_longer_than_normal_waits_for_review():
    switch_on()
    vera = user()
    open_manual(vera, 13)
    entry = clock_out(vera)
    assert entry.status == TimeEntry.Status.PENDING
    assert "langer_dan_normaal" in entry.risks


@freeze_time(NOW)
def test_recently_rejected_hours_wait_for_review():
    switch_on()
    vera = user()
    TimeEntry.objects.create(
        volunteer=vera,
        started_at=NOW - timedelta(days=5, hours=4),
        ended_at=NOW - timedelta(days=5),
        source=TimeEntry.Source.MANUAL,
        status=TimeEntry.Status.REJECTED,
    )
    open_manual(vera, 4)
    entry = clock_out(vera)
    assert entry.status == TimeEntry.Status.PENDING
    assert "eerder_afgewezen" in entry.risks


@freeze_time(NOW)
def test_an_existing_attention_point_is_never_approved_automatically():
    switch_on()
    vera = user()
    entry = open_manual(vera, 4)
    entry.risks = ["handmatig_geklokt", "niet_aangetroffen"]
    entry.save(update_fields=("risks",))
    entry = clock_out(vera)
    assert entry.status == TimeEntry.Status.PENDING
    assert entry.risks == ["handmatig_geklokt", "niet_aangetroffen"]


@freeze_time(NOW)
def test_the_message_says_what_happened(client):
    switch_on()
    vera = user()
    client.force_login(vera)
    mark_recent(client, passkey(vera), purpose="manual_clock:out")
    open_manual(vera, 4)
    response = client.post(
        reverse("manual_clock_action"),
        {"action": "out", "idempotency_key": "knop"},
        follow=True,
    )
    texts = [str(message) for message in response.context["messages"]]
    assert any("Je bent uitgeklokt." in text and "staat erbij" in text for text in texts)
    assert not any("beoordeling" in text for text in texts)
