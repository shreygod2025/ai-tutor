"""The tutor's voice fades out when it is stopped, instead of being cut mid-syllable.

LiveKit stops a speech by clearing the audio source's queue: whatever was about to play
is dropped, and the learner hears the voice chopped off (TCY, 1 Oct 2026: "the voice
cut-off can feel abrupt"). The audio that was dropped is known here, because every frame
passed through on its way in. So when the queue is cleared, the first ``fadeMs`` of what
was about to play is put back with its volume ramped down to nothing: the voice trails
off over a fraction of a second, exactly where it was, and nothing new is said.

The fade is fitted onto the source LiveKit already owns. If that source cannot be found
(a LiveKit release that moved it), nothing is fitted and the voice stops as before.
"""

from __future__ import annotations

import logging
from array import array
from collections import deque
from collections.abc import Callable
from typing import Any

from tutor_agent.limits import SESSION

log = logging.getLogger("tutor.audio")

FADE_MS = int(SESSION["sarvam"]["interruptionFadeMs"])
#: Signed 16-bit PCM: the only sample format LiveKit's audio source carries.
SAMPLE_BYTES = 2
MILLISECONDS = 1000
#: The output chain is two or three links long; this only stops a chain that loops.
CHAIN_LINKS = 8


def faded_tail(
    recent: bytes, *, sample_rate: int, channels: int, queued_seconds: float, fade_ms: int
) -> bytes:
    """The start of the audio that was queued and never played, ramped down to silence.

    ``recent`` ends with the audio still in the queue, ``queued_seconds`` of it. At most
    ``fade_ms`` of that is returned, each sample scaled from full volume to zero.
    """
    step = SAMPLE_BYTES * channels
    queued = min(int(queued_seconds * sample_rate), len(recent) // step)
    length = min(queued, sample_rate * fade_ms // MILLISECONDS)
    if length <= 0:
        return b""
    start = len(recent) - queued * step
    samples = array("h")
    samples.frombytes(recent[start : start + length * step])
    for index in range(len(samples)):
        moment = index // channels
        samples[index] = int(samples[index] * (length - 1 - moment) / length)
    return samples.tobytes()


def fit_fade(
    source: Any,
    *,
    schedule: Callable[[Any], None],
    make_frame: Callable[..., Any],
    fade_ms: int = FADE_MS,
) -> bool:
    """Make ``source`` (a LiveKit ``AudioSource``) fade out whenever its queue is cleared.

    ``schedule`` runs a coroutine; ``make_frame`` builds an audio frame from PCM bytes.
    Returns whether the fade was fitted.
    """
    capture, clear = getattr(source, "capture_frame", None), getattr(source, "clear_queue", None)
    if not callable(capture) or not callable(clear) or fade_ms <= 0:
        return False
    recent: deque[bytes] = deque()
    held = {"bytes": 0, "rate": 0, "channels": 1}

    async def capture_frame(frame: Any) -> None:
        data = bytes(frame.data)
        held["rate"], held["channels"] = frame.sample_rate, frame.num_channels
        recent.append(data)
        held["bytes"] += len(data)
        # Only what can still be in the queue is worth keeping: twice the fade is plenty.
        keep = 2 * fade_ms * held["rate"] * held["channels"] * SAMPLE_BYTES // MILLISECONDS
        while len(recent) > 1 and held["bytes"] - len(recent[0]) >= keep:
            held["bytes"] -= len(recent.popleft())
        await capture(frame)

    def clear_queue() -> None:
        tail = b""
        try:
            if held["rate"]:
                tail = faded_tail(
                    b"".join(recent),
                    sample_rate=held["rate"],
                    channels=held["channels"],
                    queued_seconds=float(source.queued_duration),
                    fade_ms=fade_ms,
                )
        except Exception as error:  # noqa: BLE001 - a fade is never worth a stuck voice
            log.debug("no fade for this stop: %s", error)
        recent.clear()
        held["bytes"] = 0
        clear()
        if tail:
            frame = make_frame(
                data=tail,
                sample_rate=held["rate"],
                num_channels=held["channels"],
                samples_per_channel=len(tail) // (SAMPLE_BYTES * held["channels"]),
            )
            schedule(capture(frame))

    try:
        source.capture_frame = capture_frame
        source.clear_queue = clear_queue
    except Exception as error:  # noqa: BLE001 - the source does not take new methods
        log.warning("voice fade not fitted: %s", error)
        return False
    return True


def room_audio_source(session: Any) -> Any:
    """The audio source LiveKit plays the tutor's voice through, or None when it cannot be
    found. The session's audio output is a chain; the room's end of it holds the source."""
    output = getattr(getattr(session, "output", None), "audio", None)
    for _link in range(CHAIN_LINKS):
        if output is None:
            return None
        source = getattr(output, "_audio_source", None)
        if source is not None:
            return source
        output = getattr(output, "next_in_chain", None)
    return None
