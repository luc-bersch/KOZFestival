"""Controleer de echte Dockerfile-Gunicorn-start, inclusief Django-foutlogging."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest
from django.conf import settings


@pytest.mark.django_db
def test_gunicorn_and_django_do_not_log_request_secrets(tmp_path):
    dockerfile = (Path(settings.BASE_DIR) / "Dockerfile").read_text()
    command = json.loads(next(line[4:] for line in dockerfile.splitlines() if line.startswith("CMD ")))
    command[1] = "uren.tests.logging_wsgi:application"
    # De Gunicorn uit dezelfde Python als de tests, niet die op PATH. In een
    # niet-geactiveerd venv stond er geen `gunicorn` op PATH en faalde de test
    # op FileNotFoundError, los van wat hij controleert (FB-019).
    assert command[0] == "gunicorn"
    command[:1] = [sys.executable, "-m", "gunicorn"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    command[command.index("--bind")+1] = f"127.0.0.1:{port}"
    command[command.index("--workers")+1] = "1"
    environment = dict(os.environ, DEBUG="0", HOME=str(tmp_path))
    # Alleen de door pytest gemaakte wegwerpdatabase gebruiken.
    environment["DATABASE_URL"] = os.environ["DATABASE_URL"].rsplit("/", 1)[0] + "/" + settings.DATABASES["default"]["NAME"]
    canary = "FBSECRET_20260927_DO_NOT_LOG"
    paths = [
        f"/wachtwoord/beheer/{canary}/",
        f"/wachtwoord/nieuw/MQ/{canary}/",
        f"/uitnodiging/{canary}/",
        f"/kiosk/00000000-0000-0000-0000-000000000001/enroll/{canary}/",
        f"/nfc/instellen/{canary}/",
        f"/bewijs/nfc/?uid={canary}&cmac={canary}",
        f"/bewijs/qr/?token={canary}",
        f"/unknown/{canary}/?token={canary}",
        f"/worker-failure/{canary}/",
    ]
    log = tmp_path / "gunicorn.log"
    with log.open("w") as output:
        process = subprocess.Popen(command, env=environment, stdout=output, stderr=output)
        try:
            for _ in range(100):
                try:
                    with urlopen(f"http://127.0.0.1:{port}/inloggen/", timeout=5):
                        break
                except URLError:
                    assert process.poll() is None, log.read_text()
                    time.sleep(.05)
            else:
                pytest.fail("Gunicorn did not start")
            for path in paths:
                request = Request(f"http://127.0.0.1:{port}{path}", headers={
                    "Referer": f"https://example.test/{canary}", "User-Agent": canary,
                })
                try:
                    with urlopen(request, timeout=5) as response:  # noqa: S310 — vaste lokale HTTP-server
                        response.read()
                except HTTPError as response:
                    response.read()
            # Parserfouten worden vóór Django afgehandeld en kunnen headers
            # of de requestregel in Gunicorns eigen warning opnemen.
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.sendall(f"GET /{canary}/ HTTP/1.1\r\nHost: localhost\r\nBad Header: {canary}\r\n\r\n".encode())
                assert b"400" in sock.recv(4096)
        finally:
            process.terminate()
            process.wait(timeout=10)
    text = log.read_text()
    assert canary not in text, text
    assert "route=admin_password_reset_confirm status=403" in text
    assert "route=unmatched status=404" in text
    assert "route=unmatched status=500" in text
    assert "Request handling failed; request details redacted" in text
    assert "Invalid HTTP request; request details redacted" in text
