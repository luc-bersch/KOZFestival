"""Lichte healthcheck van de webcontainer, zonder Django te laden.

``manage.py healthcheck --target web`` startte elke twintig seconden een
volledig Django-proces: 1–2 s en een piek van ±100% van één core, over een dag
ruim een CPU-uur alleen hiervoor (W-FB-15). Wat de check doet is een
HTTP-verzoek naar ``/healthz``; dat vraagt geen Django in het controleproces.
De zware kant (database, workerhartslag) beoordeelt ``/healthz`` zelf al in de
draaiende webserver.

Gebruik in compose: ``python -m feestbouwers.healthprobe``. Het
beheercommando gebruikt dezelfde ``probe`` en blijft bestaan voor handmatig
gebruik en voor ``--require-worker``.
"""

import json
import os
import sys
import urllib.error
import urllib.request


class ProbeError(Exception):
    pass


def health_host(allowed_hosts=None):
    """De Host-header: HEALTHCHECK_HOST, anders de eerste ALLOWED_HOSTS-naam."""
    explicit = os.environ.get("HEALTHCHECK_HOST")
    if explicit:
        return explicit
    if allowed_hosts is None:
        allowed_hosts = [
            host.strip()
            for host in os.environ.get(
                "ALLOWED_HOSTS", "localhost,127.0.0.1,testserver"
            ).split(",")
            if host.strip()
        ]
    for host in allowed_hosts:
        if host not in ("*",):
            return host
    return "127.0.0.1"


def probe(port=8000, timeout=5.0, *, host=None, require_worker=False):
    """Vraag /healthz op; geef de status-tekst terug of gooi ProbeError."""
    url = f"http://127.0.0.1:{port}/healthz"
    request = urllib.request.Request(
        url,
        headers={
            "Host": host or health_host(),
            # Achter een TLS-terminerende proxy denkt Django anders dat dit
            # verzoek onveilig is en antwoordt het met een redirect.
            "X-Forwarded-Proto": "https",
            "User-Agent": "feestbouwers-healthcheck/1",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310  # nosec B310
            body = json.loads(response.read().decode() or "{}")
            status = response.status
    except urllib.error.HTTPError as exc:
        # 503 betekent "degraded": de webservice antwoordt en de database is
        # bereikbaar, maar de worker loopt achter. Dat is de zorg van de
        # workerhealthcheck, niet van deze.
        try:
            body = json.loads(exc.read().decode() or "{}")
        except (ValueError, OSError):
            body = {}
        status = exc.code
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ProbeError(f"{url} is niet bereikbaar: {exc}") from exc

    if body.get("database") != "ok":
        raise ProbeError(f"Ongezonde status: HTTP {status} {body}")
    if status not in (200, 503):
        raise ProbeError(f"Onverwachte status: HTTP {status} {body}")
    if require_worker and body.get("worker") != "ok":
        raise ProbeError(f"De worker is niet gezond: {body}")
    return f"web ok (status={body.get('status')})"


def main():
    try:
        print(probe(port=int(os.environ.get("HEALTHCHECK_PORT", "8000"))))
    except ProbeError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
