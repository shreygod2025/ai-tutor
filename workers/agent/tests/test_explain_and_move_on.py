""""Explain" and "move on" land on the right move, during an open question and during
teaching (TCY #8; owner, 12 Nov 2026). What the learner meant is the model's reading (the
INTENT the private assessor or the speaking turn writes); code routes it:

- an open question, "can you explain that again?" (question): explained again, the
  question stays open, nothing spent;
- an open question, "I don't get it, explain please" (dont_know): taught, never
  corrected, and the lesson goes on; the question is not asked again;
- an open question, "move on" (next) or "skip this one" (move_on): that question is
  skipped, never asked again, and the part goes on from there;
- teaching, "can you explain that again?": the reply explains the point again, simpler,
  and carries the move on;
- teaching, "move on" or "skip this": nothing is open, so the part is put aside and the
  next part follows, never brought back.
"""

from __future__ import annotations

import pytest

from support import blueprint, speak, to_check
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.prompts import intent_definitions
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn


def _read(engine: LessonEngine, said: str, intent: str, verdict: str = "uncertain",
          reason: str = "non_answer"):
    """The learner says ``said`` with a check open; the private assessor reads ``intent``."""
    import json

    beat = engine.on_learner(said)
    assert beat.grades, beat.kind
    raw = json.dumps({
        "verdict": verdict, "reason": reason, "intent": intent, "metCriteria": [],
        "missingCriteria": list(engine.assessment_context(beat)["criteria"]),
        "misconception": "", "evidence": "", "navigationTarget": "", "learnerQuestion": "",
        "formSlip": "",
    })
    return accept_assessment(engine, beat, raw)


def test_explain_that_again_with_a_question_open_explains_and_keeps_it_open() -> None:
    engine = LessonEngine(blueprint())
    to_check(engine)
    selected = _read(engine, "can you explain that again?", "question", "question", "question")
    assert selected.decision.action == "clarify" and not selected.decision.counts_attempt
    assert "A request to explain again, more simply or more slowly" in selected.card
    finish_turn(engine, selected, "TONE: warm\nSure: steady means one pace. [[ask]] So?")
    assert engine.pending_check == "s1c2k" and engine.floor_open
    assert engine.states["s1"].check("s1c2k").attempts == 0


def test_explain_please_with_a_question_open_is_taught_and_the_lesson_goes_on() -> None:
    engine = LessonEngine(blueprint())
    to_check(engine)
    selected = _read(engine, "I don't get it, explain please", "dont_know")
    assert selected.decision.action == "correct" and not selected.decision.praise_allowed
    assert "They did not know it, which is fine" in selected.card
    assert "never put the question again" in selected.card
    finish_turn(engine, selected, "TONE: warm\nThat's fine. [[answered]] Steady wins. Next?")
    assert engine.pending_check != "s1c2k"
    assert engine.states["s1"].check("s1c2k").result == "shown"


@pytest.mark.parametrize(("said", "intent"), [("move on", "next"), ("skip this one", "move_on")])
def test_move_on_with_a_question_open_skips_it_for_good(said: str, intent: str) -> None:
    engine = LessonEngine(blueprint())
    to_check(engine)
    selected = _read(engine, said, intent)
    turn = finish_turn(engine, selected, f"INTENT: {intent}\nTONE: warm\nSure.")
    state = engine.states["s1"]
    assert state.check("s1c2k").result == "skipped" and state.chunk("s1c2").status == "skipped"
    # The part goes on from there: its next question, never the skipped one.
    assert turn.next_beat is not None and turn.next_beat.target_id == "s1"
    speak(engine, turn.next_beat)
    assert engine.pending_check == "s1q1"


def test_explain_that_again_while_teaching_explains_simpler_and_carries_on() -> None:
    engine = LessonEngine(blueprint())
    finish_turn(engine, engine.opening(), "Here's why speed is not", interrupted=True)
    reply = engine.on_learner("sorry, can you explain that again?")
    assert reply.kind == "reply"
    assert "asked to explain again: explain the same point once more, a different and " \
           "simpler way" in reply.card
    assert "carry the move on from exactly that point" in reply.card


@pytest.mark.parametrize(("said", "intent"), [("okay, move on", "next"), ("skip this", "move_on")])
def test_move_on_while_teaching_puts_the_part_aside_for_good(said: str, intent: str) -> None:
    engine = LessonEngine(blueprint())
    finish_turn(engine, engine.opening(), "Here's why speed is not", interrupted=True)
    reply = engine.on_learner(said)
    turn = speak(engine, reply, f"INTENT: {intent}\nTONE: warm\nSure, moving on.")
    s1 = engine.states["s1"]
    assert s1.done and s1.flagged("moved_on") and not s1.flagged("retrieve")
    assert turn.next_beat is not None and turn.next_beat.target_id == "s2"


def test_the_intents_say_what_each_request_is() -> None:
    definitions = intent_definitions()
    assert "explain please" in definitions and "it is taught to them" in definitions
    assert "or would rather skip this question" not in definitions
    assert "come back to it another time" not in definitions
    assert "A question they skip is not brought back" in definitions
    assert "'can you explain that again?'" in definitions
