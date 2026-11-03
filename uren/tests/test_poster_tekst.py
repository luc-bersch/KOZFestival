"""De tekst op de poster bij de ingang is aan te passen (2.0.2)."""
from django.test import Client, TestCase
from django.urls import reverse

from uren.models import POSTER_DEFAULTS, AuditEvent, PlatformSettings

from .factories import mark_recent, passkey, user


class PosterTextTests(TestCase):
    def setUp(self):
        self.admin = user(username="ada", full_name="Ada Beheer", is_admin=True)
        self.key = passkey(self.admin)
        self.client = Client()
        self.client.force_login(self.admin)

    def save(self, **fields):
        data = {"actie": "tekst", **POSTER_DEFAULTS, **fields}
        mark_recent(self.client, self.key)
        return self.client.post(reverse("poster"), data)

    def test_the_poster_shows_the_default_text(self):
        page = self.client.get(reverse("poster"))
        self.assertContains(page, "Eerste keer<br>crew?", html=False)
        self.assertContains(page, "Scan deze code met je camera")
        self.assertContains(page, "Tekst van de poster")
        self.assertNotContains(page, "Standaardtekst terugzetten")

    def test_an_admin_changes_the_text(self):
        response = self.save(
            poster_title="Kom bouwen\nmet ons",
            poster_steps="Scan de code\n\n  Maak je account  \nKlaar",
            poster_foot_title="",
            poster_foot_text="",
        )
        self.assertRedirects(response, reverse("poster"), fetch_redirect_response=False)
        platform = PlatformSettings.objects.get(pk=1)
        self.assertEqual(platform.poster_steps, "Scan de code\nMaak je account\nKlaar")
        page = self.client.get(reverse("poster"))
        self.assertContains(page, "Kom bouwen<br>met ons", html=False)
        self.assertContains(page, "<li>Maak je account</li>", html=False)
        self.assertNotContains(page, "poster-foot")
        self.assertContains(page, "Standaardtekst terugzetten")
        self.assertTrue(AuditEvent.objects.filter(action="platform.poster_updated").exists())

    def test_the_link_stays_after_saving(self):
        self.client.get(reverse("poster"))
        link = "http://testserver/uitnodiging/abc/"
        mark_recent(self.client, self.key)
        response = self.client.post(f"{reverse('poster')}?link={link}", {"actie": "tekst", **POSTER_DEFAULTS})
        self.assertIn("link=http%3A%2F%2Ftestserver%2Fuitnodiging%2Fabc%2F", response["Location"])

    def test_too_many_steps_are_refused(self):
        response = self.save(poster_steps="1\n2\n3\n4\n5")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hooguit vier stappen")
        self.assertEqual(PlatformSettings.objects.get(pk=1).poster_steps, POSTER_DEFAULTS["poster_steps"])

    def test_the_default_text_comes_back(self):
        self.save(poster_title="Anders")
        mark_recent(self.client, self.key)
        self.client.post(reverse("poster"), {"actie": "standaard"})
        self.assertEqual(PlatformSettings.objects.get(pk=1).poster_title, POSTER_DEFAULTS["poster_title"])

    def test_saving_needs_a_recent_passkey(self):
        response = self.client.post(reverse("poster"), {"actie": "tekst", **POSTER_DEFAULTS, "poster_title": "X"})
        self.assertEqual(response.status_code, 403)

    def test_a_volunteer_cannot_change_it(self):
        volunteer = Client()
        volunteer.force_login(user(username="vera", full_name="Vera"))
        volunteer.post(reverse("poster"), {"actie": "tekst", **POSTER_DEFAULTS, "poster_title": "X"})
        self.assertFalse(PlatformSettings.objects.filter(poster_title="X").exists())
