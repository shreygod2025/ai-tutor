"""The session's runtime under production's latencies, on a virtual clock.

A checkpoint save takes 1.75 s (``support.SAVE_SECONDS``, measured 3 Nov 2026). Control never
waits on lesson work or storage; lesson work queued for a turn the session has moved past is
dropped; a greeting or a filler on an open question is answered and the question stays
open; a failed turn is recovered aloud with the floor back; and usage never puts a save on
the turn lane. Each test drives the session's own wiring (``support.SessionRig``): the
lanes, the one checkpoint writer, the live lesson, the boundary and the action handler.
"""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from support import (
    ANSWER,
    BRAIN,
    HANDS_OVER,
    SAVE_SECONDS,
    Context,
    Item,
    SessionRig,
    _lines,
    _target,
    assessment,
    plan_of,
    run_virtual,
)
from tutor_agent.dev_trace import DevTrace
from tutor_agent.lesson.prompts import LOST_THREAD_LINE, THINKING_LINE
from tutor_agent.limits import LESSON, SESSION
from tutor_agent.livekit_session import (
    _assessed_lesson_response,
    guarded_generation,
    learner_turn_card,
    publish_usage,
    record_selected_turn,
    turn_end_work,
)
from tutor_agent.publish import SessionTransportClosed
from tutor_agent.session_lanes import LatestTaskOwner, SessionLanes, SessionTaskOwner
from tutor_agent.tutor_language import support_message

CONTROL_DEADLINE_S = float(SESSION["controlDeadlineMs"]) / 1000
PRESENCE_QUIET_S = float(LESSON["turns"]["presenceQuietSeconds"])
#: The owner's bound on a replay decided while saves are in flight (SPEC A).
REPLAY_BOUND_S = 2.0


def _assessor(*replies: str):
    """The model: the private assessment first, then each expression in turn."""
    calls: list[int] = []

    async def generate(_ctx, _tools):
        calls.append(1)
        yield replies[min(len(calls), len(replies)) - 1]

    generate.calls = calls  # type: ignore[attr-defined]
    return generate


async def _answer(rig: SessionRig, said: str, generate, *, selected=None) -> str:
    """The learner said ``said``: their turn's card, then its generation through the turn's
    boundary, as ``TutorAgent.llm_node`` runs it. Returns what the voice was given."""
    card = learner_turn_card(rig.state, said)
    assert card is not None
    context = Context([Item("user", [said], "said"), Item("system", [card], "turn")])
    stream = _assessed_lesson_response(
        rig.live, context, [], generate=generate, halted=lambda: rig.state.paused,
        selected=selected or (lambda beat: record_selected_turn(rig.state, beat)),
    )
    chunks = [
        chunk async for chunk in guarded_generation(
            stream, boundary=rig.state.boundary, where="llm_node",
            turn=rig.live.turns.current, speech=lambda: rig.session.current_speech,
        )
    ]
    return "".join(str(chunk) for chunk in chunks)


def _usage(state) -> None:
    state.usage_checkpoint = {
        "totals": {"stt_seconds": 1.0, "tts_characters": 10, "llm_input_tokens": 100,
                   "llm_output_tokens": 10},
        "breakdown": [{"pricingStatus": "priced", "meteredUsd": 0.001}],
    }


# -- the lanes themselves -----------------------------------------------------------------


async def _published_after_the_room_closed() -> None:
    raise SessionTransportClosed("the room is closed")


def test_the_session_record_is_written_when_a_side_lanes_last_publish_failed():
    """A publish after the room closed raised on a side lane: closing the lanes must still
    run the turn lane's finalizer (the final save and the session record)."""

    async def run():
        lanes = SessionLanes(session_id="session")
        finalized = []
        for lane in (lanes.signals, lanes.captions, lanes.ink, lanes.control):
            lane.enqueue(_published_after_the_room_closed())

        async def finalize():
            finalized.append(True)

        await lanes.close(finalize)
        assert finalized == [True]

    run_virtual(run())


def test_a_lane_that_cannot_close_is_logged_and_the_finalizer_still_runs(caplog):
    async def run():
        lanes = SessionLanes(session_id="session")
        finalized = []

        async def broken_close(finalizer=None):
            raise RuntimeError("lane close failed")

        lanes.captions.close = broken_close
        lanes.ink.enqueue(asyncio.sleep(0.5))

        async def finalize():
            finalized.append(asyncio.get_running_loop().time())

        await lanes.close(finalize)
        # The lanes after the broken one were still drained before the finalizer.
        assert finalized and finalized[0] >= 0.5
        assert any("captions lane did not close" in r.getMessage() for r in caplog.records)

    run_virtual(run())


def test_work_cancelled_from_inside_ends_only_itself_and_the_lane_goes_on(caplog):
    async def run():
        lane = SessionTaskOwner(name="control")
        ran = []

        async def awaits_a_cancelled_future():
            future = asyncio.get_running_loop().create_future()
            future.cancel()
            await future

        async def pause():
            ran.append("pause")

        lane.enqueue(asyncio.sleep(0.1))
        lane.enqueue(awaits_a_cancelled_future())
        lane.enqueue(pause())
        lane.enqueue(pause())
        await lane.close()
        assert ran == ["pause", "pause"]
        assert any("control lane work was cancelled" in r.getMessage() for r in caplog.records)

    run_virtual(run())


def test_a_lane_whose_own_task_is_cancelled_stops():
    async def run():
        lane = SessionTaskOwner(name="turn")
        ran = []

        async def later():
            ran.append("later")

        lane.enqueue(asyncio.sleep(10))
        running = lane._tail
        lane.enqueue(later())
        waiting = lane._tail
        await asyncio.sleep(0)
        running.cancel()
        waiting.cancel()
        await asyncio.wait([running, waiting])
        assert running.cancelled() and waiting.cancelled() and ran == []

    run_virtual(run())


# -- control ------------------------------------------------------------------------------


