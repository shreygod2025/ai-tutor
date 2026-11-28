"""An interrupted lesson resumes where it left off (TCY demo feedback)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from support import (
    ANSWER,
    QUESTION,
    _state,
    answer,
    blueprint,
    judgment,
    past_tense_plan,
    to_check,
)
from support import _resume_live as _live
from tutor_agent.checkpoint import lesson_snapshot, restore_lesson
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.pedagogy import Credit
from tutor_agent.lesson.response import WAIT, accept_assessment
from tutor_agent.lesson.turns import finish_turn


def test_the_engine_round_trips_its_cursor_ledger_and_pending_question():
    engine = LessonEngine(blueprint())
    to_check(engine)
    answer(engine)  # the chunk's check answered: the document's own question is open
    # One answer off the point: the question put once in fresh words, still open.
    beat = engine.on_learner("my favourite book is about trains")
    beat = accept_assessment(engine, beat, judgment(engine, beat, "incorrect",
                                                    reason="off_topic"))
    assert beat.decision.action == "rephrase"
    finish_turn(engine, beat, "Let me put it another way. [[ask]] Why does steady reading help?")
    assert engine.pending_check == "s1q1"
    # What an aside showed of a later chunk, read by the evidence reader.
    engine.credit((Credit("s2c3k.1", "a steady pace", 3, "shown"),), 3)
    saved = engine.snapshot()
    # The checkpoint holds the checks asked, as heard, the credits and the check open.
    assert [(c["check_id"], c["result"]) for c in saved["checksAsked"]] == [
        ("s1c2k", "independent"), ("s1q1", "unassessed"),
    ]
    assert [c["criterion_id"] for c in saved["credits"]] == ["s2c3k.1"]
    assert saved["openCheck"]["check_id"] == "s1q1"
    other = LessonEngine(blueprint())
    other.restore(saved)
    assert (other.index, other.stage) == (engine.index, "ask")
    assert other.pending_check == "s1q1" and other.floor_open and other.pending_question
    assert other.open_check == engine.open_check and other.credits_log == engine.credits_log
    assert other.checks_asked() == engine.checks_asked()
    assert other.states["s1"].check("s1q1").attempts == 1
    assert other.states == engine.states and other.revealed == engine.revealed
    assert other.learning_evidence.questions.keys() == engine.learning_evidence.questions.keys()
    assert other.snapshot() | {"elapsedSeconds": 0} == saved | {"elapsedSeconds": 0}
    # The learner has the floor: no beat to speak, the caller welcomes them back.
    assert other.resume_beat() is None
    # Interrupted mid-teaching instead: the target's current move is taught again.
    fresh = LessonEngine(blueprint())
    fresh.restore(LessonEngine(blueprint()).snapshot())
    beat = fresh.resume_beat()
    assert beat is not None and beat.kind == "teach" and "Not a race" in beat.card
    assert beat.policy.ref == "s1c1" and beat.then.chunk_id == "s1c2"


def test_a_checkpoint_taken_while_a_chunk_with_board_items_is_taught_is_json():
    engine = LessonEngine(blueprint())
    engine.opening()  # s1's first chunk, with its note and its list
    saved = json.loads(json.dumps(engine.snapshot()))
    restored = LessonEngine(blueprint())
    restored.restore(saved)
    resumed = restored.resume_beat()
    assert resumed.policy.ref == "s1c1"
    assert [part.chunk_id for part in resumed.then.briefs] == ["s1c1"]
    assert [item.id for item in resumed.board] == ["s1b1", "s1b2"]


def test_a_restart_while_the_tutor_waits_for_more_keeps_the_first_half_of_the_answer():
    """The learner gave a few words, the tutor waited for the rest, and the worker restarted
    in between: the rest still joins the first half as one answer."""
    plan = past_tense_plan()
    engine = LessonEngine(plan)
    opening = engine.opening()
    assert opening.then.question == QUESTION  # the chunk ends on the document's question
    finish_turn(engine, opening, f"Today we use went. [[ask]] {QUESTION}")
    assert engine.floor_open and engine.pending_check == "past-check"
    more = json.dumps({
        "verdict": "uncertain", "reason": "non_answer", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": "more", "evidence": "He",
    })
    assert accept_assessment(engine, engine.on_learner("He"), more).kind == WAIT
    restarted = LessonEngine(plan)
    restarted.restore(engine.snapshot())
    restarted.on_learner("went yesterday.")
    assert restarted.pending_answer == "He went yesterday."


def test_a_checkpoint_from_another_lesson_is_refused():
    engine = LessonEngine(blueprint())
    with pytest.raises(ValueError):
        engine.restore({**engine.snapshot(), "index": 99})


def test_a_restarted_worker_welcomes_the_learner_back_and_re_asks():
    async def run() -> tuple[list[str], dict[str, Any], str]:
        state = _state()
        cards: list[str] = []
        scheduled: list[Any] = []
        live = _live(state, cards, scheduled)
        await live.start()
        assert live.engine.stage == "opening" and live.engine.floor_open  # its question open
        await state.document.heading("Not a race")
        saved = lesson_snapshot(state)
        for coro in scheduled:
            coro.close()

        other_state = _state()
        other_cards: list[str] = []
        other_scheduled: list[Any] = []
        other = _live(other_state, other_cards, other_scheduled)
        restore_lesson(other_state, saved)
        await other.resume_from_checkpoint()
        for coro in other_scheduled:
            coro.close()
        return other_cards, saved, live.engine.pending_question

    cards, saved, pending = asyncio.run(run())
    assert saved["kind"] == "lesson" and saved["board"]["commands"]
    assert cards and "WELCOME BACK" in cards[-1] and pending in cards[-1]


def test_a_restarted_worker_teaches_the_current_move_again_when_no_question_is_pending():
    async def run() -> list[str]:
        state = _state()
        _live(state, [], [])
        saved = lesson_snapshot(state)  # nothing taught yet
        other_state = _state()
        cards: list[str] = []
        other = _live(other_state, cards, [])
        restore_lesson(other_state, saved)
        await other.resume_from_checkpoint()
        return cards

    cards = asyncio.run(run())
    assert cards and "TURN CARD — TEACH" in cards[-1] and "Not a race" in cards[-1]


def test_a_checkpoint_of_another_compiled_lesson_is_refused():
    state = _state()
    _live(state, [], [])
    saved = lesson_snapshot(state)
    with pytest.raises(ValueError):
        restore_lesson(state, {**saved, "lessonDigest": "other/1"})
    # Answering after a restore keeps grading as before.
    restore_lesson(state, saved)
    engine = state.live_lesson.engine
    to_check(engine)
    _beat, turn = answer(engine, "correct", ANSWER)
    assert turn.result.verdict == "correct"


def _as_a_v2_worker_wrote_it(saved: dict[str, Any]) -> dict[str, Any]:
    """``saved`` as a worker of the release before the redesign wrote it mid-lesson: the
    engine's plan shape 2, its target states under the v2 policy (an open item, item
    records, the stage a step down returns to), on the same lesson."""
    old = json.loads(json.dumps(saved))
    engine = old["lesson"]["engine"]
    engine["schemaVersion"] = 2
    engine["stage"], engine["pendingItem"] = "ask", "s1i1"
    engine["targets"] = {"policyVersion": "tcy.tutor.pedagogy.v2", "targets": [{
        "target_id": "s1", "status": "in_progress", "stage": "guided", "item_id": "s1i1",
        "pending": "", "delivered": ["s1e1", "s1e2"], "remediation": [], "confirmations": 0,
        "flags": [], "retrievals": [], "started_at": 0.0, "closed_at": -1.0,
        "items": [{"item_id": "s1i1", "stage": "guided", "attempts": 0}], "return_to": "",
    }]}
    return old


def test_a_checkpoint_a_v2_lesson_wrote_restores_nothing_and_the_lesson_starts_fresh():
    """REDESIGN 7.1: a checkpoint from a v2 session is refused whole, even on the same
    lesson's digest; the session (``run_livekit_agent_session``) then starts the lesson
    afresh, from its greeting, with nothing of the old one carried in."""

    async def run() -> None:
        state = _state()
        cards: list[str] = []
        live = _live(state, cards, [])
        fresh = json.loads(json.dumps(live.snapshot()))
        saved = _as_a_v2_worker_wrote_it(lesson_snapshot(state))
        with pytest.raises(ValueError):
            restore_lesson(state, saved)
        after = live.snapshot()
        assert {k: v for k, v in after["engine"].items() if k != "elapsedSeconds"} == {
            k: v for k, v in fresh["engine"].items() if k != "elapsedSeconds"
        }
        assert live.engine.pending_check == "" and live.engine.states["s1"].status == "unseen"
        # The lesson opens from its greeting, on its own opening question.
        await live.start()
        assert live.engine.stage == "opening" and live.engine.floor_open

    asyncio.run(run())


def test_a_pause_resumes_from_what_the_learner_heard_and_welcomes_them_back():
    # Live, 18 Oct 2026: the resume took the whole generated turn as heard, so the tutor
    # carried on from its end and the middle of the explanation was lost.
    async def run() -> tuple[str, str, str]:
        state = _state()
        cards: list[str] = []
        scheduled: list[Any] = []
        live = _live(state, cards, scheduled)
        await live.start()
        live.user_turn("Honestly I am still unsure, it is my first time.")
        # Their answer is read privately, as the session reads it, and the place turn that
        # meets it is the one spoken and paused.
        live.current = accept_assessment(
            live.engine, live.current, json.dumps({"claims": [], "credits": []}),
        )
        assert "THE FIRST STEP" in live.current.card
        heard = "Steady reading is about pace, and pace is about the gaps between groups."
        unheard = " Each group is one thought, and the voice rests at its end. Which matters?"

        async def chunks():
            yield f"TONE: calm\n{heard}{unheard}"

        [piece async for piece in live.stream(chunks())]
        live.heard(heard)  # the session reports the text the voice had delivered
        await live.resume()
        for coro in scheduled:
            coro.close()
        return cards[-1], heard, unheard

    card, heard, unheard = asyncio.run(run())
    assert "RESUMING" in card and heard in card and unheard.strip() not in card
    assert "shows you know they are back and where you both were" in card
