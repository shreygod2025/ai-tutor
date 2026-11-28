"""Offline contract checks for the official Rumik integration wrapper."""

import asyncio
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import aiohttp
import pytest
from livekit.agents import APIConnectOptions, APIStatusError

from support import ScriptedSocket, Socket, _pooled, event, make_tts, pcm
from tutor_agent.config import PROVIDERS


def test_language_and_metadata():
    engine = make_tts()
    assert engine.provider == "rumik"
    assert engine.model == "mulberry"
    assert engine.metrics_metadata["model_provider"] == "rumik"
    engine.update_options(language="hi")
    assert engine.language == "hi"
    engine.update_options(language="mixed")
    engine.update_options(target_language_code="hi-IN")
    assert engine.language == "hi"
    with pytest.raises(ValueError):
        engine.update_options(language="fr")


def test_pcm_stream_metrics_and_shutdown():
    async def run():
        engine = make_tts()
        audio = b"\x01\x00" * engine.sample_rate
        ws = Socket([pcm(audio), event({"type": "done"})])

        @asynccontextmanager
        async def connection(**kwargs):
            yield ws

        engine._pool.connection = connection
        metrics = []
        engine.on("metrics_collected", metrics.append)
        stream = engine.synthesize("Hello.", conn_options=APIConnectOptions(max_retry=0))
        async with stream:
            frames = [item.frame async for item in stream]
        # The sentence, then the pause that follows every sentence.
        heard = b"".join(bytes(frame.data) for frame in frames)
        gap = heard[len(audio) :]
        assert heard.startswith(audio) and gap and not any(gap)
        assert len(gap) == 2 * engine.sample_rate * engine.gap_ms // 1000
        assert ws.sent[0]["text"] == "Hello."
        assert metrics and metrics[0].characters_count == len("Hello.")
        assert metrics[0].metadata.model_provider == "rumik"
        await engine.aclose()

    asyncio.run(run())


def test_session_error_does_not_expose_body(monkeypatch):
    from livekit.plugins import rumik_ai

    async def run():
        async def fail(*args):
            raise APIStatusError("secret text", status_code=401, body={"token": "secret"})

        monkeypatch.setattr(rumik_ai.TTS, "_mint_ws_session", fail)
        engine = make_tts()
        with pytest.raises(APIStatusError) as caught:
            await engine._mint_ws_session(engine._config["timeoutSeconds"])
        assert caught.value.status_code == 401
        assert caught.value.body is None
        assert "secret" not in str(caught.value)
        assert caught.value.__suppress_context__
        await engine.aclose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "messages",
    [
        [event({"type": "error", "error": "secret text", "status": 400})],
        [SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="{secret")],
        [event([])],
        [pcm(b"\x01"), event({"type": "done"})],
        [pcm(b"\x01\x00"), SimpleNamespace(type=aiohttp.WSMsgType.CLOSED, data=1000)],
        [event({"type": "cancelled"})],
    ],
)
def test_invalid_protocol_is_not_success_and_does_not_expose_payload(messages):
    async def run():
        engine = make_tts()
        with pytest.raises(APIStatusError) as error:
            await engine._stream_on_ws(Socket(messages), {}, APIConnectOptions(), Mock(), None)
        assert "secret" not in str(error.value)
        assert error.value.body is None
        await engine.aclose()

    asyncio.run(run())


def test_audio_limit_cuts_the_sentence_instead_of_failing_the_turn():
    async def run():
        engine = make_tts(maxBufferBytes=2)
        emitter = Mock()
        ws = Socket([pcm(b"\0\0"), pcm(b"\0\0\0\0"), event({"type": "cancelled"})])
        done = await engine._stream_on_ws(ws, {}, APIConnectOptions(), emitter, None)
        assert done is False
        # The audio before the cap was heard; the chunk that crossed it was not.
        assert emitter.push.call_count == 1
        assert {"type": "cancel"} in ws.sent
        await engine.aclose()

    asyncio.run(run())


def test_cancel_stops_generation_and_preserves_cancellation():
    async def run():
        engine = make_tts()
        ws = Socket([])
        task = asyncio.create_task(engine._stream_on_ws(ws, {}, APIConnectOptions(), Mock(), None))
        await ws.waiting.wait()
        ws.messages = iter([pcm(b"\0\0"), event({"type": "cancelled"})])
        task.cancel()
        # Official plugin returns True for a clean cancel; _stream_synthesis
        # returns the socket to the pool before re-raising CancelledError.
        assert await task is True
        assert {"type": "cancel"} in ws.sent
        await engine.aclose()

    asyncio.run(run())


def test_engine_shutdown_cancels_active_sentence():
    async def run():
        engine = make_tts()
        ws = Socket([])

        @asynccontextmanager
        async def connection(**kwargs):
            yield ws

        engine._pool.connection = connection
        stream = engine.synthesize("Hello.", conn_options=APIConnectOptions(max_retry=0))
        await ws.waiting.wait()
        ws.messages = iter([event({"type": "cancelled"})])
        await engine.aclose()
        assert {"type": "cancel"} in ws.sent
        assert stream.done

    asyncio.run(run())


