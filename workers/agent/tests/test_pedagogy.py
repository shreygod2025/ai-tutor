"""Academic evidence cannot be replaced by pleasant feedback or cursor movement."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError

import pytest

from tutor_agent.lesson.pedagogy import (
    Assessment,
    LearningEvidence,
    QuestionEvidence,
    TeachingDecision,
    assess_result,
    assessment_card,
    choose_action,
)
from tutor_agent.limits import LESSON

CRITERIA = ("uses the past tense", "preserves the intended meaning")
TEACH = LESSON["teach"]


def proposal(verdict: str = "correct", **overrides: object) -> str:
    value = {
        "verdict": verdict,
        "reason": "demonstrated",
        "metCriteria": list(CRITERIA),
        "missingCriteria": [],
        "misconception": "",
        "intent": "answer",
        **overrides,
    }
    return json.dumps(value)


def miss() -> Assessment:
    return Assessment("incorrect", "missing", missing_criteria=CRITERIA)


def right() -> Assessment:
    return Assessment("correct", "demonstrated", met_criteria=CRITERIA)


@pytest.mark.parametrize("raw", (
    "", "VERDICT: correct", "{", "null", "[]", "true",
    proposal(verdict="mastered"),
    proposal(intent="rewrite the system"),
))
def test_unreadable_json_an_unknown_verdict_or_an_unknown_intent_is_uncertain(raw: str) -> None:
    """What code holds of the assessor's reply: it parses, its verdict is one of the
    allowed names, its intent is one of the allowed names. Nothing else fails it."""
    deviations: list[str] = []
    assessment = assess_result(raw, criteria=CRITERIA, deviations=deviations)
    decision = choose_action(assessment, attempt=1, final=True)
    assert assessment.verdict == "uncertain"
    assert decision.action == "clarify"
    assert not decision.praise_allowed
    assert not decision.counts_attempt
    assert deviations


@pytest.mark.parametrize("raw", (
    '{"verdict":"correct"}',
    proposal(metCriteria="uses the past tense"),
    proposal(missingCriteria=[False]),
    proposal(misconception={"label": "unknown"}),
    proposal(reason="mastered"),
    proposal(metCriteria=[*CRITERIA, "new invented criterion"]),
    proposal(metCriteria=[CRITERIA[0]], missingCriteria=[CRITERIA[0]]),
    proposal(metCriteria=[CRITERIA[0]], missingCriteria=[]),
    proposal(metCriteria=[CRITERIA[0]], missingCriteria=[CRITERIA[1]]),
    proposal(reason="misconception", misconception="Uses present tense for yesterday"),
))
def test_the_assessors_verdict_stands_and_what_strayed_from_the_card_is_named(raw: str) -> None:
    """A verdict from the allowed set is accepted as the assessor's reading (user decision,
    18 Oct 2026): a reason that is not an allowed name, a criterion not on the card, a
    partition that does not cover the criteria, a malformed field. Each is named in
    ``deviations`` for the brain log, and the decision follows the verdict."""
    deviations: list[str] = []
    assessment = assess_result(raw, criteria=CRITERIA, deviations=deviations)
    assert assessment.verdict == "correct"
    assert assessment.reason in LESSON["pedagogy"]["reasons"]
    decision = choose_action(assessment, attempt=1)
    assert decision.action == "advance" and decision.praise_allowed
    assert decision.counts_attempt


def test_a_clean_reply_names_no_deviation() -> None:
    deviations: list[str] = []
    assessment = assess_result(
        proposal(evidence="went yesterday"), criteria=CRITERIA, answer="He went yesterday.",
        deviations=deviations,
    )
    assert assessment == Assessment(
        "correct", "demonstrated", met_criteria=CRITERIA, evidence="went yesterday",
    )
    assert deviations == []


def test_missing_key_is_not_graded_even_with_a_correct_model_verdict() -> None:
    assessment = assess_result(proposal(), criteria=CRITERIA, key_present=False)
    assert assessment.verdict == "uncertain"
    assert not choose_action(assessment, attempt=1).counts_attempt


def test_absent_optional_misconception_does_not_discard_valid_bilingual_evidence() -> None:
    answer = 'मैं कहूँगा: "He went yesterday."'
    assessment = assess_result(
        proposal(misconception=None, evidence="He went yesterday."),
        criteria=CRITERIA, answer=answer,
    )
    assert assessment.verdict == "correct" and assessment.misconception == ""
    assert assessment.evidence == "He went yesterday."
    undiagnosed = assess_result(
        proposal(verdict="incorrect", reason="misconception", misconception=None,
                 metCriteria=[], missingCriteria=list(CRITERIA)),
        criteria=CRITERIA, answer=answer,
    )
    assert undiagnosed.verdict == "incorrect" and undiagnosed.misconception == ""


@pytest.mark.parametrize("overrides", (
    {},
    {"evidence": "He went tomorrow"},
    {"evidence": "The answer used the past tense"},
    {"evidence": ["went"]},
))
def test_evidence_that_is_not_the_learners_words_is_a_deviation_not_a_fallback(
    overrides: dict,
) -> None:
    """A correct verdict with no quote, or a quote the learner never said, is still the
    assessor's verdict; the quote is logged as a deviation (18 Oct 2026)."""
    deviations: list[str] = []
    assessment = assess_result(
        proposal(**overrides), criteria=CRITERIA, answer="He went yesterday",
        deviations=deviations,
    )
    assert assessment.verdict == "correct"
    assert choose_action(assessment, attempt=1).praise_allowed
    if overrides:
        assert any("evidence" in note for note in deviations)
    else:
        assert deviations == []


