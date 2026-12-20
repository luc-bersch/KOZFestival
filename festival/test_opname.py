"""Een vergadering opnemen en laten uitschrijven (festival/recordings.py).

De uitschrijfdienst is hier altijd nagemaakt; festival/conftest.py laat een
test die de echte dienst probeert te bereiken falen.
"""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from festival import recordings, transcribe
from festival.models import Meeting, Recording, RecordingPart
from uren.models import AuditEvent

pytestmark = pytest.mark.django_db
State = Recording.State


@pytest.fixture
def service(monkeypatch, settings):
    """De dienst nagemaakt: onthoudt wat hij kreeg en antwoordt wat de test wil."""
    settings.ASSEMBLYAI_API_KEY = "geheime-testsleutel"

    class Fake:
        uploads = []
        deleted = []
        answer = (transcribe.DONE, "Spreker A: We doen het zo.")
        fail_upload = None
        fail_start = None
        started = 0

    def upload(parts, size):
        if Fake.fail_upload:
            raise transcribe.TranscribeError(Fake.fail_upload, permanent="sleutel" in Fake.fail_upload)
        data = b"".join(parts)
        assert len(data) == size
        Fake.uploads.append(data)
        return "https://dienst.example/geluid"

    monkeypatch.setattr(transcribe, "upload", upload)
    def begin(url):
        if Fake.fail_start:
            raise transcribe.TranscribeError(Fake.fail_start)
        Fake.started += 1
        return f"job-{Fake.started}"

    monkeypatch.setattr(transcribe, "start", begin)
    monkeypatch.setattr(transcribe, "fetch", lambda job: Fake.answer)
    monkeypatch.setattr(transcribe, "delete", lambda job: Fake.deleted.append(job) or True)
    return Fake


@pytest.fixture
def meeting(edition):
    return Meeting.objects.create(edition=edition, title="Overleg", transcript="Eerder getypt.")


def start(client, meeting, mime="audio/webm;codecs=opus"):
    return client.post(reverse("festival_recording_start", args=[meeting.pk]), {"mime": mime})


def send(client, meeting, recording_id, number, data=b"geluid", seconds=15):
    url = reverse("festival_recording_part", args=[meeting.pk, recording_id, number])
    return client.post(f"{url}?s={seconds}", data=data, content_type="application/octet-stream")


def test_without_a_key_there_is_no_recorder(client, organiser, meeting):
    html = client.get(reverse("festival_meeting", args=[meeting.pk])).content.decode()
    assert "data-recorder" not in html and "opname.js" not in html
    assert start(client, meeting).status_code == 409
    assert not Recording.objects.exists()


def test_the_meeting_page_offers_the_recorder_and_only_there_the_microphone(client, organiser, meeting, service):
    response = client.get(reverse("festival_meeting", args=[meeting.pk]))
    html = response.content.decode()
    assert "Opname starten" in html and "opname.js" in html and "data-recorder" in html
    assert "microphone=(self)" in response["Permissions-Policy"]
    assert "microphone=()" in client.get(reverse("festival_meetings"))["Permissions-Policy"]


def test_parts_are_stored_once_and_in_order(client, organiser, meeting, service):
    recording_id = start(client, meeting).json()["id"]
    assert send(client, meeting, recording_id, 1, b"twee", 30).json() == {"ok": True}
    assert send(client, meeting, recording_id, 0, b"een-", 15).status_code == 200
    # Nog een keer hetzelfde deel na een haperende verbinding: telt één keer.
    assert send(client, meeting, recording_id, 1, b"twee", 30).status_code == 200
    recording = Recording.objects.get(pk=recording_id)
    assert (recording.size, recording.seconds, recording.parts.count()) == (8, 30, 2)
    assert b"".join(recordings._parts(recording)) == b"een-twee"


