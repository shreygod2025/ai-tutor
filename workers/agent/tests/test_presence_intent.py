"""A greeting or a check that the tutor is there is its own intent, ``presence``, and code
answers it.

Live, 3 Nov 2026 (run14, Claude Haiku): "Hello? Are you there?" on the greeting's open
question was read as INTENT feeling; the turn apologised for a connection drop and asked
whether the lesson had started. Presence was defined only inside ``chat``. It is now an
intent of the protocol, defined for the speaking model and the private assessor alike, and
code takes the presence path on it for any open question: a scripted line, the question
still open, nothing graded.
"""

from __future__ import annotations

import json

from support import answer_opening, blueprint, judgment, to_check
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.memory import NOISE_INTENTS
from tutor_agent.lesson.prompts import (
    INTENTS,
    PRESENCE_INTENTS,
    intent_definitions,
    intent_rules,
)
from tutor_agent.lesson.response import WAIT, accept_assessment, assessment_request
from tutor_agent.lesson.turns import finish_turn, opener_line

HELLO = "Hello? Are you there?"


def test_presence_is_an_intent_of_the_protocol_and_never_a_feeling() -> None:
    assert "presence" in INTENTS and "presence" in PRESENCE_INTENTS
    assert set(PRESENCE_INTENTS) <= set(NOISE_INTENTS)  # never evicts a teaching turn
    definitions = intent_definitions()
    assert "presence = a greeting or a check that you are there" in definitions
    assert "'hello, are you there?'" in definitions
    assert "never feeling and never a sign that the sound dropped" in definitions
    assert "A greeting or a check that you are there is never feeling" in definitions
    # A greeting is no longer filed under chat.
    chat = definitions[definitions.index("chat = "):definitions.index("dont_know = ")]
    assert "hello" not in chat
    rules = intent_rules(graded=False)
    assert "For more and presence while a question of yours is open" in rules
    # A remark is the model's to answer, briefly, the question still open.
    assert "For chat while a question of yours is open: reply to what they said" in rules


def test_the_private_assessor_reads_presence_and_code_waits_on_the_question() -> None:
    engine = LessonEngine(blueprint())
    to_check(engine)
    question = engine.pending_question
    beat = engine.on_learner(HELLO)
    assert "presence = a greeting" in assessment_request(engine, beat)
    waited = accept_assessment(engine, beat, judgment(engine, beat, intent="presence"))
    assert waited.kind == WAIT and waited.card == ""
    assert engine.floor_open and engine.pending_question == question
    assert not engine.learning_evidence.questions


def test_presence_on_the_greetings_question_is_never_taken_as_an_answer_or_a_feeling() -> None:
    # run14: the place beat, the greeting's question open, read by the speaking model
    # (after the private reading of the opening answer, which claims nothing here).
    engine = LessonEngine(blueprint())
    engine.open_with(opener_line(engine.blueprint))
    opener = engine.pending_question
    hello = answer_opening(engine, HELLO)
    turn = finish_turn(
        engine, hello,
        "INTENT: presence\nTONE: calm\nSorry, I think my voice cut out for a moment there.",
    )
    assert turn.result.suppressed and turn.speech == ""  # code's scripted line answers
    assert engine.stage == "opening" and engine.pending_question == opener
    assert not engine._opening_answer and not engine.learner_told


def test_the_lab_counts_a_presence_turn_as_a_deliberate_wait() -> None:
    from eval.tutor_lab.lesson import WAITING_INTENTS

    assert WAITING_INTENTS == frozenset(PRESENCE_INTENTS)
    assert json.dumps(sorted(WAITING_INTENTS)) == '["more", "presence"]'


def test_a_remark_on_an_open_question_is_answered_by_the_model_never_the_presence_line() -> None:
    """Live, 4 Nov 2026 (session 30b8ffda): the last third of a spoken answer, assessed
    alone, was read as a remark, and code said "I'm here. Take your time; the question is
    on the board." A remark is not presence: the speaking model replies to it in a sentence
    and the question stays open, nothing graded."""
    assert "chat" not in PRESENCE_INTENTS and "chat" in NOISE_INTENTS
    engine = LessonEngine(blueprint())
    to_check(engine)
    question = engine.pending_question
    beat = engine.on_learner("okay, nice")
    read = accept_assessment(engine, beat, judgment(engine, beat, "uncertain", intent="chat"))
    assert read.kind != WAIT and read.card and read.decision.action == "clarify"
    assert "they made a remark, not an answer" in read.card
    turn = finish_turn(engine, read, "INTENT: chat\n<speech>Glad you like it.</speech>")
    assert "Glad you like it." in turn.speech and not turn.result.suppressed
    assert engine.floor_open and engine.pending_question == question
    assert not engine.learning_evidence.questions


def test_a_remark_read_by_the_speaking_model_is_spoken_and_the_question_stays_open() -> None:
    # The greeting's question, read by the speaking model's INTENT line (the private
    # reading of the opening answer claims and credits; it reads no intent).
    engine = LessonEngine(blueprint())
    engine.open_with(opener_line(engine.blueprint))
    opener = engine.pending_question
    remark = answer_opening(engine, "Okay.")
    turn = finish_turn(engine, remark, "INTENT: chat\nTONE: calm\nTake all the time you need.")
    assert not turn.result.suppressed and turn.speech == "Take all the time you need."
    assert engine.stage == "opening" and engine.pending_question == opener and engine.floor_open
    assert not engine._opening_answer and not engine.learner_told
