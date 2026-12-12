"""Afspraken die voor élke pagina gelden, gemeten in een echte browser.

Eén rondgang langs alle pagina's van een anonieme bezoeker, een vrijwilliger
en een beheerder op 390×844, met drie controles:

* ieder bedienbaar element haalt 44×44 CSS-pixels (FB-013). De README belooft
  dat; de eerdere controles keken per pagina naar één knop. Bij een
  aankruisvakje of keuzerondje telt het label: daar tikt je vinger op;
* geen dubbele id's: dan wijst een label naar het veld van een ander
  formulier (FB-015);
* de toegankelijke naam bevat de zichtbare tekst, zodat spraakbediening
  ("klik …") het element vindt (WCAG 2.5.3, FB-016).
"""

from datetime import timedelta

import pytest
from django.utils import timezone
from playwright.sync_api import sync_playwright

from django.urls import reverse

from uren.models import (
    CreditEntry,
    CreditRule,
    CreditsPage,
    CreditType,
    Kiosk,
    Location,
    Notification,
    PlatformSettings,
    Shift,
    SpecialDay,
    TimeEntry,
    User,
)

PASSWORD = "Touch-target-password-42"

DUPLICATE_IDS = """
() => {
  const counts = {};
  for (const el of document.querySelectorAll("[id]")) counts[el.id] = (counts[el.id] || 0) + 1;
  return Object.entries(counts).filter(([, n]) => n > 1).map(([id, n]) => `${id} ×${n}`);
}
"""

