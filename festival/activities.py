"""Activiteiten met inschrijven: wie mee kan, wie wacht, en de meldingen.

Wie er meegaat volgt uit de volgorde van inschrijven: de eerste ``needed``
inschrijvingen van actieve accounts gaan mee, de rest staat op de wachtlijst.
Daardoor schuift de wachtlijst vanzelf door als iemand zich afmeldt, als er
meer mensen nodig zijn of als een account stopt; deze module stuurt de
melding aan wie erbij komt of eraf valt.

Elke wijziging zet eerst een slot op de activiteit (``select_for_update``),
zodat twee mensen die tegelijk op de laatste plek tikken niet allebei
"je kunt mee" horen.
"""

from datetime import timedelta

from django.db import transaction
from django.db.models import Prefetch
from django.urls import reverse
from django.utils import timezone

from uren.models import User
from uren.push import notify
from uren.timeutils import format_date

from .models import Activity, ActivitySignup

KIND = "festival_activiteit"
MAX_PER_ACTIVITY = 400
# De herinnering voor morgen gaat 's avonds de deur uit, niet midden in de
# nacht bij de eerste ronde na twaalven.
REMIND_FROM_HOUR = 17
# 's Nachts wekken we geen telefoons; de melding staat dan wel in de app.
QUIET_FROM, QUIET_UNTIL = 22, 8
# Wat bij een aanpassing reden is om iedereen te laten weten dat het anders is.
MOVED_FIELDS = ("date", "start_time", "end_time", "location")


class Closed(Exception):
    """De activiteit is al geweest of al begonnen-en-voorbij."""


def active_signups():
    """Inschrijvingen van accounts die nog meedoen, in volgorde. Wie gestopt
    is, houdt geen plek bezet."""
    return (
        ActivitySignup.objects.filter(volunteer__is_active=True, volunteer__status=User.Status.ACTIVE)
        .select_related("volunteer")
        .order_by("created_at", "pk")
    )


def with_signups(queryset):
    """Haalt de inschrijvingen in één keer op voor een hele lijst."""
    return queryset.prefetch_related(Prefetch("signups", queryset=active_signups(), to_attr="active_signups"))


def split(activity):
    """(gaan mee, wachtlijst): lijsten met inschrijvingen, in volgorde."""
    signups = getattr(activity, "active_signups", None)
    if signups is None:
        signups = list(active_signups().filter(activity=activity))
    return signups[: activity.needed], signups[activity.needed :]


def going_ids(activity):
    going, _ = split(activity)
    return [signup.volunteer_id for signup in going]


def is_over(activity, now=None):
    """Voorbij: een eerdere dag, of vandaag en de eindtijd is verstreken."""
    now = now or timezone.localtime()
    if activity.date != now.date():
        return activity.date < now.date()
    end, start = activity.end_time, activity.start_time
    if not end or (start and end <= start):
        return False  # geen eindtijd, of hij loopt door na middernacht
    return now.time() > end


def when(activity):
    text = format_date(activity.date)
    if activity.start_time:
        text += f" om {activity.start_time:%H:%M}"
    return text


def _tell(user, title, body):
    return notify(user, kind=KIND, title=title[:120], body=body[:300], url=reverse("activities"))


def _announce_changes(activity, before, actor=None):
    """Meldt wie er door een wijziging bij kwam of af viel. ``actor`` (die het
    zelf deed) hoort niets: die ziet het al op het scherm. Geeft terug wie er
    een bericht kreeg."""
    after = going_ids(activity)
    actor_id = getattr(actor, "pk", None)
    told = (set(after) ^ set(before)) - {actor_id}
    for user in User.objects.filter(pk__in=set(after) - set(before)).exclude(pk=actor_id):
        _tell(user, "Je kunt mee", f"Er is plek: {activity.title}, {when(activity)}.")
    for user in User.objects.filter(pk__in=set(before) - set(after)).exclude(pk=actor_id):
        _tell(
            user,
            "Je staat op de wachtlijst",
            f"{activity.title}, {when(activity)}: er zijn minder mensen nodig. Komt er plek vrij, dan hoor je het.",
        )
    return told


def _locked(activity_id):
    return Activity.objects.select_for_update().get(pk=activity_id)


