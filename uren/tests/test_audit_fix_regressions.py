"""Cross-component regressions from the 22-point production-source audit."""

import io
import json
import os
import socket
import subprocess
import tempfile
import uuid
from datetime import datetime, time as clock_time, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch, Mock, ANY

from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.test import TestCase, SimpleTestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from lxml import etree
from openpyxl import load_workbook

from uren.accounting import correct_closed_period
from uren.credits_engine import summarise
from uren.iban import validate, IBANError
from uren.locking import domain_transaction
from uren.models import (
    AuditEvent,
    AttendanceProof, AttendanceRound, AttendanceRoundParticipant, CreditCondition, CreditEntry,
    CreditRule, CreditType, FinancialPeriod, FinancialPolicyVersion, Kiosk,
    NFCTag, PasswordResetGrant, PasskeyRecovery, PayoutAccount, PlatformSettings,
    PushDelivery, PushSubscription, SpecialDay, TagKeyTransition, TagProvisioningToken,
    TimeEntry, VolunteerBadge,
)
from uren.payouts import create_batch
from uren.push import deliver_pending, wake
from uren.push_transport import deliver, resolve_public, validate_endpoint
from uren.retention import enforce_retention
from uren.security import encrypt_tag_key, hash_token, ntag_sdm_mac, parse_sdm_counter
from uren.sepa import build_credit_transfer, _schema
from .factories import location, mark_recent, passkey, user
from .test_provisioning import provisioning_token


