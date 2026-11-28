"""Invariant #2: the three clocks are published in one order, off one stamp.

BP0 §3 / AGENTS.md: TURN_STATE.speaking -> AUDIO_SYNC_TAG -> CHARACTER_CUE -> STROKE_BATCH,
with envelopes 2-4 sharing `audioSegmentId` and `syncEpochUs`.

This is a behavioural test rather than a source-order grep on publish.py: a grep breaks the
moment the publisher is restructured, and would still pass if the shared stamp were dropped.
"""

from __future__ import annotations

import asyncio

import pytest

from support import FakeParticipant
from tutor_agent.board import BODY_SIZE, MARGIN, SERIES_COLOURS, TEXT_ADVANCE
from tutor_agent.limits import CANVAS
from tutor_agent.publish import EnvelopePublisher, SessionTransportClosed

SESSION_ID = "11111111-1111-1111-1111-111111111111"

MANDATED_ORDER = [
    "TURN_STATE",
    "AUDIO_SYNC_TAG",
    "CHARACTER_CUE",
    "STROKE_BATCH",
]


class FakeRoom:
    def __init__(self) -> None:
        self.local_participant = FakeParticipant()
        self.name = f"tenant_tcy-local__sess_{SESSION_ID}"


class ClosedParticipant:
    async def publish_data(self, data: bytes, *, reliable: bool = True, topic: str = "") -> None:
        raise RuntimeError("cannot publish data: engine is closed")


def _publish_one_utterance() -> list[dict]:
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)
    asyncio.run(
        publisher.publish_tutor_utterance(
            speech="Tell me one sentence about your hometown.",
            board_lines=["u1 / s1"],
            unit_id="u1",
            step_id="s1",
        )
    )
    return [payload for _topic, payload in room.local_participant.sent]


def test_publish_order_is_mandated() -> None:
    kinds = [p["kind"] for p in _publish_one_utterance()]
    assert kinds[:4] == MANDATED_ORDER, f"publish order drifted: {kinds}"


def test_turn_state_leads_as_speaking() -> None:
    first = _publish_one_utterance()[0]
    assert first["kind"] == "TURN_STATE"
    assert first["state"] == "speaking"


def test_three_clocks_share_one_stamp() -> None:
    """AUDIO_SYNC_TAG, CHARACTER_CUE and STROKE_BATCH must be correlatable."""
    payloads = _publish_one_utterance()
    clocks = [p for p in payloads if p["kind"] in MANDATED_ORDER[1:]]
    assert len(clocks) == 3

    segments = {p["audioSegmentId"] for p in clocks}
    epochs = {p["syncEpochUs"] for p in clocks}
    assert len(segments) == 1, f"audioSegmentId diverged: {segments}"
    assert len(epochs) == 1, f"syncEpochUs diverged: {epochs}"


def test_board_text_uses_renderable_canvas_fields() -> None:
    batch = next(p for p in _publish_one_utterance() if p["kind"] == "STROKE_BATCH")
    assert batch["commands"] == [
        {
            "op": "text",
            "text": "u1 / s1",
            "x": MARGIN,
            "y": MARGIN,
            "fontSize": BODY_SIZE,
            "color": SERIES_COLOURS[0],
        }
    ]


def test_successive_utterances_reserve_wrapped_rows_across_step_changes() -> None:
    """Reproduce the screenshot: long first note, follow-up, then a new step."""
    notes = [
        "Blocked airflow and dark surfaces contribute to the heat-island effect. " * 4,
        "IELTS questions paraphrase source ideas; compare meaning with the passage.",
        "A worked example distinguishes evidence from a tempting distractor.",
    ]
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)

    async def run():
        for index, note in enumerate(notes):
            await publisher.publish_tutor_utterance(
                speech=note, board_lines=[note], unit_id="u1", step_id=f"s{index}"
            )

    asyncio.run(run())
    batches = [p for _, p in room.local_participant.sent if p["kind"] == "STROKE_BATCH"]
    assert len(batches[0]["commands"]) > 1
    bottom = 0.0
    for batch, note in zip(batches, notes, strict=True):
        assert " ".join(c["text"] for c in batch["commands"]) == " ".join(note.split())
        for command in batch["commands"]:
            size = command["fontSize"]
            # Rows fit the browser's line width, so it cannot insert unreserved lines.
            assert len(command["text"]) * size * TEXT_ADVANCE <= (
                CANVAS["boardWidth"] - command["x"]
            )
            assert command["y"] - size >= bottom
            bottom = command["y"] + size * 0.25  # browser line box extends below baseline


def test_utterance_capacity_failure_does_not_publish_partial_clocks_or_erase_notes() -> None:
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)
    publisher._utterance_y = CANVAS["maxDocumentHeight"]
    with pytest.raises(ValueError, match="capacity"):
        asyncio.run(
            publisher.publish_tutor_utterance(
                speech="Keep the existing work", board_lines=[], unit_id="u1", step_id="s1"
            )
        )
    assert room.local_participant.sent == []


def test_every_envelope_carries_the_session() -> None:
    for payload in _publish_one_utterance():
        assert payload["sessionId"] == SESSION_ID


def test_topics_match_their_kinds() -> None:
    expected = {
        "TURN_STATE": "tutor.control.v1",
        "AUDIO_SYNC_TAG": "tutor.audio.sync.v1",
        "CHARACTER_CUE": "tutor.character.v1",
        "STROKE_BATCH": "tutor.canvas.v1",
        "LESSON_CURSOR": "tutor.control.v1",
    }
    room = FakeRoom()
    asyncio.run(
        EnvelopePublisher(room, SESSION_ID).publish_tutor_utterance(
            speech="hello",
            board_lines=[],
            unit_id="u1",
            step_id="s1",
        )
    )
    for topic, payload in room.local_participant.sent:
        assert topic == expected[payload["kind"]], f"{payload['kind']} on wrong topic {topic}"


def test_character_cue_state_is_speaking_not_video() -> None:
    """Mouth states are idle|listening|speaking only. No video, ever."""
    cue = next(p for p in _publish_one_utterance() if p["kind"] == "CHARACTER_CUE")
    assert cue["state"] in ("idle", "listening", "speaking")
    assert cue["state"] == "speaking"


def test_closed_livekit_engine_is_a_normal_session_termination() -> None:
    room = FakeRoom()
    room.local_participant = ClosedParticipant()

    with pytest.raises(SessionTransportClosed):
        asyncio.run(EnvelopePublisher(room, SESSION_ID).publish_turn_state("ended"))