def test_the_voice_is_given_the_spelling_it_reads_correctly():
    # TCY, 1 Oct 2026: "Read Aloud" was said "Red Aloud", and "DE" as the Hindi word; TCY
    # #28: an acronym is spelt letter by letter for the voice (``speech_units``).
    engine = make_tts()
    assert engine.voice_text("Read Aloud is one task.") == "Reed Aloud is one task."
    assert engine.voice_text("You read aloud, once.") == "You reed aloud, once."
    assert engine.voice_text("The letters DE come next.") == "The letters D E come next."
    assert engine.voice_text("PTE or IELTS?") == "P T E or IELTS?"
    # Whole words only: other words and Hindi are left alone.
    assert engine.voice_text("I have read it. Mujhe de do. Deal.") == (
        "I have read it. Mujhe de do. Deal."
    )

    async def run():
        ws = Socket([pcm(b"\x01\x00"), event({"type": "done"})])

        @asynccontextmanager
        async def connection(**kwargs):
            yield ws

        engine._pool.connection = connection
        stream = engine.synthesize("Read Aloud.", conn_options=APIConnectOptions(max_retry=0))
        async with stream:
            _frames = [item.frame async for item in stream]
        assert ws.sent[0]["text"] == "Reed Aloud."
        await engine.aclose()

    asyncio.run(run())


def test_the_voice_is_one_fixed_description_for_the_whole_lesson():
    # TCY demo feedback: the accent drifted when the description changed per turn. The tone
    # names remain for the log; none of them carries a description any more.
    rumik = PROVIDERS["speechOut"]
    engine = make_tts()
    assert engine._opts.description == rumik["description"]
    assert "Indian English" in rumik["description"]
    assert not hasattr(engine, "set_tone")
    assert all("description" not in preset for preset in rumik["tones"]["presets"].values())


# -- the turn's own stream: one request per sentence, each sentence timed by its audio ------


def _seconds(engine, data: bytes) -> float:
    return len(data) / (2 * engine.sample_rate)


def test_capabilities_say_the_stream_is_ours_and_timed():
    engine = make_tts()
    assert engine.capabilities.streaming is True
    assert engine.capabilities.aligned_transcript is True
    # Figures are said as words by the voice only; the caption keeps them as written.
    assert engine.voice_text("You get 40 seconds.") == "You get forty seconds."
    engine.update_options(language="hi")
    assert engine.voice_text("कुल 55 छात्र हैं।") == "कुल 55 छात्र हैं।"


def test_the_voice_is_never_handed_a_symbol():
    # Live, 5 Nov 2026: "memorised → Content 0" reached Mulberry with its arrow.
    engine = make_tts()
    assert engine.voice_text("Memorised → Content 0.") == "Memorised to Content zero."
    engine.update_options(language="hi")
    assert engine.voice_text("याद किया → Content 0।") == "याद किया Content 0।"


