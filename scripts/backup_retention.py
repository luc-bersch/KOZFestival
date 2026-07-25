#!/usr/bin/env python3
"""Remove old FeestBouwers database backups while preserving unrelated files."""

import re
import sys
from pathlib import Path


BACKUP_NAME = re.compile(r"^feestbouwers-\d{8}T\d{6}Z\.sql\.gz(?:\.enc)?$")


def retention_count(value):
    try:
        count = int(value)
    except ValueError as exc:
        raise SystemExit("BACKUP_RETENTION_COUNT moet een geheel getal zijn.") from exc
    if count < 0:
        raise SystemExit("BACKUP_RETENTION_COUNT mag niet negatief zijn.")
    return count


def prune(directory, keep):
    directory = Path(directory)
    if not directory.is_dir():
        raise SystemExit(f"Back-upmap bestaat niet: {directory}")
    if keep == 0:
        print(f"Bewaarlimiet uitgeschakeld voor {directory}.")
        return

    backups = sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and BACKUP_NAME.fullmatch(path.name)
    )
    remove_count = max(0, len(backups) - keep)
    for backup in backups[:remove_count]:
        backup.unlink()
        Path(f"{backup}.sha256").unlink(missing_ok=True)
        print(f"Oude back-up verwijderd: {backup}")

    print(
        f"Bewaarcontrole voltooid voor {directory}: "
        f"{len(backups) - remove_count} back-up(s) bewaard."
    )


def main():
    if len(sys.argv) != 3:
        raise SystemExit(
            "Gebruik: backup_retention.py BACK-UPMAP AANTAL "
            "(0 bewaart onbeperkt)"
        )
    prune(sys.argv[1], retention_count(sys.argv[2]))


if __name__ == "__main__":
    main()
