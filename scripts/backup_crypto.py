#!/usr/bin/env python3
"""Streaming AES-256-GCM encryption for database backup files."""

import base64
import hashlib
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


MAGIC = b"FBACKUP1"
CHUNK_SIZE = 1024 * 1024


def load_key(filename):
    raw = Path(filename).read_bytes()
    # Try the raw bytes verbatim first: a genuine 32-byte binary key may begin
    # or end with a whitespace byte that ``.strip()`` would silently remove.
    # Only the textual hex/base64 forms are stripped of surrounding whitespace
    # (e.g. a trailing newline from ``openssl rand``).
    text = raw.strip()
    candidates = [raw, text]
    try:
        candidates.append(bytes.fromhex(text.decode()))
    except (ValueError, UnicodeDecodeError):
        pass
    try:
        candidates.append(base64.b64decode(text, validate=True))
    except (ValueError, UnicodeDecodeError):
        pass
    for candidate in candidates:
        if len(candidate) == 32:
            return candidate
    raise SystemExit("De back-upsleutel moet 32 bytes, 64 hextekens of base64 zijn.")


def derived_key(master, salt):
    return hashlib.pbkdf2_hmac("sha256", master, salt, 600_000, dklen=32)


def encrypt(source, target, master):
    salt, nonce = os.urandom(16), os.urandom(12)
    encryptor = Cipher(
        algorithms.AES(derived_key(master, salt)),
        modes.GCM(nonce),
    ).encryptor()
    with open(source, "rb") as incoming, open(target, "wb") as outgoing:
        outgoing.write(MAGIC + salt + nonce)
        while chunk := incoming.read(CHUNK_SIZE):
            outgoing.write(encryptor.update(chunk))
        outgoing.write(encryptor.finalize())
        outgoing.write(encryptor.tag)


def decrypt(source, target, master):
    size = Path(source).stat().st_size
    header_size = len(MAGIC) + 16 + 12
    if size < header_size + 16:
        raise SystemExit("Het versleutelde back-upbestand is te kort.")
    with open(source, "rb") as incoming:
        if incoming.read(len(MAGIC)) != MAGIC:
            raise SystemExit("Dit is geen FeestBouwers-back-upbestand.")
        salt, nonce = incoming.read(16), incoming.read(12)
        incoming.seek(-16, os.SEEK_END)
        tag = incoming.read(16)
        incoming.seek(header_size)
        remaining = size - header_size - 16
        decryptor = Cipher(
            algorithms.AES(derived_key(master, salt)),
            modes.GCM(nonce, tag),
        ).decryptor()
        with open(target, "wb") as outgoing:
            while remaining:
                chunk = incoming.read(min(CHUNK_SIZE, remaining))
                if not chunk:
                    raise SystemExit("De versleutelde back-up is onvolledig.")
                outgoing.write(decryptor.update(chunk))
                remaining -= len(chunk)
            outgoing.write(decryptor.finalize())


def main():
    if len(sys.argv) != 5 or sys.argv[1] not in {"encrypt", "decrypt"}:
        raise SystemExit(
            "Gebruik: backup_crypto.py encrypt|decrypt BRON DOEL SLEUTELBESTAND"
        )
    operation, source, target, key_file = sys.argv[1:]
    key = load_key(key_file)
    try:
        globals()[operation](source, target, key)
    except Exception:
        Path(target).unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    main()
