"""A voice failure at join retries the icebreaker, never regenerates a teaching beat."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tutor_agent.limits import SESSION
from tutor_agent.livekit_session import (
    _GreetingPlayback,
    handle_student_action,
    make_student_action_handler,
)
from tutor_agent.publish import TOPIC_CONTROL


@pytest.mark.parametrize("failure_path", ["exception", "event"])
def test_failed_initial_audio_retries_the_same_greeting_before_opening_the_lesson(failure_path):
    async def run():
        playback = _GreetingPlayback()
        calls, handles = [], []

        class Session:
            def say(self, text, **kwargs):
                calls.append((text, kwargs))

                async def heard():
                    if len(calls) == 1:
                        if failure_path == "exception":
                            raise RuntimeError("voice dropped")
                        assert playback.voice_failed()

                return heard()

        success = await playback.play(Session(), "Hello. What feels tricky in Read Aloud?", handles)
        return playback, success, calls, handles

    playback, success, calls, handles = asyncio.run(run())
    assert success and not playback.active and not playback.voice_failed()
    assert len(calls) == len(handles) == 2
    assert calls[0] == calls[1]
    assert calls[0][1] == {"allow_interruptions": False}


def test_an_unavailable_voice_exhausts_the_configured_retries_and_reports_failure():
    async def run():
        playback = _GreetingPlayback()
        calls, handles = [], []

        class Session:
            def say(self, text, **_kwargs):
                calls.append(text)

                async def unheard():
                    assert playback.voice_failed()

                return unheard()

        return playback, await playback.play(Session(), "The topical icebreaker?", handles), calls

    playback, success, calls = asyncio.run(run())
    assert not success and not playback.active
    assert len(calls) == int(SESSION["llm"]["lostTurnMaxRetries"]) + 1
    assert set(calls) == {"The topical icebreaker?"}


class _Handle:
    """The SDK's completion and interruption are separate signals."""

    def __init__(self):
        self.interrupted = False
        self.finished = asyncio.Event()
        self.error = None

    def exception(self):
        return self.error

    def __await__(self):
        return self.finished.wait().__await__()

    def finish(self, *, interrupted=False):
        self.interrupted = interrupted
        self.finished.set()


def test_pausing_greeting_waits_for_resume_and_replays_without_spending_voice_retries(monkeypatch):
    monkeypatch.setitem(SESSION["llm"], "lostTurnMaxRetries", 0)

    async def run():
        playback = _GreetingPlayback()
        calls, handles = [], []
        began = asyncio.Queue()

        class Session:
            def say(self, text, **_kwargs):
                calls.append(text)
                handle = _Handle()
                began.put_nowait(handle)
                return handle

        pending = asyncio.create_task(playback.play(Session(), "The topical question?", handles))
        first = await began.get()
        playback.pause()
        first.finish(interrupted=True)
        await asyncio.sleep(0)  # let the completed handle return to the resume event
        assert not pending.done() and began.empty() and len(calls) == 1
        playback.resume()
        second = await began.get()
        second.finish()
        assert await pending
        assert calls == ["The topical question?", "The topical question?"]

    asyncio.run(run())


def test_pause_before_playout_waits_without_scheduling_audio_and_close_unblocks_it():
    async def run():
        playback = _GreetingPlayback()
        playback.pause()
        session = SimpleNamespace(say=lambda *_args, **_kwargs: pytest.fail("audio while paused"))
        pending = asyncio.create_task(playback.play(session, "The topical question?", []))
        await asyncio.sleep(0)
        assert not pending.done()
        playback.close()
        assert not await pending

    asyncio.run(run())


def test_interruption_after_quick_resume_still_replays_the_question(monkeypatch):
    monkeypatch.setitem(SESSION["llm"], "lostTurnMaxRetries", 0)

    async def run():
        playback = _GreetingPlayback()
        calls = []

        class Session:
            def say(self, text, **_kwargs):
                calls.append(text)
                handle = _Handle()
                if len(calls) == 1:
                    playback.pause()
                    playback.resume()
                    handle.finish(interrupted=True)
                else:
                    handle.finish()
                return handle

        assert await playback.play(Session(), "The topical question?", [])
        assert len(calls) == 2

    asyncio.run(run())


