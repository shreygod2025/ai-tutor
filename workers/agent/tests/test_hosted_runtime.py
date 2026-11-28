import asyncio
import json
from types import SimpleNamespace

from tutor_agent.publish import EnvelopePublisher
from tutor_agent.uploads import read_upload, upload_text


def test_measured_pcm_window_publishes_all_clocks_in_order():
    sent = []

    async def publish(data, **_kwargs):
        sent.append(json.loads(data))

    publisher = EnvelopePublisher(
        SimpleNamespace(local_participant=SimpleNamespace(publish_data=publish)), "test-session"
    )
    asyncio.run(publisher.publish_speech_window(240000))
    assert [x["kind"] for x in sent] == ["TURN_STATE", "AUDIO_SYNC_TAG", "CHARACTER_CUE"]
    assert len({x["syncEpochUs"] for x in sent}) == 1
    assert sent[1]["audioSegmentId"] == sent[2]["audioSegmentId"]
    assert sent[1]["durationUs"] == "240000"
    assert sent[2]["state"] == "speaking"


def test_uploaded_text_is_fetched_with_worker_auth_and_session_scope(monkeypatch):
    requests = []

    class Response:
        headers = SimpleNamespace(get_content_type=lambda: "text/plain")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self, _cap):
            return b"My paraphrase uses the same meaning."

    def read(request, **_kwargs):
        requests.append(request)
        return Response()

    monkeypatch.setattr("tutor_agent.uploads.urlopen", read)

    async def fetch() -> str:
        upload = await read_upload(
            "6c233faf-ffdb-4903-a38a-e498f9182384",
            SimpleNamespace(session_id="session", tenant_id="trusted-tenant"),
            SimpleNamespace(
                web_internal_url="https://web.test",
                worker_shared_secret="fixture",
                livekit_api_secret="unused",
            ),
        )
        assert not upload.is_image
        return await upload_text(upload)

    assert "My paraphrase" in asyncio.run(fetch())
    assert "tenantId=trusted-tenant" in requests[0].full_url
    assert "/session/session/assets/" in requests[0].full_url
    assert requests[0].headers["Authorization"] == "Bearer fixture"


def test_pdf_upload_child_extracts_text_and_rejects_over_budget_pages():
    import io
    import subprocess
    import sys
    from pathlib import Path

    from pypdf import PdfReader, PdfWriter

    from tutor_agent.limits import UPLOAD

    source = Path(__file__).resolve().parent / "fixtures" / "TCY-IELTS-Flagship-Cooling-Cities.pdf"
    page = PdfReader(source).pages[3]
    for count, success in [(1, True), (UPLOAD["maxPdfPages"] + 1, False)]:
        writer = PdfWriter()
        for _ in range(count):
            writer.add_page(page)
        data = io.BytesIO()
        writer.write(data)
        result = subprocess.run(
            [sys.executable, "-m", "tutor_agent.upload_text"],
            input=data.getvalue(),
            capture_output=True,
            timeout=UPLOAD["extractionTimeoutSeconds"],
        )
        assert (result.returncode == 0) == success
        if success:
            assert "heat-island" in json.loads(result.stdout)


def test_character_rest_has_an_immediate_silent_clock():
    sent = []

    async def publish(data, **_kwargs):
        sent.append(json.loads(data))

    publisher = EnvelopePublisher(
        SimpleNamespace(local_participant=SimpleNamespace(publish_data=publish)), "session"
    )
    asyncio.run(publisher.publish_character_rest())
    assert [x["kind"] for x in sent] == ["AUDIO_SYNC_TAG", "CHARACTER_CUE"]
    assert sent[0]["durationUs"] == "0"
    assert sent[0]["audioSegmentId"] == sent[1]["audioSegmentId"]
    assert sent[1]["state"] == "listening"
