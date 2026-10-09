from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from uren import iban as iban_tools
from uren.models import AuditEvent, PayoutAccount, User
from uren.payouts import names_look_alike
from uren.risk import detect_signals

from .factories import mark_recent, passkey, user


# Geldige testnummers volgens mod-97.
NL_IBAN = "NL91ABNA0417164300"
BE_IBAN = "BE68539007547034"
TR_IBAN = "TR330006100519786457841326"


class IBANTests(TestCase):
    def test_a_valid_dutch_number_passes(self):
        self.assertEqual(iban_tools.validate("nl91 abna 0417 1643 00"), NL_IBAN)

    def test_a_wrong_check_digit_is_refused(self):
        with self.assertRaises(iban_tools.IBANError):
            iban_tools.validate("NL92ABNA0417164300")

    def test_a_wrong_length_names_the_country(self):
        with self.assertRaises(iban_tools.IBANError) as raised:
            iban_tools.validate("NL91ABNA041716430")
        self.assertIn("18 tekens", str(raised.exception))

    def test_other_sepa_countries_are_accepted(self):
        self.assertTrue(iban_tools.is_valid(BE_IBAN))
        self.assertTrue(iban_tools.in_sepa(BE_IBAN))

    def test_a_number_outside_sepa_is_valid_but_marked(self):
        self.assertTrue(iban_tools.is_valid(TR_IBAN))
        self.assertFalse(iban_tools.in_sepa(TR_IBAN))

    def test_formatting_and_last_digits(self):
        self.assertEqual(iban_tools.formatted(NL_IBAN), "NL91 ABNA 0417 1643 00")
        self.assertEqual(iban_tools.last_digits(NL_IBAN), "4300")


class NameMatchingTests(TestCase):
    def test_the_same_name_matches(self):
        self.assertTrue(names_look_alike("Vera Vrijwilliger", "Vera Vrijwilliger"))

    def test_initials_match_full_first_names(self):
        self.assertTrue(names_look_alike("V. Vrijwilliger", "Vera Vrijwilliger"))

    def test_infixes_and_accents_do_not_matter(self):
        self.assertTrue(names_look_alike("jan de vries", "Jan de Vríes"))
        self.assertTrue(names_look_alike("Vries, Jan de", "Jan de Vries"))

    def test_another_persons_name_does_not_match(self):
        self.assertFalse(names_look_alike("Piet Pietersen", "Vera Vrijwilliger"))

    def test_an_empty_name_never_matches(self):
        self.assertFalse(names_look_alike("", "Vera Vrijwilliger"))

    def test_initials_when_the_first_name_is_longer_than_the_surname(self):
        """W-FB-02: "Sanne" is langer dan "Stal"; de langste naam was geen achternaam."""
        for holder in ("S. Stal", "S Stal", "S.M. Stal", "STAL S", "Stal, S.", "Sanne Stal"):
            with self.subTest(holder=holder):
                self.assertTrue(names_look_alike(holder, "Sanne Stal"))
        self.assertTrue(names_look_alike("T. Bakker", "Thomas Bakker"))

    def test_initials_with_infixes_and_hyphens(self):
        self.assertTrue(names_look_alike("A.M. van 't Hof", "Anne-Marie van 't Hof"))
        self.assertTrue(names_look_alike("J.W. 's Gravesande", "Jan-Willem 's Gravesande"))
        self.assertTrue(names_look_alike(
            "W.A.H. van Lynden tot Oldenaller",
            "Willemijn Alexandra Henriëtte van Lynden tot Oldenaller",
        ))
        self.assertTrue(names_look_alike("HOF AM VAN 'T", "Anne-Marie van 't Hof"))

    def test_someone_else_is_still_noticed(self):
        self.assertFalse(names_look_alike("M. Stal", "Sanne Stal"))
        self.assertFalse(names_look_alike("Maria Stal", "Sanne Stal"))
        self.assertFalse(names_look_alike("Sanne", "Sanne Stal"))
        self.assertFalse(names_look_alike("S. de Vries", "Sanne Stal"))
        self.assertFalse(names_look_alike(
            "A.M. van 't Hooft-Vanderbilt de Groot-Oosterhuis en/of J.P. de Groot",
            "Anne-Marie van 't Hooft-Vanderbilt de Groot-Oosterhuis",
        ))
        self.assertFalse(names_look_alike("Stichting Steunfonds Bouwers", "Fatima El Amrani-Bouzid"))


