"""A fresh lesson always has a personal question grounded in its topic or task."""

from __future__ import annotations

import json

import pytest

from support import _target, blueprint, describe, essay, repeat, select
from support import task_plan as plan
from tutor_agent.lesson.blueprint import Task
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.opening import question_for
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turns import opener_line
from tutor_agent.limits import ENUMS


def test_an_authored_topical_icebreaker_is_kept_and_its_name_slot_is_resolved():
    lesson = blueprint().model_copy(update={
        "opening_question": "  Have you tried reading aloud before, {name}?  ",
    })
    assert opener_line(lesson, "Asha") == "Have you tried reading aloud before, Asha?"
    assert opener_line(lesson) == "Have you tried reading aloud before?"


@pytest.mark.parametrize("question", [
    "",
    "Have you tried reading aloud before? [[s1b1]]",
    "Have you tried reading aloud before? <tool_call>",
])
def test_empty_or_control_bearing_openers_get_a_safe_legacy_question(question):
    lesson = blueprint().model_copy(update={"opening_question": question})
    asked = opener_line(lesson)
    assert asked.endswith("?") and lesson.title in asked
    assert asked != question


@pytest.mark.parametrize("question", [
    "Reading aloud can feel different from a quiet read. Familiar territory, or a first try?",
    "Read aloud karna familiar hai, ya pehli baar?",
])
def test_authored_conversation_is_not_rejected_by_pronoun_or_keyword_style_rules(question):
    lesson = blueprint().model_copy(update={"opening_question": question})
    assert question_for(lesson) == question


def test_the_first_targets_questions_are_not_spent_as_an_icebreaker_and_asked_again():
    lesson = blueprint(targets=[
        _target("s1", "Not a race", target_check=True), _target("s2", "Thought groups"),
    ])
    asked = question_for(lesson)
    assert asked.endswith("?")
    # The document's own questions are the only questions a plan holds; its checks are
    # intents, written as questions only when they are asked.
    assert asked not in [question.prompt for question in lesson.targets[0].document_questions]
    assert asked not in [check.intent for check in lesson.targets[0].checks()]


@pytest.mark.parametrize("private_question", [
    "When you describe an image, have you seen glass bottle manufacturing before?",
    "When you describe an image, do you find PRIVATE MODEL easy to remember?",
    "When you describe an image, is PRIVATE ANSWER familiar?",
])
def test_an_authored_topical_question_cannot_disclose_private_task_details(private_question):
    task = describe()
    task["key"], task["modelResponse"] = "PRIVATE ANSWER", "PRIVATE MODEL"
    lesson = plan([task]).model_copy(update={"opening_question": private_question})
    assert question_for(lesson) != private_question
    assert "glass" not in question_for(lesson) and "PRIVATE" not in question_for(lesson)


@pytest.mark.parametrize(("task", "phrase"), [
    (describe(), "describe an image"),
    (repeat(), "repeat something"),
    (select(), "choose between answers"),
    (essay(), "short summary"),
])
def test_the_fallback_uses_the_approved_tasks_action_not_a_generic_knowledge_survey(task, phrase):
    lesson = plan([task])
    asked = question_for(lesson)
    assert phrase in asked and asked.endswith("?")
    assert "already know" not in asked
    hidden = lesson.targets[-1].tasks[0].stimulus.hidden_text
    assert not hidden or hidden not in asked


@pytest.mark.parametrize("kind", ENUMS["taskKind"])
def test_every_approved_task_kind_has_a_personal_fallback_without_reading_private_content(kind):
    task = Task(
        id="task", kind=kind, instruction="Complete the task.", responseMode="spoken_short",
        key="PRIVATE ANSWER", modelResponse="PRIVATE MODEL",
        stimulus={"kind": "recording", "hiddenText": "PRIVATE RECORDING"},
    )
    lesson = plan([task.model_dump(by_alias=True)])
    asked = question_for(lesson)
    assert "you" in asked and asked.endswith("?") and "PRIVATE" not in asked


def test_the_icebreaker_opens_an_ungraded_floor_without_teaching_or_advancing():
    engine = LessonEngine(plan([describe()]))
    asked = opener_line(engine.blueprint)
    engine.open_with(asked)
    assert engine.stage == "opening" and engine.floor_open
    assert engine.pending_question == asked and engine.pending_kind == "check_in"
    assert engine.index == 0 and not engine.pending_check
    said = "Finding the words is difficult for me."
    response = engine.on_learner(said)
    # Their answer is read privately for what it claims and shows (REDESIGN 3.5), never
    # judged: the reading asks for no verdict.
    assert response.kind == "place" and response.grades
    reading = assessment_request(engine, response)
    assert said in reading and "verdict" not in reading
    placed = accept_assessment(engine, response, json.dumps({"claims": [], "credits": []}))
    assert placed.kind == "place" and not placed.grades
    assert "personal icebreaker, not a test" in placed.card
    assert "their experience earns no correctness judgement" in placed.card
    assert said in placed.card
    assert not engine.learning_evidence.questions and engine.index == 0
    assert all(state.status == "unseen" for state in engine.states.values())
