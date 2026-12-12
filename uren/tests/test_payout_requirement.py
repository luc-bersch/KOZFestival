from django.test import TestCase
from django.urls import reverse

from uren.models import AuditEvent, PayoutAccount, PlatformSettings

from .factories import mark_recent, passkey, user


NL_IBAN = "NL91ABNA0417164300"


class RequirementBase(TestCase):
    def setUp(self):
        self.platform = PlatformSettings.objects.create(
            pk=1, name="FeestBouwers", payout_account_required=True
        )
        self.volunteer = user(full_name="Vera Vrijwilliger")
        self.client.force_login(self.volunteer)


class RequirementRedirectTests(RequirementBase):
    def test_the_credits_page_waits_for_the_account_number(self):
        response = self.client.get(reverse("credits"))
        self.assertRedirects(response, reverse("passkey_manage"))

    def test_the_own_download_waits_too(self):
        response = self.client.get(reverse("own_hours_export", args=["csv"]))
        self.assertRedirects(response, reverse("passkey_manage"))

    def test_clocking_and_submitting_hours_keep_working(self):
        # Uren zijn het enige wat je écht niet kwijt wilt; iemand bij de poort
        # mag hier nooit op stuklopen.
        for name in ("dashboard", "manual_entry", "privacy", "passkey_manage"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_the_rest_of_the_app_stays_open(self):
        # Na het inloggen komt een nieuwe vrijwilliger op Start, niet op een
        # formulier: alleen de eigen tegoeden en downloads wachten.
        for name in ("start", "activities", "my_hours", "dashboard"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        self.assertRedirects(
            self.client.get(reverse("own_credits_export", args=["csv"])), reverse("passkey_manage")
        )

    def test_the_dashboard_says_what_is_missing(self):
        for name in ("dashboard", "start"):
            self.assertContains(self.client.get(reverse(name)), "Vul je rekeningnummer in")

    def test_filling_it_in_lifts_the_block(self):
        PayoutAccount.objects.create(
            user=self.volunteer, holder_name="Vera Vrijwilliger", iban=NL_IBAN
        )
        self.assertEqual(self.client.get(reverse("credits")).status_code, 404)
        self.assertNotContains(
            self.client.get(reverse("dashboard")), "Vul je rekeningnummer in"
        )

    def test_without_the_setting_nothing_is_blocked(self):
        self.platform.payout_account_required = False
        self.platform.save(update_fields=("payout_account_required",))
        self.assertEqual(self.client.get(reverse("credits")).status_code, 404)


class RequirementExemptionTests(RequirementBase):
    def check_exempt(self):
        # 404 in plaats van een omleiding: de tegoedenpagina staat uit, maar de
        # verplichting stuurt niemand meer weg.
        self.assertEqual(self.client.get(reverse("credits")).status_code, 404)
        self.assertNotContains(
            self.client.get(reverse("dashboard")), "Vul je rekeningnummer in"
        )

    def test_someone_excluded_from_credits_is_exempt(self):
        self.volunteer.credits_excluded = True
        self.volunteer.credits_excluded_reason = "Neemt niets aan"
        self.volunteer.save(
            update_fields=("credits_excluded", "credits_excluded_reason")
        )
        self.check_exempt()

    def test_a_badge_only_account_is_exempt(self):
        # Die kan niet inloggen en dus niets invullen.
        self.volunteer.badge_only = True
        self.volunteer.save(update_fields=("badge_only",))
        from uren.middleware import payout_account_missing
        self.assertFalse(payout_account_missing(self.volunteer))
        self.assertRedirects(self.client.get(reverse("credits")), "/inloggen/?next=/tegoeden/")

    def test_an_admin_is_never_sent_away(self):
        # Anders leidt de app een beheerder weg van de pagina waar de
        # schakelaar staat, en sluit hij zichzelf buiten.
        self.volunteer.is_admin = True
        self.volunteer.save(update_fields=("is_admin",))
        self.assertEqual(
            self.client.get(reverse("platform_settings_edit")).status_code, 200
        )


class AdminFillsInPayoutTests(TestCase):
    def setUp(self):
        PlatformSettings.objects.create(
            pk=1, name="FeestBouwers", payout_account_required=True
        )
        self.volunteer = user(full_name="Hanna Handmatig", badge_only=True)
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def fill(self, **overrides):
        data = {
            "actie": "uitbetaling_invullen",
            "holder_name": "Hanna Handmatig",
            "iban": NL_IBAN,
            "confirmed": "on",
        }
        data.update(overrides)
        mark_recent(self.client, self.key)
        return self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]), data
        )

    def test_an_admin_can_fill_it_in_for_someone_who_cannot_log_in(self):
        response = self.fill()
        self.assertRedirects(
            response, reverse("credit_balance_detail", args=[self.volunteer.pk])
        )
        account = PayoutAccount.objects.get(user=self.volunteer)
        self.assertEqual(account.iban, NL_IBAN)
        self.assertEqual(account.filled_by, self.admin)
        self.assertEqual(account.check_status, PayoutAccount.Check.VERIFIED)
        self.assertTrue(account.payable)
        self.assertEqual(account.status_label, "ingevuld door beheer")

    def test_blocking_your_own_entry_does_not_get_around_the_second_admin(self):
        """Wie het nummer invulde, keurt het nooit zelf goed zolang er een
        andere beheerder is: ook niet door het eerst te blokkeren."""
        second = user(
            username="tweede", full_name="Tom Tweede", is_admin=True, is_volunteer=False
        )
        self.fill()
        account = PayoutAccount.objects.get(user=self.volunteer)
        self.assertEqual(account.check_status, PayoutAccount.Check.MISMATCH)
        url = reverse("credit_balance_detail", args=[self.volunteer.pk])
        for action in ("uitbetaling_afkeuren", "uitbetaling_goedkeuren"):
            account.refresh_from_db()
            mark_recent(self.client, self.key)
            self.client.post(url, {"actie": action, "payout_fingerprint": account.fingerprint})
        account.refresh_from_db()
        self.assertEqual(account.check_status, PayoutAccount.Check.MISMATCH)
        self.assertEqual(account.filled_by, self.admin)
        self.assertFalse(account.payable)
        self.assertEqual(account.status_label, "geblokkeerd door beheer")
        self.assertFalse(AuditEvent.objects.filter(action="account.payout_verified").exists())
        # Geblokkeerd wacht niet meer op iemand: het signaal is weg.
        from uren.risk import detect_signals
        kinds = {signal.kind for signal in detect_signals()}
        self.assertNotIn("rekening_wacht_op_tweede_beheerder", kinds)
        # De tweede beheerder kan het wel alsnog goedkeuren.
        key = passkey(second)
        self.client.force_login(second)
        mark_recent(self.client, key)
        self.client.post(url, {"actie": "uitbetaling_goedkeuren", "payout_fingerprint": account.fingerprint})
        account.refresh_from_db()
        self.assertEqual(account.check_status, PayoutAccount.Check.VERIFIED)
        self.assertEqual(account.checked_by, second)

    def test_that_it_was_the_admin_stays_visible_in_the_audit(self):
        self.fill()
        event = AuditEvent.objects.get(action="account.payout_filled_by_admin")
        self.assertEqual(event.details["iban_laatste_vier"], "4300")
        self.assertNotIn(NL_IBAN, str(event.details))

    def test_without_the_confirmation_nothing_is_stored(self):
        response = self.fill(confirmed="")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PayoutAccount.objects.exists())

    def test_an_invalid_number_is_refused(self):
        response = self.fill(iban="NL00FOUT0000000000")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PayoutAccount.objects.exists())

    def test_a_volunteer_cannot_fill_it_in_for_someone_else(self):
        andere = user(username="andere")
        # Mét eigen rekeningnummer, anders stuurt de verplichting hem weg
        # vóórdat de rechtencontrole eraan toekomt en toetst deze test de
        # verkeerde grens.
        PayoutAccount.objects.create(
            user=andere, holder_name="Andere Vrijwilliger", iban=NL_IBAN
        )
        self.client.force_login(andere)
        response = self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]),
            {"actie": "uitbetaling_invullen"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(PayoutAccount.objects.filter(user=self.volunteer).exists())


class RequirementSettingTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def test_switching_it_on_is_recorded(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("platform_settings_edit"),
            {
                "actie": "uitbetaling",
                "uitbetaling-payout_debtor_name": "",
                "uitbetaling-payout_debtor_iban": "",
                "uitbetaling-payout_debtor_bic": "",
                "uitbetaling-payout_remittance_template": "Vergoeding",
                "uitbetaling-sepa_format": "pain.001.001.03",
                "uitbetaling-payout_account_required": "on",
            },
        )
        self.assertRedirects(response, reverse("platform_settings_edit"))
        self.assertTrue(PlatformSettings.objects.get(pk=1).payout_account_required)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="platform.payout_requirement_updated"
            ).exists()
        )


class FailedLoginAuditTests(TestCase):
    """C6 (december 2026): wat iemand intypt bij een mislukte login komt niet
    in het log; een bestaand account wordt wel het doel."""

    def test_the_typed_name_is_not_kept(self):
        known = user(username="sanne")
        self.client.post(reverse("login"), {"username": "Sanne", "password": "fout-fout-fout"})
        self.client.post(reverse("login"), {"username": "geheim123", "password": "fout-fout-fout"})
        first, second = AuditEvent.objects.filter(action="authentication.failed").order_by("sequence")
        self.assertEqual((first.target_id, first.details), (str(known.pk), {"known_account": True}))
        self.assertEqual(second.details, {"known_account": False})
        self.assertNotIn("geheim123", str(second.details) + str(second.target_id))
