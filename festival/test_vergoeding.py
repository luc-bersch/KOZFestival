"""Vrijwilligersvergoeding: twee groepen, uurbedrag, afbreekdagen, de
wettelijke bedragen per jaar en het maandmaximum."""

import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from festival import allowance
from festival.access import crew_group
from festival.conftest import give, make_user
from festival.models import AllowanceLimits, EventDay
from uren.accounting import capture_policy, restore_policy
from uren.credits_engine import build_context, summarise
from uren.models import AuditEvent, CreditEntry, CreditRule, CreditType, Notification, TimeEntry

pytestmark = pytest.mark.django_db

PAGE = """<p>In 2027 is de vergoeding aan een vrijwilliger niet hoger dan
€&nbsp;230 per maand en niet hoger dan €&nbsp;2.300 per jaar.</p><p>Dan mag het uurloon
niet hoger zijn dan €&nbsp;5,90 als de vrijwilliger 21&nbsp;jaar of ouder is. Voor
vrijwilligers die jonger zijn dan 21&nbsp;jaar, geldt een maximumuurloon van €&nbsp;3,50.</p>"""
FOUND = {
    "hourly": Decimal("5.90"), "hourly_young": Decimal("3.50"),
    "monthly": Decimal("230"), "yearly": Decimal("2300"),
}


def work(user, day, hours, start=8):
    begin = timezone.make_aware(datetime.combine(day, time(start)))
    return TimeEntry.objects.create(
        volunteer=user, started_at=begin, ended_at=begin + timedelta(hours=hours),
        source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.APPROVED,
    )


def earned(user):
    summary = summarise(user, with_pending=False, ledger=False)
    return next(r.earned for r in summary.results if r.credit_type.key == allowance.TYPE_KEY)


@pytest.fixture
def limits():
    return AllowanceLimits.objects.get(year=2026)


@pytest.fixture
def teardown(edition):
    return [
        EventDay.objects.create(edition=edition, name="Afbraak zondag", date=date(2027, 5, 9), kind="afbraak"),
        EventDay.objects.create(edition=edition, name="Afbraak maandag", date=date(2027, 5, 10), kind="afbraak"),
    ]


@pytest.fixture
def builder():
    user = make_user("bouwer", is_volunteer=True)
    give(user, "opbouw")
    return user


def test_groups_follow_from_the_modules(builder):
    organiser = make_user("orga")
    give(organiser)
    both = make_user("beide")
    give(both)
    give(both, "opbouw")
    assert crew_group(builder) == "opbouw"
    assert crew_group(organiser) == crew_group(both) == "organisatie"
    assert crew_group(make_user("baas", is_admin=True)) == "organisatie"
    assert crew_group(make_user("los")) == ""
    assert list(allowance.build_crew()) == [builder]
    assert builder not in allowance.organisation_crew() and both in allowance.organisation_crew()


def test_apply_sets_up_the_rules_and_can_be_repeated(limits, teardown):
    changes = allowance.apply(limits)
    kind = CreditType.objects.get(key=allowance.TYPE_KEY)
    assert kind.annual_max == Decimal("2200") and kind.payable and len(changes) == 4
    rules = {rule.name: rule for rule in CreditRule.objects.filter(credit_type=kind)}
    hourly = rules["Uurvergoeding opbouwploeg"]
    assert (hourly.amount, hourly.audience, hourly.payout_kind) == (Decimal("5.75"), "opbouw", "per_hour")
    sunday = rules["Afbreekdag Afbraak zondag"]
    assert (sunday.amount, sunday.audience, sunday.consumes_hours) == (Decimal("100"), "opbouw", True)
    assert sunday.order < hourly.order and sunday.conditions.count() == 1
    assert timezone.localtime(sunday.hours_special_day.starts_at).date() == date(2027, 5, 9)

    assert allowance.apply(limits) == []
    assert CreditRule.objects.filter(credit_type=kind).count() == 3

    # Een afbreekregel die de beheerder aanpaste blijft staan; het uurbedrag volgt de bedragen.
    CreditRule.objects.filter(pk=sunday.pk).update(amount=Decimal("80"))
    limits.hourly = Decimal("5.90")
    assert allowance.apply(limits) == ["Uurvergoeding bijgewerkt naar € 5,90."]
    sunday.refresh_from_db()
    assert sunday.amount == Decimal("80")
    state = allowance.status()
    assert state["hourly"].amount == Decimal("5.90") and not state["missing_days"]


