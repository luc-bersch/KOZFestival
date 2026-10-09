"""De worker, het rechtencommando en de ingangen van de server.

De worker draait onbewaakt: wat hij bij een fout doet — vastleggen, één keer
waarschuwen, daarna stil blijven tot het weer goed gaat — merkt niemand tot het
ertoe doet. Hetzelfde geldt voor de redactie in Gunicorns eigen logregels en
voor ``apply_db_grants``, dat in de migrate-service draait.
"""

import io
import json
import logging
import tempfile
import uuid
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator

from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.signals import request_finished, request_started
from django.db import close_old_connections, connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from gunicorn.config import Config

from feestbouwers.request_logging import RequestLogFilter, RouteLogger, route_name, safe_method
from uren.audit import load_checkpoint, record_event
from uren.db_roles import apply_app_role_grants
from uren.management.commands import runworker
from uren.models import AuditEvent, RequestRateLimit, WorkerHeartbeat


class CapturedWebhook:
    """Vangt wat ``urlopen`` zou versturen, zonder netwerk."""

    def __init__(self, fail=False):
        self.requests = []
        self.fail = fail

    def __call__(self, request, timeout=None):
        if self.fail:
            raise OSError("webhook onbereikbaar")
        self.requests.append((request, timeout))
        return io.BytesIO(b"")

    def payloads(self):
        return [json.loads(request.data) for request, _ in self.requests]


class AlertWebhookTests(TestCase):
    def test_without_a_webhook_nothing_is_sent(self):
        webhook = CapturedWebhook()
        with override_settings(ALERT_WEBHOOK_URL=""), \
                patch.object(runworker.urllib_request, "urlopen", webhook):
            runworker.alert_worker("iets ging mis")
        self.assertEqual(webhook.requests, [])

    def test_the_alert_is_a_short_json_post(self):
        webhook = CapturedWebhook()
        with override_settings(ALERT_WEBHOOK_URL="https://alerts.example/hook"), \
                patch.object(runworker.urllib_request, "urlopen", webhook):
            runworker.alert_worker("x" * 5000)
        [(request, timeout)] = webhook.requests
        self.assertEqual(request.full_url, "https://alerts.example/hook")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(timeout, 5)
        payload = webhook.payloads()[0]
        self.assertEqual(payload["service"], "feestbouwers-worker")
        # Een stacktrace of een lange melding hoort de webhook niet te laten
        # weigeren; de melding wordt afgekapt.
        self.assertEqual(len(payload["message"]), 1000)


