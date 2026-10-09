"""De beheercommando's die containers starten en bewaken.

``healthcheck`` beslist of Docker een container herstart; ``ensure_initial_admin``
draait bij elke start van web; ``generate_vapid_key`` schrijft een geheim weg.
Hun weigerpaden zie je pas als ze ertoe doen.
"""

import json
import os
import stat
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from uren.management.commands.healthcheck import _health_host
from uren.models import AuditEvent, User


class FakeHealthServer:
    """Een echte HTTP-server op een vrije poort die antwoordt wat de test wil."""

    def __init__(self, status, body):
        outer = self
        self.requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - naam komt van BaseHTTPRequestHandler
                outer.requests.append((self.path, dict(self.headers)))
                payload = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def check_web(port, *extra):
    out = StringIO()
    call_command("healthcheck", "--target", "web", "--port", str(port), "--timeout", "3", *extra, stdout=out)
    return out.getvalue()


@override_settings(ALLOWED_HOSTS=["feestbouwers.example", "localhost"])
class WebHealthcheckTests(SimpleTestCase):
    def test_a_healthy_web_service_passes_and_is_asked_as_https_for_the_real_host(self):
        with patch.dict(os.environ, {"HEALTHCHECK_HOST": ""}), \
                FakeHealthServer(200, {"status": "ok", "database": "ok", "worker": "ok"}) as server:
            self.assertIn("web ok (status=ok)", check_web(server.port, "--require-worker"))
        path, headers = server.requests[0]
        self.assertEqual(path, "/healthz")
        self.assertEqual(headers["Host"], "feestbouwers.example")
        self.assertEqual(headers["X-Forwarded-Proto"], "https")

    def test_a_stale_worker_only_fails_when_asked_for(self):
        body = {"status": "degraded", "database": "ok", "worker": "stale"}
        with FakeHealthServer(503, body) as server:
            self.assertIn("degraded", check_web(server.port))
            with self.assertRaisesMessage(CommandError, "worker is niet gezond"):
                check_web(server.port, "--require-worker")

    def test_an_unexpected_status_fails(self):
        with FakeHealthServer(302, {"database": "ok"}) as server, \
                self.assertRaisesMessage(CommandError, "Onverwachte status: HTTP 302"):
            check_web(server.port)

    def test_an_error_page_without_json_counts_as_unhealthy(self):
        with FakeHealthServer(500, b"<html>Server Error</html>") as server, \
                self.assertRaisesMessage(CommandError, "Ongezonde status: HTTP 500"):
            check_web(server.port)

    def test_a_garbled_success_response_fails(self):
        with FakeHealthServer(200, b"{niet json") as server, \
                self.assertRaisesMessage(CommandError, "niet bereikbaar"):
            check_web(server.port)

    def test_the_host_falls_back_when_only_a_wildcard_is_allowed(self):
        with override_settings(ALLOWED_HOSTS=["*"]):
            self.assertEqual(_health_host(), "127.0.0.1")
        with override_settings(ALLOWED_HOSTS=["*", "app.example"]):
            self.assertEqual(_health_host(), "app.example")


