#!/usr/bin/env python3
"""Encrypt and replace legacy plaintext FeestBouwers database backups."""

import gzip
import hashlib
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backup_crypto import decrypt, encrypt, load_key


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as incoming:
        while chunk := incoming.read(1024 * 1024):
            checksum.update(chunk)
    return checksum.hexdigest()


def validate_gzip(path):
    with gzip.open(path, "rb") as incoming:
        while incoming.read(1024 * 1024):
            pass


def migrate(directory, key_file):
    directory = Path(directory).resolve(strict=True)
    master = load_key(key_file)
    migrated = 0
    for source in sorted(directory.glob("feestbouwers-*.sql.gz")):
        encrypted = source.with_suffix(source.suffix + ".enc")
        temporary_encrypted = encrypted.with_suffix(encrypted.suffix + ".partial")
        with tempfile.NamedTemporaryFile(
            prefix="feestbouwers-verify-",
            suffix=".sql.gz",
        ) as verified:
            verified_path = Path(verified.name)
            if encrypted.exists():
                decrypt(encrypted, verified_path, master)
            else:
                encrypt(source, temporary_encrypted, master)
                os.chmod(temporary_encrypted, 0o600)
                decrypt(temporary_encrypted, verified_path, master)
            validate_gzip(verified_path)
            if digest(source) != digest(verified_path):
                temporary_encrypted.unlink(missing_ok=True)
                raise SystemExit(
                    f"Controle mislukt; plaintext blijft behouden: {source.name}"
                )
        if temporary_encrypted.exists():
            temporary_encrypted.replace(encrypted)
        checksum = encrypted.with_suffix(encrypted.suffix + ".sha256")
        checksum.write_text(f"{digest(encrypted)}  {encrypted.name}\n")
        os.chmod(encrypted, 0o600)
        os.chmod(checksum, 0o600)
        source.unlink()
        source.with_suffix(source.suffix + ".sha256").unlink(missing_ok=True)
        migrated += 1
        print(f"Versleuteld en gecontroleerd: {encrypted.name}")
    return migrated


def main():
    if len(sys.argv) != 3:
        raise SystemExit(
            "Gebruik: migrate_legacy_backups.py BACK-UPMAP SLEUTELBESTAND"
        )
    count = migrate(sys.argv[1], sys.argv[2])
    print(f"{count} plaintext back-up(s) veilig vervangen.")


if __name__ == "__main__":
    main()
