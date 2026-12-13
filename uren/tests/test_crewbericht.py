"""S6: Bericht aan crew."""

from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from uren import crew_messages
from uren.models import AuditEvent, Availability, BuildDay, CrewMessage, CrewMessageRecipient, Notification, User

from .factories import mark_recent, passkey, user
from .test_planning import next_weekday


@override_settings(EMAIL_HOST="smtp.test", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", CREW_HOST="crew.test")
class CrewMessageTests(TestCase):
    def setUp(self):
        self.admin = user(username="ada", full_name="Ada Admin", is_volunteer=False, is_admin=True, email="ada@example.org")
        self.key = passkey(self.admin)
        self.sanne = user(username="sanne", full_name="Sanne Stal", email="sanne@example.org")
        self.piet = user(username="piet", full_name="Piet Plank")
        self.gone = user(username="weg", full_name="Weg Geweest", status=User.Status.BLOCKED, email="weg@example.org")
        self.day = BuildDay.objects.create(date=next_weekday(5), label="Decorbouw")
        Availability.objects.create(volunteer=self.sanne, build_day=self.day, morning=True)

    def admin_client(self):
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.key)
        return client

    def post(self, client, **data):
        values = {"audience": "iedereen", "title": "Zaterdag", "body": "Neem\r\nlaarzen mee.", "by_mail": "on"}
        values.update(data)
        return client.post(reverse("crew_messages_admin"), values)

    def test_everyone_gets_a_notification_and_mail_goes_through_the_worker(self):
        response = self.post(self.admin_client())
        self.assertRedirects(response, reverse("crew_messages_admin"))
        message = CrewMessage.objects.get()
        self.assertEqual(message.body, "Neem\nlaarzen mee.")
        people = set(CrewMessageRecipient.objects.values_list("user__username", flat=True))
        self.assertEqual(people, {"ada", "sanne", "piet"})
        self.assertEqual(Notification.objects.filter(kind="crew_message").count(), 3)
        # Nog niets verstuurd in het verzoek zelf.
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(crew_messages.deliver_mail(), 2)
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["ada@example.org", "sanne@example.org"])
        self.assertIn("https://crew.test/bericht/", mail.outbox[0].body)
        self.assertEqual(crew_messages.deliver_mail(), 0)
        event = AuditEvent.objects.get(action="crew.message_sent")
        self.assertEqual(event.details, {"recipients": 3, "by_mail": True})

    def test_a_mail_server_outage_does_not_count_as_an_attempt(self):
        import smtplib

        from django.core.mail import EmailMessage

        self.post(self.admin_client())

        def disconnected(self, *args, **kwargs):
            raise smtplib.SMTPServerDisconnected("weg")

        original = EmailMessage.send
        EmailMessage.send = disconnected
        try:
            for _ in range(5):
                crew_messages.deliver_mail()
        finally:
            EmailMessage.send = original
        rows = CrewMessageRecipient.objects.exclude(mail="")
        self.assertEqual(set(rows.values_list("mail", "attempts")), {("wacht", 0)})
        self.assertEqual(crew_messages.deliver_mail(), 2)

    def test_a_stuck_claim_goes_back_in_line(self):
        from datetime import timedelta

        from django.utils import timezone

        self.post(self.admin_client())
        CrewMessageRecipient.objects.exclude(mail="").update(mail="bezig", claimed_at=timezone.now() - timedelta(minutes=20))
        self.assertEqual(crew_messages.deliver_mail(), 2)

    def test_title_is_one_line(self):
        self.post(self.admin_client(), title="Zaterdag\r\nBcc: iemand@example.org")
        self.assertEqual(CrewMessage.objects.get().title, "Zaterdag Bcc: iemand@example.org")

    def test_history_needs_a_fixed_number_of_queries(self):
        client = self.admin_client()
        for number in range(3):
            self.post(client, title=f"Bericht {number}")
        with self.assertNumQueries(14):
            client.get(reverse("crew_messages_admin"))

    def test_build_day_only_reaches_who_comes(self):
        self.post(self.admin_client(), audience="bouwdag", build_day=self.day.pk)
        self.assertEqual(list(CrewMessageRecipient.objects.values_list("user__username", flat=True)), ["sanne"])

    def test_build_day_is_required_for_that_audience(self):
        response = self.post(self.admin_client(), audience="bouwdag")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Kies de bouwdag.")
        self.assertFalse(CrewMessage.objects.exists())

    def test_without_mail_only_the_app(self):
        self.post(self.admin_client(), by_mail="")
        self.assertFalse(CrewMessageRecipient.objects.filter(mail="wacht").exists())

    def test_a_failing_address_is_retried_then_marked(self):
        self.post(self.admin_client())

        class Broken(Exception):
            pass

        def boom(self, *args, **kwargs):
            raise Broken

        from django.core.mail import EmailMessage
        original = EmailMessage.send
        EmailMessage.send = boom
        try:
            for _ in range(crew_messages.MAIL_ATTEMPTS):
                crew_messages.deliver_mail()
        finally:
            EmailMessage.send = original
        self.assertEqual(CrewMessageRecipient.objects.filter(mail="mislukt").count(), 2)

    def test_only_recipients_and_admins_can_read_it(self):
        self.post(self.admin_client(), audience="bouwdag", build_day=self.day.pk)
        url = reverse("crew_message", args=[CrewMessage.objects.get().pk])
        sanne = Client()
        sanne.force_login(self.sanne)
        self.assertContains(sanne.get(url), "laarzen mee.")
        piet = Client()
        piet.force_login(self.piet)
        self.assertEqual(piet.get(url).status_code, 404)
        self.assertEqual(self.admin_client().get(url).status_code, 200)

    def test_volunteers_cannot_send(self):
        client = Client()
        client.force_login(self.sanne)
        self.assertNotEqual(self.post(client).status_code, 302)
        self.assertFalse(CrewMessage.objects.exists())

    def test_sending_needs_a_recent_passkey(self):
        client = Client()
        client.force_login(self.admin)
        self.post(client)
        self.assertFalse(CrewMessage.objects.exists())

    def test_who_comes_links_to_a_message_for_that_day(self):
        page = self.admin_client().get(reverse("admin_planning"), {"week": "alles"}).content.decode()
        self.assertIn(f"{reverse('crew_messages_admin')}?dag={self.day.pk}", page)
        form = self.admin_client().get(reverse("crew_messages_admin"), {"dag": self.day.pk}).content.decode()
        self.assertIn(f'value="{self.day.pk}" selected', form)