def test_only_the_build_crew_earns(limits, teardown, builder):
    allowance.apply(limits)
    organiser = make_user("orga", is_volunteer=True)
    give(organiser)
    loose = make_user("los", is_volunteer=True)
    for user in (builder, organiser, loose):
        work(user, date(2027, 5, 4), 10)
        work(user, date(2027, 5, 9), 6)  # afbreekdag
    # 10 uur × 5,75 + het vaste bedrag; de zes uur van zondag tellen niet nog een keer.
    assert earned(builder) == Decimal("157.50")
    assert earned(organiser) == earned(loose) == 0

    # Wie naar de organisatie gaat, verdient vanaf dat moment niets meer volgens de regels.
    give(builder)
    assert earned(builder) == 0


def test_a_short_visit_on_a_teardown_day_gets_the_hourly_rate(limits, teardown, builder):
    allowance.apply(limits)
    work(builder, date(2027, 5, 10), 0.5)
    assert earned(builder) == Decimal("2.88")  # een half uur, geen honderd euro


def test_the_group_survives_a_pinned_policy(limits, teardown):
    allowance.apply(limits)
    restored = restore_policy(capture_policy(build_context()))
    audiences = {rule.audience for rules in restored.rules_by_type.values() for rule in rules}
    assert audiences == {"opbouw"}


def test_months_above_the_maximum_are_reported(limits, teardown, builder):
    allowance.apply(limits)
    calm = make_user("rustig", is_volunteer=True)
    give(calm, "opbouw")
    for day in range(3, 8):  # vijf dagen van acht uur in mei: 230 euro
        work(builder, date(2027, 5, day), 8)
    work(builder, date(2027, 4, 24), 8)  # april telt apart
    work(calm, date(2027, 5, 4), 8)
    over = allowance.monthly_overview(limits)
    assert [(row["user"], row["label"], row["earned"]) for row in over] == [
        (builder, "05-2027", Decimal("230.00"))
    ]
    assert over[0]["maximum"] == Decimal("220")
    assert earned(builder) == Decimal("276.00")  # er wordt gewoon uitgekeerd


def test_amounts_are_read_from_the_tax_office_page_or_not_at_all():
    assert allowance.parse(PAGE, 2027) == FOUND
    assert allowance.parse(PAGE, 2028) is None  # de pagina noemt dat jaar nog niet
    assert allowance.parse(PAGE.replace("5,90", "59,00"), 2027) is None  # ongeloofwaardig
    assert allowance.parse(PAGE.replace("per maand", "per week"), 2027) is None
    assert allowance.parse("<html>storing</html>", 2027) is None


def test_a_new_year_brings_a_proposal_that_an_admin_confirms(limits):
    admin_user = make_user("baas", is_admin=True)
    january = date(2027, 1, 3)
    assert allowance.check_new_year(date(2026, 12, 30), fetcher=lambda year: 1 / 0) == ""

    assert allowance.check_new_year(january, fetcher=lambda year: FOUND) == "voorstel"
    row = AllowanceLimits.objects.get(year=2027)
    assert row.fetched and not row.is_confirmed and row.monthly == Decimal("230")
    note = Notification.objects.get(user=admin_user)
    assert "2027" in note.title and note.url == reverse("festival_allowance")
    # Tot de bevestiging gelden de oude bedragen; er komt geen tweede melding.
    assert allowance.confirmed(january) == limits and allowance.proposal(january) == row
    assert allowance.check_new_year(january, fetcher=lambda year: 1 / 0) == ""
    assert Notification.objects.count() == 1


def test_when_fetching_fails_last_year_is_proposed_and_retried(limits):
    january = date(2027, 1, 3)
    assert allowance.check_new_year(january, fetcher=lambda year: None) == "voorstel"
    row = AllowanceLimits.objects.get(year=2027)
    assert not row.fetched and row.hourly == Decimal("5.75")
    assert allowance.check_new_year(january, fetcher=lambda year: FOUND) == ""  # te snel
    AllowanceLimits.objects.filter(pk=row.pk).update(checked_at=timezone.now() - timedelta(days=1))
    assert allowance.check_new_year(january, fetcher=lambda year: FOUND) == "bijgewerkt"
    row.refresh_from_db()
    assert row.fetched and row.hourly == Decimal("5.90") and not row.is_confirmed


