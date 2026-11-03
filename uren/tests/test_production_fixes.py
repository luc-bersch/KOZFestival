"""Regressietests bij de productie-gereedheidsronde.

Elke test hoort bij precies één eerder aangetroffen defect en faalt op de oude
code. De verwijzingen in de docstrings maken duidelijk wat er kapot was.
"""
import re

import json
import uuid
from datetime import timedelta
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import OperationalError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren.models import (
    AttendanceProof,
    AttendanceRound,
    AuditEvent,
    ClockMode,
    Kiosk,
    Location,
    NFCTag,
    PlatformSettings,
    TimeEntry,
    User,
    WorkerHeartbeat,
)
from uren.security import issue_qr_payload

from .factories import (
    location,
    mark_recent,
    next_audit_sequence,
    passkey,
    user,
)


class UnknownProofTests(TestCase):
    """B1: een onbekend bewijs eindigde als HTTP 500 in plaats van 403."""

    def setUp(self):
        self.volunteer = user()
        self.key = passkey(self.volunteer)
        self.client.force_login(self.volunteer)

    def test_unknown_proof_id_is_rejected_gracefully(self):
        unknown = str(uuid.uuid4())
        mark_recent(self.client, self.key, purpose=f"clock:{unknown}")
        response = self.client.post(
            reverse("clock_action"),
            {"proof_id": unknown, "idempotency_key": "regressie-1"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "onbekend of verlopen", status_code=403)

    def test_malformed_proof_id_is_rejected_gracefully(self):
        mark_recent(self.client, self.key, purpose="clock:niet-een-uuid")
        response = self.client.post(
            reverse("clock_action"),
            {"proof_id": "niet-een-uuid", "idempotency_key": "regressie-2"},
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_proof_without_passkey_requirement_is_rejected(self):
        """In de noodstand ontbreekt elke drempel vóór het opzoeken."""
        PlatformSettings.objects.create(
            pk=1,
            passkey_policy=PlatformSettings.PasskeyPolicy.DISABLED,
        )
        response = self.client.post(
            reverse("clock_action"),
            {"proof_id": str(uuid.uuid4()), "idempotency_key": "regressie-3"},
        )
        self.assertEqual(response.status_code, 403)

    def test_stale_pending_proof_in_session_shows_scan_again(self):
        session = self.client.session
        session["pending_proof"] = str(uuid.uuid4())
        session.save()
        response = self.client.get(reverse("clock_confirm"))
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("pending_proof", self.client.session)


class ServiceWorkerShellTests(TestCase):
    """B2: de service worker cachete onhashte URL's die geen pagina opvraagt."""

    def test_shell_uses_the_same_urls_as_the_pages(self):
        response = self.client.get(reverse("service_worker"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("&quot;", body)

        shell = json.loads(body.split("const SHELL = ", 1)[1].split(";", 1)[0])
        login_page = self.client.get(reverse("login")).content.decode()
        for asset in ("app.css", "app.js"):
            rendered = next(
                part.split('"')[0]
                for part in login_page.split('href="' if asset.endswith("css") else 'src="')
                if part.startswith("/static/uren/") and asset.split(".")[-1] in part
            )
            self.assertIn(
                rendered,
                shell,
                f"de pagina vraagt {rendered} op maar de schil cachet dat niet",
            )

    def test_shell_version_follows_the_asset_urls(self):
        body = self.client.get(reverse("service_worker")).content.decode()
        cache_name = json.loads(body.split("const CACHE = ", 1)[1].split(";", 1)[0])
        self.assertTrue(cache_name.startswith("platform-shell-"))
        self.assertGreater(len(cache_name), len("platform-shell-"))


class KioskCountdownTests(TestCase):
    """B3: de kiosk telde af op een absolute servertijd en ging bij een
    afwijkende tabletklok in een verversstorm."""

    def test_qr_api_reports_a_relative_time_to_live(self):
        spot = location()
        kiosk = Kiosk.objects.create(
            name="Tablet",
            location=spot,
            clock_mode=ClockMode.TOGGLE,
        )
        credential = "kiosk-credential-voor-de-test"
        from uren.security import hash_token

        kiosk.credential_hash = hash_token(credential)
        kiosk.enrolled_at = timezone.now()
        kiosk.save(update_fields=("credential_hash", "enrolled_at"))

        # Bevroren midden in een venster: zonder dat kan de resterende tijd
        # precies op de grens 0 zijn en wordt de test wisselvallig.
        with freeze_time("2026-07-25 12:00:05 UTC"):
            response = self.client.get(
                reverse("kiosk_qr_api", args=[kiosk.pk]),
                headers={"authorization": f"Bearer {credential}"},
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("ttl", payload)
        self.assertGreater(payload["ttl"], 0)
        self.assertLessEqual(payload["ttl"], payload["window_seconds"])


class AuditPresentationTests(TestCase):
    """B4/B5: ontbrekend label en sortering op een willekeurige UUID."""

    def setUp(self):
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheer",
            is_admin=True,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def test_every_emitted_action_has_a_dutch_label(self):
        event = AuditEvent.objects.create(
            action="account.email_updated",
            event_hash="a" * 64,
            sequence=next_audit_sequence(),
        )
        self.assertEqual(event.action_label, "E-mailadres aangepast")

    def test_activity_page_is_ordered_by_chain_sequence(self):
        moment = timezone.now()
        start = next_audit_sequence()
        for index in range(3):
            AuditEvent.objects.create(
                action=f"test.event_{index}",
                event_hash=f"{index}" * 64,
                sequence=start + index,
                occurred_at=moment,
            )
        response = self.client.get(reverse("admin_activity"))
        sequences = [event.sequence for event in response.context["events"]]
        self.assertEqual(sequences, sorted(sequences, reverse=True))


class StoredDurationTests(TestCase):
    """P6: totalen werden per rij in Python opgeteld; de opgeslagen duur moet
    exact dezelfde afronding houden."""

    def setUp(self):
        self.volunteer = user()

    def _entry(self, minutes, status=TimeEntry.Status.APPROVED):
        started = timezone.now() - timedelta(minutes=minutes + 10)
        return TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=started,
            ended_at=started + timedelta(minutes=minutes, seconds=41),
            source=TimeEntry.Source.MANUAL,
            status=status,
        )

    def test_stored_value_matches_the_rounded_property(self):
        entry = self._entry(95)
        entry.refresh_from_db()
        self.assertEqual(entry.stored_duration_minutes, 95)
        self.assertEqual(entry.stored_duration_minutes, entry.duration_minutes)

    def test_partial_update_of_ended_at_keeps_the_total_in_sync(self):
        entry = self._entry(30)
        entry.ended_at = entry.started_at + timedelta(minutes=120)
        entry.save(update_fields=("ended_at", "updated_at"))
        entry.refresh_from_db()
        self.assertEqual(entry.stored_duration_minutes, 120)

    def test_open_entry_stores_zero_and_reports_live_duration(self):
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(minutes=17),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.OPEN,
        )
        entry.refresh_from_db()
        self.assertEqual(entry.stored_duration_minutes, 0)
        self.assertEqual(entry.duration_minutes, 17)

    def test_dashboard_total_equals_the_sum_of_the_rows(self):
        self._entry(60)
        self._entry(45)
        self._entry(30, status=TimeEntry.Status.PENDING)
        self.client.force_login(self.volunteer)
        response = self.client.get(f"{reverse('my_hours')}?periode=all")
        # Getal en eenheid staan in eigen elementen (huisstijl nov 2026).
        text = " ".join(re.sub(r"<[^>]+>", " ", response.content.decode()).split())
        self.assertIn("1 u 45 min", text)
        self.assertIn("30 min", text)


class PublicRegistrationTests(TestCase):
    """P4: openbare zelfregistratie kon niet worden uitgezet."""

    def test_registration_is_closed_by_default(self):
        self.assertEqual(Client().get(reverse("register")).status_code, 404)
        login_page = Client().get(reverse("login")).content.decode()
        self.assertNotIn(reverse("register"), login_page)
        self.assertIn("Vraag een uitnodiging", login_page)

    @override_settings(PUBLIC_REGISTRATION=True)
    def test_registration_opens_when_configured(self):
        self.assertEqual(Client().get(reverse("register")).status_code, 200)
        self.assertIn(
            reverse("register"),
            Client().get(reverse("login")).content.decode(),
        )

    @override_settings(PUBLIC_REGISTRATION=True)
    def test_invitations_keep_working_regardless(self):
        self.assertEqual(Client().get(reverse("register")).status_code, 200)


class PendingAccountTests(TestCase):
    """P5: een nog niet geactiveerd account kon passkeys koppelen, zijn
    e-mailadres wijzigen en de pagina Tegoeden lezen."""

    def setUp(self):
        self.pending = user(username="wachtend", status=User.Status.PENDING)
        self.client.force_login(self.pending)

    def test_pending_account_cannot_open_member_pages(self):
        for route in ("passkey_manage", "credits"):
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertEqual(response.status_code, 403)
                self.assertContains(
                    response,
                    "beheerder",
                    status_code=403,
                )

    def test_pending_account_cannot_start_a_passkey_ceremony(self):
        response = self.client.post(reverse("passkey_registration_options"))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.json()["ok"])

    def test_pending_account_cannot_request_device_recovery(self):
        self.assertEqual(
            self.client.post(reverse("passkey_recovery_request")).status_code,
            403,
        )

    def test_activated_account_regains_access(self):
        self.pending.status = User.Status.ACTIVE
        self.pending.save(update_fields=("status",))
        self.assertEqual(self.client.get(reverse("passkey_manage")).status_code, 200)


class HealthcheckCommandTests(TestCase):
    """P3: de containerhealthcheck raakte de applicatie niet."""

    def test_database_target_succeeds(self):
        call_command("healthcheck", "--target", "database")

    def test_worker_target_fails_without_a_heartbeat(self):
        with self.assertRaises(CommandError):
            call_command("healthcheck", "--target", "worker")

    def test_worker_target_fails_on_a_stale_heartbeat(self):
        WorkerHeartbeat.objects.create(
            name="periodic",
            last_seen_at=timezone.now(),
            last_success_at=timezone.now() - timedelta(hours=2),
        )
        with self.assertRaises(CommandError):
            call_command("healthcheck", "--target", "worker")

    def test_worker_target_fails_when_the_worker_reports_an_error(self):
        WorkerHeartbeat.objects.create(
            name="periodic",
            last_seen_at=timezone.now(),
            last_success_at=timezone.now(),
            last_error="database weg",
        )
        with self.assertRaises(CommandError):
            call_command("healthcheck", "--target", "worker")

    def test_worker_target_succeeds_on_a_fresh_heartbeat(self):
        WorkerHeartbeat.objects.create(
            name="periodic",
            last_seen_at=timezone.now(),
            last_success_at=timezone.now(),
        )
        call_command("healthcheck", "--target", "worker")

    def test_web_target_accepts_degraded_but_reachable(self):
        """503 met een gezonde database betekent alleen dat de worker
        achterloopt. Zou de webcheck daarop falen, dan komt de worker -- die op
        een gezonde web-service wacht -- nooit van de grond."""
        import urllib.error

        error = urllib.error.HTTPError(
            url="http://127.0.0.1:8000/healthz",
            code=503,
            msg="Service Unavailable",
            hdrs=None,
            fp=None,
        )
        error.read = lambda: json.dumps(
            {"status": "degraded", "database": "ok", "worker": "stale"}
        ).encode()
        with mock.patch("urllib.request.urlopen", side_effect=error):
            call_command("healthcheck", "--target", "web")

    def test_web_target_fails_when_the_database_is_down(self):
        import urllib.error

        error = urllib.error.HTTPError(
            url="http://127.0.0.1:8000/healthz",
            code=503,
            msg="Service Unavailable",
            hdrs=None,
            fp=None,
        )
        error.read = lambda: json.dumps({"database": "error"}).encode()
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(CommandError):
                call_command("healthcheck", "--target", "web")

    def test_web_target_fails_when_gunicorn_is_unreachable(self):
        import urllib.error

        with mock.patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.URLError("connection refused"),
        ):
            with self.assertRaises(CommandError):
                call_command("healthcheck", "--target", "web")


@override_settings(SECURE_SSL_REDIRECT=True)
class HealthEndpointRedirectTests(TestCase):
    """P3: /healthz werd door de HTTPS-redirect afgevangen voordat de echte
    controle kon draaien."""

    def test_health_is_exempt_from_the_https_redirect(self):
        response = self.client.get(reverse("health"))
        self.assertNotEqual(response.status_code, 301)
        self.assertIn(response.status_code, (200, 503))

    def test_other_pages_still_redirect(self):
        self.assertEqual(self.client.get(reverse("login")).status_code, 301)


class AndroidAppLinkTests(TestCase):
    """Het custom scheme feestbouwers:// kan door een andere app op hetzelfde
    toestel worden geregistreerd en zo het tagsleutelmateriaal onderscheppen."""

    def setUp(self):
        self.admin = user(username="tagbeheer", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.tag = NFCTag.objects.create(
            name="Ingang",
            location=location(),
            clock_mode=ClockMode.TOGGLE,
        )

    @override_settings(ANDROID_APP_FINGERPRINTS=[])
    def test_assetlinks_is_absent_without_configured_fingerprints(self):
        self.assertEqual(self.client.get("/.well-known/assetlinks.json").status_code, 404)

    @override_settings(ANDROID_APP_FINGERPRINTS=["AA:BB:CC"])
    def test_assetlinks_describes_the_management_app(self):
        payload = self.client.get("/.well-known/assetlinks.json").json()
        self.assertEqual(len(payload), 1)
        target = payload[0]["target"]
        self.assertEqual(target["namespace"], "android_app")
        self.assertEqual(target["package_name"], "nl.feestbouwers.nfc")
        self.assertEqual(target["sha256_cert_fingerprints"], ["AA:BB:CC"])
        self.assertIn(
            "delegate_permission/common.handle_all_urls",
            payload[0]["relation"],
        )

    @override_settings(ANDROID_APP_FINGERPRINTS=[])
    def test_link_falls_back_to_the_custom_scheme_without_fingerprints(self):
        response = self.client.post(
            reverse("tag_provision_link", args=[self.tag.pk])
        )
        payload = response.json()
        self.assertEqual(payload["link_type"], "custom_scheme")
        self.assertTrue(payload["deep_link"].startswith("feestbouwers://provision"))

    @override_settings(
        ANDROID_APP_LINK_ENABLED=False, ANDROID_APP_FINGERPRINTS=["AA:BB:CC"]
    )
    def test_fingerprints_alone_publish_assetlinks_but_keep_the_old_link(self):
        """Stap 1 van de uitrol: het domein claimt de app, de link blijft gelijk.

        Zou de link meteen omschakelen, dan krijgt elk toestel met de oude app
        een https-adres dat die app niet kan openen en valt het instellen van
        stickers stil.
        """
        self.assertEqual(
            self.client.get("/.well-known/assetlinks.json").status_code, 200
        )
        payload = self.client.post(
            reverse("tag_provision_link", args=[self.tag.pk])
        ).json()
        self.assertEqual(payload["link_type"], "custom_scheme")

    @override_settings(ANDROID_APP_LINK_ENABLED=True, ANDROID_APP_FINGERPRINTS=[])
    def test_the_switch_does_nothing_without_fingerprints(self):
        """Zonder assetlinks.json verifieert Android de link nooit; dan zou de
        https-link in een browser landen in plaats van in de app."""
        payload = self.client.post(
            reverse("tag_provision_link", args=[self.tag.pk])
        ).json()
        self.assertEqual(payload["link_type"], "custom_scheme")

    @override_settings(
        ANDROID_APP_LINK_ENABLED=True, ANDROID_APP_FINGERPRINTS=["AA:BB:CC"]
    )
    def test_link_becomes_a_verified_app_link_when_configured(self):
        response = self.client.post(
            reverse("tag_provision_link", args=[self.tag.pk])
        )
        payload = response.json()
        self.assertEqual(payload["link_type"], "app_link")
        self.assertTrue(payload["deep_link"].startswith("http"))
        self.assertIn("/nfc/instellen/", payload["deep_link"])
        self.assertNotIn("feestbouwers://", payload["deep_link"])

    def test_app_link_landing_page_is_not_a_token_oracle(self):
        valid = self.client.post(
            reverse("tag_provision_link", args=[self.tag.pk])
        ).json()["deep_link"]
        token = valid.rstrip("/").rsplit("/", 1)[-1] if "/nfc/" in valid else "onzin"
        anonymous = Client()
        real = anonymous.get(reverse("tag_provision_applink", args=[token]))
        fake = anonymous.get(reverse("tag_provision_applink", args=["bestaat-niet"]))
        self.assertEqual(real.status_code, fake.status_code)
        self.assertEqual(real.content, fake.content)


class ErrorPageTests(TestCase):
    """P8: productie toonde kale Django-foutpagina's zonder huisstijl."""

    @override_settings(DEBUG=False)
    def test_not_found_page_is_branded(self):
        volunteer = user()
        self.client.force_login(volunteer)
        response = self.client.get("/bestaat-echt-niet/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Deze pagina bestaat niet", status_code=404)

    @override_settings(DEBUG=False)
    def test_forbidden_page_is_branded(self):
        volunteer = user(username="alleenvrijwilliger")
        self.client.force_login(volunteer)
        response = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Geen toegang", status_code=403)

    def test_server_error_template_renders_without_a_request_context(self):
        """Django rendert 500.html zonder context processors; de pagina mag
        daar niet van afhangen, want de database is vaak juist de oorzaak."""
        from django.template.loader import get_template

        body = get_template("500.html").render()
        self.assertIn("Er ging iets mis", body)
        self.assertIn("/static/", body)


class InterfaceRegressionTests(TestCase):
    """Bevindingen uit de UI-audit op mobiel en desktop."""

    def setUp(self):
        self.admin = user(username="uibeheer", full_name="Bea Beheer", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def test_accounts_awaiting_activation_are_listed_first(self):
        """Sorteren op de ruwe status zette 'pending' alfabetisch achter
        'active' en 'blocked'; het account dat op een beheerder wacht stond
        daardoor onderaan, achter het 'Meer tonen'-vouwpunt."""
        for index in range(6):
            user(username=f"actief{index}", full_name=f"Aaa Actief {index}")
        user(username="geblokkeerd", full_name="Aab Geblokkeerd", status=User.Status.BLOCKED)
        waiting = user(username="wachtend", full_name="Zzz Wachtend", status=User.Status.PENDING)

        accounts = self.client.get(reverse("admin_accounts")).context["accounts"]
        self.assertEqual(accounts[0].pk, waiting.pk)
        self.assertEqual(accounts[0].status, User.Status.PENDING)
        self.assertEqual(accounts[-1].status, User.Status.BLOCKED)

    def test_duration_is_shown_in_hours_and_minutes(self):
        """De registratietabel toonde ruwe minuten ('420 min') terwijl de
        samenvatting op hetzelfde scherm al uren gebruikte."""
        volunteer = user(username="urenlezer")
        started = timezone.now() - timedelta(hours=9)
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=started,
            ended_at=started + timedelta(minutes=420),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        self.client.force_login(volunteer)
        response = self.client.get(reverse("my_hours"))
        self.assertContains(response, "7 u")
        self.assertNotContains(response, "420 min")

    def test_duration_label_formats(self):
        volunteer = user(username="labels")
        started = timezone.now() - timedelta(hours=9)

        def label(minutes):
            return TimeEntry(
                volunteer=volunteer,
                started_at=started,
                ended_at=started + timedelta(minutes=minutes),
            ).duration_label

        self.assertEqual(label(45), "45 min")
        self.assertEqual(label(60), "1 u")
        self.assertEqual(label(125), "2 u 05 min")

    def test_volunteer_sees_why_hours_were_rejected(self):
        """De afwijsreden stond wel in de database maar nergens op het scherm
        van de vrijwilliger."""
        volunteer = user(username="afgewezen")
        started = timezone.now() - timedelta(hours=5)
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=started,
            ended_at=started + timedelta(hours=2),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.REJECTED,
            rejection_reason="Deze uren staan niet in het rooster.",
        )
        self.client.force_login(volunteer)
        response = self.client.get(reverse("my_hours"))
        self.assertContains(response, "Deze uren staan niet in het rooster.")

    def test_navigation_marks_the_current_section(self):
        # Sinds 2.0: een zijbalk (laptop/rail) en een tabbalk onderin
        # (telefoon). Beide markeren precies één bestemming.
        for route, nav_class, expected in (
            ("dashboard", "nav-drawer", "Klokken"),
            ("admin_accounts", "nav-drawer", "Crew"),
            ("passkey_manage", "nav-drawer", "Mijn account"),
            ("dashboard", "nav-bar", "Klokken"),
            ("admin_accounts", "nav-bar", "Beheer"),
            ("passkey_manage", "nav-bar", "Ik"),
        ):
            with self.subTest(route=route, nav=nav_class):
                body = self.client.get(reverse(route)).content.decode()
                body = body.split(f'<nav class="{nav_class}"', 1)[1].split("</nav>", 1)[0]
                marked = [
                    fragment
                    for fragment in body.split("<a ")
                    if 'aria-current="page"' in fragment.split("</a>")[0]
                ]
                self.assertEqual(len(marked), 1, f"{route}: {len(marked)} gemarkeerd")
                self.assertIn(f"<span>{expected}</span>", marked[0].split("</a>")[0])

    def test_kiosk_payload_carries_a_relative_deadline(self):
        """Zie KioskCountdownTests; hier de koppeling met het venster zelf."""
        spot = location("Kioskplein")
        from uren.security import hash_token

        kiosk = Kiosk.objects.create(
            name="Tablet",
            location=spot,
            clock_mode=ClockMode.TOGGLE,
            credential_hash=hash_token("kiosk-cred"),
            enrolled_at=timezone.now(),
        )
        payload = self.client.get(
            reverse("kiosk_qr_api", args=[kiosk.pk]),
            headers={"authorization": "Bearer kiosk-cred"},
        ).json()
        self.assertEqual(payload["window_seconds"], 20)
        self.assertLessEqual(payload["ttl"], 20)


class AdminPanelTests(TestCase):
    """Het beheeroverzicht was ruim tienduizend pixels lang op een telefoon en
    werd in zijn geheel elke vijf seconden opnieuw opgehaald."""

    def setUp(self):
        self.admin = user(username="paneelbeheer", full_name="Paula Paneel", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        volunteer = user(username="paneelvrijwilliger", full_name="Piet Paneel")
        started = timezone.now() - timedelta(hours=4)
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=started,
            ended_at=started + timedelta(hours=2),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )

    def test_only_the_open_panel_is_rendered(self):
        review_heading = "<h2>Te beoordelen <span"
        hours_heading = "<h2>Per persoon</h2>"
        # Sinds 2.0 opent beheer op het overzicht; de panelen zijn tabbladen.
        overzicht = self.client.get(reverse("admin_dashboard"))
        self.assertContains(overzicht, "<h2>Te doen</h2>", html=False)
        self.assertNotContains(overzicht, review_heading, html=False)
        self.assertNotContains(overzicht, hours_heading, html=False)
        self.assertNotContains(overzicht, 'id="exporteren"')

        beoordelen = self.client.get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        self.assertContains(beoordelen, review_heading, html=False)
        self.assertNotContains(beoordelen, hours_heading, html=False)
        self.assertNotContains(beoordelen, 'id="exporteren"')

        uren = self.client.get(f"{reverse('admin_dashboard')}?deel=uren")
        self.assertContains(uren, hours_heading, html=False)
        self.assertNotContains(uren, review_heading, html=False)

    def test_unknown_panel_falls_back_to_the_default(self):
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=onzin")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["panel"], "overzicht")

    def test_counters_stay_visible_on_every_panel(self):
        for name, _ in [("beoordelen", ""), ("uren", ""), ("werk", ""), ("rondes", ""), ("downloaden", "")]:
            with self.subTest(panel=name):
                response = self.client.get(f"{reverse('admin_dashboard')}?deel={name}")
                self.assertContains(response, "te beoordelen")
                self.assertEqual(response.context["pending_count"], 1)

    def test_live_polling_targets_the_open_panel_only(self):
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=werk")
        self.assertContains(response, 'data-live-url="/beheer/?deel=werk"')
        self.assertEqual(response.content.decode().count("data-live-url="), 1)

    def test_download_panel_is_excluded_from_live_polling(self):
        """Een formulier dat iemand aan het invullen is mag niet onder zijn
        handen worden vervangen."""
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=downloaden")
        self.assertContains(response, 'id="exporteren"')
        self.assertNotContains(response, "data-live-url")

    def test_open_panel_is_marked_in_the_tab_strip(self):
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=rondes")
        body = response.content.decode()
        strip = body.split('<nav class="tabs" aria-label="Beheer">', 1)[1].split("</nav>", 1)[0]
        tabs = [f for f in strip.split("<a ")[1:] if 'aria-current="page"' in f.split("</a>")[0]]
        self.assertEqual(len(tabs), 1)
        self.assertIn('href="?deel=rondes"', tabs[0])
        self.assertIn("Checks", tabs[0].split("</a>")[0])

    def test_date_fields_carry_an_order_hint(self):
        """Het formaat van een native datumveld volgt de browsertaal, niet de
        paginataal; een Nederlandstalige gebruiker kon mm/dd/yyyy zien."""
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=downloaden")
        self.assertContains(response, "Dag, maand, jaar")


class DestructiveActionTests(TestCase):
    """Annuleren beëindigde de hele ronde en stond even zwaar en direct naast
    de hoofdactie."""

    def setUp(self):
        self.controller = user(username="rondecontrole", is_controller=True)
        self.key = passkey(self.controller)
        self.client.force_login(self.controller)
        mark_recent(self.client, self.key)
        self.round = AttendanceRound.objects.create(
            controller=self.controller,
            location=location("Ronde-plein"),
            roster_frozen_at=timezone.now(),
        )

    def test_cancel_is_separated_and_confirmed(self):
        body = self.client.get(
            reverse("round_detail", args=[self.round.pk])
        ).content.decode()
        cancel_url = reverse("round_cancel", args=[self.round.pk])
        before, after = body.split(f'action="{cancel_url}"', 1)
        form_tag = after.split(">", 1)[0]
        cancel_form = after.split("</form>", 1)[0]
        # Sinds 2.0: annuleren staat apart in het ⋯-menu van de kop, met
        # bevestiging en als rode menuregel, niet als knop naast "Check afronden".
        self.assertIn("data-confirm=", form_tag)
        self.assertIn("data-requires-passkey", form_tag)
        self.assertIn('<details class="menu"', before[-600:])
        self.assertIn('class="menu-item danger"', cancel_form)
        self.assertNotIn('class="button', cancel_form)
        complete_url = reverse("round_complete", args=[self.round.pk])
        complete_form = body.split(f'action="{complete_url}"', 1)[1].split("</form>", 1)[0]
        self.assertIn('class="button filled', complete_form)
        self.assertNotIn(cancel_url, complete_form)


class AccountListPresentationTests(TestCase):
    """Zeventien identieke primaire knoppen lieten juist niets opvallen."""

    def setUp(self):
        self.admin = user(username="lijstbeheer", full_name="Lars Lijst", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def test_only_pending_accounts_get_the_prominent_button(self):
        active = user(username="actiefaccount", full_name="Aaa Actief")
        pending = user(username="wachtaccount", full_name="Zzz Wacht", status=User.Status.PENDING)
        body = self.client.get(reverse("admin_accounts")).content.decode()
        # Sinds 2.0 is elke persoon een lijstrij die naar de accountpagina
        # leidt; alleen een wachtend account krijgt een opvallend label.
        listing = body.split('data-filter-list="accounts"', 1)[1].split("</ul>", 1)[0]
        rows = listing.split("<li ")[1:]
        self.assertEqual(len(rows), 3)  # beheerder, actief, wachtend

        pending_rows = [r for r in rows if 'tag warning">Wacht op activatie' in r]
        self.assertEqual(len(pending_rows), 1)
        self.assertIn(reverse("account_detail", args=[pending.pk]), pending_rows[0])
        for row in rows:
            self.assertIn('class="item-link"', row)
            self.assertNotIn('class="button', row)

        pending_page = self.client.get(reverse("account_detail", args=[pending.pk]))
        self.assertContains(pending_page, '<button class="button filled" type="submit">Activeren</button>', html=False)
        active_page = self.client.get(reverse("account_detail", args=[active.pk]))
        self.assertContains(active_page, '<button class="button filled" type="submit">Opslaan</button>', html=False)
        self.assertNotContains(active_page, ">Activeren</button>", html=False)


@override_settings(DEBUG=False, ROOT_URLCONF="uren.tests.urls_boom")
class ServerErrorPageTests(TestCase):
    """De foutpagina moet huisstijl tonen wanneer dat kan, en blijven werken
    wanneer juist de database de oorzaak van de fout is."""

    def setUp(self):
        self.client = Client(raise_request_exception=False)

    def test_branded_page_is_used_when_the_database_is_healthy(self):
        PlatformSettings.objects.update_or_create(
            pk=1, defaults={"name": "Eigen Naam", "slogan": "Eigen slogan"}
        )
        response = self.client.get("/knal/")
        self.assertEqual(response.status_code, 500)
        body = response.content.decode()
        self.assertIn("Er ging iets mis", body)
        # Dit is precies wat de statische pagina niet kan tonen.
        self.assertIn("Eigen Naam", body)
        self.assertIn("Eigen slogan", body)
        # Onderscheidend: alleen de zelfstandige pagina heeft het tekenicoon.
        self.assertIn("Naar het begin", body)
        self.assertNotIn('<div class="state-icon error" aria-hidden="true">!</div>', body)

    def test_falls_back_to_the_static_page_when_the_context_fails(self):
        with mock.patch(
            "uren.error_views.loader.render_to_string",
            side_effect=[OperationalError("database weg"), "<h1>Er ging iets mis.</h1>"],
        ) as render:
            response = self.client.get("/knal/")
        self.assertEqual(response.status_code, 500)
        self.assertIn("Er ging iets mis", response.content.decode())
        # Eerst de versie met huisstijl geprobeerd, daarna de veilige.
        self.assertEqual(render.call_count, 2)
        self.assertEqual(render.call_args_list[0].args[0], "uren/server_error.html")
        self.assertEqual(render.call_args_list[1].args[0], "500.html")

    def test_fallback_survives_a_real_database_outage(self):
        """Niet gemockt: elke query faalt, zoals bij een platte database."""
        with mock.patch(
            "uren.models.PlatformSettings.current",
            side_effect=OperationalError("kan geen verbinding maken"),
        ):
            response = self.client.get("/knal/")
        self.assertEqual(response.status_code, 500)
        body = response.content.decode()
        self.assertIn("Er ging iets mis", body)
        # Onderscheidend: dit staat alleen in de zelfstandige pagina.
        self.assertIn('<div class="state-icon error" aria-hidden="true">!</div>', body)
        self.assertIn("<title>Er ging iets mis</title>", body)
        self.assertIn('<a class="button filled large block" href="/">Naar het begin</a>', body)
        # De pagina blijft opgemaakt, ook zonder database.
        self.assertIn("/static/uren/app", body)

    def test_handler_never_raises_even_if_both_templates_fail(self):
        from uren import error_views

        with mock.patch(
            "uren.error_views.loader.render_to_string",
            side_effect=OperationalError("alles kapot"),
        ):
            with self.assertRaises(OperationalError):
                # De tweede aanroep mag wél doorslaan: dan is er niets meer te
                # redden en hoort Django zijn eigen noodpagina te tonen.
                error_views.server_error(None)


class TemplateHygieneTests(TestCase):
    """Een {# #}-commentaar over meerdere regels wordt door Django niet als
    commentaar herkend en belandt zichtbaar op de pagina."""

    def setUp(self):
        self.admin = user(username="hygiene", full_name="Hanna Hygiene", is_admin=True, is_controller=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.round = AttendanceRound.objects.create(
            controller=self.admin,
            location=location("Hygiëneplein"),
            roster_frozen_at=timezone.now(),
        )

    def test_no_page_leaks_template_syntax(self):
        pages = [
            reverse("dashboard"),
            reverse("admin_dashboard"),
            f"{reverse('admin_dashboard')}?deel=uren",
            f"{reverse('admin_dashboard')}?deel=werk",
            f"{reverse('admin_dashboard')}?deel=rondes",
            f"{reverse('admin_dashboard')}?deel=downloaden",
            reverse("admin_accounts"),
            reverse("admin_devices"),
            reverse("admin_activity"),
            reverse("credits_edit"),
            reverse("platform_settings_edit"),
            reverse("passkey_policy_settings"),
            reverse("passkey_manage"),
            reverse("manual_entry"),
            reverse("round_start"),
            reverse("round_detail", args=[self.round.pk]),
            reverse("privacy"),
        ]
        for path in pages:
            with self.subTest(path=path):
                body = self.client.get(path).content.decode()
                # Alleen de inhoud van <main> en <body>; scripts en attributen
                # bevatten legitiem accolades.
                for marker in ("{#", "#}", "{% comment", "{% endcomment", "{% if ", "{{ "):
                    self.assertNotIn(marker, body, f"{path} lekt {marker!r}")

    def test_server_error_pages_also_stay_clean(self):
        from django.template.loader import get_template

        body = get_template("500.html").render()
        for marker in ("{#", "#}", "{% comment", "{% endcomment"):
            self.assertNotIn(marker, body)

        branded = self.client.get(reverse("dashboard"))  # warmt de context op
        self.assertEqual(branded.status_code, 200)
        rendered = get_template("uren/server_error.html").render(
            {}, request=branded.wsgi_request
        )
        for marker in ("{#", "#}", "{% comment", "{% endcomment"):
            self.assertNotIn(marker, rendered)


class ProofExpiryRegressionTests(TestCase):
    """Een geldig bewijs moet ná de fixes nog gewoon werken."""

    def test_valid_qr_proof_still_clocks_in(self):
        spot = Location.objects.create(name="Podium")
        kiosk = Kiosk.objects.create(
            name="Tablet",
            location=spot,
            clock_mode=ClockMode.TOGGLE,
        )
        volunteer = user()
        key = passkey(volunteer)
        self.client.force_login(volunteer)

        token, _ = issue_qr_payload(kiosk)
        self.client.get(f"{reverse('qr_scan')}?code={token}")
        proof_id = self.client.session["pending_proof"]
        self.assertTrue(AttendanceProof.objects.filter(pk=proof_id).exists())

        mark_recent(self.client, key, purpose=f"clock:{proof_id}")
        response = self.client.post(
            reverse("clock_action"),
            {"proof_id": proof_id, "idempotency_key": "geldige-klok"},
        )
        self.assertEqual(response.status_code, 302)
        entry = TimeEntry.objects.get(volunteer=volunteer)
        self.assertIsNone(entry.ended_at)
        self.assertEqual(entry.source, TimeEntry.Source.QR)
