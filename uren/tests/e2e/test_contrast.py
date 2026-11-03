"""Tekstcontrast van de kiosk-eyebrow en de badge *Lopend* (FB-014).

axe-core mat in de audit 2,55:1 voor URENREGISTRATIE op de donkerblauwe kiosk
en 4,13:1 voor de badge *Lopend*. WCAG AA vraagt 4,5:1. Deze test rekent het
contrast zelf uit met de berekende kleuren, inclusief de halfdoorzichtige
achtergrond van de badge.
"""

from datetime import timedelta

import pytest
from django.utils import timezone
from playwright.sync_api import sync_playwright

from uren.models import Kiosk, Location, TimeEntry, User
from uren.security import hash_token

CONTRAST = """
el => {
  const parse = value => {
    const parts = value.match(/[\\d.]+/g).map(Number);
    return {r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1};
  };
  // Achtergrond: van het element naar boven, halfdoorzichtige lagen gemengd.
  const layers = [];
  for (let node = el; node; node = node.parentElement) {
    const bg = parse(getComputedStyle(node).backgroundColor);
    if (bg.a > 0) layers.push(bg);
    if (bg.a >= 1) break;
  }
  let base = {r: 255, g: 255, b: 255};
  for (const layer of layers.reverse()) {
    base = {
      r: layer.r * layer.a + base.r * (1 - layer.a),
      g: layer.g * layer.a + base.g * (1 - layer.a),
      b: layer.b * layer.a + base.b * (1 - layer.a),
    };
  }
  const fg = parse(getComputedStyle(el).color);
  const lum = c => {
    const ch = [c.r, c.g, c.b].map(v => v / 255).map(v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
  };
  const [hi, lo] = [lum(fg), lum(base)].sort((a, b) => b - a);
  return (hi + 0.05) / (lo + 0.05);
}
"""


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_kiosk_eyebrow_and_running_badge_meet_aa(live_server):
    place = Location.objects.create(name="Ingang")
    kiosk = Kiosk.objects.create(name="Poort", location=place,
                                 enrollment_token_hash=hash_token("koppeltoken"),
                                 enrollment_expires_at=timezone.now() + timedelta(minutes=10))
    volunteer = User.objects.create_user(username="contrast", password="Contrast-test-password-42",
                                         full_name="Cora Contrast", status="active")
    TimeEntry.objects.create(volunteer=volunteer, started_at=timezone.now() - timedelta(hours=1),
                             source=TimeEntry.Source.QR, status=TimeEntry.Status.OPEN, start_location=place)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(f"{live_server.url}/kiosk/{kiosk.pk}/enroll/koppeltoken/")
        page.get_by_role("button", name="Ja, koppelen").click()
        page.wait_for_url(f"{live_server.url}/kiosk/{kiosk.pk}/")
        # Sinds november 2026 geen eyebrow meer; de oranje stapnummers en de
        # uitlegregel zijn de kleinste gekleurde tekst op de kiosk.
        for selector in (".kiosk-steps b", ".kiosk-fallback"):
            assert page.locator(selector).first.evaluate(CONTRAST) >= 4.5, selector

        for scheme in ("light", "dark"):
            context = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme)
            user_page = context.new_page()
            user_page.goto(f"{live_server.url}/inloggen/")
            user_page.get_by_label("Gebruikersnaam").fill(volunteer.username)
            user_page.get_by_label("Wachtwoord", exact=True).fill("Contrast-test-password-42")
            user_page.get_by_role("button", name="Inloggen", exact=True).click()
            user_page.wait_for_url(f"{live_server.url}/")
            user_page.goto(f"{live_server.url}/mijn-uren/")
            # Sinds 2.0 heet de badge *Bezig* (.tag.live).
            badge = user_page.locator(".tag.live").first
            assert badge.inner_text().strip().lower() == "bezig"
            assert badge.evaluate(CONTRAST) >= 4.5, scheme
            context.close()
        browser.close()
