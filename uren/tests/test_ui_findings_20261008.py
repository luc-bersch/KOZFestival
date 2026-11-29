"""UI- en toegankelijkheidspunten uit de audit van 8 oktober 2026."""

import re
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings
from freezegun import freeze_time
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
        # "Alles" en niet de huidige week: de dienst is morgen, en op zondag
        # valt morgen in de volgende week. Zonder dit faalde de test elke zondag.
        html = self.client.get(reverse("admin_shifts") + "?week=alles").content.decode()
        confirms = [attrs["data-confirm"] for _, attrs in elements(html) if "data-confirm" in attrs]
        texts = [text for text in confirms if "dienst van" in text.lower()]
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


class LabelTargetTests(TestCase):
    """FB-015 en FB-016: labels en namen wijzen naar het goede element."""

    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_admin=True)
        self.client.force_login(self.admin)

    def test_the_shift_page_has_unique_ids_and_filter_labels_point_to_the_filter(self):
        html = self.client.get(reverse("admin_shifts")).content.decode()
        ids = [attrs["id"] for _, attrs in elements(html) if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)), sorted({i for i in ids if ids.count(i) > 1}))
        self.assertIn('for="filter_volunteer"', html)
        self.assertIn('id="filter_volunteer"', html)
        # De filter werkt nog met dezelfde parameternamen.
        self.assertEqual(self.client.get(reverse("admin_shifts"), {"volunteer": self.admin.pk}).status_code, 200)

    def test_the_brand_link_is_named_by_its_visible_text(self):
        html = self.client.get(reverse("dashboard"), follow=True).content.decode()
        # Sinds 2.0: het merk staat in de zijbalk (zichtbare naam) en in de
        # bovenbalk van de telefoon (naam alleen voor schermlezers).
        brand_classes = ("drawer-brand", "top-bar-brand")
        brand = [attrs for tag, attrs in elements(html) if tag == "a" and attrs.get("class") in brand_classes]
        self.assertEqual(sorted(attrs["class"] for attrs in brand), sorted(brand_classes))
        for attrs in brand:
            self.assertNotIn("aria-label", attrs)
            self.assertEqual(attrs["href"], reverse("start"))
        drawer = html.split('class="drawer-brand"', 1)[1].split("</a>", 1)[0]
        self.assertIn("<span>FeestBouwers</span>", drawer)
        top = html.split('class="top-bar-brand"', 1)[1].split("</a>", 1)[0]
        self.assertIn('<span class="visually-hidden">FeestBouwers</span>', top)
        # Het logo-plaatje zelf heeft een lege alt: de naam staat ernaast.
        self.assertIn('alt=""', drawer)


class DutchDateTests(TestCase):
    """FB-017: "07 Okt 2026" werd "7 okt 2026"."""

    def test_no_template_uses_a_capitalised_month_abbreviation(self):
        offenders = [
            str(path.relative_to(TEMPLATES))
            for path in TEMPLATES.rglob("*.html")
            if re.search(r"""date:["']d M""", path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [])

    # The dashboard shows this month by default; run in October 2026.
    @freeze_time("2026-10-20 12:00:00 UTC")
    def test_the_dashboard_writes_dates_the_dutch_way(self):
        from datetime import datetime

        from uren.models import TimeEntry

        volunteer = user(username="vera")
        self.client.force_login(volunteer)
        start = timezone.make_aware(datetime(2026, 10, 7, 9, 0))
        TimeEntry.objects.create(volunteer=volunteer, started_at=start, ended_at=start + timedelta(hours=2),
                                 source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.PENDING)
        html = self.client.get(reverse("my_hours")).content.decode()
        self.assertIn("wo 7 okt", html)
        self.assertNotIn("07 Okt", html)


class NotificationStripTests(TestCase):
    """FB-020: de meldingenstrook duwde de klokactie omlaag."""

    def setUp(self):
        from uren.models import Notification

        self.volunteer = user(username="vera")
        Notification.objects.create(user=self.volunteer, title="Welkom", body="Fijn dat je er bent")
        self.client.force_login(self.volunteer)

    def test_the_strip_shows_on_ordinary_pages(self):
        self.assertContains(self.client.get(reverse("dashboard")), "data-notification-strip")

    def test_not_on_the_clock_confirmation(self):
        from uren.models import Kiosk
        from uren.security import issue_qr_payload

        kiosk = Kiosk.objects.create(name="K", location=location(), credential_hash="configured")
        token, _ = issue_qr_payload(kiosk)
        response = self.client.get(reverse("qr_scan"), {"code": token}, follow=True)
        self.assertEqual(response.redirect_chain[-1][0], reverse("clock_confirm"))
        self.assertNotContains(response, "data-notification-strip")

    def test_not_on_error_pages(self):
        response = self.client.get("/bestaat-niet/")
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, "data-notification-strip", status_code=404)
        scan = self.client.get(reverse("qr_scan"), {"code": "ongeldig"})
        self.assertEqual(scan.status_code, 403)
        self.assertNotContains(scan, "data-notification-strip", status_code=403)