class WorkerFailureTests(TestCase):
    """Een fout wordt vastgelegd, één keer gemeld en verdwijnt na herstel."""

    def run_once(self):
        out, err = StringIO(), StringIO()
        call_command("runworker", "--once", stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def test_a_failing_cycle_is_recorded_and_alerted_once(self):
        alerts = []
        with patch.object(runworker, "auto_close_stale_entries", side_effect=RuntimeError("database weg")), \
                patch.object(runworker, "alert_worker", side_effect=alerts.append):
            _, err = self.run_once()
            self.assertIn("Workerfout: database weg", err)
            heartbeat = WorkerHeartbeat.objects.get(name="periodic")
            self.assertEqual(heartbeat.last_error, "database weg")
            self.assertIsNone(heartbeat.last_success_at)
            self.assertEqual([str(alert) for alert in alerts], ["database weg"])

            # Dezelfde storing in de volgende ronde: wel gelogd, niet opnieuw
            # naar de webhook. Anders loopt die elke minuut vol.
            _, err = self.run_once()
            self.assertIn("Workerfout", err)
            self.assertEqual(len(alerts), 1)

        # Herstel wist de fout, en een volgende storing wordt weer gemeld.
        self.run_once()
        heartbeat = WorkerHeartbeat.objects.get(name="periodic")
        self.assertEqual(heartbeat.last_error, "")
        self.assertIsNotNone(heartbeat.last_success_at)
        with patch.object(runworker, "auto_close_stale_entries", side_effect=RuntimeError("opnieuw")), \
                patch.object(runworker, "alert_worker", side_effect=alerts.append):
            self.run_once()
        self.assertEqual(len(alerts), 2)

    def test_a_failing_alert_does_not_crash_the_worker(self):
        with patch.object(runworker, "auto_close_stale_entries", side_effect=RuntimeError("kapot")), \
                patch.object(runworker, "alert_worker", side_effect=OSError("geen netwerk")):
            _, err = self.run_once()
        self.assertIn("Waarschuwing kon niet worden verstuurd: geen netwerk", err)
        self.assertEqual(WorkerHeartbeat.objects.get(name="periodic").last_error, "kapot")

    def test_closed_entries_are_reported(self):
        with patch.object(runworker, "auto_close_stale_entries", return_value=2):
            out, _ = self.run_once()
        self.assertIn("2 registratie(s) afgesloten.", out)

    def test_retention_runs_once_per_interval(self):
        with override_settings(PRIVACY_RETENTION_INTERVAL_HOURS=24), \
                patch.object(runworker, "enforce_retention") as retention:
            self.run_once()
            self.assertEqual(retention.call_count, 1)
            first = WorkerHeartbeat.objects.get(name="periodic").last_retention_at
            self.assertIsNotNone(first)
            self.run_once()
            self.assertEqual(retention.call_count, 1, "binnen het interval niet opnieuw")

            WorkerHeartbeat.objects.filter(name="periodic").update(
                last_retention_at=timezone.now() - timedelta(hours=25)
            )
            self.run_once()
            self.assertEqual(retention.call_count, 2)

    def test_a_failing_retention_is_a_worker_error_and_is_retried(self):
        with patch.object(runworker, "enforce_retention", side_effect=RuntimeError("retentie faalt")), \
                patch.object(runworker, "alert_worker"):
            self.run_once()
        heartbeat = WorkerHeartbeat.objects.get(name="periodic")
        self.assertEqual(heartbeat.last_error, "retentie faalt")
        # Niet als gedaan gemarkeerd: de volgende ronde probeert het opnieuw.
        self.assertIsNone(heartbeat.last_retention_at)

    def test_expired_sessions_and_old_rate_limits_are_cleaned(self):
        expired = SessionStore()
        expired.create()
        Session.objects.filter(session_key=expired.session_key).update(
            expire_date=timezone.now() - timedelta(minutes=1)
        )
        current = SessionStore()
        current.create()
        old = RequestRateLimit.objects.create(scope="login", identity_hash="a" * 64, window=1, count=1)
        fresh = RequestRateLimit.objects.create(scope="login", identity_hash="b" * 64, window=1, count=1)
        RequestRateLimit.objects.filter(pk=old.pk).update(updated_at=timezone.now() - timedelta(days=3))

        runworker.cleanup_expired_runtime_state()

        self.assertFalse(Session.objects.filter(session_key=expired.session_key).exists())
        self.assertTrue(Session.objects.filter(session_key=current.session_key).exists())
        self.assertFalse(RequestRateLimit.objects.filter(pk=old.pk).exists())
        self.assertTrue(RequestRateLimit.objects.filter(pk=fresh.pk).exists())


class AuditHeadWebhookTests(TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "checkpoint.json"
        record_event("test.event")

    def tearDown(self):
        self.directory.cleanup()

    def test_the_verified_head_is_also_sent_to_the_head_webhook(self):
        webhook = CapturedWebhook()
        with override_settings(AUDIT_CHECKPOINT_PATH=str(self.path),
                               AUDIT_HEAD_WEBHOOK_URL="https://anker.example/head"), \
                patch.object(runworker.urllib_request, "urlopen", webhook):
            head = runworker.verify_audit_chain()
        newest = AuditEvent.objects.order_by("-sequence").first()
        self.assertEqual(head.sequence, newest.sequence)
        [payload] = webhook.payloads()
        self.assertEqual(payload["service"], "feestbouwers-audit")
        self.assertEqual(payload["sequence"], newest.sequence)
        self.assertEqual(payload["hash"], newest.event_hash)
        self.assertEqual(load_checkpoint(self.path)["sequence"], newest.sequence)

    def test_an_unreachable_head_webhook_does_not_fail_the_check(self):
        with override_settings(AUDIT_CHECKPOINT_PATH=str(self.path),
                               AUDIT_HEAD_WEBHOOK_URL="https://anker.example/head"), \
                patch.object(runworker.urllib_request, "urlopen", CapturedWebhook(fail=True)):
            head = runworker.verify_audit_chain()
        # Het lokale anker schuift gewoon op.
        self.assertEqual(load_checkpoint(self.path)["sequence"], head.sequence)

    def test_an_unwritable_checkpoint_is_reported_as_audit_error(self):
        heartbeat = WorkerHeartbeat.objects.create(name="periodic", last_seen_at=timezone.now())
        blocker = Path(self.directory.name) / "geen-map"
        blocker.write_text("een bestand, geen map")
        err = StringIO()
        with override_settings(AUDIT_CHECKPOINT_PATH=str(blocker / "checkpoint.json")), \
                patch.object(runworker, "alert_worker", side_effect=OSError("webhook weg")):
            error = runworker.run_audit_check(heartbeat, timezone.now(), err)
        self.assertTrue(error)
        heartbeat.refresh_from_db()
        self.assertEqual(heartbeat.audit_error, error)
        self.assertIn("AUDITKETEN GEBROKEN", err.getvalue())
        self.assertIn("Waarschuwing kon niet worden verstuurd: webhook weg", err.getvalue())


class ApplyDbGrantsCommandTests(TestCase):
    def test_without_a_role_the_command_refuses(self):
        with override_settings(DATABASE_APP_ROLE=""), self.assertRaisesMessage(CommandError, "--role"):
            call_command("apply_db_grants")
        self.assertFalse(apply_app_role_grants(""))

    def test_an_unknown_role_is_a_command_error(self):
        with self.assertRaisesMessage(CommandError, "bestaat niet"):
            call_command("apply_db_grants", "--role", "bestaat-niet-" + uuid.uuid4().hex[:6])

    def test_outside_postgresql_the_command_says_so(self):
        with patch("uren.management.commands.apply_db_grants.apply_app_role_grants", return_value=False), \
                self.assertRaisesMessage(CommandError, "Alleen PostgreSQL"):
            call_command("apply_db_grants", "--role", "wat-dan-ook")

    def test_the_role_from_settings_gets_append_only_rights_on_the_audit_table(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cursor.fetchone()[0]:
                self.skipTest("Rollen aanmaken vraagt een superuser in de testdatabase.")
            role = f"fb_cmd_{uuid.uuid4().hex[:8]}"
            cursor.execute(f'CREATE ROLE "{role}" NOLOGIN')
        out = StringIO()
        with override_settings(DATABASE_APP_ROLE=role):
            call_command("apply_db_grants", stdout=out)
        self.assertIn(f"Rechten voor {role} toegepast.", out.getvalue())

        def allowed(table, privilege):
            with connection.cursor() as cursor:
                cursor.execute("SELECT has_table_privilege(%s, %s, %s)", [role, table, privilege])
                return cursor.fetchone()[0]

        self.assertTrue(allowed("uren_auditevent", "INSERT"))
        self.assertFalse(allowed("uren_auditevent", "UPDATE"))
        self.assertFalse(allowed("uren_auditevent", "DELETE"))
        self.assertFalse(allowed("uren_auditevent", "TRUNCATE"))
        self.assertTrue(allowed("uren_auditchainanchor", "SELECT"))
        self.assertFalse(allowed("uren_auditchainanchor", "UPDATE"))
        self.assertFalse(allowed("django_migrations", "INSERT"))
        self.assertTrue(allowed("uren_timeentry", "UPDATE"))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT has_function_privilege(%s, 'uren_prune_audit_prefix(timestamptz)', 'EXECUTE')",
                [role],
            )
            self.assertTrue(cursor.fetchone()[0])


class RouteLoggerTests(TestCase):
    """Gunicorns eigen meldingen; de echte server-test ziet alleen de uitkomst."""

    def setUp(self):
        config = Config()
        config.set("accesslog", "-")
        config.set("errorlog", "-")
        self.logger = RouteLogger(config)
        self.access = []
        self.errors = []

        class Collect(logging.Handler):
            def __init__(self, target):
                super().__init__()
                self.target = target

            def emit(self, record):
                self.target.append(record.getMessage())

        self.logger.access_log.handlers = [Collect(self.access)]
        self.logger.error_log.handlers = [Collect(self.errors)]
        self.logger.error_log.propagate = False
        self.logger.access_log.propagate = False

    def test_access_lines_name_the_route_not_the_url(self):
        class Response:
            status = "403 Forbidden"

        environ = {
            "REQUEST_METHOD": "PROPFIND",
            "PATH_INFO": "/wachtwoord/beheer/GEHEIM-TOKEN/",
            "QUERY_STRING": "token=GEHEIM",
        }
        self.logger.access(Response(), None, environ, timedelta(milliseconds=12))
        [line] = self.access
        self.assertNotIn("GEHEIM", line)
        self.assertIn("method=OTHER", line)
        self.assertIn("route=admin_password_reset_confirm", line)
        self.assertIn("status=403", line)
        self.assertIn("duration=0.012000", line)

    def test_access_logging_can_be_switched_off(self):
        self.logger.cfg.set("accesslog", None)

        class Response:
            status = "200 OK"

        self.logger.access(Response(), None, {"PATH_INFO": "/"}, timedelta(0))
        self.assertEqual(self.access, [])

    def test_request_errors_and_parser_warnings_are_redacted(self):
        self.logger.error("Error handling request /uitnodiging/GEHEIM/")
        self.logger.warning("Invalid request from ip=1.2.3.4: Bad Header: GEHEIM")
        try:
            raise ValueError("GEHEIM")
        except ValueError:
            self.logger.exception("Error handling request /bewijs/qr/?token=GEHEIM")
        self.assertEqual(
            self.errors,
            [
                "Request handling failed; request details redacted",
                "Invalid HTTP request; request details redacted",
                "Request handling failed; request details redacted",
            ],
        )

    def test_other_messages_pass_through_unchanged(self):
        self.logger.error("Worker %s timeout", 7)
        self.logger.warning("Booting worker %s", 8)
        try:
            raise ValueError("los van een request")
        except ValueError:
            self.logger.exception("Shutdown %s", "fout")
        self.assertEqual(self.errors, ["Worker 7 timeout", "Booting worker 8", "Shutdown fout"])

    def test_unknown_paths_and_methods_are_normalised(self):
        self.assertEqual(route_name("/bestaat/niet/GEHEIM/"), "unmatched")
        self.assertEqual(safe_method("BREW"), "OTHER")
        self.assertEqual(safe_method("DELETE"), "DELETE")

    def test_django_error_records_lose_url_and_traceback(self):
        class Request:
            method = "GET"
            path_info = "/uitnodiging/GEHEIM/"

        try:
            raise RuntimeError("/uitnodiging/GEHEIM/")
        except RuntimeError:
            import sys
            record = logging.LogRecord("django.request", logging.ERROR, __file__, 1,
                                       "Internal Server Error: %s", ("/uitnodiging/GEHEIM/",), sys.exc_info())
        record.request = Request()
        record.status_code = 500
        self.assertTrue(RequestLogFilter().filter(record))
        self.assertEqual(record.getMessage(), "method=GET route=invitation_accept status=500 exception=RuntimeError")
        self.assertIsNone(record.exc_info)


class ServerEntrypointTests(TestCase):
    """De module die Gunicorn laadt (Dockerfile-CMD) serveert de app."""

    def test_the_wsgi_application_serves_a_request(self):
        from feestbouwers.wsgi import application

        environ = {}
        setup_testing_defaults(environ)
        environ["PATH_INFO"] = "/manifest.webmanifest"
        started = {}

        def start_response(status, headers, exc_info=None):
            started["status"] = status
            started["headers"] = dict(headers)

        # Zoals de testclient: de verbinding binnen de testtransactie mag de
        # handler niet sluiten.
        request_started.disconnect(close_old_connections)
        request_finished.disconnect(close_old_connections)
        try:
            response = application(environ, start_response)
            body = b"".join(response)
            response.close()
        finally:
            request_started.connect(close_old_connections)
            request_finished.connect(close_old_connections)
        self.assertEqual(started["status"], "200 OK")
        self.assertEqual(json.loads(body)["start_url"], "/")
        # De volledige middlewareketen loopt mee, niet alleen de view.
        self.assertIn("Content-Security-Policy", started["headers"])


@override_settings(ANDROID_APP_FINGERPRINTS=["AB:CD:EF"])
class AsgiEntrypointTests(SimpleTestCase):
    """De ASGI-ingang (ASGI_APPLICATION) serveert de app ook.

    Een route zonder database: SimpleTestCase laat een databasevraag vanuit
    de serverthread meteen falen in plaats van een verbinding achter te laten.
    """

    def test_the_asgi_application_serves_a_request(self):
        from feestbouwers.asgi import application

        async def fetch():
            communicator = ApplicationCommunicator(application, {
                "type": "http", "method": "GET", "path": "/.well-known/assetlinks.json",
                "headers": [(b"host", b"testserver")], "query_string": b"",
                "scheme": "http", "server": ("testserver", 80),
            })
            await communicator.send_input({"type": "http.request", "body": b""})
            start = await communicator.receive_output(5)
            body = await communicator.receive_output(5)
            await communicator.wait(5)
            return start, body

        start, body = async_to_sync(fetch)()
        self.assertEqual(start["status"], 200)
        links = json.loads(body["body"])
        self.assertEqual(links[0]["target"]["sha256_cert_fingerprints"], ["AB:CD:EF"])