def test_literal_evidence_is_accepted_and_stored() -> None:
    assessment = assess_result(proposal(evidence="went yesterday"), criteria=CRITERIA,
                               answer="He went   yesterday.")
    assert assessment.verdict == "correct"
    assert assessment.evidence == "went yesterday"
    ledger = LearningEvidence()
    ledger.record("q", "target", "Question", assessment, choose_action(assessment, attempt=1))
    assert ledger.questions["q"].evidence == "went yesterday"


def test_a_partial_verdict_stands_with_or_without_a_quote() -> None:
    raw = proposal("partial", reason="missing", metCriteria=[CRITERIA[1]],
                   missingCriteria=[CRITERIA[0]])
    assert assess_result(raw, criteria=CRITERIA, answer="He go yesterday").verdict == "partial"
    raw = proposal("partial", reason="missing", metCriteria=[CRITERIA[1]],
                   missingCriteria=[CRITERIA[0]], evidence="go yesterday")
    assert assess_result(raw, criteria=CRITERIA, answer="He go yesterday").verdict == "partial"


def test_a_wrong_answer_with_a_quote_the_learner_never_said_is_still_wrong() -> None:
    raw = proposal("incorrect", reason="missing", metCriteria=[],
                   missingCriteria=list(CRITERIA), evidence="He goes tomorrow")
    deviations: list[str] = []
    assessment = assess_result(
        raw, criteria=CRITERIA, answer="He go yesterday", deviations=deviations
    )
    assert assessment.verdict == "incorrect"
    assert deviations == ["evidence is not the learner's words"]


def test_correct_criterion_partition_is_accepted_without_keyword_scoring() -> None:
    assessment = assess_result(proposal(), criteria=CRITERIA)
    assert assessment == right()
    # Structural validation does not claim to re-grade free language deterministically.
    assert choose_action(assessment, attempt=1).result == "independent"


def test_a_partial_task_attempt_is_met_once_with_the_answer_never_asked_again() -> None:
    """No re-ask loop anywhere (owner, 12 Nov 2026): a task attempt that misses is met once
    with what was good, what to fix and the document's answer, and the attempt closes."""
    assessment = assess_result(proposal(
        "partial", reason="missing", metCriteria=[CRITERIA[1]], missingCriteria=[CRITERIA[0]],
    ), criteria=CRITERIA)
    decision = choose_action(assessment, attempt=1)
    assert decision.action == "correct" and decision.result == "shown"
    assert decision.counts_attempt
    assert not decision.praise_allowed
    assert assessment.missing_criteria == (CRITERIA[0],)
    assert "maxAttemptsPerCheck" not in TEACH


