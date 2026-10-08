"""Zonder `style-src 'unsafe-inline'` mag geen pagina een CSP-schending geven (FB-012)."""

import pytest
from playwright.sync_api import sync_playwright

from uren.models import CreditsPage, PlatformSettings, User


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_colored_credit_text_and_htmx_pages_render_without_csp_violations(live_server):
    admin = User.objects.create_user(username="csp-admin", password="Csp-test-password-42",
                                     full_name="Csp Beheer", status="active", is_admin=True)
    PlatformSettings.objects.update_or_create(pk=1, defaults={"name": "FeestBouwers"})
    CreditsPage.objects.update_or_create(pk=1, defaults={
        "enabled": True,
        # Oude opslag met een style-attribuut én de nieuwe class.
        "content": '<p><span style="color: #247154">Groen</span> en <span class="rt-color-red">rood</span></p>',
    })
    violations = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for scheme in ("light", "dark"):
            page = browser.new_page(color_scheme=scheme)
            page.on("console", lambda message: violations.append(message.text)
                    if "Content Security Policy" in message.text else None)
            page.goto(f"{live_server.url}/inloggen/")
            page.get_by_label("Gebruikersnaam").fill(admin.username)
            page.get_by_label("Wachtwoord", exact=True).fill("Csp-test-password-42")
            page.get_by_role("button", name="Inloggen", exact=True).click()
            page.wait_for_url(f"{live_server.url}/")
            page.goto(f"{live_server.url}/tegoeden/")
            green = page.locator(".rt-color-green")
            assert green.count() == 1
            color = green.evaluate("node => getComputedStyle(node).color")
            assert color == ("rgb(36, 113, 84)" if scheme == "light" else "rgb(121, 201, 167)")
            for path in ("/beheer/", "/beheer/tegoeden/", "/"):
                page.goto(f"{live_server.url}{path}")
                page.wait_for_load_state("networkidle")
            page.close()
        browser.close()
    assert violations == []
