"""De koppeling met de uitschrijfdienst (AssemblyAI, Europees adres) voor
opnames van vergaderingen.

``ASSEMBLYAI_API_KEY`` is een geheim: alleen in de omgeving van Railway, nooit
in een melding, logregel of auditgebeurtenis. Zonder sleutel staat opnemen uit.

Het geluid gaat in drie stappen: het bestand sturen (``upload``), de opdracht
geven (``start``) en later het resultaat ophalen (``fetch``). Na afloop haalt
``delete`` de tekst en het geluid bij de dienst weg. Deze module slaat zelf
niets op; dat doet festival/recordings.py. Geen test mag de echte dienst
bereiken (festival/conftest.py).
"""

import json

from django.conf import settings

CONNECT_SECONDS = 10
READ_SECONDS = 120
MAX_TEXT_PER_RECORDING = 1_000_000

DONE = "klaar"
BUSY = "bezig"
FAILED = "mislukt"


class TranscribeError(Exception):
    """Een melding die zo aan de gebruiker getoond kan worden. ``permanent``:
    opnieuw proberen heeft geen zin tot iemand iets aanpast."""

    def __init__(self, message, permanent=False):
        super().__init__(message)
        self.permanent = permanent


def enabled():
    return bool(settings.ASSEMBLYAI_API_KEY)


def _pool():
    import urllib3

    return urllib3.PoolManager(
        timeout=urllib3.Timeout(connect=CONNECT_SECONDS, read=READ_SECONDS),
        retries=False,
    )


def _call(method, path, *, body=None, headers=None):
    """Eén verzoek aan de dienst; geeft het antwoord als dict terug."""
    import urllib3

    if not enabled():
        raise TranscribeError("De uitschrijfdienst staat nog niet aan.")
    send = {"authorization": settings.ASSEMBLYAI_API_KEY, **(headers or {})}
    try:
        response = _pool().request(method, settings.ASSEMBLYAI_API_URL + path, body=body, headers=send)
    except urllib3.exceptions.HTTPError:
        raise TranscribeError("De uitschrijfdienst is niet bereikbaar. We proberen het zo opnieuw.") from None
    if response.status in (401, 403):
        raise TranscribeError(
            "De sleutel van de uitschrijfdienst klopt niet. Controleer ASSEMBLYAI_API_KEY in Railway.", permanent=True
        )
    if response.status == 429 or response.status >= 500:
        raise TranscribeError("De uitschrijfdienst is even niet beschikbaar. We proberen het zo opnieuw.")
    if response.status >= 400:
        raise TranscribeError(f"De uitschrijfdienst weigerde het verzoek (code {response.status}).", permanent=True)
    try:
        data = json.loads(response.data)
    except ValueError:
        raise TranscribeError("De uitschrijfdienst gaf geen bruikbaar antwoord.") from None
    if not isinstance(data, dict):
        raise TranscribeError("De uitschrijfdienst gaf geen bruikbaar antwoord.")
    return data


def upload(parts, size):
    """Stuurt het geluid (``parts`` geeft de delen op volgorde, samen ``size``
    bytes) en geeft het adres terug waar de dienst het bewaart."""
    data = _call(
        "POST",
        "/v2/upload",
        body=parts,
        headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)},
    )
    url = data.get("upload_url")
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 300:
        raise TranscribeError("De uitschrijfdienst gaf geen bruikbaar antwoord.")
    return url


def start(audio_url):
    """Geeft de opdracht om uit te schrijven: Nederlands, met sprekers."""
    data = _call(
        "POST",
        "/v2/transcript",
        body=json.dumps({"audio_url": audio_url, "language_code": "nl", "speaker_labels": True}).encode(),
        headers={"Content-Type": "application/json"},
    )
    job = data.get("id")
    if not isinstance(job, str) or not job or len(job) > 80:
        raise TranscribeError("De uitschrijfdienst gaf geen bruikbaar antwoord.")
    return job


def _safe_job(job):
    return "".join(ch for ch in job if ch.isalnum() or ch == "-")


def as_text(data):
    """De tekst met per alinea wie er spreekt (Spreker A, B, ...)."""
    lines = []
    for item in data.get("utterances") or []:
        if not isinstance(item, dict):
            continue
        said = " ".join(str(item.get("text") or "").split())
        speaker = "".join(ch for ch in str(item.get("speaker") or "") if ch.isalnum())[:4]
        if said:
            lines.append(f"Spreker {speaker}: {said}" if speaker else said)
    text = "\n\n".join(lines) or " ".join(str(data.get("text") or "").split())
    return text.replace("\x00", "")[:MAX_TEXT_PER_RECORDING]


def fetch(job):
    """Geeft ``(stand, tekst)``: BUSY, DONE met de tekst, of FAILED."""
    data = _call("GET", f"/v2/transcript/{_safe_job(job)}")
    status = data.get("status")
    if status == "completed":
        return DONE, as_text(data)
    if status == "error":
        return FAILED, ""
    return BUSY, ""


def delete(job):
    """Haalt tekst en geluid bij de dienst weg. Geeft terug of dat lukte."""
    try:
        _call("DELETE", f"/v2/transcript/{_safe_job(job)}")
    except TranscribeError:
        return False
    return True
