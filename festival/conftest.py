"""Gedeelde bouwstenen voor de tests van de festival-app."""

import pytest

from festival.models import Edition, ModuleAccess
from uren.models import User

PASSWORD = "een-lang-testwachtwoord"  # noqa: S105 - alleen in tests


def make_user(username, **extra):
    """Een actief account. Standaard met de module Uren, zonder Organisatie."""
    extra.setdefault("status", User.Status.ACTIVE)
    return User.objects.create_user(
        username=username,
        password=PASSWORD,
        full_name=username.title(),
        **extra,
    )


def give(user, module="organisatie", by=None):
    """Geeft een account een module van de festival-app."""
    return ModuleAccess.objects.create(user=user, module=module, added_by=by)


@pytest.fixture(autouse=True)
def _no_real_ai(monkeypatch, settings):
    """Geen test praat ooit met de echte AI-dienst (festival/ai.py)."""
    from festival import ai

    settings.ANTHROPIC_API_KEY = ""

    def refuse():
        raise AssertionError("Een test probeerde de AI-dienst te bereiken.")

    monkeypatch.setattr(ai, "_client", refuse)


@pytest.fixture(autouse=True)
def _no_real_transcription(monkeypatch, settings):
    """Geen test praat ooit met de echte uitschrijfdienst (festival/transcribe.py)."""
    from festival import transcribe

    settings.ASSEMBLYAI_API_KEY = ""

    def refuse():
        raise AssertionError("Een test probeerde de uitschrijfdienst te bereiken.")

    monkeypatch.setattr(transcribe, "_pool", refuse)


@pytest.fixture
def edition(db):
    """De editie die de startgegevens aanmaken (KOZ 2027, huidige)."""
    return Edition.objects.get(is_current=True)


@pytest.fixture
def organiser(client, db):
    """Een ingelogd organisatielid zonder beheerrechten."""
    user = make_user("orga")
    give(user)
    client.force_login(user)
    return user


@pytest.fixture
def admin(client, db):
    """Een ingelogde beheerder met een zojuist bevestigd toestel, zoals de
    beheeracties onder Crew dat eisen."""
    from uren.tests.factories import mark_recent, passkey

    user = make_user("baas", is_admin=True)
    client.force_login(user)
    mark_recent(client, passkey(user))
    return user