class InitialAdminRefusalTests(TestCase):
    base = {
        "INITIAL_ADMIN_USERNAME": "eersteadmin",
        "INITIAL_ADMIN_FULL_NAME": "Eerste Admin",
        "INITIAL_ADMIN_PASSWORD": "Sterk-bootstrap-wachtwoord-42",
        "INITIAL_ADMIN_PASSWORD_FILE": "",
        "INITIAL_ADMIN_EMAIL": "",
    }

    def run_bootstrap(self, **changes):
        out = StringIO()
        with patch.dict(os.environ, {**self.base, **changes}):
            call_command("ensure_initial_admin", stdout=out)
        return out.getvalue()

    def test_a_short_password_or_missing_name_creates_nothing(self):
        with self.assertRaisesMessage(CommandError, "minimaal 12 tekens"):
            self.run_bootstrap(INITIAL_ADMIN_PASSWORD="kort-11-tkn")
        with self.assertRaisesMessage(CommandError, "INITIAL_ADMIN_FULL_NAME"):
            self.run_bootstrap(INITIAL_ADMIN_FULL_NAME="  ")
        self.assertFalse(User.objects.exists())

    def test_the_password_can_come_from_a_file_and_a_missing_file_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesMessage(CommandError, "is verplicht"):
                self.run_bootstrap(INITIAL_ADMIN_PASSWORD="",
                                   INITIAL_ADMIN_PASSWORD_FILE=str(Path(directory) / "bestaat-niet"))
            secret = Path(directory) / "initial_admin_password"
            secret.write_text("Wachtwoord-uit-een-bestand-2026\n")
            self.run_bootstrap(INITIAL_ADMIN_PASSWORD="", INITIAL_ADMIN_PASSWORD_FILE=str(secret))
        admin = User.objects.get(username="eersteadmin")
        self.assertTrue(admin.check_password("Wachtwoord-uit-een-bestand-2026"))
        self.assertIsNone(admin.email)
        self.assertTrue(AuditEvent.objects.filter(action="account.initial_admin_created").exists())

    def test_an_existing_inactive_account_with_that_name_is_left_alone(self):
        existing = User.objects.create_user(username="eersteadmin", password="Oud-wachtwoord-123",
                                            full_name="Oud Account", status=User.Status.BLOCKED, is_active=False)
        output = self.run_bootstrap()
        self.assertIn("bestaat al; niets gewijzigd", output)
        existing.refresh_from_db()
        self.assertFalse(existing.is_admin)
        self.assertTrue(existing.check_password("Oud-wachtwoord-123"))


class VapidKeyCommandTests(SimpleTestCase):
    def test_without_output_the_key_is_printed_with_a_warning(self):
        out = StringIO()
        call_command("generate_vapid_key", stdout=out)
        self.assertIn("-----BEGIN PRIVATE KEY-----", out.getvalue())
        self.assertIn("Bewaar deze sleutel als secret", out.getvalue())

    def test_an_existing_key_is_only_replaced_with_force(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "vapid.pem"
            target.write_text("bestaande sleutel")
            with self.assertRaisesMessage(CommandError, "--force"):
                call_command("generate_vapid_key", "--output", str(target), stdout=StringIO())
            self.assertEqual(target.read_text(), "bestaande sleutel")
            call_command("generate_vapid_key", "--output", str(target), "--force", stdout=StringIO())
            self.assertIn("PRIVATE KEY", target.read_text())
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)


class EnforceRetentionCommandTests(TestCase):
    def test_the_command_reports_what_it_removed(self):
        out = StringIO()
        call_command("enforce_retention", stdout=out)
        self.assertIn("Bewaartermijn toegepast: 0 urenregistratie(s)", out.getvalue())


class LightHealthProbeTests(SimpleTestCase):
    """W-FB-15: de containerhealthcheck laadt geen Django meer."""

    def test_the_probe_module_does_not_import_django(self):
        import subprocess
        import sys
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        result = subprocess.run(
            [sys.executable, "-c",
             "import sys, feestbouwers.healthprobe; sys.exit(1 if 'django' in sys.modules else 0)"],
            cwd=root, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_probe_passes_and_fails_like_the_command(self):
        from feestbouwers.healthprobe import ProbeError, probe

        with patch.dict(os.environ, {"HEALTHCHECK_HOST": "", "ALLOWED_HOSTS": "*,feestbouwers.example"}), \
                FakeHealthServer(503, {"status": "degraded", "database": "ok", "worker": "stale"}) as server:
            self.assertIn("web ok", probe(server.port, 3))
        self.assertEqual(server.requests[0][1]["Host"], "feestbouwers.example")
        with FakeHealthServer(500, {"database": "error"}) as server, self.assertRaises(ProbeError):
            probe(server.port, 3)

    def test_compose_uses_the_light_probe_for_web(self):
        from pathlib import Path

        compose = (Path(__file__).resolve().parents[2] / "compose.yaml").read_text()
        self.assertIn('test: ["CMD", "python", "-m", "feestbouwers.healthprobe"]', compose)
