#!/usr/bin/env python3
"""Ruim oude databaseback-ups op zonder andere bestanden aan te raken.

Gedeeld tussen de Postgres-projecten op deze host (FeestBouwers, Stemspel). De
naamprefix komt daarom van de aanroeper: dit bestand hoort in beide repo's
byte-identiek te zijn, zodat een wijziging niet in één ervan blijft hangen.
"""

import re
import sys
from pathlib import Path


# Alleen de back-upbestanden zelf, nooit het `.sha256`-bestand ernaast: dat gaat
# mee met de back-up waar het bij hoort en telt niet als los te bewaren item.
# De extensies dekken de vormen die op deze host voorkomen: `.sql.gz` (pg_dump),
# `.tar.gz` (dump plus uploads) en `.db.gz` (SQLite), elk optioneel versleuteld.
BACKUP_NAME_TEMPLATE = r"^{prefix}-\d{{8}}T\d{{6}}Z\.(?:sql|tar|db)\.gz(?:\.enc)?$"


def backup_pattern(prefix):
    return re.compile(BACKUP_NAME_TEMPLATE.format(prefix=re.escape(prefix)))


def retention_count(value):
    try:
        count = int(value)
    except ValueError as exc:
        raise SystemExit("BACKUP_RETENTION_COUNT moet een geheel getal zijn.") from exc
    if count < 0:
        raise SystemExit("BACKUP_RETENTION_COUNT mag niet negatief zijn.")
    return count


def prune(directory, keep, prefix):
    directory = Path(directory)
    if not directory.is_dir():
        raise SystemExit(f"Back-upmap bestaat niet: {directory}")
    if keep == 0:
        print(f"Bewaarlimiet uitgeschakeld voor {directory}.")
        return

    pattern = backup_pattern(prefix)
    backups = sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and pattern.fullmatch(path.name)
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
    if len(sys.argv) != 4:
        raise SystemExit(
            "Gebruik: backup_retention.py BACK-UPMAP AANTAL PREFIX "
            "(0 bewaart onbeperkt)"
        )
    prune(sys.argv[1], retention_count(sys.argv[2]), sys.argv[3])


if __name__ == "__main__":
    main()
