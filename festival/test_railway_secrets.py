"""De opruimstap van scripts/railway_secrets.py: wanneer is een variabele
dezelfde sleutel als de kopie in de database?"""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "railway_secrets.py"
spec = importlib.util.spec_from_file_location("railway_secrets", SCRIPT)
railway_secrets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(railway_secrets)

PEM = railway_secrets._vapid_key()


def test_a_pem_key_without_its_last_newline_is_the_same():
    assert railway_secrets.same_key(PEM, PEM.rstrip("\n"))
    assert railway_secrets.same_key(PEM, PEM.replace("\n", "\r\n"))


def test_a_different_key_is_not():
    assert not railway_secrets.same_key(PEM, railway_secrets._vapid_key())
    assert not railway_secrets.same_key("abc", "abcd")


def test_a_key_that_does_not_load_never_counts():
    # Dan blijft de werkende kopie in de database staan.
    broken = "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"
    assert not railway_secrets.same_key(broken, broken)


def test_other_keys_must_match_exactly():
    # De app leest DJANGO_SECRET_KEY zoals hij is: een spatie is een andere sleutel.
    assert railway_secrets.same_key("abc_DEF-123", "abc_DEF-123")
    assert not railway_secrets.same_key("abc_DEF-123", "abc_DEF-123 ")
    assert not railway_secrets.same_key("abc_DEF-123", "abc_DEF-123\n")