NAME_MISMATCH = """
() => {
  const norm = text => (text || "").toLowerCase().replace(/\\s+/g, " ").replace(/[^\\p{L}\\p{N} ]/gu, "").trim();
  const wrong = [];
  // Alleen bedieningselementen die hun naam uit hun inhoud halen; voor een
  // nav of section met een aria-label geldt WCAG 2.5.3 niet.
  const widgets = "a[aria-label], button[aria-label], summary[aria-label], [role=button][aria-label], [role=link][aria-label], [role=tab][aria-label]";
  for (const el of document.querySelectorAll(widgets)) {
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height) continue;
    // Alleen tekst die echt te zien is, zonder delen die voor hulpmiddelen
    // verborgen zijn.
    const clone = el.cloneNode(true);
    clone.querySelectorAll("[aria-hidden=true]").forEach(node => node.remove());
    const visible = norm(clone.textContent);
    // Eén teken (B, I, U, ×) is een symbool, geen leesbaar label; axe slaat
    // dat om dezelfde reden over.
    if (visible.replace(/ /g, "").length <= 1) continue;
    if (!norm(el.getAttribute("aria-label")).includes(visible)) {
      wrong.push(`${el.tagName.toLowerCase()} aria-label="${el.getAttribute("aria-label")}" toont "${clone.textContent.trim().slice(0, 40)}"`);
    }
  }
  return wrong;
}
"""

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
    // Een lijstrij (docs/UI.md): de link in de titel rekt met ::after uit
    // over de hele rij; daar tikt je vinger op. De rij moet dan 44×44 halen.
    if (el.matches(".item-link") && getComputedStyle(el, "::after").position === "absolute") {
      for (let node = el.parentElement; node; node = node.parentElement) {
        if (getComputedStyle(node).position !== "static") return node;
      }
    }
    return el;
  };
  const seen = new Set();
  const small = [];
  const selector = "a[href], button, summary, select, input:not([type=hidden]), textarea, [role=button]";
  for (const el of document.querySelectorAll(selector)) {
    if (!visible(el)) continue;
    // Tekst in de editor van de tegoedenpagina is inhoud, geen bediening.
    if (el.closest("[contenteditable=true], .reading-page, .rich-content")) continue;
    // De skiplink staat buiten beeld tot hij focus krijgt.
    if (el.classList.contains("skip-link")) continue;
    const target = targetFor(el);
    if (seen.has(target)) continue;
    seen.add(target);
    const box = target.getBoundingClientRect();
    if (box.height < 44 || box.width < 44) {
      const text = (target.innerText || target.getAttribute("aria-label") || target.name || target.id || "").trim().slice(0, 40);
      small.push(`${target.tagName.toLowerCase()}.${[...target.classList].join(".")} "${text}" ${+box.width.toFixed(3)}x${+box.height.toFixed(3)}`);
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


def walk(live_server, script, viewport=None):
    """Draai ``script`` op elke pagina; geef per pagina wat het vond."""
    viewport = viewport or {"width": 390, "height": 844}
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
    # Detailpagina's met losse links (UI-FB-16): terug-links onder een
    # uitlegblok en namen in de wachtrij van Uitbetalen.
    kiosk = Kiosk.objects.create(name="Scherm ingang", location=place)
    day = SpecialDay.objects.create(key="opbouw", name="Opbouwdag", starts_at=start,
                                    ends_at=start + timedelta(hours=8), created_by=admin)
    CreditEntry.objects.create(user=volunteer, credit_type=money, kind="adjustment", amount=10,
                               hours_cycle=volunteer.current_hours_cycle, reason="Test", created_by=admin)

    volunteer_pages = ["/", "/uren/handmatig/", "/passkeys/", "/tegoeden/", "/privacy/"]
    admin_pages = [
        "/beheer/?deel=beoordelen", "/beheer/?deel=signalen", "/beheer/?deel=uren",
        "/beheer/?deel=werk", "/beheer/?deel=rondes", "/beheer/?deel=downloaden",
        "/beheer/accounts/", "/beheer/apparaten/", "/beheer/pasjes/", "/beheer/planning/",
        "/beheer/activiteiten/", "/beheer/tegoeden/", "/beheer/tegoeden/soorten/",
        "/beheer/tegoeden/regels/", "/beheer/tegoeden/dagen/", "/beheer/tegoeden/saldi/",
        "/beheer/tegoeden/uitbetalen/", "/beheer/platform/", "/beheer/pauzes/",
        "/beheer/beveiliging/", "/controle/rondes/starten/",
        reverse("location_edit", args=[place.pk]), reverse("kiosk_edit", args=[kiosk.pk]),
        reverse("special_day_edit", args=[day.pk]),
    ]
    found = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for account, pages in ((None, ["/inloggen/", "/wachtwoord/hulp/", "/privacy/"]),
                               (volunteer, volunteer_pages), (admin, admin_pages)):
            context = browser.new_context(viewport=viewport)
            page = context.new_page()
            if account is not None:
                login(page, live_server.url, account.username)
            for path in pages:
                page.goto(f"{live_server.url}{path}")
                # Gevouwen panelen tellen ook: open ze, zodat hun inhoud meetelt.
                page.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
                # Een sheet schuift op met een animatie; meet de eindstand.
                page.evaluate("() => document.getAnimations().forEach(a => { try { a.finish(); } catch (e) {} })")
                result = page.evaluate(script)
                if result:
                    found[f"{account.username if account else 'anoniem'} {path}"] = result
            context.close()
        browser.close()
    return found


def report(found):
    return "\n".join(f"{where}: {items}" for where, items in found.items())


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_every_control_is_at_least_44_by_44_on_a_phone(live_server):
    found = walk(live_server, MEASURE)
    assert found == {}, report(found)


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_every_control_is_at_least_44_by_44_on_a_tablet(live_server):
    """De audit van 9 oktober vond op een tablet nog kleinere raakvlakken (UI-FB-16)."""
    found = walk(live_server, MEASURE, viewport={"width": 820, "height": 1180})
    assert found == {}, report(found)


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_no_page_has_duplicate_ids(live_server):
    found = walk(live_server, DUPLICATE_IDS)
    assert found == {}, report(found)


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_accessible_names_contain_the_visible_text(live_server):
    found = walk(live_server, NAME_MISMATCH)
    assert found == {}, report(found)
