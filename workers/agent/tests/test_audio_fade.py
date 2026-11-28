"""A stopped voice trails off; it is never chopped mid-syllable (TCY, 1 October)."""

from __future__ import annotations

import asyncio
from array import array
from types import SimpleNamespace
from typing import Any

from tutor_agent.audio_fade import fit_fade, room_audio_source
from tutor_agent.limits import SESSION

RATE = 24000
FADE_MS = int(SESSION["sarvam"]["interruptionFadeMs"])
LOUD = 20000


class Source:
    """What the fade needs of a LiveKit audio source: a queue that can be cleared."""

    def __init__(self) -> None:
        self.played: list[bytes] = []
        self.cleared = 0
        self.queued_duration = 0.0

    async def capture_frame(self, frame: Any) -> None:
        self.played.append(bytes(frame.data))

    def clear_queue(self) -> None:
        self.cleared += 1


def frame(**fields: Any) -> Any:
    fields.setdefault("num_channels", 1)
    return SimpleNamespace(**fields)


def tone(seconds: float) -> Any:
    samples = array("h", [LOUD] * int(RATE * seconds))
    return frame(data=samples.tobytes(), sample_rate=RATE, samples_per_channel=len(samples))


def test_a_cleared_queue_is_followed_by_the_unplayed_audio_fading_to_silence():
    async def run() -> tuple[Source, list[Any]]:
        source, pending = Source(), []
        assert fit_fade(source, schedule=pending.append, make_frame=frame)
        for _ in range(10):
            await source.capture_frame(tone(0.05))
        source.queued_duration = 0.2  # the last fifth of a second never played
        source.clear_queue()
        for coroutine in pending:
            await coroutine
        return source, pending

    source, pending = asyncio.run(run())
    assert source.cleared == 1 and len(pending) == 1
    tail = array("h")
    tail.frombytes(source.played[-1])
    assert len(tail) == RATE * FADE_MS // 1000  # the fade, not the whole queue
    assert tail[0] > tail[len(tail) // 2] > tail[-1] == 0 and tail[0] > LOUD * 0.99
    assert all(later <= earlier for earlier, later in zip(tail, tail[1:]))


def test_nothing_is_added_when_nothing_was_waiting_to_play():
    async def run() -> list[Any]:
        source, pending = Source(), []
        fit_fade(source, schedule=pending.append, make_frame=frame)
        source.clear_queue()  # nothing was ever said
        await source.capture_frame(tone(0.05))
        source.queued_duration = 0.0  # all of it has played
        source.clear_queue()
        return pending

    assert asyncio.run(run()) == []


def test_the_fade_is_fitted_only_where_the_voice_source_is_found():
    source = Source()
    chain = SimpleNamespace(next_in_chain=SimpleNamespace(_audio_source=source))
    assert room_audio_source(SimpleNamespace(output=SimpleNamespace(audio=chain))) is source
    assert room_audio_source(SimpleNamespace(output=SimpleNamespace(audio=None))) is None
    assert not fit_fade(object(), schedule=lambda _c: None, make_frame=frame)
