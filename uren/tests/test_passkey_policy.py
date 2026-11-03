import json
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.forms import PasskeyUserPolicyForm
from uren.models import AuditEvent, PlatformSettings, TimeEntry, User
from uren.security import passkey_required, require_recent_passkey
from .factories import mark_recent, passkey, user


class PasskeyPolicyDecisionTests(TestCase):
    def setUp(self):
        self.platform = PlatformSettings.objects.create(pk=1)
        self.volunteer = user(username="beleid-vrijwilliger")

    def test_default_policy_requires_passkeys(self):
        self.assertTrue(
            passkey_required(self.volunteer, purpose="manual_clock:in")
        )

    def test_flexible_exception_only_applies_to_own_hours(self):
        self.platform.passkey_policy = PlatformSettings.PasskeyPolicy.FLEXIBLE
        self.platform.save(update_fields=("passkey_policy",))
        self.volunteer.passkey_requirement = User.PasskeyRequirement.EXEMPT
        self.volunteer.passkey_exemption_reason = "Vertrouwde kleine werkgroep"
        self.volunteer.save(
            update_fields=("passkey_requirement", "passkey_exemption_reason")
        )

        self.assertFalse(
            passkey_required(self.volunteer, purpose="clock:proof-id")
        )
        self.assertFalse(
            passkey_required(self.volunteer, purpose="manual:new")
        )
        self.assertTrue(
            passkey_required(self.volunteer, purpose="account_email")
        )
        self.assertTrue(
            passkey_required(self.volunteer, purpose="privileged")
        )

    def test_elevated_or_expired_exception_is_ignored(self):
        self.platform.passkey_policy = PlatformSettings.PasskeyPolicy.FLEXIBLE
        self.platform.save(update_fields=("passkey_policy",))
        self.volunteer.passkey_requirement = User.PasskeyRequirement.EXEMPT
        self.volunteer.passkey_exempt_until = timezone.now() - timedelta(minutes=1)
        self.volunteer.save(
            update_fields=("passkey_requirement", "passkey_exempt_until")
        )
        self.assertTrue(
            passkey_required(self.volunteer, purpose="manual_clock:in")
        )

        self.volunteer.passkey_exempt_until = None
        self.volunteer.is_controller = True
        self.volunteer.save(
            update_fields=("passkey_exempt_until", "is_controller")
        )
        self.assertTrue(
            passkey_required(self.volunteer, purpose="manual_clock:in")
        )

    def test_emergency_mode_skips_normal_actions_but_not_security_controls(self):
        self.platform.passkey_policy = PlatformSettings.PasskeyPolicy.DISABLED
        self.platform.save(update_fields=("passkey_policy",))

        self.assertFalse(
            passkey_required(self.volunteer, purpose="privileged")
        )
        self.assertTrue(
            passkey_required(self.volunteer, purpose="security_policy")
        )
        self.assertTrue(
            passkey_required(self.volunteer, purpose="passkey_management")
        )
        request = type(
            "Request",
            (),
            {"user": self.volunteer, "session": {}},
        )()
        self.assertIsNone(
            require_recent_passkey(request, purpose="privileged")
        )
        with self.assertRaises(PermissionDenied):
            require_recent_passkey(
                request,
                purpose="security_policy",
                always=True,
            )


