"""A lesson is prepared once: its recordings and images understood, then compiled."""

from __future__ import annotations

import asyncio
import io
import wave

import pytest

from compile_support import recording_compiler
from support import AUDIO, SENTENCE, Understands, sources
from tutor_agent.lesson.compiler import CompileError
from tutor_agent.lesson.prepare import prepare_lesson, understand_media
from tutor_agent.lesson.source import from_sources
from tutor_agent.limits import LESSON, SESSION


async def load_asset(asset_id: str) -> tuple[str, bytes]:
    return ("audio/mpeg", b"mp3") if asset_id == AUDIO else ("image/png", b"png")


def test_each_recording_is_transcribed_and_each_image_described_once() -> None:
    understanding = Understands()
    twice = [*sources(), {**sources()[0], "id": "page-2"}]
    enriched, warnings = asyncio.run(
        understand_media(twice, load_asset=load_asset, understanding=understanding)
    )
    assert warnings == []
    assert understanding.calls == [("transcribe", "audio/mpeg"), ("describe", "image/png")]
    about = {item["id"]: item["about"] for item in enriched[0]["media"]}
    assert about["A1"] == SENTENCE and about["I1"].startswith("A table")
    assert enriched[1]["media"][0]["about"] == SENTENCE


def test_what_the_document_already_says_about_a_file_is_kept() -> None:
    understanding = Understands()
    given = sources()
    given[0]["media"][0]["about"] = "Printed beside the play button."
    enriched, _warnings = asyncio.run(
        understand_media(given, load_asset=load_asset, understanding=understanding)
    )
    assert enriched[0]["media"][0]["about"] == "Printed beside the play button."
    assert understanding.calls == [("describe", "image/png")]


def test_a_file_that_cannot_be_understood_never_stops_the_lesson() -> None:
    understanding = Understands(fail="audio")
    lesson = from_sources(sources(), title="Repeat Sentence", locale="en")
    prepared = asyncio.run(
        prepare_lesson(
            sources(),
            title="Repeat Sentence",
            locale="en",
            load_asset=load_asset,
            understanding=understanding,
            model=recording_compiler(lesson),
        )
    )
    # No task and no document question plays the worked sentence's recording: the
    # lesson is taught without it, and says so.
    assert prepared.warnings == [
        "audio A1 could not be understood",
        'recording A1 ("Audio 1") is never shown: no chunk, document question or task shows '
        "or plays it",
    ]
    known = prepared.blueprint.media_by_id()
    assert known["A1"].about == "" and known["A1"].asset_id == AUDIO
    assert known["I1"].about.startswith("A table")
    assert prepared.blueprint.schema_version == LESSON["blueprintSchemaVersion"]
    # The stored sources carry what was learned, so a recompile never asks again.
    assert prepared.sources[0]["media"][1]["about"].startswith("A table")


def test_the_claims_document_is_what_the_lesson_is_read_from() -> None:
    """The claim hands over the DocumentIR (``ir``) beside the pages: preparation reads the
    blocks. Here the reader marks the worked sentence as a script no task holds, which the
    page text alone never shows, and preparation stops by name rather than teach it."""
    plain = from_sources(sources(), title="Repeat Sentence", locale="en")
    blocks = [
        {"id": p.block_id, "page": 1, "order": n, "type": p.block_type, "text": p.text,
         **({"level": p.level} if p.level else {}),
         "role": "script" if p.text == SENTENCE else "teach", "confidence": 0.9}
        for n, p in enumerate(plain.paragraphs)
    ]
    with pytest.raises(CompileError, match="the document's answers would be shown"):
        asyncio.run(
            prepare_lesson(
                sources(),
                title="Repeat Sentence",
                locale="en",
                load_asset=load_asset,
                understanding=Understands(),
                model=recording_compiler(plain),
                document={"irVersion": "tutor.document-ir.v1", "blocks": blocks},
            )
        )


def test_a_long_recording_is_cut_into_pieces_the_speech_provider_accepts() -> None:
    pytest.importorskip("av")
    from tutor_agent.plugins.media_understanding import wav_chunks

    rate = int(SESSION["sarvam"]["sttSampleRateHz"])
    seconds = float(LESSON["prepare"]["transcribeChunkSeconds"])
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(44100)
        out.writeframes(bytes(int(44100 * seconds * 2.4) * 4))
    pieces = wav_chunks(buffer.getvalue(), seconds=seconds, sample_rate=rate)
    assert len(pieces) == 3
    with wave.open(io.BytesIO(pieces[0])) as first:
        assert (first.getnchannels(), first.getframerate()) == (1, rate)
        assert first.getnframes() == int(seconds * rate)


def test_a_picture_is_described_by_what_it_shows_not_only_by_its_labels() -> None:
    """Checks built on a picture, and the assessor judging answers about it, read its
    description: it says what the picture shows, as the Describe Image fixture's
    description of its chart does ("The red Hotel bar is the tallest in every country"),
    and a diagram's parts as they connect, in whatever subject the lesson teaches."""
    from tutor_agent.plugins.media_understanding import DESCRIBE_PROMPT

    prompt = DESCRIBE_PROMPT.format(words=LESSON["prepare"]["describeMaxWords"])
    assert "in whatever subject it teaches" in prompt and "English" not in prompt
    assert "its main features and how they compare" in prompt
    assert "highest or lowest" in prompt and "break the pattern" in prompt
    assert "a force's direction and what it acts on" in prompt
    assert "every label, number, symbol, equation and piece of text in it, exactly as" in prompt
    assert "no value the image does not print" in prompt