class AccountingRegressionTests(TestCase):
    def setUp(self):
        self.admin = user(username="auditor", is_admin=True, is_volunteer=False)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.person = user(username="worker")
        self.money = CreditType.objects.get(key="uitbetaling")
        self.rate = CreditRule.objects.create(credit_type=self.money, name="Uurloon", amount=5)
        self.start = (timezone.now() - timedelta(days=2)).replace(hour=8, minute=0, second=0, microsecond=0)
        self.platform = PlatformSettings.objects.create(pk=1, payout_debtor_name="Vereniging", payout_debtor_iban="NL02ABNA0123456789")
        PayoutAccount.objects.create(user=self.person, holder_name=self.person.full_name, iban="NL91ABNA0417164300")

    def entry(self, hours=10, start=None):
        return TimeEntry.objects.create(volunteer=self.person, started_at=start or self.start,
            ended_at=(start or self.start)+timedelta(hours=hours), source="manual", status="approved")

    def balance(self):
        self.person.refresh_from_db()
        return summarise(self.person).result_for("uitbetaling").balance

    def reset(self):
        response = self.client.post(reverse("account_hours_reset", args=[self.person.pk]))
        self.assertEqual(response.status_code, 302)
        self.person.refresh_from_db()

    def batch(self):
        return create_batch(actor=self.admin, execution_date=timezone.localdate(), platform=self.platform)[0]

    def test_consumption_tracks_the_actual_part_of_one_shift(self):
        self.entry(8)
        morning = SpecialDay.objects.create(key="morning", name="Ochtend", starts_at=self.start, ends_at=self.start+timedelta(hours=4))
        self.rate.hours_scope = "day"
        self.rate.hours_special_day = morning
        self.rate.order = 2
        self.rate.save()
        CreditRule.objects.create(credit_type=self.money, name="Vast", amount=100, payout_kind="fixed",
            hours_scope="day", hours_special_day=morning, consumes_hours=True, order=1)
        self.assertEqual(self.balance(), Decimal("100.00"))

    def test_exclusions_are_a_union_intersected_with_scope(self):
        self.entry(8)
        morning = SpecialDay.objects.create(key="morning", name="Ochtend", starts_at=self.start, ends_at=self.start+timedelta(hours=4))
        afternoon = SpecialDay.objects.create(key="afternoon", name="Middag", starts_at=self.start+timedelta(hours=4), ends_at=self.start+timedelta(hours=8))
        self.rate.hours_scope = "day"
        self.rate.hours_special_day = morning
        self.rate.save()
        self.rate.excluded_special_days.add(afternoon)
        self.assertEqual(self.balance(), Decimal("20.00"))
        self.rate.hours_scope = "all"
        self.rate.hours_special_day = None
        self.rate.save()
        overlapping = SpecialDay.objects.create(key="overlap", name="Overlap", starts_at=self.start+timedelta(hours=6), ends_at=self.start+timedelta(hours=8))
        self.rate.excluded_special_days.add(overlapping)
        self.assertEqual(self.balance(), Decimal("20.00"))

    def test_rule_expiration_does_not_remove_earned_or_frozen_money(self):
        self.entry()
        self.rate.valid_through = timezone.localdate(self.start)
        self.rate.save()
        self.assertEqual(self.balance(), Decimal("50.00"))
        self.reset()
        self.assertEqual(self.balance(), Decimal("50.00"))
        self.assertEqual(self.batch().total, Decimal("50.00"))
        self.assertEqual(self.balance(), Decimal("0.00"))

    def test_fixed_rule_does_not_pay_again_in_empty_reset_period(self):
        self.entry()
        self.rate.payout_kind = "fixed"
        self.rate.amount = 100
        self.rate.save()
        self.reset()
        self.assertEqual(self.balance(), Decimal("100"))
        self.reset()
        self.assertEqual(self.balance(), Decimal("100"))

    @override_settings(PRIVACY_HOURS_RETENTION_YEARS=1)
    def test_retention_keeps_fractional_break_allocation_and_day_conditions(self):
        start = self.start-timedelta(days=400)
        entry = self.entry(8, start)
        entry.break_minutes = 31
        entry.save()
        day = SpecialDay.objects.create(key="early", name="Ochtend", starts_at=start, ends_at=start+timedelta(hours=3, minutes=17))
        self.rate.hours_scope = "day"
        self.rate.hours_special_day = day
        self.rate.save()
        CreditCondition.objects.create(rule=self.rate, kind="in_before", special_day=day, moment=start)
        before = self.balance()
        self.assertGreater(before, 0)
        enforce_retention()
        self.assertEqual(self.balance(), before)

    def test_closed_period_correction_uses_historical_rate_and_books_delta(self):
        entry = self.entry()
        self.reset()
        self.rate.amount = 99
        self.rate.save()
        response = self.client.post(reverse("admin_entry_edit", args=[entry.pk]), {
            "started_at": timezone.localtime(self.start).strftime("%Y-%m-%dT%H:%M"),
            "ended_at": timezone.localtime(self.start+timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M"), "note": "",
        })
        self.assertEqual(response.status_code, 302, response.content)
        self.assertEqual(self.balance(), Decimal("40.00"))
        adjustment = CreditEntry.objects.get(kind="adjustment")
        self.assertEqual(adjustment.amount, Decimal("-10"))
        self.assertIn("Historische urencorrectie", adjustment.reason)
        with domain_transaction():
            entry.refresh_from_db()
            correct_closed_period(entry, actor=self.admin, reason="Retry")
        self.assertEqual(CreditEntry.objects.filter(kind="adjustment").count(), 1)

    def test_historical_exclusion_survives_reenabling_the_account(self):
        self.person.credits_excluded = True
        self.person.save(update_fields=("credits_excluded",))
        entry = self.entry()
        self.reset()
        self.person.credits_excluded = False
        self.person.save(update_fields=("credits_excluded",))
        with domain_transaction():
            entry.ended_at -= timedelta(hours=2)
            entry.save()
            correct_closed_period(entry, actor=self.admin, reason="Historische correctie")
        self.assertEqual(self.balance(), Decimal("0"))
        self.assertFalse(CreditEntry.objects.filter(kind="adjustment").exists())

    def test_late_attendance_observation_and_reapproval_book_historical_deltas(self):
        entry = self.entry()
        self.admin.is_controller = True
        self.admin.save(update_fields=("is_controller",))
        round_obj = AttendanceRound.objects.create(controller=self.admin, location=location(),
            roster_frozen_at=entry.started_at+timedelta(hours=1))
        AttendanceRoundParticipant.objects.create(round=round_obj, volunteer=self.person, entry=entry)
        self.reset()
        result = self.client.post(reverse("observe", args=[round_obj.pk, self.person.pk]),
            {"outcome": "not_found", "note": "Late vastlegging"})
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.balance(), Decimal("0"))
        self.assertEqual(CreditEntry.objects.get(kind="adjustment").amount, Decimal("-50"))
        result = self.client.post(reverse("entry_approve", args=[entry.pk]))
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.balance(), Decimal("50"))
        self.assertCountEqual(list(CreditEntry.objects.filter(kind="adjustment").values_list("amount", flat=True)),
                              [Decimal("-50"), Decimal("50")])

    def test_historical_date_boundaries_do_not_move_with_platform_timezone(self):
        day = timezone.localdate()-timedelta(days=2)
        start = timezone.make_aware(datetime.combine(day, clock_time.min))
        entry = self.entry(2, start)
        self.rate.valid_from = day
        self.rate.valid_through = day
        self.rate.save()
        self.reset()
        with override_settings(TIME_ZONE="America/New_York"), domain_transaction():
            entry.ended_at -= timedelta(minutes=30)
            entry.save()
            correct_closed_period(entry, actor=self.admin, reason="Half uur teveel")
        self.assertEqual(self.balance(), Decimal("7.50"))

    @override_settings(PRIVACY_HOURS_RETENTION_YEARS=1)
    def test_retention_preserves_current_earnings_without_individual_clock_dates(self):
        old = self.start-timedelta(days=400)
        self.entry(start=old)
        before = self.balance()
        enforce_retention()
        self.assertFalse(TimeEntry.objects.exists())
        self.assertEqual(self.balance(), before)
        retained = json.dumps(FinancialPeriod.objects.get().retained_inputs)
        self.assertNotIn(old.isoformat(), retained)
        self.assertNotIn(self.person.full_name, retained)
        enforce_retention()
        self.assertEqual(self.balance(), before)

    @override_settings(PRIVACY_HOURS_RETENTION_YEARS=1)
    def test_retained_inputs_keep_thresholds_for_later_closed_period_correction(self):
        self.entry(8, self.start-timedelta(days=400))
        recent = self.entry(2)
        self.rate.payout_kind = "fixed"
        self.rate.amount = 100
        self.rate.save()
        CreditCondition.objects.create(rule=self.rate, kind="min_total", threshold_hours=10)
        self.reset()
        enforce_retention()
        self.assertEqual(self.balance(), Decimal("100.00"))
        with domain_transaction():
            recent.ended_at -= timedelta(hours=1)
            recent.save()
            correct_closed_period(recent, actor=self.admin, reason="Eén uur teveel")
        self.assertEqual(self.balance(), Decimal("0.00"))

    @override_settings(PRIVACY_HOURS_RETENTION_YEARS=1)
    def test_staggered_ledger_retention_keeps_zero_balance(self):
        with patch("django.utils.timezone.now", return_value=timezone.now()-timedelta(days=400)):
            CreditEntry.objects.create(user=self.person, credit_type=self.money, amount=100, kind="frozen", hours_cycle=1)
        CreditEntry.objects.create(user=self.person, credit_type=self.money, amount=-100, kind="payout", hours_cycle=1)
        self.assertEqual(self.balance(), Decimal("0"))
        enforce_retention()
        self.assertEqual(self.balance(), Decimal("0"))

    def test_policy_and_ledger_are_database_immutable(self):
        self.entry()
        self.reset()
        for model, updates in ((FinancialPolicyVersion, {"terms": {}}), (CreditEntry, {"amount": 1})):
            with self.assertRaises(DatabaseError), transaction.atomic():
                model.objects.update(**updates)

    def test_optional_django_admin_cannot_bypass_financial_correction_workflow(self):
        entry = self.entry()
        self.reset()
        self.admin.is_staff = True
        self.admin.is_superuser = True
        self.admin.save(update_fields=("is_staff", "is_superuser"))
        with override_settings(ROOT_URLCONF="uren.tests.urls_admin"):
            url = reverse("admin:uren_timeentry_change", args=[entry.pk])
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.post(url, {"note": "Bypass"}).status_code, 403)
            delete = reverse("admin:uren_timeentry_delete", args=[entry.pk])
            self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)
        entry.refresh_from_db()
        self.assertEqual(entry.duration_minutes, 600)
        self.assertEqual(self.balance(), Decimal("50"))

    def test_legacy_reapproval_is_a_controlled_refusal_without_changing_hours(self):
        entry = self.entry()
        entry.status = "pending"
        entry.save(update_fields=("status",))
        CreditEntry.objects.create(user=self.person, credit_type=self.money, kind="frozen", amount=50, hours_cycle=1)
        self.person.current_hours_cycle = 2
        self.person.save(update_fields=("current_hours_cycle",))
        FinancialPeriod.objects.create(user=self.person, hours_cycle=1, policy=None,
            closed_at=timezone.now(), earned={str(self.money.pk): "50"})
        response = self.client.post(reverse("entry_approve", args=[entry.pk]))
        self.assertContains(response, "historische waardering", status_code=400)
        entry.refresh_from_db()
        self.assertEqual(entry.status, "pending")
        self.assertEqual(self.balance(), Decimal("50"))

    def test_stale_payout_approval_does_not_approve_replacement(self):
        account = self.person.payout_account
        fingerprint = account.fingerprint
        account.holder_name = "Andere Begunstigde"
        account.check_status = "mismatch"
        account.save()
        self.client.post(reverse("credit_balance_detail", args=[self.person.pk]),
                         {"actie": "uitbetaling_goedkeuren", "payout_fingerprint": fingerprint})
        account.refresh_from_db()
        self.assertEqual(account.check_status, "mismatch")

    def test_repeated_booking_is_exactly_once(self):
        # Geld wordt sinds 2.0 nooit uitgereikt en uitreiken blijft binnen het
        # saldo; de herhaalde boeking gaat daarom over munten met een saldo.
        tokens = CreditType.objects.get(key="munten")
        CreditEntry.objects.create(user=self.person, credit_type=tokens, kind=CreditEntry.Kind.ADJUSTMENT,
                                   amount=Decimal("20"), hours_cycle=self.person.current_hours_cycle, reason="Start")
        operation = str(uuid.uuid4())
        payload = {"actie": "uitreiken", "operation_id": operation, "uitreiken-credit_type": tokens.pk,
                   "uitreiken-amount": "20", "uitreiken-reason": "Opgehaald bij de balie"}
        for _ in range(2):
            self.assertEqual(self.client.post(reverse("credit_balance_detail", args=[self.person.pk]), payload).status_code, 302)
        self.assertEqual(CreditEntry.objects.filter(operation_id=operation).count(), 1)
        self.person.refresh_from_db()
        self.assertEqual(summarise(self.person).result_for("munten").balance, Decimal("0"))

    def test_both_sepa_versions_validate_and_remain_byte_stable(self):
        self.entry()
        batch = self.batch()
        for version in ("pain.001.001.03", "pain.001.001.09"):
            for bic in ("", "ABNANL2A"):
                batch.sepa_format = version
                batch.debtor_bic = bic
                payload = build_credit_transfer(batch, list(batch.lines.all()), created_at=batch.created_at)
                root = etree.fromstring(payload)
                ns = {"p": f"urn:iso:std:iso:20022:tech:xsd:{version}"}
                date_node = root.find(".//p:ReqdExctnDt", ns)
                self.assertEqual(len(date_node), int(version.endswith("09")))
                if version.endswith("09"):
                    date_node.clear()
                    date_node.text = "2026-09-01"
                    from django.conf import settings
                    self.assertFalse(_schema(str(settings.SEPA_SCHEMA_DIR), version).validate(root))
        url = reverse("credit_payout_file", args=[batch.pk])
        first = self.client.get(url)
        with patch("django.utils.timezone.now", return_value=timezone.now()+timedelta(minutes=2)):
            second = self.client.get(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.content, second.content)

    def test_the_bank_file_is_not_fetched_through_a_link_on_another_site(self):
        self.entry()
        batch = self.batch()
        url = reverse("credit_payout_file", args=[batch.pk])
        for origin in ("cross-site", "same-site"):
            response = self.client.get(url, headers={"Sec-Fetch-Site": origin})
            self.assertRedirects(
                response, reverse("credit_payout_detail", args=[batch.pk]), fetch_redirect_response=False
            )
        self.assertFalse(AuditEvent.objects.filter(action="credits.batch_downloaded").exists())
        # Vanaf de eigen pagina of het adres zelf intikken werkt gewoon.
        for origin in ("same-origin", "none"):
            self.assertEqual(self.client.get(url, headers={"Sec-Fetch-Site": origin}).status_code, 200)

    def test_delete_requires_bank_resolution_and_scrubs_remittance(self):
        self.entry()
        batch = self.batch()
        self.client.post(reverse("account_delete", args=[self.person.pk]))
        self.person.refresh_from_db()
        self.assertNotEqual(self.person.status, "deleted")
        self.assertEqual(self.client.get(reverse("credit_payout_file", args=[batch.pk])).status_code, 200)
        self.client.post(reverse("credit_payout_detail", args=[batch.pk]), {"actie": "bank_uitgevoerd"})
        self.client.post(reverse("account_delete", args=[self.person.pk]))
        self.person.refresh_from_db()
        self.assertEqual(self.person.status, "deleted")
        line = batch.lines.get()
        self.assertEqual(line.iban, "")
        self.assertEqual(line.remittance_info, "Geanonimiseerde uitbetaling")
        self.assertEqual(self.client.get(reverse("credit_payout_file", args=[batch.pk])).status_code, 410)

    def test_formula_name_is_text_in_all_export_sheets(self):
        self.person.full_name = "=1+1"
        self.person.save()
        self.entry()
        response = self.client.get(reverse("export_selection"), {"file_type": "xlsx", "hours_cycle": "all", "include_credits": "on"})
        workbook = load_workbook(io.BytesIO(response.content))
        for name in ("Detail", "Totalen", "Tegoeden"):
            self.assertNotEqual(workbook[name]["A2"].data_type, "f")
            self.assertEqual(workbook[name]["A2"].value, "'=1+1")


