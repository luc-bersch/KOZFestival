import gzip
import importlib.util
import os
import tempfile
from pathlib import Path

from django.test import SimpleTestCase


SCRIPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "scripts"
    / "migrate_legacy_backups.py"
)
spec = importlib.util.spec_from_file_location("migrate_legacy_backups", SCRIPT_PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class LegacyBackupMigrationTests(SimpleTestCase):
    def test_plaintext_is_replaced_only_after_verified_encryption(self):
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            source = directory / "feestbouwers-20260101T000000Z.sql.gz"
            with gzip.open(source, "wb") as compressed:
                compressed.write(b"CREATE TABLE gecontroleerd (id integer);")
            key_file = directory / "key"
            key_file.write_bytes(os.urandom(32))

            count = module.migrate(directory, key_file)

            encrypted = source.with_suffix(".gz.enc")
            self.assertEqual(count, 1)
            self.assertFalse(source.exists())
            self.assertTrue(encrypted.exists())
            self.assertTrue(encrypted.with_suffix(".enc.sha256").exists())
            self.assertEqual(encrypted.stat().st_mode & 0o777, 0o600)
