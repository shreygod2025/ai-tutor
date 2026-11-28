"""Speech in on Sarvam's realtime socket, open only while the learner's audio reaches it.

The realtime socket hears what it is sent, and nothing is sent while the lesson holds the
learner's microphone off (paused, their browser away, a recording playing:
``set_audio_enabled(False)`` drops the room's frames before the recogniser), while the learner
has muted it (the browser publishes no audio), or before they have joined. Sarvam closes a
socket that has had no audio for 60 s with a fatal ``inactivity_timeout`` error (status 408),
and LiveKit takes any fatal recogniser error for a failure: it opens the stream again and
counts it against ``LIMITS.session.llm.maxUnrecoverableErrors``. So ``ReopeningSTT`` stands
between the session and the vendor plugin, and the session sees one stream that never ends
for a quiet:

- A socket opens on the first audio after the stream starts or after a quiet, never before.
  Nothing is opened, sent or billed while no audio comes.
- After ``LIMITS.session.sarvam.sttQuietCloseSeconds`` with no audio the socket is ended
  gracefully: Sarvam finalises an utterance in progress and reports the audio it billed. A
  socket Sarvam closes for having had no audio (``quiet_close``), and one it ends on its own
  (its session's maximum length), are a quiet as well. The next audio opens a new socket, and
  no frame is lost: frames wait in the stream's input while it opens.
- Any other failure is the recogniser's: it ends the stream with its error, and LiveKit opens
  the stream again. It is unrecoverable, and counts towards the lesson's ``hearing_down``
  (``session_end.ProviderErrorRun``, LiveKit's own count alike), only while the learner's words
  are owed: the session's voice detector heard them (``learner_voice``) and no words have come
  back since. A failure while they listen, type or say nothing is reported as recoverable,
  which neither count takes.

Sarvam bills the audio it processes (``session.end``'s ``audio_duration_s``,
``LIMITS.cost.calculator.sarvamInrPerAudioHour``). A closed socket bills nothing; silence sent
to keep one open would be billed as audio.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import replace
from typing import Any

from livekit import rtc
from livekit.agents import APIError, utils
from livekit.agents import stt as lk_stt
from livekit.agents.types import (
    DEFAULT_API_CONNECT_OPTIONS,
    NOT_GIVEN,
    APIConnectOptions,
    NotGivenOr,
)

log = logging.getLogger("tutor-agent")

#: Sarvam's error code for a socket it closed after a stretch with no audio.
QUIET_ERROR_CODE = "inactivity_timeout"
#: The WebSocket close code Sarvam documents for an inactivity timeout (and a session's end).
QUIET_CLOSE_CODE = 1008

#: Events that carry the learner's words.
_WORDS = (
    lk_stt.SpeechEventType.INTERIM_TRANSCRIPT,
    lk_stt.SpeechEventType.PREFLIGHT_TRANSCRIPT,
    lk_stt.SpeechEventType.FINAL_TRANSCRIPT,
)

# How a socket's feed ended.
_QUIET = "quiet"  # no audio for the quiet
_ENDED = "ended"  # the stream's input ended
_GONE = "gone"  # the socket ended under it


def quiet_close(error: BaseException) -> bool:
    """The recogniser closed the socket because no audio reached it, not because it failed."""
    body = getattr(error, "body", None)
    if not isinstance(body, dict):
        return False
    return body.get("code") == QUIET_ERROR_CODE or body.get("close_code") == QUIET_CLOSE_CODE


class ReopeningSTT(lk_stt.STT):
    """A realtime recogniser whose socket is open only while audio reaches it (the module's
    docstring). ``learner_voice`` is the session's voice detector: whether the learner is
    speaking, which decides whether a failure loses their words."""

    def __init__(self, wrapped: lk_stt.STT, *, quiet_s: float) -> None:
        super().__init__(capabilities=wrapped.capabilities)
        self._wrapped = wrapped
        # Errors and usage name the vendor, as they did before it was wrapped.
        self._label = wrapped.label
        #: Seconds with no audio after which the socket is ended.
        self.quiet_s = float(quiet_s)
        self._speaking = False
        self._owed = False
        wrapped.on("metrics_collected", self._forward_metrics)

    @property
    def wrapped_stt(self) -> lk_stt.STT:
        return self._wrapped

    @property
    def model(self) -> str:
        return self._wrapped.model

    @property
    def provider(self) -> str:
        return self._wrapped.provider

    @property
    def words_owed(self) -> bool:
        """The learner is speaking, or spoke and no words have come back since."""
        return self._speaking or self._owed

    def learner_voice(self, speaking: bool) -> None:
        """The session's voice detector: the learner started (True) or stopped speaking."""
        self._speaking = bool(speaking)
        if self._speaking:
            self._owed = True

    def heard_words(self) -> None:
        """Words came back: nothing is owed but what they are still saying."""
        self._owed = self._speaking

    def quiet(self) -> None:
        """A socket closed in the quiet, having been sent everything there was to hear: it
        owes nothing. (The voice detector hears the same frames, so none reached it either.)"""
        self._owed = False

    def stream(
        self,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> ReopeningStream:
        return ReopeningStream(self, language=language, conn_options=conn_options)

    async def _recognize_impl(
        self,
        buffer: Any,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> lk_stt.SpeechEvent:
        return await self._wrapped.recognize(
            buffer=buffer, language=language, conn_options=conn_options
        )

    def prewarm(self) -> None:
        self._wrapped.prewarm()

    def _update_session_keyterms(self, keyterms: list[str]) -> None:
        self._wrapped._update_session_keyterms(keyterms)

    def _push_conversation_item(self, item: Any) -> None:
        self._wrapped._push_conversation_item(item)

    def _forward_metrics(self, *args: Any, **kwargs: Any) -> None:
        # The vendor's sockets report the audio they were sent, which the session meters.
        self.emit("metrics_collected", *args, **kwargs)

    async def aclose(self) -> None:
        self._wrapped.off("metrics_collected", self._forward_metrics)
        await self._wrapped.aclose()


class ReopeningStream(lk_stt.RecognizeStream):
    """The session's one recognition stream, over as many vendor sockets as the quiets need."""

    def __init__(
        self,
        hearing: ReopeningSTT,
        *,
        language: NotGivenOr[str],
        conn_options: APIConnectOptions,
    ) -> None:
        # One attempt per stream, as the vendor's own: LiveKit opens the stream again after a
        # failure, and nothing reconnects behind its back.
        super().__init__(stt=hearing, conn_options=replace(conn_options, max_retry=0))
        self._hearing = hearing
        self._language = language
        self._socket_options = conn_options
        #: A frame that met a socket already gone: the next socket's first.
        self._carry: rtc.AudioFrame | None = None

    async def _metrics_monitor_task(self, event_aiter: Any) -> None:
        # Each socket reports its own usage (``ReopeningSTT._forward_metrics``); counting the
        # usage events relayed here as well would bill the audio twice.
        async for _ in event_aiter:
            pass

    def _emit_error(self, api_error: Exception, recoverable: bool) -> None:
        owed = self._hearing.words_owed
        if not recoverable and not owed:
            log.info(
                "speech-in failed while no words of the learner's were owed; "
                "reported recoverable: %s", type(api_error).__name__,
            )
        super()._emit_error(api_error, recoverable or not owed)

    async def _run(self) -> None:
        while (first := await self._next_audio()) is not None:
            if not await self._listen(first):
                return

    async def _next_audio(self) -> rtc.AudioFrame | None:
        """The first audio to open a socket with; None once the input has ended. A flush
        with no socket open has nothing to flush."""
        if self._carry is not None:
            frame, self._carry = self._carry, None
            return frame
        async for item in self._input_ch:
            if isinstance(item, rtc.AudioFrame):
                return item
        return None

    async def _listen(self, first: rtc.AudioFrame) -> bool:
        """One socket, from ``first`` until a quiet (True: the next audio opens another) or
        the end of the input (False). A failure of the recogniser's own is raised."""
        socket = self._hearing.wrapped_stt.stream(
            language=self._language, conn_options=self._socket_options
        )
        socket.push_frame(first)
        log.info("speech-in socket opened on the learner's audio")
        feed = asyncio.create_task(self._feed(socket), name="ReopeningStream._feed")
        relay = asyncio.create_task(self._relay(socket), name="ReopeningStream._relay")
        try:
            await asyncio.wait({feed, relay}, return_when=asyncio.FIRST_COMPLETED)
            if not relay.done():
                ended = feed.result()
                if ended != _GONE:
                    await self._drain(socket, relay)
                    if ended == _ENDED:
                        return False
                    log.info(
                        "speech-in socket closed: no audio for %.0f s", self._hearing.quiet_s
                    )
                    self._hearing.quiet()
                    return True
                await asyncio.wait({relay})
            error = relay.exception()
            if error is None or quiet_close(error):
                # The recogniser ended the socket: no audio reached it, or its session ran its
                # length. Neither is a failure; the next audio opens another.
                log.info(
                    "speech-in socket ended by the recogniser: %s",
                    "closed" if error is None else QUIET_ERROR_CODE,
                )
                self._hearing.quiet()
                return True
            raise error
        finally:
            await utils.aio.cancel_and_wait(feed, relay)
            await socket.aclose()

    async def _feed(self, socket: lk_stt.RecognizeStream) -> str:
        """The stream's input into ``socket`` until a quiet, the input's end, or the socket
        gone. A frame waiting on the input is never lost to the quiet's timer."""
        while True:
            try:
                async with asyncio.timeout(self._hearing.quiet_s):
                    item = await self._input_ch.recv()
            except TimeoutError:
                return _QUIET
            except utils.aio.ChanClosed:
                return _ENDED
            try:
                if isinstance(item, rtc.AudioFrame):
                    socket.push_frame(item)
                else:
                    socket.flush()
            except RuntimeError:  # the socket's stream has closed
                if isinstance(item, rtc.AudioFrame):
                    self._carry = item
                return _GONE

    async def _relay(self, socket: lk_stt.RecognizeStream) -> None:
        async for event in socket:
            alternatives = event.alternatives or []
            if event.type in _WORDS and alternatives and alternatives[0].text.strip():
                self._hearing.heard_words()
            self._event_ch.send_nowait(event)

    async def _drain(self, socket: lk_stt.RecognizeStream, relay: asyncio.Task[None]) -> None:
        """End ``socket``'s input and let it say what it still owes (the final of an utterance
        in progress, its billed audio), for at most the connection timeout."""
        with contextlib.suppress(RuntimeError):  # it may have ended meanwhile
            socket.end_input()
        try:
            await asyncio.wait_for(relay, self._socket_options.timeout)
        except (TimeoutError, APIError) as error:
            log.info("speech-in socket closed before its last words: %s", type(error).__name__)


__all__ = ["QUIET_CLOSE_CODE", "QUIET_ERROR_CODE", "ReopeningSTT", "ReopeningStream", "quiet_close"]
