from datetime import datetime, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import (
    CreditCondition,
    CreditEntry,
    CreditRule,
    CreditsPage,
    CreditType,
    PayoutAccount,
    SpecialDay,
    TimeEntry,
)

from .factories import user


def moment(day, hour, minute=0):
    return timezone.make_aware(datetime(2026, 8, day, hour, minute))


class CreditsPageTests(TestCase):
    def setUp(self):
        self.volunteer = user(full_name="Vera Vrijwilliger")
        self.client.force_login(self.volunteer)
        self.page = CreditsPage.objects.create(pk=1, enabled=True)
        self.money = CreditType.objects.get(key="uitbetaling")
        self.tokens = CreditType.objects.get(key="munten")
        self.day = SpecialDay.objects.create(
            key="opbouwdag",
            name="Opbouwdag",
            starts_at=moment(20, 6),
            ends_at=moment(20, 20),
        )
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=moment(20, 8),
            ended_at=moment(20, 16),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=moment(22, 8),
            ended_at=moment(22, 22),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        CreditRule.objects.create(
            credit_type=self.tokens,
            name="Munten per uur",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("2"),
        )
        milestone = CreditRule.objects.create(
            credit_type=self.money,
            name="Mijlpaal",
            payout_kind=CreditRule.Payout.FIXED,
            amount=Decimal("50"),
        )
        CreditCondition.objects.create(
            rule=milestone,
            kind=CreditCondition.Kind.MIN_HOURS_TOTAL,
            threshold_hours=Decimal(30),
        )

    def render(self, content):
        self.page.content = content
        self.page.save(update_fields=("content",))
        return self.client.get(reverse("credits"))

    def test_personal_placeholders(self):
        response = self.render("<p>Hallo %VOORNAAM, oftewel %NAAM.</p>")
        self.assertContains(response, "Hallo Vera, oftewel Vera Vrijwilliger.")

    def test_a_name_with_markup_is_escaped(self):
        self.volunteer.full_name = "<script>alert(1)</script>"
        self.volunteer.save(update_fields=("full_name",))
        response = self.render("<p>%NAAM</p>")
        self.assertNotContains(response, "<script>alert(1)</script>", html=False)
        self.assertContains(response, "&lt;script&gt;", html=False)

    def test_hour_placeholders(self):
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=moment(23, 8),
            ended_at=moment(23, 12),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )
        self.assertIsNotNone(entry.pk)
        response = self.render(
            "<p>%AANTAL_UREN_GOEDGEKEURD goedgekeurd, "
            "%UREN_IN_BEOORDELING in beoordeling, "
            "%UREN_TOTAAL_GEREGISTREERD samen, "
            "%UREN_OP_OPBOUWDAG op de opbouwdag.</p>"
        )
        self.assertContains(response, "22 goedgekeurd")
        self.assertContains(response, "4 in beoordeling")
        self.assertContains(response, "26 samen")
        self.assertContains(response, "8 op de opbouwdag")

    def test_credit_placeholders(self):
        response = self.render(
            "<p>%TEGOED_MUNTEN munten, %TEGOED_MUNTEN_VOLUIT voluit, "
            "%VERDIEND_MUNTEN verdiend, %UITGEKEERD_MUNTEN uitgekeerd.</p>"
        )
        self.assertContains(response, "44 munten")
        self.assertContains(response, "44 munten voluit")
        self.assertContains(response, "44 verdiend")
        self.assertContains(response, "0 uitgekeerd")

    def test_milestone_placeholders(self):
        response = self.render(
            "<p>Mijlpaal %MIJLPAAL_UITBETALING_GEHAALD, "
            "nog %RESTUREN_VOOR_UITBETALING uur te gaan.</p>"
        )
        self.assertContains(response, "Mijlpaal niet")
        self.assertContains(response, "nog 8 uur te gaan")

    def test_a_conditional_block_picks_a_branch(self):
        response = self.render(
            "<p>%ALS_UITBETALING_GEHAALD{Gefeliciteerd!}"
            "%ANDERS{Nog even doorwerken.}%EINDE</p>"
        )
        self.assertContains(response, "Nog even doorwerken.")
        self.assertNotContains(response, "Gefeliciteerd!")

    def test_rounding_can_be_set_per_placeholder(self):
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=moment(24, 8),
            ended_at=moment(24, 8, 30),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        response = self.render(
            "<p>%AANTAL_UREN_GOEDGEKEURD|omlaag omlaag, "
            "%AANTAL_UREN_GOEDGEKEURD|omhoog omhoog, "
            "%AANTAL_UREN_GOEDGEKEURD|2dec exact.</p>"
        )
        self.assertContains(response, "22 omlaag")
        self.assertContains(response, "23 omhoog")
        self.assertContains(response, "22,50 exact")

    def test_the_payout_status_placeholder_covers_both_cases(self):
        response = self.render("<p>Status: %IBAN_STATUS.</p>")
        self.assertContains(response, "Status: nog niet ingevuld.")

        PayoutAccount.objects.create(
            user=self.volunteer,
            holder_name="Vera Vrijwilliger",
            iban="NL91ABNA0417164300",
            check_status=PayoutAccount.Check.VERIFIED,
        )
        response = self.render("<p>Status: %IBAN_STATUS.</p>")
        self.assertContains(response, "Status: akkoord door beheer.")

    def test_an_unknown_placeholder_is_only_visible_to_admins(self):
        # Een beheerder ziet de tikfout; een vrijwilliger hoeft "%ONBEKEND"
        # niet te lezen (productie-audit, november 2026).
        response = self.render("<p>%TEGOED_BESTAATNIET en %UREN_OP_NERGENS</p>")
        self.assertNotContains(response, "%TEGOED_BESTAATNIET")
        self.assertNotContains(response, "%UREN_OP_NERGENS")
        self.volunteer.is_admin = True
        self.volunteer.save(update_fields=("is_admin",))
        response = self.client.get(reverse("credits"))
        self.assertContains(response, "%TEGOED_BESTAATNIET")
        self.assertContains(response, "%UREN_OP_NERGENS")

    def test_a_placeholder_that_was_partly_formatted_still_resolves(self):
        response = self.render(
            "<p>%TEGOED_<strong>MUNTEN</strong> munten</p>"
        )
        self.assertContains(response, "44 munten")

    def test_the_table_shows_the_configured_columns(self):
        # Sinds 2.0 is de tabel een kaart per tegoedsoort; de onderdelen
        # blijven per stuk aan en uit te zetten.
        response = self.render("<p>Tekst</p>")
        self.assertContains(response, " verdiend")
        self.assertContains(response, " uitgekeerd</span>", html=False)
        self.assertContains(response, '<span class="big-number">', html=False)
        self.assertContains(response, "44 munten")
        self.assertContains(response, "Hoe is dit berekend?")

        self.page.show_paid = False
        self.page.show_explanation = False
        self.page.save(update_fields=("show_paid", "show_explanation"))
        response = self.render("<p>Tekst</p>")
        self.assertContains(response, " verdiend</span>", html=False)
        self.assertNotContains(response, "uitgekeerd")
        self.assertNotContains(response, "Hoe is dit berekend?")

        self.page.show_balance = False
        self.page.save(update_fields=("show_balance",))
        response = self.render("<p>Tekst</p>")
        self.assertNotContains(response, '<span class="big-number">', html=False)

    def test_the_table_can_be_switched_off(self):
        self.page.show_table = False
        self.page.save(update_fields=("show_table",))
        response = self.render("<p>Alleen tekst</p>")
        self.assertNotContains(response, "credit-cards")
        self.assertNotContains(response, "credit-card")
        self.assertContains(response, "Alleen tekst")

    def test_the_table_marker_decides_where_the_table_lands(self):
        response = self.render("<p>Boven</p>%TEGOEDENTABEL<p>Onder</p>")
        body = response.content.decode()
        self.assertLess(body.index("Boven"), body.index("credit-cards"))
        self.assertLess(body.index("credit-cards"), body.index("Onder"))

    def test_a_type_without_rules_stays_out_of_the_table(self):
        # De startset bevat vier tickets waar nog geen regel voor is; die
        # kunnen niet verdiend worden en horen dus niet als rij nullen op de
        # pagina te staan.
        response = self.render("<p>Tekst</p>")
        self.assertNotContains(response, "Weekendticket")

    def test_such_a_type_reappears_once_it_has_a_balance(self):
        ticket = CreditType.objects.get(key="weekendticket")
        CreditEntry.objects.create(
            user=self.volunteer,
            credit_type=ticket,
            kind=CreditEntry.Kind.ADJUSTMENT,
            amount=Decimal("1"),
            hours_cycle=self.volunteer.current_hours_cycle,
            reason="Handmatig toegekend",
        )
        response = self.render("<p>Tekst</p>")
        self.assertContains(response, "Weekendticket")

    def test_a_hidden_credit_type_stays_out_of_the_table(self):
        self.tokens.visible_on_page = False
        self.tokens.save(update_fields=("visible_on_page",))
        response = self.render("<p>Tekst</p>")
        self.assertNotContains(response, "44 munten")


class CreditTypeKeyTests(TestCase):
    def test_a_key_may_not_end_in_voluit(self):
        soort = CreditType(
            key="bon_voluit",
            name="Bon",
            unit=CreditType.Unit.CUSTOM,
            unit_singular="bon",
            unit_plural="bonnen",
        )
        with self.assertRaises(ValidationError) as raised:
            soort.full_clean()
        self.assertIn("key", raised.exception.message_dict)


class CreditsEditorTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.client.force_login(self.admin)
        SpecialDay.objects.create(
            key="opbouwdag",
            name="Opbouwdag",
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(hours=8),
        )

    def test_the_insert_menu_lists_the_configured_keys(self):
        response = self.client.get(reverse("credits_edit"))
        self.assertContains(response, "%TEGOED_MUNTEN_VOLUIT")
        self.assertContains(response, "%UREN_OP_OPBOUWDAG")
        self.assertContains(response, "%TEGOEDENTABEL")