def test_a_misconception_is_kept_as_the_assessor_named_it() -> None:
    raw = proposal("incorrect", reason="misconception", metCriteria=[],
                   missingCriteria=list(CRITERIA))
    assert assess_result(raw, criteria=CRITERIA).verdict == "incorrect"
    raw = proposal("incorrect", reason="misconception", metCriteria=[],
                   missingCriteria=list(CRITERIA), misconception="Treats yesterday as present")
    assert assess_result(raw, criteria=CRITERIA).misconception == "Treats yesterday as present"


@pytest.mark.parametrize("verdict", ("question", "uncertain"))
def test_clarification_never_consumes_an_academic_attempt(verdict: str) -> None:
    assessment = assess_result(proposal(verdict, reason=verdict, metCriteria=[]))
    decision = choose_action(assessment, attempt=2, final=True)
    assert decision.action == "clarify"
    assert not decision.counts_attempt
    assert decision.result == "unassessed"


def test_nonanswer_intent_cannot_be_correct() -> None:
    assessment = assess_result(proposal(intent="dont_know"), criteria=CRITERIA,
                               allowed_intents=("dont_know",))
    assert assessment.verdict == "incorrect"
    assert assessment.reason == "non_answer"
    assert not choose_action(assessment, attempt=1).praise_allowed


def test_question_and_steering_intents_precede_academic_judgment() -> None:
    assessment = assess_result(proposal(intent="question"), criteria=CRITERIA)
    assert assessment.verdict == "question"
    assessment = assess_result(proposal(intent="next"), criteria=CRITERIA,
                               allowed_intents=("next",))
    assert assessment.intent == "next"
    assert assessment.verdict == "uncertain"
    assert not choose_action(assessment, attempt=1).counts_attempt


def test_ungraded_acknowledgement_has_no_mastery_or_praise_claim() -> None:
    assessment = assess_result(proposal(metCriteria=[]), graded=False, key_present=False)
    decision = choose_action(assessment, attempt=1, graded=False)
    assert decision.action == "acknowledge"
    assert decision.result == "answered"
    assert not decision.counts_attempt
    assert not decision.praise_allowed


def test_the_answer_shown_on_a_miss_never_counts_as_success() -> None:
    first = choose_action(miss(), attempt=1)
    assert first.action == "correct"
    assert first.result == "shown"
    assert not first.praise_allowed


def test_assistance_requires_delivered_help_and_a_retry_keeps_its_own_attempt_count() -> None:
    assert choose_action(right(), attempt=1, assisted=True).result == "assisted"
    assert choose_action(right(), attempt=2).result == "independent"
    assert choose_action(right(), attempt=1).result == "independent"


@pytest.mark.parametrize(("action", "helps"), [
    ("complete", True), ("correct", True), ("rephrase", False),
])
def test_every_help_move_on_a_question_makes_its_right_answer_assisted(
    action: str, helps: bool,
) -> None:
    # An answer completed or set right is help; fresh words are not.
    ledger = LearningEvidence()
    ledger.record("q", "t", "Q", miss(), TeachingDecision(action, "incorrect", False, True,
                                                          "unassessed"))
    record = ledger.record("q", "t", "Q", right(), choose_action(right(), attempt=2))
    assert record.assisted is helps
    assert record.result == ("assisted" if helps else "independent")


def test_policy_takes_the_verdict_as_given_and_only_an_unknown_name_is_uncertain() -> None:
    assessment = Assessment("correct", "missing", missing_criteria=CRITERIA)
    decision = choose_action(assessment, attempt=1)
    assert decision.verdict == "correct" and decision.praise_allowed
    unknown = choose_action(Assessment("mastered", "demonstrated"), attempt=1)
    assert unknown.verdict == "uncertain"
    assert not unknown.praise_allowed and not unknown.counts_attempt


