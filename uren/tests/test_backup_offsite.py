"""Off-site kopie van de back-up met rclone (FB-018).

De tweede kopie stond op een tweede schijf in dezelfde machine. Deze stap
stuurt het versleutelde bestand naar een bestemming buiten de host; hij staat
uit tot hij is ingesteld. De tests gebruiken een nep-`rclone` die een map als
"remote" gebruikt, en een nep-`pg_dump`, zodat ze zonder netwerk en database
draaien. In een echte container is hetzelfde script tegen rclone's
`local`-backend gedraaid.
"""

import hashlib
import importlib.util
import os
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]

FAKE_RCLONE = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import os, shutil, sys
    from pathlib import Path
    args = sys.argv[1:]
    if args[:1] == ["--config"]:
        args = args[2:]
    base = Path(os.environ["FAKE_REMOTE_DIR"])
    def local(target):
        remote, _, path = target.partition(":")
        if remote != "offsite":
            sys.exit(f"didn't find section {remote!r} in config file")
        return base / path.lstrip("/")
    command, *rest = args
    if command == "copyto":
        if os.environ.get("FAKE_RCLONE_CORRUPT") and not rest[1].endswith(".sha256"):
            local(rest[1]).write_bytes(b"corrupt")
        else:
            shutil.copyfile(rest[0], local(rest[1]))
    elif command == "moveto":
        local(rest[0]).rename(local(rest[1]))
    elif command == "cat":
        sys.stdout.buffer.write(local(rest[0]).read_bytes())
    elif command == "lsf":
        for item in sorted(local(rest[-1]).iterdir()):
            print(item.name)
    elif command == "deletefile":
        local(rest[0]).unlink()
    else:
        sys.exit(f"unsupported {command}")
    """
)


class OffsiteBackupTests(SimpleTestCase):
    def run_backup(self, work, **extra):
        target = work / "backups"
        target.mkdir(exist_ok=True)
        key = work / "key"
        key.write_text("42" * 32)
        for name, body in (("pg_dump", "#!/bin/bash\necho 'CREATE TABLE t (n int);'\n"),
                           ("rclone", FAKE_RCLONE)):
            fake = work / "bin" / name
            fake.parent.mkdir(exist_ok=True)
            fake.write_text(body)
            fake.chmod(0o700)
        config = work / "rclone.conf"
        config.write_text("[offsite]\ntype = local\n")
        env = {
            **os.environ,
            "PATH": f"{work / 'bin'}:{os.environ['PATH']}",
            "BACKUP_DATA_PATH": str(target),
            "BACKUP_ENCRYPTION_KEY_FILE": str(key),
            "POSTGRES_PASSWORD_FILE": str(key),
            "BACKUP_REMOTE_ENABLED": "0",
            "BACKUP_RETENTION_COUNT": "5",
            "BACKUP_OFFSITE_RCLONE_CONFIG": str(config),
            "FAKE_REMOTE_DIR": str(work / "remote"),
            **extra,
        }
        (work / "remote").mkdir(exist_ok=True)
        result = subprocess.run(["/bin/bash", str(ROOT / "scripts" / "container_backup.sh")],
                                env=env, cwd=ROOT, capture_output=True, text=True, timeout=30)
        return result, target, work / "remote"

    def test_off_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            result, target, remote = self.run_backup(Path(directory))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(remote.iterdir()), [])
            self.assertFalse((target / ".last-offsite-success").exists())

    def test_the_encrypted_file_goes_offsite_and_is_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            result, target, remote = self.run_backup(
                Path(directory), BACKUP_OFFSITE_ENABLED="1", BACKUP_OFFSITE_TARGET="offsite:/"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            local = sorted(target.glob("feestbouwers-*.sql.gz.enc"))[-1]
            copy = remote / local.name
            self.assertEqual(copy.read_bytes(), local.read_bytes())
            self.assertTrue((remote / f"{local.name}.sha256").exists())
            self.assertFalse(list(remote.glob("*.partial")))
            self.assertTrue((target / ".last-offsite-success").exists())
            self.assertIn("Off-site kopie gecontroleerd", result.stdout)

    def test_a_failed_offsite_copy_is_loud_but_keeps_the_local_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            for extra in ({"BACKUP_OFFSITE_TARGET": "onbekend:/x"},
                          {"BACKUP_OFFSITE_TARGET": "offsite:/", "FAKE_RCLONE_CORRUPT": "1"},
                          {"BACKUP_OFFSITE_TARGET": ""}):
                with self.subTest(extra=extra):
                    result, target, _ = self.run_backup(Path(directory), BACKUP_OFFSITE_ENABLED="1", **extra)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("OFF-SITE KOPIE MISLUKT", result.stderr)
                    self.assertTrue((target / ".offsite-error").exists())
                    self.assertTrue((target / ".last-success").exists())

    def test_offsite_retention_keeps_the_newest(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for _ in range(3):
                result, _, remote = self.run_backup(work, BACKUP_OFFSITE_ENABLED="1",
                                                    BACKUP_OFFSITE_TARGET="offsite:/",
                                                    BACKUP_OFFSITE_RETENTION_COUNT="2")
                self.assertEqual(result.returncode, 0, result.stderr)
                time.sleep(1.1)
            self.assertEqual(len(list(remote.glob("*.sql.gz.enc"))), 2)
            self.assertEqual(len(list(remote.glob("*.sha256"))), 2)


spec = importlib.util.spec_from_file_location("production_preflight", ROOT / "scripts" / "production_preflight.py")
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)


class OffsitePreflightTests(SimpleTestCase):
    def values(self, backups, **extra):
        return {
            "PRIVACY_CONTACT_NAME": "Organisatie", "PRIVACY_CONTACT_EMAIL": "privacy@example.nl",
            "PRIVACY_HOURS_RETENTION_YEARS": "7", "PRIVACY_AUDIT_RETENTION_YEARS": "7",
            "BACKUP_REMOTE_ENABLED": "1", "BACKUP_DATA_PATH": str(backups),
            "BACKUP_REMOTE_PATH": str(backups.parent / "remote"),
            "EXTERNAL_MONITORING_CONFIRMED": "1", **extra,
        }

    def prepare(self, root):
        backups, remote = root / "backups", root / "remote"
        backups.mkdir()
        remote.mkdir()
        encrypted = backups / "feestbouwers-20260101T000000Z.sql.gz.enc"
        encrypted.write_bytes(b"encrypted")
        checksum = backups / f"{encrypted.name}.sha256"
        checksum.write_text(f"{hashlib.sha256(b'encrypted').hexdigest()}  {encrypted.name}\n")
        (remote / encrypted.name).write_bytes(b"encrypted")
        (remote / checksum.name).write_text(checksum.read_text())
        (backups / ".last-restore-success").touch()
        for item in (*backups.iterdir(), *remote.iterdir()):
            os.chmod(item, 0o600)
        return backups

    def test_enabled_offsite_needs_a_recent_success_and_no_error(self):
        with tempfile.TemporaryDirectory() as directory:
            backups = self.prepare(Path(directory))
            enabled = self.values(backups, BACKUP_OFFSITE_ENABLED="1", BACKUP_OFFSITE_TARGET="offsite:x")
            self.assertEqual(preflight.run(None, 90, require_distinct_device=False, values=enabled), 1)
            marker = backups / ".last-offsite-success"
            marker.touch()
            os.chmod(marker, 0o600)
            self.assertEqual(preflight.run(None, 90, require_distinct_device=False, values=enabled), 0)
            (backups / ".offsite-error").write_text("verbinding geweigerd")
            os.chmod(backups / ".offsite-error", 0o600)
            self.assertEqual(preflight.run(None, 90, require_distinct_device=False, values=enabled), 1)
            (backups / ".offsite-error").unlink()
            old = time.time() - 30 * 3600
            os.utime(marker, (old, old))
            self.assertEqual(preflight.run(None, 90, require_distinct_device=False, values=enabled), 1)

    def test_disabled_offsite_is_a_note_not_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            backups = self.prepare(Path(directory))
            self.assertEqual(
                preflight.run(None, 90, require_distinct_device=False, values=self.values(backups)), 0
            )

    def test_an_external_offsite_copy_silences_the_note(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as directory:
            backups = self.prepare(Path(directory))
            for extra, expected in (({}, "Let op: er is geen off-site kopie"),
                                    ({"BACKUP_OFFSITE_EXTERNAL_CONFIRMED": "1"}, "buiten de app geregeld")):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = preflight.run(None, 90, require_distinct_device=False, values=self.values(backups, **extra))
                self.assertEqual(code, 0)
                self.assertIn(expected, output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                preflight.run(None, 90, require_distinct_device=False,
                              values=self.values(backups, BACKUP_OFFSITE_EXTERNAL_CONFIRMED="1"))
            self.assertNotIn("Let op", output.getvalue())
