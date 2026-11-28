"""TCY bounds and locale/metrics seam around official Rumik LiveKit 0.2.2.

The vendor plugin owns session minting, pooling, PCM emission and cancel/ack
draining. Mulberry detects English/Devanagari from the text; locale updates
therefore preserve the selected voice and do not add an unsupported wire field.

A turn's requests are ours (``TutorSynthesisStream``): LiveKit's sentence tokenizer cuts
the turn as the model writes it, and each sentence is one request, with the pause the
lesson owes before it and the sentence gap of the turn's tone after it (``paceByTone``). A
sentence the lesson released whole is sent as it arrives, not once the next one has begun.
Every byte of the turn's audio passes through here, so each sentence's start and end in that
audio are measured, not guessed: they ride the frames as ``TimedString`` records, LiveKit's
transcript synchronizer paces the captions by them, and the board times its markers by them
(``speech_markers.Sentence``).

What the voice measured goes to the session's ``TTS.observer``, as numbers and flags: each
turn's first byte (``first_byte``), every request that had to open a socket before its
sentence could go (``request_opened``), and every socket the keeper replaced
(``voice_refresh``).

The voice keeps its own socket fresh. Rumik closes a socket that has carried no synthesis for
about 25 s, its heartbeat notwithstanding, and its protocol has no message that counts as
activity without synthesising (a request carries text, ``cancel`` stops one, ``close`` ends
the session). A request that meets the closed socket opens another before its sentence can
go. So from the voice's first socket until ``aclose`` one keeper (``TTS._keep``) tends the
pool, whatever the tutor will say next and whoever starts it: once the pooled socket has been
idle for ``idleRefreshSeconds``, or is ``ageRefreshSeconds`` old (LiveKit's pool would
replace it for its age on a request's path), a new socket is opened beside it, which takes
its place; the old one, which Rumik has not closed yet and a request arriving meanwhile still
uses, is closed once no request holds it. The keeper starts nothing while a request is in
flight and never cuts a sentence. A refresh that fails leaves the old socket in the pool and
is not tried again until the voice has spoken. No request closes a socket on its own path: a
socket the pool drops is closed in the background.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from livekit.agents import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    tokenize,
    utils,
)
from livekit.agents import tts as lk_tts
from livekit.agents.metrics import TTSMetrics
from livekit.agents.metrics.base import Metadata
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions, TimedString
from livekit.agents.utils import connection_pool as lk_pool
from livekit.plugins import rumik_ai

from tutor_agent.config import PROVIDERS
from tutor_agent.limits import ENUMS, SESSION
from tutor_agent.speech_markers import Sentence, letters
from tutor_agent.speech_units import VoiceSpelling
from tutor_agent.spoken_text import SpokenTextPolicy, ends_sentence
from tutor_agent.voice_pauses import PAUSES, Pace, description, pace

log = logging.getLogger("tutor-agent")

#: Signed 16-bit mono PCM: bytes per sample.
_SAMPLE_BYTES = 2
#: Where a turn is cut into requests: the tokenizer the framework's own sentence adapter
#: used for this voice, so a request is the sentence it was before.
_SENTENCES = tokenize.blingfire.SentenceTokenizer(retain_format=True)
#: Set while a request runs (``TTS._request``): the sockets opened inside it, which the
#: request had to open itself before its sentence could go. A socket opened anywhere else
#: (the pool's prewarm, the keeper) was opened ahead of any request.
_OPENS: contextvars.ContextVar[list[Any] | None] = contextvars.ContextVar(
    "rumik_request_opens", default=None
)


def _protocol_error(message: str) -> APIStatusError:
    return APIStatusError(message, retryable=False, body=None)


def _reason(error: APIError) -> str:
    """Our own protocol errors carry fixed, secret-free messages; a vendor error is reduced
    to its type and status so the reason is at least visible."""
    if isinstance(error, APIStatusError) and error.body is None:
        return error.message
    return f"{type(error).__name__} status={getattr(error, 'status_code', None)}"


class _Pool(utils.ConnectionPool[Any]):
    """LiveKit's connection pool (livekit-agents 1.7) with the moves the voice's keeper makes:
    which sockets are idle, how old one is by the pool's own clock (the one its maximum age is
    counted by), a socket opened outside ``get`` joining it, and one leaving it unclosed."""

    def idle(self) -> list[Any]:
        """The sockets the pool holds that no request holds."""
        return [ws for ws in self._available if ws in self._connections]

    def age(self, ws: Any) -> float:
        opened = self._connections.get(ws)
        return 0.0 if opened is None else max(0.0, lk_pool.time.time() - opened)

    def adopt(self, ws: Any) -> None:
        self._connections[ws] = lk_pool.time.time()
        self._available.add(ws)

    def retire(self, ws: Any) -> bool:
        """``ws`` leaves the pool, closed by no request; True when no request holds it."""
        idle = ws in self._available
        self._available.discard(ws)
        self._connections.pop(ws, None)
        self._to_close.discard(ws)
        return idle


def _keeper_stopped(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.warning("rumik socket keeper stopped reason=%s", type(task.exception()).__name__)


class TTS(rumik_ai.TTS):
    def __init__(
        self,
        *,
        api_key: str,
        language: str = "en",
        speaker: str | None = None,
        shared_config: dict[str, Any] | None = None,
        http_session: aiohttp.ClientSession | None = None,
    ) -> None:
        self._config = dict(shared_config or PROVIDERS["speechOut"])
        if speaker is not None:
            if speaker not in ENUMS["rumikVoice"]:
                raise ValueError("unsupported Rumik voice")
            self._config["speaker"] = speaker
        self.language = language
        self._validate_language(language)
        self._spelling = VoiceSpelling(self._config)
        endpoint = urlsplit(self._config["sessionUrl"])
        # One voice for the whole lesson: Mulberry takes its style from the description on
        # each request, and a description that changed per turn drifted the accent. Only a
        # trial (``descriptionsByMoment.enabled``) changes it per turn (``options_now``).
        # ``full_response_aggregation`` only tells the framework this plugin streams, so no
        # sentence adapter is put in front of it: the requests are this plugin's own.
        super().__init__(
            api_key=api_key,
            model=self._config["model"],
            description=self._config["description"],
            speaker=self._config["speaker"],
            base_url=f"{endpoint.scheme}://{endpoint.netloc}",
            full_response_aggregation=True,
            http_session=http_session,
        )
        # The turn's sentences come back with their measured place in its audio.
        self._capabilities = lk_tts.TTSCapabilities(streaming=True, aligned_transcript=True)
        if self.sample_rate != self._config["sampleRate"]:
            raise ValueError("Rumik sample rate differs from the shared contract")
        #: The voice's measured pace over every sentence it has finished: letters spoken and
        #: the seconds they took. A sentence still being synthesised is estimated from it.
        self._paced_letters = 0
        self._paced_seconds = 0.0
        #: Requests in flight, and when the voice last carried synthesis or pooled a fresh
        #: socket: how long Rumik has seen the pooled socket quiet (``quiet_seconds``).
        self._requests = 0
        self._quiet_since = time.monotonic()
        #: Sockets requests had to open themselves before their sentence could be sent.
        self.opened_by_requests = 0
        #: Told what the voice measured (``first_byte``, ``request_opened``,
        #: ``voice_refresh``), as numbers and flags, never text: the session's brain lines.
        #: None reports nothing.
        self.observer: Callable[..., None] | None = None
        # The keeper (``_keep``) tends this pool: LiveKit's, the same maximum age.
        max_age = self._pool._max_session_duration
        self._pool = _Pool(
            max_session_duration=max_age, connect_cb=self._connect_ws, close_cb=self._close_ws
        )
        self._idle_refresh_s = float(self._config["idleRefreshSeconds"])
        self._age_refresh_s = float(self._config["ageRefreshSeconds"])
        if max_age is not None and self._age_refresh_s >= max_age:
            raise ValueError("Rumik ageRefreshSeconds must be below the pool's maximum age")
        #: Every socket open, with when it last carried synthesis (or was opened).
        self._sockets: dict[Any, float] = {}
        #: Sockets the keeper took out of the pool while a request still held them: closed
        #: once no request is in flight.
        self._retired: set[Any] = set()
        #: Closes of sockets the pool dropped, run off the path of the request that asked.
        self._closers: set[asyncio.Task[None]] = set()
        self._keeper: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        #: A refresh failed: the keeper opens nothing until the voice has spoken again.
        self._held_off = False
        self._closing = False

    @property
    def provider(self) -> str:
        return "rumik"

    def quiet_seconds(self) -> float:
        """How long the socket has carried no synthesis, 0 while a request is in flight:
        what Rumik's idle close counts."""
        if self._requests:
            return 0.0
        return max(0.0, time.monotonic() - self._quiet_since)

    def prewarm(self) -> None:
        # The socket the pool opens ahead of the first request is no request's: its task
        # starts outside any request.
        token = _OPENS.set(None)
        try:
            super().prewarm()
        finally:
            _OPENS.reset(token)

    async def _connect_ws(self, timeout: float) -> Any:
        ws = await super()._connect_ws(timeout)
        self._sockets[ws] = time.monotonic()
        opens = _OPENS.get()
        if opens is not None:
            opens.append(ws)
            self.opened_by_requests += 1
        self._start_keeping()
        return ws

    async def _close_ws(self, ws: Any) -> None:
        """The pool closes a socket it dropped (it failed, or outlived the pool's maximum age)
        inside ``get``, on the path of the request that asked for one: that request does not
        wait for the close, which runs in the background. While the voice closes, it is
        awaited."""
        if self._closing:
            await self._close_quietly(ws)
            return
        task = asyncio.get_running_loop().create_task(self._close_quietly(ws))
        self._closers.add(task)
        task.add_done_callback(self._closers.discard)

    async def _close_quietly(self, ws: Any) -> None:
        """Rumik is told the socket is done, then it is closed; bounded, never raising."""
        self._sockets.pop(ws, None)
        self._retired.discard(ws)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(
                rumik_ai.TTS._close_ws(self, ws), float(self._config["timeoutSeconds"])
            )

    def _observe(self, what: str, **fields: Any) -> None:
        """What the voice measured, to the session's observer. Never raises."""
        observer = self.observer
        if observer is None:
            return
        try:
            observer(what, **fields)
        except Exception:  # noqa: BLE001 - a measurement never stops the voice
            log.debug("rumik measurement not reported", exc_info=True)

    # -- the keeper: the voice's socket kept fresh ----------------------------------------

    def _start_keeping(self) -> None:
        """The keeper runs from the voice's first socket until ``aclose``."""
        if self._keeper is None and not self._closing:
            self._keeper = asyncio.get_running_loop().create_task(
                self._keep(), name="rumik-socket-keeper"
            )
            self._keeper.add_done_callback(_keeper_stopped)

    def _socket_quiet(self, ws: Any) -> float:
        """How long ``ws`` has carried no synthesis (since it opened, if it never has)."""
        now = time.monotonic()
        return max(0.0, now - self._sockets.get(ws, now))

    async def _keep(self) -> None:
        """Tend the pool until the voice closes: each round does what is due and then sleeps
        until the next thing is, or until a request ends (``_wake``). Waiting costs nothing:
        no timer runs while there is nothing to keep, while a request is in flight, or once a
        refresh has failed."""
        _OPENS.set(None)  # this task's own context: its sockets are opened ahead of requests
        reached = False
        while not self._closing:
            self._wake.clear()
            try:
                wait = await self._tend(reached)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the keeper never stops the voice
                log.debug("rumik socket keeper round failed", exc_info=True)
                wait = None
            if self._closing:
                return
            reached = False
            if wait is None:
                await self._wake.wait()
            elif wait > 0:
                try:
                    await asyncio.wait_for(self._wake.wait(), wait)
                except TimeoutError:
                    # The wait ran to its deadline with nothing changed: what it waited for
                    # is due, though the loop may run a timer a hair early by its clock.
                    reached = True

    async def _tend(self, reached: bool = False) -> float | None:
        """One round: the seconds until something is next due, or None when nothing is until
        a request ends. ``reached``: the keeper slept to the deadline this round computed last
        time, so it is due now. While a request is in flight nothing is opened, swapped or
        closed."""
        if self._requests:
            return None
        if self._retired:
            for ws in list(self._retired):
                await self._close_quietly(ws)
            return 0.0
        idle = self._pool.idle()
        if not idle:
            return None  # nothing pooled: a request that opens a socket wakes the keeper
        kept = max(idle, key=lambda ws: self._sockets.get(ws, 0.0))
        extra = [ws for ws in idle if ws is not kept]
        if extra:
            # Two requests at once opened a socket each: the pool keeps one idle.
            for ws in extra:
                self._pool.retire(ws)
                await self._close_quietly(ws)
            return 0.0
        if self._held_off:
            return None
        quiet_left = self._idle_refresh_s - self._socket_quiet(kept)
        age_left = self._age_refresh_s - self._pool.age(kept)
        if min(quiet_left, age_left) > 0 and not reached:
            return min(quiet_left, age_left)
        await self._replace(kept, "quiet" if quiet_left <= age_left else "age")
        return 0.0

    async def _replace(self, stale: Any, why: str) -> None:
        """Make before break: a fresh socket is opened beside ``stale``, which a request that
        comes meanwhile still uses, and takes its place in the pool; ``stale`` is closed then,
        or once the request that took it has finished. A failure leaves ``stale`` pooled."""
        quiet, age = self._socket_quiet(stale), self._pool.age(stale)
        began = time.monotonic()
        timeout = float(self._config["timeoutSeconds"])

        def report(ok: bool) -> None:
            self._observe(
                "voice_refresh", why=why, quiet=round(quiet, 1), age=round(age),
                seconds=round(time.monotonic() - began, 3), ok=ok,
            )

        try:
            fresh = await asyncio.wait_for(self._connect_ws(timeout), timeout)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - the next request opens one if it must
            self._held_off = True
            log.warning("rumik socket not refreshed reason=%s", type(error).__name__)
            report(False)
            return
        self._pool.adopt(fresh)
        self._quiet_since = time.monotonic()
        held = not self._pool.retire(stale)
        report(True)
        if held:
            self._retired.add(stale)
        else:
            await self._close_quietly(stale)

    async def aclose(self) -> None:
        self._closing = True
        self._wake.set()
        if self._keeper is not None:
            await utils.aio.cancel_and_wait(self._keeper)
        await super().aclose()  # the turns in flight, then the pool's sockets
        if self._closers:
            await asyncio.gather(*list(self._closers), return_exceptions=True)
        for ws in list(self._sockets):  # retired, or opened as the voice closed
            await self._close_quietly(ws)

    def synthesize(self, text, **kwargs):
        stream = super().synthesize(text, **kwargs)
        # Vendor tracks full-response streams only. Include single requests so
        # shutdown cancels their generation before closing the connection pool.
        self._streams.add(stream)
        return stream

    def stream(
        self, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> TutorSynthesisStream:
        """One tutor turn: the requests, the silences and the sentences' places are ours."""
        stream = TutorSynthesisStream(tts=self, conn_options=conn_options)
        self._streams.add(stream)
        return stream

    @staticmethod
    def _validate_language(language: str) -> None:
        if language not in ENUMS["locale"]:
            raise ValueError("Unsupported tutor language")

    def update_options(
        self,
        *,
        language: str | None = None,
        target_language_code: str | None = None,
        **kwargs: Any,
    ) -> None:
        if target_language_code is not None:
            locale_map = SESSION["sarvam"]["ttsLanguageByLocale"]
            language = next(
                (locale for locale, code in locale_map.items() if code == target_language_code),
                target_language_code,
            )
        if language is not None:
            self._validate_language(language)
        super().update_options(**kwargs)
        if language is not None:
            self.language = language

    async def _mint_ws_session(self, timeout: float) -> str:
        try:
            return await super()._mint_ws_session(min(timeout, self._config["timeoutSeconds"]))
        except APIError as error:
            # Provider bodies may echo keys or input. Preserve status/retry policy only.
            raise APIStatusError(
                "Rumik session creation failed",
                status_code=getattr(error, "status_code", -1),
                retryable=error.retryable,
                body=None,
            ) from None

    def voice_text(self, text: str) -> str:
        """``text`` as the voice is given it: figures said as words (``SpokenTextPolicy``,
        in the lesson's language), and the words Mulberry reads wrongly from their spelling
        respelt (``speech_units.VoiceSpelling``: an acronym letter by letter, "PTE" as
        "P T E"; the one-offs of ``sayAs``, "Read Aloud" was said "Red Aloud"). Only the
        voice receives this; captions and the board keep the written form, and the timed
        text this voice returns carries the written form too."""
        return self._spelling(SpokenTextPolicy(locale=self.language).apply(text))

    def silences(self) -> Pace:
        """The silences of the moment the voice speaks in: the tone of the turn the lesson
        is speaking (``speechOut.paceByTone``; ``voice_pauses.pace``)."""
        return pace(self._config, PAUSES.moment())

    @property
    def gap_ms(self) -> int:
        """The silence that follows each sentence, by the turn's tone. Mulberry returns a
        sentence with no pause after it, and sentences played back to back sound rushed
        (TCY: "no pauses between sections")."""
        return self.silences().gap_ms

    def _pause_ms(self, text: str) -> int:
        """The silence the lesson owes before ``text`` (the sentence as the lesson released
        it, before its respelling for the voice, so its first words are the lesson's): a
        question or the first point of a new part (the turn's tone's ``pauseMs``), or the
        words after an example the tutor has just put up (the length the lesson asked for;
        ``voice_pauses``). Taken once."""
        return PAUSES.take(text, default=self.silences().pause_ms)

    def options_now(self, opts: Any) -> Any:
        """``opts`` with the description of the moment the voice speaks in: untouched unless
        ``descriptionsByMoment`` is enabled, when the greeting and the brisk tones take its
        energetic description and every other turn its calm one."""
        if not (self._config.get("descriptionsByMoment") or {}).get("enabled"):
            return opts
        return replace(opts, description=description(self._config, PAUSES.moment()))

    def _silence(self, milliseconds: int) -> bytes:
        return b"\x00\x00" * (self.sample_rate * milliseconds // 1000)

    def seconds_of(self, pcm_bytes: int) -> float:
        """How long ``pcm_bytes`` of the voice's PCM play for."""
        return pcm_bytes / (_SAMPLE_BYTES * self.num_channels * self.sample_rate)

    def pace(self, count: int) -> float | None:
        """How long ``count`` letters take at the voice's measured pace; None before the
        voice has finished a sentence."""
        if self._paced_letters <= 0 or self._paced_seconds <= 0:
            return None
        return count * self._paced_seconds / self._paced_letters

    def paced(self, count: int, seconds: float) -> None:
        """A sentence of ``count`` letters was spoken in ``seconds``."""
        if count > 0 and seconds > 0:
            self._paced_letters += count
            self._paced_seconds += seconds

    async def _stream_synthesis(self, text, opts, conn_options, output_emitter, **kwargs):
        """One fixed piece of text (``synthesize``): its pause, its audio, its gap."""
        voice = self.voice_text(text)
        if pause := self._pause_ms(text):
            output_emitter.push(self._silence(pause))
        await self._request(
            voice, self.options_now(opts), conn_options, _CountingEmitter(output_emitter),
            **kwargs,
        )
        if gap := self.gap_ms:
            output_emitter.push(self._silence(gap))

    async def _request(
        self,
        voice: str,
        opts: Any,
        conn_options: APIConnectOptions,
        counting: _CountingEmitter,
        *,
        on_started: Any = None,
    ) -> None:
        """``voice`` (already the voice's text) as one Rumik request, its PCM pushed through
        ``counting``. A failure Rumik or the connection calls retryable is sent again,
        ``requestRetries`` times, but only while not one byte of it was pushed: audio that
        was played is never generated twice. ``counting.reopened`` says whether the request
        had to open a socket before its sentence could go; every such request is reported
        (``request_opened``: its first byte, a socket opened on the way included, whether its
        sentence had been sent on a closed socket first, and how long the pooled socket had
        been quiet)."""
        if len(voice) > self._config["maxTextChars"]:
            raise _protocol_error("Rumik text exceeds the shared limit")
        conn_options = replace(
            conn_options, timeout=min(conn_options.timeout, self._config["timeoutSeconds"])
        )
        retries = int(self._config.get("requestRetries", 0))
        attempt = 0
        opens: list[Any] = []
        token = _OPENS.set(opens)
        quiet = self.quiet_seconds()
        began = time.monotonic()
        self._requests += 1
        try:
            while True:
                try:
                    await super()._stream_synthesis(
                        voice, opts, conn_options, counting, on_started=on_started
                    )
                    return
                except APIError as error:
                    if error.retryable and counting.first_push_at is None and attempt < retries:
                        attempt += 1
                        log.warning(
                            "rumik sentence sent again chars=%d attempt=%d reason=%s",
                            len(voice), attempt, _reason(error),
                        )
                        continue
                    log.warning(
                        "rumik synthesis failed chars=%d bytes=%d reason=%s",
                        len(voice), counting.pushed, _reason(error),
                    )
                    raise APIStatusError(
                        "Rumik synthesis failed",
                        status_code=getattr(error, "status_code", -1),
                        retryable=error.retryable,
                        body=None,
                    ) from None
        finally:
            _OPENS.reset(token)
            self._requests -= 1
            self._quiet_since = time.monotonic()
            self._held_off = False  # the voice has spoken: a failed refresh may be tried again
            counting.reopened = bool(opens)
            if opens:
                first = counting.first_push_at
                self._observe(
                    "request_opened",
                    ttfb=None if first is None else round(first - began, 3),
                    resent=attempt > 0, quiet=round(quiet, 1),
                )
            self._wake.set()

    async def _stream_on_ws(self, ws, payload, conn_options, output_emitter, on_started):
        # The vendor receiver accepts a clean close after partial audio as success
        # and logs arbitrary informational/error payloads. Require a terminal done,
        # bound total PCM and keep raw control data out of the framework's logs.
        total_bytes = 0
        if on_started is not None:
            on_started()
        try:
            async with asyncio.timeout(self._config["timeoutSeconds"]):
                await ws.send_str(json.dumps(payload))
                while True:
                    msg = await ws.receive(timeout=conn_options.timeout)
                    if msg.type == aiohttp.WSMsgType.BINARY:
                        total_bytes += len(msg.data)
                        if total_bytes > self._config["maxBufferBytes"]:
                            # Cut the sentence here and let the turn finish normally. Raising
                            # after partial audio made LiveKit drop the whole turn and left
                            # the lesson controller waiting forever (2026-09-16 hang).
                            log.warning("rumik audio cut at the shared limit bytes=%d", total_bytes)
                            await self._cancel_generation(ws)
                            return False
                        output_emitter.push(msg.data)
                    elif msg.type == aiohttp.WSMsgType.TEXT:
                        try:
                            event = json.loads(msg.data)
                        except (ValueError, TypeError):
                            raise _protocol_error("Rumik returned malformed control data") from None
                        if not isinstance(event, dict):
                            raise _protocol_error("Rumik returned malformed control data")
                        kind = event.get("type")
                        if kind == "error" or "error" in event:
                            raise _protocol_error("Rumik rejected synthesis")
                        if kind == "done":
                            # Signed int16 PCM requires complete two-byte samples.
                            if not total_bytes or total_bytes % 2:
                                raise _protocol_error("Rumik returned incomplete PCM")
                            return False
                        if kind in ("cancelled", "timeout"):
                            raise _protocol_error("Rumik generation ended before completion")
                        # Informational events are intentionally ignored without logging.
                    elif not total_bytes:
                        # The socket went before a byte of this sentence came back: a fresh
                        # one may say it whole, so the request may be sent again.
                        raise APIConnectionError("Rumik connection closed before audio")
                    else:
                        raise _protocol_error("Rumik connection closed before completion")
        except asyncio.CancelledError:
            if await self._cancel_generation(ws):
                return True
            raise
        except TimeoutError:
            raise APITimeoutError("Rumik synthesis timed out") from None
        finally:
            if ws in self._sockets:
                self._sockets[ws] = time.monotonic()  # the keeper's quiet counts from here


class _CountingEmitter:
    """The emitter a request pushes into, counting the PCM bytes it was given and noting
    when the first came: a request with a byte out is never sent again. ``reopened``: the
    request had to open a socket before its sentence could go (``TTS._request``)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.pushed = 0
        self.first_push_at: float | None = None
        self.reopened = False

    def push(self, data: bytes) -> None:
        if self.first_push_at is None:
            self.first_push_at = time.monotonic()
        self.pushed += len(data)
        self._inner.push(data)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class TutorSynthesisStream(lk_tts.SynthesizeStream):
    """One tutor turn as Rumik requests, with the silences and the measurements.

    LiveKit's sentence tokenizer cuts the turn as the model writes it; each sentence is one
    request, one in flight at a time, so a barge-in cancels one generation. A piece of text
    that ends a sentence (``spoken_text.ends_sentence``) is flushed from the tokenizer as it
    arrives: the lesson releases whole sentences, and the tokenizer alone keeps one until
    the next begins. The pause the lesson owes a sentence is pushed as silence before it and
    the turn's sentence gap after it, both by the turn's tone (``TTS.silences``).

    Every byte of the turn's audio passes through here, so each sentence's place is
    measured: before its audio a ``TimedString`` record carries the sentence with its start
    (after its pause), and after it a record carrying the space that follows it marks its
    end, from the bytes Rumik returned at the sample rate. Both records carry the
    sentence's ``Sentence``, which the board's markers are timed by.
    """

    def __init__(self, *, tts: TTS, conn_options: APIConnectOptions) -> None:
        super().__init__(tts=tts, conn_options=conn_options)
        self._tts: TTS = tts
        self._opts = replace(tts._opts)

    async def _metrics_monitor_task(self, event_aiter: Any) -> None:
        # Each request reports its own usage (``_report``), counting the characters Rumik
        # was sent, figures spelled out as said: what the voice bills.
        async for _event in event_aiter:
            pass

    async def _run(self, output_emitter: lk_tts.AudioEmitter) -> None:
        output_emitter.initialize(
            request_id=utils.shortuuid(),
            sample_rate=self._tts.sample_rate,
            num_channels=self._tts.num_channels,
            mime_type="audio/pcm",
            stream=True,
        )
        sentences = _SENTENCES.stream()

        async def read() -> None:
            try:
                async for data in self._input_ch:
                    if isinstance(data, self._FlushSentinel):
                        sentences.flush()
                        continue
                    sentences.push_text(data)
                    if ends_sentence(data):
                        # A sentence the lesson released whole goes to the voice now; the
                        # tokenizer alone would hold it until the next sentence began.
                        sentences.flush()
            finally:
                with contextlib.suppress(RuntimeError):
                    sentences.end_input()

        reader = asyncio.create_task(read())
        output_emitter.start_segment(segment_id=utils.shortuuid())
        try:
            await self._speak(sentences, output_emitter)
            await reader  # its error, if any, is the turn's
        finally:
            await utils.aio.cancel_and_wait(reader)
            await sentences.aclose()
            output_emitter.end_segment()

    async def _speak(self, sentences: Any, emitter: lk_tts.AudioEmitter) -> None:
        offset_s = 0.0
        letters_from = 0
        index = 0
        async for event in sentences:
            text = " ".join(event.token.split())
            if not text:
                continue
            voice = self._tts.voice_text(text)
            pause_ms = self._tts._pause_ms(text)
            count = letters(text)
            sentence = Sentence(
                index=index,
                letters_from=letters_from,
                letters=count,
                start_s=offset_s + pause_ms / 1000.0,
                estimate_s=self._tts.pace(count),
            )
            start = TimedString(text, start_time=sentence.start_s)
            start.tutor_sentence = sentence
            emitter.push_timed_transcript(start)
            if pause_ms:
                emitter.push(self._tts._silence(pause_ms))
            counting = _CountingEmitter(emitter)
            #: How long the socket had been quiet when the turn's first sentence went.
            quiet = self._tts.quiet_seconds() if index == 0 else None
            began = time.monotonic()
            try:
                await self._tts._request(
                    voice, self._tts.options_now(self._opts), self._conn_options, counting,
                    on_started=self._mark_started,
                )
            except asyncio.CancelledError:
                self._report(voice, counting, began, cancelled=True, quiet=quiet)
                raise
            seconds = self._tts.seconds_of(counting.pushed)
            sentence.end_s = sentence.start_s + seconds
            self._tts.paced(count, seconds)
            self._report(voice, counting, began, cancelled=False, quiet=quiet)
            end = TimedString(" ", start_time=sentence.end_s)
            end.tutor_sentence = sentence
            emitter.push_timed_transcript(end)
            gap_ms = self._tts.gap_ms
            if gap_ms:
                emitter.push(self._tts._silence(gap_ms))
            offset_s = sentence.end_s + gap_ms / 1000.0
            emitter.flush()  # the end record rides out on the sentence's last frame now
            letters_from += count
            index += 1

    def _report(
        self, voice: str, counting: _CountingEmitter, began: float, *, cancelled: bool,
        quiet: float | None = None,
    ) -> None:
        """One request's usage, as the vendor's single requests reported it, and for the
        turn's first sentence (``quiet`` given) its first byte to the voice's observer:
        ``ttfb`` seconds from the request to its first byte, a socket opened on the way
        included, ``reopened`` when the request had to open one, and ``quiet``, how long
        the socket had carried nothing before. Never raises."""
        first = counting.first_push_at
        if quiet is not None and first is not None:
            self._tts._observe(
                "first_byte", ttfb=round(first - began, 3), reopened=counting.reopened,
                quiet=round(quiet, 1),
            )
        try:
            self._tts.emit(
                "metrics_collected",
                TTSMetrics(
                    timestamp=time.time(),
                    request_id=utils.shortuuid(),
                    ttfb=first - began if first is not None else -1.0,
                    duration=time.monotonic() - began,
                    characters_count=len(voice),
                    audio_duration=self._tts.seconds_of(counting.pushed),
                    cancelled=cancelled,
                    label=self._tts.label,
                    streamed=True,
                    metadata=Metadata(
                        model_name=self._tts.model, model_provider=self._tts.provider
                    ),
                ),
            )
        except Exception:  # noqa: BLE001 - usage reporting never stops the voice
            log.debug("rumik usage not reported", exc_info=True)