def sign_up(activity, user):
    """Schrijft in; geeft ``"mee"`` of ``"wacht"`` terug."""
    with transaction.atomic():
        activity = _locked(activity.pk)
        if is_over(activity):
            raise Closed
        if not ActivitySignup.objects.filter(activity=activity, volunteer=user).exists():
            if activity.signups.count() >= MAX_PER_ACTIVITY:
                raise Closed
            ActivitySignup.objects.create(activity=activity, volunteer=user)
        return "mee" if user.pk in going_ids(activity) else "wacht"


def cancel(activity, user, actor=None):
    """Meldt af (zelf, of door de organisatie). De eerste op de wachtlijst
    schuift door en krijgt bericht. Geeft terug of er iets is afgemeld."""
    with transaction.atomic():
        activity = _locked(activity.pk)
        if is_over(activity):
            raise Closed
        before = going_ids(activity)
        deleted, _ = ActivitySignup.objects.filter(activity=activity, volunteer=user).delete()
        if deleted:
            _announce_changes(activity, before, actor=actor or user)
            if actor is not None and actor.pk != user.pk:
                _tell(user, "Afgemeld voor een activiteit", f"De organisatie heeft je afgemeld voor {activity.title}, {when(activity)}.")
        return bool(deleted)


def save_changes(form, actor):
    """Slaat een aangepaste activiteit op. Wie door een ander aantal erbij komt
    of eraf valt, hoort dat; is de dag, tijd of plek anders, dan hoort iedereen
    die zich inschreef het, en komt de herinnering opnieuw."""
    with transaction.atomic():
        before = going_ids(_locked(form.instance.pk))
        moved = any(field in form.changed_data for field in MOVED_FIELDS)
        saved = form.save()
        told = _announce_changes(saved, before, actor=actor)
        if moved:
            ActivitySignup.objects.filter(activity=saved).update(reminded=False)
            place = f", {saved.location}" if saved.location else ""
            # Wie net een bericht kreeg over zijn plek, krijgt er niet nog één.
            for signup in active_signups().filter(activity=saved).exclude(volunteer=actor).exclude(volunteer__in=told):
                _tell(signup.volunteer, "Activiteit gewijzigd", f"{saved.title} is nu {when(saved)}{place}.")
        return saved


def call_off(activity):
    """De activiteit gaat niet door: iedereen die zich inschreef hoort het."""
    with transaction.atomic():
        activity = _locked(activity.pk)
        if not is_over(activity):
            for signup in active_signups().filter(activity=activity):
                _tell(signup.volunteer, "Activiteit gaat niet door", f"{activity.title}, {when(activity)}, gaat niet door.")
        activity.delete()


def send_reminders(now=None):
    """De avond ervoor een herinnering aan wie meegaat. Eén keer."""
    now = now or timezone.localtime()
    if now.hour < REMIND_FROM_HOUR:
        return 0
    count = 0
    tomorrow = now.date() + timedelta(days=1)
    for activity in with_signups(Activity.objects.filter(date=tomorrow)):
        going, _ = split(activity)
        place = f", {activity.location}" if activity.location else ""
        for signup in going:
            if signup.reminded:
                continue
            _tell(signup.volunteer, f"Morgen: {activity.title}", f"Je hebt je ingeschreven: {activity.title}, {when(activity)}{place}.")
            ActivitySignup.objects.filter(pk=signup.pk).update(reminded=True)
            count += 1
    return count


def announce_new(activity, actor):
    """Een nieuwe activiteit: alle actieve vrijwilligers horen het, anders
    blijft "5 mensen nodig" leeg omdat niemand kijkt."""
    volunteers = User.objects.filter(is_active=True, status=User.Status.ACTIVE, is_volunteer=True).exclude(pk=actor.pk)
    hour = timezone.localtime().hour
    wake_phones = QUIET_UNTIL <= hour < QUIET_FROM
    count = 0
    for user in volunteers:
        notify(
            user,
            kind=KIND,
            title=f"Wie helpt? {activity.title}"[:120],
            body=f"{when(activity)}: {activity.needed} mensen nodig. Schrijf je in onder Activiteiten."[:300],
            url=reverse("activities"),
            push=wake_phones,
        )
        count += 1
    return count

