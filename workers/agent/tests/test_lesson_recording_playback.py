"""While a lesson recording plays, the tutor is silent and the mic is closed."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from tutor_agent.envelopes import StudentAction
from tutor_agent.lesson.blueprint import Media
from tutor_agent.livekit_session import handle_student_action, release_recording

CLIP = "22222222-2222-4222-8222-222222222222"
OTHER = "33333333-3333-4333-8333-333333333333"


def _action(kind: str, asset_id: str = CLIP) -> StudentAction:
    return StudentAction.model_validate(
        {
            "kind": "STUDENT_ACTION",
            "sessionId": "session",
            "syncEpochUs": "1",
            "action": kind,
            "assetId": asset_id,
        }
    )


def _world():
    events: list[object] = []
    engine = SimpleNamespace(
        step_media=lambda: (Media(id="A1", kind="audio", assetId=CLIP, title="Audio 1"),)
    )
    state = SimpleNamespace(
        live_lesson=SimpleNamespace(engine=engine),
        paused=False,
        media_playing=None,
        speak_in=lambda locale: None,
    )

    def interrupt(*, force: bool = False) -> None:
        events.append(("interrupt", force))

    session = SimpleNamespace(
        interrupt=interrupt,
        input=SimpleNamespace(set_audio_enabled=lambda on: events.append(("mic", on))),
    )
    return state, session, events


def _send(state, session, action: StudentAction) -> None:
    asyncio.run(handle_student_action(action, state=state, session=session, publisher=None))


def test_playing_a_lesson_recording_closes_the_mic_and_stops_the_tutor() -> None:
    state, session, events = _world()
    _send(state, session, _action("media_play"))
    assert events == [("mic", False), ("interrupt", True)]
    assert state.media_playing == CLIP

    _send(state, session, _action("media_ended"))
    assert events[-1] == ("mic", True)
    assert state.media_playing is None


def test_a_clip_that_is_not_this_steps_is_ignored_and_a_paused_lesson_stays_paused() -> None:
    state, session, events = _world()
    _send(state, session, _action("media_play", OTHER))
    assert events == [] and state.media_playing is None

    state.paused = True
    _send(state, session, _action("media_play"))
    assert events == [] and state.media_playing is None


def test_a_browser_that_leaves_mid_recording_does_not_leave_the_mic_closed() -> None:
    state, session, events = _world()
    _send(state, session, _action("media_play"))
    release_recording(state, session)
    assert events[-1] == ("mic", True) and state.media_playing is None
    # Nothing was playing: leaving changes nothing.
    release_recording(state, session)
    assert events.count(("mic", True)) == 1
