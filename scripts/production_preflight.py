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
    # De back-upmappen zijn 0700 van de back-upgebruiker (uid 10001). Draait
    # deze controle als de repo-eigenaar, dan liep elke glob op een kale
    # PermissionError-traceback: dat leest als een kapot script terwijl er
    # alleen een verkeerde gebruiker aan het werk is. Eén keer vooraf kijken en
    # zeggen wat je wél kunt doen.
    def readable_directory(path, label):
        if path is None or not path.is_dir():
            return False
        if os.access(path, os.R_OK | os.X_OK):
            return True
        errors.append(
            f"{label} {path} is niet leesbaar voor uid {os.getuid()}. Draai deze "
            "controle in de back-upcontainer: docker compose exec backup "
            "python3 /app/scripts/production_preflight.py --from-environment"
        )
        return False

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

    local_readable = readable_directory(local_path, "Lokale back-upmap")
    remote_readable = readable_directory(remote_path, "Tweede back-uplocatie")

    plaintext = sorted(local_path.glob("feestbouwers-*.sql.gz")) if local_readable else []
    if plaintext:
        errors.append(
            f"{len(plaintext)} onversleutelde databaseback-up(s) aangetroffen."
        )

    encrypted = (
        sorted(local_path.glob("feestbouwers-*.sql.gz.enc")) if local_readable else []
    )
    if not local_readable:
        # Zonder toegang tot de map valt er niets over de back-ups te zeggen.
        # De onleesbaarheid staat al als fout genoteerd; hier nog een tweede
        # klacht opschrijven zou de echte oorzaak wegdrukken.
        pass
    elif not encrypted:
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
        if remote_readable:
            remote_copy = remote_path / newest.name
            remote_checksum = remote_path / checksum_file.name
            if not remote_copy.is_file() or not remote_checksum.is_file():
                errors.append("De nieuwste back-up ontbreekt op de tweede opslag.")
            elif sha256(remote_copy) != sha256(newest):
                errors.append("De tweede back-upkopie wijkt af van het origineel.")

    if local_readable:
        for file_path in local_path.iterdir():
            if file_path.is_file() and (
                ".sql.gz" in file_path.name
                or file_path.name.startswith(".last-")
            ):
                if stat.S_IMODE(file_path.stat().st_mode) & 0o077:
                    errors.append(f"Bestandsrechten zijn te ruim: {file_path.name}")

    restore_marker = local_path / ".last-restore-success"
    if not local_readable:
        pass
    elif not restore_marker.is_file():
        errors.append("Een geslaagde hersteltest is nog niet vastgelegd.")
    elif time.time() - restore_marker.stat().st_mtime > restore_max_age_days * 86400:
        errors.append(
            f"De laatste hersteltest is ouder dan {restore_max_age_days} dagen."
        )

    # Off-site kopie (FB-018). Uit is een bewuste keuze die nog openstaat, geen
    # fout; aan betekent dat hij ook écht recent gelukt moet zijn.
    if values.get("BACKUP_OFFSITE_ENABLED") == "1":
        if not values.get("BACKUP_OFFSITE_TARGET", "").strip():
            errors.append("BACKUP_OFFSITE_ENABLED=1 maar BACKUP_OFFSITE_TARGET is leeg.")
        if local_readable:
            offsite_error = local_path / ".offsite-error"
            offsite_marker = local_path / ".last-offsite-success"
            if offsite_error.is_file():
                errors.append(
                    "De laatste off-site kopie is mislukt: "
                    + offsite_error.read_text(errors="replace").strip()[:300]
                )
            elif not offsite_marker.is_file():
                errors.append("Er is nog geen geslaagde off-site kopie.")
            elif time.time() - offsite_marker.stat().st_mtime > 26 * 3600:
                errors.append("De laatste geslaagde off-site kopie is ouder dan 26 uur.")
    elif values.get("BACKUP_OFFSITE_EXTERNAL_CONFIRMED") == "1":
        # De beheerder kopieert de back-upmap zelf naar buiten deze host
        # (bijvoorbeeld een nachtelijke job naar Backblaze). Die controleert
        # de app niet; de melding verdwijnt alleen.
        print("Off-site kopie: buiten de app geregeld (BACKUP_OFFSITE_EXTERNAL_CONFIRMED=1).")
    else:
        print(
            "Let op: er is geen off-site kopie ingesteld (BACKUP_OFFSITE_ENABLED). "
            "Beide back-upkopieën staan op deze host. Kopieer je ze zelf naar "
            "buiten deze host, zet dan BACKUP_OFFSITE_EXTERNAL_CONFIRMED=1."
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
