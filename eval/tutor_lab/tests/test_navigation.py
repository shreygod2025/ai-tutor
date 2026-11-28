"""Offline navigation acceptance through production assessment and turn completion.

The assessor and renderer are scripted; no provider or live room is contacted. These
cases prove that an accepted request changes the lesson, preserves its approved
exercise, and cannot become an academic answer through the speaking model.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.navigate import is_practice
from tutor_agent.lesson.prompts import agreed_line
from tutor_agent.lesson.response import accept_assessment, assessment_request, response_headers
from tutor_agent.lesson.turns import finish_turn

from eval.tutor_lab.response import generate_turn, position
from eval.tutor_lab.tests.support import ScriptedModel, attempts, chunk, keyed, plan_of

INTRO_TITLE = "Two question types: diagram labelling and flowchart completion"
#: The first target's own question: the document's, with no answer in the document.
INTRO_QUESTION = "Which of the two question types have you met before?"
#: The question the tutor writes live for a strategy target's check.
LABELS = "How do labels help you listen?"
EXERCISE = "Listen to the recording and label the five gaps in the diagram."
EXPECTED = "egg, larva, pupa, adult, queen"


def _strategy(number: int, title: str, **fields: Any) -> dict[str, Any]:
    """A strategy target: one chunk, which asks nothing, then its target check, which the
    tutor writes live."""
    block = f"P{number}"
    return {
        "id": f"s{number}", "kind": "know", "capability": "Explain how labels guide listening",
        "evidence": "Says the labels give clues", "displayTitle": title,
        "sources": [{"blockId": block, "role": "teach"}],
        "chunks": [chunk(f"s{number}c1", "Read the labels.", block=block)],
        "targetCheck": {
            "id": f"s{number}k", "intent": "They explain how the labels guide their listening.",
            "kind": "explain",
            "criteria": [{"id": f"s{number}k.1", "says": "Explains that labels give clues",
                          "cites": [block]}],
        },
        **fields,
    }


def _exercise(qid: str, stage: str, prompt: str = EXERCISE, block: str = "P6") -> dict[str, Any]:
    """The document's own labelling exercise, played from its recording over its diagram."""
    return keyed(qid, prompt, EXPECTED, criteria=["Supplies the five diagram labels"],
                 stage=stage, block=block, media=["diagram", "recording"])


def plan() -> BlueprintV3:
    targets = [_strategy(number, f"Strategy section {number}") for number in range(1, 8)]
    # The question-type introduction asks the document's own question, which has no key,
    # right after its chunk is taught.
    targets[0].update(displayTitle=INTRO_TITLE, targetCheck=None, documentQuestions=[{
        "id": "s1q1", "blockId": "P1", "prompt": INTRO_QUESTION, "chunk": "s1c1",
        "stage": "chunk", "key": None,
    }])
    targets[4].update(
        displayTitle="Worked example: The Operational Cycle",
        chunks=[chunk("s5c1", "Read the labels.", block="P5", examples=[{
            "id": "s5c1x1", "kind": "case", "text": "The float is activated by satellite.",
            "cites": ["P5"],
        }])],
    )
    # No practice word in its title: two of the document's own questions are enough.
    targets[5].update(displayTitle="Pollination", targetCheck=None, documentQuestions=[
        _exercise("s6q1", "practice"),
        keyed("s6q2", "Which clues helped with the diagram?", "The existing labels gave clues.",
              criteria=["Explains a useful clue"], block="P6"),
    ])
    # The practice by its title: nothing to teach first, the exercise is its first move.
    targets[6].update(
        displayTitle="Practice Test 2: Extracting Gas", chunks=[], targetCheck=None,
        documentQuestions=[_exercise("s7q1", "mastery", "Label the five parts of the diagram.",
                                     "P7")],
    )
    return plan_of(
        targets, title="Diagram labelling", goal="Label a diagram from a recording",
        media=[
            {"id": "diagram", "kind": "image", "assetId": "diagram-asset", "title": "Diagram"},
            {"id": "recording", "kind": "audio", "assetId": "audio-asset",
             "title": "Recording"},
        ],
    )


