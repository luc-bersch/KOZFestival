#!/usr/bin/env python3
"""Bewaar back-ups op leeftijd én aantal (W-FB-11).

``backup_retention.py`` bewaart de nieuwste N back-ups. Elke uitrol en elke
herstart van de back-upcontainer maakt er direct een extra, dus "30 back-ups"
was in productie maar 21 dagen: op 8 oktober 2026 alleen al zes stuks.

Dit script bewaart een back-up als hij bij de nieuwste ``AANTAL`` hoort **of**
jonger is dan ``DAGEN``. Zo is 30 dagen echt 30 dagen, ook na een drukke
uitroldag, en blijven er na een lange stilte (geen back-ups meer) altijd de
laatste ``AANTAL`` staan. ``AANTAL`` 0 schakelt opruimen helemaal uit, zoals
bij ``backup_retention.py``; ``DAGEN`` 0 valt terug op alleen het aantal.

De leeftijd komt uit de UTC-tijdstempel in de bestandsnaam, niet uit mtime:
een teruggezette of gekopieerde back-up houdt zo zijn echte datum.

Bewust een eigen bestand: ``backup_retention.py`` is byte-identiek gedeeld met
Stemspel en wordt hier ongewijzigd hergebruikt voor het naamformaat.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backup_retention import backup_pattern, retention_count  # noqa: E402


def _days(value):
    try:
        days = int(value)
    except ValueError as exc:
        raise SystemExit("BACKUP_RETENTION_DAYS moet een geheel getal zijn.") from exc
    if days < 0:
        raise SystemExit("BACKUP_RETENTION_DAYS mag niet negatief zijn.")
    return days


def _timestamp(path, prefix):
    stamp = path.name[len(prefix) + 1:len(prefix) + 17]
    return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def prune(directory, keep, days, prefix, now=None):
    directory = Path(directory)
    if not directory.is_dir():
        raise SystemExit(f"Back-upmap bestaat niet: {directory}")
    if keep == 0:
        print(f"Bewaarlimiet uitgeschakeld voor {directory}.")
        return []
    now = now or datetime.now(UTC)
    pattern = backup_pattern(prefix)
    backups = sorted(
        (path for path in directory.iterdir() if path.is_file() and pattern.fullmatch(path.name)),
        reverse=True,
    )
    cutoff = now - timedelta(days=days) if days else None
    removed = []
    for index, backup in enumerate(backups):
        if index < keep:
            continue
        if cutoff is not None and _timestamp(backup, prefix) >= cutoff:
            continue
        backup.unlink()
        Path(f"{backup}.sha256").unlink(missing_ok=True)
        removed.append(backup)
        print(f"Oude back-up verwijderd: {backup}")
    window = f" of jonger dan {days} dagen" if days else ""
    print(
        f"Bewaarcontrole voltooid voor {directory}: {len(backups) - len(removed)} "
        f"back-up(s) bewaard (nieuwste {keep}{window})."
    )
    return removed


def main():
    if len(sys.argv) != 5:
        raise SystemExit(
            "Gebruik: backup_prune.py BACK-UPMAP AANTAL DAGEN PREFIX "
            "(AANTAL 0 bewaart onbeperkt, DAGEN 0 kijkt alleen naar het aantal)"
        )
    prune(sys.argv[1], retention_count(sys.argv[2]), _days(sys.argv[3]), sys.argv[4])


if __name__ == "__main__":
    main()
