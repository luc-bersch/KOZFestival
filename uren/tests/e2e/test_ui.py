import pytest
import os
import json
import qrcode
import re
from pathlib import Path
from datetime import timedelta
from decimal import Decimal
from playwright.sync_api import expect, sync_playwright
from types import SimpleNamespace
from unittest.mock import patch
from django.test import override_settings
from django.utils import timezone
from uren.models import (
    AttendanceObservation,
    AttendanceRound,
    CreditCondition,
    CreditRule,
    CreditType,
    CreditsPage,
    Invitation,
    Kiosk,
    Location,
    Passkey,
    PlatformSettings,
    SpecialDay,
    TimeEntry,
    User,
)
from uren.security import hash_token, issue_qr_payload


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "viewport",
    [
        {"width": 390, "height": 844},
        {"width": 1440, "height": 1000},
    ],
    ids=("mobile", "desktop"),
)
def test_passkey_policy_page_is_clear_and_responsive(
    live_server, tmp_path, viewport
):
    admin = User.objects.create_user(
        username="policyadmin",
        password="Browser-test-wachtwoord-42",
        full_name="Paula Policy",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    User.objects.create_user(
        username="policyvolunteer",
        password="Browser-test-wachtwoord-42",
        full_name="Vera Vrijwilliger",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    # De instelling per account telt alleen bij het flexibele beleid en is
    # anders bewust uitgeschakeld; deze test gaat over de vormgeving ervan.
    PlatformSettings.objects.update_or_create(
        pk=1,
        defaults={"passkey_policy": PlatformSettings.PasskeyPolicy.FLEXIBLE,
                  "passkey_policy_reason": "Browsertest van de beleidspagina."},
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport=viewport)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/beheer/beveiliging/")

        page.get_by_role("heading", name="Passkeybeleid").wait_for()
        page.get_by_text("Vera Vrijwilliger").wait_for()
        page.get_by_label("Noodstand: passkeyvereiste uit").check()
        page.get_by_text(
            "Noodstand verlaagt de beveiliging platformbreed"
        ).wait_for()
        radio_box = page.get_by_label(
            "Noodstand: passkeyvereiste uit"
        ).bounding_box()
        assert radio_box
        # WCAG 2.2 SC 2.5.8 vraagt minimaal 24x24 CSS-pixels voor een
        # raakvlak; de bovengrens houdt het keuzerondje herkenbaar als
        # keuzerondje in plaats van een knop.
        assert 24 <= radio_box["width"] <= 32
        assert 24 <= radio_box["height"] <= 32
        policy_select = (
            page.locator(".policy-account-row")
            .filter(has_text="Vera Vrijwilliger")
            .locator("select")
        )
        policy_select.select_option("exempt")
        select_box = policy_select.bounding_box()
        assert select_box
        assert select_box["width"] >= 225
        assert policy_select.evaluate(
            "node => parseFloat(getComputedStyle(node).paddingRight) >= 32"
        )
        assert policy_select.evaluate(
            "node => getComputedStyle(node).backgroundImage !== 'none'"
        )
        policy_button = (
            page.locator(".policy-account-row")
            .filter(has_text="Vera Vrijwilliger")
            .get_by_role("button", name="Opslaan")
        )
        button_box = policy_button.bounding_box()
        assert button_box
        assert button_box["height"] >= 44
        admin_row = page.locator(".policy-account-row").filter(
            has_text="Paula Policy"
        )
        admin_select_box = admin_row.locator("select").bounding_box()
        admin_button_box = admin_row.get_by_role(
            "button", name="Opslaan"
        ).bounding_box()
        assert admin_select_box and admin_button_box
        if viewport["width"] > 880:
            assert abs(admin_select_box["y"] - admin_button_box["y"]) < 1
            assert abs(admin_select_box["height"] - admin_button_box["height"]) < 1
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth + 1"
        )
        page.screenshot(
            path=screenshot_path(
                f"passkey-policy-{viewport['width']}.png",
                tmp_path,
            ),
            full_page=True,
        )
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("color_scheme", "paper_color", "surface_color", "ink_color"),
    (
        ("light", "rgb(247, 247, 245)", "rgb(255, 255, 255)", "rgb(23, 50, 77)"),
        ("dark", "rgb(13, 23, 34)", "rgb(20, 35, 50)", "rgb(237, 243, 248)"),
    ),
)
@pytest.mark.parametrize(
    "viewport",
    (
        {"width": 390, "height": 844},
        {"width": 1440, "height": 1000},
    ),
    ids=("mobile", "desktop"),
)
def test_interface_follows_system_color_scheme(
    live_server,
    tmp_path,
    color_scheme,
    paper_color,
    surface_color,
    ink_color,
    viewport,
):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport=viewport,
            color_scheme=color_scheme,
            locale="nl-NL",
        )
        page = context.new_page()
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_role(
            "heading",
            name="Inloggen bij FeestBouwers",
        ).wait_for()

        colors = page.evaluate(
            """() => {
                const panel = document.querySelector('.form-panel');
                const input = panel.querySelector('input');
                return {
                    darkPreference: matchMedia(
                        '(prefers-color-scheme: dark)'
                    ).matches,
                    rootScheme: getComputedStyle(
                        document.documentElement
                    ).colorScheme,
                    bodyBackground: getComputedStyle(
                        document.body
                    ).backgroundColor,
                    panelBackground: getComputedStyle(panel).backgroundColor,
                    inputBackground: getComputedStyle(input).backgroundColor,
                    textColor: getComputedStyle(document.body).color,
                };
            }"""
        )
        assert colors["darkPreference"] is (color_scheme == "dark")
        assert colors["rootScheme"] == color_scheme
        assert colors["bodyBackground"] == paper_color
        assert colors["panelBackground"] == surface_color
        assert colors["inputBackground"] == surface_color
        assert colors["textColor"] == ink_color
        assert page.locator(
            'meta[name="theme-color"][media="(prefers-color-scheme: dark)"]'
        ).get_attribute("content") == "#08131e"
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth + 1"
        )
        page.screenshot(
            path=screenshot_path(
                (
                    f"login-{color_scheme}-"
                    f"{viewport['width']}.png"
                ),
                tmp_path,
            ),
            full_page=True,
        )
        context.close()
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_personal_passkey_exception_skips_browser_ceremony(live_server):
    PlatformSettings.objects.update_or_create(
        pk=1,
        defaults={"passkey_policy": PlatformSettings.PasskeyPolicy.FLEXIBLE},
    )
    account = User.objects.create_user(
        username="policyexempt",
        password="Browser-test-wachtwoord-42",
        full_name="Evi Uitzondering",
        status=User.Status.ACTIVE,
        is_volunteer=True,
        passkey_requirement=User.PasskeyRequirement.EXEMPT,
        passkey_exemption_reason="Vertrouwde vaste vrijwilliger",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.on("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Handmatig inklokken").click()
        page.get_by_text("Je bent handmatig ingeklokt.").wait_for()

        assert page.evaluate("window.deviceConfirmationCalls") == 0
        browser.close()

    entry = TimeEntry.objects.get(volunteer=account)
    assert entry.assurance == TimeEntry.Assurance.SESSION


def install_device_confirmation(
    page,
    credential_id="browser-credential",
    confirmation_delay_ms=0,
):
    page.add_init_script(
        f"""
        (() => {{
          const credentialId = {json.dumps(credential_id)};
          window.deviceConfirmationCalls = Number(
            sessionStorage.getItem("deviceConfirmationCalls") || "0"
          );
          window.deviceConfirmationDelayMs = {int(confirmation_delay_ms)};
          Object.defineProperty(navigator, "credentials", {{
            configurable: true,
            value: {{
              get: async () => {{
                window.deviceConfirmationCalls += 1;
                sessionStorage.setItem(
                  "deviceConfirmationCalls",
                  String(window.deviceConfirmationCalls)
                );
                await new Promise(resolve => window.setTimeout(
                  resolve,
                  Number(window.deviceConfirmationDelayMs || 0)
                ));
                const rawId = new TextEncoder().encode(credentialId).buffer;
                const bytes = new Uint8Array([1, 2, 3]).buffer;
                return {{
                  id: credentialId,
                  rawId,
                  type: "public-key",
                  response: {{
                    clientDataJSON: bytes,
                    authenticatorData: bytes,
                    signature: bytes,
                    userHandle: null
                  }}
                }};
              }},
              create: async () => {{
                const rawId = new TextEncoder().encode(
                  `${{credentialId}}-new`
                ).buffer;
                const bytes = new Uint8Array([4, 5, 6]).buffer;
                return {{
                  id: `${{credentialId}}-new`,
                  rawId,
                  type: "public-key",
                  response: {{
                    clientDataJSON: bytes,
                    attestationObject: bytes,
                    getTransports: () => ["internal"]
                  }}
                }};
              }}
            }}
          }});
        }})();
        """
    )


def screenshot_path(name, fallback):
    directory = Path(os.environ.get("BROWSER_ARTIFACT_DIR", fallback))
    directory.mkdir(parents=True, exist_ok=True)
    return directory / name


def launch_audit_browser(playwright):
    browser_name = os.environ.get("PLAYWRIGHT_AUDIT_BROWSER", "chromium")
    if browser_name not in {"chromium", "firefox", "webkit"}:
        raise ValueError(f"Onbekende Playwright-browser: {browser_name}")
    return getattr(playwright, browser_name).launch()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_user_updates_email_from_account_page(live_server, tmp_path):
    account = User.objects.create_user(
        username="emailbrowser",
        password="Browser-test-wachtwoord-42",
        full_name="Eva E-mail",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    Passkey.objects.create(
        user=account,
        name="Testtelefoon",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/passkeys/")
        page.get_by_role("heading", name="Mijn account").wait_for()
        page.get_by_label("E-mailadres").fill("eva@example.nl")
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            page.get_by_role("button", name="E-mailadres opslaan").click()
            page.get_by_text("Je e-mailadres is opgeslagen.").wait_for()
        assert page.evaluate("window.deviceConfirmationCalls") == 1
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth + 1"
        )
        page.screenshot(
            path=screenshot_path("account-email-mobile.png", tmp_path),
            full_page=True,
        )
        browser.close()

    account.refresh_from_db()
    assert account.email == "eva@example.nl"


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "viewport",
    [
        {"width": 390, "height": 844},
        {"width": 1440, "height": 1000},
    ],
    ids=("mobile", "desktop"),
)
def test_login_and_volunteer_dashboard(live_server, viewport, tmp_path):
    User.objects.create_user(
        username="browseruser",
        password="Browser-test-wachtwoord-42",
        full_name="Benthe Browser",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_page(viewport=viewport)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill("browseruser")
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.wait_for_url(f"{live_server.url}/")
        page.get_by_role("heading", name="Welkom, Benthe Browser.").wait_for()
        stylesheet = page.locator('link[rel="stylesheet"]').get_attribute("href")
        static_response = page.request.get(f"{live_server.url}{stylesheet}")
        assert static_response.ok, (stylesheet, static_response.status)
        assert page.locator("body").evaluate(
            "node => getComputedStyle(node).backgroundColor"
        ) == "rgb(247, 247, 245)"
        assert page.get_by_text("Niet ingeklokt").is_visible()
        assert page.get_by_text("Beveilig je account").is_visible()
        assert page.get_by_text("Mijn gewerkte uren").is_visible()
        assert page.locator(".clock-guidance").evaluate(
            "node => getComputedStyle(node).borderRightWidth"
        ) == "0px"
        assert page.locator(".clock-workspace").evaluate(
            "node => getComputedStyle(node).backgroundColor"
        ) == "rgb(255, 255, 255)"
        if viewport["width"] <= 580:
            page.get_by_role("button", name="Menu").click()
            assert page.locator(".main-nav").evaluate(
                "node => node.classList.contains('is-open')"
            )
            page.mouse.click(5, 500)
            assert not page.locator(".main-nav").evaluate(
                "node => node.classList.contains('is-open')"
            )
        period_width = page.locator("#urenperiode").bounding_box()["width"]
        assert period_width <= 170
        page.screenshot(
            path=screenshot_path(f"dashboard-{viewport['width']}.png", tmp_path),
            full_page=True,
        )
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "viewport",
    [
        {"width": 390, "height": 844},
        {"width": 1440, "height": 1000},
    ],
    ids=("mobile", "desktop"),
)
def test_volunteer_scans_only_a_local_signed_qr_code(
    live_server,
    viewport,
    tmp_path,
):
    account = User.objects.create_user(
        username=f"qrscanner{viewport['width']}",
        password="Browser-test-wachtwoord-42",
        full_name="Quinten QR",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    location = Location.objects.create(name="Feestterrein")
    kiosk = Kiosk.objects.create(name="Ingang", location=location)
    fake_scanner = """
        window.QrScanner = class {
          static NO_QR_CODE_FOUND = "No QR code found";
          constructor(video, onDecode) {
            window.qrScannerDecode = onDecode;
            window.qrScannerStarts = 0;
          }
          async start() { window.qrScannerStarts += 1; }
          async pause() {}
          destroy() { window.qrScannerDestroyed = true; }
          async hasFlash() { return false; }
          async toggleFlash() {}
          isFlashOn() { return false; }
          static async scanImage() {
            throw window.QrScanner.NO_QR_CODE_FOUND;
          }
        };
    """

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport=viewport,
            service_workers="block",
        )
        page = context.new_page()
        page.add_init_script(
            """
            if (!navigator.mediaDevices?.getUserMedia) {
              Object.defineProperty(navigator, "mediaDevices", {
                configurable: true,
                value: {getUserMedia: async () => ({})}
              });
            }
            """
        )
        page.route(
            re.compile(
                r"/static/uren/qr-scanner\.umd\.min"
                r"(?:\.[a-f0-9]+)?\.js(?:\?.*)?$"
            ),
            lambda route: route.fulfill(
                status=200,
                content_type="application/javascript",
                body=fake_scanner,
            ),
        )
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.wait_for_url(f"{live_server.url}/")

        trigger = page.get_by_role("button", name="QR-code scannen")
        trigger_box = trigger.bounding_box()
        assert trigger_box
        assert trigger_box["height"] >= 44
        trigger.click()

        scanner_dialog = page.locator("#qr-scanner-dialog")
        scanner_dialog.wait_for(state="visible")
        page.get_by_role("heading", name="Richt op het QR-scherm").wait_for()
        page.wait_for_timeout(300)
        scanner_state = page.evaluate(
            """() => ({
                status: document.querySelector(
                    '[data-qr-scanner-status]'
                )?.textContent.trim(),
                scannerType: typeof window.QrScanner,
                starts: window.qrScannerStarts,
                scriptSource: document.querySelector(
                    'script[src*="qr-scanner.umd"]'
                )?.src,
                hasMediaDevices: Boolean(
                    navigator.mediaDevices?.getUserMedia
                ),
            })"""
        )
        assert scanner_state["status"] == (
            "Houd de volledige QR-code rustig binnen het kader."
        ), scanner_state
        assert page.evaluate("window.qrScannerStarts") == 1
        dialog_box = scanner_dialog.bounding_box()
        assert dialog_box
        if viewport["width"] <= 580:
            assert abs(dialog_box["width"] - viewport["width"]) < 1
            assert abs(dialog_box["height"] - viewport["height"]) < 1
        else:
            assert dialog_box["width"] <= 760
            assert dialog_box["height"] <= 760
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth + 1"
        )
        page.screenshot(
            path=screenshot_path(
                f"qr-scanner-{viewport['width']}.png",
                tmp_path,
            ),
            full_page=True,
        )

        page.evaluate(
            """() => window.qrScannerDecode({
                data: "https://aanvaller.example/bewijs/qr/?code=vals"
            })"""
        )
        page.get_by_text(
            "Dit is geen geldige FeestBouwers QR-code."
        ).wait_for()
        assert scanner_dialog.is_visible()
        assert page.url == f"{live_server.url}/"

        # Pas hier een echte code maken. Een kioskcode leeft twintig seconden;
        # inloggen en de schermcontroles hierboven duren op een trage
        # testmachine langer dan dat.
        token, _ = issue_qr_payload(kiosk)
        page.evaluate(
            "(scanUrl) => window.qrScannerDecode({data: scanUrl})",
            f"{live_server.url}/bewijs/qr/?code={token}",
        )
        page.wait_for_url("**/klokken/bevestigen/")
        page.get_by_role("heading", name="Inklokken", exact=True).wait_for()
        page.get_by_text("Feestterrein", exact=True).first.wait_for()
        context.close()
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_volunteer_can_scan_a_qr_photo_with_the_local_decoder(
    live_server,
    tmp_path,
):
    account = User.objects.create_user(
        username="qrfoto",
        password="Browser-test-wachtwoord-42",
        full_name="Fleur Foto",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    location = Location.objects.create(name="Fototest")
    kiosk = Kiosk.objects.create(name="Fotokiosk", location=location)
    qr_photo = tmp_path / "geldige-kiosk-qr.png"

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": 390, "height": 844},
            service_workers="block",
        )
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "console",
            lambda message: (
                errors.append(message.text)
                if message.type == "error"
                else None
            ),
        )
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.wait_for_url(f"{live_server.url}/")
        page.get_by_role("button", name="QR-code scannen").click()
        page.locator("#qr-scanner-dialog").wait_for(state="visible")
        # Pas nu de foto maken: een kioskcode leeft twintig seconden en het
        # opstarten van de browser plus inloggen kan langer duren.
        token, _ = issue_qr_payload(kiosk)
        qrcode.make(f"{live_server.url}/bewijs/qr/?code={token}").save(qr_photo)
        page.locator("[data-qr-photo]").set_input_files(qr_photo)
        page.wait_for_timeout(2500)
        assert page.url.endswith("/klokken/bevestigen/"), {
            "url": page.url,
            "status": page.locator(
                "[data-qr-scanner-status]"
            ).text_content(),
            "errors": errors,
        }
        page.get_by_text("Fototest", exact=True).first.wait_for()
        assert not errors
        context.close()
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@override_settings(PUBLIC_REGISTRATION=True)
def test_registration_reaches_pending_state(live_server, tmp_path):
    """Openbare registratie staat standaard uit; deze test zet hem aan."""
    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(f"{live_server.url}/registreren/")
        page.get_by_role("heading", name="Maak je account.").wait_for()
        password_help = page.locator("#id_password1_helptext")
        assert password_help.evaluate(
            "node => parseFloat(getComputedStyle(node).fontSize)"
        ) >= 12
        submit = page.get_by_role("button", name="Account aanvragen")
        assert submit.evaluate(
            "node => getComputedStyle(node).backgroundColor"
        ) == "rgb(188, 72, 38)"
        submit.focus()
        assert submit.evaluate(
            "node => getComputedStyle(node).outlineColor"
        ) == "rgb(188, 72, 38)"
        page.screenshot(
            path=screenshot_path("registration-mobile.png", tmp_path),
            full_page=True,
        )
        page.get_by_label("Gebruikersnaam").fill("nieuwpersoon")
        page.get_by_label("Volledige naam").fill("Nina Nieuw")
        page.locator("#id_password1").fill("Browser-test-wachtwoord-42")
        page.locator("#id_password2").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Account aanvragen").click()
        page.get_by_role("heading", name="Je account wacht op controle.").wait_for()
        browser.close()
    assert User.objects.get(username="nieuwpersoon").status == User.Status.PENDING


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_manual_hours_use_their_own_device_confirmation(live_server):
    account = User.objects.create_user(
        username="handmatig",
        password="Browser-test-wachtwoord-42",
        full_name="Hanna Handmatig",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    Passkey.objects.create(
        user=account,
        name="Testtelefoon",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill("handmatig")
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/uren/handmatig/")
        page.evaluate(
            "document.body.dataset.privilegedPasskeyValidUntil = "
            "String(Math.floor(Date.now() / 1000) + 900)"
        )
        # De registratie moet in de huidige kalendermaand vallen: het dashboard
        # toont standaard alleen deze maand, dus een vaste datum in de code
        # laat deze test slagen in de maand waarin hij geschreven is en daarna
        # nooit meer.
        local_now = timezone.localtime().replace(second=0, microsecond=0)
        month_start = local_now.replace(day=1, hour=0, minute=0)
        ends_at = local_now - timedelta(minutes=10)
        starts_at = ends_at - timedelta(hours=1)
        if starts_at < month_start:
            # De eerste uren van een nieuwe maand: schuif het begin naar het
            # begin van de maand en houd de registratie kort.
            starts_at = month_start
            ends_at = max(starts_at + timedelta(minutes=1), ends_at)
        page.get_by_label("Begintijd").fill(starts_at.strftime("%Y-%m-%dT%H:%M"))
        page.get_by_label("Eindtijd").fill(ends_at.strftime("%Y-%m-%dT%H:%M"))
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            page.get_by_role("button", name="Uren indienen").click()
            page.wait_for_url(f"{live_server.url}/")
            assert page.evaluate("window.deviceConfirmationCalls") == 1
            page.get_by_text("Zelf ingevoerd", exact=True).wait_for()
        browser.close()
    entry = TimeEntry.objects.get(volunteer=account)
    assert entry.status == TimeEntry.Status.PENDING


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_volunteer_can_clock_manually_on_mobile_and_entry_needs_review(live_server):
    account = User.objects.create_user(
        username="handmatigklokken",
        password="Browser-test-wachtwoord-42",
        full_name="Hidde Handklok",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    Passkey.objects.create(
        user=account,
        name="Telefoon",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        install_device_confirmation(page, confirmation_delay_ms=7000)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()

        page.once("dialog", lambda dialog: dialog.accept())
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            page.get_by_role("button", name="Handmatig inklokken").click()
            page.wait_for_timeout(6000)
            assert page.get_by_role(
                "button",
                name="Handmatig inklokken",
            ).is_visible()
            page.get_by_text("Nu aan het werk").wait_for()
        assert page.evaluate("window.deviceConfirmationCalls") == 1
        page.evaluate("window.deviceConfirmationDelayMs = 0")

        page.once("dialog", lambda dialog: dialog.accept())
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=2),
        ):
            with page.expect_response(
                lambda response: response.url.endswith(
                    "/api/passkeys/bevestiging/voltooien/"
                )
            ) as response_info:
                page.get_by_role("button", name="Handmatig uitklokken").click()
            assert response_info.value.ok
            page.get_by_text("Handmatig → handmatig", exact=True).wait_for()
        assert page.evaluate("window.deviceConfirmationCalls") == 2
        browser.close()

    entry = TimeEntry.objects.get(volunteer=account)
    assert entry.status == TimeEntry.Status.PENDING
    assert entry.risks == ["handmatig_geklokt"]


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_controller_can_resume_record_and_cancel_attendance_check(live_server, tmp_path):
    location = Location.objects.create(name="Festivalterrein")
    controller = User.objects.create_user(
        username="controlebrowser",
        password="Browser-test-wachtwoord-42",
        full_name="Carla Controle",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_controller=True,
        is_admin=True,
    )
    Passkey.objects.create(
        user=controller,
        name="Controletoestel",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    volunteer = User.objects.create_user(
        username="aanwezig",
        password="Browser-test-wachtwoord-42",
        full_name="Vince Vrijwilliger",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    TimeEntry.objects.create(
        volunteer=volunteer,
        started_at=timezone.now() - timedelta(minutes=20),
        source=TimeEntry.Source.NFC,
        status=TimeEntry.Status.OPEN,
        start_location=location,
    )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(controller.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.get_by_role("button", name="Menu").click()
        page.get_by_role("link", name="Aanwezigheidscheck").click()
        page.get_by_label("Locatie").select_option(str(location.pk))
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            page.get_by_role("button", name="Check starten").click()
            page.get_by_role("heading", name=f"Aanwezig op {location.name}").wait_for()
            page.get_by_role("button", name="Aanwezig").click()
            page.get_by_text("Al gecontroleerd").wait_for()
            page.get_by_text("Vastgelegd om").wait_for()
            page.screenshot(
                path=screenshot_path("attendance-mobile.png", tmp_path),
                full_page=True,
            )
        page.goto(f"{live_server.url}/")
        assert page.get_by_text("Lopende checks").count() == 0
        page.goto(f"{live_server.url}/beheer/")
        assert page.get_by_role("link", name="Hervatten").count() == 0
        page.goto(f"{live_server.url}/controle/rondes/starten/")
        page.get_by_text("Lopende checks").wait_for()
        page.get_by_role("link", name="Verdergaan").click()
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Check annuleren").click()
        page.wait_for_url(f"{live_server.url}/controle/rondes/starten/")
        cancelled_message = page.get_by_text(
            "De aanwezigheidscheck is geannuleerd."
        )
        cancelled_message.wait_for()
        cancelled_message.wait_for(state="detached", timeout=7000)
        browser.close()

    round_obj = AttendanceRound.objects.get(controller=controller)
    assert round_obj.cancelled_at is not None
    assert AttendanceObservation.objects.filter(
        round=round_obj,
        volunteer=volunteer,
    ).exists()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_admin_device_overview_uses_one_brand_and_centered_status(live_server, tmp_path):
    admin = User.objects.create_user(
        username="beheerbrowser",
        password="Browser-test-wachtwoord-42",
        full_name="Boris Beheer",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Beheertoestel",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    location = Location.objects.create(name="Festivalterrein")
    Kiosk.objects.create(name="Scherm hoofdingang", location=location)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/beheer/apparaten/")
        favicon = page.locator('link[rel="icon"]').get_attribute("href")
        brand = page.locator(".brand-mark").get_attribute("src")
        assert favicon == brand
        status = page.get_by_text("Beschikbaar", exact=True)
        assert status.evaluate(
            "node => getComputedStyle(node).alignItems"
        ) == "center"
        assert status.evaluate(
            "node => Math.abs(node.getBoundingClientRect().height - 26) < 1"
        )
        kiosk_actions = page.locator(".kiosk-actions")
        assert kiosk_actions.locator("details").count() == 0
        assert kiosk_actions.get_by_role("button", name="Uitschakelen").is_visible()
        assert kiosk_actions.get_by_role("button", name="Verwijderen").is_visible()
        page.screenshot(
            path=screenshot_path("admin-devices-desktop.png", tmp_path),
            full_page=True,
        )
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_admin_can_make_a_new_link_for_an_existing_qr_screen(live_server):
    admin = User.objects.create_user(
        username="kioskbeheer",
        password="Browser-test-wachtwoord-42",
        full_name="Karin Kioskbeheer",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Beheertoestel",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    kiosk = Kiosk.objects.create(
        name="Scherm hoofdingang",
        location=Location.objects.create(name="Hoofdingang"),
        enrolled_at=timezone.now(),
        credential_hash="oude-koppeling",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/beheer/apparaten/")
        page.once("dialog", lambda dialog: dialog.accept())
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            page.get_by_role("button", name="Nieuwe koppellink").click()
            page.get_by_role("heading", name="Nieuwe koppellink gemaakt").wait_for()
        browser.close()

    kiosk.refresh_from_db()
    assert kiosk.credential_hash == ""
    assert kiosk.enrolled_at is None
    assert kiosk.enrollment_token_hash


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_admin_creates_a_general_invitation_used_by_two_people(live_server):
    admin = User.objects.create_user(
        username="uitnodigingsbeheer",
        password="Browser-test-wachtwoord-42",
        full_name="Uma Uitnodigingsbeheer",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Beheertoestel",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        admin_context = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = admin_context.new_page()
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/beheer/accounts/")
        page.get_by_text("Uitnodigingslink maken", exact=True).click()
        assert page.locator(".invitation-panel").bounding_box()["width"] > 900
        assert page.locator(".invitation-option .role-form label").first.evaluate(
            "node => getComputedStyle(node).alignItems"
        ) == "center"
        page.get_by_label("Naam van de link").fill("Vrijwilligers browsertest")
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            page.get_by_role("button", name="Algemene link maken").click()
            page.get_by_role(
                "heading",
                name="Algemene uitnodigingslink gemaakt",
            ).wait_for()
        invite_url = page.locator(".copy-field input").input_value()
        admin_context.close()

        for number in (1, 2):
            signup_context = browser.new_context(
                viewport={"width": 390, "height": 844}
            )
            signup = signup_context.new_page()
            signup.goto(invite_url)
            signup.get_by_label("Gebruikersnaam").fill(f"linkpersoon{number}")
            signup.get_by_label("Volledige naam").fill(f"Link Persoon {number}")
            signup.get_by_label("E-mailadres").fill(
                f"linkpersoon{number}@example.nl"
            )
            signup.locator("#id_password1").fill(
                "Browser-test-wachtwoord-42"
            )
            signup.locator("#id_password2").fill(
                "Browser-test-wachtwoord-42"
            )
            signup.get_by_role("button", name="Account activeren").click()
            signup.wait_for_url(f"{live_server.url}/passkeys/")
            signup_context.close()
        browser.close()

    assert User.objects.filter(username__startswith="linkpersoon").count() == 2
    invitation = Invitation.objects.get(label="Vrijwilligers browsertest")
    assert invitation.multi_use
    assert invitation.use_count == 2


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_admin_can_remove_an_account_from_people_and_access(live_server):
    admin = User.objects.create_user(
        username="accountverwijderaar",
        password="Browser-test-wachtwoord-42",
        full_name="Alex Beheer",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Beheertoestel",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    target = User.objects.create_user(
        username="browserverwijderen",
        password="Browser-test-wachtwoord-42",
        full_name="Vera Verwijderen",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/beheer/accounts/")
        row = page.locator(".account-row").filter(has_text="Vera Verwijderen")
        row.get_by_text("Account beheren").click()
        page.once("dialog", lambda dialog: dialog.accept())
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            row.get_by_role("button", name="Account verwijderen").click()
            page.get_by_text(
                "Het account van Vera Verwijderen is verwijderd",
                exact=False,
            ).wait_for()
        assert page.locator(".account-row").filter(
            has_text="Vera Verwijderen"
        ).count() == 0
        browser.close()
    target.refresh_from_db()
    assert target.status == User.Status.DELETED


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_admin_can_start_a_new_hours_cycle_for_one_account(live_server):
    admin = User.objects.create_user(
        username="urenresetbrowser",
        password="Browser-test-wachtwoord-42",
        full_name="Rosa Reset",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Beheertoestel",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    volunteer = User.objects.create_user(
        username="nieuwjaarbrowser",
        password="Browser-test-wachtwoord-42",
        full_name="Nora Nieuwjaar",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    old_entry = TimeEntry.objects.create(
        volunteer=volunteer,
        started_at=timezone.now() - timedelta(hours=2),
        ended_at=timezone.now() - timedelta(hours=1),
        source=TimeEntry.Source.MANUAL,
        status=TimeEntry.Status.APPROVED,
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/beheer/accounts/")
        assert page.get_by_role(
            "button",
            name="Alles op nul zetten",
        ).is_enabled()
        row = page.locator(".account-row").filter(has_text="Nora Nieuwjaar")
        row.get_by_text("Account beheren").click()
        row.get_by_text("De urenteller is nog niet eerder gereset.").wait_for()
        page.once("dialog", lambda dialog: dialog.accept())
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            row.get_by_role("button", name="Uren op nul zetten").click()
            page.get_by_text(
                "De urenteller van Nora Nieuwjaar staat weer op nul.",
                exact=False,
            ).wait_for()
        browser.close()

    volunteer.refresh_from_db()
    old_entry.refresh_from_db()
    assert volunteer.current_hours_cycle == 2
    assert old_entry.hours_cycle == 1
    assert TimeEntry.objects.filter(pk=old_entry.pk).exists()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_admin_rich_text_editor_saves_safe_formatted_credits(live_server):
    admin = User.objects.create_user(
        username="editorbeheer",
        password="Browser-test-wachtwoord-42",
        full_name="Eef Editor",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Beheertoestel",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/beheer/tegoeden/")
        editor = page.locator("[data-rich-editor]")
        editor.evaluate(
            """
            node => {
              node.innerHTML = '<h2>Weekendticket</h2><p><strong>Je hebt %AANTAL_UREN_GOEDGEKEURD uur.</strong></p><script>alert(1)</script>';
              node.dispatchEvent(new InputEvent('input', {bubbles: true}));
            }
            """
        )
        page.get_by_label("Tegoeden tonen in het portaal").check()
        assert "Weekendticket" in page.locator(".rich-editor-source").input_value()
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            page.get_by_role("button", name="Wijzigingen opslaan").click()
            page.get_by_text(
                "De pagina Tegoeden is bijgewerkt.",
                exact=True,
            ).wait_for()
        page.goto(f"{live_server.url}/tegoeden/")
        page.get_by_role("heading", name="Weekendticket").wait_for()
        assert page.locator(".reading-page strong").inner_text() == "Je hebt 0 uur."
        assert page.locator(".reading-page script").count() == 0
        browser.close()
    credits = CreditsPage.objects.get(pk=1)
    assert "<strong>" in credits.content
    assert "<script" not in credits.content


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_admin_downloads_the_published_nfc_app(live_server, tmp_path):
    admin = User.objects.create_user(
        username="appdownloadbeheer",
        password="Browser-test-wachtwoord-42",
        full_name="Ada Appbeheer",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Beheertoestel",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    apk_path = tmp_path / "feestbouwers-nfc-release.apk"
    apk_path.write_bytes(b"browser-apk")
    with override_settings(ANDROID_APK_PATH=str(apk_path)):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            install_device_confirmation(page)
            page.goto(f"{live_server.url}/inloggen/")
            page.get_by_label("Gebruikersnaam").fill(admin.username)
            page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
            page.get_by_role("button", name="Inloggen").click()
            page.goto(f"{live_server.url}/beheer/apparaten/")
            assert page.locator(".page-heading").get_by_role(
                "button",
                name="App voor NFC-instelling",
            ).count() == 0
            assert page.locator(".device-section-heading").get_by_role(
                "button",
                name="App voor NFC-instelling",
            ).is_visible()
            with patch(
                "uren.webauthn.verify_authentication_response",
                return_value=SimpleNamespace(new_sign_count=1),
            ):
                with page.expect_download() as download_info:
                    page.get_by_role(
                        "button",
                        name="App voor NFC-instelling",
                    ).click()
                download = download_info.value
            assert download.suggested_filename == "feestbouwers-nfc.apk"
            assert Path(download.path()).read_bytes() == b"browser-apk"
            browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "viewport",
    [
        {"width": 390, "height": 844},
        {"width": 1440, "height": 1000},
    ],
    ids=("mobile", "desktop"),
)
def test_linked_devices_are_aligned_and_use_a_device_icon(
    live_server,
    tmp_path,
    viewport,
):
    account = User.objects.create_user(
        username=f"toestel{viewport['width']}",
        password="Browser-test-wachtwoord-42",
        full_name="Tessa Toestel",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    Passkey.objects.create(
        user=account,
        name="Mijn telefoon",
        credential_id=f"device-{viewport['width']}".encode(),
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport=viewport)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/passkeys/")
        assert page.locator(".linked-device-icon").is_visible()
        strip = page.locator(".device-confirmation-strip")
        assert strip.count() == 0
        assert page.get_by_role(
            "button",
            name="Dit toestel toevoegen",
        ).is_visible()
        page.screenshot(
            path=screenshot_path(
                f"linked-devices-{viewport['width']}.png",
                tmp_path,
            ),
            full_page=True,
        )
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_desktop_can_pair_a_phone_with_one_time_qr_link(
    live_server,
    tmp_path,
):
    account = User.objects.create_user(
        username="pcnaarmobiel",
        password="Browser-test-wachtwoord-42",
        full_name="Pim Koppeling",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    Passkey.objects.create(
        user=account,
        name="Werkcomputer",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        desktop = browser.new_context(viewport={"width": 1440, "height": 1000})
        source = desktop.new_page()
        install_device_confirmation(source)
        source.goto(f"{live_server.url}/inloggen/")
        source.get_by_label("Gebruikersnaam").fill(account.username)
        source.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        source.get_by_role("button", name="Inloggen").click()
        source.goto(f"{live_server.url}/passkeys/")
        source.get_by_text("Van computer naar telefoon?", exact=False).wait_for()
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            source.get_by_role(
                "button",
                name="QR-code en koppellink maken",
            ).click()
            source.get_by_role(
                "heading",
                name="Open dit op het nieuwe toestel.",
            ).wait_for()
            source.get_by_text("Van telefoon naar computer?", exact=False).wait_for()
        pairing_url = source.locator(".copy-field input").input_value()
        source.screenshot(
            path=screenshot_path("pairing-source-desktop.png", tmp_path),
            full_page=True,
        )

        mobile = browser.new_context(viewport={"width": 390, "height": 844})
        target = mobile.new_page()
        install_device_confirmation(target, credential_id="paired-mobile")
        target.goto(pairing_url)
        target.get_by_label("Gebruikersnaam").fill(account.username)
        target.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        target.get_by_role("button", name="Inloggen").click()
        target.get_by_role(
            "heading",
            name="Voeg dit toestel toe.",
        ).wait_for()
        finish_panel = target.locator(".pairing-finish-panel")
        assert finish_panel.is_visible()
        name_input = target.get_by_label("Naam van dit toestel")
        name_input_box = name_input.bounding_box()
        finish_button_box = target.get_by_role(
            "button",
            name="Passkey op dit toestel maken",
        ).bounding_box()
        assert name_input_box and finish_button_box
        assert name_input_box["height"] >= 48
        assert finish_button_box["height"] >= 44
        assert name_input.evaluate(
            "node => parseFloat(getComputedStyle(node).borderRadius) >= 8"
        )
        target.screenshot(
            path=screenshot_path(
                "pairing-finish-mobile.png",
                tmp_path,
            ),
            full_page=True,
        )
        target.get_by_label("Naam van dit toestel").fill("Privételefoon")
        with patch(
            "uren.webauthn.verify_registration_response",
            return_value=SimpleNamespace(
                credential_id=b"paired-mobile-credential",
                credential_public_key=b"paired-mobile-public-key",
                sign_count=0,
            ),
        ):
            target.get_by_role(
                "button",
                name="Passkey op dit toestel maken",
            ).click()
            target.wait_for_url(f"{live_server.url}/passkeys/")
        for disconnect in target.get_by_role(
            "button",
            name="Loskoppelen",
        ).all():
            disconnect_box = disconnect.bounding_box()
            assert disconnect_box
            assert disconnect_box["height"] >= 44
        target.screenshot(
            path=screenshot_path("paired-phone-mobile.png", tmp_path),
            full_page=True,
        )
        browser.close()

    assert list(
        account.passkeys.filter(revoked_at__isnull=True)
        .order_by("name")
        .values_list("name", flat=True)
    ) == ["Privételefoon", "Werkcomputer"]


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_phone_passkey_can_authorize_adding_a_computer_without_sharing_link(
    live_server,
    tmp_path,
):
    account = User.objects.create_user(
        username="mobielnaarpc",
        password="Browser-test-wachtwoord-42",
        full_name="Mara Koppeling",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    Passkey.objects.create(
        user=account,
        name="Privételefoon",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        install_device_confirmation(page)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/passkeys/")
        page.get_by_text("Van telefoon naar computer?", exact=False).wait_for()
        page.get_by_label("Naam van het toestel").fill("Werkcomputer")
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ), patch(
            "uren.webauthn.verify_registration_response",
            return_value=SimpleNamespace(
                credential_id=b"paired-computer-credential",
                credential_public_key=b"paired-computer-public-key",
                sign_count=0,
            ),
        ):
            with page.expect_response(
                lambda response: response.url.endswith(
                    "/api/passkeys/registratie/voltooien/"
                )
            ) as response_info:
                page.get_by_role(
                    "button",
                    name="Dit toestel toevoegen",
                ).click()
            assert response_info.value.ok
            page.get_by_text("Werkcomputer", exact=True).wait_for()
        page.screenshot(
            path=screenshot_path("paired-computer-desktop.png", tmp_path),
            full_page=True,
        )
        browser.close()

    assert list(
        account.passkeys.filter(revoked_at__isnull=True)
        .order_by("name")
        .values_list("name", flat=True)
    ) == ["Privételefoon", "Werkcomputer"]


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_phone_can_share_one_time_link_with_another_phone(live_server):
    account = User.objects.create_user(
        username="telefoonnaartelefoon",
        password="Browser-test-wachtwoord-42",
        full_name="Tess Telefoon",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    Passkey.objects.create(
        user=account,
        name="Oude telefoon",
        credential_id=b"browser-credential",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        source_context = browser.new_context(viewport={"width": 390, "height": 844})
        source = source_context.new_page()
        install_device_confirmation(source)
        source.goto(f"{live_server.url}/inloggen/")
        source.get_by_label("Gebruikersnaam").fill(account.username)
        source.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        source.get_by_role("button", name="Inloggen").click()
        source.goto(f"{live_server.url}/passkeys/")
        with patch(
            "uren.webauthn.verify_authentication_response",
            return_value=SimpleNamespace(new_sign_count=1),
        ):
            source.get_by_role(
                "button",
                name="QR-code en koppellink maken",
            ).click()
            source.get_by_role("button", name="Link delen").wait_for()
        source.get_by_text("Van telefoon naar telefoon?", exact=False).wait_for()
        pairing_url = source.locator(".copy-field input").input_value()

        target_context = browser.new_context(viewport={"width": 390, "height": 844})
        target = target_context.new_page()
        install_device_confirmation(target, credential_id="second-phone")
        target.goto(pairing_url)
        target.get_by_label("Gebruikersnaam").fill(account.username)
        target.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        target.get_by_role("button", name="Inloggen").click()
        target.get_by_label("Naam van dit toestel").fill("Nieuwe telefoon")
        with patch(
            "uren.webauthn.verify_registration_response",
            return_value=SimpleNamespace(
                credential_id=b"second-phone-credential",
                credential_public_key=b"second-phone-public-key",
                sign_count=0,
            ),
        ):
            target.get_by_role(
                "button",
                name="Passkey op dit toestel maken",
            ).click()
            target.wait_for_url(f"{live_server.url}/passkeys/")
        browser.close()

    assert list(
        account.passkeys.filter(revoked_at__isnull=True)
        .order_by("name")
        .values_list("name", flat=True)
    ) == ["Nieuwe telefoon", "Oude telefoon"]


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_passkey_page_explains_unsupported_browser(live_server):
    account = User.objects.create_user(
        username="zonderwebauthn",
        password="Browser-test-wachtwoord-42",
        full_name="Wendy Web",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.add_init_script(
            """
            Object.defineProperty(window, "PublicKeyCredential", {
              configurable: true,
              value: undefined
            });
            """
        )
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/passkeys/")
        page.get_by_text(
            "Deze browser ondersteunt geen passkeys",
            exact=False,
        ).wait_for()
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_passkey_page_explains_unavailable_platform_authenticator(live_server):
    account = User.objects.create_user(
        username="zonderplatformpasskey",
        password="Browser-test-wachtwoord-42",
        full_name="Pim Privévenster",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.add_init_script(
            """
            PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable =
              () => Promise.resolve(false);
            PublicKeyCredential.getClientCapabilities = () => Promise.resolve({
              userVerifyingPlatformAuthenticator: false,
              passkeyPlatformAuthenticator: false,
              hybridTransport: false,
            });
            """
        )
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/passkeys/")
        page.get_by_text(
            "geen ingebouwde schermvergrendeling",
            exact=False,
        ).wait_for()
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_passkey_page_stays_quiet_when_a_phone_can_be_used(live_server):
    """Geen ingebouwde passkey, maar wel een telefoon erbij: geen waarschuwing.

    Dit is een desktop zonder Windows Hello of Touch ID. Passkeys werken daar
    prima via de hybride koppeling, dus de waarschuwing hoort weg te blijven.
    """
    account = User.objects.create_user(
        username="hybridegebruiker",
        password="Browser-test-wachtwoord-42",
        full_name="Hidde Hybride",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.add_init_script(
            """
            PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable =
              () => Promise.resolve(false);
            PublicKeyCredential.getClientCapabilities = () => Promise.resolve({
              userVerifyingPlatformAuthenticator: false,
              passkeyPlatformAuthenticator: true,
              hybridTransport: true,
            });
            """
        )
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/passkeys/")
        page.get_by_role("heading", name="Mijn toestellen").wait_for()
        page.wait_for_timeout(250)
        assert page.locator("[data-platform-authenticator-unavailable]").count() == 1
        assert page.locator("[data-platform-authenticator-unavailable]").is_hidden()
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_passkey_page_hides_the_note_once_a_device_is_linked(live_server):
    account = User.objects.create_user(
        username="heefttoestel",
        password="Browser-test-wachtwoord-42",
        full_name="Tara Toestel",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    Passkey.objects.create(
        user=account,
        name="Telefoon",
        credential_id=b"linked-device",
        public_key=b"browser-public-key",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.add_init_script(
            """
            PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable =
              () => Promise.resolve(false);
            PublicKeyCredential.getClientCapabilities = () => Promise.resolve({
              userVerifyingPlatformAuthenticator: false,
              passkeyPlatformAuthenticator: false,
              hybridTransport: false,
            });
            """
        )
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(account.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/passkeys/")
        page.get_by_role("heading", name="Mijn toestellen").wait_for()
        page.wait_for_timeout(250)
        assert page.locator("[data-platform-authenticator-unavailable]").count() == 0
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_long_account_list_loads_ten_items_at_a_time(live_server):
    admin = User.objects.create_user(
        username="lijstbeheer",
        password="Browser-test-wachtwoord-42",
        full_name="Lena Lijstbeheer",
        status=User.Status.ACTIVE,
        is_volunteer=False,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Beheertoestel",
        credential_id=b"list-device",
        public_key=b"browser-public-key",
    )
    for number in range(12):
        User.objects.create_user(
            username=f"lijstpersoon{number:02d}",
            password="Browser-test-wachtwoord-42",
            full_name=f"Lijst Persoon {number:02d}",
            status=User.Status.ACTIVE,
            is_volunteer=True,
        )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.goto(f"{live_server.url}/beheer/accounts/")
        account_list = page.locator('[data-list-key="accounts"]')
        assert account_list.locator(
            ":scope > [data-progressive-item]:visible"
        ).count() == 10
        more = page.get_by_role("button", name="Meer tonen (3 resterend)")
        more.click()
        assert account_list.locator(
            ":scope > [data-progressive-item]:visible"
        ).count() == 13
        assert more.is_hidden()
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "viewport",
    [
        {"width": 390, "height": 844},
        {"width": 1440, "height": 1000},
    ],
    ids=("mobile", "desktop"),
)
def test_all_main_workspaces_fit_the_viewport(live_server, tmp_path, viewport):
    operator = User.objects.create_user(
        username=f"operator{viewport['width']}",
        password="Browser-test-wachtwoord-42",
        full_name="Olivia Operator",
        status=User.Status.ACTIVE,
        is_volunteer=True,
        is_controller=True,
        is_admin=True,
    )
    Passkey.objects.create(
        user=operator,
        name="Werktoestel",
        credential_id=f"operator-device-{viewport['width']}".encode(),
        public_key=b"browser-public-key",
    )
    Location.objects.create(name="Werkplaats")
    CreditsPage.objects.create(
        pk=1,
        enabled=True,
        content="Vrijwilligers ontvangen na afloop informatie over hun tegoeden.",
        updated_by=operator,
    )
    opbouwdag = SpecialDay.objects.create(
        key="opbouwdag",
        name="Opbouwdag",
        description="Wie acht uur werkt, krijgt een vaste vergoeding.",
        starts_at=timezone.now() + timedelta(days=2),
        ends_at=timezone.now() + timedelta(days=2, hours=12),
    )
    # De startset uit de datamigratie overleeft een transactionele test niet;
    # deze twee soorten worden daarom hier gezet.
    uitbetaling, _ = CreditType.objects.get_or_create(
        key="uitbetaling",
        defaults={
            "name": "Uitbetaling",
            "unit": CreditType.Unit.MONEY,
            "unit_singular": "euro",
            "unit_plural": "euro",
            "decimals": 2,
            "payable": True,
        },
    )
    munten, _ = CreditType.objects.get_or_create(
        key="munten",
        defaults={
            "name": "Munten",
            "unit": CreditType.Unit.TOKEN,
            "unit_singular": "munt",
            "unit_plural": "munten",
        },
    )
    dagregel = CreditRule.objects.create(
        credit_type=uitbetaling,
        name="Opbouwdagvergoeding",
        payout_kind=CreditRule.Payout.FIXED,
        amount=Decimal("100"),
        hours_scope=CreditRule.HoursScope.DAY,
        hours_special_day=opbouwdag,
        consumes_hours=True,
    )
    CreditCondition.objects.create(
        rule=dagregel,
        kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
        special_day=opbouwdag,
        threshold_hours=Decimal(8),
    )
    CreditRule.objects.create(
        credit_type=munten,
        name="Munten per uur",
        payout_kind=CreditRule.Payout.PER_HOUR,
        amount=Decimal("2"),
        order=2,
    )
    TimeEntry.objects.create(
        volunteer=operator,
        started_at=timezone.now() - timedelta(hours=2),
        ended_at=timezone.now() - timedelta(hours=1),
        source=TimeEntry.Source.MANUAL,
        status=TimeEntry.Status.PENDING,
    )
    paths = (
        "/",
        "/uren/handmatig/",
        "/passkeys/",
        "/tegoeden/",
        "/controle/rondes/starten/",
        "/beheer/",
        "/beheer/accounts/",
        "/beheer/apparaten/",
        "/beheer/pasjes/",
        "/beheer/activiteiten/",
        "/beheer/tegoeden/",
        "/beheer/tegoeden/soorten/",
        "/beheer/tegoeden/regels/",
        "/beheer/tegoeden/dagen/",
        "/beheer/tegoeden/saldi/",
        "/beheer/tegoeden/uitbetalen/",
        "/beheer/platform/",
    )
    screenshot_names = {
        "/": "overview",
        "/uren/handmatig/": "manual-hours",
        "/passkeys/": "devices",
        "/tegoeden/": "credits",
        "/controle/rondes/starten/": "attendance",
        "/beheer/": "admin",
        "/beheer/accounts/": "people",
        "/beheer/apparaten/": "clock-points",
        "/beheer/pasjes/": "badges",
        "/beheer/activiteiten/": "activity",
        "/beheer/tegoeden/": "credits-editor",
        "/beheer/tegoeden/soorten/": "credit-types",
        "/beheer/tegoeden/regels/": "credit-rules",
        "/beheer/tegoeden/dagen/": "special-days",
        "/beheer/tegoeden/saldi/": "credit-balances",
        "/beheer/tegoeden/uitbetalen/": "credit-payouts",
        "/beheer/platform/": "platform",
    }
    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_page(viewport=viewport)
        browser_errors = []
        page.on("pageerror", lambda error: browser_errors.append(str(error)))
        page.on(
            "console",
            lambda message: (
                browser_errors.append(message.text)
                if message.type == "error"
                else None
            ),
        )
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(operator.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        for path in paths:
            page.goto(f"{live_server.url}{path}")
            page.locator("main").wait_for()
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth + 1"
            ), path
            if path == "/uren/handmatig/":
                reason = page.get_by_label("Verplichte reden bij een uitzondering")
                assert not reason.is_visible()
                page.get_by_label(
                    "Toch opslaan als een tijdcontrole blokkeert"
                ).check()
                assert reason.is_visible()
                page.get_by_label(
                    "Toch opslaan als een tijdcontrole blokkeert"
                ).uncheck()
            for heading in page.locator(".section-heading").all():
                title = heading.locator("h2").first
                description = heading.locator(":scope > div > p").first
                if title.count() and description.count() and description.is_visible():
                    title_box = title.bounding_box()
                    description_box = description.bounding_box()
                    assert title_box and description_box
                    assert abs(title_box["x"] - description_box["x"]) < 1, path
                metadata = heading.locator(
                    ":scope > span, :scope > a"
                ).first
                if title.count() and metadata.count() and metadata.is_visible():
                    title_box = title.bounding_box()
                    metadata_box = metadata.bounding_box()
                    assert title_box and metadata_box
                    direction = heading.evaluate(
                        "node => getComputedStyle(node).flexDirection"
                    )
                    if direction == "column":
                        assert abs(title_box["x"] - metadata_box["x"]) < 1, path
                    else:
                        assert (
                            title_box["x"] + title_box["width"]
                            <= metadata_box["x"]
                        ), path
                        assert abs(
                            title_box["y"] - metadata_box["y"]
                        ) <= 8, path
            if path == "/beheer/tegoeden/":
                # Alle schakelaars, niet alleen de eerste: de kolomvinkjes van
                # de tegoedentabel staan in hetzelfde paneel.
                toggles = page.locator(".toggle-field").all()
                assert toggles
                for toggle in toggles:
                    checkbox_box = toggle.locator(
                        'input[type="checkbox"]'
                    ).bounding_box()
                    label_box = toggle.locator("label").bounding_box()
                    assert checkbox_box and label_box
                    checkbox_center = (
                        checkbox_box["y"] + checkbox_box["height"] / 2
                    )
                    label_center = label_box["y"] + label_box["height"] / 2
                    assert abs(checkbox_center - label_center) < 1
                calculation_field = page.locator(".settings-field").nth(1)
                select_box = calculation_field.locator("select").bounding_box()
                help_box = calculation_field.locator("p").bounding_box()
                assert select_box and help_box
                help_gap = help_box["y"] - (select_box["y"] + select_box["height"])
                assert 0 <= help_gap <= 8
                page.screenshot(
                    path=screenshot_path(
                        f"credits-edit-{viewport['width']}.png",
                        tmp_path,
                    ),
                    full_page=True,
                )
            page.screenshot(
                path=screenshot_path(
                    (
                        f"ui-{screenshot_names[path]}-"
                        f"{viewport['width']}.png"
                    ),
                    tmp_path,
                ),
                full_page=True,
            )
        assert not browser_errors
        page.goto(f"{live_server.url}/beheer/")
        page.screenshot(
            path=screenshot_path(
                f"admin-dashboard-{viewport['width']}.png",
                tmp_path,
            ),
            full_page=True,
        )
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "viewport",
    [
        {"width": 320, "height": 720},
        {"width": 390, "height": 844},
        {"width": 768, "height": 1024},
        {"width": 1440, "height": 1000},
    ],
    ids=("small-phone", "phone", "tablet", "desktop"),
)
def test_critical_text_and_account_actions_never_touch(
    live_server,
    tmp_path,
    viewport,
):
    admin = User.objects.create_user(
        username=f"spacingadmin{viewport['width']}",
        password="Browser-test-wachtwoord-42",
        full_name="Sanne Spacingbeheer",
        status=User.Status.ACTIVE,
        is_volunteer=True,
        is_admin=True,
    )
    Passkey.objects.create(
        user=admin,
        name="Werktoestel",
        credential_id=f"spacing-device-{viewport['width']}".encode(),
        public_key=b"browser-public-key",
    )
    target = User.objects.create_user(
        username=f"spacingtarget{viewport['width']}",
        password="Browser-test-wachtwoord-42",
        full_name="Teun Testaccount",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    TimeEntry.objects.create(
        volunteer=admin,
        started_at=timezone.now() - timedelta(hours=2),
        ended_at=timezone.now() - timedelta(hours=1),
        source=TimeEntry.Source.MANUAL,
        status=TimeEntry.Status.PENDING,
    )

    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_page(viewport=viewport)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()

        page.goto(f"{live_server.url}/")
        registrations = page.locator(".section-heading").filter(
            has=page.get_by_role("heading", name="Mijn registraties", exact=True)
        )
        title_box = registrations.get_by_role(
            "heading", name="Mijn registraties", exact=True
        ).bounding_box()
        # Niet op de hele zin vastpinnen: de regel begint sinds het
        # periodefilter ook voor deze tabel geldt met de gekozen periode. Deze
        # test gaat over de spatiëring, niet over de tekst.
        description_box = registrations.get_by_text(
            "ook zelf ingevoerde uren staan hier direct tussen.",
        ).bounding_box()
        assert title_box and description_box
        assert abs(title_box["x"] - description_box["x"]) < 1
        assert 4 <= description_box["y"] - (
            title_box["y"] + title_box["height"]
        ) <= 10
        registration_row = page.locator(
            ".registrations-table tbody tr"
        ).first
        cell_centers = []
        value_heights = []
        for cell in registration_row.locator("td").all():
            cell_box = cell.bounding_box()
            value_box = cell.locator(".registration-value").bounding_box()
            assert cell_box and value_box
            value_center = value_box["y"] + value_box["height"] / 2
            cell_center = cell_box["y"] + cell_box["height"] / 2
            if viewport["width"] > CARD_TABLE_MAX_WIDTH:
                assert abs(value_center - cell_center) < 1
            cell_centers.append(value_center)
            value_heights.append(value_box["height"])
            label = cell.locator(".registration-label")
            if viewport["width"] <= CARD_TABLE_MAX_WIDTH:
                label_box = label.bounding_box()
                assert label_box
                label_baseline = label.evaluate(
                    """node => {
                        const range = document.createRange();
                        range.selectNodeContents(node);
                        return range.getBoundingClientRect().bottom;
                    }"""
                )
                value_baseline = cell.locator(".registration-value").evaluate(
                    """node => {
                        const walker = document.createTreeWalker(
                            node,
                            NodeFilter.SHOW_TEXT
                        );
                        let textNode = walker.nextNode();
                        while (textNode && !textNode.textContent.trim()) {
                            textNode = walker.nextNode();
                        }
                        if (!textNode) return null;
                        const range = document.createRange();
                        range.selectNodeContents(textNode);
                        return range.getBoundingClientRect().bottom;
                    }"""
                )
                assert value_baseline is not None
                assert abs(label_baseline - value_baseline) <= 1
            else:
                assert label.is_hidden()
        if viewport["width"] > CARD_TABLE_MAX_WIDTH:
            assert max(cell_centers) - min(cell_centers) < 1
            # De actielink in de laatste kolom is bewust 44px hoog voor een
            # bruikbaar raakvlak; de overige celwaarden blijven onderling
            # gelijk en alles blijft verticaal uitgelijnd.
            text_heights = sorted(value_heights)[:-1]
            assert max(text_heights) - min(text_heights) < 1
            assert max(value_heights) <= 48

        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.evaluate("window.scrollBy(0, -180)")
        bottom_surface = page.evaluate(
            """() => {
                const element = document.elementFromPoint(
                    window.innerWidth / 2,
                    window.innerHeight - 1
                );
                return {
                    element: element?.tagName || null,
                    html: getComputedStyle(document.documentElement).backgroundColor,
                    body: getComputedStyle(document.body).backgroundColor,
                    surface: element ? getComputedStyle(element).backgroundColor : null,
                    bodyHeight: document.body.getBoundingClientRect().height,
                    viewportHeight: window.innerHeight
                };
            }"""
        )
        assert bottom_surface["html"] == "rgb(247, 247, 245)"
        assert bottom_surface["body"] == "rgb(247, 247, 245)"
        assert bottom_surface["bodyHeight"] >= bottom_surface["viewportHeight"]

        page.goto(f"{live_server.url}/beheer/accounts/")
        page.get_by_text("Uitnodigingslink maken", exact=True).click()
        for invitation in page.locator(".invitation-option").all():
            roles_box = invitation.locator(".role-form").bounding_box()
            button_box = invitation.locator("button.button.primary").bounding_box()
            assert roles_box and button_box
            assert button_box["y"] - (
                roles_box["y"] + roles_box["height"]
            ) >= 12

        target_row = page.locator(".account-row").filter(
            has_text=target.full_name
        )
        target_row.get_by_text("Account beheren", exact=True).click()
        panel = target_row.locator(".account-action-panel")
        reset_button = panel.get_by_role(
            "button", name="Uren op nul zetten", exact=True
        )
        delete_button = panel.get_by_role(
            "button", name="Account verwijderen", exact=True
        )
        reset_box = reset_button.bounding_box()
        delete_box = delete_button.bounding_box()
        assert reset_box and delete_box
        assert delete_box["y"] - (
            reset_box["y"] + reset_box["height"]
        ) >= 24
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth + 1"
        )
        page.screenshot(
            path=screenshot_path(
                f"critical-spacing-{viewport['width']}.png",
                tmp_path,
            ),
            full_page=True,
        )
        page.locator(".page-heading h1").click()
        assert not target_row.locator(".account-actions").evaluate(
            "node => node.open"
        )
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("scheme", ["light", "dark"], ids=("licht", "donker"))
def test_mobile_menu_can_be_closed_in_every_way(live_server, scheme):
    """Het mobiele menu moet met de knop, buiten klikken, Escape en een link
    dicht kunnen.

    De sluier achter het menu lag eerder op dezelfde stapellaag als de
    plakkende koptekst en won op DOM-volgorde, waardoor hij alle kliks op de
    Menu-knop opving.
    """
    User.objects.create_user(
        username="menugebruiker",
        password="Browser-test-wachtwoord-42",
        full_name="Manon Menu",
        status=User.Status.ACTIVE,
        is_volunteer=True,
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
            color_scheme=scheme,
        )
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill("menugebruiker")
        page.get_by_label("Wachtwoord").fill("Browser-test-wachtwoord-42")
        page.get_by_role("button", name="Inloggen").click()
        page.wait_for_url(f"{live_server.url}/")

        nav = page.locator(".main-nav")
        toggle = page.locator(".nav-toggle")

        def is_open():
            return nav.evaluate("e => e.classList.contains('is-open')")

        # De Menu-knop mag nooit door de sluier worden afgedekt.
        toggle.click()
        assert is_open()
        covering = page.evaluate(
            """() => {
                const r = document.querySelector('.nav-toggle').getBoundingClientRect();
                const el = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                return el.className || el.tagName;
            }"""
        )
        assert "nav-scrim" not in str(covering), covering

        toggle.click()
        assert not is_open(), "tweede klik op Menu moet sluiten"
        assert toggle.get_attribute("aria-expanded") == "false"

        toggle.click()
        page.mouse.click(200, 700)
        assert not is_open(), "buiten het menu klikken moet sluiten"

        toggle.click()
        page.keyboard.press("Escape")
        assert not is_open(), "Escape moet sluiten"

        toggle.click()
        page.locator(".main-nav a").first.click()
        page.wait_for_load_state("networkidle")
        assert not nav.evaluate("e => e.classList.contains('is-open')")

        browser.close()


MOBILE_VIEWPORT = {"width": 390, "height": 844}
# Tot deze breedte staan tabellen als kaarten (UI-FB-03; was 580 px).
CARD_TABLE_MAX_WIDTH = 900
DESKTOP_VIEWPORT = {"width": 1440, "height": 1000}
AUDIT_PASSWORD = "Browser-test-wachtwoord-42"


def _sign_in(page, live_server, username):
    page.goto(f"{live_server.url}/inloggen/")
    page.get_by_label("Gebruikersnaam").fill(username)
    page.get_by_label("Wachtwoord").fill(AUDIT_PASSWORD)
    page.get_by_role("button", name="Inloggen").click()
    page.wait_for_url(f"{live_server.url}/")


def _audit_admin():
    return User.objects.create_user(
        username="layoutbeheer",
        password=AUDIT_PASSWORD,
        full_name="Bea Beheerder",
        status=User.Status.ACTIVE,
        is_volunteer=True,
        is_controller=True,
        is_admin=True,
    )


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_active_admin_tab_stays_in_view_on_a_phone(live_server):
    """De tabstrip scrollt horizontaal; de actieve tab moet meescrollen.

    Bij een strip van ruim 900 pixels in een venster van 350 viel de actieve tab
    van vier van de zes onderdelen volledig buiten beeld. De gebruiker zag dan
    nergens in welk onderdeel hij zat.
    """
    admin = _audit_admin()
    panels = ["beoordelen", "signalen", "uren", "werk", "rondes", "downloaden"]
    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_context(viewport=MOBILE_VIEWPORT).new_page()
        _sign_in(page, live_server, admin.username)
        for panel in panels:
            page.goto(f"{live_server.url}/beheer/?deel={panel}")
            page.wait_for_load_state("networkidle")
            visible = page.evaluate(
                """() => {
                  const active = document.querySelector('.panel-tab.is-active');
                  if (!active) return null;
                  const strip = active.parentElement;
                  const s = strip.getBoundingClientRect();
                  const a = active.getBoundingClientRect();
                  return a.left >= s.left - 1 && a.right <= s.right + 1;
                }"""
            )
            assert visible, f"actieve tab van '{panel}' valt buiten de strip"
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_account_action_panel_fits_the_phone_screen(live_server):
    """De popover met accountacties mag niet buiten het scherm steken.

    Hij kreeg een breedte alsof hij aan de schermrand begon, terwijl hij pas na
    de kaartpadding start. Daardoor stak hij rechts uit en ging de hele pagina
    zijwaarts scrollen.

    De rij van een account dat op activatie wacht krijgt extra inspringing
    (``needs-action``: padding plus een accentrand) en staat bovendien bovenaan.
    Juist daar liep de popover over de rand, dus die rij is de maatgevende test.
    """
    admin = _audit_admin()
    User.objects.create_user(
        username="layoutwachtend",
        password=AUDIT_PASSWORD,
        full_name="Wies Wachtend",
        status=User.Status.PENDING,
        is_volunteer=True,
    )
    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_context(viewport=MOBILE_VIEWPORT).new_page()
        _sign_in(page, live_server, admin.username)
        page.goto(f"{live_server.url}/beheer/accounts/")
        page.wait_for_load_state("networkidle")
        row = page.locator(".account-row.needs-action").first
        row.locator("details.account-actions summary").click()
        box = row.locator(".account-action-panel").bounding_box()
        assert box
        assert box["x"] >= -1, box
        assert box["x"] + box["width"] <= MOBILE_VIEWPORT["width"] + 1, box
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth + 1"
        ), "een geopend paneel mag de pagina niet zijwaarts laten scrollen"
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_form_panel_submit_spans_the_panel_on_a_phone(live_server):
    """Elk formulierpaneel sluit op een telefoon af met een knop over de volle
    panelbreedte.

    Dit was per component los geregeld, waardoor acht panelen een smalle knop
    hielden naast buren met een brede -- op de beveiligingspagina zelfs binnen
    één scherm.
    """
    admin = _audit_admin()
    paths = [
        "/uren/handmatig/",
        "/beheer/platform/",
        "/beheer/pauzes/",
        "/beheer/tegoeden/",
        "/beheer/tegoeden/soorten/",
        "/beheer/tegoeden/regels/",
        "/beheer/tegoeden/dagen/",
        "/beheer/tegoeden/uitbetalen/",
        "/beheer/pasjes/",
        "/beheer/rooster/",
        "/beheer/beveiliging/",
    ]
    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_context(viewport=MOBILE_VIEWPORT).new_page()
        _sign_in(page, live_server, admin.username)
        for path in paths:
            page.goto(f"{live_server.url}{path}")
            page.wait_for_load_state("networkidle")
            gaps = page.evaluate(
                """() => {
                  const out = [];
                  document.querySelectorAll('.form-panel > .button.primary')
                    .forEach(button => {
                      const panel = button.parentElement;
                      const style = getComputedStyle(panel);
                      // Randbreedte telt mee in getBoundingClientRect; zonder
                      // die aftrek lijkt er altijd twee pixel over te blijven.
                      const inner = panel.getBoundingClientRect().width
                        - parseFloat(style.paddingLeft)
                        - parseFloat(style.paddingRight)
                        - parseFloat(style.borderLeftWidth)
                        - parseFloat(style.borderRightWidth);
                      out.push({
                        text: button.textContent.trim(),
                        gap: inner - button.getBoundingClientRect().width,
                      });
                    });
                  return out;
                }"""
            )
            assert gaps, f"geen paneelknop gevonden op {path}"
            for item in gaps:
                assert abs(item["gap"]) <= 1, (path, item)
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_admin_tabs_are_untouched_on_desktop(live_server):
    """Op desktop past de hele strip; daar hoort niets te scrollen."""
    admin = _audit_admin()
    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_context(viewport=DESKTOP_VIEWPORT).new_page()
        _sign_in(page, live_server, admin.username)
        page.goto(f"{live_server.url}/beheer/?deel=downloaden")
        page.wait_for_load_state("networkidle")
        assert page.evaluate(
            """() => {
              const strip = document.querySelector('.panel-tabs');
              return strip.scrollLeft === 0
                && strip.scrollWidth <= strip.clientWidth + 1;
            }"""
        )
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_badge_reader_falls_back_where_web_nfc_is_missing(live_server, tmp_path):
    """Het leesstation mag niet stilvallen op een browser zonder Web NFC.

    Web NFC bestaat alleen in Chrome op Android. Overal elders — een iPad, een
    desktop, deze testbrowser — hoort de QR-code gewoon te blijven werken en
    hoort het scherm te zéggen dat het geen pasjes leest, in plaats van een
    dode knop te tonen of op een fout te stranden.
    """
    werkplek = Location.objects.create(name="Ingang")
    kiosk = Kiosk.objects.create(
        name="Leesstation",
        location=werkplek,
        reads_badges=True,
        enrollment_token_hash=hash_token("koppeltoken"),
        enrollment_expires_at=timezone.now() + timedelta(minutes=10),
    )
    with sync_playwright() as playwright:
        browser = launch_audit_browser(playwright)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        fouten = []
        page.on("pageerror", lambda error: fouten.append(str(error)))
        page.on(
            "console",
            lambda message: (
                fouten.append(message.text) if message.type == "error" else None
            ),
        )
        # Inschrijven zet de apparaatsleutel in de lokale opslag en levert
        # meteen het kioskscherm op.
        page.goto(f"{live_server.url}/kiosk/{kiosk.pk}/enroll/koppeltoken/")
        page.get_by_role("button", name="Dit QR-scherm koppelen").click()
        page.wait_for_url(f"{live_server.url}/kiosk/{kiosk.pk}/")
        page.locator("[data-badge-state]").wait_for()
        assert "geen pasjes lezen" in page.locator("[data-badge-state]").inner_text()
        assert not page.locator("[data-badge-start]").is_visible()
        # En geen uitnodiging om een pasje aan te bieden aan een scherm dat er
        # niets mee kan.
        assert page.locator("[data-badge-hint]").is_hidden()
        # De QR-kant blijft gewoon draaien.
        # Geen `wait_for_function`: dat pollt met `new Function`, en de CSP
        # blokkeert eval (FB-009). Een locator wacht via Playwright zelf.
        expect(page.locator(".qr-stage img").first).to_have_attribute("src", re.compile(r".+"))
        assert page.locator("[data-badge-panel]").is_hidden()
        page.screenshot(
            path=screenshot_path("kiosk-badge-fallback.png", tmp_path),
            full_page=True,
        )
        assert not fouten
        browser.close()
