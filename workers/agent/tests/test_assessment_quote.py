"""The assessor's evidence quote is the learner's own words, punctuation aside: quotation
marks the model dropped or straightened never make a right answer uncertain (lab, 12 Oct
2026: a correct answer was asked for twice)."""

from __future__ import annotations

import json

from tutor_agent.lesson.pedagogy import assess_result

ANSWER = (
    'Sir, "in" is for big time like months or years. For clock time we should say "at". '
    "So \"at 5 o'clock\" is correct."
)


def _proposed(evidence: str) -> str:
    return json.dumps({
        "verdict": "correct", "reason": "demonstrated",
        "metCriteria": ["Says at goes with a clock time"], "missingCriteria": [],
        "misconception": "", "intent": "answer", "evidence": evidence,
    })


def test_a_quote_without_the_learners_quotation_marks_is_still_their_words():
    result = assess_result(
        _proposed("in is for big time like months or years"),
        criteria=["Says at goes with a clock time"], answer=ANSWER,
    )
    assert result.verdict == "correct"


def test_curly_quotes_and_a_trailing_full_stop_do_not_matter():
    result = assess_result(
        _proposed("“at 5 o'clock” is correct."),
        criteria=["Says at goes with a clock time"], answer=ANSWER,
    )
    assert result.verdict == "correct"


def test_words_the_learner_never_said_are_a_logged_deviation_not_a_fallback():
    """The verdict is the assessor's (18 Oct 2026); a quote that is not the learner's
    words is named for the brain log and changes nothing."""
    deviations: list[str] = []
    result = assess_result(
        _proposed("at is for a precise point on the clock"),
        criteria=["Says at goes with a clock time"], answer=ANSWER, deviations=deviations,
    )
    assert result.verdict == "correct"
    assert deviations == ["evidence is not the learner's words"]
