"""S6 "Bericht aan crew": een bericht in de app (met push) en per mail.

``send`` legt het bericht vast en zet een melding klaar voor iedereen die het
krijgt; dat is databasewerk en blijft dus snel. De mails gaan in porties via
de worker (``deliver_mail``):

1. In een korte transactie worden rijen geclaimd (``bezig``); daarna is de
   database weer vrij.
2. Elke mail gaat buiten een transactie weg; direct daarna wordt alleen die
   rij bijgewerkt. Valt de worker halverwege om, dan krijgt hoogstens één
   persoon een mail twee keer; geclaimde rijen die blijven hangen, gaan na
   een kwartier terug naar ``wacht``.
3. Ligt de mailserver eruit (verbinding weg, 4xx), dan stopt de portie zonder
   dat het als poging telt. Alleen een geweigerd adres (5xx) telt; na drie
   keer staat de mail op "mislukt". De melding in de app is er dan nog wel.
"""

import logging
import smtplib
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from .models import CrewMessage, CrewMessageRecipient, Notification, PlatformSettings, User
from .push import notify

logger = logging.getLogger(__name__)

MAIL_BATCH = 40
MAIL_ATTEMPTS = 3
STUCK_AFTER = timedelta(minutes=15)
Mail = CrewMessageRecipient.Mail


def mail_available():
    return bool(settings.EMAIL_HOST)


def audience(kind, build_day=None):
    """Wie het bericht krijgt: actieve accounts, bij een bouwdag alleen wie
    heeft aangegeven dan te komen."""
    people = User.objects.filter(status=User.Status.ACTIVE, is_active=True)
    if kind == CrewMessage.Audience.BUILD_DAY:
        if build_day is None:
            return people.none()
        people = people.filter(availabilities__build_day=build_day)
    return people.distinct().order_by("pk")


def send(*, title, body, kind, build_day=None, by_mail=True, actor=None):
    """Legt het bericht vast en zet de meldingen klaar. Geeft het bericht
    terug; ``message.recipient_count`` is het aantal ontvangers."""
    by_mail = by_mail and mail_available()
    with transaction.atomic():
        message = CrewMessage.objects.create(
            title=title, body=body, audience=kind, build_day=build_day, by_mail=by_mail, sent_by=actor
        )
        url = reverse("crew_message", args=[message.pk])
        people = list(audience(kind, build_day))
        CrewMessageRecipient.objects.bulk_create(
            CrewMessageRecipient(message=message, user=person, mail=Mail.PENDING if by_mail and person.email else "")
            for person in people
        )
        short = body if len(body) <= 300 else body[:299] + "…"
        for person in people:
            # Push gaat in een wachtrij (``wake``); hier gaat niets over het netwerk.
            notify(person, kind=Notification.Kind.CREW_MESSAGE, title=title[:120], body=short, url=url)
    message.recipient_count = len(people)
    return message


def _mail_for(recipient, name):
    message = recipient.message
    host = settings.CREW_HOST
    lines = [message.body, "", "--"]
    if host:
        lines.append(f"Ook te lezen in de app: https://{host}{reverse('crew_message', args=[message.pk])}")
    lines.append(f"Je krijgt deze mail omdat je bij de crew van {name} zit.")
    return EmailMessage(subject=f"{name}: {message.title}", body="\n".join(lines), to=[recipient.user.email])


def _claim(limit, now):
    # Blijven hangen (worker omgevallen tijdens het versturen): terug in de rij.
    CrewMessageRecipient.objects.filter(mail=Mail.SENDING, claimed_at__lt=now - STUCK_AFTER).update(mail=Mail.PENDING)
    with transaction.atomic():
        ids = list(
            CrewMessageRecipient.objects.select_for_update(skip_locked=True)
            .filter(mail=Mail.PENDING)
            .order_by("pk")
            .values_list("pk", flat=True)[:limit]
        )
        CrewMessageRecipient.objects.filter(pk__in=ids).update(mail=Mail.SENDING, claimed_at=now)
    return list(
        CrewMessageRecipient.objects.filter(pk__in=ids).select_related("message", "user").order_by("pk")
    )


def _server_trouble(error):
    """Ligt het aan de mailserver (later opnieuw, telt niet) in plaats van
    aan dit ene adres?"""
    if isinstance(error, (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, OSError)):
        return True
    code = getattr(error, "smtp_code", None)
    return isinstance(code, int) and 400 <= code < 500


def deliver_mail(limit=MAIL_BATCH, now=None):
    """Verstuur een portie wachtende mails. Veilig met meer workers tegelijk.
    Geeft het aantal verstuurde mails terug."""
    if not mail_available():
        return 0
    now = now or timezone.now()
    batch = _claim(limit, now)
    if not batch:
        return 0
    name = PlatformSettings.current().name
    sent = 0
    connection = get_connection(fail_silently=False)
    remaining = list(batch)
    try:
        connection.open()
        while remaining:
            recipient = remaining.pop(0)
            user = recipient.user
            if not (user.email and user.is_active and user.status == User.Status.ACTIVE):
                CrewMessageRecipient.objects.filter(pk=recipient.pk).update(mail=Mail.NONE)
                continue
            try:
                email = _mail_for(recipient, name)
                email.connection = connection
                email.send()
            except Exception as error:  # noqa: BLE001 - per adres afgehandeld
                logger.warning(
                    "Crewbericht %s naar account %s mislukt: %s",
                    recipient.message_id, recipient.user_id, error.__class__.__name__,
                )
                if _server_trouble(error):
                    remaining.insert(0, recipient)
                    break
                attempts = recipient.attempts + 1
                CrewMessageRecipient.objects.filter(pk=recipient.pk).update(
                    attempts=attempts, mail=Mail.FAILED if attempts >= MAIL_ATTEMPTS else Mail.PENDING
                )
                continue
            CrewMessageRecipient.objects.filter(pk=recipient.pk).update(mail=Mail.SENT, mailed_at=timezone.now())
            sent += 1
    except Exception as error:  # noqa: BLE001 - mailserver onbereikbaar bij het openen
        logger.warning("Mailserver onbereikbaar: %s", error.__class__.__name__)
    finally:
        try:
            connection.close()
        except Exception:  # noqa: BLE001, S110
            pass
        # Wat niet aan de beurt kwam, gaat zonder poging terug in de rij.
        if remaining:
            CrewMessageRecipient.objects.filter(pk__in=[r.pk for r in remaining], mail=Mail.SENDING).update(
                mail=Mail.PENDING
            )
    return sent


def with_counts(queryset):
    """Berichten met het aantal ontvangers en de stand van de mail, in één query."""
    return queryset.annotate(
        total=Count("recipients"),
        sent=Count("recipients", filter=Q(recipients__mail=Mail.SENT)),
        pending=Count("recipients", filter=Q(recipients__mail__in=(Mail.PENDING, Mail.SENDING))),
        failed=Count("recipients", filter=Q(recipients__mail=Mail.FAILED)),
    )
