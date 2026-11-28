"""Inline speech markers: scanning, stripping, and the caption sink that acts on them."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from support import FakeParticipant
from tutor_agent.ink_markers import MarkerScanner, strip_markers, strip_markers_stream
from tutor_agent.livekit_session import TutorCaptionOutput
from tutor_agent.publish import EnvelopePublisher

SESSION_ID = "11111111-1111-1111-1111-111111111111"


def test_marker_scanner_handles_split_markers_and_stray_openers() -> None:
    scanner = MarkerScanner()
    chunks = [
        "The key idea is [[para",
        "phrasing]]. ((b2)) The first ",
        "bullet says [[topic sentence]]!",
        " Circle ((b3:circle)) this. A stray [[never closed. Next sentence",
        " ends (",
    ]
    visible = ""
    markers = []
    for chunk in chunks:
        text, found = scanner.feed(chunk)
        visible += text
        markers.extend(found)
    visible += scanner.flush()

    assert visible == (
        "The key idea is paraphrasing. The first bullet says topic sentence! "
        "Circle this. A stray never closed. Next sentence ends ("
    )
    assert [(m.mode, m.text, m.block_id) for m in markers] == [
        ("write", "paraphrasing", None),
        ("underline", None, "b2"),
        ("write", "topic sentence", None),
        ("circle", None, "b3"),
    ]
    assert strip_markers("Write [[this]] and ((b1)) that.") == "Write this and that."


def test_strip_markers_stream_feeds_tts_without_brackets() -> None:
    async def source():
        for chunk in ["Say [[hel", "lo]] to ((b1", ")) everyone."]:
            yield chunk

    async def collect() -> list[str]:
        return [chunk async for chunk in strip_markers_stream(source())]

    assert "".join(asyncio.run(collect())) == "Say hello to everyone."


def test_caption_sink_writes_the_note_the_moment_a_marker_completes() -> None:
    participant = FakeParticipant()
    publisher = EnvelopePublisher(SimpleNamespace(local_participant=participant), SESSION_ID)
    scheduled: list[object] = []
    written: list[str] = []

    async def write_board(text: str) -> None:
        written.append(text)

    output = TutorCaptionOutput(publisher, scheduled.append, write_board=write_board)

    async def exercise() -> None:
        await output.capture_text("The key ")
        await output.capture_text("idea is [[para")
        # Two captions so far; a marker still open has nothing to write yet.
        assert len(scheduled) == 2
        await output.capture_text("phrasing]]. ")
        await output.capture_text("((b4)) Look here.")
        output.flush()
        for coroutine in scheduled:
            await coroutine

    asyncio.run(exercise())

    # A block marker carries no words: it is stripped from the caption and writes nothing.
    assert written == ["paraphrasing"]
    assert {body["kind"] for _, body in participant.sent} == {"CAPTION"}
    captions = [body["text"] for _, body in participant.sent]
    assert captions[-1] == "The key idea is paraphrasing. Look here."
    assert all("[[" not in text and "((" not in text for text in captions)
