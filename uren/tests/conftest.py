from pathlib import Path

import pytest
from django.conf import settings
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
    manifest = Path(settings.STATIC_ROOT) / "staticfiles.json"
    if not manifest.exists():
        call_command("collectstatic", "--noinput", verbosity=0)
