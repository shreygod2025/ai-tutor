"""Private navigation survives expression identically in live and offline completion."""

from __future__ import annotations

import asyncio
import json

import pytest

from support import _live, blueprint, to_check
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.pedagogy import assess_result
from tutor_agent.lesson.prompts import INTENTS, intent_definitions, intent_rules
from tutor_agent.lesson.response import accept_assessment, assessment_request, response_headers
from tutor_agent.lesson.turns import finish_turn
from tutor_agent.limits import LESSON


def proposal(**overrides: object) -> str:
    return json.dumps({
        "verdict": "uncertain", "reason": "non_answer", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "evidence": "",
        "intent": "goto", "navigationTarget": "s4", **overrides,
    })


def waiting():
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)
    engine._last_said = ["Would you like to go to part four, Your turn, now?"]
    proposed = engine.on_learner("Yes, take me there.")
    return engine, proposed


@pytest.mark.parametrize("fields", [
    {"intent": "goto", "navigationTarget": "s4"},
    {"intent": "goto", "target": "s4"},
    {"intent": "goto s4"},
])
def test_private_target_uses_only_approved_ids_and_supports_legacy_shape(fields):
    raw = json.loads(proposal())
    raw.pop("navigationTarget")
    raw.update(fields)
    accepted = assess_result(raw, allowed_intents=INTENTS, allowed_targets=("s1", "s4"))
    assert accepted.intent == "goto" and accepted.navigation_target == "s4"
    assert accepted.verdict == "uncertain" and not accepted.met_criteria


def test_an_uncertain_grade_cannot_change_a_valid_named_destination_into_generic_next():
    accepted = assess_result(
        proposal(verdict="correct", reason="demonstrated"),
        allowed_intents=INTENTS, allowed_targets=("s1", "s4"), answer="Yes, take me there.",
    )
    assert accepted.verdict == "uncertain"
    assert accepted.intent == "goto" and accepted.navigation_target == "s4"


@pytest.mark.parametrize("fields", [
    {"navigationTarget": "unapproved"},
    {"navigationTarget": None},
    {"navigationTarget": {"id": "s4"}},
])
def test_a_destination_the_plan_does_not_have_is_dropped_and_the_intent_kept(fields):
    """The model's intent stands (18 Oct 2026); only the destination must be a part of the
    plan. One that is not is dropped and named for the brain log, and nothing is guessed in
    its place: a goto then moves nothing, a next goes on."""
    deviations: list[str] = []
    accepted = assess_result(
        proposal(**fields), allowed_intents=INTENTS, allowed_targets=("s1", "s4"),
        deviations=deviations,
    )
    assert accepted.verdict == "uncertain"
    assert accepted.intent == "goto" and accepted.navigation_target == ""
    assert deviations == [] or "destination" in deviations[0]


def test_the_navigation_target_field_wins_over_a_target_embedded_in_the_intent():
    accepted = assess_result(
        proposal(intent="goto unapproved", navigationTarget="s4"),
        allowed_intents=INTENTS, allowed_targets=("s1", "s4"),
    )
    assert accepted.intent == "goto" and accepted.navigation_target == "s4"
    accepted = assess_result(
        proposal(target="s2"), allowed_intents=INTENTS, allowed_targets=("s1", "s4"),
    )
    assert accepted.navigation_target == "s4"


def test_a_destination_with_an_answer_intent_is_dropped_and_the_answer_graded():
    deviations: list[str] = []
    accepted = assess_result(
        proposal(intent="answer"), allowed_intents=INTENTS, allowed_targets=("s1", "s4"),
        deviations=deviations,
    )
    assert accepted.intent == "answer" and accepted.navigation_target == ""
    assert accepted.verdict == "uncertain"
    assert deviations == ["destination with intent answer"]


def test_private_card_has_semantic_intents_and_a_bounded_plan_map_without_keys_or_assets():
    engine, beat = waiting()
    card = assessment_request(engine, beat)
    assert card is not None and intent_definitions() in card
    assert "INTENT: goto s4" not in card
    assert "INTENT: goto s4" in intent_rules(graded=True)
    data = json.loads(card.split("DATA: ", 1)[1])
    assert data["currentSection"] == "s1"
    assert "part four" in data["previousTutorSpeech"]
    assert len(data["sections"]) <= int(LESSON["compile"]["maxTargets"])
    assert data["sections"][-1]["id"] == "s4"
    assert data["sections"][-1]["hasPracticeTasks"]
    assert all(set(section) == {
        "id", "title", "hasPracticeTasks", "hasApprovedExample",
    } for section in data["sections"])
    assert "yes, take me there" in card