class SeasonCardTests(TestCase):
    def setUp(self):
        self.sanne = user(username="sanne", full_name="Sanne Stal")

    def add(self, minutes, status="approved", practice=False, day=0):
        from datetime import timedelta

        from django.utils import timezone

        from uren.models import TimeEntry

        from uren.models import PlatformSettings

        start = timezone.now().replace(hour=9, minute=0) - timedelta(days=day + 1)
        PlatformSettings.current().save()
        # Oefenen hangt aan de oefenmodus van het platform op het moment van
        # aanmaken; zo maak je een oefenregistratie.
        PlatformSettings.objects.filter(pk=1).update(practice_started_at=start - timedelta(hours=1) if practice else None)
        entry = TimeEntry.objects.create(
            volunteer=self.sanne,
            started_at=start,
            ended_at=start + timedelta(minutes=minutes),
            hours_cycle=self.sanne.current_hours_cycle,
        )
        PlatformSettings.objects.filter(pk=1).update(practice_started_at=None)
        TimeEntry.objects.filter(pk=entry.pk).update(stored_duration_minutes=minutes, status=status)

    def test_only_approved_real_hours_count_and_days_are_distinct(self):
        from uren import season_card

        self.add(240, day=0)
        self.add(120, day=0)
        self.add(300, day=3)
        self.add(600, status="pending", day=5)
        self.add(600, practice=True, day=6)
        data = season_card.stats(self.sanne)
        self.assertEqual((data["hours"], data["days"]), (11, 2))

    def test_page_and_image(self):
        self.add(46 * 60)
        client = Client()
        client.force_login(self.sanne)
        page = client.get(reverse("my_season")).content.decode()
        self.assertIn("Sanne, jij bouwde dit seizoen 46 uur mee", page)
        image = client.get(reverse("my_season_image"))
        self.assertEqual(image["Content-Type"], "image/png")
        self.assertTrue(image.content.startswith(b"\x89PNG"))
        from io import BytesIO

        from PIL import Image

        self.assertEqual(Image.open(BytesIO(image.content)).size, (1080, 1350))

    def test_no_hours_no_image(self):
        client = Client()
        client.force_login(self.sanne)
        self.assertContains(client.get(reverse("my_season")), "Nog geen goedgekeurde uren")
        self.assertEqual(client.get(reverse("my_season_image")).status_code, 404)

    def test_someone_else_cannot_see_it(self):
        self.assertNotEqual(Client().get(reverse("my_season_image")).status_code, 200)
