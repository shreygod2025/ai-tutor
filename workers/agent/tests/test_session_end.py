"""How a lesson ends (TCY C10, C11): one path whatever the cause, a closing line that fits
it, ``ended`` with the reason and whether the learner can rejoin, and a learner whose
browser went away paused and welcomed back instead of the lesson being closed."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from support import HANDS_OVER, _resume_live, _state
from tutor_agent.envelopes import StudentAction, TurnState
from tutor_agent.limits import ENUMS, SESSION
from tutor_agent.livekit_session import (
    handle_student_action,
    make_student_action_handler,
    set_paused,
    welcome_back_turn,
)
from tutor_agent.publish import TOPIC_CONTROL, EnvelopePublisher
from tutor_agent.session_end import (
    CAUSES,
    CLOSING_LINES,
    ProviderErrorRun,
    SessionEnding,
    closing_line,
)

SESSION_ID = "6c233faf-ffdb-4903-a38a-e498f9182383"
LIMIT = int(SESSION["llm"]["maxUnrecoverableErrors"])


# -- fakes -------------------------------------------------------------------------------


class _Speech:
    """A speech handle: awaitable, finished when ``finish`` is called."""

    def __init__(self) -> None:
        self._done = asyncio.Event()

    def done(self) -> bool:
        return self._done.is_set()

    def finish(self) -> None:
        self._done.set()

    def __await__(self):
        return self._done.wait().__await__()


class _Session:
    def __init__(self, current: Any = None) -> None:
        self.current_speech = current
        self.said: list[str] = []
        self.interrupts = 0
        self.audio: list[bool] = []
        self.input = SimpleNamespace(set_audio_enabled=self.audio.append)

    def say(self, text: str, **_: Any) -> Any:
        self.said.append(text)
        speech = _Speech()
        speech.finish()
        return speech

    def interrupt(self, **_: Any) -> None:
        self.interrupts += 1
        if self.current_speech is not None:
            self.current_speech.finish()


class _Publisher:
    def __init__(self) -> None:
        self.states: list[dict[str, Any]] = []
        self.captions_paused = False

    async def publish_turn_state(self, state: str, **fields: Any) -> None:
        self.states.append({"state": state, **fields})


def _ending(state: Any, session: Any, publisher: Any, *, speaking: bool = False, **kw: Any):
    record: dict[str, Any] = {"reasons": [], "shutdown": []}
    ending = SessionEnding(
        session_id=SESSION_ID, state=state, session=session, publisher=publisher,
        shutdown=record["shutdown"].append, on_reason=record["reasons"].append,
        speaking=lambda: speaking, **kw,
    )
    return ending, record


def _classroom(**fields: Any) -> Any:
    live = SimpleNamespace(farewell=lambda: "Goodbye, Rakesh. Your notes are ready.")
    defaults = {"ending": False, "paused": False, "away": False, "active_locale": "en"}
    return SimpleNamespace(**{**defaults, **fields}, live_lesson=live)


# -- the causes --------------------------------------------------------------------------


def test_every_cause_ends_with_a_reason_the_contract_lists():
    reasons = set(ENUMS["endReason"])
    assert {cause.reason for cause in CAUSES.values()} <= reasons
    # What the learner can rejoin from is what the web app reopens.
    for cause in CAUSES.values():
        if cause.resumable:
            assert cause.reason in ENUMS["resumableEndReason"]


def test_each_cause_says_what_fits_it_and_the_model_says_none_of_it():
    farewell = lambda: "Well done today, see you next time!"  # noqa: E731
    assert closing_line("completed", "en", farewell) == farewell()
    timeout = closing_line("timeout", "en", farewell)
    assert timeout.startswith(CLOSING_LINES["timeout"]["en"]) and timeout.endswith(farewell())
    for cause in ("cost_cap", "unpriced", "model_down", "hearing_down"):
        for locale in ENUMS["locale"]:
            assert closing_line(cause, locale, farewell) == CLOSING_LINES[cause][locale]
    # A pause the learner can come back from says so.
    for cause in ("model_down", "hearing_down"):
        assert "Rejoin" in closing_line(cause, "en")
    # Exit, a gone voice and a session LiveKit closed say nothing.
    for cause in ("student", "voice_unavailable", "error"):
        assert closing_line(cause, "en", farewell) == ""


# -- the ending --------------------------------------------------------------------------


def test_an_ending_says_its_line_publishes_why_and_whether_they_can_rejoin_then_closes():
    async def run() -> tuple[Any, Any, _Session, _Publisher, dict[str, Any]]:
        state, session, publisher = _classroom(), _Session(), _Publisher()
        ending, record = _ending(state, session, publisher)
        await ending.end("model_down", "llm_error 6 times in a row")
        await ending.end("completed", "a second end does nothing")
        return ending, state, session, publisher, record

    ending, state, session, publisher, record = asyncio.run(run())
    assert state.ending is True and session.audio == [False]  # no new turn, speech-in off
    assert session.said == [CLOSING_LINES["model_down"]["en"]]
    assert publisher.states == [{"state": "ended", "reason": "error", "resumable": True}]
    assert record == {"reasons": ["error"], "shutdown": ["llm_error 6 times in a row"]}
    assert ending.sent and ending.cause == "model_down"


def test_a_finished_lesson_says_the_lesson_s_own_goodbye_and_is_not_resumable():
    async def run() -> tuple[_Session, _Publisher]:
        state, session, publisher = _classroom(), _Session(), _Publisher()
        ending, _ = _ending(state, session, publisher)
        await ending.end("completed", "lesson completed")
        return session, publisher

    session, publisher = asyncio.run(run())
    assert session.said == ["Goodbye, Rakesh. Your notes are ready."]
    assert publisher.states == [{"state": "ended", "reason": "completed", "resumable": False}]


def test_exit_ends_at_once_with_nothing_said_and_is_the_learner_s_own_end():
    async def run() -> tuple[_Session, _Publisher, dict[str, Any]]:
        speech = _Speech()
        state, session, publisher = _classroom(), _Session(speech), _Publisher()
        ending, record = _ending(state, session, publisher, speaking=True)
        await ending.end("student", "the learner left the lesson")
        return session, publisher, record

    session, publisher, record = asyncio.run(run())
    assert session.said == [] and session.interrupts == 1
    assert publisher.states == [{"state": "ended", "reason": "student", "resumable": False}]
    assert record["reasons"] == ["student"]


def test_a_sentence_being_heard_may_finish_within_the_grace_before_the_closing_line():
    async def run() -> tuple[_Session, list[str]]:
        speech = _Speech()
        state, session, publisher = _classroom(), _Session(speech), _Publisher()
        order: list[str] = []
        ending, _ = _ending(state, session, publisher, speaking=True, grace_s=1.0)

        async def finish_soon() -> None:
            await asyncio.sleep(0.01)
            order.append("sentence finished")
            speech.finish()

        task = asyncio.create_task(finish_soon())
        await ending.end("timeout", "session safety stop reached")
        await task
        order.append(f"said {len(session.said)}")
        return session, order

    session, order = asyncio.run(run())
    assert order == ["sentence finished", "said 1"] and session.interrupts == 0
    assert session.said[0].startswith(CLOSING_LINES["timeout"]["en"])


def test_past_the_grace_the_sentence_is_cut_and_a_reply_not_yet_heard_never_starts():
    async def run() -> tuple[int, int]:
        long = _Speech()
        state, session, publisher = _classroom(), _Session(long), _Publisher()
        ending, _ = _ending(state, session, publisher, speaking=True, grace_s=0.01)
        await ending.end("cost_cap", "session cost cap reached")
        cut = session.interrupts
        thinking = _Speech()
        other_state, other_session = _classroom(), _Session(thinking)
        other, _ = _ending(other_state, other_session, _Publisher(), speaking=False, grace_s=5)
        await other.end("cost_cap", "session cost cap reached")
        return cut, other_session.interrupts

    cut, never_started = asyncio.run(run())
    assert cut == 1 and never_started == 1


def test_nothing_is_said_to_a_learner_who_is_paused_or_away():
    async def run() -> tuple[list[str], list[str], list[dict[str, Any]]]:
        paused_session, away_session, publisher = _Session(), _Session(), _Publisher()
        paused, _ = _ending(_classroom(paused=True), paused_session, publisher)
        away, _ = _ending(_classroom(away=True), away_session, publisher)
        await paused.end("timeout", "deadline")
        await away.end("timeout", "deadline")
        return paused_session.said, away_session.said, publisher.states

    paused_said, away_said, states = asyncio.run(run())
    assert paused_said == [] and away_said == []
    assert [s["reason"] for s in states] == ["timeout", "timeout"]


def test_livekit_closing_on_its_own_tells_the_learner_they_can_rejoin_once():
    async def run() -> tuple[_Publisher, dict[str, Any], Any]:
        state, publisher = _classroom(), _Publisher()
        ending, record = _ending(state, _Session(), publisher)
        told = ending.closed("APIConnectionError")
        await told
        return publisher, record, ending.closed("APIConnectionError")

    publisher, record, again = asyncio.run(run())
    assert publisher.states == [{"state": "ended", "reason": "error", "resumable": True}]
    assert record["reasons"] == ["error"] and again is None


def test_an_ending_already_under_way_is_what_livekit_s_close_reports():
    async def run() -> list[dict[str, Any]]:
        state, publisher = _classroom(), _Publisher()
        ending, _ = _ending(state, _Session(), publisher)
        ending._begin("hearing_down", "stt_error 6 times in a row")
        await ending.closed("STTError")
        await ending.publish_ended()
        return publisher.states

    assert asyncio.run(run()) == [{"state": "ended", "reason": "error", "resumable": True}]


# -- provider errors in a row --------------------------------------------------------------


def test_errors_in_a_row_end_the_lesson_one_before_livekit_would_close_it():
    run = ProviderErrorRun(LIMIT)
    for _ in range(LIMIT - 1):
        assert run.failed("llm_error", False) is None
    assert run.failed("llm_error", False) == "model_down"
    stt = ProviderErrorRun(LIMIT)
    for _ in range(LIMIT - 1):
        stt.failed("stt_error", False)
    assert stt.failed("stt_error", False) == "hearing_down"


def test_a_recoverable_error_counts_nothing_and_speech_resets_the_run_as_livekit_does():
    run = ProviderErrorRun(LIMIT)
    for _ in range(LIMIT * 2):
        assert run.failed("llm_error", True) is None
    for _ in range(LIMIT - 1):
        run.failed("llm_error", False)
        run.failed("tts_error", False)
        run.failed("stt_error", False)
    run.spoke()  # the tutor was heard: the model and the voice work
    assert run.failed("llm_error", False) is None and run.failed("tts_error", False) is None
    assert run.failed("stt_error", False) == "hearing_down"
    run.heard()
    assert run.counts["stt_error"] == 0
    assert run.failed("interruption_error", False) is None


# -- the contract ------------------------------------------------------------------------


def test_turn_state_ended_carries_disconnected_and_resumable():
    sent: list[Any] = []

    async def run() -> None:
        publisher = EnvelopePublisher.__new__(EnvelopePublisher)
        publisher.session_id = SESSION_ID

        async def send(topic: str, payload: Any) -> None:
            sent.append((topic, payload))

        publisher._send = send  # type: ignore[method-assign]
        await publisher.publish_turn_state("ended", reason="disconnected", resumable=True)
        await publisher.publish_turn_state("speaking")

    asyncio.run(run())
    assert sent[0][0] == TOPIC_CONTROL
    assert sent[0][1]["reason"] == "disconnected" and sent[0][1]["resumable"] is True
    assert "resumable" not in sent[1][1] and "reason" not in sent[1][1]
    with pytest.raises(ValidationError):
        TurnState(sessionId=SESSION_ID, syncEpochUs="1", state="ended", reason="sunspots")
    with pytest.raises(ValidationError):
        TurnState(sessionId=SESSION_ID, syncEpochUs="1", state="asleep")


def test_leave_is_a_student_action_and_an_unknown_one_is_not():
    payload = {"kind": "STUDENT_ACTION", "sessionId": SESSION_ID, "syncEpochUs": "1"}
    assert StudentAction.model_validate({**payload, "action": "leave"}).action == "leave"
    for action in ENUMS["studentActionKind"]:
        assert StudentAction.model_validate({**payload, "action": action}).action == action
    with pytest.raises(ValidationError):
        StudentAction.model_validate({**payload, "action": "teleport"})


# -- Exit, away and back -------------------------------------------------------------------


def _packet(action: str) -> Any:
    payload = {
        "kind": "STUDENT_ACTION", "sessionId": SESSION_ID, "syncEpochUs": "1", "action": action,
    }
    return SimpleNamespace(
        topic=TOPIC_CONTROL, data=json.dumps(payload).encode("utf-8"),
        participant=SimpleNamespace(identity="student"),
    )


def test_exit_marks_the_learner_gone_on_receipt_and_ends_the_lesson_as_theirs():
    ends: list[tuple[str, str]] = []

    async def end_lesson(cause: str, detail: str) -> None:
        ends.append((cause, detail))

    state = SimpleNamespace(
        paused=False, media_playing=None, left=False, end_lesson=end_lesson,
        session_id=SESSION_ID,
    )
    session = _Session()
    queued: list[Any] = []
    handler = make_student_action_handler(
        session_id=SESSION_ID, state=state, session=session, publisher=_Publisher(),
        schedule=queued.append, control=queued.append, student_identity="student",
    )
    handler(_packet("leave"))
    assert state.left is True and session.interrupts == 1 and len(queued) == 1
    asyncio.run(queued[0])
    assert ends == [("student", "the learner left the lesson")]


def test_once_the_lesson_is_ending_a_typed_line_is_not_answered():
    replies: list[Any] = []
    state = SimpleNamespace(
        paused=False, media_playing=None, ending=True, session_id=SESSION_ID,
        live_lesson=SimpleNamespace(user_turn=lambda *a, **k: replies.append(a) or "card"),
    )
    action = StudentAction.model_validate({
        "kind": "STUDENT_ACTION", "sessionId": SESSION_ID, "syncEpochUs": "1",
        "action": "confused", "text": "",
    })
    asyncio.run(
        handle_student_action(action, state=state, session=_Session(), publisher=_Publisher())
    )
    assert replies == []


def _pausable(live: Any, cards: list[str]) -> Any:
    async def interrupt() -> None:
        cards.append("BARGE_IN")

    state = live.state
    state.media_playing = None
    state.greeting_playback = None
    state.lifecycle = SimpleNamespace(current_step=None, interrupt=interrupt)
    state.watch = lambda coroutine: coroutine.close()

    async def persist() -> None:
        return None

    state.persist = persist
    return state


def test_a_learner_waited_on_who_comes_back_is_welcomed_back_and_asked_again():
    async def run() -> tuple[list[str], str, Any, _Session]:
        state = _state()
        cards: list[str] = []
        scheduled: list[Any] = []
        live = _resume_live(state, cards, scheduled)
        await live.start()
        await live.tutor_final(HANDS_OVER, interrupted=False)  # their question is open
        _pausable(live, cards)
        session, publisher = _Session(), _Publisher()
        await set_paused(state, session, publisher, True)  # their browser went away
        paused = (state.paused, publisher.captions_paused, list(session.audio))
        await set_paused(
            state, session, publisher, False, resume=lambda: welcome_back_turn(live),
        )
        for coro in scheduled:
            coro.close()
        return cards, live.engine.pending_question, paused, session

    cards, pending, paused, session = asyncio.run(run())
    assert paused == (True, True, [False])  # away: no voice, no captions, no speech-in
    assert session.audio == [False, True]
    assert cards[-1].startswith("TURN CARD — WELCOME BACK") and pending in cards[-1]


def test_a_learner_cut_off_mid_turn_comes_back_to_the_rest_of_it():
    async def run() -> tuple[str, str, str]:
        state = _state()
        cards: list[str] = []
        scheduled: list[Any] = []
        live = _resume_live(state, cards, scheduled)
        await live.start()
        live.user_turn("Honestly I am still unsure, it is my first time.")
        heard = "Steady reading is about pace, and pace is about the gaps between groups."
        unheard = " Each group is one thought, and the voice rests at its end. Which matters?"

        async def chunks():
            yield f"TONE: calm\n{heard}{unheard}"

        [piece async for piece in live.stream(chunks())]
        live.heard(heard)  # what the voice had delivered when the network dropped
        await welcome_back_turn(live)
        for coro in scheduled:
            coro.close()
        return cards[-1], heard, unheard

    card, heard, unheard = asyncio.run(run())
    assert "RESUMING" in card and heard in card and unheard.strip() not in card


def test_no_new_beat_starts_once_the_lesson_is_ending():
    async def run() -> list[str]:
        state = _state()
        cards: list[str] = []
        live = _resume_live(state, cards, [])
        await live.start()
        state.ending = True
        await live.begin(live.engine.opening())
        return cards

    assert asyncio.run(run()) == []
