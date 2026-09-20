#!/usr/bin/env python3
"""Fetch the two official, hash-pinned ISO schemas at build/setup time.

Runtime validation and tests never fetch a schema. Run this explicitly with a
destination directory when preparing an offline test environment.
"""

import hashlib
import sys
from pathlib import Path
from urllib.request import urlopen


SCHEMAS = {
    "pain.001.001.03": "6bb5c6f24250ab807f31f6164142bafd6d43bad8d162a926e258ff4c11e128af",
    "pain.001.001.09": "de038b373e47b0077b1832ddd81f4b2f1eb25d35721f62da1e38b7f5a09fda24",
}
BASE = "https://www.iso20022.org/sites/default/files/documents/messages/pain/schemas/"


def main(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for name, digest in SCHEMAS.items():
        with urlopen(f"{BASE}{name}.xsd", timeout=30) as response:  # noqa: S310
            content = response.read(1_000_001)
        if hashlib.sha256(content).hexdigest() != digest:
            raise SystemExit(f"Official schema checksum mismatch: {name}")
        (directory / f"{name}.xsd").write_bytes(content)
        print(f"Verified {name}: {digest}")


if __name__ == "__main__":
    main(sys.argv[1])