class AuthenticationRegressionTests(TestCase):
    def test_expired_approved_recovery_can_be_requested_again(self):
        person = user()
        PasskeyRecovery.objects.create(user=person, status="approved", expires_at=timezone.now()-timedelta(seconds=1))
        self.client.force_login(person)
        self.client.post(reverse("passkey_recovery_request"))
        self.assertEqual(PasskeyRecovery.objects.filter(user=person, status="pending").count(), 1)
        self.assertFalse(PasskeyRecovery.objects.filter(user=person, status="approved").exists())

    def test_preexisting_password_reset_cannot_reenable_badge_only(self):
        admin = user(username="admin", is_admin=True)
        key = passkey(admin)
        person = user()
        grant = PasswordResetGrant.objects.create(user=person, created_by=admin, token_hash=hash_token("old-grant"), expires_at=timezone.now()+timedelta(hours=1))
        self.client.force_login(admin)
        mark_recent(self.client, key)
        self.client.post(reverse("account_activate", args=[person.pk]), {"volunteer": "on", "status": "active", "badge_only": "on"})
        grant.refresh_from_db()
        self.assertIsNotNone(grant.used_at)
        response = Client().post(reverse("admin_password_reset_confirm", args=["old-grant"]),
            {"new_password1": "A-new-long-password-2026", "new_password2": "A-new-long-password-2026"})
        self.assertEqual(response.status_code, 403)
        person.refresh_from_db()
        # Even an independently introduced usable password cannot bypass the flag.
        person.set_password("A-new-long-password-2026")
        person.save()
        self.assertFalse(Client().login(username=person.username, password="A-new-long-password-2026"))


