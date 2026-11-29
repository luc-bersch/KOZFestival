"""Het crew-adres verhuist naar crew.koz-festival.nl (festival/hosts.py).

Een sticker, kiosk-QR of bladwijzer met het oude adres moet blijven werken,
en de doorverwijzing mag nooit naar een ander domein wijzen.
"""

import pytest

pytestmark = pytest.mark.django_db

OLD = "kozfestival-production.up.railway.app"
NEW = "crew.koz.test"


@pytest.fixture
def moved(settings):
    settings.CREW_HOST = NEW
    settings.CREW_OLD_HOSTS = [OLD]
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, NEW]
    return settings


def test_the_old_address_sends_everything_to_the_same_path(client, moved):
    response = client.get("/klokken/scan/?code=abc&x=1", HTTP_HOST=OLD)
    assert response.status_code == 301
    assert response["Location"] == f"https://{NEW}/klokken/scan/?code=abc&x=1"
    assert "no-store" in response["Cache-Control"] and not response.cookies


def test_a_post_keeps_its_method(client, moved):
    response = client.post("/api/iets/", {"a": "b"}, HTTP_HOST=f"{OLD.upper()}.:443")
    assert response.status_code == 308
    assert response["Location"].startswith(f"https://{NEW}/api/iets/")


def test_the_redirect_never_leaves_the_crew_domain(client, moved):
    for path in ("//evil.example/", "/\\evil.example", "/%2F%2Fevil.example"):
        location = client.get(path, HTTP_HOST=OLD)["Location"]
        assert location.startswith(f"https://{NEW}/"), path


def test_a_session_on_the_old_address_is_never_read(client, moved):
    from festival.conftest import make_user

    client.force_login(make_user("vrijwilliger"))
    response = client.get("/", HTTP_HOST=OLD)
    assert response.status_code == 301 and not response.cookies


def test_the_new_address_and_the_visitor_app_work_normally(client, moved, settings):
    assert client.get("/inloggen/", HTTP_HOST=NEW).status_code == 200
    settings.VISITOR_HOST = "app.koz.test"
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "app.koz.test"]
    assert client.get("/api/inhoud.json", HTTP_HOST="app.koz.test").status_code == 200


def test_without_settings_nothing_moves(client, settings):
    settings.CREW_HOST = ""
    settings.CREW_OLD_HOSTS = []
    assert client.get("/inloggen/").status_code == 200


def test_settings_refuse_a_crew_host_equal_to_the_visitor_host(monkeypatch):
    import importlib

    import feestbouwers.settings as module

    monkeypatch.setenv("VISITOR_HOST", "app.koz.test")
    monkeypatch.setenv("CREW_HOST", "https://App.Koz.Test/")
    monkeypatch.setenv("CREW_OLD_HOSTS", "oud.koz.test, app.koz.test")
    try:
        reloaded = importlib.reload(module)
        assert reloaded.CREW_HOST == "" and reloaded.CREW_OLD_HOSTS == []
        monkeypatch.setenv("CREW_HOST", "crew.koz.test")
        reloaded = importlib.reload(module)
        assert reloaded.CREW_HOST == "crew.koz.test"
        assert reloaded.CREW_OLD_HOSTS == ["oud.koz.test"]
        assert "crew.koz.test" in reloaded.ALLOWED_HOSTS
    finally:
        monkeypatch.delenv("CREW_HOST")
        monkeypatch.delenv("CREW_OLD_HOSTS")
        importlib.reload(module)
