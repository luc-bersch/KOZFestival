import hashlib
import importlib.util
import os
import tempfile
from pathlib import Path

from django.test import SimpleTestCase


SCRIPT_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "production_preflight.py"
)
spec = importlib.util.spec_from_file_location("production_preflight", SCRIPT_PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ProductionPreflightTests(SimpleTestCase):
    def test_complete_configuration_passes(self):
        with tempfile.TemporaryDirectory() as root_name, tempfile.TemporaryDirectory(
            dir="/tmp"
        ) as remote_name:
            root = Path(root_name)
            remote = Path(remote_name)
            backups = root / "backups"
            backups.mkdir()
            encrypted = backups / "feestbouwers-20260101T000000Z.sql.gz.enc"
            encrypted.write_bytes(b"encrypted")
            digest = hashlib.sha256(encrypted.read_bytes()).hexdigest()
            checksum = encrypted.with_suffix(".enc.sha256")
            checksum.write_text(f"{digest}  {encrypted.name}\n")
            remote_encrypted = remote / encrypted.name
            remote_encrypted.write_bytes(encrypted.read_bytes())
            (remote / checksum.name).write_text(checksum.read_text())
            marker = backups / ".last-restore-success"
            marker.touch()
            for item in (encrypted, checksum, marker, remote_encrypted, remote / checksum.name):
                os.chmod(item, 0o600)
            env_file = root / ".env"
            env_file.write_text(
                "\n".join(
                    (
                        "PRIVACY_CONTACT_NAME=Organisatie",
                        "PRIVACY_CONTACT_EMAIL=privacy@example.nl",
                        "PRIVACY_HOURS_RETENTION_YEARS=7",
                        "PRIVACY_AUDIT_RETENTION_YEARS=7",
                        "BACKUP_REMOTE_ENABLED=1",
                        "BACKUP_DATA_PATH=./backups",
                        f"BACKUP_REMOTE_PATH={remote}",
                        "EXTERNAL_MONITORING_CONFIRMED=1",
                    )
                )
            )

            self.assertEqual(
                module.run(env_file, 90, require_distinct_device=False),
                0,
            )

    def test_plaintext_and_missing_monitoring_fail(self):
        with tempfile.TemporaryDirectory() as root_name:
            root = Path(root_name)
            backups = root / "backups"
            backups.mkdir()
            (backups / "feestbouwers-20260101T000000Z.sql.gz").write_bytes(b"plain")
            env_file = root / ".env"
            env_file.write_text(
                "\n".join(
                    (
                        "PRIVACY_CONTACT_NAME=Organisatie",
                        "PRIVACY_CONTACT_EMAIL=privacy@example.nl",
                        "PRIVACY_HOURS_RETENTION_YEARS=7",
                        "PRIVACY_AUDIT_RETENTION_YEARS=7",
                        "BACKUP_REMOTE_ENABLED=0",
                        "BACKUP_DATA_PATH=./backups",
                    )
                )
            )

            self.assertEqual(module.run(env_file, 90), 1)
