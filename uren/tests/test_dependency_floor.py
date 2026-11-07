"""Ondergrenzen voor afhankelijkheden met een bekende securityrelease.

Een lock die per ongeluk terugvalt op een oudere versie valt anders pas op bij
de volgende handmatige audit. pip-audit vangt dat niet altijd: op 8 oktober 2026
meldde de advisorydatabase Django 5.2.18 nog niet, terwijl die release een
ongeauthenticeerde DoS in `parse_header_parameters` herstelt.
"""

import django


def test_django_has_the_october_2026_security_release():
    # FB-005: CVE-2026-84429 en verwante fixes zitten in 5.2.18.
    assert django.VERSION[:3] >= (5, 2, 18)


def test_django_has_the_november_2026_security_release():
    # 5.2.19 (3 november 2026) herstelt onder meer geheugenuitputting via een
    # base64-gecodeerde upload in MultiPartParser (CVE-2026-108147).
    assert django.VERSION[:3] >= (5, 2, 19)