def test_a_part_is_refused_when_empty_too_big_or_for_a_closed_recording(client, organiser, meeting, service, monkeypatch):
    recording_id = start(client, meeting).json()["id"]
    assert send(client, meeting, recording_id, 0, b"").status_code == 400
    monkeypatch.setattr(recordings, "MAX_PART_BYTES", 4)
    assert send(client, meeting, recording_id, 0, b"te groot").status_code == 413
    monkeypatch.setattr(recordings, "MAX_PART_BYTES", 100)
    monkeypatch.setattr(recordings, "MAX_BYTES_PER_MEETING", 5)
    assert send(client, meeting, recording_id, 0, b"te veel").status_code == 413
    monkeypatch.setattr(recordings, "MAX_BYTES_PER_MEETING", 500)
    assert send(client, meeting, recording_id, recordings.MAX_PARTS, b"x").status_code == 413
    other = Meeting.objects.create(edition=meeting.edition, title="Ander overleg")
    assert send(client, other, recording_id, 0, b"x").status_code == 404
    Recording.objects.filter(pk=recording_id).update(state=State.READY)
    assert send(client, meeting, recording_id, 0, b"x").status_code == 409
    assert not RecordingPart.objects.exists()


def test_only_sound_is_accepted_as_a_kind(client, organiser, meeting, service):
    assert start(client, meeting, "text/html").status_code == 400
    assert start(client, meeting, 'audio/webm"><script>').status_code == 400
    assert start(client, meeting, "audio/mp4").status_code == 200


def test_stopping_writes_it_out_and_puts_the_text_under_the_minutes(client, organiser, meeting, service):
    first = start(client, meeting).json()["id"]
    send(client, meeting, first, 0, b"deel-een", 600)
    # De telefoon viel even weg: het vervolg is een tweede stuk.
    second = start(client, meeting).json()["id"]
    send(client, meeting, second, 0, b"deel-twee", 300)
    empty = start(client, meeting).json()["id"]
    response = client.post(reverse("festival_recording_finish", args=[meeting.pk]), follow=True)
    assert "wordt uitgeschreven" in response.content.decode()
    assert not Recording.objects.filter(pk=empty).exists()
    # Zolang het loopt: geen nieuwe opname erbij, en het blokje ververst zichzelf.
    assert start(client, meeting).status_code == 409
    busy = client.get(reverse("festival_recording_status", args=[meeting.pk]))
    assert "HX-Refresh" not in busy and "every 20s" in busy.content.decode()

    service.answer = (transcribe.BUSY, "")
    assert recordings.process() == {"sent": 2, "collected": 0, "merged": 0, "forgotten": 0, "expired": 0}
    assert service.uploads == [b"deel-een", b"deel-twee"]
    assert Recording.objects.filter(state=State.SENT).count() == 2
    service.answer = (transcribe.DONE, "Spreker A: We doen het zo.")
    result = recordings.process()
    assert (result["sent"], result["collected"], result["merged"]) == (0, 2, 1)

    meeting.refresh_from_db()
    assert meeting.transcript.startswith("Eerder getypt.\n\nUitgeschreven opname (15 min)\n\nSpreker A")
    assert meeting.transcript.count("Spreker A: We doen het zo.") == 2
    # Het geluid is weg, hier en bij de dienst.
    assert not Recording.objects.exists() and not RecordingPart.objects.exists()
    assert service.deleted == ["job-1", "job-2"]
    assert client.get(reverse("festival_recording_status", args=[meeting.pk]))["HX-Refresh"] == "true"
    event = AuditEvent.objects.filter(action="festival.meeting_transcribed").get()
    assert event.details == {"recordings": 2, "minutes": 15, "chars": 52, "extra_meetings": 0}
    assert "We doen" not in str(list(AuditEvent.objects.values_list("details", flat=True)))


def test_a_failure_at_the_service_can_be_retried_or_thrown_away(client, organiser, meeting, service):
    recording_id = start(client, meeting).json()["id"]
    send(client, meeting, recording_id, 0)
    client.post(reverse("festival_recording_finish", args=[meeting.pk]))
    service.answer = (transcribe.FAILED, "")
    recordings.process()
    recording = Recording.objects.get(pk=recording_id)
    assert recording.state == State.FAILED and recording.parts.count() == 1
    html = client.get(reverse("festival_meeting", args=[meeting.pk])).content.decode()
    assert "Opnieuw proberen" in html and "Weggooien" in html and "kon dit stuk niet uitschrijven" in html
    meeting.refresh_from_db()
    assert meeting.transcript == "Eerder getypt."

    client.post(reverse("festival_recording_retry", args=[meeting.pk]))
    assert Recording.objects.get(pk=recording_id).state == State.READY
    service.answer = (transcribe.DONE, "Nu wel.")
    recordings.process()
    meeting.refresh_from_db()
    assert meeting.transcript.endswith("Nu wel.")

    again = start(client, meeting).json()["id"]
    send(client, meeting, again, 0)
    client.post(reverse("festival_recording_discard", args=[meeting.pk]))
    assert not Recording.objects.exists() and not RecordingPart.objects.exists()


