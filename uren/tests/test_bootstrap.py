from unittest.mock import patch
from django.core.management.base import CommandError
from django.core.management import call_command
from django.test import TestCase
from uren.models import User


class InitialAdminBootstrapTests(TestCase):
    def test_bootstrap_creates_admin_once_without_reset_on_restart(self):
        environment = {
            "INITIAL_ADMIN_USERNAME": "eersteadmin",
            "INITIAL_ADMIN_FULL_NAME": "Eerste Admin",
            "INITIAL_ADMIN_EMAIL": "admin@example.nl",
            "INITIAL_ADMIN_PASSWORD": "Sterk-bootstrap-wachtwoord-42",
            "INITIAL_ADMIN_PASSWORD_FILE": "",
        }
        with patch.dict("os.environ", environment, clear=False):
            call_command("ensure_initial_admin", verbosity=0)
            admin = User.objects.get(username="eersteadmin")
            original_hash = admin.password
            self.assertTrue(admin.is_admin)
            self.assertTrue(admin.is_superuser)
            self.assertEqual(admin.status, User.Status.ACTIVE)

            environment["INITIAL_ADMIN_PASSWORD"] = "Ander-wachtwoord-dat-niet-mag"
            with patch.dict("os.environ", environment, clear=False):
                call_command("ensure_initial_admin", verbosity=0)

        admin.refresh_from_db()
        self.assertEqual(admin.password, original_hash)
        self.assertTrue(admin.check_password("Sterk-bootstrap-wachtwoord-42"))

    def test_bootstrap_without_username_is_a_noop(self):
        with patch.dict("os.environ", {"INITIAL_ADMIN_USERNAME": ""}, clear=False):
            call_command("ensure_initial_admin", verbosity=0)
        self.assertFalse(User.objects.exists())

    def test_bootstrap_reports_an_unreadable_password_file(self):
        environment = {
            "INITIAL_ADMIN_USERNAME": "eersteadmin",
            "INITIAL_ADMIN_FULL_NAME": "Eerste Admin",
            "INITIAL_ADMIN_PASSWORD": "",
            "INITIAL_ADMIN_PASSWORD_FILE": "/run/secrets/initial_admin_password",
        }
        with (
            patch.dict("os.environ", environment, clear=False),
            patch("pathlib.Path.is_file", return_value=True),
            patch(
                "pathlib.Path.read_text",
                side_effect=PermissionError(13, "Permission denied"),
            ),
        ):
            with self.assertRaisesMessage(
                CommandError, "kan niet worden gelezen: Permission denied"
            ):
                call_command("ensure_initial_admin", verbosity=0)