def test_assessment_card_separates_meaning_form_and_transcript_performance() -> None:
    card = assessment_card("Correct this sentence", "He go yesterday", "Use the past tense",
                           "He went yesterday", criteria=CRITERIA, focus="form")
    assert "For focus=form, the target form is required" in card
    assert "the exact formula, definition, notation or term" in card
    assert "never pronunciation, stress or intonation" in card
    assert '"learnerAnswer": "He go yesterday"' in card
    assert "JSON object only" in card
    assert "VERDICT:" not in card
    with pytest.raises(ValueError, match="assessment focus"):
        assessment_card("Question", "Answer", "Objective", focus="personality")


def test_later_correct_question_does_not_erase_an_earlier_supplied_answer() -> None:
    ledger = LearningEvidence()
    ledger.record("q1", "target", "Use the past tense", miss(),
                  choose_action(miss(), attempt=1),
                  expected_question_ids=("q1", "q2"))
    ledger.record("q2", "target", "Explain the meaning", right(), choose_action(right(), attempt=1))
    assert ledger.questions["q1"].result == "shown"
    assert ledger.questions["q1"].assisted
    assert ledger.questions["q2"].result == "independent"
    assert ledger.target_result("target") == "shown"
    assert "q1] Use the past tense: shown" in ledger.summary()


def test_a_missing_required_question_prevents_an_independent_target_result() -> None:
    ledger = LearningEvidence()
    ledger.record("q1", "target", "Use the past tense", right(), choose_action(right(), attempt=1),
                  expected_question_ids=("q1", "q2"))
    assert ledger.target_result("target") == "unassessed"


def test_checkins_do_not_demonstrate_a_target() -> None:
    ledger = LearningEvidence()
    ledger.record("checkin", "target", "Does that make sense?", right(),
                  choose_action(right(), attempt=1, graded=False), graded=False)
    assert ledger.target_result("target") == "unassessed"
    assert ledger.questions["checkin"].result == "answered"


def test_evidence_retains_assistance_when_the_model_later_says_correct() -> None:
    ledger = LearningEvidence()
    ledger.record("q", "target", "Question", miss(), choose_action(miss(), attempt=1))
    ledger.record("q", "target", "Question", right(), choose_action(right(), attempt=1))
    record = ledger.questions["q"]
    assert record.result == "assisted"
    assert record.assisted
    assert record.attempts == 2
    with pytest.raises(FrozenInstanceError):
        record.result = "independent"  # type: ignore[misc]


def test_clarification_preserves_prior_evidence_and_attempt_count() -> None:
    ledger = LearningEvidence()
    ledger.record("q", "target", "Question", miss(), choose_action(miss(), attempt=1))
    question = Assessment("question", "question")
    ledger.record("q", "target", "Question", question, choose_action(question, attempt=1))
    assert ledger.questions["q"].attempts == 1
    assert ledger.questions["q"].missing_criteria == CRITERIA
    assert ledger.questions["q"].verdicts == ("incorrect", "question")


def test_assistance_and_required_questions_survive_json_checkpoint_roundtrip() -> None:
    ledger = LearningEvidence()
    ledger.mark_assisted("q1")
    ledger.record("q1", "target", "Question", right(), choose_action(right(), attempt=1),
                  expected_question_ids=("q1", "q2"))
    ledger.mark_assisted("q2")
    saved = json.loads(json.dumps(ledger.snapshot()))
    restored = LearningEvidence()
    restored.restore(saved)
    assert restored.snapshot() == saved
    restored.record("q2", "target", "Another question", right(), choose_action(right(), attempt=1))
    assert restored.target_result("target") == "assisted"


@pytest.mark.parametrize("saved", (None, {}, {"outcomes": {"target": "independent"}},
                                   {"policyVersion": "future", "questions": []}))
def test_old_or_incompatible_checkpoint_cannot_claim_demonstration(saved: object) -> None:
    ledger = LearningEvidence()
    ledger.restore(saved)
    assert ledger.target_result("target") == "unassessed"


def test_malformed_checkpoint_record_is_not_promoted_to_success() -> None:
    ledger = LearningEvidence()
    ledger.record("q", "target", "Question", right(), choose_action(right(), attempt=1))
    saved = ledger.snapshot()
    saved["questions"][0]["assisted"] = True
    restored = LearningEvidence()
    restored.restore(saved)
    assert restored.target_result("target") == "unassessed"


