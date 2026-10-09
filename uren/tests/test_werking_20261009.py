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
