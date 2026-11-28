"""Feedback policy: the one response action the speaking model may express.

A correct answer advances, and only a correct answer can earn praise, through the
code-owned gate (``praise.compute_praise_allowed``). A question or an unreadable answer
is clarified without spending an attempt; an ungraded personal answer is acknowledged. A
miss is met once, by the remediation policy's response: an answer in the right direction
completed (``complete``, recorded assisted), any other set right and the idea taught
(``correct``, recorded shown), or the question once in fresh words after an answer off the
point (``rephrase``); never as independent success. A correct answer to a
meaning-focused question whose wording slipped carries a recast of the learner's own
sentence, said once, never another assessment.
"""

from __future__ import annotations

from dataclasses import dataclass

from tutor_agent.lesson.pedagogy.assessment import Assessment, _uncertain
from tutor_agent.lesson.pedagogy.config import POLICY
from tutor_agent.praise import compute_praise_allowed


@dataclass(frozen=True, slots=True)
class TeachingDecision:
    """The one response action the speaking model is allowed to express."""

    action: str
    verdict: str
    praise_allowed: bool
    counts_attempt: bool
    result: str


class FeedbackPolicy:
    """The response to an accepted assessment that needs no remediation choice."""

    @staticmethod
    def settle(
        assessment: Assessment, *, graded: bool, helped: bool,
    ) -> TeachingDecision | None:
        """clarify, acknowledge or advance; None for a miss, which remediation meets."""
        if assessment.verdict not in POLICY["verdicts"]:
            assessment = _uncertain(assessment.intent)
        verdict = assessment.verdict
        if verdict in ("question", "uncertain"):
            return TeachingDecision("clarify", verdict, False, False, "unassessed")
        if not graded:
            return TeachingDecision("acknowledge", verdict, False, False, "answered")
        if verdict == "correct":
            result = "assisted" if helped else "independent"
            # Only a correct answer can earn praise, through the code-owned gate: on topic
            # when the learner was answering, complete or partial by the accepted criteria.
            praise = compute_praise_allowed(
                "correct",
                "on_topic" if assessment.intent == "answer" else "off_topic",
                "partial" if assessment.missing_criteria else "complete",
            )
            return TeachingDecision("advance", verdict, praise, True, result)
        return None

    @staticmethod
    def miss(assessment: Assessment, action: str) -> TeachingDecision:
        """A miss's response: no praise, an attempt spent; the check left ``assisted`` when
        the answer was completed, ``shown`` when it was set right, and still open after a
        rephrase."""
        if action not in POLICY["actions"] or action in ("advance", "clarify", "acknowledge"):
            raise ValueError(f"not a response to a miss: {action}")
        result = {"complete": "assisted", "correct": "shown"}.get(action, "unassessed")
        return TeachingDecision(action, assessment.verdict, False, True, result)

    @staticmethod
    def recast(assessment: Assessment, focus: str) -> str:
        """The learner's own sentence with an incidental slip corrected, for a correct
        meaning-focused answer; "" otherwise."""
        if assessment.verdict != "correct" or focus != "meaning":
            return ""
        return assessment.form_slip


def choose_action(
    assessment: Assessment,
    *,
    attempt: int,
    assisted: bool = False,
    graded: bool = True,
    final: bool = False,
) -> TeachingDecision:
    """A task attempt's response: right, it advances; a miss is met once with what was
    good, what to fix and the document's answer (``correct``), and the attempt closes:
    nothing is asked again for a better answer, and another go is the learner's choice.
    Clarification spends no attempt. The verdict is the assessor's; only a verdict that is
    not an allowed name is uncertain."""
    del attempt, final
    settled = FeedbackPolicy.settle(assessment, graded=graded, helped=assisted)
    if settled is not None:
        return settled
    return FeedbackPolicy.miss(assessment, "correct")