def test_the_screen_is_for_admins_with_a_confirmed_device(client, organiser, limits):
    url = reverse("festival_allowance")
    assert client.get(url).status_code == 403
    assert client.post(url, {"action": "inrichten"}).status_code == 403
    client.force_login(make_user("baas", is_admin=True))
    assert client.get(url).status_code == 200
    assert client.post(url, {"action": "inrichten"}).status_code == 403  # geen bevestigd toestel
    assert not CreditRule.objects.filter(audience="opbouw").exists()


def test_admin_confirms_amounts_and_the_rules_follow(client, admin, limits, teardown):
    url = reverse("festival_allowance")
    html = client.get(url).content.decode()
    assert "Nog niet ingericht" in html and "5,75" in html

    client.post(url, {"action": "inrichten"})
    assert CreditRule.objects.filter(audience="opbouw").count() == 3
    assert AuditEvent.objects.filter(action="festival.allowance_applied").count() == 1
    html = client.get(url).content.decode()
    assert "Afbreekdag Afbraak zondag" in html and "Niemand boven het maandmaximum" in html

    response = client.post(url, {
        "action": "bedragen", "bedragen-hourly": "5.60", "bedragen-hourly_young": "3.40",
        "bedragen-monthly": "220", "bedragen-yearly": "2200",
    })
    assert response.status_code == 302
    row = AllowanceLimits.objects.get(year=timezone.localdate().year)
    assert row.hourly == Decimal("5.60") and row.confirmed_by == admin
    assert CreditRule.objects.get(name="Uurvergoeding opbouwploeg").amount == Decimal("5.60")
    assert AuditEvent.objects.get(action="festival.allowance_confirmed").details["hourly"] == "5.60"

    # Een tikfout van een factor tien komt er niet door.
    client.post(url, {
        "action": "bedragen", "bedragen-hourly": "57.50", "bedragen-hourly_young": "3.40",
        "bedragen-monthly": "220", "bedragen-yearly": "2200",
    })
    row.refresh_from_db()
    assert row.hourly == Decimal("5.60")


def test_flat_amount_for_the_organisation(client, admin, limits, builder):
    allowance.apply(limits)
    other_admin = make_user("tweede", is_admin=True)
    orga = make_user("orga")
    give(orga)
    url = reverse("festival_allowance")
    data = {
        "action": "vast_bedrag", "vast-amount": "75.00", "vast-reason": "Onkosten KOZ 2027",
        "vast-operation": str(uuid.uuid4()),
        "accounts": [str(orga.pk), str(admin.pk), str(other_admin.pk), str(builder.pk)],
    }
    client.post(url, data)
    client.post(url, data)  # dubbel verzonden: boekt niet nog een keer
    booked = CreditEntry.objects.filter(kind=CreditEntry.Kind.ADJUSTMENT)
    # Niet de opbouwploeg, en niet het eigen account zolang er een andere beheerder is.
    assert {entry.user for entry in booked} == {orga, other_admin} and booked.count() == 2
    assert all(entry.amount == Decimal("75") and entry.created_by == admin for entry in booked)
    assert AuditEvent.objects.filter(action="credits.adjustment_created").count() == 2
    summary = summarise(orga, with_pending=False)
    balance = next(r for r in summary.results if r.credit_type.key == allowance.TYPE_KEY)
    assert balance.adjustments == Decimal("75")

    client.post(url, {**data, "vast-operation": str(uuid.uuid4()), "vast-amount": "99999"})
    assert CreditEntry.objects.count() == 2


def test_the_organisation_is_not_shown_what_the_build_crew_can_earn(limits, teardown, builder):
    from uren.credits_engine import dashboard_special_days
    from uren.models import SpecialDay

    allowance.apply(limits)
    SpecialDay.objects.update(show_on_dashboard=True)
    organiser = make_user("orga", is_volunteer=True)
    give(organiser)
    now = timezone.make_aware(datetime(2027, 5, 8, 12))

    def rules_for(user):
        rows = dashboard_special_days(user, summarise(user, now=now), now=now)
        return [rule.name for row in rows for rule in row["rules"]]

    assert rules_for(builder) == ["Afbreekdag Afbraak zondag", "Afbreekdag Afbraak maandag"]
    assert rules_for(organiser) == []
