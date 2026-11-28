"""A lesson's cases and examples are the document's own, or the learner's own words.

TCY's reviewer, on the live tutor (6 Nov 2026): "Some of the questions asked are not even
relevant or ask students to imagine a scenario... Even the example responses or the example
questions used in the lesson are not relevant." Every check of every plan the live sessions
taught was worked on a case the compiler made ("An imaginary candidate hears a sentence
once...", "Imagine a pie chart titled 'How a household spends its monthly budget'", "A
friend who has never seen the speaking paper asks you..."), and the cards offered them as
"made for practice". TCY approves the document's own material only.

So no compile writes a case or an example of its own (``exampleKind`` has no such kind; a
reply that makes one is sent back, then dropped), a check that must work on something works
on the document's case or the learner's own words, a stored plan that still holds a made
instance is read with it absent, and no card or system message invites a scenario of the
tutor's own. These tests read the plan fixtures and every card of a whole lesson walked on
each, never the tutor's speech.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

import documents
from test_blueprint_v3 import fixture
from tutor_agent.lesson.blueprint import EXAMPLE_KINDS, RETIRED_KINDS, BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.prompts import TUTOR_SYSTEM, example_line
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn

PLANS = Path(__file__).resolve().parent / "fixtures" / "plans"
FIXTURES = sorted(path.name for path in PLANS.glob("*.v3.json"))
#: What a card would hold if it invited a scenario of the tutor's own (imagining one, a
#: friend's question) or offered a made case: read over the cards code builds, never over
#: anything the tutor or the learner says. A welcome that asks about the learner's own life
#: ("to someone at work, in class, or even to a friend") is their experience, not a scenario.
INVITES = re.compile(
    r"imagin|your friend|a friend (?:who|asks)|friend's question|study partner"
    r"|made for (?:practice|this lesson|the lesson)|one I've made",
    re.IGNORECASE,
)


def _kinds(data: Any) -> list[str]:
    """The kind of every example and practice case in stored plan JSON."""
    found: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            if key == "examples" and isinstance(value, list):
                found += [str(e.get("kind")) for e in value if isinstance(e, dict)]
            elif key == "case" and isinstance(value, dict):
                found.append(str(value.get("kind")))
            found += _kinds(value)
    elif isinstance(data, list):
        for value in data:
            found += _kinds(value)
    return found


def _plan(name: str) -> tuple[BlueprintV3, Any]:
    """A fixture's plan and the document its engine reads: a hand-written plan's own cut, a
    session's plan the whole Describe Image document, as its session did."""
    if name.count("-") > 1 and name.startswith("describe-image-"):
        stored = json.loads((PLANS / name).read_text(encoding="utf-8"))
        return (BlueprintV3.model_validate(stored),
                documents.source("PTE_Describe_Image_Lesson_2026", "blocks"))
    return fixture(name.removesuffix(".v3.json"))


def _walk(plan: BlueprintV3, source: Any) -> list[Beat]:
    """Every beat of the lesson, opened as a newcomer, each turn heard as written and each
    check answered partly right once and then right, a task skipped."""
    engine = LessonEngine(plan, learner_name="Asha", source=source)
    engine.open_with(plan.opening_question, greeting="Hello Asha.")
    beat = engine.on_learner("I have never tried this task.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    beats: list[Beat] = []
    asked: dict[str, int] = {}
    for _ in range(300):
        while beat.task is not None:
            beats.append(beat)
            beat = engine._emit(engine._task_skip())
        beats.append(beat)
        header = "INTENT: answer\nTONE: warm" if beat.kind in ("place", "ack") else "TONE: warm"
        turn = finish_turn(engine, beat, f"{header}\nHere it is. What would you say?")
        if beat.kind == "recap" or engine.stage == "done":
            break
        if turn.next_beat is not None:
            beat = turn.next_beat
            continue
        check = engine.pending_check
        asked[check] = asked.get(check, 0) + 1
        verdict = "partial" if asked[check] == 1 else "correct"
        beat = engine.on_learner("I would start with what stands out and compare it.")
        if beat.grades:
            criteria = list(engine.assessment_context(beat)["criteria"])
            met = criteria if verdict == "correct" else criteria[:1]
            beat = accept_assessment(engine, beat, json.dumps({
                "verdict": verdict, "reason": "demonstrated" if met == criteria else "missing",
                "metCriteria": met, "missingCriteria": [c for c in criteria if c not in met],
                "misconception": "", "intent": "answer", "evidence": "",
                "navigationTarget": "", "learnerQuestion": "", "formSlip": "", "credits": [],
            }))
    return beats


@pytest.mark.parametrize("name", FIXTURES)
def test_no_plan_fixture_holds_a_case_or_an_example_made_for_the_lesson(name: str) -> None:
    stored = json.loads((PLANS / name).read_text(encoding="utf-8"))
    kinds = _kinds(stored)
    assert kinds and not set(kinds) & set(RETIRED_KINDS), name
    plan, _source = _plan(name)
    assert {i.kind for t in plan.targets for i in t.instances()} <= set(EXAMPLE_KINDS)


@pytest.mark.parametrize("name", FIXTURES)
def test_no_card_of_a_whole_lesson_invites_a_scenario_or_offers_a_made_case(name: str) -> None:
    plan, source = _plan(name)
    beats = _walk(plan, source)
    assert len(beats) > 3, name
    for beat in beats:
        found = INVITES.search(beat.card)
        assert found is None, (name, beat.kind, beat.card[max(0, found.start() - 160):
                                                         found.end() + 160])


def test_the_tutor_is_told_to_use_the_documents_cases_and_the_learners_words_only() -> None:
    """The system message holds the plain rule, and no line of it, its examples included,
    invites a scenario or an imagined person. TCY #6 (12 Nov 2026, owner): the document's
    examples come first, and the tutor may write a short example of its own, in full, on the
    board to show an idea: never a scenario, never a fact about the material, never a case
    to practise on."""
    system = " ".join(TUTOR_SYSTEM.split())
    assert ("- Examples: the material's own come first, on the card or in its MATERIAL, and "
            "the learner's own words and experience are always theirs to use.") in system
    assert ("you may write a short example of your own, IN FULL, on the board: a sentence, "
            "or a right and a wrong version of one.") in system
    assert ("Never a scenario, an imagined person, learner or friend, or a chart, text or "
            "situation to picture; never a fact about today's material that it does not "
            "hold; and never a case to practise on: yours shows the idea, and no question is "
            "ever asked on it.") in system
    assert ('Never ask them to imagine, picture or recall one ("Picture a chart you know '
            'well" is a scenario).') in system
    for invitation in ("one to imagine", "Your friend", "tell a friend",
                       "An example of your own", "example of your own is welcome",
                       "made for practice", "made for this lesson"):
        assert invitation not in TUTOR_SYSTEM, invitation
    # Asked for an example, the tutor gives the part's own or one from the MATERIAL; where
    # the MATERIAL holds none, a short one of its own in full, or the learner's own words.
    line = " ".join(example_line().split())
    assert "else one from the MATERIAL that shows this idea" in line
    assert ("where the MATERIAL holds none, a short one of your own written in full (a "
            "sentence, or a right and a wrong version of one), or the idea shown on something "
            "they have said") in line
    assert "never a scenario or a situation to picture" in line
