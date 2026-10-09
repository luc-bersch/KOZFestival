"""Een wijziging in het auditlog noemt de waarde van vóór de wijziging.

``ModelForm.is_valid()`` schrijft de ingevulde waarden al op het object. Wie
daarna pas ``old`` opbouwt, legt twee keer de nieuwe waarde vast. Zo stond in
het auditlog bij een verschoven speciale dag, een ander uurtarief of een
ingetrokken passkeyuitzondering dat er niets veranderd was.
"""

from datetime import datetime, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.forms import (
    CreditRuleForm,
    CreditTypeForm,
    KioskForm,
    NFCTagForm,
    ShiftForm,
    SpecialDayForm,
)
from uren.models import (
    AuditEvent,
    CreditRule,
    CreditType,
    Kiosk,
    NFCTag,
    PlatformSettings,
    Shift,
    SpecialDay,
    User,
)

from .factories import location, mark_recent, passkey, user


def as_post(form, **changes):
    """Wat de browser van dit ongewijzigde formulier terugstuurt, plus ``changes``."""
    data = {}
    for name in form.fields:
        value = form[name].value()
        if isinstance(value, datetime):
            if timezone.is_aware(value):
                value = timezone.localtime(value)
            value = value.strftime("%Y-%m-%dT%H:%M")
        if value is True:
            value = "on"
        if value is None or value is False:
            continue
        data[form.add_prefix(name)] = value
    for name, value in changes.items():
        if value is None:
            data.pop(form.add_prefix(name), None)
        else:
            data[form.add_prefix(name)] = value
    return data


class AuditOldValueTests(TestCase):
    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_volunteer=False, is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        self.place = location()

    def save(self, name, pk, data):
        mark_recent(self.client, self.key)
        response = self.client.post(reverse(name, args=[pk]), data)
        form = response.context.get("form") if response.context else None
        self.assertEqual(response.status_code, 302, form.errors if form is not None else response.content[:300])

    def event(self, action):
        return AuditEvent.objects.get(action=action).details

    def test_credit_type(self):
        money = CreditType.objects.get(key="uitbetaling")
        self.save("credit_type_edit", money.pk, as_post(CreditTypeForm(instance=money), name="Vergoeding"))
        details = self.event("credits.type_updated")
        self.assertEqual(details["old"]["name"], "Uitbetaling")
        self.assertEqual(details["new"]["name"], "Vergoeding")

    def test_special_day(self):
        start = timezone.make_aware(datetime(2026, 8, 20, 6))
        day = SpecialDay.objects.create(key="opbouw", name="Opbouw", starts_at=start, ends_at=start + timedelta(hours=6))
        self.save("special_day_edit", day.pk, as_post(SpecialDayForm(instance=day), ends_at="2026-08-20T14:00"))
        details = self.event("credits.specialday_updated")
        self.assertEqual(datetime.fromisoformat(details["old"]["ends_at"]), start + timedelta(hours=6))
        self.assertNotEqual(details["old"]["ends_at"], details["new"]["ends_at"])

    def test_credit_rule(self):
        rule = CreditRule.objects.create(credit_type=CreditType.objects.get(key="uitbetaling"),
                                         name="Uurloon", amount=Decimal("5"))
        data = as_post(CreditRuleForm(instance=rule), amount="7.50")
        data["actie"] = "regel"
        self.save("credit_rule_edit", rule.pk, data)
        details = self.event("credits.rule_updated")
        self.assertEqual(Decimal(details["old"]["amount"]), Decimal("5"))
        self.assertEqual(Decimal(details["new"]["amount"]), Decimal("7.50"))

    def test_passkey_exception(self):
        platform = PlatformSettings.current()
        platform.passkey_policy = PlatformSettings.PasskeyPolicy.FLEXIBLE
        platform.save()
        person = user(username="vera")
        User.objects.filter(pk=person.pk).update(passkey_requirement=User.PasskeyRequirement.EXEMPT,
                                                 passkey_exemption_reason="Geen geschikte telefoon")
        mark_recent(self.client, self.key, purpose="security_policy")
        prefix = f"account-{person.pk}"
        response = self.client.post(reverse("passkey_user_policy_update", args=[person.pk]),
                                    {f"{prefix}-passkey_requirement": "required"})
        self.assertEqual(response.status_code, 302)
        details = self.event("security.passkey_exception_updated")
        self.assertEqual(details["old"]["requirement"], "exempt")
        self.assertEqual(details["old"]["reason"], "Geen geschikte telefoon")
        self.assertEqual(details["new"]["requirement"], "required")

    def test_shift(self):
        volunteer = user(username="vera")
        start = timezone.now() + timedelta(days=2)
        shift = Shift.objects.create(volunteer=volunteer, location=self.place, starts_at=start,
                                     ends_at=start + timedelta(hours=4), created_by=self.admin)
        bar = location("Bar")
        self.save("shift_edit", shift.pk, as_post(ShiftForm(instance=shift), location=bar.pk))
        details = self.event("shift.updated")
        self.assertEqual(details["old"]["location"], self.place.name)
        self.assertEqual(details["new"]["location"], "Bar")

    def test_kiosk(self):
        kiosk = Kiosk.objects.create(name="Tablet", location=self.place)
        self.save("kiosk_edit", kiosk.pk, as_post(KioskForm(instance=kiosk), name="Tablet bar", clock_mode="clock_in"))
        details = self.event("kiosk.updated")
        self.assertEqual(details["old"]["name"], "Tablet")
        self.assertEqual(details["old"]["clock_mode"], "toggle")
        self.assertEqual(details["new"]["clock_mode"], "clock_in")

    def test_nfc_sticker(self):
        tag = NFCTag.objects.create(name="Poort", location=self.place)
        self.save("tag_edit", tag.pk, as_post(NFCTagForm(instance=tag), name="Poort zuid"))
        details = self.event("nfc.tag_updated")
        self.assertEqual(details["old"]["name"], "Poort")
        self.assertEqual(details["new"]["name"], "Poort zuid")

    def test_platform_passkey_policy(self):
        platform = PlatformSettings.current()
        self.assertEqual(platform.passkey_policy, PlatformSettings.PasskeyPolicy.REQUIRED)
        mark_recent(self.client, self.key, purpose="security_policy")
        response = self.client.post(reverse("passkey_policy_settings"), {
            "passkey_policy": "flexible", "passkey_policy_reason": "Vrijwilligers zonder geschikte telefoon",
        })
        self.assertEqual(response.status_code, 302)
        details = self.event("security.passkey_policy_updated")
        self.assertEqual(details["old_policy"], "required")
        self.assertEqual(details["new_policy"], "flexible")