def test_a_short_outage_is_tried_again_and_a_wrong_key_is_shown(client, organiser, meeting, service):
    recording_id = start(client, meeting).json()["id"]
    send(client, meeting, recording_id, 0)
    client.post(reverse("festival_recording_finish", args=[meeting.pk]))
    service.fail_upload = "De uitschrijfdienst is niet bereikbaar. We proberen het zo opnieuw."
    recordings.process()
    assert Recording.objects.get(pk=recording_id).state == State.READY
    service.fail_upload = "De sleutel van de uitschrijfdienst klopt niet. Controleer ASSEMBLYAI_API_KEY in Railway."
    recordings.process()
    recording = Recording.objects.get(pk=recording_id)
    assert recording.state == State.FAILED and "geheime-testsleutel" not in recording.error


def test_a_forgotten_recording_is_written_out_by_itself(client, organiser, meeting, service):
    recording_id = start(client, meeting).json()["id"]
    send(client, meeting, recording_id, 0)
    # Zojuist nog een deel: iemand neemt nu op. Een ander kan hem dan niet
    # per ongeluk afsluiten of weggooien.
    html = client.get(reverse("festival_meeting", args=[meeting.pk])).content.decode()
    assert "Er wordt nu opgenomen door Orga" in html
    assert "Weggooien" not in html and "Uitschrijven</button>" not in html and "data-record-start" not in html
    Recording.objects.update(changed_at=timezone.now() - timedelta(minutes=5))
    html = client.get(reverse("festival_meeting", args=[meeting.pk])).content.decode()
    assert "nog niet is afgesloten" in html and "Verder opnemen" in html and "Uitschrijven</button>" in html
    assert recordings.process()["forgotten"] == 0
    # Een seintje van de browser (ook in een pauze) houdt hem open.
    Recording.objects.update(changed_at=timezone.now() - timedelta(hours=7))
    assert client.post(reverse("festival_recording_alive", args=[meeting.pk, recording_id])).status_code == 200
    assert recordings.process()["forgotten"] == 0
    Recording.objects.update(changed_at=timezone.now() - timedelta(hours=7))
    service.answer = (transcribe.BUSY, "")
    assert recordings.process()["forgotten"] == 1
    assert Recording.objects.get(pk=recording_id).state == State.SENT


def test_deleting_the_meeting_removes_the_sound_too(client, organiser, meeting, service):
    recording_id = start(client, meeting).json()["id"]
    send(client, meeting, recording_id, 0)
    client.post(reverse("festival_recording_finish", args=[meeting.pk]))
    service.answer = (transcribe.BUSY, "")
    recordings.process()
    client.post(reverse("festival_meeting_delete", args=[meeting.pk]))
    assert not Recording.objects.exists() and not RecordingPart.objects.exists()
    assert service.deleted == ["job-1"]


def test_the_text_names_who_speaks_and_survives_odd_answers():
    data = {"text": "alles", "utterances": [{"speaker": "A", "text": " Hallo  daar "}, {"speaker": "B<", "text": "Ja."}, "x", {"text": ""}]}
    assert transcribe.as_text(data) == "Spreker A: Hallo daar\n\nSpreker B: Ja."
    assert transcribe.as_text({"text": " alleen  tekst ", "utterances": None}) == "alleen tekst"
    assert transcribe.as_text({}) == ""


def test_the_key_goes_in_the_header_and_never_in_a_message(settings, monkeypatch):
    settings.ASSEMBLYAI_API_KEY = "geheime-testsleutel"
    seen = {}

    class Response:
        status = 401
        data = b"{}"

    class Pool:
        def request(self, method, url, body=None, headers=None):
            seen.update(method=method, url=url, headers=headers)
            return Response()

    monkeypatch.setattr(transcribe, "_pool", Pool)
    with pytest.raises(transcribe.TranscribeError) as error:
        transcribe.start("https://dienst.example/geluid")
    assert seen["url"] == "https://api.eu.assemblyai.com/v2/transcript"
    assert seen["headers"]["authorization"] == "geheime-testsleutel"
    assert "geheime-testsleutel" not in str(error.value)