class NFCRegressionTests(TestCase):
    def setUp(self):
        self.admin = user(username="nfcadmin", is_admin=True)
        self.key = passkey(self.admin)
        self.person = user()
        self.place = location()
        self.kiosk = Kiosk.objects.create(name="Reader", location=self.place, reads_badges=True, credential_hash=hash_token("reader-test"))
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def test_nxp_vector_reaches_http_parser(self):
        tag = NFCTag.objects.create(name="NXP", location=self.place, uid="04DE5F1EACC040", encrypted_key=encrypt_tag_key(bytes(16), uid="04DE5F1EACC040"))
        # AN12196's decrypted *binary* counter is 3D0000. The matching plain
        # ASCII URL counter is 00003D (NT4H2421Gx §§9.3.1, 9.3.3).
        response = self.client.get(reverse("nfc_tap"), {"uid": tag.uid, "ctr": "00003D", "cmac": "94EED9EE65337086"})
        self.assertEqual(response.status_code, 302)
        tag.refresh_from_db()
        self.assertEqual(tag.last_counter, 61)

    def test_pending_choice_rechecks_badge_and_account(self):
        location("Other")
        uid = "04A1B2C3D4E580"
        badge = VolunteerBadge.objects.create(user=self.person, label="Card", uid=uid, encrypted_key=encrypt_tag_key(bytes(16), uid=uid))
        from uren.services import bind_badge_tap, clock_with_badge
        for number, kind in enumerate(("badge", "account", "role"), 1):
            badge.active = True
            badge.save()
            self.person.status = "active"
            self.person.is_volunteer = True
            self.person.save()
            proof = bind_badge_tap(self.kiosk, uid=uid, counter=number, mac=ntag_sdm_mac(bytes(16), uid, number).hex())
            if kind == "badge":
                badge.active = False
                badge.save()
            elif kind == "account":
                self.person.status = "blocked"
                self.person.save()
            else:
                self.person.is_volunteer = False
                self.person.save()
            with self.assertRaises(PermissionDenied):
                clock_with_badge(proof, location=self.place)
            self.assertFalse(TimeEntry.objects.exists())

    def test_expired_authorisation_resumes_same_physical_transition(self):
        tag = NFCTag.objects.create(name="Interrupted", location=self.place)
        uid = "04A1B2C3D4E580"
        def claim():
            link = self.client.post(reverse("tag_provision_link", args=[tag.pk])).json()
            token = provisioning_token(link["deep_link"])
            response = self.client.post(reverse("tag_provision_api"), json.dumps({"token": token, "uid": uid}), content_type="application/json")
            self.assertEqual(response.status_code, 200, response.content)
            return token, response.json()
        _first_token, first = claim()
        TagProvisioningToken.objects.update(expires_at=timezone.now()-timedelta(seconds=1))
        token, second = claim()
        self.assertEqual(first["key"], second["key"])
        self.assertEqual(first["current_key"], second["current_key"])
        self.assertEqual(first["key_version"], second["key_version"])
        self.assertEqual(TagKeyTransition.objects.count(), 1)
        import base64
        payload = {"token": token, "uid": uid, "counter": 1,
            "cmac": ntag_sdm_mac(base64.b64decode(second["key"]), uid, 1).hex()}
        for _ in range(2):
            result = self.client.post(reverse("tag_validate_api"), json.dumps(payload), content_type="application/json")
            self.assertEqual(result.status_code, 200, result.content)
        tag.refresh_from_db()
        self.assertEqual(tag.key_version, first["key_version"])

    def test_rekey_allows_reset_counter_without_reusing_old_proof_generation(self):
        uid = "04A1B2C3D4E580"
        tag = NFCTag.objects.create(name="Rekey", location=self.place, uid=uid, configured_at=timezone.now(),
            encrypted_key=encrypt_tag_key(bytes(16), uid=uid), last_counter=100)
        AttendanceProof.objects.create(tag=tag, source="nfc", counter=1, key_generation=1,
            location=self.place, clock_mode="toggle", session_key_hash="old", expires_at=timezone.now())
        link = self.client.post(reverse("tag_provision_link", args=[tag.pk])).json()
        token = provisioning_token(link["deep_link"])
        response = self.client.post(reverse("tag_provision_api"), json.dumps({"token": token, "uid": uid}), content_type="application/json")
        import base64
        key = base64.b64decode(response.json()["key"])
        response = self.client.post(reverse("tag_validate_api"), json.dumps({"token": token, "uid": uid, "counter": 1,
            "cmac": ntag_sdm_mac(key, uid, 1).hex()}), content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        tag.refresh_from_db()
        self.assertEqual(tag.key_generation, 2)
        self.assertEqual(tag.last_counter, 1)
        tap = self.client.get(reverse("nfc_tap"), {"uid": uid, "ctr": "000002", "cmac": ntag_sdm_mac(key, uid, 2).hex()})
        self.assertEqual(tap.status_code, 302)
        self.assertTrue(AttendanceProof.objects.filter(tag=tag, counter=2, key_generation=2).exists())


class InputAndTransportTests(SimpleTestCase):
    def test_iban_normalises_fullwidth_and_rejects_other_unicode(self):
        self.assertEqual(validate("NL９１ABNA０４１７１６４３００"), "NL91ABNA0417164300")
        for value in ("NL٩١ABNA0417164300", "NL91ΑBNA0417164300", "NL91!ABNA0417164300"):
            with self.assertRaises(IBANError):
                validate(value)

    def test_counter_boundaries_and_malformed_input(self):
        self.assertEqual(parse_sdm_counter("0000FF"), 255)
        self.assertEqual(parse_sdm_counter("000100"), 256)
        for value in ("1", "00000000", "-00001", None, 1):
            with self.assertRaises(ValueError):
                parse_sdm_counter(value)

    def test_push_allowlist_rejects_arbitrary_hosts_and_url_tricks(self):
        for url in ("https://127.0.0.1/x", "https://fcm.googleapis.com.evil/fcm/send/a", "https://fcm.googleapis.com:8443/fcm/send/a",
                    "https://evil@fcm.googleapis.com/fcm/send/a", "http://fcm.googleapis.com/fcm/send/a", "https://fcm.googleapis.com/fcm/send/a#x"):
            with self.assertRaises(ValueError):
                validate_endpoint(url)

    def test_dns_rebinding_is_rejected_before_connection(self):
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with patch("socket.getaddrinfo", return_value=records), self.assertRaises(ValueError):
            resolve_public("fcm.googleapis.com", .2)

    def test_push_does_not_follow_redirect_or_resolve_twice(self):
        fake = Mock()
        fake.getresponse.return_value.status = 302
        with patch("uren.push_transport.resolve_public", return_value="8.8.8.8") as dns, patch("uren.push_transport.PinnedHTTPSConnection", return_value=fake) as connection:
            self.assertEqual(deliver("https://fcm.googleapis.com/fcm/send/a", {}), 302)
            dns.assert_called_once()
            connection.assert_called_once_with("fcm.googleapis.com", "8.8.8.8", ANY)
            self.assertTrue(0 < connection.call_args.args[2] <= 2)
            fake.request.assert_called_once()
            fake.close.assert_called_once()

    def test_drip_fed_headers_cannot_extend_the_total_deadline(self):
        from uren.push_transport import _DeadlineReader
        sock = Mock()
        sock.recv_into.return_value = 1
        reader = _DeadlineReader(sock, deadline=101)
        with patch("uren.push_transport.time.monotonic", side_effect=[100.2, 101.1]):
            self.assertEqual(reader.readinto(bytearray(1)), 1)
            with self.assertRaises(TimeoutError):
                reader.readinto(bytearray(1))
        self.assertEqual(sock.recv_into.call_count, 1)

    def test_deadline_transport_reads_http_headers_without_following_location(self):
        from uren.push_transport import PinnedHTTPSConnection, _DeadlineSocket
        wire = bytearray(b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        sock = Mock()

        def readinto(buffer):
            count = min(len(buffer), len(wire))
            buffer[:count] = wire[:count]
            del wire[:count]
            return count

        def connect(connection):
            connection.sock = _DeadlineSocket(sock, connection.deadline)

        sock.recv_into.side_effect = readinto
        with patch("uren.push_transport.resolve_public", return_value="8.8.8.8"), patch.object(PinnedHTTPSConnection, "connect", connect):
            self.assertEqual(deliver("https://fcm.googleapis.com/fcm/send/a", {}), 302)
        self.assertTrue(sock.close.called)
        self.assertEqual(sock.sendall.call_count, 1)


class PushOutboxTests(TestCase):
    def setUp(self):
        self.person = user()
        self.subscription = PushSubscription.objects.create(user=self.person, endpoint="https://fcm.googleapis.com/fcm/send/a")

    def test_delivery_is_background_retryable_and_coalesced(self):
        with patch("uren.push.send_wakeup") as send:
            wake(self.person)
            wake(self.person)
            send.assert_not_called()
        self.assertEqual(PushDelivery.objects.count(), 1)
        now = timezone.now()
        with patch("uren.push.send_wakeup", return_value=(False, False)) as send:
            deliver_pending(now=now)
            self.assertEqual(send.call_count, 1)
        job = PushDelivery.objects.get()
        self.assertGreater(job.next_attempt_at, now)
        with patch("uren.push.send_wakeup", return_value=(True, False)):
            deliver_pending(now=job.next_attempt_at)
        self.assertFalse(PushDelivery.objects.exists())

    def test_new_generation_during_delivery_is_not_lost(self):
        wake(self.person)
        def send(_subscription):
            wake(self.person)
            return True, False
        with patch("uren.push.send_wakeup", side_effect=send):
            deliver_pending(limit=1)
        self.assertEqual(PushDelivery.objects.get().generation, 2)

    def test_subscription_limit_is_enforced(self):
        self.client.force_login(self.person)
        for number in range(5):
            response = self.client.post(reverse("push_subscribe"), json.dumps({"endpoint": f"https://fcm.googleapis.com/fcm/send/new{number}"}), content_type="application/json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(PushSubscription.objects.filter(user=self.person).count(), 5)


class BackupFailureTests(SimpleTestCase):
    def test_failed_dump_never_publishes_or_rotates_backups(self):
        root = Path(__file__).resolve().parents[2]
        for script, executable in (("backup.sh", "docker"), ("container_backup.sh", "pg_dump")):
            for partial in ("", "CREATE TABLE partial_dump (n integer);"):
                with self.subTest(script=script, partial=bool(partial)), tempfile.TemporaryDirectory() as directory:
                    work = Path(directory)
                    target = work / "backups"
                    target.mkdir()
                    previous = target / "feestbouwers-20200101T000000Z.sql.gz.enc"
                    previous.write_bytes(b"previous-good-backup")
                    key = work / "test-key"
                    key.write_text("42" * 32)
                    fake = work / executable
                    fake.write_text(f"#!/bin/bash\nprintf '%s' '{partial}'\nexit 17\n")
                    fake.chmod(0o700)
                    env = {**os.environ, "PATH": f"{work}:{os.environ['PATH']}", "BACKUP_DATA_PATH": str(target),
                           "BACKUP_ENCRYPTION_KEY_FILE": str(key), "POSTGRES_PASSWORD_FILE": str(key),
                           "BACKUP_RETENTION_COUNT": "1", "BACKUP_REMOTE_ENABLED": "0"}
                    result = subprocess.run(["/bin/bash", str(root / "scripts" / script), str(target)], env=env,
                                            cwd=root, capture_output=True, timeout=20)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(list(target.iterdir()), [previous])
