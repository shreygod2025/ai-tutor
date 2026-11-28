from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from support import FakeParticipant
from tutor_agent.envelopes import Caption
from tutor_agent.limits import DATACHANNEL, ENUMS
from tutor_agent.publish import EnvelopePublisher

SESSION_ID = "11111111-1111-1111-1111-111111111111"


class FakeRoom:
    def __init__(self) -> None:
        self.local_participant = FakeParticipant()


@pytest.mark.parametrize("speaker", ENUMS["captionSpeaker"])
def test_publishes_caption_for_each_speaker(speaker: str) -> None:
    room = FakeRoom()

    asyncio.run(
        EnvelopePublisher(room, SESSION_ID).publish_caption(
            utterance_id="utterance-1",
            speaker=speaker,
            text="Could you explain that again?",
            final=True,
        )
    )

    assert room.local_participant.sent == [
        (
            DATACHANNEL["captionTopic"],
            {
                "kind": "CAPTION",
                "topic": DATACHANNEL["captionTopic"],
                "sessionId": SESSION_ID,
                "utteranceId": "utterance-1",
                "speaker": speaker,
                "text": "Could you explain that again?",
                "final": True,
            },
        )
    ]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("speaker", "administrator"),
        ("text", ""),
        ("text", "x" * (DATACHANNEL["maxEnvelopeBytes"] + 1)),
    ],
    ids=("invalid-speaker", "empty-text", "oversized-text"),
)
def test_caption_rejects_invalid_payload(field: str, value: str) -> None:
    payload = {
        "sessionId": SESSION_ID,
        "utteranceId": "utterance-1",
        "speaker": ENUMS["captionSpeaker"][0],
        "text": "Hello",
        "final": False,
    }
    payload[field] = value

    with pytest.raises(ValidationError):
        Caption(**payload)


def test_caption_requires_a_boolean_final_flag() -> None:
    with pytest.raises(ValidationError):
        Caption(
            sessionId=SESSION_ID,
            utteranceId="utterance-1",
            speaker=ENUMS["captionSpeaker"][0],
            text="Hello",
            final=1,
        )


# -- an interim caption carries only the words it adds ------------------------------------


def _publisher() -> tuple[EnvelopePublisher, FakeRoom]:
    room = FakeRoom()
    return EnvelopePublisher(room, SESSION_ID), room


def _captions(room: FakeRoom) -> list[dict]:
    return [payload for _topic, payload in room.local_participant.sent]


def _tutor(publisher: EnvelopePublisher, utterance: str, text: str, final: bool = False):
    return publisher.publish_caption(
        utterance_id=utterance, speaker=ENUMS["captionSpeaker"][0], text=text, final=final,
    )


def place(held: tuple[str, str] | None, caption: dict) -> tuple[str | None, tuple[str, str] | None]:
    """The browser's ``placeCaption``, mirrored: the whole caption an update stands for, and
    what it holds for the next one."""
    text: str | None = caption["text"]
    if "offset" in caption:
        base = held[1] if held is not None and held[0] == caption["utteranceId"] else None
        text = base[: caption["offset"]] + caption["text"] if (
            base is not None and caption["offset"] <= len(base)) else None
    if text is None:
        return None, held
    same = held is not None and held[0] == caption["utteranceId"]
    if caption["final"]:
        return text, None if same else held
    if same and len(text) < len(held[1]):
        return text, held
    return text, (caption["utteranceId"], text)


def test_an_interim_caption_sends_the_words_it_adds_and_the_final_is_whole() -> None:
    publisher, room = _publisher()

    async def run() -> None:
        for text in ("Look", "Look at", "Look at the chart."):
            await _tutor(publisher, "u1", text)
        await _tutor(publisher, "u1", "Look at the chart.", final=True)

    asyncio.run(run())
    sent = _captions(room)
    assert [(c["text"], c.get("offset"), c["final"]) for c in sent] == [
        ("Look", None, False),
        (" at", 4, False),
        (" the chart.", 7, False),
        ("Look at the chart.", None, True),
    ]
    # Absent, not null: the browser's schema reads a missing offset as the whole text.
    assert "offset" not in sent[0] and "offset" not in sent[-1]
    for caption in sent:
        Caption(**caption)


