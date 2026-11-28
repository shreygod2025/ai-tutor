"""``TURN_STATE speaking`` once per change of state, not once per speech window.

A window goes out every ``session.streamSyncChunkMs`` of the tutor's audio with its
``AUDIO_SYNC_TAG`` and ``CHARACTER_CUE``. The browser reads only ``state`` off
``TURN_STATE`` (the store, the ring, the chrome; ``syncEpochUs`` is not read), and every
``AUDIO_SYNC_TAG`` already resumes its audio, so a repeated ``speaking`` told it nothing.
"""

from __future__ import annotations

import asyncio

import pytest

from support import FakeParticipant
from tutor_agent.publish import EnvelopePublisher

SESSION_ID = "11111111-1111-1111-1111-111111111111"
WINDOW_US = 300_000


class FakeRoom:
    def __init__(self) -> None:
        self.local_participant = FakeParticipant()


def _kinds(room: FakeRoom) -> list[str]:
    return [
        f"{payload['kind']}:{payload['state']}" if payload["kind"] == "TURN_STATE"
        else payload["kind"]
        for _topic, payload in room.local_participant.sent
    ]


WINDOW = ["AUDIO_SYNC_TAG", "CHARACTER_CUE"]


def test_speaking_leads_the_first_window_only() -> None:
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)

    async def run() -> None:
        for _ in range(3):
            await publisher.publish_speech_window(WINDOW_US)

    asyncio.run(run())
    assert _kinds(room) == ["TURN_STATE:speaking", *WINDOW, *WINDOW, *WINDOW]
    # The first window keeps the mandated order and one stamp.
    first = [payload for _topic, payload in room.local_participant.sent[:3]]
    assert len({payload["syncEpochUs"] for payload in first}) == 1


@pytest.mark.parametrize("between", ["interrupted", "listening", "thinking", "ended"])
def test_any_other_state_makes_the_next_window_announce_speaking(between: str) -> None:
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)

    async def run() -> None:
        await publisher.publish_speech_window(WINDOW_US)
        await publisher.publish_turn_state(between)
        await publisher.publish_speech_window(WINDOW_US)
        await publisher.publish_speech_window(WINDOW_US)

    asyncio.run(run())
    assert _kinds(room) == [
        "TURN_STATE:speaking", *WINDOW,
        f"TURN_STATE:{between}",
        "TURN_STATE:speaking", *WINDOW, *WINDOW,
    ]


def test_the_agent_saying_speaking_is_still_sent_and_counts_as_said() -> None:
    """``agent_state_changed`` publishes its own ``speaking`` (the turn's first window may
    already have); a window after it repeats nothing."""
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)

    async def run() -> None:
        await publisher.publish_turn_state("speaking")
        await publisher.publish_speech_window(WINDOW_US)

    asyncio.run(run())
    assert _kinds(room) == ["TURN_STATE:speaking", *WINDOW]


def test_a_learner_who_joins_hears_speaking_with_the_next_window() -> None:
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)

    async def run() -> None:
        await publisher.publish_speech_window(WINDOW_US)
        publisher.forget_turn_state()
        await publisher.publish_speech_window(WINDOW_US)

    asyncio.run(run())
    assert _kinds(room) == ["TURN_STATE:speaking", *WINDOW, "TURN_STATE:speaking", *WINDOW]


def test_a_turn_state_not_known_to_have_gone_is_sent_again() -> None:
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)
    send = room.local_participant.publish_data
    failed: list[bool] = []

    async def flaky(data: bytes, **kwargs) -> None:
        if not failed:
            failed.append(True)
            raise RuntimeError("data channel busy")
        await send(data, **kwargs)

    room.local_participant.publish_data = flaky  # type: ignore[method-assign]

    async def run() -> None:
        with pytest.raises(RuntimeError):
            await publisher.publish_speech_window(WINDOW_US)
        await publisher.publish_speech_window(WINDOW_US)

    asyncio.run(run())
    assert _kinds(room) == ["TURN_STATE:speaking", *WINDOW]