class PasskeyPolicyManagementTests(TestCase):
    def setUp(self):
        self.platform = PlatformSettings.objects.create(pk=1)
        self.admin = user(
            username="beleid-admin",
            full_name="Beleid Admin",
            is_admin=True,
        )
        self.admin_key = passkey(self.admin)
        self.volunteer = user(
            username="beleid-lid",
            full_name="Beleid Lid",
        )
        self.client.force_login(self.admin)

    def test_admin_page_explains_policy_and_lists_accounts(self):
        response = self.client.get(reverse("passkey_policy_settings"))

        self.assertEqual(response.status_code, 200)
        # Sinds 2.0 heet de pagina "Beveiliging"; per persoon afwijken kan
        # alleen in de stand "Uitzonderingen", dus alleen dan staat de lijst er.
        self.assertContains(response, "<title>Beveiliging", html=False)
        self.assertContains(response, 'name="passkey_policy"', html=False)
        self.assertContains(response, 'data-passkey-purpose="security_policy"', html=False)
        self.assertContains(response, "Noodstand")
        self.assertNotContains(response, "Beleid Lid")

        PlatformSettings.objects.filter(pk=1).update(
            passkey_policy=PlatformSettings.PasskeyPolicy.FLEXIBLE
        )
        response = self.client.get(reverse("passkey_policy_settings"))
        self.assertContains(response, "Beleid Lid")
        self.assertContains(
            response,
            f'action="{reverse("passkey_user_policy_update", args=[self.volunteer.pk])}"',
            html=False,
        )

    def test_global_policy_change_requires_matching_passkey_and_is_audited(self):
        denied = self.client.post(
            reverse("passkey_policy_settings"),
            {
                "passkey_policy": PlatformSettings.PasskeyPolicy.FLEXIBLE,
                "passkey_policy_reason": "Kleine vertrouwde vrijwilligersgroep",
            },
        )
        self.assertEqual(denied.status_code, 403)

        mark_recent(
            self.client,
            self.admin_key,
            purpose="security_policy",
        )
        response = self.client.post(
            reverse("passkey_policy_settings"),
            {
                "passkey_policy": PlatformSettings.PasskeyPolicy.FLEXIBLE,
                "passkey_policy_reason": "Kleine vertrouwde vrijwilligersgroep",
            },
        )

        self.assertRedirects(response, reverse("passkey_policy_settings"))
        self.platform.refresh_from_db()
        self.assertEqual(
            self.platform.passkey_policy,
            PlatformSettings.PasskeyPolicy.FLEXIBLE,
        )
        self.assertEqual(self.platform.passkey_policy_updated_by, self.admin)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="security.passkey_policy_updated",
                target_id=str(self.platform.pk),
            ).exists()
        )

    def test_emergency_mode_needs_reason_and_explicit_confirmation(self):
        mark_recent(
            self.client,
            self.admin_key,
            purpose="security_policy",
        )
        response = self.client.post(
            reverse("passkey_policy_settings"),
            {
                "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
                "passkey_policy_reason": "Passkeyprovider heeft een brede storing",
                "emergency_confirmation": "uit",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Typ exact PASSKEYS UIT")
        self.platform.refresh_from_db()
        self.assertEqual(
            self.platform.passkey_policy,
            PlatformSettings.PasskeyPolicy.REQUIRED,
        )

        response = self.client.post(
            reverse("passkey_policy_settings"),
            {
                "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
                "passkey_policy_reason": "Passkeyprovider heeft een brede storing",
                "emergency_confirmation": "PASSKEYS UIT",
            },
        )
        self.assertRedirects(response, reverse("passkey_policy_settings"))
        self.platform.refresh_from_db()
        self.assertEqual(
            self.platform.passkey_policy,
            PlatformSettings.PasskeyPolicy.DISABLED,
        )

    def test_personal_exception_is_saved_with_reason_expiry_and_audit(self):
        self.platform.passkey_policy = PlatformSettings.PasskeyPolicy.FLEXIBLE
        self.platform.save(update_fields=("passkey_policy",))
        mark_recent(
            self.client,
            self.admin_key,
            purpose="security_policy",
        )
        until = timezone.localtime(timezone.now() + timedelta(days=7)).strftime(
            "%Y-%m-%dT%H:%M"
        )
        prefix = f"account-{self.volunteer.pk}"
        response = self.client.post(
            reverse(
                "passkey_user_policy_update",
                args=[self.volunteer.pk],
            ),
            {
                f"{prefix}-passkey_requirement": User.PasskeyRequirement.EXEMPT,
                f"{prefix}-passkey_exemption_reason": "Vertrouwde tijdelijke ploeg",
                f"{prefix}-passkey_exempt_until": until,
            },
        )

        self.assertEqual(response.status_code, 302)
        self.volunteer.refresh_from_db()
        self.assertEqual(
            self.volunteer.passkey_requirement,
            User.PasskeyRequirement.EXEMPT,
        )
        self.assertEqual(
            self.volunteer.passkey_policy_updated_by,
            self.admin,
        )
        self.assertIsNotNone(self.volunteer.passkey_exempt_until)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="security.passkey_exception_updated",
                target_id=str(self.volunteer.pk),
            ).exists()
        )

    def test_controller_cannot_receive_exception(self):
        self.volunteer.is_controller = True
        self.volunteer.save(update_fields=("is_controller",))
        form = PasskeyUserPolicyForm(
            {
                "passkey_requirement": User.PasskeyRequirement.EXEMPT,
                "passkey_exemption_reason": "Dit hoort niet toegestaan te zijn",
            },
            instance=self.volunteer,
        )
        self.assertFalse(form.is_valid())

    def test_account_deletion_clears_exception_metadata(self):
        self.volunteer.passkey_requirement = User.PasskeyRequirement.EXEMPT
        self.volunteer.passkey_exemption_reason = "Persoonlijke uitzonderingsreden"
        self.volunteer.passkey_exempt_until = timezone.now() + timedelta(days=7)
        self.volunteer.passkey_policy_updated_by = self.admin
        self.volunteer.passkey_policy_updated_at = timezone.now()
        self.volunteer.save()
        mark_recent(self.client, self.admin_key)

        response = self.client.post(
            reverse("account_delete", args=[self.volunteer.pk])
        )

        self.assertRedirects(response, reverse("admin_accounts"))
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.status, User.Status.DELETED)
        self.assertEqual(
            self.volunteer.passkey_requirement,
            User.PasskeyRequirement.INHERIT,
        )
        self.assertEqual(self.volunteer.passkey_exemption_reason, "")
        self.assertIsNone(self.volunteer.passkey_exempt_until)
        self.assertIsNone(self.volunteer.passkey_policy_updated_by)
        self.assertIsNone(self.volunteer.passkey_policy_updated_at)


