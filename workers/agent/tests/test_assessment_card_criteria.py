"""An answer is judged on the criteria its card offered, never on another check's.

Live, 5 Nov 2026 (session c97eccc0, the Describe Image PDF, turn 18): the target check
t1k was open after a hint and a shown answer; the learner gave a route through the hotel
chart, and the private assessor returned ``correct`` with the fifteen criteria of t2 and
t3 it had been offered for credits (``openCriteria``) as ``metCriteria`` and none of
t1k's. The reading stood ("criteria not on the card" was only logged): the turn praised
an advance on those fifteen, and because the answer had needed help the policy asked t1k
afresh ("Now put all of it in your own words... in one go"). A reading names the card's
criteria or it is not this answer's: one not on the card is dropped, and a reply that
judged only other checks' criteria is uncertain, so the same check stays open.
"""

from __future__ import annotations

import json

from test_engine_v3 import assessed, data_of, placed, spoken, started
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.pedagogy import assess_result
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turns import finish_turn

#: The learner's answer at turn 18, word for word.
HOTEL_ROUTE = (
    "First that hotels are the most popular choice in all four regions, then compare the "
    "other types, and save the small differences between regions for the end."
)


def at_target_check(engine: LessonEngine) -> None:
    """Teach t1 and answer its chunks' checks right until its target check is open."""
    beat = placed(engine, {"claims": [], "credits": []}, "I have never tried this task.")
    for _ in range(40):
        header = "INTENT: answer\nTONE: warm" if beat.kind == "place" else "TONE: warm"
        turn = finish_turn(engine, beat, spoken("Here it is.", "What would you say?",
                                                header=header))
        if turn.next_beat is not None:
            beat = turn.next_beat
            continue
        if engine.pending_check == "t1k":
            return
        beat = engine.on_learner("I would say the main thing first.")
        beat = assessed(engine, beat, "correct",
                        list(engine.assessment_context(beat)["criteria"]), [])
    raise AssertionError("t1's target check was never asked")


def helped_on_target_check(engine: LessonEngine) -> Beat:
    """t1k answered off its point once and put again in fresh words (the one response that
    keeps a check open); the learner's next answer, read by nothing yet."""
    at_target_check(engine)
    beat = engine.on_learner("I like the colours on the chart.")
    beat = accept_assessment(engine, beat, json.dumps({
        "verdict": "incorrect", "reason": "off_topic", "metCriteria": [],
        "missingCriteria": ["t1k.1", "t1k.2", "t1k.3"], "misconception": "",
        "intent": "answer", "evidence": "", "navigationTarget": "", "learnerQuestion": "",
        "formSlip": "", "credits": [],
    }))
    assert beat.decision is not None and beat.decision.action == "rephrase"
    finish_turn(engine, beat, spoken("Let me put it another way.", "What would you do?"))
    assert engine.pending_check == "t1k" and engine.floor_open
    return engine.on_learner(HOTEL_ROUTE)


def test_a_reading_that_judged_only_other_checks_criteria_is_not_this_answers_verdict() -> None:
    engine = started()
    beat = helped_on_target_check(engine)
    others = [entry["id"] for entry in data_of(assessment_request(engine, beat))["openCriteria"]]
    assert others and not any(name.startswith("t1k.") for name in others)
    # The assessor's reply at turn 18: correct, every criterion it was offered for credits
    # listed as met, none of the card's.
    beat = assessed(engine, beat, "correct", others, [])
    assessment, decision = beat.assessment, beat.decision
    assert assessment is not None and decision is not None
    assert assessment.verdict == "uncertain" and assessment.met_criteria == ()
    assert decision.action == "clarify" and not decision.praise_allowed
    assert not decision.counts_attempt
    # Nothing advances and nothing is asked afresh: the same check stays open.
    assert beat.then is None and engine.pending_check == "t1k"
    assert "MET:" not in beat.card and not any(name in beat.card for name in others)


def test_a_criterion_not_on_the_card_is_dropped_from_a_reading_that_names_the_cards() -> None:
    engine = started()
    beat = helped_on_target_check(engine)
    others = [entry["id"] for entry in data_of(assessment_request(engine, beat))["openCriteria"]]
    beat = assessed(engine, beat, "correct", ["t1k.1", "t1k.2", "t1k.3", *others], [])
    assert beat.assessment is not None
    assert beat.assessment.verdict == "correct"
    assert beat.assessment.met_criteria == ("t1k.1", "t1k.2", "t1k.3")
    assert "MET:" in beat.card and not any(name in beat.card for name in others)


def test_the_assessor_is_told_open_criteria_are_credits_only() -> None:
    engine = started()
    beat = helped_on_target_check(engine)
    card = assessment_request(engine, beat)
    assert data_of(card)["openCriteria"]
    assert "never an id from openCriteria, which is credited in credits only" in card


def test_what_strays_is_named_and_a_reading_of_another_check_is_uncertain() -> None:
    criteria, opened = ("t1k.1", "t1k.2"), ("t3k.1", "t3k.2")
    noted: list[str] = []
    stray = assess_result(
        '{"verdict": "correct", "metCriteria": ["t3k.1", "t3k.2"], "missingCriteria": [],'
        ' "intent": "answer"}',
        criteria=criteria, open_criteria=opened, deviations=noted,
    )
    assert stray.verdict == "uncertain" and stray.met_criteria == ()
    assert "criteria not on the card: t3k.1; t3k.2" in noted
    noted.clear()
    mixed = assess_result(
        '{"verdict": "partial", "metCriteria": ["t1k.1", "t3k.1"],'
        ' "missingCriteria": ["t1k.2", "invented"], "intent": "answer"}',
        criteria=criteria, open_criteria=opened, deviations=noted,
    )
    assert mixed.verdict == "partial"
    assert mixed.met_criteria == ("t1k.1",) and mixed.missing_criteria == ("t1k.2",)
    assert "criteria not on the card: invented; t3k.1" in noted
    # A reading that names no criterion at all is still the assessor's own.
    bare = assess_result('{"verdict": "correct", "intent": "answer"}', criteria=criteria,
                         open_criteria=opened)
    assert bare.verdict == "correct"
