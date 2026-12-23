"""Het ontwerpsysteem (docs/UI.md) geldt op elke pagina.

Deze test loopt per rol alle bereikbare pagina's af, op de drie schermklassen
(OnePlus Open dicht 335 px, open 680 px, laptop 1440 px), en controleert per
pagina dezelfde afspraken. Een nieuwe pagina die er anders uitziet of anders
werkt, valt hier direct op:

* niets scrollt zijwaarts;
* precies één zichtbare paginatitel (h1);
* hoogstens één gevulde hoofdknop in beeld (dialogen en sheets tellen apart);
* elke knop is een van de componenten (button, icon-button, fab, chip, ...);
* een knop met alleen een icoon heeft een toegankelijke naam;
* raakvlakken minstens 44×44 px;
* tekst minstens 12 px, alleen de lettergroottes en -diktes uit de schaal;
* kopjes van secties overal even groot;
* knoppen, chips en velden naast elkaar zijn even hoog (ook in sheets);
* geen klassen uit het oude ontwerp (1.x) meer.
"""
from collections import deque
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.test import Client
from django.utils import timezone
from playwright.sync_api import sync_playwright

from uren import planning
from uren.models import (
    AttendanceRound,
    CreditsPage,
    Kiosk,
    NFCTag,
    PasskeyRecovery,
    PayoutAccount,
    Shift,
    TimeEntry,
    User,
    VolunteerBadge,
)
from uren.security import hash_token
from uren.tests.factories import location, passkey, user
from uren.tests.test_ui_inventory import SKIP_FOLLOW, _Collector, _url_name

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

VIEWPORTS = {"dicht": (335, 746), "open": (680, 732), "laptop": (1440, 900)}

# Pagina's die bewust buiten het ontwerpsysteem vallen.
# De bezoekersapp heeft een eigen ontwerp; het voorbeeld toont die app.
EXEMPT = {"poster", "kiosk_display", "kiosk_enroll", "bezoekers_preview"}

CHECKS = r"""
() => {
  const problems = [];
  const vw = document.documentElement.clientWidth;
  const shown = el => {
    if (el.closest('dialog:not([open]), details:not([open]) > :not(summary), [hidden]')) return false;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    const st = getComputedStyle(el);
    return st.visibility !== 'hidden' && st.display !== 'none' && st.opacity !== '0';
  };
  const label = el => (el.getAttribute('aria-label') || el.innerText || el.value || el.name || el.tagName).trim().slice(0, 40);

  if (document.documentElement.scrollWidth > vw + 1) problems.push('scrolt zijwaarts');

  const titles = [...document.querySelectorAll('h1')].filter(shown);
  if (titles.length !== 1) problems.push(`${titles.length} paginatitels`);

  const filled = [...document.querySelectorAll('.button.filled')].filter(shown)
    .filter(el => !el.closest('dialog, details.sheet > .sheet-panel'));
  if (filled.length > 1) problems.push('meer dan één gevulde knop: ' + filled.map(label).join(' | '));

  const legacy = ['page-heading', 'crew-card', 'form-panel', 'registration-label', 'row-menu',
    'creation-panel', 'help-tip', 'back-link', 'data-section', 'section-heading', 'eyebrow',
    'table-wrap', 'plain-list', 'state-page', 'crew-muted', 'form-layout', 'context-note',
    'site-header', 'main-nav', 'tab-bar', 'page-shell', 'toggle-field', 'review-actions'];
  for (const cls of legacy) if (document.querySelector('.' + cls)) problems.push('oude klasse .' + cls);
  for (const old of ['primary', 'secondary', 'small', 'light'])
    if (document.querySelector('.button.' + old)) problems.push('oude knopvariant .button.' + old);

  const components = ['button', 'icon-button', 'fab', 'chip', 'menu-item', 'item-button', 'outcome',
    'link-button', 'list-item', 'top-bar-back', 'message-close', 'nav-bar', 'drawer-list'];
  for (const el of document.querySelectorAll('button, a.button, summary')) {
    if (!shown(el)) continue;
    if (el.closest('.help, .expand, .drawer-list, .qr-scanner-dialog, .copy-field, .segmented, .rich-editor-toolbar, .share-card')) continue;
    if (!components.some(c => el.classList.contains(c))) problems.push('knop zonder component: ' + label(el));
  }
  for (const el of document.querySelectorAll('.icon-button')) {
    if (shown(el) && !(el.getAttribute('aria-label') || el.innerText.trim())) problems.push('icoonknop zonder naam');
  }

  for (const el of document.querySelectorAll('a, button, summary, select, textarea, input:not([type=hidden]):not([type=checkbox]):not([type=radio])')) {
    if (!shown(el)) continue;
    if (el.tagName === 'A' && !el.matches('.button, .icon-button, .fab, .chip, .menu-item, .top-bar-back, .item-link, [class*=nav], .drawer-brand, .top-bar-brand, .auth-brand, .tabs a, .segmented > *, .stat'))
      continue;  // links in lopende tekst
    if (el.matches('.item-link')) continue;  // de hele rij is het raakvlak
    const r = el.getBoundingClientRect();
    if (r.height < 43.5 || r.width < 43.5) problems.push(`raakvlak ${Math.round(r.width)}×${Math.round(r.height)}: ${label(el)}`);
  }

  const sizes = new Set([12, 13, 14, 16, 22, 24, 28]);
  const weights = new Set(['400', '500', '600']);
  const seen = new Set();
  for (const el of document.querySelectorAll('body *')) {
    if (!shown(el) || el.closest('svg, .poster-sheet')) continue;
    const text = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (!text) continue;
    const st = getComputedStyle(el);
    const size = Math.round(parseFloat(st.fontSize) * 2) / 2;
    const display = st.fontFamily.includes('Bebas');
    if (size < 12) problems.push(`tekst ${size}px: ${label(el)}`);
    else if (!display && !sizes.has(size) && !seen.has('s' + size)) { seen.add('s' + size); problems.push(`lettergrootte ${size}px buiten de schaal: ${label(el)}`); }
    if (!display && !weights.has(st.fontWeight) && !seen.has('w' + st.fontWeight)) { seen.add('w' + st.fontWeight); problems.push(`letterdikte ${st.fontWeight}: ${label(el)}`); }
  }

  const sectionHeads = [...document.querySelectorAll('.section-head h2, .section > h2')].filter(shown);
  for (const h of sectionHeads) {
    if (getComputedStyle(h).fontSize !== '24px') problems.push('sectiekop niet 24px: ' + label(h));
  }
  return problems;
}
"""


