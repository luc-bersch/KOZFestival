"""Layoutafspraken uit de UI-audit van 9 oktober 2026, in een echte browser.

De bestaande suite mat de layout alleen op 390 px. De zwaarste fouten van
deze audit zaten juist boven 580 px (tablet, desktop, liggende telefoon) of
in een scrollvak dat zelf niet zijwaarts scrolde. Deze tests meten daarom op
meerdere breedtes, en kijken naar wat er binnen een vak gebeurt.
"""

import pytest
from playwright.sync_api import sync_playwright

from uren.models import PayoutAccount, User

PASSWORD = "Audit-layout-wachtwoord-42"
LONG_NAME = "Anne-Marie van 't Hooft-Vanderbilt de Groot-Oosterhuis"
LONG_EMAIL = (
    "anne-marie.van.t.hooft-vanderbilt.de-groot@"
    "vrijwilligers-feestbouwers-evenementen.example.org"
)

VIEWPORTS = [
    pytest.param({"width": 390, "height": 844}, id="telefoon"),
    pytest.param({"width": 844, "height": 390}, id="telefoon-liggend"),
    pytest.param({"width": 820, "height": 1180}, id="tablet"),
    pytest.param({"width": 1440, "height": 900}, id="desktop"),
]


def sign_in(page, live_server, username):
    page.goto(f"{live_server.url}/inloggen/")
    page.get_by_label("Gebruikersnaam").fill(username)
    page.get_by_label("Wachtwoord").fill(PASSWORD)
    page.get_by_role("button", name="Inloggen").click()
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


PAYOUT_FORM_GEOMETRY = """
() => {
  const form = document.querySelector("form.account-payout-form");
  const f = form.getBoundingClientRect();
  const box = el => el.getBoundingClientRect();
  const holder = box(form.querySelector("[name='uitbetaling-holder_name']"));
  const iban = box(form.querySelector("[name='uitbetaling-iban']"));
  const label = box(form.querySelector(".toggle-field label"));
  const button = box(form.querySelector("button[type=submit]"));
  const helps = [...form.querySelectorAll(".account-email-field > p")].map(p => box(p).width);
  const overlap = !(label.bottom <= button.top || label.top >= button.bottom
    || label.right <= button.left || label.left >= button.right);
  return {
    form: f.width, height: f.height, holder: holder.width, iban: iban.width,
    labelHeight: label.height, button: button.width, buttonHeight: button.height,
    narrowestHelp: Math.min(...helps), overlap,
  };
}
"""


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

        geometry = page.evaluate(PAYOUT_FORM_GEOMETRY)
        # Elk veld en elke uitleg spant (nagenoeg) de hele formulierbreedte.
        assert geometry["holder"] >= geometry["form"] - 2, geometry
        assert geometry["iban"] >= geometry["form"] - 2, geometry
        assert geometry["narrowestHelp"] >= geometry["form"] - 2, geometry
        assert geometry["holder"] >= 300, geometry
        assert not geometry["overlap"], geometry
        assert geometry["labelHeight"] <= 72, geometry
        assert geometry["button"] >= geometry["form"] - 2, geometry
        assert geometry["buttonHeight"] >= 44, geometry
        assert geometry["height"] <= 520, geometry

        email_input = email.bounding_box()
        email_button = page.get_by_role("button", name="E-mailadres opslaan").bounding_box()
        assert email_input["width"] >= 200, email_input
        if viewport["width"] > 580:
            # Knop op de hoogte van het veld, niet van de uitleg eronder (UI-FB-23).
            assert abs(email_input["y"] - email_button["y"]) <= 1
            assert abs(email_input["height"] - email_button["height"]) <= 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

        # Na een validatiefout blijft alles even breed (form.submit() slaat de
        # passkeystap over; de server weigert de ongeldige invoer).
        with page.expect_navigation():
            page.evaluate(
            """() => {
              const form = document.querySelector("form.account-payout-form");
              form.noValidate = true;
              form.querySelector("[name='uitbetaling-holder_name']").value = "";
              form.querySelector("[name='uitbetaling-iban']").value = "NL00ABNA0000000000";
              form.querySelector("[name='uitbetaling-confirmed']").checked = false;
              form.submit();
            }"""
            )
        assert page.locator("form.account-payout-form .errorlist").count() >= 1
        geometry = page.evaluate(PAYOUT_FORM_GEOMETRY)
        assert geometry["holder"] >= geometry["form"] - 2, geometry
        assert geometry["button"] >= geometry["form"] - 2, geometry
        assert geometry["buttonHeight"] >= 44, geometry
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
        article = page.locator(".device-add-options article").first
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
        names = page.locator(".key-row strong").all_inner_texts()
        assert names == ["Nieuwe telefoon", "Oude telefoon"]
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


TABLE_OVERFLOW = """
() => [...document.querySelectorAll(".table-wrap")]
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
        "/beheer/rooster/",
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
        page.goto(f"{live_server.url}/beheer/tegoeden/uitbetalen/{batch.pk}/")
        page.wait_for_load_state("networkidle")
        # Forceer overloop zoals een smal venster met extreem lange waarden.
        # (Via CSSOM: de CSP staat geen inline stijlblok toe.)
        page.evaluate(
            """() => {
              document.querySelector(".table-wrap table").style.minWidth = "2400px";
              window.dispatchEvent(new Event("resize"));
            }"""
        )
        wrap = page.locator(".table-wrap").first
        assert wrap.get_attribute("tabindex") == "0"
        assert wrap.get_attribute("role") == "region"
        assert "Overboekingen" in (wrap.get_attribute("aria-label") or "")
        browser.close()
