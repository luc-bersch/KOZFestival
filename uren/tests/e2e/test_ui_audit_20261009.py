"""Layoutafspraken uit de UI-audit van 9 oktober 2026, in een echte browser.

De bestaande suite mat de layout alleen op 390 px. De zwaarste fouten van
deze audit zaten juist boven 580 px (tablet, desktop, liggende telefoon) of
in een scrollvak dat zelf niet zijwaarts scrolde. Deze tests meten daarom op
meerdere breedtes, en kijken naar wat er binnen een vak gebeurt.
"""

import pytest
from playwright.sync_api import expect, sync_playwright

from uren.models import PayoutAccount, User

PASSWORD = "Audit-layout-wachtwoord-42"
LONG_NAME = "Anne-Marie van 't Hooft-Vanderbilt de Groot-Oosterhuis"
LONG_EMAIL = (
    "anne-marie.van.t.hooft-vanderbilt.de-groot@"
    "vrijwilligers-feestbouwers-evenementen.example.org"
)

VIEWPORTS = [
    pytest.param({"width": 335, "height": 746}, id="oneplus-open-dicht"),
    pytest.param({"width": 390, "height": 844}, id="telefoon"),
    pytest.param({"width": 680, "height": 732}, id="oneplus-open-open"),
    pytest.param({"width": 844, "height": 390}, id="telefoon-liggend"),
    pytest.param({"width": 820, "height": 1180}, id="tablet"),
    pytest.param({"width": 1440, "height": 900}, id="desktop"),
]


def sign_in(page, live_server, username):
    page.goto(f"{live_server.url}/inloggen/")
    page.get_by_label("Gebruikersnaam").fill(username)
    page.get_by_label("Wachtwoord").fill(PASSWORD)
    page.get_by_role("button", name="Inloggen", exact=True).click()
    page.wait_for_url(f"{live_server.url}/")


