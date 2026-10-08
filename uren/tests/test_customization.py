from django.test import TestCase
from django.urls import reverse

from uren.models import AuditEvent, PlatformSettings
from uren.credits import render_credits_content
from uren.rich_text import sanitize_credits_html
from .factories import mark_recent, passkey, user


class RichTextSanitizerTests(TestCase):
    def test_editor_markup_is_kept_but_active_content_is_removed(self):
        sanitized = sanitize_credits_html(
            '<h2 onclick="alert(1)">Tegoed</h2>'
            '<p><strong>Vet</strong> en <em>cursief</em></p>'
            '<script>alert("onveilig")</script>'
            '<a href="javascript:alert(1)" onmouseover="alert(1)">link</a>'
        )
        self.assertIn("<h2>Tegoed</h2>", sanitized)
        self.assertIn("<strong>Vet</strong>", sanitized)
        self.assertIn("<em>cursief</em>", sanitized)
        self.assertNotIn("script", sanitized)
        self.assertNotIn("alert", sanitized)
        self.assertNotIn("javascript", sanitized)
        self.assertNotIn("onmouseover", sanitized)
        self.assertEqual(sanitized.count("<a>"), 1)

    def test_browser_divs_and_palette_colors_are_normalized(self):
        sanitized = sanitize_credits_html(
            '<div>Eerste regel</div>'
            '<font color="rgb(188, 72, 38)">Oranje</font>'
            '<span style="color: #247154">Groen</span>'
            '<span style="position:fixed;color:red">Niet toegestaan</span>'
        )
        self.assertIn("<p>Eerste regel</p>", sanitized)
        # Kleuren als class, niet als style-attribuut: de CSP staat geen
        # inline stijlen meer toe (FB-012). Oude opgeslagen tekst wordt omgezet.
        self.assertIn('<span class="rt-color-orange">Oranje</span>', sanitized)
        self.assertIn('<span class="rt-color-green">Groen</span>', sanitized)
        self.assertIn("<span>Niet toegestaan</span>", sanitized)
        self.assertNotIn("position", sanitized)
        self.assertNotIn("style=", sanitized)

    def test_editor_color_classes_survive_and_unknown_classes_do_not(self):
        sanitized = sanitize_credits_html(
            '<span class="rt-color-red">Rood</span><span class="evil rt-color-ink">Blauw</span>'
            '<span class="position-fixed">Weg</span>'
        )
        self.assertEqual(
            sanitized,
            '<span class="rt-color-red">Rood</span><span class="rt-color-ink">Blauw</span>'
            "<span>Weg</span>",
        )

    def test_unknown_elements_and_attributes_cannot_break_out(self):
        sanitized = sanitize_credits_html(
            '<p><strong>Voor<img src=x onerror=alert(1)>na</strong>'
            '<iframe srcdoc="<script>bad</script>">verborgen</iframe></p>'
        )
        self.assertEqual(sanitized, "<p><strong>Voorna</strong></p>")

    def test_existing_plain_text_is_converted_to_readable_paragraphs(self):
        sanitized = sanitize_credits_html("Eerste regel\nTweede regel\n\nNieuw blok")
        self.assertEqual(
            sanitized,
            "<p>Eerste regel<br>Tweede regel</p><p>Nieuw blok</p>",
        )

    def test_placeholder_still_works_if_part_was_formatted(self):
        content = (
            "<p>Je hebt %AANTAL_<strong>UREN</strong>_GOEDGEKEURD uur, "
            "%10*AANTAL_UREN_<em>GOEDGEKEURD</em> munten en de mijlpaal "
            "%MINIMAAL_2_<span style=\"color: #247154\">UREN</span>_GEHAALD "
            "is bereikt.</p>"
        )
        rendered = render_credits_content(content, 150)
        self.assertIn("Je hebt 2,5 uur", rendered)
        self.assertIn("25 munten", rendered)
        self.assertIn("mijlpaal wel is bereikt", rendered)
        self.assertNotIn("%AANTAL", rendered)
        self.assertNotIn("%MINIMAAL", rendered)


class PlatformCustomizationTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="platformbeheer",
            full_name="Puck Platform",
            is_volunteer=False,
            is_admin=True,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def test_default_platform_identity_is_used_in_manifest_and_page(self):
        manifest = self.client.get(reverse("manifest")).json()
        self.assertEqual(manifest["name"], "FeestBouwers")
        self.assertEqual(manifest["description"], "We gaan een feestje bouwen!")
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "FeestBouwers")
        self.assertContains(page, "We gaan een feestje bouwen!")

    def test_admin_can_update_name_and_slogan_with_a_recent_passkey(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("platform_settings_edit"),
            {
                "name": "Samen Sterk",
                "slogan": "Iedere minuut telt.",
            },
        )
        self.assertRedirects(response, reverse("platform_settings_edit"))
        platform = PlatformSettings.objects.get(pk=1)
        self.assertEqual(platform.name, "Samen Sterk")
        self.assertEqual(platform.updated_by, self.admin)
        dashboard = self.client.get(reverse("dashboard"))
        self.assertContains(dashboard, "Samen Sterk")
        self.assertContains(dashboard, "Iedere minuut telt.")
        manifest = self.client.get(reverse("manifest")).json()
        self.assertEqual(manifest["name"], "Samen Sterk")
        self.assertEqual(manifest["description"], "Iedere minuut telt.")
        self.assertTrue(
            AuditEvent.objects.filter(action="platform.updated").exists()
        )

    def test_platform_update_without_confirmation_is_rejected(self):
        response = self.client.post(
            reverse("platform_settings_edit"),
            {"name": "Niet opslaan", "slogan": "Geen bevestiging"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(PlatformSettings.objects.exists())
        platform = PlatformSettings.current()
        self.assertEqual(platform.name, "FeestBouwers")
        self.assertEqual(platform.slogan, "We gaan een feestje bouwen!")

    def test_platform_text_is_escaped_in_html(self):
        PlatformSettings.objects.create(
            pk=1,
            name="<script>naam</script>",
            slogan='"><img src=x onerror=alert(1)>',
        )
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, "<script>naam</script>", html=False)
        self.assertNotContains(
            response,
            '"><img src=x onerror=alert(1)>',
            html=False,
        )
        self.assertContains(response, "&lt;script&gt;naam&lt;/script&gt;", html=False)