class PayoutAccountModelTests(TestCase):
    def setUp(self):
        self.volunteer = user()

    def test_an_invalid_number_is_refused(self):
        account = PayoutAccount(
            user=self.volunteer,
            holder_name="Vera Vrijwilliger",
            iban="NL00FOUT0000000000",
        )
        with self.assertRaises(ValidationError) as raised:
            account.full_clean()
        self.assertIn("iban", raised.exception.message_dict)

    def test_saving_normalises_and_marks_the_zone(self):
        account = PayoutAccount.objects.create(
            user=self.volunteer,
            holder_name="Vera Vrijwilliger",
            iban="nl91 abna 0417 1643 00",
        )
        self.assertEqual(account.iban, NL_IBAN)
        self.assertTrue(account.in_sepa)
        self.assertEqual(account.status_label, "door de vrijwilliger opgegeven")
        # Zelf opgegeven is genoeg: een beheerder kan de combinatie naam en
        # rekeningnummer toch niet vaststellen.
        self.assertTrue(account.payable)
        self.assertEqual(account.blocking_reason, "")

    def test_a_number_outside_sepa_is_blocked_from_the_batch(self):
        account = PayoutAccount.objects.create(
            user=self.volunteer,
            holder_name="Vera Vrijwilliger",
            iban=TR_IBAN,
            check_status=PayoutAccount.Check.VERIFIED,
        )
        self.assertFalse(account.in_sepa)
        self.assertFalse(account.payable)
        self.assertIn("buiten de SEPA-zone", account.blocking_reason)


class PayoutSelfServiceTests(TestCase):
    def setUp(self):
        self.volunteer = user(full_name="Vera Vrijwilliger")
        self.key = passkey(self.volunteer)
        self.client.force_login(self.volunteer)

    def post(self, **fields):
        data = {
            "actie": "uitbetaling",
            "uitbetaling-holder_name": "Vera Vrijwilliger",
            "uitbetaling-iban": NL_IBAN,
            "uitbetaling-confirmed": "on",
        }
        data.update(fields)
        return self.client.post(reverse("passkey_manage"), data)

    def test_a_volunteer_can_store_a_payout_account(self):
        mark_recent(self.client, self.key, purpose="payout_account")
        response = self.post()
        self.assertRedirects(response, reverse("passkey_manage"))
        account = PayoutAccount.objects.get(user=self.volunteer)
        self.assertEqual(account.iban, NL_IBAN)
        self.assertEqual(account.check_status, PayoutAccount.Check.SELF_DECLARED)
        self.assertTrue(account.payable)
        event = AuditEvent.objects.get(action="account.payout_updated")
        self.assertEqual(event.details["iban_laatste_vier"], "4300")
        self.assertNotIn(NL_IBAN, str(event.details))

    def test_a_deviating_name_is_flagged_straight_away(self):
        mark_recent(self.client, self.key, purpose="payout_account")
        self.post(**{"uitbetaling-holder_name": "Piet Pietersen"})
        account = PayoutAccount.objects.get(user=self.volunteer)
        self.assertEqual(account.check_status, PayoutAccount.Check.MISMATCH)

    def test_without_confirmation_nothing_is_stored(self):
        mark_recent(self.client, self.key, purpose="payout_account")
        response = self.post(**{"uitbetaling-confirmed": ""})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PayoutAccount.objects.exists())

    def test_without_a_recent_passkey_nothing_is_stored(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PayoutAccount.objects.exists())

    def test_changing_the_number_asks_for_a_new_check(self):
        account = PayoutAccount.objects.create(
            user=self.volunteer,
            holder_name="Vera Vrijwilliger",
            iban=NL_IBAN,
            check_status=PayoutAccount.Check.VERIFIED,
        )
        mark_recent(self.client, self.key, purpose="payout_account")
        self.post(**{"uitbetaling-iban": BE_IBAN})
        account.refresh_from_db()
        self.assertEqual(account.iban, BE_IBAN)
        self.assertEqual(account.check_status, PayoutAccount.Check.SELF_DECLARED)
        self.assertIsNone(account.checked_by)

    def test_a_volunteer_can_remove_the_payout_account(self):
        PayoutAccount.objects.create(
            user=self.volunteer,
            holder_name="Vera Vrijwilliger",
            iban=NL_IBAN,
        )
        mark_recent(self.client, self.key, purpose="payout_account")
        response = self.client.post(
            reverse("passkey_manage"), {"actie": "uitbetaling_wissen"}
        )
        self.assertRedirects(response, reverse("passkey_manage"))
        self.assertFalse(PayoutAccount.objects.exists())

    def test_the_email_form_still_works_alongside_it(self):
        mark_recent(self.client, self.key, purpose="account_email")
        response = self.client.post(
            reverse("passkey_manage"), {"email": "vera@voorbeeld.nl"}
        )
        self.assertRedirects(response, reverse("passkey_manage"))
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.email, "vera@voorbeeld.nl")