def volunteer_with_payout():
    person = User.objects.create_user(
        username="lang",
        password=PASSWORD,
        full_name=LONG_NAME,
        email=LONG_EMAIL,
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    PayoutAccount.objects.create(
        user=person,
        holder_name="A.M. van 't Hooft-Vanderbilt de Groot-Oosterhuis en/of J.P. de Groot",
        iban="MT84MALT011000012345MTLCAST001S",
        check_status=PayoutAccount.Check.SELF_DECLARED,
    )
    return person


# Sinds 2.0 (docs/UI.md) staat het rekeningnummer in een sheet op Mijn
# account; het formulier is het passkeyformulier met het IBAN-veld.
PAYOUT_FORM = "form[data-passkey-purpose='payout_account']:has([name='uitbetaling-iban'])"

PAYOUT_FORM_GEOMETRY = """
() => {
  const form = document.querySelector("__FORM__");
  const f = form.getBoundingClientRect();
  const box = el => el.getBoundingClientRect();
  const holder = box(form.querySelector("[name='uitbetaling-holder_name']"));
  const iban = box(form.querySelector("[name='uitbetaling-iban']"));
  const label = box(form.querySelector("label.check"));
  const button = box(form.querySelector("button[type=submit]"));
  const helps = [...form.querySelectorAll(".field > .helptext")].map(p => box(p).width);
  const overlap = !(label.bottom <= button.top || label.top >= button.bottom
    || label.right <= button.left || label.left >= button.right);
  return {
    form: f.width, formRight: f.right, height: f.height, holder: holder.width, iban: iban.width,
    labelHeight: label.height, button: button.width, buttonRight: button.right,
    buttonHeight: button.height, narrowestHelp: Math.min(...helps), overlap,
  };
}
""".replace("__FORM__", PAYOUT_FORM)


def assert_payout_button(geometry, viewport):
    """Op de telefoon spant de knop het formulier; vanaf 640 px staat hij
    rechts (docs/UI.md, .form-actions), maar krimpt hij nooit (UI-FB-01)."""
    assert geometry["buttonHeight"] >= 44, geometry
    if viewport["width"] < 640:
        assert geometry["button"] >= geometry["form"] - 2, geometry
    else:
        assert abs(geometry["buttonRight"] - geometry["formRight"]) <= 1, geometry
        assert geometry["button"] >= 88, geometry


def open_sheet(page, title):
    """Open de sheet van een instellingenrij (summary.list-item) op Mijn account."""
    page.locator("details.sheet > summary.list-item").filter(has_text=title).first.click()
    page.locator("details.sheet[open] > .sheet-panel").first.wait_for()
    # De sheet schuift op met een animatie; meet de eindstand.
    page.evaluate("() => document.getAnimations().forEach(a => { try { a.finish(); } catch (e) {} })")


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_my_account_payout_form_keeps_its_fields_at_every_width(live_server, viewport):
    """UI-FB-01: vanaf 581 px klapte de eerste kolom in tot 0 px.

    Het veld Tenaamstelling werd 31 px breed, de uitleg één woord per regel,
    het label van het aankruisvak liep over de knop, en na een fout kromp de
    knop tot 36 px. UI-FB-02 op hetzelfde scherm: het e-mailveld was leeg.
    """
    volunteer_with_payout()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport=viewport).new_page()
        sign_in(page, live_server, "lang")
        page.goto(f"{live_server.url}/passkeys/")
        page.wait_for_load_state("networkidle")

        email = page.locator("form[data-passkey-purpose='account_email'] input[name='email']")
        assert email.input_value() == LONG_EMAIL
        assert page.locator(".errorlist").count() == 0

        open_sheet(page, "Rekeningnummer")
        geometry = page.evaluate(PAYOUT_FORM_GEOMETRY)
        # Elk veld en elke uitleg spant (nagenoeg) de hele formulierbreedte.
        assert geometry["holder"] >= geometry["form"] - 2, geometry
        assert geometry["iban"] >= geometry["form"] - 2, geometry
        assert geometry["narrowestHelp"] >= geometry["form"] - 2, geometry
        if viewport["width"] < 640:
            # Op de telefoon spant de sheet het scherm, met 24 px binnenrand
            # (op 335 px blijft er 287 px over, de audit vond 31 px).
            assert geometry["holder"] >= viewport["width"] - 48 - 1, geometry
        else:
            assert geometry["holder"] >= 300, geometry
        assert not geometry["overlap"], geometry
        assert geometry["labelHeight"] <= 72, geometry
        assert_payout_button(geometry, viewport)
        assert geometry["height"] <= 520, geometry
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        page.keyboard.press("Escape")

        open_sheet(page, "E-mailadres")
        email_input = email.bounding_box()
        email_button = page.locator(
            "form[data-passkey-purpose='account_email']"
        ).get_by_role("button", name="Opslaan").bounding_box()
        assert email_input["width"] >= 200, email_input
        # De knop staat onder het veld (en de uitleg), nooit erover (UI-FB-23).
        assert email_button["y"] >= email_input["y"] + email_input["height"], (email_input, email_button)
        assert email_button["height"] >= 44, email_button
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        page.keyboard.press("Escape")

        # Na een validatiefout blijft alles even breed (form.submit() slaat de
        # passkeystap over; de server weigert de ongeldige invoer).
        with page.expect_navigation():
            page.evaluate(
            """(selector) => {
              const form = document.querySelector(selector);
              form.noValidate = true;
              form.querySelector("[name='uitbetaling-holder_name']").value = "";
              form.querySelector("[name='uitbetaling-iban']").value = "NL00ABNA0000000000";
              form.querySelector("[name='uitbetaling-confirmed']").checked = false;
              form.submit();
            }""", PAYOUT_FORM
            )
        # De server rendert de sheet met de fout open.
        page.locator(f"details.sheet[open] {PAYOUT_FORM}").wait_for()
        page.evaluate("() => document.getAnimations().forEach(a => { try { a.finish(); } catch (e) {} })")
        assert page.locator(f"{PAYOUT_FORM} .errorlist").count() >= 1
        geometry = page.evaluate(PAYOUT_FORM_GEOMETRY)
        assert geometry["holder"] >= geometry["form"] - 2, geometry
        assert_payout_button(geometry, viewport)
        assert not geometry["overlap"], geometry
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_add_device_feedback_appears_next_to_the_button(live_server):
    """UI-FB-10: de status van "Dit toestel toevoegen" kwam bij het e-mailformulier."""
    volunteer_with_payout()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
        # Geen WebAuthn in deze context: de knop meldt meteen een fout.
        page.add_init_script("delete window.PublicKeyCredential;")
        sign_in(page, live_server, "lang")
        page.goto(f"{live_server.url}/passkeys/")
        button = page.locator(
            "button[data-passkey-register], button[data-passkey-confirm-register]"
        ).first
        button.click()
        # Sinds 2.0: het blok "Koppel deze telefoon" (.passkey-add-this).
        article = page.locator(".passkey-add-this").first
        article.locator(".inline-feedback").filter(has_text="passkeys").wait_for()
        email_feedback = page.locator(
            "form[data-passkey-purpose='account_email'] .inline-feedback"
        )
        assert email_feedback.inner_text().strip() == ""
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_active_devices_are_listed_before_revoked_ones(live_server):
    """UI-FB-23: een ingetrokken toestel stond bovenaan de lijst."""
    from django.utils import timezone

    from uren.models import Passkey

    person = volunteer_with_payout()
    Passkey.objects.create(
        user=person, name="Nieuwe telefoon", credential_id=b"actief", public_key=b"x"
    )
    Passkey.objects.create(
        user=person,
        name="Oude telefoon",
        credential_id=b"oud",
        public_key=b"x",
        revoked_at=timezone.now(),
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        sign_in(page, live_server, "lang")
        page.goto(f"{live_server.url}/passkeys/")
        devices = page.locator("section.section").filter(
            has=page.get_by_role("heading", name="Toestellen", exact=True)
        )
        names = devices.locator(".list > li > .item-main .item-title").all_inner_texts()
        # Toestellen eerst (actief vóór ingetrokken), daarna pas de rij
        # "Toestel kwijt?".
        assert names[:2] == ["Nieuwe telefoon", "Oude telefoon"], names
        browser.close()


def _table_world():
    """Lange namen, IBAN's en omschrijvingen: wat elke kolom breed maakt."""
    from datetime import timedelta
    from decimal import Decimal

    from django.utils import timezone

    from uren.models import (
        CreditRule,
        CreditsPage,
        CreditType,
        Location,
        PlatformSettings,
        Shift,
        TimeEntry,
    )
    from uren.payouts import create_batch

    admin = User.objects.create_user(
        username="tabelbeheer",
        password=PASSWORD,
        full_name="Pieter Penningmeester-de Wit",
        status=User.Status.ACTIVE,
        is_admin=True,
        is_volunteer=False,
    )
    person = volunteer_with_payout()
    PlatformSettings.objects.update_or_create(
        pk=1,
        defaults={
            "payout_debtor_name": "Stichting FeestBouwers Evenementen",
            "payout_debtor_iban": "NL02ABNA0123456789",
            "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
            "passkey_policy_reason": "browsertest zonder passkeyhardware",
        },
    )
    CreditType.objects.create(
        key="extra_lang",
        name="Bijzonder lang tegoed met een naam van tachtig tekens om de kolommen te testen!",
        unit="custom",
        unit_singular="consumptiebon",
        unit_plural="consumptiebonnen",
        decimals=1,
        sort_order=9,
    )
    money, _ = CreditType.objects.get_or_create(key="uitbetaling", defaults={
        "name": "Uitbetaling", "unit": "money", "decimals": 2, "payable": True,
    })
    CreditsPage.objects.update_or_create(
        pk=1, defaults={"enabled": True, "content": "<p>%TEGOEDENTABEL</p>"}
    )
    CreditRule.objects.create(
        credit_type=money,
        name="€ 5,00 per gewerkt uur",
        payout_kind=CreditRule.Payout.PER_HOUR,
        amount=Decimal("5"),
    )
    place = Location.objects.create(
        name="Parkeerterrein P3 – uitgifte polsbandjes en fietsenstalling"
    )
    start = timezone.now() - timedelta(days=2)
    TimeEntry.objects.create(
        volunteer=person,
        started_at=start,
        ended_at=start + timedelta(hours=6),
        source=TimeEntry.Source.MANUAL,
        status=TimeEntry.Status.APPROVED,
    )
    later = timezone.now() + timedelta(days=1)
    Shift.objects.create(
        volunteer=person,
        location=place,
        starts_at=later,
        ends_at=later + timedelta(hours=4),
        note="Bar links, samen met Sanne; daarna afwassen bij de keuken achter de grote tent",
        created_by=admin,
    )
    batch, _ = create_batch(
        actor=admin,
        execution_date=timezone.localdate() + timedelta(days=2),
        platform=PlatformSettings.current(),
    )
    return admin, person, batch


# Sinds 2.0 heet het scrollvak om een tabel .table (docs/UI.md); de
# uitbetaalregels en het rooster zijn lijsten geworden, de urentabel per
# persoon is de tabel die overblijft.
TABLE_OVERFLOW = """
() => [...document.querySelectorAll(".table")]
  .filter(wrap => wrap.offsetParent)
  .map(wrap => ({
    heading: wrap.closest("section")?.querySelector("h2")?.textContent.trim(),
    overflow: wrap.scrollWidth - wrap.clientWidth,
    focusable: wrap.tabIndex === 0 && wrap.getAttribute("role") === "region",
  }))
"""


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "viewport",
    [
        pytest.param({"width": 680, "height": 732}, id="oneplus-open-open"),
        pytest.param({"width": 820, "height": 1180}, id="tablet"),
        pytest.param({"width": 1024, "height": 768}, id="laptop"),
        pytest.param({"width": 1440, "height": 900}, id="desktop"),
    ],
)
def test_wide_tables_show_every_column(live_server, viewport):
    """UI-FB-03/04: brede tabellen kapten op tablet en desktop rechts af.

    In de uitbetaalronde was van Bedrag alleen "€" te zien, in het rooster
    waren de knoppen half weg. Elke tabel past nu; en mocht er toch één
    scrollen, dan is hij met het toetsenbord bereikbaar.
    """
    admin, person, batch = _table_world()
    pages = [
        "/beheer/?deel=uren",
        "/beheer/planning/",
        "/beheer/tegoeden/soorten/",
        "/beheer/tegoeden/regels/",
        "/beheer/tegoeden/uitbetalen/",
        f"/beheer/tegoeden/uitbetalen/{batch.pk}/",
        f"/beheer/tegoeden/saldi/{person.pk}/",
    ]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport=viewport).new_page()
        sign_in(page, live_server, admin.username)
        for path in pages:
            page.goto(f"{live_server.url}{path}")
            page.wait_for_load_state("networkidle")
            for table in page.evaluate(TABLE_OVERFLOW):
                assert table["overflow"] <= 1 or table["focusable"], (path, table)
                assert table["overflow"] <= 1, (path, table)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), path
        # De vrijwilliger ziet zijn tegoeden in de leeskolom van 760 px.
        page = browser.new_context(viewport=viewport).new_page()
        sign_in(page, live_server, person.username)
        page.goto(f"{live_server.url}/tegoeden/")
        page.wait_for_load_state("networkidle")
        for table in page.evaluate(TABLE_OVERFLOW):
            assert table["overflow"] <= 1, ("/tegoeden/", table)
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_a_table_that_must_scroll_becomes_a_named_tab_stop(live_server):
    """Als een tabel toch scrolt, is hij een benoemde, focusbare regio (axe)."""
    admin, person, batch = _table_world()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        sign_in(page, live_server, admin.username)
        # De uitbetaalregels zijn sinds 2.0 een lijst; de urentabel per
        # persoon is een echte tabel.
        page.goto(f"{live_server.url}/beheer/?deel=uren")
        page.wait_for_load_state("networkidle")
        # Forceer overloop zoals een smal venster met extreem lange waarden.
        # (Via CSSOM: de CSP staat geen inline stijlblok toe.)
        page.evaluate(
            """() => {
              document.querySelector(".table table").style.minWidth = "2400px";
              window.dispatchEvent(new Event("resize"));
            }"""
        )
        wrap = page.locator(".table").first
        expect(wrap).to_have_attribute("tabindex", "0")
        assert wrap.get_attribute("role") == "region"
        assert "Per persoon" in (wrap.get_attribute("aria-label") or "")
        browser.close()