def ready() -> LessonEngine:
    """The first target taught; its own question, ungraded, on the floor."""
    engine = LessonEngine(plan(), clock=lambda: 100.0)
    beat = engine.opening()
    finish_turn(engine, beat, f"Read the labels. [[ask]] {INTRO_QUESTION}")
    assert engine.pending_check == "s1q1" and engine.floor_open
    return engine


def on_graded(number: int = 2) -> LessonEngine:
    """Target ``number``'s target check on the floor, as the tutor asked it (the lesson moved
    there)."""
    engine = ready()
    beat = steer(engine, "Take me to that strategy.", f"s{number}")
    finish_turn(engine, beat, f"Sure. Read the labels. [[ask]] {LABELS}")
    assert engine.pending_check == f"s{number}k" and engine.floor_open
    assert engine.open_check.question == LABELS
    return engine


def proposed(intent: str, *, target: str = "", evidence: str = "") -> str:
    result = {
        "intent": intent, "verdict": "uncertain", "reason": "non_answer",
        "metCriteria": [], "missingCriteria": [], "misconception": "", "evidence": evidence,
    }
    if target:
        result["target"] = target
    return json.dumps(result)


def respond(engine: LessonEngine, said: str, assessment: str, *, history=None):
    """The learner's words, read as ``assessment`` says. A graded question's answer is read
    by the private assessor; an ungraded question's answer has no private assessment, so
    the one reply that answers it carries the same reading in its INTENT header."""
    beat = engine.on_learner(said)
    speech = (
        "<praise>Perfect.</praise><speech>Let's continue.</speech>"
        "<speech>The answer is egg, larva, pupa, adult, queen.</speech>"
    )
    if assessment_request(engine, beat) is not None:
        model = ScriptedModel(assessment, "INTENT: answer\nVERDICT: correct\n" + speech)
    else:
        reading = json.loads(assessment)
        intent, _space, embedded = str(reading.get("intent", "answer")).partition(" ")
        target = reading.get("target") or reading.get("navigationTarget") or embedded
        model = ScriptedModel(f"INTENT: {intent}{' ' + target if target else ''}\n" + speech)
    messages = [*(history or []), ("user", said), ("system", beat.card)]
    generated = asyncio.run(generate_turn(engine, beat, messages, model))
    finished = finish_turn(engine, generated.beat, generated.generation.text, decoded=True)
    return generated, finished, model


def steer(engine: LessonEngine, said: str, target: str):
    """The learner's words are read as a goto to ``target``; the turn agrees in a sentence
    and the destination is the next beat of that same turn (18 Oct 2026: the model's
    intent owns the move; code resolves the target it named)."""
    _generated, finished, _model = respond(engine, said, proposed("goto", target=target))
    assert not finished.result.praise_allowed and finished.next_beat is not None
    return finished.next_beat


def test_an_introduction_is_not_practice_but_a_target_asking_the_documents_questions_is() -> None:
    blueprint = plan()
    assert not is_practice(blueprint.targets[0])
    # No practice word in its title: two of the document's own questions are enough.
    assert is_practice(blueprint.targets[5])
    assert is_practice(blueprint.targets[6])


def test_a_request_for_the_practice_lands_on_its_exercise_with_its_media() -> None:
    engine = ready()
    # The model read the request as a goto to the practice; the agreement and the move
    # are one turn. This beat is the exercise's own, with its recording and diagram.
    beat = steer(engine, "I want to move forward directly to the practice questions.", "s7")
    assert engine.index == 6 and beat.target_id == "s7"
    assert "Label the five parts of the diagram." in beat.card and agreed_line() in beat.card
    assert {item.id for item in beat.media} == {"diagram", "recording"}
    assert EXPECTED not in beat.card and not beat.auto_reveal
    assert attempts(engine) == 0
    finished = finish_turn(engine, beat, "Sure. [[ask]] Label the five parts of the diagram.")
    assert not finished.result.praise_allowed and EXPECTED not in finished.speech
    assert engine.pending_check == "s7q1" and engine.pending_document
    context = engine.assessment_context(engine.on_learner("egg"))
    assert context["expected"] == EXPECTED
    assert context["criteria"] == ("Supplies the five diagram labels",)


