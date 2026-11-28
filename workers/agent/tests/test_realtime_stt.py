"""The realtime recogniser never ends a lesson because the learner was quiet, paused or muted.

Session 5fcabc3a (6 Nov 2026) was paused; nothing reached Sarvam's realtime socket, which
closed itself after 60 s with a fatal ``inactivity_timeout`` (status 408). LiveKit opened
another, which closed the same way a minute later, and after
``maxUnrecoverableErrors`` of them the lesson ended ``hearing_down`` while still paused.
Session ff773dfd met the same 408 every minute from its first, before the learner had joined.

These tests run LiveKit's own recogniser pipeline (``audio_recognition._STTPipeline``, which
opens the stream again after a failure) over a fake Sarvam socket with the session's timings,
scaled down: no audio for ``SARVAM_NO_AUDIO_S`` is the 408, and LiveKit waits its reconnect
interval before opening the stream again. What the session does with each error is LiveKit's
count (``AgentSession._on_error``: unrecoverable errors in a row, reset by a transcript) and
the lesson's own (``ProviderErrorRun``).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from livekit import rtc
from livekit.agents import APIConnectionError, APIStatusError, utils
from livekit.agents import stt as lk_stt
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN
from livekit.agents.voice import audio_recognition

from tutor_agent.limits import SESSION
from tutor_agent.plugins.realtime_stt import ReopeningSTT, quiet_close
from tutor_agent.session_end import ProviderErrorRun

LIMIT = int(SESSION["llm"]["maxUnrecoverableErrors"])
SARVAM = SESSION["sarvam"]
#: Real seconds per second of the session's own timeline.
SCALE = 1 / 600
#: Sarvam closes a socket that has had no audio for 60 s (its 408, ``inactivity_timeout``).
SARVAM_NO_AUDIO_S = 60 * SCALE
QUIET_S = SARVAM["sttQuietCloseSeconds"] * SCALE
RATE = SARVAM["sttSampleRateHz"]
FRAME_S = 0.01


def _frame(speech: bool) -> rtc.AudioFrame:
    samples = int(RATE * FRAME_S)
    data = (b"\x10\x00" if speech else b"\x00\x00") * samples
    return rtc.AudioFrame(data=data, sample_rate=RATE, num_channels=1, samples_per_channel=samples)


def _no_audio_408() -> APIStatusError:
    """What the Sarvam plugin raises for the socket's own close (logged in production)."""
    return APIStatusError(
        message="Sarvam realtime STT error: No audio received for 60s.",
        status_code=408,
        request_id="fake",
        body={
            "event": "error", "code": "inactivity_timeout",
            "message": "No audio received for 60s.", "is_fatal": True, "status_code": 408,
        },
        retryable=False,
    )