def test_each_sentence_is_timed_by_its_audio_bytes_its_pause_and_its_gap():
    from livekit.agents.types import USERDATA_TIMED_TRANSCRIPT

    from tutor_agent.speech_markers import Sentence, letters
    from tutor_agent.voice_pauses import PAUSES

    async def run():
        engine = make_tts()
        rate = engine.sample_rate
        audio = [
            b"\x01\x00" * (rate * 6 // 10),
            b"\x01\x00" * (rate * 9 // 10),
            b"\x01\x00" * (rate // 2),
        ]
        ws = ScriptedSocket([[pcm(data), event({"type": "done"})] for data in audio])
        _pooled(engine, ws)
        metrics = []
        engine.on("metrics_collected", metrics.append)
        texts = [
            "The first sentence is right here.",
            "It runs for 55 seconds in all.",
            "Is that the third one you heard?",
        ]
        PAUSES.clear()
        PAUSES.before(texts[2])
        stream = engine.stream(conn_options=APIConnectOptions(max_retry=0))
        for text in texts:
            stream.push_text(text + " ")
        stream.end_input()
        frames = [item.frame async for item in stream]
        await stream.aclose()
        await engine.aclose()
        return engine, audio, texts, ws, metrics, frames

    engine, audio, texts, ws, metrics, frames = asyncio.run(run())
    gap = engine.gap_ms / 1000
    pause = engine.silences().pause_ms / 1000
    records = [r for f in frames for r in f.userdata.get(USERDATA_TIMED_TRANSCRIPT, [])]
    starts = [r for r in records if str(r) != " "]
    ends = [r for r in records if str(r) == " "]
    # One request per sentence, the voice's words for the figure, the caption's on the record.
    assert [request["text"] for request in ws.sent] == [
        texts[0], "It runs for fifty-five seconds in all.", texts[2]
    ]
    assert [str(r) for r in starts] == texts
    expected_start, letters_from = 0.0, 0
    for index, (record, end, data, text) in enumerate(zip(starts, ends, audio, texts, strict=True)):
        if index == 2:
            expected_start += pause  # the question is owed its pause, before it
        sentence = record.tutor_sentence
        assert isinstance(sentence, Sentence) and end.tutor_sentence is sentence
        assert (sentence.index, sentence.letters_from, sentence.letters) == (
            index, letters_from, letters(text)
        )
        assert record.start_time == pytest.approx(expected_start)
        assert sentence.end_s == pytest.approx(expected_start + _seconds(engine, data))
        assert end.start_time == pytest.approx(sentence.end_s)
        expected_start = sentence.end_s + gap
        letters_from += letters(text)
    # The estimate is the voice's measured pace: none before its first sentence.
    assert starts[0].tutor_sentence.estimate_s is None
    assert starts[1].tutor_sentence.estimate_s == pytest.approx(
        letters(texts[1]) * _seconds(engine, audio[0]) / letters(texts[0])
    )
    # The audio is every sentence, its gap after it and the pause before the question, and
    # the framework's own end-of-segment marker (a hundredth of a second of silence).
    total = sum(float(f.duration) for f in frames)
    expected = sum(_seconds(engine, d) for d in audio) + 3 * gap + pause
    assert expected <= total <= expected + 0.011
    # Each request reports what Rumik was sent and the audio it returned.
    assert [m.characters_count for m in metrics] == [len(r["text"]) for r in ws.sent]
    assert [m.audio_duration for m in metrics] == pytest.approx(
        [_seconds(engine, d) for d in audio]
    )
    assert all(m.metadata.model_provider == "rumik" for m in metrics)


def test_a_sentence_is_sent_again_only_before_its_first_byte():
    from tutor_agent.plugins.rumik_tts import _CountingEmitter

    def requests(ws):
        return [r["text"] for r in ws.sent if "text" in r]

    async def run():
        engine = make_tts()
        assert engine._config["requestRetries"] == 1
        # The socket goes before any audio: the request is sent once more and succeeds.
        ws = ScriptedSocket([
            [SimpleNamespace(type=aiohttp.WSMsgType.CLOSED, data=None)],
            [pcm(b"\x01\x00" * 4), event({"type": "done"})],
        ])
        _pooled(engine, ws)
        inner = Mock()
        counting = _CountingEmitter(inner)
        await engine._request("Hello there.", engine._opts, APIConnectOptions(), counting)
        assert requests(ws) == ["Hello there."] * 2
        assert counting.pushed == 8 and inner.push.call_count == 1
        # Audio went out, then the connection failed retryably: never sent again, since a
        # second request would say the sentence twice.
        late = ScriptedSocket([
            [pcm(b"\x01\x00" * 4), aiohttp.ClientConnectionError("dropped")],
            [pcm(b"\x01\x00" * 4), event({"type": "done"})],
        ])
        _pooled(engine, late)
        with pytest.raises(APIStatusError) as failed:
            await engine._request(
                "Hello again.", engine._opts, APIConnectOptions(), _CountingEmitter(Mock())
            )
        assert failed.value.retryable and failed.value.body is None
        assert requests(late) == ["Hello again."]
        # A failure that is not retryable is not sent again either.
        refused = ScriptedSocket([[event({"type": "error", "error": "no", "status": 503})]])
        _pooled(engine, refused)
        with pytest.raises(APIStatusError):
            await engine._request(
                "Once.", engine._opts, APIConnectOptions(), _CountingEmitter(Mock())
            )
        assert requests(refused) == ["Once."]
        # Twice before any byte: the one retry is spent and the failure stands.
        twice = ScriptedSocket([
            [SimpleNamespace(type=aiohttp.WSMsgType.CLOSED, data=None)],
            [SimpleNamespace(type=aiohttp.WSMsgType.CLOSED, data=None)],
        ])
        _pooled(engine, twice)
        with pytest.raises(APIStatusError):
            await engine._request(
                "Twice.", engine._opts, APIConnectOptions(), _CountingEmitter(Mock())
            )
        assert requests(twice) == ["Twice."] * 2
        await engine.aclose()

    asyncio.run(run())


def test_a_barge_in_cancels_the_sentence_being_generated():
    async def run():
        engine = make_tts()
        ws = ScriptedSocket([[pcm(b"\x01\x00" * 4)]])  # audio, then nothing: still generating
        _pooled(engine, ws)
        stream = engine.stream(conn_options=APIConnectOptions(max_retry=0))
        stream.push_text("The sentence that is still being generated. ")
        stream.end_input()
        await ws.waiting.wait()
        await stream.aclose()
        assert {"type": "cancel"} in ws.sent
        await engine.aclose()

    asyncio.run(run())


# -- the voice loop, measured (latency step 0) ----------------------------------------------


@pytest.fixture
def on_loop_time(monkeypatch):
    """The voice's clock is the event loop's, and so is the clock LiveKit's pool counts a
    socket's age by, so a ``VirtualClockLoop`` run measures the seconds its sleeps stand for.
    Returns the loop to run on."""
    import time as wall

    from support import VirtualClockLoop
    from tutor_agent.plugins import rumik_tts

    loop = VirtualClockLoop()
    monkeypatch.setattr(rumik_tts, "time", SimpleNamespace(monotonic=loop.time, time=wall.time))
    monkeypatch.setattr(
        rumik_tts.lk_pool, "time", SimpleNamespace(time=loop.time, perf_counter=loop.time)
    )
    yield loop
    loop.close()


async def _turn(engine, *sentences: str, gap: float = 0.0) -> None:
    """One tutor turn through the voice's own stream, its sentences ``gap`` apart."""
    stream = engine.stream(conn_options=APIConnectOptions(max_retry=0))
    for sentence in sentences:
        stream.push_text(sentence)
        await asyncio.sleep(gap)
    stream.end_input()
    _frames = [item async for item in stream]
    await stream.aclose()


def test_a_turns_first_sentence_reports_its_first_byte_and_a_socket_it_had_to_open(
    on_loop_time,
):
    """The voice's own first byte for a turn's first sentence, and whether its request had
    to open a socket before it could be sent, go to the session's observer (its ``speech``
    brain lines): numbers and flags, never the words. The request that opened a socket is
    reported on its own as well."""
    from support import RumikServer

    async def run():
        server = RumikServer(open_s=1.5, first_byte_s=0.4)
        engine = server.serve(make_tts())
        seen = []
        engine.observer = lambda what, **fields: seen.append((what, fields))
        await asyncio.sleep(3.0)
        await _turn(engine, "The first turn opens the socket. ", "Then it says this one. ")
        await asyncio.sleep(5.0)
        await _turn(engine, "The second turn finds it open. ", "And says this as well. ")
        await engine.aclose()
        return seen, server

    seen, server = on_loop_time.run_until_complete(run())
    assert [what for what, _fields in seen] == ["request_opened", "first_byte", "first_byte"]
    (_, opened), (_, first), (_, second) = seen
    assert opened == {"ttfb": pytest.approx(1.9), "resent": False, "quiet": 3.0}
    assert first == {"ttfb": pytest.approx(1.9), "reopened": True, "quiet": 3.0}
    assert second == {"ttfb": pytest.approx(0.4), "reopened": False, "quiet": 5.0}
    assert len(server.sockets) == 1


def test_a_socket_the_pool_opened_ahead_is_no_turns_reopen(on_loop_time):
    from support import RumikServer

    async def run():
        server = RumikServer(open_s=1.5, first_byte_s=0.4)
        engine = server.serve(make_tts())
        seen = []
        engine.observer = lambda what, **fields: seen.append(fields)
        engine.prewarm()  # as LiveKit does when the session starts
        await asyncio.sleep(2.0)
        await _turn(engine, "The greeting finds a socket open. ")
        await engine.aclose()
        return seen

    (first,) = on_loop_time.run_until_complete(run())
    assert first["reopened"] is False and first["ttfb"] == pytest.approx(0.4)


# -- the voice keeps its own socket fresh -------------------------------------------------------

#: How long the pooled socket may be idle, and how old it may grow, before the keeper
#: replaces it.
IDLE_REFRESH = PROVIDERS["speechOut"]["idleRefreshSeconds"]
AGE_REFRESH = PROVIDERS["speechOut"]["ageRefreshSeconds"]
#: Production, 3 Nov 2026 (30b8ffda, us-west2 to Rumik): opening a socket took about 1.5 s
#: and a warm socket's first byte about 0.4 s; Rumik closed a socket idle for about 25 s.
OPEN_S, FIRST_BYTE_S, IDLE_CLOSE_S = 1.5, 0.4, 25.0
#: The tutor's question, then the learner's quiet: Rumik has closed the socket it used.
QUIET_S = 31.0


@pytest.fixture
def no_keeper(monkeypatch):
    """The voice without its keeper: the control, the voice as it was before it kept its
    socket fresh."""
    from tutor_agent.plugins import rumik_tts

    monkeypatch.setattr(rumik_tts.TTS, "_start_keeping", lambda _self: None)


def _rumik(**overrides):
    from support import RumikServer

    timings = {"open_s": OPEN_S, "first_byte_s": FIRST_BYTE_S, "idle_close_s": IDLE_CLOSE_S}
    return RumikServer(**{**timings, **overrides})


def _voice(server):
    engine = server.serve(make_tts())
    seen = []

    def observe(what, **fields):
        seen.append((what, {"at": asyncio.get_running_loop().time(), **fields}))

    engine.observer = observe
    return engine, seen


def _voice_lines(seen, what):
    return [fields for name, fields in seen if name == what]


def _at_most_two_open(server) -> bool:
    moments = [s.opened_at for s in server.sockets] + [
        s.closed_at for s in server.sockets if s.closed_at is not None
    ]
    return max(server.open_at(moment) for moment in moments) <= 2


def _spoken_after_quiet(on_loop_time):
    """A question, then ``QUIET_S`` of quiet, then the tutor speaks again on its own (the
    listening line, its next beat): the voice's lines, the server, the warnings."""

    async def run():
        server = _rumik()
        engine, seen = _voice(server)
        engine.prewarm()  # as LiveKit does when the session starts
        await asyncio.sleep(2.0)
        await _turn(engine, "What keeps a listener with you, do you think? ")
        await asyncio.sleep(QUIET_S)
        await _turn(engine, "I'm listening, take your time. ")
        await engine.aclose()
        return seen, server

    return on_loop_time.run_until_complete(run())


def test_without_the_keeper_the_tutor_speaking_after_a_long_quiet_opens_a_socket_first(
    on_loop_time, no_keeper, caplog,
):
    """The control, as the live session of 4 Nov 2026 met it (85492cd4: the listening line
    5 of 5, the next beat after a long reply 3 of 3): the line's sentence is sent on the
    socket Rumik closed, sent again on one it opens first, and its first byte comes an
    opening late."""
    caplog.set_level(logging.WARNING, logger="tutor-agent")
    seen, server = _spoken_after_quiet(on_loop_time)
    _first, after_quiet = _voice_lines(seen, "first_byte")
    assert after_quiet["reopened"] is True and after_quiet["quiet"] >= QUIET_S
    assert after_quiet["ttfb"] == pytest.approx(OPEN_S + FIRST_BYTE_S)
    (opened,) = _voice_lines(seen, "request_opened")
    assert opened["resent"] is True
    assert any("rumik sentence sent again" in r.getMessage() for r in caplog.records)
    assert server.texts()[-2:] == ["I'm listening, take your time."] * 2


def test_the_keeper_has_a_fresh_socket_waiting_however_the_tutor_comes_to_speak(
    on_loop_time, caplog,
):
    """The keeper replaces the pooled socket once it has been idle ``idleRefreshSeconds``,
    before Rumik's own close: the line said after the quiet goes once, on an open socket,
    with no wait for an opening, and nothing was asked of the session to make it so. The
    old socket is closed (Rumik told first) once the fresh one is pooled."""
    caplog.set_level(logging.WARNING, logger="tutor-agent")
    seen, server = _spoken_after_quiet(on_loop_time)
    _first, after_quiet = _voice_lines(seen, "first_byte")
    assert after_quiet["reopened"] is False
    assert after_quiet["ttfb"] == pytest.approx(FIRST_BYTE_S)
    assert not _voice_lines(seen, "request_opened")
    assert not any("rumik sentence sent again" in r.getMessage() for r in caplog.records)
    first_refresh = _voice_lines(seen, "voice_refresh")[0]
    question_done = 2.0 + FIRST_BYTE_S
    assert first_refresh == {
        "at": pytest.approx(question_done + IDLE_REFRESH + OPEN_S), "why": "quiet",
        "quiet": IDLE_REFRESH, "age": 21, "seconds": pytest.approx(OPEN_S), "ok": True,
    }
    used, fresh = server.sockets
    assert {"type": "close"} in used.sent and used.closed_at == first_refresh["at"]
    assert [p["text"] for p in fresh.sent if "text" in p] == ["I'm listening, take your time."]
    assert _at_most_two_open(server)


def test_an_idle_voice_opens_at_most_one_socket_per_idle_limit_and_holds_two_at_most(
    on_loop_time,
):
    """The keeper's cost: on a voice that says nothing, a fresh socket every
    ``idleRefreshSeconds`` and an opening (at most 60 / ``idleRefreshSeconds`` a minute),
    two sockets open only while one replaces the other, every replaced one closed."""

    async def run():
        server = _rumik()
        engine, seen = _voice(server)
        engine.prewarm()
        await asyncio.sleep(120.0)
        await engine.aclose()
        return seen, server

    seen, server = on_loop_time.run_until_complete(run())
    refreshed = [fields["at"] for fields in _voice_lines(seen, "voice_refresh")]
    period = IDLE_REFRESH + OPEN_S
    assert refreshed == [pytest.approx(OPEN_S + period * n) for n in range(1, 6)]
    per_minute = 60 / IDLE_REFRESH
    assert len(server.mints) - 1 <= per_minute * 120 / 60
    assert _at_most_two_open(server)
    assert all(s.closed and {"type": "close"} in s.sent for s in server.sockets)


def test_a_request_that_comes_while_a_fresh_socket_opens_uses_the_old_one_at_once(
    on_loop_time,
):
    """Make before break: the old socket stays pooled while the fresh one opens, so a sentence
    that comes then is sent on it with no wait. The fresh socket takes its place as it
    opens; the old one, still carrying that sentence, is closed only once the sentence is
    done, and the next sentence goes on the fresh one."""
    generating = 2.0

    async def run():
        server = _rumik(first_byte_s=generating)
        engine, seen = _voice(server)
        engine.prewarm()
        await asyncio.sleep(2.0)
        await _turn(engine, "What keeps a listener with you, do you think? ")
        question_done = asyncio.get_running_loop().time()
        await asyncio.sleep(IDLE_REFRESH + 0.5)  # the keeper is opening the fresh socket
        await _turn(engine, "Take your time, I'm listening. ")
        await asyncio.sleep(1.0)
        await _turn(engine, "Go on whenever you are ready. ")
        await engine.aclose()
        return seen, server, question_done

    seen, server, question_done = on_loop_time.run_until_complete(run())
    mid, after = _voice_lines(seen, "first_byte")[1:]
    assert mid["reopened"] is False and mid["ttfb"] == pytest.approx(generating)
    assert after["reopened"] is False and after["ttfb"] == pytest.approx(generating)
    (refreshed,) = _voice_lines(seen, "voice_refresh")
    assert refreshed["ok"] is True
    assert refreshed["at"] == pytest.approx(question_done + IDLE_REFRESH + OPEN_S)
    old, fresh = server.sockets
    assert [p["text"] for p in old.sent if "text" in p][-1] == "Take your time, I'm listening."
    mid_done = question_done + IDLE_REFRESH + 0.5 + generating
    assert refreshed["at"] < mid_done <= old.closed_at  # never closed under its sentence
    assert {"type": "cancel"} not in old.sent
    assert [p["text"] for p in fresh.sent if "text" in p] == ["Go on whenever you are ready."]
    assert _at_most_two_open(server)


def test_a_barge_in_while_a_fresh_socket_opens_cancels_on_the_old_one_and_the_fresh_one_is_kept(
    on_loop_time,
):
    """The learner cuts the tutor while the keeper is opening a fresh socket: the cut sentence
    is cancelled on the socket that carries it (Rumik is told), the swap completes, and the
    next sentence goes on the fresh socket with no opening."""

    async def run():
        server = _rumik(first_byte_s=2.0)
        engine, seen = _voice(server)
        engine.prewarm()
        await asyncio.sleep(2.0)
        await _turn(engine, "What keeps a listener with you, do you think? ")
        await asyncio.sleep(IDLE_REFRESH + 0.5)  # the keeper is opening the fresh socket
        stream = engine.stream(conn_options=APIConnectOptions(max_retry=0))
        stream.push_text("A sentence the learner talks over. ")
        stream.end_input()
        await asyncio.sleep(0.5)
        await stream.aclose()  # the barge-in
        await asyncio.sleep(3.0)
        await _turn(engine, "Yes, go ahead. ")
        await engine.aclose()
        return seen, server

    seen, server = on_loop_time.run_until_complete(run())
    old, fresh = server.sockets
    assert {"type": "cancel"} in old.sent and old.closed
    (refreshed,) = _voice_lines(seen, "voice_refresh")
    assert refreshed["ok"] is True
    last = _voice_lines(seen, "first_byte")[-1]
    assert last["reopened"] is False and last["ttfb"] == pytest.approx(2.0)
    assert [p["text"] for p in fresh.sent if "text" in p] == ["Yes, go ahead."]
    assert not _voice_lines(seen, "request_opened")


def test_a_socket_a_request_holds_is_never_touched_and_its_sentence_never_cut(on_loop_time):
    """While a request is in flight the keeper starts nothing, however long the socket was
    quiet before it: the sentence is said whole on the socket it took, and the quiet counts
    again from its end."""
    generating = 8.0

    async def run():
        server = _rumik(first_byte_s=generating)
        engine, seen = _voice(server)
        engine.prewarm()  # opened at OPEN_S, idle from then
        await asyncio.sleep(IDLE_REFRESH - 1.0)
        began = asyncio.get_running_loop().time()
        await _turn(engine, "A long sentence the voice is saying now. ")
        await asyncio.sleep(IDLE_REFRESH + 2.0)
        await engine.aclose()
        return seen, server, began

    seen, server, began = on_loop_time.run_until_complete(run())
    said = began + generating
    (refreshed,) = _voice_lines(seen, "voice_refresh")
    assert refreshed["at"] == pytest.approx(said + IDLE_REFRESH + OPEN_S)
    assert server.mints[1] == pytest.approx(said + IDLE_REFRESH)
    old = server.sockets[0]
    assert [p["text"] for p in old.sent if "text" in p] == [
        "A long sentence the voice is saying now."
    ]
    assert {"type": "cancel"} not in old.sent


def test_a_voice_quiet_for_less_than_the_limit_opens_nothing(on_loop_time):
    """A tutor that speaks within ``idleRefreshSeconds`` of its last sentence costs nothing:
    one socket says everything and the keeper reports nothing."""

    async def run():
        server = _rumik()
        engine, seen = _voice(server)
        engine.prewarm()
        await asyncio.sleep(2.0)
        for _ in range(4):
            await _turn(engine, "A sentence, then a short quiet. ")
            await asyncio.sleep(IDLE_REFRESH - 1)
        await engine.aclose()
        return seen, server

    seen, server = on_loop_time.run_until_complete(run())
    assert not _voice_lines(seen, "voice_refresh") and not _voice_lines(seen, "request_opened")
    assert len(server.sockets) == 1 and len(server.mints) == 1
    assert {f["reopened"] for f in _voice_lines(seen, "first_byte")} == {False}


def test_a_refresh_that_fails_leaves_the_old_socket_and_waits_for_the_voice_to_speak(
    on_loop_time, caplog,
):
    """Rumik refuses the fresh socket: the old one stays pooled, the failure is reported once,
    and nothing more is opened however long the quiet lasts (no retry storm). The next
    sentence takes today's path (Rumik has closed the old socket, so it is sent again on one
    it opens itself), and once the voice has spoken the keeper keeps it fresh again."""
    caplog.set_level(logging.WARNING, logger="tutor-agent")

    async def run():
        server = _rumik()
        engine, seen = _voice(server)
        engine.prewarm()
        await asyncio.sleep(2.0)
        await _turn(engine, "What keeps a listener with you, do you think? ")
        server.refuse(1)
        await asyncio.sleep(120.0)
        mints_while_quiet = len(server.mints)
        await _turn(engine, "Shall we try that again together? ")
        spoke = asyncio.get_running_loop().time()
        await asyncio.sleep(IDLE_REFRESH + OPEN_S + 1)
        await engine.aclose()
        return seen, server, mints_while_quiet, spoke

    seen, server, mints_while_quiet, spoke = on_loop_time.run_until_complete(run())
    failed, recovered = _voice_lines(seen, "voice_refresh")
    assert failed["ok"] is False and recovered["ok"] is True
    assert mints_while_quiet == 2  # the prewarm's and the one refused
    warnings = [r.getMessage() for r in caplog.records if "not refreshed" in r.getMessage()]
    assert warnings == ["rumik socket not refreshed reason=APIConnectionError"]
    after = _voice_lines(seen, "first_byte")[-1]
    assert after["reopened"] is True
    (opened,) = _voice_lines(seen, "request_opened")
    assert opened["resent"] is True
    assert recovered["at"] == pytest.approx(spoke + IDLE_REFRESH + OPEN_S)


def test_the_keeper_replaces_a_socket_before_the_pool_would_expire_it_on_a_request(
    on_loop_time,
):
    """A voice that is never quiet for ``idleRefreshSeconds`` still never meets the pool's
    maximum age on a request's path: the keeper replaces the idle socket once it is
    ``ageRefreshSeconds`` old, and no request opens a socket."""
    seen, server = on_loop_time.run_until_complete(_every_fifteen_seconds(330.0))
    assert not _voice_lines(seen, "request_opened")
    (aged,) = _voice_lines(seen, "voice_refresh")
    assert aged["why"] == "age" and aged["ok"] is True
    assert AGE_REFRESH <= aged["age"] < AGE_REFRESH + 16 and aged["quiet"] < IDLE_REFRESH
    assert {f["reopened"] for f in _voice_lines(seen, "first_byte")} == {False}


def test_without_the_keeper_the_pool_expires_a_socket_on_a_requests_path_not_closing_it_there(
    on_loop_time, no_keeper,
):
    """The control: LiveKit's pool replaces a socket past its maximum age inside the request
    that next asks for one, which opens a fresh one first. Closing the old one (a round trip
    here, which the pool runs inside the next request's ``get``) is on no request's path: the
    request that opened the socket waited for the opening and its sentence, the next one for
    its sentence alone."""
    seen, server = on_loop_time.run_until_complete(
        _every_fifteen_seconds(330.0, close_s=0.3)
    )
    (opened,) = _voice_lines(seen, "request_opened")
    assert opened["resent"] is False and opened["ttfb"] == pytest.approx(OPEN_S + FIRST_BYTE_S)
    assert _voice_lines(seen, "first_byte")[-1]["ttfb"] == pytest.approx(FIRST_BYTE_S)
    assert server.sockets[0].closed and len(server.sockets) == 2


async def _every_fifteen_seconds(seconds: float, **server_overrides):
    """A voice that says a sentence every fifteen seconds for ``seconds``: never quiet for
    ``idleRefreshSeconds``."""
    server = _rumik(**server_overrides)
    engine, seen = _voice(server)
    engine.prewarm()
    await asyncio.sleep(2.0)
    while asyncio.get_running_loop().time() < seconds:
        await _turn(engine, "Another sentence of the lesson. ")
        await asyncio.sleep(15.0)
    await engine.aclose()
    return seen, server


def test_a_deadline_the_loop_wakes_for_a_hair_early_is_still_due(on_loop_time, monkeypatch):
    """asyncio runs a timer up to its clock's resolution early without moving the clock, so
    a remaining wait of a float's crumb would be computed again and again, at one instant,
    forever (the real-path harness spun so on 4 Nov 2026). A wait that ran to its deadline
    is what it waited for being due."""
    from tutor_agent.plugins import rumik_tts

    crumb = 1e-12
    monkeypatch.setattr(rumik_tts.TTS, "_socket_quiet", lambda _self, _ws: IDLE_REFRESH - crumb)
    tend = rumik_tts.TTS._tend
    rounds = []

    async def counted(self, *args):
        rounds.append(1)
        if len(rounds) > 50:
            raise RuntimeError("the keeper is spinning")
        return await tend(self, *args)

    monkeypatch.setattr(rumik_tts.TTS, "_tend", counted)

    async def run():
        server = _rumik()
        engine, seen = _voice(server)
        engine.prewarm()
        await asyncio.sleep(2 * OPEN_S + 1.0)  # the socket opens, then one replaces it
        await engine.aclose()
        return seen

    seen = on_loop_time.run_until_complete(run())
    assert _voice_lines(seen, "voice_refresh") and len(rounds) <= 50


def test_two_requests_at_once_leave_one_idle_socket(on_loop_time):
    """Two turns spoken at once each take a socket (the second opens one); once both are
    done the pool keeps one idle socket, and the keeper keeps that one fresh."""

    async def run():
        server = _rumik()
        engine, seen = _voice(server)
        engine.prewarm()
        await asyncio.sleep(2.0)
        await asyncio.gather(
            _turn(engine, "One turn speaking now. "), _turn(engine, "Another at once. ")
        )
        await asyncio.sleep(1.0)
        idle_after = server.open_at(asyncio.get_running_loop().time())
        await asyncio.sleep(IDLE_REFRESH + OPEN_S + 1)
        await engine.aclose()
        return seen, server, idle_after

    seen, server, idle_after = on_loop_time.run_until_complete(run())
    assert len(_voice_lines(seen, "request_opened")) == 1
    assert idle_after == 1
    assert len(_voice_lines(seen, "voice_refresh")) == 1


def test_closing_the_voice_stops_the_keeper_mid_refresh_and_it_costs_nothing_after(
    on_loop_time,
):
    """``aclose`` while a fresh socket is still opening: the keeper stops there and then,
    every socket is closed, and nothing is opened afterwards, however long the loop runs.
    A voice that never opened a socket never had a keeper."""

    async def run():
        never_used = make_tts()
        server = _rumik()
        engine, _seen = _voice(server)
        engine.prewarm()
        await asyncio.sleep(2.0)
        server.open_s = 60.0  # the keeper's opening will take a minute
        await asyncio.sleep(IDLE_REFRESH + 1.0)
        await engine.aclose()
        closed_at = asyncio.get_running_loop().time()
        mints = len(server.mints)
        await asyncio.sleep(120.0)
        await never_used.aclose()
        return engine, server, closed_at, mints, never_used

    engine, server, closed_at, mints, never_used = on_loop_time.run_until_complete(run())
    assert engine._keeper.cancelled() and closed_at < 60
    assert mints == 2 and len(server.mints) == 2 and len(server.sockets) == 1
    assert all(s.closed for s in server.sockets)
    assert never_used._keeper is None


# -- each sentence goes to the voice as the lesson releases it --------------------------------


def _requests_of(on_loop_time, *pieces: str, gap: float = 1.0):
    """Each piece pushed ``gap`` apart from 1 s, on a warm socket: when each request went."""
    from support import RumikServer

    async def run():
        server = RumikServer(first_byte_s=0.4)
        engine = server.serve(make_tts())
        engine.prewarm()
        await asyncio.sleep(1.0)
        await _turn(engine, *pieces, gap=gap)
        await engine.aclose()
        return server.requests()

    return on_loop_time.run_until_complete(run())


def test_a_sentence_the_lesson_released_goes_to_the_voice_before_the_next_begins(on_loop_time):
    """Latency step 1 (4 Nov 2026): LiveKit's tokenizer alone kept a sentence until the next
    began, one sentence of generation late. A piece that ends a sentence is the voice's at
    once; the requests are the sentences they were."""
    requests = _requests_of(
        on_loop_time,
        "The first sentence of the turn is here.", " And the second one follows it closely.",
        gap=2.0,
    )
    assert requests == [
        (pytest.approx(1.0), "The first sentence of the turn is here."),
        (pytest.approx(3.0), "And the second one follows it closely."),
    ]


def test_a_clause_waits_for_the_rest_of_its_sentence(on_loop_time):
    """The caption path may cut at a clause; a request is still a whole sentence, sent once
    its end has come."""
    requests = _requests_of(
        on_loop_time, "That is the idea of this part, ", "put plainly.",
        " Keep the reading steady and even.",
    )
    assert requests == [
        (pytest.approx(2.0), "That is the idea of this part, put plainly."),
        (pytest.approx(3.0), "Keep the reading steady and even."),
    ]


def test_a_short_sentence_is_a_request_of_its_own(on_loop_time):
    """What changed with the hand-off: a sentence under the tokenizer's 20 characters was
    sent with the one after it; released whole, it goes alone, followed by its gap."""
    requests = _requests_of(on_loop_time, "Exactly.", " A slash is a short pause here.")
    assert [text for _at, text in requests] == ["Exactly.", "A slash is a short pause here."]
    assert requests[0][0] == pytest.approx(1.0)


def _through_the_session(on_loop_time, transforms, released, *, gap: float = 1.0):
    """``released`` as ``LiveLesson.stream`` yields it, ``gap`` apart from 1 s, through
    ``transforms`` and the voice node's marker timeline into the voice, as LiveKit's default
    ``tts_node`` forwards it: when each request went."""
    from livekit.agents.voice.transcription.text_transforms import _apply_text_transforms

    from support import RumikServer
    from tutor_agent.speech_markers import SpeechMarkerTimeline

    async def lesson():
        for number, piece in enumerate(released):
            if number:
                await asyncio.sleep(gap)
            yield piece

    async def run():
        server = RumikServer(first_byte_s=0.4)
        engine = server.serve(make_tts())
        engine.prewarm()
        await asyncio.sleep(1.0)
        stream = engine.stream(conn_options=APIConnectOptions(max_retry=0))

        async def forward():
            timeline = SpeechMarkerTimeline()
            async for chunk in timeline.speech(_apply_text_transforms(lesson(), transforms)):
                stream.push_text(chunk)
            stream.end_input()

        feeding = asyncio.create_task(forward())
        _frames = [item async for item in stream]
        await feeding
        await stream.aclose()
        await engine.aclose()
        return server.requests()

    return on_loop_time.run_until_complete(run())


#: A feedback turn as the lesson releases it: whole sentences, a board marker in each.
RELEASED = (
    "Exactly, a pause marks the end of a thought group.",
    " [[s1b2]]Keep each **group** together when you read it aloud.",
    " What do you think matters most here?",
)


def test_through_the_sessions_text_path_each_released_sentence_goes_as_it_arrives(
    on_loop_time,
):
    """The session's own path from the lesson to the voice: each released sentence is sent
    the moment it is released, a board marker holds nothing back, markdown inside a
    sentence is still taken out, and the markers never reach the voice."""
    from tutor_agent.livekit_session import TTS_TEXT_TRANSFORMS

    requests = _through_the_session(on_loop_time, list(TTS_TEXT_TRANSFORMS), RELEASED)
    assert requests == [
        (pytest.approx(1.0), "Exactly, a pause marks the end of a thought group."),
        (pytest.approx(2.0), "Keep each group together when you read it aloud."),
        (pytest.approx(3.0), "What do you think matters most here?"),
    ]


def test_livekits_markdown_filter_over_the_stream_held_the_turn_back(on_loop_time):
    """The control: with LiveKit's filter over the whole stream, a sentence's full stop
    waited for the next sentence, and past the first board marker the rest of the turn
    waited for its end. The same words went, the first of them only once the turn was
    over."""
    from tutor_agent.spoken_text import caption_stream

    requests = _through_the_session(
        on_loop_time, ["filter_markdown", "filter_emoji", caption_stream], RELEASED,
    )
    assert [text for _at, text in requests] == [
        "Exactly, a pause marks the end of a thought group.",
        "Keep each group together when you read it aloud.",
        "What do you think matters most here?",
    ]
    # Nothing went before the last sentence was released, 2 s after the first.
    assert requests[0][0] == pytest.approx(3.0)