def test_a_pause_is_acknowledged_within_the_control_deadline_while_a_save_and_lesson_work_wait(
    caplog,
):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        loop = asyncio.get_running_loop()
        rig.state.request_save()
        await asyncio.sleep(0.2)
        assert rig.state.checkpoint_writer.writing  # a 1.75 s save is in flight
        rig.lanes.schedule(asyncio.sleep(3.0))  # and lesson work holds the turn lane
        pressed = loop.time()
        rig.action("pause")
        await asyncio.sleep(CONTROL_DEADLINE_S)
        interrupted = rig.publisher.at("turn_state", state="interrupted")
        assert interrupted and interrupted[-1] - pressed < CONTROL_DEADLINE_S
        assert rig.publisher.at("barge_in")[-1] - pressed < CONTROL_DEADLINE_S
        assert rig.state.paused and not rig.session.audio_enabled
        # Nothing waited for storage or for the lesson work: both are still going.
        assert rig.state.checkpoint_writer.writing and not rig.lanes.turn.idle
        # The resume is control too; the lesson's own resume is lesson work, queued.
        resumed = loop.time()
        rig.action("resume")
        await asyncio.sleep(CONTROL_DEADLINE_S)
        assert not rig.state.paused and rig.session.audio_enabled
        timed = _lines(caplog, "control")
        assert timed and all(float(line["ms"]) < CONTROL_DEADLINE_S * 1000 for line in timed)
        assert not _lines(caplog, "control_late")
        await asyncio.sleep(4.0)
        assert rig.session.replies[-1][0] >= resumed  # the beat was started again after it
        await rig.close()

    run_virtual(run())


# -- turn identity -----------------------------------------------------------------------


def test_a_replay_decided_while_saves_are_in_flight_is_spoken_within_two_seconds():
    async def run():
        rig = SessionRig()
        _usage(rig.state)
        await rig.at_open_question()
        loop = asyncio.get_running_loop()
        usage = LatestTaskOwner(lambda: publish_usage(
            rig.state, rig.publisher, end=_never_ends, tts_provider="t", tts_model="m",
        ))

        async def metering():
            # As production's usage updates did: one every fifth of a second.
            while True:
                usage.request()
                await asyncio.sleep(0.2)

        meter = asyncio.create_task(metering())
        await asyncio.sleep(1.0)
        assert rig.state.checkpoint_writer.writing
        decided = loop.time()
        spoken = await _answer(
            rig, "Sorry, can you say that again?",
            _assessor(json.dumps({"intent": "again", "navigationTarget": "last"})),
        )
        assert spoken == ""  # no speaking generation: code says the words again
        replay = rig.live.engine.last_beat
        assert replay.script
        await asyncio.sleep(REPLAY_BOUND_S)
        said = rig.session.lines(replay.script)
        assert said and said[0] - decided < REPLAY_BOUND_S
        # Saves went on all the while, and none was waited for.
        assert rig.saves and rig.state.checkpoint_writer.writing
        meter.cancel()
        await rig.close()

    run_virtual(run())


