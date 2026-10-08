"""UI- en toegankelijkheidspunten uit de audit van 8 oktober 2026."""

import re
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import Shift

from .factories import location, mark_recent, passkey, user

TEMPLATES = Path(settings.BASE_DIR) / "templates"


class Attributes(HTMLParser):
    """Verzamelt per tag de (al ontsleutelde) attributen."""

    def __init__(self):
        super().__init__()
        self.elements = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


def elements(html):
    parser = Attributes()
    parser.feed(html)
    return parser.elements


class ConfirmTextTests(TestCase):
    """FB-006: `escapejs` in een HTML-attribuut liet `\\u002D` en `\\u0027` staan."""

    def test_no_confirm_attribute_uses_escapejs(self):
        offenders = [
            str(path.relative_to(TEMPLATES))
            for path in TEMPLATES.rglob("*.html")
            if re.search(r'data-confirm="[^"]*escapejs', path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [])

    def test_a_name_with_hyphen_and_apostrophe_reads_naturally(self):
        admin = user(username="beheer", full_name="Bea Beheer", is_admin=True)
        mark_recent(self.client, passkey(admin))
        self.client.force_login(admin)
        person = user(username="anne", full_name="Anne-Marie van 't Hof")
        start = timezone.now() + timedelta(days=1)
        Shift.objects.create(volunteer=person, location=location(), starts_at=start,
                             ends_at=start + timedelta(hours=4), created_by=admin)
        html = self.client.get(reverse("admin_shifts")).content.decode()
        confirms = [attrs["data-confirm"] for _, attrs in elements(html) if "data-confirm" in attrs]
        texts = [text for text in confirms if "dienst van" in text]
        self.assertEqual(len(texts), 1)
        self.assertIn("Anne-Marie van 't Hof", texts[0])
        self.assertNotIn("\\u", texts[0])


class StylePolicyTests(TestCase):
    """FB-012: geen `style-src 'unsafe-inline'` meer, en geen inline stijlen."""

    def test_the_csp_does_not_allow_inline_styles(self):
        response = self.client.get(reverse("login"))
        policy = response["Content-Security-Policy"]
        self.assertIn("style-src 'self'", policy)
        self.assertNotIn("unsafe-inline", policy)

    def test_no_template_uses_a_style_attribute_or_element(self):
        offenders = [
            str(path.relative_to(TEMPLATES))
            for path in TEMPLATES.rglob("*.html")
            if re.search(r"\sstyle=|<style[\s>]", path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [])

    def test_htmx_does_not_inject_its_indicator_styles(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, '"includeIndicatorStyles": false')
