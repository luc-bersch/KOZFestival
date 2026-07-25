#!/usr/bin/env python3
"""Fail closed when locally verifiable production prerequisites are missing."""

import argparse
import hashlib
import os
import stat
import sys
import time
from pathlib import Path


def read_env(path):
    values = {}
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def resolve_path(value, base):
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as incoming:
        while chunk := incoming.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def run(
    env_file,
    restore_max_age_days,
    require_distinct_device=True,
    values=None,
):
    if values is None:
        env_file = env_file.resolve(strict=True)
        values = read_env(env_file)
        base = env_file.parent
    else:
        base = Path.cwd()
    errors = []

    for key in ("PRIVACY_CONTACT_NAME", "PRIVACY_CONTACT_EMAIL"):
        if not values.get(key, "").strip():
            errors.append(f"{key} is niet ingevuld.")
    for key in ("PRIVACY_HOURS_RETENTION_YEARS", "PRIVACY_AUDIT_RETENTION_YEARS"):
        try:
            valid = int(values.get(key, "0")) >= 1
        except ValueError:
            valid = False
        if not valid:
            errors.append(f"{key} moet minimaal 1 zijn.")

    if values.get("BACKUP_REMOTE_ENABLED") != "1":
        errors.append("BACKUP_REMOTE_ENABLED moet voor productie 1 zijn.")
    local_path = resolve_path(values.get("BACKUP_DATA_PATH", "./backups"), base)
    remote_value = values.get("BACKUP_REMOTE_PATH", "")
    remote_path = resolve_path(remote_value, base) if remote_value else None
    if not local_path.is_dir():
        errors.append(f"Lokale back-upmap ontbreekt: {local_path}")
    if remote_path is None or not remote_path.is_dir():
        errors.append("De tweede back-uplocatie bestaat niet.")
    elif (
        require_distinct_device
        and local_path.is_dir()
        and local_path.stat().st_dev == remote_path.stat().st_dev
    ):
        errors.append("De tweede back-uplocatie staat op hetzelfde opslagapparaat.")

    plaintext = sorted(local_path.glob("feestbouwers-*.sql.gz")) if local_path.is_dir() else []
    if plaintext:
        errors.append(
            f"{len(plaintext)} onversleutelde databaseback-up(s) aangetroffen."
        )

    encrypted = (
        sorted(local_path.glob("feestbouwers-*.sql.gz.enc"))
        if local_path.is_dir()
        else []
    )
    if not encrypted:
        errors.append("Er is geen versleutelde databaseback-up.")
    else:
        newest = encrypted[-1]
        checksum_file = newest.with_suffix(newest.suffix + ".sha256")
        if not checksum_file.is_file():
            errors.append(f"Checksum ontbreekt voor {newest.name}.")
        else:
            expected = checksum_file.read_text().split(maxsplit=1)[0].lower()
            if expected != sha256(newest):
                errors.append(f"Checksum is ongeldig voor {newest.name}.")
        if remote_path and remote_path.is_dir():
            remote_copy = remote_path / newest.name
            remote_checksum = remote_path / checksum_file.name
            if not remote_copy.is_file() or not remote_checksum.is_file():
                errors.append("De nieuwste back-up ontbreekt op de tweede opslag.")
            elif sha256(remote_copy) != sha256(newest):
                errors.append("De tweede back-upkopie wijkt af van het origineel.")

    if local_path.is_dir():
        for file_path in local_path.iterdir():
            if file_path.is_file() and (
                ".sql.gz" in file_path.name
                or file_path.name.startswith(".last-")
            ):
                if stat.S_IMODE(file_path.stat().st_mode) & 0o077:
                    errors.append(f"Bestandsrechten zijn te ruim: {file_path.name}")

    restore_marker = local_path / ".last-restore-success"
    if not restore_marker.is_file():
        errors.append("Een geslaagde hersteltest is nog niet vastgelegd.")
    elif time.time() - restore_marker.stat().st_mtime > restore_max_age_days * 86400:
        errors.append(
            f"De laatste hersteltest is ouder dan {restore_max_age_days} dagen."
        )

    if not values.get("ALERT_WEBHOOK_URL") and values.get(
        "EXTERNAL_MONITORING_CONFIRMED"
    ) != "1":
        errors.append(
            "Configureer ALERT_WEBHOOK_URL of bevestig externe monitoring met "
            "EXTERNAL_MONITORING_CONFIRMED=1."
        )

    if errors:
        print("Productiecontrole mislukt:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("Productiecontrole geslaagd: configuratie, back-ups en herstelbewijs zijn geldig.")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default=".env", type=Path)
    parser.add_argument(
        "--restore-max-age-days",
        type=int,
        default=90,
    )
    parser.add_argument(
        "--from-environment",
        action="store_true",
        help="Lees configuratie uit procesvariabelen, bijvoorbeeld in de back-upcontainer.",
    )
    options = parser.parse_args()
    values = dict(os.environ) if options.from_environment else None
    return run(
        options.env_file,
        max(1, options.restore_max_age_days),
        values=values,
    )


if __name__ == "__main__":
    raise SystemExit(main())
