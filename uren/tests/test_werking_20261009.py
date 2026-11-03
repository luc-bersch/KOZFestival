"""Technische punten uit de werkingsbeoordeling van 9 oktober 2026."""
import errno
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from .factories import user


class ExcelExportWithFullTmpTests(TestCase):
    """W-FB-13: een volle /tmp gaf bij de Excel-export een kale 500."""

    def test_full_tmp_gives_a_message_instead_of_a_server_error(self):
        volunteer = user(username="exporteur")
        self.client.force_login(volunteer)
        with patch(
            "openpyxl.workbook.workbook.Workbook.save",
            side_effect=OSError(errno.ENOSPC, "No space left on device"),
        ):
            response = self.client.get(reverse("own_hours_export", args=["xlsx"]), follow=True)
        self.assertEqual(response.status_code, 200)
        texts = [str(message) for message in response.context["messages"]]
        self.assertTrue(any("Kies CSV" in text for text in texts), texts)

    def test_csv_is_unaffected(self):
        volunteer = user(username="csvexporteur")
        self.client.force_login(volunteer)
        response = self.client.get(reverse("own_hours_export", args=["csv"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")


class DatabaseConnectionTests(TestCase):
    """W-FB-18: een verbinding die de database had gesloten gaf een 500."""

    def test_connections_are_health_checked(self):
        database = settings.DATABASES["default"]
        if database["ENGINE"].endswith("sqlite3"):
            self.skipTest("alleen PostgreSQL houdt verbindingen open")
        self.assertTrue(database["CONN_HEALTH_CHECKS"])


class VerifyAuditInWebTests(TestCase):
    """W-FB-14: in web klonk het ontbrekende anker als een configuratiefout."""

    def test_the_warning_points_to_the_worker(self):
        from io import StringIO

        from django.core.management import call_command
        from django.test import override_settings

        out = StringIO()
        with override_settings(AUDIT_CHECKPOINT_PATH=""):
            call_command("verify_audit", stdout=out)
        self.assertIn("exec worker python manage.py verify_audit", out.getvalue())


class LoadTestIsolationTests(TestCase):
    """W-FB-16: de loadtest draaide in de PostgreSQL van productie."""

    def test_the_load_test_never_uses_the_compose_stack(self):
        from pathlib import Path

        script = (Path(settings.BASE_DIR) / "scripts" / "run_load_test.sh").read_text()
        code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
        self.assertNotIn("docker compose", code)
        self.assertNotIn(".env", code)
        self.assertIn('docker run -d --rm --name "$pg" --network "$net"', code)
        self.assertIn("trap cleanup EXIT", code)


class QrScanArrivalTimeTests(TestCase):
    """W-FB-05/06: een scan die op tijd aankwam, verliep tijdens het wachten op de lock."""

    def setUp(self):
        from uren.models import ClockMode, Kiosk

        from .factories import location

        self.kiosk = Kiosk.objects.create(
            name="Ingang", location=location("Ingang"), clock_mode=ClockMode.TOGGLE
        )

    def _request(self, arrived_at=None):
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.backends.db import SessionStore
        from django.test import RequestFactory

        request = RequestFactory().get("/bewijs/qr/")
        request.user = AnonymousUser()
        request.session = SessionStore()
        if arrived_at is not None:
            request.arrived_at = arrived_at
        return request

    def test_the_deadline_is_judged_on_arrival(self):
        from datetime import timedelta

        from django.core.exceptions import PermissionDenied
        from django.utils import timezone
        from freezegun import freeze_time

        from uren.security import issue_qr_payload
        from uren.services import bind_qr_scan

        issued = timezone.now().replace(microsecond=0)
        token, payload = issue_qr_payload(self.kiosk, now=issued)
        from datetime import UTC, datetime

        arrival = datetime.fromtimestamp(payload["exp"] - 1, tz=UTC)
        # Na zes seconden wachten op de lock is de deadline, ook met het
        # respijt van QR_GRACE_SECONDS, voorbij...
        with freeze_time(arrival + timedelta(seconds=6)):
            with self.assertRaises(PermissionDenied):
                bind_qr_scan(self._request(), token=token)
            # ...maar het verzoek kwam op tijd binnen, en dat telt.
            proof = bind_qr_scan(self._request(arrived_at=arrival), token=token)
        self.assertEqual(proof.window, payload["window"])

    def test_the_middleware_records_the_arrival_before_locking(self):
        from unittest.mock import MagicMock

        from uren.locking import DomainTransactionMiddleware

        request = self._request()
        request.method = "GET"
        request.resolver_match = MagicMock(url_name="dashboard")
        DomainTransactionMiddleware(lambda r: None).process_view(request, None, (), {})
        self.assertTrue(hasattr(request, "arrived_at"))


class PayoutPageOutsideTheLockTests(TestCase):
    """W-FB-05: het uitbetaaloverzicht wordt na de view (buiten de lock) opgebouwd."""

    def test_the_overview_is_a_lazy_template_response(self):
        from django.template.response import TemplateResponse

        from .factories import mark_recent, passkey

        admin = user(username="penning", is_admin=True, is_volunteer=False)
        mark_recent(self.client, passkey(admin))
        self.client.force_login(admin)
        response = self.client.post(reverse("credit_payouts"), {"execution_date": "2000-01-01"})
        self.assertIsInstance(response, TemplateResponse)
        self.assertContains(response, "klokken wacht dan even")


class WorkerOperationsTests(TestCase):
    """W-FB-10 (technisch deel): stil bij succes en exit 1 bij database-uitval."""

    def test_a_successful_chain_check_is_logged(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("runworker", "--once", stdout=out, stderr=StringIO())
        self.assertIn("Auditketen gecontroleerd", out.getvalue())

    def test_a_database_outage_does_not_end_the_loop(self):
        from io import StringIO
        from unittest import mock

        from django.core.management import call_command
        from django.db import OperationalError

        from uren.management.commands import runworker

        calls = []

        class StopAfterTwo:
            def __init__(self):
                self.set_flag = False

            def is_set(self):
                return self.set_flag

            def set(self):
                self.set_flag = True

            def wait(self, seconds):
                if len(calls) >= 2:
                    self.set_flag = True

        def cycle(self, options):
            calls.append(1)
            if len(calls) == 1:
                raise OperationalError("server closed the connection unexpectedly")

        err = StringIO()
        with mock.patch.object(runworker.Command, "_cycle", cycle), \
                mock.patch("uren.management.commands.runworker.threading.Event", StopAfterTwo), \
                mock.patch("uren.management.commands.runworker.signal.signal"), \
                mock.patch("uren.management.commands.runworker.close_old_connections"), \
                mock.patch("uren.management.commands.runworker.connection") as connection:
            call_command("runworker", "--interval", "5", stdout=StringIO(), stderr=err)
        self.assertEqual(len(calls), 2)
        self.assertIn("Database niet bereikbaar", err.getvalue())
        connection.close.assert_called_once_with()