@pytest.mark.parametrize("intent,target", [("goto", "s4"), ("goto s4", "")])
def test_contextual_named_destination_survives_the_reply_without_a_private_assessment(
    intent: str, target: str,
) -> None:
    engine = ready()
    generated, finished, model = respond(
        engine, "Yes, take me there.", proposed(intent, target=target),
        history=[("assistant", "Would you like to jump to part four, about distractors?")],
    )
    # An ungraded question's answer: one reply, whose header carried the destination.
    assert generated.beat.assessment is None and engine.pending_intent == "goto"
    assert engine.index == 3
    assert finished.next_beat is not None and finished.next_beat.target_id == "s4"
    assert not finished.result.praise_allowed and attempts(engine) == 0
    assert engine.states["s4"].status not in ("mastered", "assisted", "shown")
    assert len(model.messages) == 1
    offer = ("assistant", "Would you like to jump to part four, about distractors?")
    assert offer in model.messages[0]


def test_a_request_for_the_practice_can_leave_a_pending_graded_question() -> None:
    engine = on_graded(2)
    beat = steer(engine, "Move forward directly to the practice questions please.", "s7")
    assert engine.index == 6 and "Label the five parts of the diagram." in beat.card
    # The question left open is put aside, flagged to come back to; nothing is graded.
    assert engine.states["s2"].status == "skipped"
    assert "moved_on" in engine.states["s2"].flags and attempts(engine) == 0
    finished = finish_turn(engine, beat, "Sure. [[ask]] Label the five parts of the diagram.")
    assert not finished.result.praise_allowed and attempts(engine) == 0


@pytest.mark.parametrize("text", [
    "The next step is to read the labels before each practice question.",
    "A question type tells you what the test asks you to do.",
    "In this example, the float records temperature.",
])
def test_an_ordinary_answer_containing_control_words_is_not_navigation(text: str) -> None:
    engine = ready()
    raw = json.loads(proposed("answer", evidence=text))
    raw.update(verdict="correct", reason="demonstrated")
    generated, finished, _ = respond(engine, text, json.dumps(raw))
    assert generated.beat.assessment is None and engine.pending_intent == "answer"
    # An ungraded answer is acknowledged, and with no personal follow-up the same turn goes
    # on with the next move in the lesson's order: the next target, never a jump to the
    # practice.
    assert not finished.result.praise_allowed and not engine.aside
    assert engine.target is not None and engine.target.id == "s2"
    assert not is_practice(engine.target)
    assert attempts(engine) == 0


def test_invalid_assessor_destination_cannot_choose_an_unapproved_target() -> None:
    """A destination the plan does not have is dropped, and a goto that names nowhere
    moves nothing: never a jump to the target the model invented, nor a guess."""
    engine = on_graded(2)
    origin = position(engine)
    generated, finished, _ = respond(
        engine, "Yes, take me there.", proposed("goto", target="s99"),
    )
    assert generated.beat.assessment.navigation_target == ""
    assert generated.beat.decision.action == "clarify"
    assert position(engine) == origin and finished.next_beat is None
    assert attempts(engine) == 0 and not finished.result.praise_allowed


def test_an_interrupted_agreement_still_moves_and_spends_no_attempt() -> None:
    engine = ready()
    # Not code-read ("there" names nothing): the model reads goto s7 from the conversation.
    beat = engine.on_learner("Yes, take me there.")
    selected = accept_assessment(engine, beat, proposed("goto", target="s7"))
    # An ungraded question's answer is not privately assessed: the reply's header carries
    # the move.
    assert selected.assessment is None and not response_headers(selected)
    # The learner talks over the "sure": the move they asked for was made when it was
    # read, and their next words land on the new target.
    finished = finish_turn(engine, selected, "INTENT: goto s7\nSure, we", interrupted=True)
    assert engine.index == 6 and attempts(engine) == 0
    assert finished.next_beat is None and engine.move_held
    assert engine.on_learner("okay").target_id == "s7"
    assert not finished.result.praise_allowed
    assert all(r.attempts == 0 for r in engine.learning_evidence.questions.values())