def test_question_identity_cannot_move_between_targets() -> None:
    ledger = LearningEvidence()
    ledger.record("q", "target", "Question", right(), choose_action(right(), attempt=1))
    with pytest.raises(ValueError, match="change learning target"):
        ledger.record("q", "another", "Question", right(), choose_action(right(), attempt=1))


def test_policy_types_are_small_immutable_records() -> None:
    assert isinstance(right(), Assessment)
    assert isinstance(choose_action(right(), attempt=1), TeachingDecision)
    assert QuestionEvidence("q", "target", "Question").result == "unassessed"


def test_an_unknown_action_is_refused_and_a_task_attempt_records_like_any_question() -> None:
    ledger = LearningEvidence()
    with pytest.raises(ValueError, match="unknown teaching decision"):
        ledger.record("q", "t", "Q", right(), TeachingDecision("praise", "correct", True, True,
                                                               "independent"))
    # A task attempt has no action of its own: it is advanced, hinted, elicited or
    # corrected like every other question (one grading path, 18 Oct 2026).
    assert "feedback" not in LESSON["pedagogy"]["actions"]
    record = ledger.record(
        "s2:task:t1", "s2", "Describe the image.", right(),
        choose_action(right(), attempt=1),
    )
    assert record.result == "independent" and record.verdicts == ("correct",)


def test_the_assessor_may_add_what_was_good_and_what_to_fix() -> None:
    from tutor_agent.lesson.pedagogy import assess_result

    read = assess_result(json.dumps({
        "verdict": "partial", "reason": "missing", "metCriteria": ["a"],
        "missingCriteria": ["b"], "misconception": "", "intent": "answer", "evidence": "x",
        "good": "  you named   the start ", "fix": "name the end",
    }), criteria=["a", "b"], answer="x y")
    assert read.good == "you named the start" and read.fix == "name the end"
    plain = assess_result(json.dumps({
        "verdict": "correct", "reason": "demonstrated", "metCriteria": ["a"],
        "missingCriteria": [], "misconception": "", "intent": "answer", "evidence": "x",
    }), criteria=["a"], answer="x")
    assert plain.good == "" and plain.fix == ""


def test_praise_permission_comes_from_the_code_gate_with_the_accepted_evidence():
    from tutor_agent.lesson.pedagogy import Assessment, choose_action

    answered = choose_action(Assessment("correct", "demonstrated", intent="answer"), attempt=1)
    assert answered.action == "advance" and answered.praise_allowed
    off_topic = choose_action(Assessment("correct", "demonstrated", intent="question"), attempt=1)
    assert off_topic.action == "advance" and not off_topic.praise_allowed
    for verdict in ("partial", "incorrect"):
        decision = choose_action(Assessment(verdict, "missing"), attempt=1)
        assert not decision.praise_allowed
    ungraded = choose_action(Assessment("correct", "demonstrated"), attempt=1, graded=False)
    assert ungraded.action == "acknowledge" and not ungraded.praise_allowed


def test_an_answer_is_judged_by_its_meaning_and_a_fixed_answer_stays_exact() -> None:
    """TCY: accept valid alternative answers (owner, 12 Nov 2026). The document's keyed
    question with an open answer is judged by the key's meaning, never its wording, and a
    valid answer the key did not list counts; a letter, an option or a single word stays
    exact. The rule is on every private card, a task's included (it reuses this card)."""
    from tutor_agent.lesson.pedagogy.assessment import ANSWER_BY_MEANING

    card = assessment_card("Why does the writer use the past tense here?",
                           "because those events are over now", "Explain the tense",
                           "The actions are finished.", criteria=CRITERIA)
    assert ANSWER_BY_MEANING in card
    assert "the same meaning in other words is right" in card
    assert "a valid answer the key did not list" in card
    assert "only the key or one of accept is right" in card
    live = assessment_card("Q", "A", "O", criteria_items=[{"id": "k.1", "says": "s"}],
                           live=True, material="M")
    assert ANSWER_BY_MEANING in live
