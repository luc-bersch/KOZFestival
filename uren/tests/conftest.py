import pytest
from django.core.management import call_command


@pytest.fixture(scope="session", autouse=True)
def collected_staticfiles():
    """Zorg dat het staticfiles-manifest bestaat voordat de suite draait.

    De meeste tests draaien met DEBUG=True; ``ManifestStaticFilesStorage`` geeft
    dan de kale bestandsnaam terug en raakt het manifest niet aan. De
    foutpagina's worden echter bewust met ``override_settings(DEBUG=False)``
    getest, precies zoals in productie, en dán wordt elke ``{% static %}``
    opgezocht in ``staticfiles.json``. Zonder verzamelde bestanden faalt dat met
    een ValueError, waardoor de suite alleen slaagde op een machine waar ooit
    handmatig ``collectstatic`` was gedraaid.
    """
    # A reused test directory may contain an older kiosk.js despite an existing
    # manifest. Browser regressions must always exercise this source tree.
    call_command("collectstatic", "--noinput", verbosity=0)


@pytest.fixture(autouse=True)
def _no_real_media_store(monkeypatch):
    """Geen test praat ooit met de echte bucket (uren/media_store.py)."""
    from uren import media_store

    def blocked():
        raise RuntimeError("Tests mogen de echte opslag niet bereiken.")

    monkeypatch.setattr(media_store, "_client", blocked)