class PayoutVerificationTests(TestCase):
    def setUp(self):
        self.volunteer = user(full_name="Vera Vrijwilliger")
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        self.account = PayoutAccount.objects.create(
            user=self.volunteer,
            holder_name="Vera Vrijwilliger",
            iban=NL_IBAN,
        )

    def test_a_deviating_name_waits_for_a_decision(self):
        self.account.check_status = PayoutAccount.Check.MISMATCH
        self.account.save(update_fields=("check_status",))
        self.assertFalse(self.account.payable)
        self.assertIn("wijkt af", self.account.blocking_reason)

    def test_an_admin_can_approve(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]),
            {"actie": "uitbetaling_goedkeuren", "payout_fingerprint": self.account.fingerprint},
        )
        self.assertRedirects(
            response, reverse("credit_balance_detail", args=[self.volunteer.pk])
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.check_status, PayoutAccount.Check.VERIFIED)
        self.assertEqual(self.account.checked_by, self.admin)
        self.assertTrue(self.account.payable)
        self.assertTrue(
            AuditEvent.objects.filter(action="account.payout_verified").exists()
        )

    def test_an_admin_can_reject(self):
        mark_recent(self.client, self.key)
        self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]),
            {"actie": "uitbetaling_afkeuren", "payout_fingerprint": self.account.fingerprint},
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.check_status, PayoutAccount.Check.MISMATCH)
        self.assertFalse(self.account.payable)

    def test_deleting_an_account_removes_the_payout_details(self):
        mark_recent(self.client, self.key)
        self.client.post(reverse("account_delete", args=[self.volunteer.pk]))
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.status, User.Status.DELETED)
        self.assertFalse(PayoutAccount.objects.exists())


class PayoutSignalTests(TestCase):
    def test_a_shared_account_number_is_a_high_signal(self):
        first = user(username="een", full_name="Vera Vrijwilliger")
        second = user(username="twee", full_name="Piet Pietersen")
        for account in (first, second):
            PayoutAccount.objects.create(
                user=account,
                holder_name=account.get_full_name(),
                iban=NL_IBAN,
            )
        signals = [
            signal
            for signal in detect_signals()
            if signal.kind == "gedeeld_rekeningnummer"
        ]
        self.assertEqual(len(signals), 1)
        self.assertTrue(signals[0].is_high)
        self.assertIn("4300", signals[0].detail)

    def test_a_deviating_name_is_a_signal(self):
        volunteer = user(full_name="Vera Vrijwilliger")
        PayoutAccount.objects.create(
            user=volunteer,
            holder_name="Piet Pietersen",
            iban=NL_IBAN,
            check_status=PayoutAccount.Check.MISMATCH,
        )
        signals = [
            signal
            for signal in detect_signals()
            if signal.kind == "tenaamstelling_wijkt_af"
        ]
        self.assertEqual(len(signals), 1)
        self.assertIn("Piet Pietersen", signals[0].detail)
