"""C13: het weekoverzicht voor de organisatie.

Wat er deze week voor jou ligt: je eigen taken met een deadline deze week (en
wat al te laat is), je acties uit vergaderingen, alle deadlines van anderen
deze week, nieuwe inschrijvingen voor klussen en nieuwe besluiten. Altijd te
zien op Mijn week (Taken); op maandagochtend komt het ook als melding in de app
en (als je dat wilt en er mail is) per mail.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Count
from django.urls import reverse
from django.utils import timezone

from uren.models import PlatformSettings
from uren.push import notify

from .access import org_users
from .models import ActivitySignup, Decision, Edition, Task, WeeklyMail

logger = logging.getLogger(__name__)

KIND = "festival_week"
SEND_WEEKDAY = 0  # maandag
SEND_FROM_HOUR = 8
MAX_ROWS = 15


def week_bounds(today):
    monday = today - timedelta(days=today.weekday())
    return monday, monday + timedelta(days=6)


def iso_week(today):
    year, week, _ = today.isocalendar()
    return f"{year}-W{week:02d}"


def _open_tasks(edition):
    if edition is None:
        return Task.objects.none()
    # Riderregels (Task.act) horen bij Bands, niet bij de taken van de organisatie.
    return (
        Task.objects.filter(edition=edition, act__isnull=True)
        .exclude(status=Task.Status.DONE)
        .select_related("assignee")
    )


def deadlines_of_others(edition, user, today):
    """Deadlines deze week (maandag tot en met zondag) van anderen."""
    monday, sunday = week_bounds(today)
    return list(
        _open_tasks(edition)
        .filter(due_date__gte=monday, due_date__lte=sunday)
        .exclude(assignee=user)
        .order_by("due_date", "pk")[:MAX_ROWS]
    )


def new_signups(today):
    """Inschrijvingen van de afgelopen zeven dagen, per komende klus."""
    since = timezone.now() - timedelta(days=7)
    return list(
        ActivitySignup.objects.filter(created_at__gte=since, activity__date__gte=today)
        .values("activity", "activity__title", "activity__date")
        .annotate(count=Count("pk"))
        .order_by("activity__date", "activity")[:MAX_ROWS]
    )


def summary(user, today=None, edition=None):
    today = today or timezone.localdate()
    edition = edition or Edition.current()
    _monday, sunday = week_bounds(today)
    open_tasks = _open_tasks(edition)
    mine_all = open_tasks.filter(assignee=user, due_date__isnull=False, due_date__lte=sunday)
    mine = list(mine_all.order_by("due_date", "pk")[:MAX_ROWS])
    actions = list(
        open_tasks.filter(assignee=user, meeting__isnull=False)
        .exclude(pk__in=mine_all.values("pk"))
        .order_by("due_date", "pk")[:MAX_ROWS]
    )
    since = timezone.now() - timedelta(days=7)
    decisions = list(Decision.objects.filter(created_at__gte=since).order_by("-created_at")[:MAX_ROWS])
    data = {
        "today": today,
        "mine": mine,
        "mine_count": mine_all.count() if len(mine) == MAX_ROWS else len(mine),
        "late": mine_all.filter(due_date__lt=today).count(),
        "actions": actions,
        "deadlines": deadlines_of_others(edition, user, today),
        "signups": new_signups(today),
        "decisions": decisions,
    }
    data["empty"] = not (mine or actions or data["deadlines"] or data["signups"] or decisions)
    return data


def _lines(data):
    lines = []
    if data["mine"]:
        lines.append("Jouw taken met een deadline:")
        lines += [f"- {task.title} (vóór {task.due_date:%d-%m}{', te laat' if task.due_date < data['today'] else ''})" for task in data["mine"]]
    if data["actions"]:
        lines.append("Jouw acties uit vergaderingen:")
        lines += [f"- {task.title}" for task in data["actions"]]
    if data["deadlines"]:
        lines.append("Andere deadlines deze week:")
        lines += [f"- {task.title} ({task.assignee or 'nog niemand'}, {task.due_date:%d-%m})" for task in data["deadlines"]]
    if data["signups"]:
        lines.append("Nieuwe inschrijvingen voor klussen:")
        lines += [f"- {row['activity__title']}: {row['count']} nieuw" for row in data["signups"]]
    if data["decisions"]:
        lines.append("Nieuwe besluiten:")
        lines += [f"- {decision.title}" for decision in data["decisions"]]
    return lines


def _count(number, one, more):
    return f"{number} {one if number == 1 else more}"


def headline(data):
    parts = []
    if data["mine_count"]:
        parts.append(_count(data["mine_count"], "taak", "taken") + " met een deadline")
    if data["late"]:
        parts.append(f"waarvan {data['late']} te laat")
    if data["actions"]:
        parts.append(_count(len(data["actions"]), "actie", "acties"))
    if data["decisions"]:
        parts.append(_count(len(data["decisions"]), "nieuw besluit", "nieuwe besluiten"))
    return ", ".join(parts) or "Niets met een deadline voor jou; kijk wat er verder speelt."


def _page_url():
    path = reverse("festival_home")
    host = settings.BACKSTAGE_HOST or settings.CREW_HOST
    return f"https://{host}{path}" if host else path


def _send_one(user, data, name):
    notify(user, kind=KIND, title="Je week", body=headline(data)[:300], url=reverse("festival_home"))
    if settings.EMAIL_HOST and user.email and WeeklyMail.objects.filter(user=user, by_mail=True).exists():
        body = "\n".join(
            [f"Hoi {user.get_full_name() or user.username},", "", "Dit ligt er deze week:", ""]
            + _lines(data)
            + ["", f"Alles bekijken: {_page_url()}", "", "Geen mail meer? Zet het uit onderaan Mijn week."]
        )
        send_mail(f"{name}: je week", body, None, [user.email])


def send_weekly(now=None):
    """Maandag vanaf acht uur: één keer per week per persoon. Veilig om elk
    uur en op meer servers tegelijk te draaien: wie de week als eerste op
    ``WeeklyMail.last_week`` zet, verstuurt. Gaat het bij iemand mis, dan
    komt de claim terug en probeert het volgende uur het opnieuw."""
    now = timezone.localtime(now) if now else timezone.localtime()
    if now.weekday() != SEND_WEEKDAY or now.hour < SEND_FROM_HOUR:
        return 0
    today = now.date()
    week = iso_week(today)
    people = list(org_users().exclude(weekly_mail__last_week=week))
    if not people:
        return 0
    have = set(WeeklyMail.objects.filter(user__in=people).values_list("user_id", flat=True))
    WeeklyMail.objects.bulk_create(
        [WeeklyMail(user=user) for user in people if user.pk not in have], ignore_conflicts=True
    )
    edition = Edition.current()
    name = PlatformSettings.current().name
    sent = 0
    for user in people:
        previous = WeeklyMail.objects.filter(user=user).values_list("last_week", flat=True).first() or ""
        if previous == week or not WeeklyMail.objects.filter(user=user, last_week=previous).update(last_week=week):
            continue
        try:
            data = summary(user, today, edition)
            if data["empty"]:
                continue
            _send_one(user, data, name)
        except Exception:
            logger.exception("Weekoverzicht voor account %s mislukt", user.pk)
            WeeklyMail.objects.filter(user=user, last_week=week).update(last_week=previous)
            continue
        sent += 1
    return sent