def _admin(username="layoutbeheer"):
    return User.objects.create_user(
        username=username,
        password=PASSWORD,
        full_name="Bea Beheerder",
        status=User.Status.ACTIVE,
        is_admin=True,
        is_volunteer=True,
        is_controller=True,
    )


def _boxes_overlap(a, b):
    return not (
        a["x"] + a["width"] <= b["x"] or b["x"] + b["width"] <= a["x"]
        or a["y"] + a["height"] <= b["y"] or b["y"] + b["height"] <= a["y"]
    )


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_registration_help_text_stays_below_its_field(live_server):
    """UI-FB-05: de uitleg schoof 8 px over de onderrand van het veld."""
    from django.test import override_settings

    with override_settings(PUBLIC_REGISTRATION=True), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        page.goto(f"{live_server.url}/registreren/")
        pairs = page.evaluate(
            """() => [...document.querySelectorAll("main form .field > .helptext")].map(help => {
                 const field = help.previousElementSibling;
                 return {gap: help.getBoundingClientRect().top - field.getBoundingClientRect().bottom};
               })"""
        )
        assert pairs, "geen uitleg gevonden"
        assert all(pair["gap"] >= 0 for pair in pairs), pairs
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_error_page_icon_is_readable(live_server, scheme):
    """UI-FB-06: het teken in het rode vlak was 11,7 px grijs op rood."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(color_scheme=scheme).new_page()
        # Dezelfde opmaak als 403/404/429/500 ("state-icon muted" in een
        # error-state); de suite draait met DEBUG=True en toont dan Django's
        # eigen 404.
        page.goto(f"{live_server.url}/offline/")
        # Sinds 2.0 is het vlak tonaal (container + on-container) in plaats
        # van wit op rood; daarom meten we het contrast in plaats van wit.
        style = page.locator(".state-icon").evaluate(
            """node => {
              const parse = v => v.match(/[\\d.]+/g).map(Number);
              const lum = c => {
                const ch = c.slice(0, 3).map(v => v / 255).map(v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
                return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
              };
              const st = getComputedStyle(node);
              const [hi, lo] = [lum(parse(st.color)), lum(parse(st.backgroundColor))].sort((a, b) => b - a);
              return {color: st.color, background: st.backgroundColor,
                      size: parseFloat(st.fontSize), contrast: (hi + 0.05) / (lo + 0.05)};
            }"""
        )
        assert style["size"] >= 20, style
        assert style["contrast"] >= 4.5, style
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_toast_and_tab_layout_on_a_tablet(live_server):
    """UI-FB-11/12/21: toast boven de kop, knoppen binnen het paneel, tabs op één regel."""
    admin = _admin()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 820, "height": 1180}).new_page()
        sign_in(page, live_server, admin.username)
        page.goto(f"{live_server.url}/beheer/?deel=downloaden")
        page.wait_for_load_state("networkidle")
        # Sinds 2.0.1 staat het zelf kiezen achter ‘Zelf kiezen’.
        page.locator("#exporteren details.expand > summary").click()
        panel = page.locator("#exporteren form:has(.form-actions)").bounding_box()
        buttons = page.locator("#exporteren .form-actions .button").all()
        assert buttons
        for button in buttons:
            box = button.bounding_box()
            assert box["x"] + box["width"] <= panel["x"] + panel["width"] + 1, box
        tabs = page.evaluate(
            """() => [...document.querySelectorAll('main .tabs a')].map(t => Math.round(t.getBoundingClientRect().top))"""
        )
        assert tabs and len(set(tabs)) == 1, tabs

        # Een melding (na opslaan) mag de paginakop niet bedekken.
        page.goto(f"{live_server.url}/beheer/platform/")
        page.evaluate(
            """() => {
              const form = document.querySelector("input[name=actie][value=platform]").form;
              form.submit();
            }"""
        )
        page.wait_for_load_state("load")
        # Sinds 2.0 een snackbar onderin.
        message = page.locator(".snackbar").first
        if message.count():
            heading = page.locator("h1").bounding_box()
            assert not _boxes_overlap(message.bounding_box(), heading)
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_platform_payout_form_uses_the_wide_column(live_server):
    """UI-FB-13: het tweede formulier viel in de uitlegkolom van 330 px."""
    admin = _admin()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        sign_in(page, live_server, admin.username)
        page.goto(f"{live_server.url}/beheer/platform/")
        # Sinds 2.0 opent elke rij (naam, logo, uitbetaalrekening) een sheet,
        # op een laptop een dialoog van 560 px in het midden: elk formulier
        # krijgt dezelfde brede kolom, geen ervan valt in een smalle uitlegkolom.
        boxes = []
        rows = page.locator("main details.sheet > summary.list-item")
        assert rows.count() >= 3
        for index in range(rows.count()):
            rows.nth(index).click()
            form = page.locator("details.sheet[open] .sheet-panel form").first
            form.wait_for()
            page.evaluate("() => document.getAnimations().forEach(a => { try { a.finish(); } catch (e) {} })")
            boxes.append(form.bounding_box())
            page.keyboard.press("Escape")
        first = boxes[0]
        for box in boxes[1:]:
            assert abs(first["width"] - box["width"]) <= 1, boxes
            assert box["width"] >= 500, boxes
            assert abs(first["x"] - box["x"]) <= 1, boxes
        # De oefenmodus staat op de pagina zelf, in dezelfde kolom als de lijst.
        practice = page.locator("#oefenen form").bounding_box()
        listing = page.locator("main > .list, main .list").first.bounding_box()
        assert abs(practice["x"] - listing["x"]) <= 1 and abs(practice["width"] - listing["width"]) <= 1
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "viewport",
    [{"width": 390, "height": 844}, {"width": 820, "height": 1180}],
    ids=("telefoon", "tablet"),
)
def test_login_links_and_footer_do_not_collide(live_server, viewport):
    """UI-FB-17/24: overlappende raakvlakken; Privacy 14 px lager in de voettekst."""
    from django.test import override_settings

    with override_settings(PUBLIC_REGISTRATION=True), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport=viewport).new_page()
        page.goto(f"{live_server.url}/inloggen/")
        links = [link.bounding_box() for link in page.locator(".auth-links a").all()]
        assert len(links) == 2
        assert all(box["height"] >= 44 for box in links), links
        assert not _boxes_overlap(links[0], links[1]), links
        if viewport["width"] > 580:
            centers = page.evaluate(
                """() => [...document.querySelector('.site-footer').children]
                     .map(el => { const b = el.getBoundingClientRect(); return b.top + b.height / 2; })"""
            )
            assert max(centers) - min(centers) <= 1, centers
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_round_heading_keeps_its_width_on_a_phone(live_server):
    """UI-FB-07: de statuspil drukte kop en uitleg tot één woord per regel."""
    from datetime import timedelta

    from django.utils import timezone

    from uren.models import AttendanceRound, Location, TimeEntry

    controller = _admin("controlelayout")
    place = Location.objects.create(name="Hoofdingang")
    volunteer = User.objects.create_user(
        username="rondevrijwilliger", password=PASSWORD, full_name="Rik Ronde",
        status=User.Status.ACTIVE, is_volunteer=True,
    )
    TimeEntry.objects.create(
        volunteer=volunteer, started_at=timezone.now() - timedelta(hours=1),
        source=TimeEntry.Source.QR, status=TimeEntry.Status.OPEN, start_location=place,
    )
    round_obj = AttendanceRound.objects.create(controller=controller, location=place)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
        sign_in(page, live_server, controller.username)
        page.goto(f"{live_server.url}/controle/rondes/{round_obj.pk}/")
        # Sinds 2.0: voortgang bovenaan en per vrijwilliger een lijstrij met
        # de knoppen rechts. De voortgang spant de breedte en de naam wordt
        # nooit smaller dan 6,5rem (docs/UI.md, Lijsten).
        progress = page.locator("#round-progress").bounding_box()
        assert progress["width"] >= 300, progress
        name = page.locator("#round-live .list > li .item-main").first.bounding_box()
        assert name["width"] >= 104, name
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_clock_button_is_above_the_fold_on_a_phone(live_server):
    """W-FB-07: de klokknop stond op 390×844 op y = 817–861."""
    from uren.models import Kiosk, Location, PlatformSettings, TimeEntry
    from uren.security import issue_qr_payload

    PlatformSettings.objects.update_or_create(
        pk=1,
        defaults={
            "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
            "passkey_policy_reason": "browsertest zonder passkeyhardware",
        },
    )
    volunteer = User.objects.create_user(
        username="klokker", password=PASSWORD, full_name="Kim Klokker",
        status=User.Status.ACTIVE, is_volunteer=True,
    )
    kiosk = Kiosk.objects.create(name="Ingang", location=Location.objects.create(name="Hoofdingang"))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
        sign_in(page, live_server, volunteer.username)
        token, _ = issue_qr_payload(kiosk)
        # Zonder vingerafdruk verstuurt de bevestigpagina zichzelf: scannen of
        # tikken is genoeg. Klokken staat dan meteen op het scherm, met de
        # grote knop boven de vouw.
        page.goto(f"{live_server.url}/bewijs/qr/?code={token}")
        page.wait_for_url(f"{live_server.url}/klokken/")
        page.locator(".snackbar").filter(has_text="Je bent ingeklokt.").wait_for()
        button = page.locator("main .clock-tap").bounding_box()
        # Ruimte laten voor de browserbalken van een echte telefoon.
        assert button["y"] + button["height"] <= 844 - 120, button
        browser.close()
    assert TimeEntry.objects.filter(volunteer=volunteer, ended_at__isnull=True).exists()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_add_device_comes_first_without_a_passkey(live_server):
    """W-FB-08: na activatie stond "Dit toestel toevoegen" ±2 000 px lager."""
    volunteer_with_payout()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
        sign_in(page, live_server, "lang")
        page.goto(f"{live_server.url}/passkeys/")
        headings = page.locator("main h2").all_inner_texts()
        assert headings[0] == "Koppel deze telefoon", headings
        # En de knop staat in het eerste scherm.
        button = page.get_by_role("button", name="Dit toestel koppelen").first.bounding_box()
        assert button["y"] + button["height"] <= 844, button
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_the_installed_app_shows_an_offline_page(live_server):
    """UI-FB-15: zonder verbinding een eigen pagina in plaats van een browserfout."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(service_workers="allow")
        page = context.new_page()
        page.goto(f"{live_server.url}/inloggen/")
        page.evaluate("navigator.serviceWorker.ready.then(() => true)")
        page.wait_for_function("navigator.serviceWorker.controller !== null || true")
        page.reload()
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        context.set_offline(True)
        page.goto(f"{live_server.url}/uren/handmatig/")
        page.get_by_role("heading", name="Geen verbinding").wait_for()
        assert "Anne" not in page.content()
        context.set_offline(False)
        browser.close()
