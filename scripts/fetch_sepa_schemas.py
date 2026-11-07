#!/usr/bin/env python3
"""Check the two official ISO 20022 schemas that ship with the repository.

The schemas live in ``uren/schemas`` (O-13). A build no longer depends on
iso20022.org being reachable: it only checks the pinned SHA-256 of each file.

    python scripts/fetch_sepa_schemas.py               # check uren/schemas
    python scripts/fetch_sepa_schemas.py DIR           # check, then copy to DIR
    python scripts/fetch_sepa_schemas.py --download DIR  # fetch from ISO, check

``--download`` is only for refreshing the copies in the repository. A file with
a different checksum is refused either way.
"""

import hashlib
import sys
from pathlib import Path


SCHEMAS = {
    "pain.001.001.03": "6bb5c6f24250ab807f31f6164142bafd6d43bad8d162a926e258ff4c11e128af",
    "pain.001.001.09": "de038b373e47b0077b1832ddd81f4b2f1eb25d35721f62da1e38b7f5a09fda24",
}
BASE = "https://www.iso20022.org/sites/default/files/documents/messages/pain/schemas/"
SHIPPED = Path(__file__).resolve().parent.parent / "uren" / "schemas"


def _checked(name, content):
    if hashlib.sha256(content).hexdigest() != SCHEMAS[name]:
        raise SystemExit(f"Official schema checksum mismatch: {name}")
    return content


def _download(name):
    from urllib.request import urlopen

    with urlopen(f"{BASE}{name}.xsd", timeout=30) as response:  # noqa: S310
        return response.read(1_000_001)


def main(argv):
    download = "--download" in argv
    args = [arg for arg in argv if arg != "--download"]
    target = Path(args[0]) if args else SHIPPED
    for name, digest in SCHEMAS.items():
        if download:
            content = _checked(name, _download(name))
        else:
            source = SHIPPED / f"{name}.xsd"
            if not source.is_file():
                raise SystemExit(f"Missing schema {source}; run with --download to fetch it.")
            content = _checked(name, source.read_bytes())
        destination = target / f"{name}.xsd"
        if destination.resolve() != (SHIPPED / f"{name}.xsd").resolve() or download:
            target.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        print(f"Verified {name}: {digest}")


if __name__ == "__main__":
    main(sys.argv[1:])