def test_stored_speech_handle_error_is_a_failure_even_when_await_does_not_raise(monkeypatch):
    monkeypatch.setitem(SESSION["llm"], "lostTurnMaxRetries", 0)

    async def run():
        handle = _Handle()
        handle.error = RuntimeError("voice failed without raising from await")
        handle.finish()
        session = SimpleNamespace(say=lambda *_args, **_kwargs: handle)
        assert not await _GreetingPlayback().play(session, "The topical question?", [])

    asyncio.run(run())


def _packet(action, **extra):
    return SimpleNamespace(
        topic=TOPIC_CONTROL,
        participant=SimpleNamespace(identity="student"),
        data=json.dumps({
            "kind": "STUDENT_ACTION", "sessionId": "session", "syncEpochUs": "1",
            "action": action, **extra,
        }).encode(),
    )


@pytest.mark.parametrize("upload", [False, True])
def test_early_typed_or_upload_action_interrupts_at_once_and_keeps_its_reply_until_opener(
    monkeypatch, upload,
):
    async def run():
        playback = _GreetingPlayback()
        queued, taken, spoken, cuts = [], [], [], []
        state = SimpleNamespace(
            greeting_playback=playback, paused=False, active_locale="en",
        )
        session = SimpleNamespace(
            interrupt=lambda **kwargs: cuts.append(kwargs),
            say=lambda text, **kwargs: spoken.append((text, kwargs)),
        )

        async def take(action, **kwargs):
            taken.append((action, kwargs))

        monkeypatch.setattr("tutor_agent.livekit_session.handle_student_action", take)
        handler = make_student_action_handler(
            session_id="session", state=state, session=session,
            publisher=SimpleNamespace(), schedule=queued.append, control=queued.append,
            student_identity="student",
        )
        extra = {"assetId": "11111111-1111-4111-8111-111111111111"} if upload else {}
        handler(_packet("chat", text="Take me to the practice.", **extra))
        assert cuts == [{"force": True}] and queued == []
        assert bool(spoken) is upload
        playback.complete()  # startup has now opened the question that was heard
        assert len(queued) == 1
        await queued.pop()
        assert taken[0][0].text == "Take me to the practice."
        assert taken[0][0].asset_id == extra.get("assetId")
        assert taken[0][1]["attended"] is True
        playback.complete()
        assert queued == []

    asyncio.run(run())


def test_queued_resume_wakes_startup_without_calling_lesson_resume_before_the_opener():
    async def run():
        from tutor_agent.envelopes import StudentAction

        playback = _GreetingPlayback()
        playback.pause()
        live = SimpleNamespace(resume=AsyncMock())
        state = SimpleNamespace(
            greeting_playback=playback, paused=True, media_playing=None,
            live_lesson=live, persist=AsyncMock(), watch=lambda coroutine: coroutine.close(),
        )
        action = StudentAction.model_validate({
            "kind": "STUDENT_ACTION", "sessionId": "session", "syncEpochUs": "1",
            "action": "resume",
        })
        await handle_student_action(
            action, state=state, session=SimpleNamespace(), publisher=SimpleNamespace(),
        )
        assert await playback.wait_ready() and not state.paused
        live.resume.assert_not_awaited()
        playback.complete()
        await handle_student_action(
            action, state=state, session=SimpleNamespace(), publisher=SimpleNamespace(),
        )
        live.resume.assert_awaited_once()

    asyncio.run(run())


def test_live_resume_before_start_cannot_open_the_lesson_and_start_is_idempotent():
    from support import _live

    async def run():
        live, _state, _waits = _live()
        await live.resume()
        assert not live.started and not live.engine.floor_open
        await live.start()
        live.user_turn("I find reading unfamiliar words difficult.")
        def cursor():
            engine = live.engine
            return engine.stage, engine.index, engine.pending_check, live.current

        before = cursor()
        await live.start()
        assert cursor() == before

    asyncio.run(run())


def test_checkpoint_keeps_an_unheard_opener_distinct_from_a_started_lesson():
    from support import _live

    async def run():
        before, _state, _waits = _live()
        saved = before.snapshot()
        assert saved["started"] is False
        replacement, _state, _waits = _live()
        replacement.restore(saved)
        assert not replacement.started
        await replacement.resume()
        assert not replacement.started and not replacement.engine.floor_open
        await before.start()
        replacement.restore(before.snapshot())
        assert replacement.started and replacement.engine.stage == "opening"
        assert replacement.engine.pending_question == before.opener

    asyncio.run(run())
