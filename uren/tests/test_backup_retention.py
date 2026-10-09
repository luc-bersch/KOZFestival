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


PRUNE = SCRIPT.with_name("backup_prune.py")


class BackupAgeRetentionTests(SimpleTestCase):
    """W-FB-11: "30 back-ups" was door extra uitrolback-ups maar 21 dagen."""

    def make(self, path, stamps):
        for stamp in stamps:
            name = f"feestbouwers-{stamp}.sql.gz.enc"
            (path / name).write_bytes(b"x")
            (path / f"{name}.sha256").write_text("checksum")

    def run_prune(self, directory, count, days):
        return subprocess.run(
            [sys.executable, PRUNE, directory, str(count), str(days), "feestbouwers"],
            check=False, capture_output=True, text=True,
        )

    def kept(self, path):
        return sorted(item.name[13:29] for item in path.glob("*.sql.gz.enc"))

    def test_young_backups_stay_even_beyond_the_count(self):
        from datetime import UTC, datetime, timedelta

        now = datetime.now(UTC)
        recent = [(now - timedelta(hours=hours)).strftime("%Y%m%dT%H%M%SZ") for hours in range(0, 60, 2)]
        old = [(now - timedelta(days=days)).strftime("%Y%m%dT%H%M%SZ") for days in (40, 50, 60)]
        with TemporaryDirectory() as directory:
            path = Path(directory)
            self.make(path, recent + old)
            result = self.run_prune(path, 5, 30)
            self.assertEqual(result.returncode, 0, result.stderr)
            # Alle dertig van de laatste 60 uur blijven; de drie oude gaan weg.
            self.assertEqual(self.kept(path), sorted(recent))
            self.assertEqual(len(list(path.glob("*.sha256"))), len(recent))

    def test_after_a_long_silence_the_newest_count_stays(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            self.make(path, [f"202001{day:02d}T010203Z" for day in range(1, 11)])
            result = self.run_prune(path, 3, 30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.kept(path), ["20200108T010203Z", "20200109T010203Z", "20200110T010203Z"])

    def test_zero_days_is_count_only_and_zero_count_keeps_everything(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            self.make(path, [f"202001{day:02d}T010203Z" for day in range(1, 6)])
            self.run_prune(path, 0, 30)
            self.assertEqual(len(self.kept(path)), 5)
            self.run_prune(path, 2, 0)
            self.assertEqual(self.kept(path), ["20200104T010203Z", "20200105T010203Z"])

    def test_invalid_days_are_refused(self):
        with TemporaryDirectory() as directory:
            result = self.run_prune(directory, 3, "-1")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("BACKUP_RETENTION_DAYS", result.stderr)


class BackupDiskSpaceTests(SimpleTestCase):
    """W-FB-12: een back-up vroeg dubbele vrije ruimte, en opruimen kwam te laat."""

    ROOT = Path(__file__).resolve().parents[2]

    def run_backup(self, work, dump_body, **extra):
        import os

        target = work / "backups"
        target.mkdir(exist_ok=True)
        key = work / "key"
        key.write_text("42" * 32)
        fake = work / "bin" / "pg_dump"
        fake.parent.mkdir(exist_ok=True)
        fake.write_text(dump_body)
        fake.chmod(0o700)
        env = {
            **os.environ,
            "PATH": f"{work / 'bin'}:{os.environ['PATH']}",
            "BACKUP_DATA_PATH": str(target),
            "BACKUP_ENCRYPTION_KEY_FILE": str(key),
            "POSTGRES_PASSWORD_FILE": str(key),
            "BACKUP_REMOTE_ENABLED": "0",
            "BACKUP_RETENTION_COUNT": "2",
            "BACKUP_RETENTION_DAYS": "30",
            **extra,
        }
        result = subprocess.run(
            ["/bin/bash", str(self.ROOT / "scripts" / "container_backup.sh")],
            env=env, cwd=self.ROOT, capture_output=True, text=True, timeout=60,
        )
        return result, target

    def test_superfluous_backups_go_before_the_new_one_is_made(self):
        """Ook als de nieuwe back-up mislukt, is de overbodige ruimte vrij."""
        with TemporaryDirectory() as directory:
            work = Path(directory)
            target = work / "backups"
            target.mkdir()
            for day in range(1, 6):
                (target / f"feestbouwers-202001{day:02d}T010203Z.sql.gz.enc").write_bytes(b"x")
            result, target = self.run_backup(work, "#!/bin/bash\nexit 17\n")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Back-up mislukt", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(
                sorted(item.name for item in target.iterdir() if not item.name.startswith(".")),
                ["feestbouwers-20200104T010203Z.sql.gz.enc", "feestbouwers-20200105T010203Z.sql.gz.enc"],
            )

    def test_no_unencrypted_intermediate_file_is_written(self):
        """De dump gaat in één stroom naar het versleutelde bestand."""
        with TemporaryDirectory() as directory:
            work = Path(directory)
            # De nep-pg_dump kijkt halverwege of er een onversleuteld
            # tussenbestand staat, en faalt de back-up als dat zo is.
            body = (
                "#!/bin/bash\n"
                "echo 'CREATE TABLE t (n int);'\n"
                "sleep 0.3\n"
                f"if ls '{work}/backups/'*.sql.gz.partial >/dev/null 2>&1; then exit 99; fi\n"
                "echo 'INSERT INTO t VALUES (1);'\n"
            )
            result, target = self.run_backup(work, body)
            self.assertEqual(result.returncode, 0, result.stderr)
            encrypted = list(target.glob("*.sql.gz.enc"))
            self.assertEqual(len(encrypted), 1)
            self.assertFalse(list(target.glob("*.partial*")))
