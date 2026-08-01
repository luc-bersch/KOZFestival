import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backup_retention.py"


class BackupRetentionTests(SimpleTestCase):
    def run_retention(self, directory, count, prefix="feestbouwers"):
        return subprocess.run(
            [sys.executable, SCRIPT, directory, str(count), prefix],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_keeps_newest_backups_and_removes_matching_checksums(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            names = [
                f"feestbouwers-2026070{day}T010203Z.sql.gz.enc"
                for day in range(1, 6)
            ]
            for name in names:
                (path / name).write_bytes(name.encode())
                (path / f"{name}.sha256").write_text("checksum")
            unrelated = path / "feestbouwers-nfc-previous.apk"
            unrelated.write_bytes(b"apk")
            partial = path / f"{names[0]}.partial"
            partial.write_bytes(b"partial")

            result = self.run_retention(path, 2)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                sorted(item.name for item in path.glob("*.sql.gz.enc")),
                names[-2:],
            )
            self.assertFalse((path / f"{names[0]}.sha256").exists())
            self.assertTrue((path / f"{names[-1]}.sha256").exists())
            self.assertTrue(unrelated.exists())
            self.assertTrue(partial.exists())

    def test_other_projects_backups_are_left_alone(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            for day in range(1, 4):
                (path / f"feestbouwers-2026070{day}T010203Z.sql.gz.enc").write_bytes(b"x")
            foreign = path / "stemspel-20260701T010203Z.tar.gz.enc"
            foreign.write_bytes(b"x")

            result = self.run_retention(path, 1)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(list(path.glob("feestbouwers-*.sql.gz.enc"))), 1)
            self.assertTrue(foreign.exists())

    def test_zero_keeps_every_backup(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            backup = path / "feestbouwers-20260701T010203Z.sql.gz"
            backup.write_bytes(b"backup")

            result = self.run_retention(path, 0)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(backup.exists())

    def test_invalid_count_fails_without_deleting(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            backup = path / "feestbouwers-20260701T010203Z.sql.gz.enc"
            backup.write_bytes(b"backup")

            result = self.run_retention(path, -1)

            self.assertEqual(result.returncode, 1)
            self.assertTrue(backup.exists())