class PasskeyPolicyWorkflowTests(TestCase):
    def setUp(self):
        self.platform = PlatformSettings.objects.create(
            pk=1,
            passkey_policy=PlatformSettings.PasskeyPolicy.FLEXIBLE,
        )
        self.volunteer = user(username="zonder-passkey")
        self.volunteer.passkey_requirement = User.PasskeyRequirement.EXEMPT
        self.volunteer.passkey_exemption_reason = "Vertrouwde vaste vrijwilliger"
        self.volunteer.save(
            update_fields=("passkey_requirement", "passkey_exemption_reason")
        )
        self.client.force_login(self.volunteer)

    def test_authentication_options_signal_when_ceremony_can_be_skipped(self):
        response = self.client.post(
            reverse("passkey_authentication_options"),
            data=json.dumps({"purpose": "manual_clock:in"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"ok": True, "passkey_required": False},
        )

    def test_manual_clock_without_passkey_gets_lower_assurance(self):
        response = self.client.post(
            reverse("manual_clock_action"),
            {
                "action": "in",
                "idempotency_key": "policy-clock-in",
            },
        )

        self.assertRedirects(response, reverse("dashboard"))
        entry = TimeEntry.objects.get(volunteer=self.volunteer)
        self.assertEqual(entry.assurance, TimeEntry.Assurance.SESSION)
        self.assertIsNone(entry.submitted_by_passkey)
        event = AuditEvent.objects.get(action="clock.manual_in")
        self.assertIsNone(event.details["passkey"])
        self.assertEqual(
            event.details["assurance"],
            TimeEntry.Assurance.SESSION,
        )

    def test_exception_does_not_bypass_privileged_change(self):
        response = self.client.post(
            reverse("platform_settings_edit"),
            {"name": "Niet toegestaan", "slogan": "Geen beheerder"},
        )
        self.assertEqual(response.status_code, 403)
