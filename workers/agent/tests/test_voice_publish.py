"""What the room carries beside the tutor's voice.

The voice track is published as plain Opus: RED (``audio/red``) repeats each packet inside
the next for a lossy UDP path, and on production's TCP-only media path it only doubles the
bytes that share one connection with every envelope. LiveKit's room output publishes no
transcription of its own (the browser captions from this worker's ``CAPTION`` envelopes),
and the captions are still paced word by word by LiveKit's ``TranscriptSynchronizer`` in
front of the voice (``synchronize_captions``)."""

from __future__ import annotations

import asyncio
import time

from livekit import rtc
from livekit.agents.voice import io

from tutor_agent.audio_fade import room_audio_source
from tutor_agent.livekit_session import synchronize_captions, tutor_room_options

SAMPLE_RATE = 24_000


def test_the_tutor_voice_is_published_without_red() -> None:
    options = tutor_room_options()

    audio = options.get_audio_output_options()
    assert audio is not None
    publish = audio.track_publish_options
    # Set, not left to the SDK's default (which is RED on).
    assert publish.HasField("red") and publish.red is False
    assert publish.source == rtc.TrackSource.SOURCE_MICROPHONE


def test_the_room_publishes_no_transcription_and_waits_for_a_learner_who_left() -> None:
    """``RoomIO.start`` builds its transcription outputs, the tutor's (an ``lk.transcription``
    text stream and a ``Transcription`` packet per word) and the learner's (every interim
    transcript), only from ``get_text_output_options()``: None builds neither."""
    options = tutor_room_options()

    assert options.text_output is False
    assert options.get_text_output_options() is None
    assert options.close_on_disconnect is False


class _RoomAudio(io.AudioOutput):
    """The room's audio output as the synchronizer sees it: it plays what it is given and
    says when playback started and finished."""

    def __init__(self) -> None:
        super().__init__(
            label="RoomIO", capabilities=io.AudioOutputCapabilities(pause=True),
            sample_rate=SAMPLE_RATE,
        )
        #: What ``room_audio_source`` looks for at the room's end of the chain.
        self._audio_source = object()
        self.frames: list[rtc.AudioFrame] = []
        self.started_at: float | None = None

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        await super().capture_frame(frame)
        if self.started_at is None:
            self.started_at = time.monotonic()
            self.on_playback_started(created_at=time.time())
        self.frames.append(frame)

    def flush(self) -> None:
        super().flush()

    def clear_buffer(self) -> None:
        pass


class _Captions(io.TextOutput):
    """``TutorCaptionOutput``'s place in the chain: every piece of text and when it came."""

    def __init__(self) -> None:
        super().__init__(label="TutorCaptionOutput", next_in_chain=None)
        self.pieces: list[tuple[float, str]] = []
        self.flushes = 0

    async def capture_text(self, text: str) -> None:
        self.pieces.append((time.monotonic(), str(text)))

    def flush(self) -> None:
        self.flushes += 1


def _session(audio: io.AudioOutput) -> object:
    output = io.AgentOutput(
        video_changed=lambda: None, audio_changed=lambda: None,
        transcription_changed=lambda: None,
    )
    output.audio = audio  # what AgentSession.start leaves there: the room's audio output
    return type("Session", (), {"output": output})()


def _chain(output: object) -> list[object]:
    links = []
    while output is not None:
        links.append(output)
        output = getattr(output, "next_in_chain", None)
    return links


def test_the_captions_are_the_only_text_after_the_synchronizer() -> None:
    room = _RoomAudio()
    captions = _Captions()
    session = _session(room)

    async def run() -> object:
        synchronizer = synchronize_captions(session, captions)
        await synchronizer.aclose()
        return synchronizer

    synchronizer = asyncio.run(run())

    text_chain = _chain(session.output.transcription)
    assert [link.label for link in text_chain] == ["TranscriptSynchronizer", "TutorCaptionOutput"]
    assert text_chain[0] is synchronizer.text_output and text_chain[-1] is captions
    audio_chain = _chain(session.output.audio)
    assert audio_chain[0] is synchronizer.audio_output and audio_chain[-1] is room
    # The voice's fade still finds the room's audio source down the chain.
    assert room_audio_source(session) is room._audio_source


def test_the_captions_are_paced_by_the_voice_playout() -> None:
    """Text given ahead of its audio reaches the captions word by word as the audio plays,
    not at once: the pacing the captions and the board's ink are timed by."""
    room = _RoomAudio()
    captions = _Captions()
    session = _session(room)
    words = ["Heat ", "lifts ", "water ", "up ", "into ", "the ", "cold ", "sky."]
    audio_seconds = 1.2

    async def run() -> bool:
        synchronizer = synchronize_captions(session, captions)
        enabled = synchronizer.enabled
        text, audio = session.output.transcription, session.output.audio
        for word in words:
            await text.capture_text(word)
        text.flush()
        samples = SAMPLE_RATE // 10
        for _ in range(round(audio_seconds * 10)):
            await audio.capture_frame(rtc.AudioFrame(
                data=b"\x00\x00" * samples, sample_rate=SAMPLE_RATE, num_channels=1,
                samples_per_channel=samples,
            ))
        audio.flush()
        await asyncio.sleep(audio_seconds)
        room.on_playback_finished(playback_position=audio_seconds, interrupted=False)
        await asyncio.sleep(0.1)
        await synchronizer.aclose()
        return enabled

    assert asyncio.run(run())

    assert "".join(piece for _at, piece in captions.pieces) == "".join(words)
    assert captions.flushes >= 1
    assert room.started_at is not None
    first_at, last_at = captions.pieces[0][0], captions.pieces[-1][0]
    # Spread over the audio, never dumped at once.
    assert last_at - first_at >= audio_seconds / 2
    assert last_at - room.started_at <= audio_seconds + 0.3


def test_a_session_with_no_audio_output_is_left_as_it_is() -> None:
    session = type("Session", (), {"output": type("Output", (), {"audio": None})()})()

    assert synchronize_captions(session, _Captions()) is None
    assert session.output.audio is None
