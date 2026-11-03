from datetime import timedelta

import pytest
from playwright.sync_api import sync_playwright
from django.utils import timezone

from uren.models import CreditPayoutBatch, CreditRule, CreditType, PayoutAccount, PlatformSettings, TimeEntry, User
from uren.payouts import create_batch


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_download_confirms_identity_without_confirming_bank_execution(live_server):
    admin = User.objects.create_user(username="download-admin", password="Download-test-password-42",
        full_name="Download Beheer", status="active", is_admin=True, is_volunteer=False)
    person = User.objects.create_user(username="recipient", full_name="Vera Vrijwilliger", status="active")
    money, _ = CreditType.objects.get_or_create(key="uitbetaling", defaults={
        "name": "Uitbetaling", "unit": "money", "decimals": 2, "payable": True,
    })
    CreditRule.objects.create(credit_type=money, name="Tarief", amount=5)
    TimeEntry.objects.create(volunteer=person, started_at=timezone.now()-timedelta(hours=2),
        ended_at=timezone.now()-timedelta(hours=1), status="approved", source="manual")
    PayoutAccount.objects.create(user=person, holder_name=person.full_name, iban="NL91ABNA0417164300")
    platform, _ = PlatformSettings.objects.update_or_create(pk=1, defaults={
        "payout_debtor_name": "Vereniging", "payout_debtor_iban": "NL02ABNA0123456789",
        # The real identity endpoint decides whether a ceremony is needed.
        # Device ceremonies themselves have separate browser regression tests.
        "passkey_policy": "disabled", "passkey_policy_reason": "Isolated browser test",
    })
    batch, _ = create_batch(actor=admin, execution_date=timezone.localdate(), platform=platform)
    identity_requests = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.on("request", lambda request: identity_requests.append(request.url)
                if request.url.endswith("/api/passkeys/bevestiging/start/") else None)
        page.goto(f"{live_server.url}/inloggen/")
        page.get_by_label("Gebruikersnaam").fill(admin.username)
        page.get_by_label("Wachtwoord", exact=True).fill("Download-test-password-42")
        page.get_by_role("button", name="Inloggen", exact=True).click()
        page.wait_for_url(f"{live_server.url}/")
        page.goto(f"{live_server.url}/beheer/tegoeden/uitbetalen/{batch.pk}/")
        with page.expect_download() as download:
            page.get_by_role("button", name="Bankbestand", exact=True).click()
        assert download.value.suggested_filename == f"{batch.reference}.xml"
        assert download.value.failure() is None
        assert len(identity_requests) == 1
        browser.close()
    batch.refresh_from_db()
    assert batch.status == CreditPayoutBatch.Status.FINAL
    assert batch.settled_at is None
