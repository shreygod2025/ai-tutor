"""The lesson teaches toward each target's capability and asks only the questions the plan
holds (TCY's engineering review, 30 Oct 2026: "the tutoring flow was rigid and read out the
document rather than teach"; "questions shouldn't be frivolous and should check a learning
objective").

A chunk's question comes only after its teaching, unless the chunk opens on a case for the
learner to try first; a turn with nothing to ask asks nothing and the lesson goes straight
on; a target with no check moves on with no question made up to end it; its first card says
what the learner will be able to do and what it builds on; an early answer about a later
target never skips its checks; a resumed turn adds no question its card does not hold.
"""

from __future__ import annotations

from support import _target, answer, blueprint, describe, speak, taught_task_plan
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.pedagogy import Evidence
from tutor_agent.lesson.prompts import resume_card

TAUGHT = "That is the whole idea for this move."
#: What a teaching card says when the next move follows at once.
ASKS_NOTHING = "the next move follows at once. Ask nothing: no question, no check-in"


def _teaching(sid: str, title: str, **fields) -> dict:
    """A target that only teaches: its chunks and example, nothing asked."""
    return _target(sid, title, check=False, document=False, target_check=False, **fields)


def test_teaching_moves_run_on_their_own_before_the_targets_first_question():
    # TCY test A: the first question is asked only after the teaching it checks. s1c1 is
    # brief, said in passing; s1c2 has no case to try first, so it is taught, and its check
    # ends the same turn.
    engine = LessonEngine(blueprint())
    first = engine.opening()
    assert [part.chunk_id for part in first.then.briefs] == ["s1c1"]
    assert first.waits and "CHECK s1c2k (apply)" in first.card
    card = first.card
    assert card.index("IN PASSING FIRST") < card.index("TEACH, in your own spoken words")
    assert card.index("TEACH, in your own spoken words") < card.index("CHECK s1c2k (apply)")
    speak(engine, first, TAUGHT + " What would you keep steady?")
    assert engine.floor_open and engine.pending_check == "s1c2k"
    assert engine.states["s1"].delivered == ("s1c1", "s1c2", "s1x1")


def test_a_target_with_nothing_to_ask_moves_on_with_no_question_made_up():
    # TCY test B: no check produces no synthetic question and no idle wait.
    engine = LessonEngine(blueprint(targets=[
        _teaching("s1", "Not a race"), _target("s2", "Thought groups", needs=["s1"]),
    ]))
    assert engine.blueprint.targets[0].checks() == []
    assert engine.blueprint.targets[0].document_questions == []
    beat = engine.opening()
    # Its brief chunks said in passing, nothing asked on them, and straight into the next
    # target, which builds on it: the turn's one question is that target's own check.
    assert 'IN PASSING FIRST, from "Not a race", nothing asked on it' in beat.card
    assert ASKS_NOTHING not in beat.card and "(a friendly check-in" not in beat.card
    assert beat.waits and beat.then.target.id == "s2" and beat.then.check_id == "s2c2k"
    assert beat.card.count("Write ONE short question") == 1
    speak(engine, beat, TAUGHT + " What would you keep steady?")
    assert engine.index == 1 and engine.floor_open and engine.pending_check == "s2c2k"


def test_the_first_card_of_a_target_names_its_capability_and_what_it_builds_on():
    engine = LessonEngine(blueprint(targets=[
        _teaching("s1", "Not a race"), _target("s2", "Thought groups", needs=["s1"]),
    ]))
    beat = engine.opening()  # "Not a race" said in passing, then "Thought groups"
    assert beat.then.target.id == "s2" and beat.then.builds_on == '"Not a race"'
    assert ('FOR THIS TARGET: they will be able to explain why Thought groups matters. '
            'It builds on "Not a race".') in beat.card
    speak(engine, beat, TAUGHT + " What would you keep steady?")
    second, _turn = answer(engine, "correct")
    assert "FOR THIS TARGET" not in second.card and "It builds on" not in second.card


def test_an_early_answer_marks_only_a_target_still_ahead_and_skips_none_of_its_checks():
    # TCY test G: the taught mark never bypasses a later target's checks or tasks.
    engine = LessonEngine(blueprint(targets=[
        _target("s1", "Not a race"), _target("s2", "Thought groups"),
        _target("s3", "Pausing"),
    ]))
    engine.index = 1
    engine._taught_heard.clear()
    engine.taught_delivered("s1, s3")
    assert engine._taught_heard == {"s3"}
    engine.taught_ahead.add("s3")
    first = engine._policy_move(2, None, peek=True)
    assert engine._card_move(2, first).taught_ahead
    # Its teaching and every one of its checks are still ahead of it.
    assert first.action == "explain" and first.ref == "s3c1"
    state = first.state
    for ref in ("s3c1", "s3c2", "s3x1"):
        move = engine._policy_move(2, Evidence.delivered(ref), peek=True, state=state)
        state = move.state
    assert move.action == "ask" and move.check_id == "s3c2k"


def test_a_resumed_turn_ends_on_a_question_only_when_its_card_has_one():
    # TCY test H: recovery resumes the same move without inserting a new question.
    card = resume_card("TURN CARD — EXPLAIN", "and that is why steady reading")
    assert "End on the card's question only when the card has one" in card
    assert "end on the question." not in card


def test_a_target_with_tasks_and_no_question_goes_from_its_teaching_straight_to_the_task():
    # TCY: a concept check before a target's tasks only when the plan holds one; with none,
    # the tutor teaches and hands over to the task with no extra question.
    engine = LessonEngine(taught_task_plan([describe()]))
    beat = engine.opening()
    while beat.target_id == "s1":
        # A chunk of s1 taught with no check of its own hands the floor back on a question
        # that has them use it, met before the lesson goes on.
        beat = speak(engine, beat, TAUGHT).next_beat or engine.on_learner("I see, yes.")
    # s2's one chunk, said in passing, and the task straight after it, put by code.
    assert beat.kind == "teach" and not beat.waits
    assert "THEN: the practice comes now, a task from the document" in beat.card
    assert "CHECK" not in beat.card
    turn = speak(engine, beat, TAUGHT)
    assert turn.next_beat is not None and turn.next_beat.kind == "task_present"
    assert engine.stage == "task"