def test_a_failed_piece_does_not_hold_back_or_take_along_the_finished_text(client, organiser, meeting, service):
    good = start(client, meeting).json()["id"]
    send(client, meeting, good, 0, b"goed")
    bad = start(client, meeting).json()["id"]
    send(client, meeting, bad, 0, b"stuk")
    client.post(reverse("festival_recording_finish", args=[meeting.pk]))
    service.answer = (transcribe.BUSY, "")
    recordings.process()
    Recording.objects.filter(pk=bad).update(state=State.FAILED)
    Recording.objects.filter(pk=good).update(state=State.DONE, text="Dit is al tekst.")
    # Weggooien haalt alleen weg wat nog geen tekst is.
    client.post(reverse("festival_recording_discard", args=[meeting.pk]))
    assert list(Recording.objects.values_list("pk", flat=True)) == [good]
    recordings.process()
    meeting.refresh_from_db()
    assert meeting.transcript.endswith("Dit is al tekst.") and not Recording.objects.exists()


def test_the_sound_is_sent_once_even_when_giving_the_order_fails(client, organiser, meeting, service):
    recording_id = start(client, meeting).json()["id"]
    send(client, meeting, recording_id, 0)
    client.post(reverse("festival_recording_finish", args=[meeting.pk]))
    service.fail_start = "De uitschrijfdienst is even niet beschikbaar. We proberen het zo opnieuw."
    recordings.process()
    recordings.process()
    recording = Recording.objects.get(pk=recording_id)
    assert (len(service.uploads), recording.state, recording.attempts) == (1, State.READY, 2)
    service.fail_start = None
    service.answer = (transcribe.BUSY, "")
    recordings.process()
    assert len(service.uploads) == 1 and Recording.objects.get(pk=recording_id).state == State.SENT
    # Blijft het mislukken, dan ziet de organisatie het.
    Recording.objects.filter(pk=recording_id).update(state=State.READY, attempts=recordings.MAX_ATTEMPTS - 1)
    service.fail_start = "De uitschrijfdienst is even niet beschikbaar. We proberen het zo opnieuw."
    recordings.process()
    assert Recording.objects.get(pk=recording_id).state == State.FAILED


def test_an_order_for_a_recording_that_was_thrown_away_is_removed_at_the_service(client, organiser, meeting, service, monkeypatch):
    recording_id = start(client, meeting).json()["id"]
    send(client, meeting, recording_id, 0)
    client.post(reverse("festival_recording_finish", args=[meeting.pk]))
    recording = Recording.objects.get(pk=recording_id)
    recording.upload_url = "https://dienst.example/geluid"  # het geluid was al verstuurd
    Recording.objects.filter(pk=recording_id).delete()  # en toen weggegooid
    assert recordings._send(recording) is False
    assert service.deleted == ["job-1"]


def test_text_that_does_not_fit_goes_to_a_follow_up_meeting(client, organiser, meeting, service, monkeypatch):
    monkeypatch.setattr(Meeting, "MAX_TEXT", 120)
    recording_id = start(client, meeting).json()["id"]
    send(client, meeting, recording_id, 0)
    client.post(reverse("festival_recording_finish", args=[meeting.pk]))
    paragraphs = [f"Spreker A: alinea {number} " + "x" * 40 for number in range(6)]
    service.answer = (transcribe.DONE, "\n\n".join(paragraphs))
    recordings.process()
    texts = list(Meeting.objects.order_by("pk").values_list("transcript", flat=True))
    assert len(texts) > 1 and all(len(text) <= 120 for text in texts)
    together = "\n\n".join(texts)
    assert all(paragraph in together for paragraph in paragraphs) and texts[0].startswith("Eerder getypt.")
    assert Meeting.objects.filter(title="Overleg (vervolg 2)").exists()


def test_the_script_gets_a_short_answer_when_it_finishes(client, organiser, meeting, service):
    recording_id = start(client, meeting).json()["id"]
    send(client, meeting, recording_id, 0)
    url = reverse("festival_recording_finish", args=[meeting.pk])
    assert client.post(f"{url}?antwoord=kort").json() == {"ok": True}
    assert Recording.objects.get(pk=recording_id).state == State.READY
