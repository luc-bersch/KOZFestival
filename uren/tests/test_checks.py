from django.core.checks import run_checks
from django.test import SimpleTestCase, override_settings


class PrivacySettingsChecksTests(SimpleTestCase):
    @override_settings(PRIVACY_HOURS_RETENTION_YEARS=0)
    def test_invalid_retention_is_rejected(self):
        self.assertTrue(
            any(error.id == "uren.E001" for error in run_checks())
        )
