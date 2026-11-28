"""Reactions are sized to the learner, and the lesson paces itself by the clock.

A reaction is sized to what the learner needs, never a word quota. A miss is met once,
set right and its idea taught from the chunk and the material, and the lesson goes on. A
turn that answers the learner and goes on teaches the next move's media in the same breath.
The clock is physical: it counts to the session's deadline from the learner's join, and it
always leaves the recap its time.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from support import (
    HANDS_OVER,
    _live,
    _target,
    answer,
    begin,
    blueprint,
    describe,
    judgment,
    select,
    speak,
    taught_task_plan,
    to_check,
    to_tasks,
)
from tutor_agent.lesson.blueprint import Media
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.limits import LESSON

RESERVE = float(LESSON["pace"]["recapReserveSeconds"])


# -- reactions sized to the learner ---------------------------------------------------------


def test_no_card_asks_for_a_reaction_by_word_count():
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat, _turn = answer(engine)
    assert beat.decision.action == "advance"
    assert "a reaction of at most" not in beat.card and "same breath" not in beat.card
    assert "at most" not in beat.card and "'Perfect.'" not in beat.card


def test_a_right_answer_hears_what_it_got_with_a_few_of_their_words():
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat, _turn = answer(engine, "correct", "steady, so no restarts")
    assert beat.decision.action == "advance"
    assert "exactly what they got right, with a few of their words" in beat.card
    assert "Do not teach it again." in beat.card and "Do NOT restate" not in beat.card


def test_an_assessed_miss_is_met_on_its_check_from_the_material_that_settles_it():
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat = engine.on_learner("I am not sure at all about this")
    assert beat.kind == "grade" and assessment_request(engine, beat) is not None
    selected = accept_assessment(engine, beat, judgment(engine, beat, "incorrect"))
    # Met once: set right and its idea taught from the chunk, then the lesson goes on.
    assert selected.decision.action == "correct"
    assert selected.then is not None and selected.then.check_id == "s1q1"
    material = engine.blueprint.targets[0].chunks[1].material.text
    assert f"MATERIAL (nothing beyond it): {material}" in selected.card
    assert "THE IDEA (what the check is on):" in selected.card
    assert "never put the question again" in selected.card
    assert "Never open with words of agreement" in selected.card


def test_a_turn_that_answers_without_assessment_puts_the_next_moves_media_up_first():
    live, _state, _waits = _live()
    picture = Media(id="m1", kind="image", assetId="a1")
    then = replace(live.engine._card_move(0, live.engine._policy_move(0, None, peek=True)),
                   media=(picture,))
    for kind in ("ack", "reply", "place"):
        beat = Beat(kind, "card", "s1", listens=True, then=then)
        assert live._taught_next(beat) == (picture,)
    assert live._taught_next(Beat("ask", "card", "s1", then=then)) == ()


# -- the clock ----------------------------------------------------------------------------


def test_the_lesson_clock_counts_to_the_deadline_from_the_learners_join():
    now = {"t": 0.0}
    engine = LessonEngine(blueprint(), session_seconds=900, clock=lambda: now["t"])
    now["t"] = 400  # a prepare ran for minutes before the learner joined
    engine.align_clock(900)
    assert round(engine.remaining()) == 900 and not engine.wrap_due()
    now["t"] += 900 - RESERVE + 1
    assert engine.wrap_due()


def test_time_up_takes_a_waiting_lesson_to_its_recap_and_a_speaking_one_after_its_turn():
    async def run() -> None:
        live, _state, _waits = _live()
        await begin(live)
        live.engine.align_clock(RESERVE - 1)  # the deadline, as the session's timer knows it
        await live.time_is_up()  # the first turn is still being spoken
        assert live.engine.stage != "recap" and live._wrap_due
        await live.tutor_final(HANDS_OVER, interrupted=False)  # its move ends: no more teaching
        assert live.engine.stage == "recap" and live.current.kind == "recap"
        assert "Time is nearly up" in live.current.card
        waiting, _state, _waits = _live()
        await begin(waiting)
        for _ in range(3):  # through the teaching, to the first open check
            if waiting.engine.floor_open:
                break
            await waiting.tutor_final(HANDS_OVER, interrupted=False)
        assert waiting.engine.floor_open
        await waiting.time_is_up()
        assert waiting.engine.stage == "recap" and waiting.current.kind == "recap"
        await waiting.time_is_up()  # once
        assert waiting.current.kind == "recap"

    asyncio.run(run())


def test_a_task_hands_over_to_the_recap_when_only_its_time_is_left():
    now = {"t": 0.0}
    engine = LessonEngine(
        taught_task_plan([describe(), select()]), session_seconds=900, clock=lambda: now["t"],
    )
    to_tasks(engine)
    assert engine.stage == "task"
    now["t"] = 900 - RESERVE + 1
    beat = engine._task_next()
    assert beat.kind == "recap" and engine.stage == "recap" and engine.task is None


# -- the planned pace (lesson.pace) ----------------------------------------------------------


def test_behind_its_planned_pace_every_card_tightens_the_lesson_and_says_nothing_of_time():
    """TCY #1, #15 (owner, 12 Nov 2026): a lesson is planned for lesson.pace.baseMinutes.
    While the time gone and the teaching still to come would run past it, each card keeps
    the parts to their core, an optional part to a sentence, no warm-up question; the
    learner is never asked about time or told what is left. The safety stop is far."""
    from tutor_agent.lesson.prompts import PACE_MARK, PACE_RULE, TIME_MARK

    now = {"t": 0.0}
    lesson = blueprint(targets=[_target("s1", "Not a race"),
                                _target("s2", "Thought groups", priority="optional")])
    engine = LessonEngine(lesson, session_seconds=3600, clock=lambda: now["t"])
    assert engine.planned_seconds == float(LESSON["pace"]["baseMinutes"]) * 60
    first = engine.opening()
    assert PACE_MARK not in first.card and TIME_MARK not in first.card
    assert not engine.behind_pace() and not engine.short_of_time()
    to_check(engine)
    now["t"] = engine.planned_seconds  # the whole plan's time is gone, s1 is still open
    assert engine.behind_pace() and engine.short_of_time()
    beat, turn = answer(engine)
    assert PACE_MARK in beat.card and PACE_RULE in beat.card and TIME_MARK not in beat.card
    assert "never ask them about it" in beat.card and "no warm-up question" in beat.card
    # The optional part is covered in a sentence.
    for _ in range(10):
        nxt = turn.next_beat
        if nxt is None:
            beat, turn = answer(engine)
            continue
        if nxt.target_id == "s2" and nxt.then is not None and nxt.then.points:
            assert nxt.then.brisk and "its idea in a sentence" in nxt.card
            assert "Say nothing about time" in nxt.card
            break
        turn = speak(engine, nxt)
    else:
        raise AssertionError("s2 was never taught")


def test_near_the_safety_stop_the_card_keeps_the_clock_for_the_tutor_only():
    from tutor_agent.lesson.prompts import time_line

    line = time_line(300.0, 3)
    assert line.startswith("TIME:") and "no warm-up question" in line
    assert "never tell them how long is left or what is left, and never ask them about time" in line
    assert time_line(3000.0, 1) == ""