# Knoppen, chips en velden in dezelfde rij hebben dezelfde zichtbare hoogte.
# Bij een chip telt het omlijnde vlak (::before), niet het raakvlak van 44 px.
# Een icoonknop zonder eigen vlak (alleen een icoon) telt niet mee.
HEIGHTS = r"""
() => {
  const sel = '.button, .chip, .icon-button, .segmented label, select, summary.button, '
    + 'input:not([type=hidden]):not([type=checkbox]):not([type=radio])';
  const box = el => {
    if (el.closest('dialog:not([open]), details:not([open]) > :not(summary), [hidden]')) return null;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return null;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none') return null;
    if (el.matches('.icon-button') && st.backgroundColor === 'rgba(0, 0, 0, 0)' && st.borderTopWidth === '0px') return null;
    let top = r.top, h = r.height;
    if (el.matches('.chip')) {
      const b = getComputedStyle(el, '::before');
      const t = parseFloat(b.top) || 0, bottom = parseFloat(b.bottom) || 0;
      top += t; h -= t + bottom;
    }
    return {h, mid: top + h / 2, el};
  };
  const name = el => (el.getAttribute('aria-label') || el.innerText || el.placeholder || el.name || el.tagName)
    .trim().replace(/\s+/g, ' ').slice(0, 30);
  const problems = new Set();
  const parents = new Set([...document.querySelectorAll(sel)].map(el => el.parentElement));
  for (const parent of parents) {
    const items = [];
    for (const child of parent.children) {
      // Een knop in een eigen formuliertje telt mee in de rij van dat formulier.
      const el = child.matches(sel) ? child
        : (child.children.length === 1 || child.tagName === 'FORM') && child.querySelector(':scope > .button, :scope > .chip');
      const b = el && box(el);
      if (b) items.push(b);
    }
    for (let i = 0; i < items.length; i++) for (let j = i + 1; j < items.length; j++) {
      const a = items[i], b = items[j];
      if (Math.abs(a.mid - b.mid) < Math.max(a.h, b.h) / 2 && Math.abs(a.h - b.h) > 1.5)
        problems.add(`ongelijke hoogte: ${name(a.el)} ${Math.round(a.h)} px, ${name(b.el)} ${Math.round(b.h)} px`);
    }
  }
  return [...problems];
}
"""

OPEN_SHEET = "i => { const d = document.querySelectorAll('details.sheet')[i]; d.open = !d.open; }"


def _height_problems(page):
    problems = page.evaluate(HEIGHTS)
    for index in range(page.evaluate("() => document.querySelectorAll('details.sheet').length")):
        if page.evaluate("i => document.querySelectorAll('details.sheet')[i].open", index):
            continue
        page.evaluate(OPEN_SHEET, index)
        problems += [f"in sheet: {problem}" for problem in page.evaluate(HEIGHTS)]
        page.evaluate(OPEN_SHEET, index)
    return problems


