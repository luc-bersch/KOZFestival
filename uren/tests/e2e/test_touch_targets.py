"""Ieder bedienbaar element haalt 44×44 CSS-pixels op een telefoon (FB-013).

De README belooft dat voor elke pagina; de eerdere controles keken per pagina
naar één knop. Deze test loopt alle pagina's van een vrijwilliger en een
beheerder af op 390×844 en meet elk zichtbaar bedienbaar element. Bij een
aankruisvakje of keuzerondje telt het label waar het in staat: daar tikt je
vinger op.
"""

from datetime import timedelta

import pytest
from django.utils import timezone
from playwright.sync_api import sync_playwright

from uren.models import (
    CreditRule,
    CreditsPage,
    CreditType,
    Location,
    Notification,
    PlatformSettings,
    Shift,
    TimeEntry,
    User,
)

PASSWORD = "Touch-target-password-42"

MEASURE = """
() => {
  const visible = el => {
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none") return false;
    const box = el.getBoundingClientRect();
    return box.width > 0 && box.height > 0;
  };
  const targetFor = el => {
    if (el.matches("input[type=checkbox], input[type=radio]")) {
      return el.closest("label") || (el.id && document.querySelector(`label[for="${el.id}"]`)) || el;
    }
    return el;
  };
  const seen = new Set();
  const small = [];
  const selector = "a[href], button, summary, select, input:not([type=hidden]), textarea, [role=button]";
  for (const el of document.querySelectorAll(selector)) {
    if (!visible(el)) continue;
    // Tekst in de editor van de tegoedenpagina is inhoud, geen bediening.
    if (el.closest("[contenteditable=true], .reading-page")) continue;
    // De skiplink staat buiten beeld tot hij focus krijgt.
    if (el.classList.contains("skip-link")) continue;
    const target = targetFor(el);
    if (seen.has(target)) continue;
    seen.add(target);
    const box = target.getBoundingClientRect();
    if (box.height < 44 || box.width < 44) {
      const text = (target.innerText || target.getAttribute("aria-label") || target.name || target.id || "").trim().slice(0, 40);
      small.push(`${target.tagName.toLowerCase()}.${[...target.classList].join(".")} "${text}" ${Math.round(box.width)}x${Math.round(box.height)}`);
    }
  }
  return small;
}
"""


def login(page, base, username):
    page.goto(f"{base}/inloggen/")
    page.get_by_label("Gebruikersnaam").fill(username)
    page.get_by_label("Wachtwoord", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Inloggen", exact=True).click()
    page.wait_for_url(f"{base}/")


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_every_control_is_at_least_44_by_44_on_a_phone(live_server):
    admin = User.objects.create_user(username="touch-admin", password=PASSWORD, full_name="Toon Beheer",
                                     status="active", is_admin=True, is_controller=True)
    volunteer = User.objects.create_user(username="touch-vrijwilliger", password=PASSWORD,
                                         full_name="Anne-Marie van 't Hof", status="active")
    place = Location.objects.create(name="Hoofdpodium")
    PlatformSettings.objects.update_or_create(pk=1, defaults={"name": "FeestBouwers"})
    CreditsPage.objects.update_or_create(pk=1, defaults={"enabled": True, "content": "<p>Tegoeden</p>"})
    money, _ = CreditType.objects.get_or_create(key="uitbetaling", defaults={
        "name": "Uitbetaling", "unit": "money", "decimals": 2, "payable": True,
    })
    CreditRule.objects.create(credit_type=money, name="Uurtarief", amount=5)
    start = timezone.now() - timedelta(hours=5)
    for account in (admin, volunteer):
        TimeEntry.objects.create(volunteer=account, started_at=start, ended_at=start + timedelta(hours=2),
                                 source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.PENDING)
    Shift.objects.create(volunteer=volunteer, location=place, starts_at=start + timedelta(days=1),
                         ends_at=start + timedelta(days=1, hours=4), created_by=admin)
    Notification.objects.create(user=volunteer, title="Welkom", body="Fijn dat je er bent")

    volunteer_pages = ["/", "/uren/handmatig/", "/passkeys/", "/tegoeden/", "/privacy/"]
    admin_pages = [
        "/beheer/?deel=beoordelen", "/beheer/?deel=signalen", "/beheer/?deel=uren",
        "/beheer/?deel=werk", "/beheer/?deel=rondes", "/beheer/?deel=downloaden",
        "/beheer/accounts/", "/beheer/apparaten/", "/beheer/pasjes/", "/beheer/rooster/",
        "/beheer/activiteiten/", "/beheer/tegoeden/", "/beheer/tegoeden/soorten/",
        "/beheer/tegoeden/regels/", "/beheer/tegoeden/dagen/", "/beheer/tegoeden/saldi/",
        "/beheer/tegoeden/uitbetalen/", "/beheer/platform/", "/beheer/pauzes/",
        "/beheer/beveiliging/", "/controle/rondes/starten/",
    ]
    problems = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for account, pages in ((None, ["/inloggen/", "/wachtwoord/hulp/", "/privacy/"]),
                               (volunteer, volunteer_pages), (admin, admin_pages)):
            context = browser.new_context(viewport={"width": 390, "height": 844})
            page = context.new_page()
            if account is not None:
                login(page, live_server.url, account.username)
            for path in pages:
                page.goto(f"{live_server.url}{path}")
                # Gevouwen panelen tellen ook: open ze, zodat hun inhoud meetelt.
                page.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
                small = page.evaluate(MEASURE)
                if small:
                    problems[f"{account.username if account else 'anoniem'} {path}"] = small
            context.close()
        browser.close()
    assert problems == {}, "\n".join(f"{where}: {items}" for where, items in problems.items())