def test_offline_accepted_target_survives_agreement_and_renderer_cannot_redirect_it():
    engine, beat = waiting()
    selected = accept_assessment(engine, beat, proposal())
    assert response_headers(selected).startswith("INTENT: goto s4\n")
    finished = finish_turn(
        engine, selected,
        "INTENT: goto s2\nVERDICT: correct\nTONE: cheerful\n"
        "Sure, let's go there. Here is extra teaching that should never play.",
    )
    assert "INTENT: goto s4" in finished.raw
    assert "extra teaching" not in finished.speech
    assert engine.index == 3 and finished.next_beat is not None
    assert engine.states["s1"].status == "skipped"
    assert not any(
        item.result == "independent" for item in engine.learning_evidence.questions.values()
    )


def test_live_accepted_target_survives_agreement_and_renderer_cannot_redirect_it():
    async def run():
        engine, beat = waiting()
        live, _state, _waits = _live()
        live.engine, live.blueprint = engine, engine.blueprint
        live.current = accept_assessment(engine, beat, proposal())

        async def chunks():
            yield "INTENT: goto s2\nVERDICT: correct\nTONE: cheerful\n"
            yield "Sure, let's go there. Here is extra teaching that should never play."

        spoken = "".join([piece async for piece in live.stream(chunks())])
        assert live._intent == "goto" and live._intent_target == "s4"
        assert "extra teaching" not in spoken
        await live.tutor_final(spoken, interrupted=False)
        assert engine.index == 3 and live.current.target_id == "s4"
        assert engine.states["s1"].status == "skipped"

    asyncio.run(run())


def test_a_dropped_destination_cannot_be_put_back_by_the_renderer():
    """A destination the plan does not have is dropped by the private assessment, and a
    goto that names nowhere moves nothing: nothing is guessed in its place, and the
    renderer's own "goto s4" header cannot redirect it to part four."""
    engine, beat = waiting()
    selected = accept_assessment(engine, beat, proposal(navigationTarget="s99"))
    assert response_headers(selected).startswith("INTENT: goto\n")
    assert "Say one brief friendly agreement and stop" not in selected.card
    finished = finish_turn(
        engine, selected,
        "INTENT: goto s4\nVERDICT: correct\nTONE: calm\nWhich part would you like?",
    )
    assert engine.index == 0 and finished.next_beat is None and engine.floor_open
    assert not finished.result.praise_allowed


def test_a_task_is_a_destination_the_assessor_may_name():
    """The private card lists each of the document's tasks by its id, the assessor's
    target may be one, and a goto to it presents that task."""
    from support import task_plan

    engine = LessonEngine(task_plan())
    to_check(engine)
    beat = engine.on_learner("Can you show me the worked example?")
    card = assessment_request(engine, beat)
    data = json.loads(card.split("DATA: ", 1)[1])
    practice = data["sections"][1]
    assert [task["id"] for task in practice["tasks"]] == [
        "s2:t-worked", "s2:t-describe", "s2:t-select",
    ]
    assert practice["tasks"][0]["role"] == "worked example"
    assert "tasks" not in data["sections"][0]
    selected = accept_assessment(engine, beat, proposal(navigationTarget="s2:t-worked"))
    assert selected.assessment.navigation_target == "s2:t-worked"
    assert "Say one brief friendly agreement and stop" in selected.card
    finished = finish_turn(engine, selected, "TONE: warm\nSure, the worked example.")
    # The worked example is demonstrated, never tried: shown in the beat that agrees.
    assert finished.next_beat is not None and finished.next_beat.kind == "task_model"
    assert finished.next_beat.task.id == "t-worked" and engine.index == 1


@pytest.mark.parametrize("intent", ("goto", "next"))
def test_legacy_offline_named_navigation_preserves_its_target_after_agreement(intent):
    engine, beat = waiting()
    finished = finish_turn(engine, beat, f"INTENT: {intent} s4\nVERDICT: question\nSure.")
    assert f"INTENT: {intent} s4" in finished.raw
    assert engine.index == 3 and finished.next_beat is not None