def _seed():
    now = timezone.now()
    place = location("Loods")
    vera = user(username="vera", full_name="Vera Vrijwilliger", email="vera@example.org")
    cor = user(username="cor", full_name="Cor Controleur", is_controller=True, is_volunteer=False)
    ada = user(username="ada", full_name="Ada Beheer", is_admin=True, is_controller=True, email="ada@example.org")
    user(username="piet", full_name="Piet Wacht", status=User.Status.PENDING)
    for person in (vera, cor, ada):
        passkey(person)
    CreditsPage.objects.update_or_create(pk=1, defaults={"enabled": True, "content": "<p>Tegoeden</p>"})
    PayoutAccount.objects.create(user=vera, holder_name="Vera Vrijwilliger", iban="NL91ABNA0417164300")
    Kiosk.objects.create(name="Ingang", location=place, credential_hash=hash_token("x"), reads_badges=True)
    NFCTag.objects.create(name="Sticker loods", location=place)
    VolunteerBadge.objects.create(user=vera, label="Pasje 1", created_by=ada)
    Shift.objects.create(volunteer=vera, location=place, starts_at=now + timedelta(days=2),
                         ends_at=now + timedelta(days=2, hours=4), created_by=ada)
    TimeEntry.objects.create(volunteer=vera, started_at=now - timedelta(days=1, hours=4),
                             ended_at=now - timedelta(days=1), source=TimeEntry.Source.MANUAL,
                             status=TimeEntry.Status.PENDING)
    TimeEntry.objects.create(volunteer=vera, started_at=now - timedelta(days=2, hours=3),
                             ended_at=now - timedelta(days=2), source=TimeEntry.Source.QR,
                             status=TimeEntry.Status.APPROVED)
    TimeEntry.objects.create(volunteer=ada, started_at=now - timedelta(hours=1),
                             source=TimeEntry.Source.QR, start_location=place)
    AttendanceRound.objects.create(controller=cor, location=place)
    PasskeyRecovery.objects.create(user=vera)
    planning.create_build_days([timezone.localdate() + timedelta(days=d) for d in (1, 3)], label="Decor", dinner=True, actor=ada)
    return {"vrijwilliger": vera, "controleur": cor, "beheerder": ada}


def _pages(client):
    """Alle pagina's die vanaf de start met links te bereiken zijn."""
    seen, pages, queue = set(), [], deque(["/"])
    while queue and len(seen) < 200:
        url = queue.popleft()
        name = _url_name(urlsplit(url).path)
        if not name or url in seen or name in EXEMPT:
            continue
        seen.add(url)
        response = client.get(url)
        if response.status_code != 200 or "html" not in response.get("Content-Type", ""):
            continue
        pages.append(url)
        collector = _Collector()
        collector.feed(response.content.decode())
        for href in collector.links:
            target = urlsplit(href)
            if target.scheme or target.netloc or not target.path:
                continue
            target_name = _url_name(target.path)
            if target_name and target_name not in SKIP_FOLLOW and target_name not in EXEMPT:
                queue.append(target.path + ("?" + target.query if target.query else ""))
    return pages


def test_every_page_follows_the_design_system(live_server):
    people = _seed()
    failures = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for role, person in people.items():
            client = Client()
            client.force_login(person)
            session = client.cookies["sessionid"].value
            for url in _pages(client):
                for viewport, (width, height) in VIEWPORTS.items():
                    context = browser.new_context(viewport={"width": width, "height": height}, locale="nl-NL")
                    context.add_cookies([{"name": "sessionid", "value": session, "url": live_server.url}])
                    page = context.new_page()
                    page.goto(live_server.url + url)
                    for problem in page.evaluate(CHECKS) + _height_problems(page):
                        failures.append(f"{role} {viewport} {url}: {problem}")
                    context.close()
            if role == "beheerder":
                # De poster valt buiten het ontwerpsysteem, de knoppen erboven niet.
                for viewport, (width, height) in VIEWPORTS.items():
                    context = browser.new_context(viewport={"width": width, "height": height}, locale="nl-NL")
                    context.add_cookies([{"name": "sessionid", "value": session, "url": live_server.url}])
                    page = context.new_page()
                    page.goto(live_server.url + "/beheer/poster/")
                    for problem in _height_problems(page):
                        failures.append(f"{role} {viewport} /beheer/poster/: {problem}")
                    context.close()
        # Zonder account
        for url in ("/inloggen/", "/wachtwoord/hulp/", "/privacy/"):
            for viewport, (width, height) in VIEWPORTS.items():
                context = browser.new_context(viewport={"width": width, "height": height}, locale="nl-NL")
                page = context.new_page()
                page.goto(live_server.url + url)
                for problem in page.evaluate(CHECKS):
                    failures.append(f"anoniem {viewport} {url}: {problem}")
                context.close()
        browser.close()
    assert not failures, "\n".join(sorted(set(failures)))