def test_a_replay_superseded_by_a_newer_learner_turn_is_dropped_unspoken(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        # Ink queued for a sentence still to come: lesson work waits behind it.
        rig.lanes.ink.enqueue(asyncio.sleep(1.0))
        await _answer(
            rig, "Say that again?",
            _assessor(json.dumps({"intent": "again", "navigationTarget": "last"})),
        )
        replay = rig.live.engine.last_beat
        assert replay.script
        # Before the replay comes up, the learner answers: their turn is the newer one.
        assert learner_turn_card(rig.state, ANSWER) is not None
        await asyncio.sleep(2.0)
        assert not rig.session.lines(replay.script)
        dropped = _lines(caplog, "stale_dropped")
        assert [line["what"] for line in dropped] == ["replay"]
        assert int(dropped[0]["queued_for"]) < int(dropped[0]["current"])
        await rig.close()

    run_virtual(run())


def test_a_resume_the_learner_spoke_before_is_dropped_unrun(caplog):
    """The resume after a pause is lesson work for the turn on the floor: when the learner
    answers before it comes up, their turn has the floor and the paused beat is not begun
    again over it."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        rig.action("pause")
        await asyncio.sleep(CONTROL_DEADLINE_S)
        # Ink queued for a sentence still to come: lesson work waits behind it.
        rig.lanes.ink.enqueue(asyncio.sleep(1.0))
        rig.action("resume")
        await asyncio.sleep(CONTROL_DEADLINE_S)
        assert not rig.state.paused
        replies = len(rig.cards)
        assert learner_turn_card(rig.state, ANSWER) is not None
        await asyncio.sleep(2.0)
        assert "resume" in [line["what"] for line in _lines(caplog, "stale_dropped")]
        assert len(rig.cards) == replies
        await rig.close()

    run_virtual(run())


def test_a_replay_that_fails_before_its_words_are_said_is_recovered_aloud(caplog):
    """"Say that again" answers the learner: if the replay fails before the words go out,
    they hear the recovery line, never silence."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        rig.lanes.ink.enqueue(asyncio.sleep(0.5))  # the replay waits behind this ink
        await _answer(
            rig, "Say that again?",
            _assessor(json.dumps({"intent": "again", "navigationTarget": "last"})),
        )

        def broken():
            raise RuntimeError("the listener could not be stopped")

        rig.live._stop_listening = broken
        await asyncio.sleep(2.0)
        del rig.live._stop_listening
        assert rig.session.lines(LOST_THREAD_LINE)
        (crash,) = _lines(caplog, "turn_crash")
        assert (crash["where"], crash["what"], crash["answered"]) == ("queued", "replay", "yes")
        await rig.close()

    run_virtual(run())


def test_a_replay_the_model_read_on_an_ungraded_turn_that_fails_is_recovered_aloud(caplog):
    """"Say that again" read by the model's own INTENT line on an ungraded turn (a reply
    to the tutor's question about the learner) answers them as the private assessor's
    reading does: a failure before the words go out gets the recovery line."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        engine.aside, engine.aside_question = True, "How do you feel about reading aloud?"
        engine._aside_then, engine._aside_returns_to_question = None, True
        rig.lanes.ink.enqueue(asyncio.sleep(0.5))  # the replay waits behind this ink
        # The model's own reading, on its INTENT line.
        again = _assessor("INTENT: again" + chr(10) + "TONE: calm" + chr(10))
        assert await _answer(rig, "Sorry, can you say that again?", again) == ""

        def broken():
            raise RuntimeError("the listener could not be stopped")

        rig.live._stop_listening = broken
        await asyncio.sleep(2.0)
        del rig.live._stop_listening
        assert rig.session.lines(LOST_THREAD_LINE)
        (crash,) = _lines(caplog, "turn_crash")
        assert (crash["where"], crash["what"], crash["answered"]) == ("queued", "replay", "yes")
        await rig.close()

    run_virtual(run())


def test_the_latest_of_two_replays_is_the_one_spoken(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        rig.lanes.ink.enqueue(asyncio.sleep(1.0))
        again = json.dumps({"intent": "again", "navigationTarget": "last"})
        await _answer(rig, "What?", _assessor(again))
        await _answer(rig, "Sorry, what did you say?", _assessor(again))
        await asyncio.sleep(3.0)
        script = rig.live.engine.last_beat.script
        assert len(rig.session.lines(script)) == 1
        assert [line["what"] for line in _lines(caplog, "stale_dropped")] == ["replay"]
        await rig.close()

    run_virtual(run())


# -- presence ------------------------------------------------------------------------------


def test_hello_on_an_open_question_is_answered_and_the_question_stays_open(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        question = engine.pending_question
        evidence = engine.learning_evidence.questions
        attempts = {qid: q.attempts for qid, q in evidence.items()}
        presence = _assessor(json.dumps({"intent": "presence"}))
        spoken = await _answer(rig, "Hello? Are you there?", presence)
        assert spoken == ""  # the model's own words are not spoken for it
        await asyncio.sleep(0.5)
        kind = "presence_board" if engine.question_line(question) else "presence"
        line = support_message(kind, engine.locale)
        assert rig.session.lines(line)
        # Nothing graded, the question open, never asked again.
        assert engine.floor_open and engine.pending_question == question
        assert {qid: q.attempts for qid, q in evidence.items()} == attempts
        assert not any(question in text for _at, text, _ in rig.session.said)
        # Quiet on the open question: the tutor says once that it is listening, and only once.
        listening = support_message("presence_listening", engine.locale)
        await asyncio.sleep(PRESENCE_QUIET_S + 2)
        assert len(rig.session.lines(listening)) == 1
        await asyncio.sleep(PRESENCE_QUIET_S * 3)
        assert len(rig.session.lines(listening)) == 1
        presence = [line["what"] for line in _lines(caplog, "presence")]
        assert presence == [kind, "presence_listening"]
        await rig.close()

    run_virtual(run())


def test_a_remark_on_an_open_question_gets_the_models_reply_never_the_presence_line(caplog):
    """Live, 4 Nov 2026 (30b8ffda): a remark while the question was open became
    ``policy_override why=chat action=wait`` and the scripted "I'm here. Take your time;
    the question is on the board." The speaking model replies to a remark itself."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        question = engine.pending_question
        model = _assessor(
            _reading("chat", "uncertain", reason="non_answer"),
            "TONE: calm\n<speech>Glad that helps.</speech>",
        )
        spoken = await _answer(rig, "okay, that makes sense", model)
        assert "Glad that helps." in spoken and len(model.calls) == 2
        await asyncio.sleep(0.5)
        for kind in ("presence", "presence_board", "presence_more"):
            assert not rig.session.lines(support_message(kind, engine.locale))
        assert not _lines(caplog, "presence") and not _lines(caplog, "policy_override")
        assert engine.floor_open and engine.pending_question == question
        await rig.close()

    run_virtual(run())


def test_hello_over_the_tutors_own_question_to_them_is_presence_and_keeps_that_question_open():
    """Live, 3 Nov 2026 (run on 7b2be4d): the tutor had asked the learner something about
    themselves on an ungraded check-in; "Hello? Are you there?" was taken as the answer to
    it, the lesson moved on without waiting, and later turns kept answering the greeting.
    The model reads it as presence: a short line back, the tutor's question still the open
    one, nothing kept about them and no exchange in the lesson's memory."""

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        question = engine.pending_question
        asked = "How do you feel about reading aloud in the exam?"
        engine.aside, engine.aside_question = True, asked
        engine._aside_then, engine._aside_returns_to_question = None, True
        told = list(engine.learner_told)
        lines = len(rig.session.said)
        presence = _assessor("INTENT: presence\nTONE: calm\n")  # the model's own reading
        spoken = await _answer(rig, "Hello? Are you there?", presence)
        assert spoken == ""
        await asyncio.sleep(0.5)
        assert len(rig.session.said) == lines + 1  # one short line back
        assert engine.aside and engine.aside_question == asked and engine.floor_open
        assert engine.pending_question == question  # nothing moved on
        assert engine.learner_told == told and rig.live._answering is None
        await rig.close()

    run_virtual(run())


def test_hello_on_the_greetings_question_is_presence_and_the_question_stays_open():
    """The greeting's question is open like any other: "Hello? Are you there?" right after
    it gets the short line back and the question stays open, the lesson still on its
    opening. Words over the greeting before its question was asked are still dropped."""

    async def run():
        rig = SessionRig()
        assert learner_turn_card(rig.state, "Hello?") is None  # the greeting still going
        await rig.live.start()
        engine = rig.live.engine
        opener = engine.pending_question
        assert engine.stage == "opening" and opener
        lines = len(rig.session.said)
        presence = _assessor("INTENT: presence" + chr(10) + "TONE: calm" + chr(10))
        assert await _answer(rig, "Hello? Are you there?", presence) == ""
        await asyncio.sleep(0.5)
        assert len(rig.session.said) == lines + 1  # one short line back
        assert engine.stage == "opening" and engine.floor_open
        assert engine.pending_question == opener and not engine._opening_answer
        await rig.close()

    run_virtual(run())


def test_quiet_on_the_greetings_question_gets_the_listening_line_once():
    async def run():
        rig = SessionRig()
        await rig.live.start()  # the greeting and its question have been heard
        listening = support_message("presence_listening", rig.live.engine.locale)
        await asyncio.sleep(PRESENCE_QUIET_S + 2)
        assert len(rig.session.lines(listening)) == 1
        await asyncio.sleep(PRESENCE_QUIET_S * 3)
        assert len(rig.session.lines(listening)) == 1
        await rig.close()

    run_virtual(run())


def test_a_fragment_is_met_with_go_on_and_joins_the_next_words():
    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        await _answer(rig, "It keeps the", _assessor(json.dumps({"intent": "more"})))
        await asyncio.sleep(0.5)
        assert rig.session.lines(support_message("presence_more", engine.locale))
        assert engine.floor_open and engine.answer_continues
        await rig.close()

    run_virtual(run())


def test_the_quiet_line_never_comes_while_the_learner_is_speaking_or_the_lesson_is_paused():
    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        listening = support_message("presence_listening", rig.live.engine.locale)
        rig.live.learner_speaking()
        await asyncio.sleep(PRESENCE_QUIET_S * 2)
        assert not rig.session.lines(listening)
        rig.live.learner_quiet()  # their voice stopped and no turn came of it
        rig.action("pause")
        await asyncio.sleep(PRESENCE_QUIET_S * 2)
        assert not rig.session.lines(listening)
        await rig.close()

    run_virtual(run())


# -- the turn's boundary -------------------------------------------------------------------


def test_an_exception_while_building_a_turns_card_is_recovered_aloud_with_the_floor_open(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        question = engine.pending_question

        def broken(_text):
            raise RuntimeError("the card could not be built")

        engine.on_learner = broken
        assert learner_turn_card(rig.state, ANSWER) is None
        del engine.on_learner
        await asyncio.sleep(1.0)
        assert rig.session.lines(LOST_THREAD_LINE)
        assert engine.floor_open and engine.pending_question == question
        (crash,) = _lines(caplog, "turn_crash")
        assert (crash["where"], crash["error"]) == ("card", "RuntimeError")
        assert crash["answered"] == "yes"
        assert [line["how"] for line in _lines(caplog, "turn_recovered")] == ["floor"]
        # The learner's next words are a turn like any other.
        assert learner_turn_card(rig.state, ANSWER) is not None
        await rig.close()

    run_virtual(run())


def test_each_learner_turn_whose_card_fails_is_recovered_aloud_in_its_own_turn(caplog):
    """The learner's turn starts before their words are read: a card that cannot be built
    belongs to their turn, so a second failing turn is recovered too, never taken for the
    first one's and left silent."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        before = rig.live.turns.current

        def broken(_text):
            raise RuntimeError("the card could not be built")

        engine.on_learner = broken
        assert learner_turn_card(rig.state, ANSWER) is None
        await asyncio.sleep(1.0)
        assert len(rig.session.lines(LOST_THREAD_LINE)) == 1
        assert learner_turn_card(rig.state, "It keeps the rhythm, I think.") is None
        await asyncio.sleep(1.0)
        assert len(rig.session.lines(LOST_THREAD_LINE)) == 2
        crashes = _lines(caplog, "turn_crash")
        assert [crash["where"] for crash in crashes] == ["card", "card"]
        assert [int(crash["turn_id"]) for crash in crashes] == [before + 1, before + 2]
        del engine.on_learner
        await rig.close()

    run_virtual(run())


def test_an_attempt_the_engine_does_not_take_starts_no_turn_and_moves_nothing(caplog):
    """An old item callback is not a learner's turn (the engine returns no beat): no turn
    is minted, so the work queued for the turn on the floor still runs and the quiet line on
    the open question still comes."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        turn = rig.live.turns.current
        listening = support_message("presence_listening", rig.live.engine.locale)
        ran = []

        async def owed():
            ran.append(True)

        rig.lanes.ink.enqueue(asyncio.sleep(0.5))
        rig.live.queue(owed(), what="voice_lost")
        rig.live.engine.on_item_answer = lambda _text, *, item: None
        assert rig.live.user_turn("the old answer", attempt="on_item_answer", item=0) is None
        del rig.live.engine.on_item_answer
        assert rig.live.turns.current == turn
        await asyncio.sleep(PRESENCE_QUIET_S + 2)
        assert ran == [True] and not _lines(caplog, "stale_dropped")
        assert len(rig.session.lines(listening)) == 1
        await rig.close()

    run_virtual(run())


def test_a_crash_names_the_beat_it_happened_in_and_the_turn_its_recovery_is_keyed_by(caplog):
    """Live, 3 Nov 2026: ``turn_crash turn=24`` for an expression that broke on beat 21,
    every other line of that turn saying ``turn=21``. ``turn`` is the beat number, as on
    every brain line; the session's turn identity is ``turn_id``."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        rig.live.learner_took_floor()  # the turn identity moves on without a beat
        rig.live.learner_took_floor()
        engine, turns = rig.live.engine, rig.live.turns
        assert turns.current != engine.turn_no
        rig.state.boundary.crashed("llm_node", RuntimeError("expression"))
        (crash,) = _lines(caplog, "turn_crash")
        assert int(crash["turn"]) == engine.turn_no
        assert int(crash["turn_id"]) == turns.current
        await rig.close()

    run_virtual(run())


def test_an_exception_inside_the_generation_settles_the_turn_and_is_recovered_aloud(
    caplog, monkeypatch,
):
    caplog.set_level(logging.INFO, logger=BRAIN)

    def broken(*_args, **_kwargs):
        raise KeyError("feedback card")

    # The selected feedback is built from the engine's card after the assessment lands.
    monkeypatch.setattr("tutor_agent.lesson.prompts.respond_card", broken)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        card = learner_turn_card(rig.state, ANSWER)
        assert card is not None and rig.live.current.grades
        context = Context([Item("user", [ANSWER]), Item("system", [card])])
        stream = _assessed_lesson_response(
            rig.live, context, [], generate=_assessor(assessment(rig.live)),
            halted=lambda: False, selected=lambda beat: record_selected_turn(rig.state, beat),
        )
        spoken = [chunk async for chunk in guarded_generation(
            stream, boundary=rig.state.boundary, where="llm_node",
            turn=rig.live.turns.current, speech=lambda: None,
        )]
        assert spoken == []
        await asyncio.sleep(1.0)
        assert rig.session.lines(LOST_THREAD_LINE)
        assert rig.live._settled_beat is rig.live.current and engine.floor_open
        (crash,) = _lines(caplog, "turn_crash")
        assert (crash["where"], crash["error"]) == ("llm_node", "KeyError")
        await rig.close()

    run_virtual(run())


@pytest.mark.parametrize("traced", [False, True])
def test_a_request_for_the_question_again_is_spoken_with_the_trace_on_or_off(caplog, traced):
    """2 Nov 2026: "Hello"/"repeat the question" (INTENT again question) selected an ask
    beat with no assessment, and the trace of the decision dereferenced it: the generation
    crashed and the learner heard nothing."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        rig.state.dev_trace = DevTrace(rig.publisher, enabled=traced)
        await rig.at_open_question()
        question = rig.live.engine.pending_question
        spoken = await _answer(rig, "What was the question?", _assessor(
            json.dumps({"intent": "again", "navigationTarget": "question"}),
            f"TONE: calm\n<speech>Sure.</speech> <speech>{question}</speech>",
        ))
        assert "Sure." in spoken
        assert not _lines(caplog, "turn_crash")
        if traced:
            assert rig.state.dev_trace.entries[-1]["title"] == "No academic decision"
        await rig.close()

    run_virtual(run())


def test_any_crash_like_it_is_caught_by_the_boundary_and_recovered_aloud(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    def crashing_diagnostics(beat):
        return beat.assessment.verdict  # what the 2 Nov trace did on an ask beat

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        spoken = await _answer(rig, "What was the question?", _assessor(
            json.dumps({"intent": "again", "navigationTarget": "question"}),
            "TONE: calm\n<speech>Sure.</speech>",
        ), selected=crashing_diagnostics)
        assert spoken == ""
        await asyncio.sleep(1.0)
        assert rig.session.lines(THINKING_LINE) or rig.session.lines(LOST_THREAD_LINE)
        (crash,) = _lines(caplog, "turn_crash")
        assert (crash["where"], crash["error"]) == ("llm_node", "AttributeError")
        assert rig.live.engine.floor_open
        await rig.close()

    run_virtual(run())


def test_a_crashed_beat_the_tutor_started_is_tried_again_then_the_floor_goes_back(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.live.start()
        await rig.live.begin(rig.live.engine.opening())
        for _ in range(SESSION["llm"]["lostTurnMaxRetries"] + 1):
            rig.state.boundary.crashed("llm_node", RuntimeError("expression"), answered=False)
            await asyncio.sleep(1.0)
        thinking = rig.session.lines(THINKING_LINE)
        assert len(thinking) == SESSION["llm"]["lostTurnMaxRetries"]
        assert rig.session.lines(LOST_THREAD_LINE)
        hows = [line["how"] for line in _lines(caplog, "turn_recovered")]
        assert hows == ["said again"] * len(thinking) + ["floor"]
        await rig.close()

    run_virtual(run())


def test_a_crash_the_learner_spoke_over_is_not_recovered_over_their_turn(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        assert learner_turn_card(rig.state, ANSWER) is not None
        rig.lanes.ink.enqueue(asyncio.sleep(0.5))  # the recovery waits for the ink
        rig.state.boundary.crashed("llm_node", RuntimeError("model node"))
        assert learner_turn_card(rig.state, "Actually, it keeps the rhythm.") is not None
        await asyncio.sleep(1.0)
        assert not rig.session.lines(LOST_THREAD_LINE)
        assert [line["what"] for line in _lines(caplog, "stale_dropped")] == ["recover"]
        await rig.close()

    run_virtual(run())


def test_bookkeeping_that_fails_while_feedback_plays_never_fails_that_feedback(caplog):
    """The learner's browser came back while the feedback on their answer played, and
    offering its play buttons again failed (the room's transport closed): bookkeeping. It is
    logged with its traceback; the feedback is not marked failed, said again or settled as
    unheard, and its attempt counts once it is heard."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        model = _assessor(_hint(rig), "TONE: calm\n<speech>Think about the rhythm.</speech>")
        await _answer(rig, "It is fast", model)
        feedback = rig.live.current
        replies = len(rig.cards)

        async def closed(*_args, **_kwargs):
            raise SessionTransportClosed("the room is closed")

        rig.live._show_media = closed
        rig.lanes.schedule(rig.live.show_again())
        await asyncio.sleep(1.0)
        del rig.live._show_media
        assert not rig.live.expression_failed and rig.live.current is feedback
        assert not _lines(caplog, "turn_crash")
        assert not rig.session.lines(THINKING_LINE) and not rig.session.lines(LOST_THREAD_LINE)
        assert len(rig.cards) == replies  # nothing generated again
        (failed,) = _lines(caplog, "lane_failed")
        assert (failed["lane"], failed["error"]) == ("turn", "SessionTransportClosed")
        assert any(
            record.exc_info for record in caplog.records
            if "turn lane work failed" in record.getMessage()
        )
        # Heard to its end, the feedback counts the attempt and settles as heard.
        rig.live.turn_heard(feedback, "Think about the rhythm.", interrupted=False)
        assert engine.learning_evidence.questions[feedback.question_id].attempts == 1
        await rig.live.tutor_final("Think about the rhythm.", interrupted=False, owner=feedback)
        assert rig.live._settled_beat is feedback
        await rig.close()

    run_virtual(run())


def test_a_typed_turn_whose_reply_cannot_start_is_recovered_aloud(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine

        def not_running(**_options):
            raise RuntimeError("AgentSession isn't running")

        rig.session.generate_reply = not_running
        rig.action("chat", text=ANSWER)
        await asyncio.sleep(1.0)
        assert rig.session.lines(LOST_THREAD_LINE)
        (crash,) = _lines(caplog, "turn_crash")
        assert (crash["where"], crash["error"], crash["answered"]) == (
            "reply", "RuntimeError", "yes",
        )
        # The learner's beat, whose speech never began, is settled; the floor is theirs.
        assert rig.live._settled_beat is rig.live.current and engine.floor_open
        await rig.close()

    run_virtual(run())


def test_the_end_of_a_tutor_turn_that_fails_before_the_next_beat_is_recovered_aloud(caplog):
    """The end of a tutor turn carries the lesson's next beat. When it fails before that
    beat starts, nothing of a beat was generated, so none is marked; the tutor says one
    moment and goes on, never silent."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.live.start()
        await rig.live.begin(rig.live.engine.opening())
        opening = rig.live.current
        replies = len(rig.cards)

        def broken(*_args, **_kwargs):
            raise RuntimeError("the engine could not settle the turn")

        rig.live.engine.after_tutor = broken
        rig.lanes.schedule(_turn_end(rig, opening))
        await asyncio.sleep(0.5)
        del rig.live.engine.after_tutor
        await asyncio.sleep(1.0)
        (crash,) = _lines(caplog, "turn_crash")
        assert (crash["where"], crash["what"]) == ("queued", "turn_end")
        assert "failed" not in crash  # no beat was marked
        assert rig.session.lines(THINKING_LINE) and len(rig.cards) > replies
        await rig.close()

    run_virtual(run())


def _turn_end(rig: SessionRig, owner, *, interrupted: bool = False, text: str = HANDS_OVER):
    """A tutor turn's transcript arrived: its end, labelled as the session labels it."""
    return turn_end_work(
        rig.state, rig.live.tutor_final(text, interrupted=interrupted, owner=owner),
        role="assistant", text=text, interrupted=interrupted, scripted=False,
    )


def test_a_publish_that_fails_at_the_end_of_a_heard_turn_never_says_one_moment(caplog):
    """The opening was heard; moving the cursor at its end failed to publish. That is
    bookkeeping: logged, and the heard turn is settled as heard, never given "one moment"
    and generated again. (The first target, which the learner said they know, opens on
    its target check asked first, a turn that leaves the learner a question, so nothing new
    begins at its end.)"""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig(plan_of([_target("s1", "Not a race", document=False),
                                  _target("s2", "Thought groups")]))
        rig.live.engine.claimed = ["s1"]
        await rig.live.start()
        await rig.live.begin(rig.live.engine.opening())
        opening = rig.live.current
        assert opening.then is not None and opening.then.check_id == "s1k"
        assert opening.then.purpose == "entry"
        replies = len(rig.cards)

        async def unpublished():
            raise RuntimeError("cursor not published")

        rig.live._follow_cursor = unpublished
        # As the session ran every tutor turn's end: work that starts a generation.
        rig.lanes.schedule(rig.live.speaking(
            rig.live.tutor_final(HANDS_OVER, interrupted=False, owner=opening),
            what="turn_end",
        ))
        await asyncio.sleep(2.0)
        del rig.live._follow_cursor
        assert not rig.session.lines(THINKING_LINE) and not rig.session.lines(LOST_THREAD_LINE)
        assert len(rig.cards) == replies and not _lines(caplog, "turn_crash")
        assert rig.live._settled_beat is opening and rig.live.engine.floor_open
        (failed,) = _lines(caplog, "lane_failed")
        assert (failed["what"], failed["error"]) == ("cursor", "RuntimeError")
        await rig.close()

    run_virtual(run())


def test_the_end_of_a_turn_the_learner_spoke_over_is_never_recovered_aloud(caplog):
    """An interrupted end starts nothing: the learner who spoke over the tutor has the
    floor, so a failure in it is logged and nothing is said over them."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.live.start()
        await rig.live.begin(rig.live.engine.opening())
        opening = rig.live.current

        def broken(*_args, **_kwargs):
            raise RuntimeError("the engine could not settle the turn")

        rig.live.engine.after_tutor = broken
        rig.lanes.schedule(_turn_end(rig, opening, interrupted=True, text="Here is"))
        await asyncio.sleep(2.0)
        del rig.live.engine.after_tutor
        assert not rig.session.lines(THINKING_LINE) and not rig.session.lines(LOST_THREAD_LINE)
        assert not _lines(caplog, "turn_crash")
        assert [line["lane"] for line in _lines(caplog, "lane_failed")] == ["turn"]
        await rig.close()

    run_virtual(run())


def test_no_recovery_is_said_while_the_learners_browser_is_away(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.live.start()
        rig.state.away = True

        async def unpublished(*_args, **_kwargs):
            raise RuntimeError("media not published")

        rig.live._show_media = unpublished
        await rig.live.begin(rig.live.engine.opening())
        await asyncio.sleep(10.0)
        assert not rig.session.lines(THINKING_LINE) and not rig.session.lines(LOST_THREAD_LINE)
        assert len(_lines(caplog, "turn_crash")) == 1  # nothing generated again
        assert [line["why"] for line in _lines(caplog, "recovery_held")] == ["away"]
        # The failed beat stays marked: the welcome back says it again.
        assert rig.live.expression_failed
        await rig.close()

    run_virtual(run())


def test_a_beat_the_rooms_closed_transport_failed_is_not_recovered_into_an_empty_room(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.live.start()

        async def closed(*_args, **_kwargs):
            raise SessionTransportClosed("engine is closed")

        rig.live._show_media = closed
        await rig.live.begin(rig.live.engine.opening())
        await asyncio.sleep(10.0)
        assert not rig.session.lines(THINKING_LINE) and not rig.session.lines(LOST_THREAD_LINE)
        (crash,) = _lines(caplog, "turn_crash")
        assert crash["held"] == "transport closed"
        assert len(rig.cards) == 0  # never generated again into the closed room
        await rig.close()

    run_virtual(run())


def test_a_beat_that_cannot_start_is_tried_again_in_its_own_turns_then_the_floor_goes_back(
    caplog,
):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.live.start()

        async def unpublished(*_args, **_kwargs):
            raise RuntimeError("media not published")

        rig.live._show_media = unpublished
        await rig.live.begin(rig.live.engine.opening())
        await asyncio.sleep(10.0)
        crashes = _lines(caplog, "turn_crash")
        assert {crash["where"] for crash in crashes} == {"begin"}
        assert len({crash["turn_id"] for crash in crashes}) == len(crashes)
        retries = SESSION["llm"]["lostTurnMaxRetries"]
        assert len(rig.session.lines(THINKING_LINE)) == retries
        assert len(rig.session.lines(LOST_THREAD_LINE)) == 1
        assert len(crashes) == retries + 1
        await rig.close()

    run_virtual(run())


def test_a_broken_expression_with_repairs_left_is_expressed_again_from_what_was_heard():
    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        card = learner_turn_card(rig.state, ANSWER)
        context = Context([Item("user", [ANSWER]), Item("system", [card])])
        verdict = json.loads(assessment(rig.live))
        verdict.update(verdict="incorrect", reason="missing", metCriteria=[])
        model = _assessor(
            json.dumps(verdict),
            "TONE: calm\n<speech>Think about the words.</speech> <speech>Unclosed",
        )
        stream = _assessed_lesson_response(
            rig.live, context, [], generate=model, halted=lambda: False,
            selected=lambda beat: None,
        )
        spoken = "".join([chunk async for chunk in guarded_generation(
            stream, boundary=rig.state.boundary, where="llm_node",
            turn=rig.live.turns.current, speech=lambda: None,
        )])
        assert "Think about the words." in spoken
        # The voice delivered that much; its transcript arrives as the turn's end.
        await rig.live.tutor_final("Think about the words.", interrupted=False)
        replies = len(rig.cards)
        await asyncio.sleep(1.0)
        assert len(rig.cards) == replies + 1  # the same action, expressed again
        assert "RESUMING" in rig.cards[-1] and "Think about the words." in rig.cards[-1]
        assert not rig.session.lines(LOST_THREAD_LINE)
        # Never assessed again; its go counts once the feedback is heard whole.
        assert len(model.calls) == 2 and rig.live.engine.answer_open
        await rig.close()

    run_virtual(run())


# -- answer assembly -----------------------------------------------------------------------


def _hint(rig: SessionRig) -> str:
    verdict = json.loads(assessment(rig.live))
    verdict.update(verdict="incorrect", reason="missing", metCriteria=[])
    return json.dumps(verdict)


def test_words_spoken_before_the_feedback_was_heard_join_the_answer_and_count_once():
    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        model = _assessor(_hint(rig), "TONE: calm\n<speech>Think about the rhythm.</speech>")
        await _answer(rig, "It keeps", model)
        feedback = rig.live.current
        assert engine.answer_open and feedback.question_id not in engine.learning_evidence.questions
        # They go on over the feedback before it is heard: their words are the same answer.
        assert learner_turn_card(rig.state, "the reading steady for the listener") is not None
        assert engine.pending_answer == "It keeps the reading steady for the listener"
        await rig.live.tutor_final("Think", interrupted=True, owner=feedback)  # superseded
        assert feedback.question_id not in engine.learning_evidence.questions
        await rig.close()

    run_virtual(run())


def test_pieces_superseded_before_any_verdict_are_one_answer_one_exchange_and_get_feedback(
    caplog,
):
    """Live, 4 Nov 2026 (30b8ffda): one answer in three learner turns, the first two
    superseded by the next before their assessment returned, each assessed alone, and the
    third alone read as a remark and met with the presence line. Through the session's own
    wiring the three pieces are one answer, assessed once and whole, one exchange in the
    lesson's memory, and the learner hears feedback."""
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine, live = rig.live.engine, rig.live
        item = engine.pending_check
        pieces = ("It keeps", "the reading steady and clear", "for the listener.")
        for piece in pieces[:2]:
            # Their turn is read and its generation starts; their next piece supersedes it
            # before the assessment returns: nothing of the tutor's is said or heard.
            assert learner_turn_card(rig.state, piece) is not None
        whole = " ".join(pieces)
        cards: list[str] = []

        async def model(ctx, _tools):
            cards.append(ctx.items[-1].content[0])
            if len(cards) == 1:
                yield assessment(live)
            else:
                yield "TONE: calm\n<speech>Yes: steady and clear for the listener.</speech>"

        spoken = await _answer(rig, pieces[2], model)
        assert "steady and clear for the listener" in spoken
        assert json.loads(next(
            line[len("DATA: "):] for line in cards[0].splitlines() if line.startswith("DATA: ")
        ))["learnerAnswer"] == whole
        assert [line["answer"] for line in _lines(caplog, "assess_request")] == [whole]
        assert not _lines(caplog, "presence") and not _lines(caplog, "policy_override")
        assert live._answering is not None and live._answering[0] == whole
        await live.tutor_final(spoken, interrupted=False, owner=live.current)
        said = [exchange.said for exchange in live.memory.exchanges]
        assert said[-1] == whole and not any(piece == said_ for piece in pieces
                                             for said_ in said)
        assert engine.learning_evidence.questions[item].attempts == 1
        await rig.close()

    run_virtual(run())


def _reading(intent: str, verdict: str, **fields) -> str:
    """The private assessor's reading of the learner's words."""
    return json.dumps({
        "verdict": verdict, "reason": "question" if verdict == "question" else "missing",
        "intent": intent, "metCriteria": [], "missingCriteria": [], "misconception": "",
        "evidence": "", **fields,
    })


async def _correct_then_cut(rig: SessionRig):
    """A correct answer, its feedback accepted and cut after a few words by the learner."""
    await rig.at_open_question()
    await _answer(rig, ANSWER, _assessor(
        assessment(rig.live), "TONE: celebrate\n<speech>Exactly right, Rakesh.</speech>",
    ))
    feedback = rig.live.current
    assert feedback.decision.verdict == "correct" and rig.live.engine.answer_open
    await rig.live.tutor_final("Exactly right,", interrupted=True, owner=feedback)
    return feedback


def test_a_question_over_the_feedback_on_a_correct_answer_never_takes_the_answer_away():
    """Live, 3 Nov 2026: "Exactly right..." was cut by "Sorry to interrupt, does my accent
    matter for the score?", which was read together with the answer as a question, and the
    tutor asked the answered question again. The question is answered, and the correct
    answer stands, counts once heard, and the lesson goes on."""

    async def run():
        rig = SessionRig()
        feedback = await _correct_then_cut(rig)
        engine = rig.live.engine
        question = engine.pending_question
        asked = "Sorry to interrupt, does my accent matter for the score?"
        said = "Clarity matters more than accent. And yes, exactly right."
        await _answer(rig, asked, _assessor(
            _reading("question", "question"), f"TONE: calm\n<speech>{said}</speech>",
        ))
        reply = rig.live.current
        assert reply.decision == feedback.decision  # the answer's decision stands
        assert asked in reply.card  # and their question is answered first
        assert feedback.question_id not in engine.learning_evidence.questions
        rig.live.turn_heard(reply, said, interrupted=False)
        evidence = engine.learning_evidence.questions[feedback.question_id]
        assert (evidence.attempts, evidence.verdicts[-1]) == (1, "correct")
        await rig.live.tutor_final(said, interrupted=False, owner=reply)
        assert engine.pending_question != question  # never asked again: the lesson went on
        await rig.close()

    run_virtual(run())


def test_a_question_answered_with_the_answer_is_a_closed_exchange_in_the_lessons_memory():
    """Live, 3 Nov 2026 (0440158): "Sorry to interrupt, does my accent matter?" over the
    feedback on a correct answer, read with it as an answer that also asks something, and
    answered first. The lesson's memory kept the answer as an open exchange with no reply,
    and the question as the graded answer. Heard, both are closed: the answer judged, the
    question with its answer beside it, nothing left open to come back to."""

    async def run():
        rig = SessionRig()
        await _correct_then_cut(rig)
        reading = json.loads(assessment(rig.live))
        reading["learnerQuestion"] = "does my accent matter?"
        said = "Clarity matters more than accent. And yes, exactly right."
        asked = "Sorry to interrupt, does my accent matter?"
        expressed = f"TONE: calm\n<speech>{said}</speech>"
        await _answer(rig, asked, _assessor(json.dumps(reading), expressed))
        reply = rig.live.current
        rig.live.turn_heard(reply, said, interrupted=False)
        await rig.live.tutor_final(said, interrupted=False, owner=reply)
        exchanges = rig.live.memory.exchanges
        assert not [item for item in exchanges if not item.reply and not item.verdict]
        (graded,) = [item for item in exchanges if item.verdict]
        assert graded.verdict == "correct" and graded.said.startswith(ANSWER)
        (side,) = [item for item in exchanges if "accent" in item.said and not item.verdict]
        assert side.reply and not side.spoken
        await rig.close()

    run_virtual(run())


def test_words_added_over_the_feedback_never_lower_the_answers_verdict():
    async def run():
        rig = SessionRig()
        feedback = await _correct_then_cut(rig)
        await _answer(rig, "and it should be really fast", _assessor(
            _reading("answer", "incorrect"),
            "TONE: celebrate\n<speech>Exactly right, Rakesh.</speech>",
        ))
        assert rig.live.current.decision == feedback.decision
        await rig.close()

    run_virtual(run())


def test_feedback_heard_counts_the_go_before_later_words_are_read():
    async def run():
        rig = SessionRig()
        await rig.at_open_question()
        engine = rig.live.engine
        model = _assessor(_hint(rig), "TONE: calm\n<speech>Think about the rhythm.</speech>")
        await _answer(rig, "It is fast", model)
        feedback = rig.live.current
        # The feedback's transcript arrived (heard to its end); its end is still queued
        # behind the ink when the learner answers again.
        rig.live.turn_heard(feedback, "Think about the rhythm.", interrupted=False)
        assert engine.learning_evidence.questions[feedback.question_id].attempts == 1
        assert learner_turn_card(rig.state, ANSWER) is not None
        assert engine.pending_answer == ANSWER  # a new answer, not more of the old one
        await rig.live.tutor_final("Think about the rhythm.", interrupted=False, owner=feedback)
        assert engine.learning_evidence.questions[feedback.question_id].attempts == 1
        await rig.close()

    run_virtual(run())


# -- persistence ---------------------------------------------------------------------------


def test_usage_and_lesson_changes_never_put_a_save_on_the_turn_lane():
    async def run():
        rig = SessionRig()
        _usage(rig.state)
        await rig.at_open_question()
        await rig.idle()
        queued = []
        enqueue = rig.lanes.turn.enqueue

        def counted(coroutine):
            queued.append(coroutine)
            enqueue(coroutine)

        rig.lanes.turn.enqueue = counted
        usage = LatestTaskOwner(lambda: publish_usage(
            rig.state, rig.publisher, end=_never_ends, tts_provider="t", tts_model="m",
        ))
        started = len(rig.saves)
        for _ in range(100):
            usage.request()  # a provider usage event
            rig.live._persist()  # a lesson change
            await rig.state.document.write("A note the tutor wrote.")  # a board change
            await asyncio.sleep(0.05)
        await rig.state.persist()
        assert queued == []
        # Five seconds of changes, written latest-wins: a few writes, not three hundred.
        written = len(rig.saves) - started
        assert 1 <= written <= int(5.0 / SAVE_SECONDS) + 3
        assert rig.publisher.at("session_cost")
        await rig.close()

    run_virtual(run())


async def _never_ends(cause: str, detail: str) -> None:
    raise AssertionError(f"the lesson must not end: {cause} {detail}")


def test_the_learner_is_answering_only_while_a_question_is_open_and_the_floor_is_theirs():
    """The session holds a pause longer (``endpointing_delays(answering=True)``) only while
    a question of the tutor's is open for the learner's answer."""

    async def run():
        rig = SessionRig()
        await rig.live.start()
        assert rig.live.answering  # the greeting's question, heard
        await rig.live.begin(rig.live.engine.opening())  # the tutor teaches: its floor
        assert not rig.live.answering
        for _ in range(10):
            await rig.live.tutor_final(HANDS_OVER, interrupted=False)
            if rig.live.engine.floor_open and rig.live.engine.pending_question:
                break
        assert rig.live.answering
        rig.live.listening.arm("monologue", respond_seconds=40)  # a task listens its own way
        assert not rig.live.answering
        await rig.close()

    run_virtual(run())