def test_each_utterance_starts_whole_and_the_learners_caption_leaves_the_spoken_one() -> None:
    publisher, room = _publisher()

    async def run() -> None:
        await _tutor(publisher, "u1", "Look at")
        await publisher.publish_caption(
            utterance_id="student-1", speaker=ENUMS["captionSpeaker"][1], text="ok", final=True,
        )
        await _tutor(publisher, "u1", "Look at this")
        await _tutor(publisher, "u2", "Now")
        await _tutor(publisher, "u2", "Now")  # nothing added: nothing sent

    asyncio.run(run())
    assert [(c["utteranceId"], c["text"], c.get("offset")) for c in _captions(room)] == [
        ("u1", "Look at", None),
        ("student-1", "ok", None),
        ("u1", " this", 7),
        ("u2", "Now", None),
    ]


def test_after_a_pause_the_next_caption_is_whole() -> None:
    publisher, room = _publisher()

    async def run() -> None:
        await _tutor(publisher, "u1", "Look")
        publisher.captions_paused = True
        await _tutor(publisher, "u1", "Look at")
        publisher.captions_paused = False
        await _tutor(publisher, "u1", "Look at the")

    asyncio.run(run())
    assert [(c["text"], c.get("offset")) for c in _captions(room)] == [
        ("Look", None),
        ("Look at the", None),
    ]


def test_a_caption_not_known_to_have_gone_makes_the_next_one_whole() -> None:
    publisher, room = _publisher()
    failures = iter([None, RuntimeError("data channel busy")])
    send = room.local_participant.publish_data

    async def flaky(data: bytes, **kwargs) -> None:
        error = next(failures, None)
        if error is not None:
            raise error
        await send(data, **kwargs)

    room.local_participant.publish_data = flaky  # type: ignore[method-assign]

    async def run() -> None:
        await _tutor(publisher, "u1", "Look")
        with pytest.raises(RuntimeError):
            await _tutor(publisher, "u1", "Look at")
        await _tutor(publisher, "u1", "Look at the")

    asyncio.run(run())
    assert [(c["text"], c.get("offset")) for c in _captions(room)] == [
        ("Look", None),
        ("Look at the", None),
    ]


def test_the_offset_counts_code_points_as_the_browser_does() -> None:
    publisher, room = _publisher()
    first = "नमस्ते 😀"

    async def run() -> None:
        await _tutor(publisher, "u1", first)
        await _tutor(publisher, "u1", first + " 𝑥 = 2")

    asyncio.run(run())
    second = _captions(room)[1]
    # Python counts code points; JavaScript's Array.from(text) does the same.
    assert second["offset"] == len(first) == 8
    assert second["text"] == " 𝑥 = 2"


@pytest.mark.parametrize("offset", [-1, True, 1.5, "7"], ids=("negative", "bool", "float", "str"))
def test_caption_offset_is_a_whole_number_of_code_points(offset: object) -> None:
    with pytest.raises(ValidationError):
        Caption(
            sessionId=SESSION_ID, utteranceId="u1", speaker=ENUMS["captionSpeaker"][0],
            text=" at", final=False, offset=offset,
        )


def test_a_final_caption_carries_no_offset() -> None:
    with pytest.raises(ValidationError):
        Caption(
            sessionId=SESSION_ID, utteranceId="u1", speaker=ENUMS["captionSpeaker"][0],
            text="Look at", final=True, offset=0,
        )


def test_the_browser_rebuilds_every_caption_the_voice_released() -> None:
    """The tutor's captions through ``TutorCaptionOutput`` and the real publisher: placed as
    the browser places them, each is the whole utterance so far, and the last is exact."""
    from tutor_agent.livekit_session import TutorCaptionOutput

    publisher, room = _publisher()
    queued: list = []
    output = TutorCaptionOutput(publisher, queued.append)
    words = ("Look ", "at ", "the ", "chart. ", "It ", "रोज़ ", "rises.")

    async def run() -> None:
        for word in words:
            await output.capture_text(word)
            while queued:
                await queued.pop(0)
        output.flush()
        while queued:
            await queued.pop(0)

    asyncio.run(run())
    held = None
    rebuilt = []
    for caption in _captions(room):
        text, held = place(held, caption)
        rebuilt.append(text)
    spoken = "".join(words)
    heard = ["".join(words[: n + 1]).strip() for n in range(len(words))]
    assert rebuilt == [*heard, spoken]
    assert held is None