class FakeSarvam(lk_stt.STT):
    """Sarvam's realtime recogniser as the session meets it: each stream is one socket that
    reports the audio it was sent, gives words for speech, ends gracefully when its input
    ends, and closes with the 408 once no audio has come for ``no_audio_s``. ``fail`` makes
    every socket fail as it opens, as an outage does; ``ends_after`` ends each socket
    gracefully after that many frames, as Sarvam ends a session that ran its length."""

    def __init__(
        self,
        *,
        no_audio_s: float = SARVAM_NO_AUDIO_S,
        fail: bool = False,
        ends_after: int | None = None,
    ) -> None:
        super().__init__(
            capabilities=lk_stt.STTCapabilities(streaming=True, interim_results=True)
        )
        self.no_audio_s = no_audio_s
        self.fail = fail
        self.ends_after = ends_after
        self.sockets: list[FakeSocket] = []

    @property
    def model(self) -> str:
        return "saaras:v3-realtime"

    @property
    def provider(self) -> str:
        return "Sarvam"

    async def _recognize_impl(self, buffer: Any, *, language: Any = NOT_GIVEN, conn_options):
        raise NotImplementedError

    def stream(self, *, language: Any = NOT_GIVEN, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        socket = FakeSocket(stt=self, conn_options=replace(conn_options, max_retry=0))
        self.sockets.append(socket)
        return socket


class FakeSocket(lk_stt.RecognizeStream):
    frames = 0
    ended = ""

    async def _run(self) -> None:
        fake: FakeSarvam = self._stt  # type: ignore[assignment]
        if fake.fail:
            self.ended = "failed"
            raise APIConnectionError("failed to connect to Sarvam realtime STT")
        while True:
            try:
                item = await asyncio.wait_for(self._input_ch.recv(), fake.no_audio_s)
            except TimeoutError:
                self.ended = "408"
                raise _no_audio_408() from None
            except utils.aio.ChanClosed:
                self.ended = "end"
                return
            if not isinstance(item, rtc.AudioFrame):
                continue
            self.frames += 1
            self._event_ch.send_nowait(lk_stt.SpeechEvent(
                type=lk_stt.SpeechEventType.RECOGNITION_USAGE,
                recognition_usage=lk_stt.RecognitionUsage(audio_duration=item.duration),
            ))
            if any(item.data):
                self._event_ch.send_nowait(lk_stt.SpeechEvent(
                    type=lk_stt.SpeechEventType.FINAL_TRANSCRIPT,
                    alternatives=[lk_stt.SpeechData(language="en-IN", text="heard you")],
                ))
            if fake.ends_after is not None and self.frames >= fake.ends_after:
                self.ended = "length"
                return


class Lesson:
    """A session's hearing: LiveKit's recogniser pipeline over ``stt``, LiveKit's count of
    unrecoverable errors and the lesson's ``ProviderErrorRun``, and the transcripts heard."""

    def __init__(self, stt: lk_stt.STT) -> None:
        self.stt = stt
        self.errors: list[lk_stt.STTError] = []
        self.livekit_count = 0
        self.livekit_closed = False
        self.run = ProviderErrorRun(LIMIT)
        self.ending: str | None = None
        self.heard: list[str] = []
        self.audio_billed = 0.0
        stt.on("error", self._error)
        stt.on("metrics_collected", self._metrics)
        self.pipeline = audio_recognition._STTPipeline(self._node)
        self._consume = asyncio.create_task(self._events())

    async def _node(self, audio: Any, _settings: Any) -> Any:
        # LiveKit's default stt_node: the session's audio into one stream, its events out.
        async with self.stt.stream() as stream:
            async def forward() -> None:
                async for frame in audio:
                    stream.push_frame(frame)

            task = asyncio.create_task(forward())
            try:
                async for event in stream:
                    yield event
            finally:
                await utils.aio.cancel_and_wait(task)

    def _error(self, error: lk_stt.STTError) -> None:
        self.errors.append(error)
        if error.recoverable:
            return
        self.livekit_count += 1
        self.livekit_closed = self.livekit_count > LIMIT
        ending = self.run.failed(error.type, error.recoverable)
        if ending is not None and self.ending is None:
            self.ending = ending

    def _metrics(self, metrics: Any) -> None:
        self.audio_billed += metrics.audio_duration

    async def _events(self) -> None:
        async for event in self.pipeline.event_ch:
            if event.type == lk_stt.SpeechEventType.FINAL_TRANSCRIPT and event.alternatives:
                self.heard.append(event.alternatives[0].text)
                self.run.heard()
                self.livekit_count = 0

    def audio(self, *, speech: bool, seconds: float = 0.0) -> None:
        for _ in range(max(1, round(seconds / FRAME_S))):
            self.pipeline.audio_ch.send_nowait(_frame(speech))

    async def close(self) -> None:
        await self.pipeline.aclose()
        await utils.aio.cancel_and_wait(self._consume)


@pytest.fixture(autouse=True)
def _session_timings(monkeypatch: pytest.MonkeyPatch) -> None:
    """LiveKit opens a failed stream again after its reconnect interval, scaled as the rest."""
    monkeypatch.setattr(audio_recognition, "_STT_RECONNECT_INTERVAL", 0.5 * SCALE)


async def _until(done: Any, *, within: float = 5.0) -> None:
    """Wait for ``done()`` for at most ``within`` real seconds."""
    deadline = asyncio.get_running_loop().time() + within
    while not done():
        assert asyncio.get_running_loop().time() < deadline, "the lesson never got there"
        await asyncio.sleep(0.001)


def _paused_for_six_sarvam_windows() -> float:
    """5fcabc3a: paused at 11:44:29, 408s from 11:45:30 a minute apart, ended at 11:50:36."""
    return (LIMIT + 1.5) * (SARVAM_NO_AUDIO_S + 0.5 * SCALE)


def test_the_vendor_socket_alone_ends_a_paused_lesson_hearing_down_as_5fcabc3a_did() -> None:
    async def scenario() -> Lesson:
        lesson = Lesson(FakeSarvam())
        lesson.audio(speech=True)  # the learner spoke and was heard
        await _until(lambda: lesson.heard == ["heard you"])
        # Paused: the session drops the microphone's frames, so none reach the socket.
        await _until(lambda: lesson.ending is not None)
        await lesson.close()
        return lesson

    lesson = asyncio.run(scenario())
    assert lesson.ending == "hearing_down"
    assert all(quiet_close(error.error) for error in lesson.errors)
    assert all(not error.recoverable for error in lesson.errors)
    assert len(lesson.errors) >= LIMIT


def test_a_paused_lesson_stays_open_and_hears_the_learner_after_the_quiet() -> None:
    sarvam = FakeSarvam()

    async def scenario() -> Lesson:
        lesson = Lesson(ReopeningSTT(sarvam, quiet_s=SARVAM["sttQuietCloseSeconds"] * SCALE))
        lesson.audio(speech=True)
        await _until(lambda: lesson.heard == ["heard you"])
        await asyncio.sleep(_paused_for_six_sarvam_windows())
        # Paused all that while: one socket, ended gracefully in the quiet, and none since.
        assert [socket.ended for socket in sarvam.sockets] == ["end"]
        # Resumed: the learner speaks, a new socket opens with their first frame, and the
        # lesson hears them.
        lesson.audio(speech=False, seconds=0.2)
        lesson.audio(speech=True)
        await _until(lambda: len(lesson.heard) == 2)
        await asyncio.sleep(QUIET_S / 4)  # the socket's usage reported
        await lesson.close()
        return lesson

    lesson = asyncio.run(scenario())
    assert lesson.errors == []
    assert lesson.ending is None and lesson.livekit_count == 0 and not lesson.livekit_closed
    assert lesson.heard == ["heard you", "heard you"]
    assert len(sarvam.sockets) == 2
    # Every frame after the quiet reached the new socket, and each was billed once.
    assert sarvam.sockets[1].frames == round(0.2 / FRAME_S) + 1
    assert lesson.audio_billed == pytest.approx((sarvam.sockets[0].frames + 21) * FRAME_S)


def test_sarvam_closing_a_quiet_socket_first_is_a_quiet_too() -> None:
    # A quiet longer than Sarvam's own: its 408 arrives first and is no error.
    sarvam = FakeSarvam()

    async def scenario() -> Lesson:
        lesson = Lesson(ReopeningSTT(sarvam, quiet_s=SARVAM_NO_AUDIO_S * 10))
        lesson.audio(speech=True)
        await asyncio.sleep(_paused_for_six_sarvam_windows())
        assert [socket.ended for socket in sarvam.sockets] == ["408"]
        lesson.audio(speech=True)
        await _until(lambda: len(lesson.heard) == 2)
        await lesson.close()
        return lesson

    lesson = asyncio.run(scenario())
    assert lesson.errors == [] and lesson.ending is None
    assert lesson.heard == ["heard you", "heard you"]
    assert len(sarvam.sockets) == 2


def test_alone_a_socket_the_recogniser_ends_on_its_own_leaves_the_learner_unheard() -> None:
    # A session that ran its length ends with no error, and LiveKit's pipeline takes a stream
    # that ends without one for the end of the input: it stops for good.
    sarvam = FakeSarvam(ends_after=5)

    async def scenario() -> Lesson:
        lesson = Lesson(sarvam)
        lesson.audio(speech=False, seconds=0.1)
        await _until(lambda: bool(sarvam.sockets) and sarvam.sockets[0].ended == "length")
        lesson.audio(speech=True)
        await asyncio.sleep(SARVAM_NO_AUDIO_S)
        await lesson.close()
        return lesson

    lesson = asyncio.run(scenario())
    assert lesson.heard == [] and len(sarvam.sockets) == 1


def test_a_socket_the_recogniser_ends_on_its_own_is_opened_again_and_the_learner_heard() -> None:
    sarvam = FakeSarvam(ends_after=5)

    async def scenario() -> Lesson:
        lesson = Lesson(ReopeningSTT(sarvam, quiet_s=QUIET_S))
        lesson.audio(speech=False, seconds=0.1)
        await _until(lambda: bool(sarvam.sockets) and sarvam.sockets[0].ended == "length")
        lesson.audio(speech=True)
        await _until(lambda: lesson.heard == ["heard you"])
        assert len(sarvam.sockets) == 2
        await lesson.close()
        return lesson

    lesson = asyncio.run(scenario())
    assert lesson.errors == [] and lesson.ending is None
    assert sarvam.sockets[0].ended == "length" and sarvam.sockets[-1].frames >= 1


def test_no_socket_opens_before_the_learner_joins_or_while_muted() -> None:
    # ff773dfd's first job: the session started and nobody's audio came, minute after minute.
    sarvam = FakeSarvam()

    async def scenario() -> Lesson:
        lesson = Lesson(ReopeningSTT(sarvam, quiet_s=SARVAM["sttQuietCloseSeconds"] * SCALE))
        await asyncio.sleep(_paused_for_six_sarvam_windows())
        await lesson.close()
        return lesson

    lesson = asyncio.run(scenario())
    assert sarvam.sockets == [] and lesson.errors == [] and lesson.ending is None


async def _live_microphone(lesson: Lesson, *, speech: bool, until: Any) -> None:
    """A frame every few milliseconds, as a live microphone sends them, until ``until()``."""
    for _ in range(2000):
        if until():
            return
        lesson.audio(speech=speech)
        await asyncio.sleep(FRAME_S * SCALE * 100)
    raise AssertionError("the microphone ran out before the lesson got there")


def test_a_failing_recogniser_ends_the_lesson_only_while_the_learner_s_words_are_owed() -> None:
    sarvam = FakeSarvam(fail=True)
    hearing = ReopeningSTT(sarvam, quiet_s=SARVAM["sttQuietCloseSeconds"] * SCALE)

    async def scenario() -> tuple[Lesson, int]:
        lesson = Lesson(hearing)
        # A live microphone, the learner listening: every socket fails, none counts.
        await _live_microphone(lesson, speech=False, until=lambda: len(lesson.errors) > LIMIT)
        listening = len(lesson.errors)
        assert all(error.recoverable for error in lesson.errors)
        assert lesson.ending is None and lesson.livekit_count == 0
        # They speak, and the recogniser keeps failing: that is the lesson's hearing down.
        hearing.learner_voice(True)
        await _live_microphone(lesson, speech=True, until=lambda: lesson.ending is not None)
        await lesson.close()
        return lesson, listening

    lesson, listening = asyncio.run(scenario())
    owed = lesson.errors[listening:]
    assert owed and not any(error.recoverable for error in owed)
    assert lesson.ending == "hearing_down"
    # The lesson's ending comes one error before LiveKit would close the session itself.
    assert lesson.run.counts["stt_error"] >= LIMIT


def test_words_heard_settle_what_is_owed_and_the_voice_detector_owes_them() -> None:
    hearing = ReopeningSTT(FakeSarvam(), quiet_s=QUIET_S)
    assert not hearing.words_owed
    hearing.learner_voice(True)
    hearing.heard_words()
    assert hearing.words_owed  # still speaking: more is to come
    hearing.learner_voice(False)
    assert hearing.words_owed  # stopped, and nothing heard of what came after the words
    hearing.heard_words()
    assert not hearing.words_owed
    hearing.learner_voice(True)
    hearing.learner_voice(False)
    hearing.quiet()
    assert not hearing.words_owed


def test_the_wrapped_recogniser_is_named_and_metered_as_the_vendor() -> None:
    sarvam = FakeSarvam()
    hearing = ReopeningSTT(sarvam, quiet_s=QUIET_S)
    assert (hearing.model, hearing.provider, hearing.label) == (
        sarvam.model, sarvam.provider, sarvam.label,
    )
    assert hearing.capabilities == sarvam.capabilities and hearing.wrapped_stt is sarvam
    seen: list[Any] = []
    hearing.on("metrics_collected", seen.append)
    sarvam.emit("metrics_collected", "usage")
    assert seen == ["usage"]
