"""Remediation policy: what a miss is, and the one response that meets it.

A miss is met once and the lesson goes on: no question is put again for a better answer
(owner, 12 Nov 2026; TCY #7, #8). What the learner got is confirmed, what they missed is
given and taught, and the next move follows.

Diagnose. A miss is classified from the assessor's structured reading, never from the
learner's words: ``blank`` (no attempt: "I don't know", a refusal), ``off_topic`` (the
answer does not address the check), ``misconception`` (a wrong idea, matched by id to one
of the target's misconceptions when it is one), ``form`` (a form-focused check whose
meaning is there but whose target form is not), ``partial`` (some criteria met, some
missing).

Respond (``RESPONSE``), on the check that is open:

- ``partial``, an answer in the right direction that stops short: ``complete``. What it
  got right is confirmed and what it missed is given ("yes, and also ..."); the check
  closes assisted and the lesson goes on.
- ``misconception``, ``form`` and ``blank``, an answer that is on the point but wrong, or
  none: ``correct``. The wrong idea is set right kindly and the idea it needed is taught
  from the chunk (its points, its second angle, the misconception's own material); the
  check closes shown and the lesson goes on.
- ``off_topic``: ``rephrase``, the check once in fresh words (it may have been misheard),
  which spends nothing and is no help; a second answer off the point on the same asking
  is met as a blank, with ``correct``.

A right answer after a rephrase is unaided. A completed or corrected answer is never
mastery: the check ends assisted or shown, and the target's unaided chance is its
retrieval later in the lesson.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from tutor_agent.lesson.pedagogy.assessment import Assessment
from tutor_agent.lesson.pedagogy.config import MISS_CLASSES
from tutor_agent.lesson.pedagogy.state import CheckRecord
from tutor_agent.lesson.pedagogy.target import MisconceptionView, TargetView, misconception_by_id

#: The help move that shows the answer: the idea set right and taught.
SHOW = "correct"
#: The help move that completes an answer in the right direction.
COMPLETE = "complete"
#: The probe after an answer that missed the point: the same check in fresh words.
REPHRASE = "rephrase"
#: The response each miss class meets. Off-topic's rephrase spends nothing; a second
#: off-topic answer on one asking is met with ``correct``.
RESPONSE: Mapping[str, str] = MappingProxyType({
    "partial": COMPLETE,
    "misconception": SHOW,
    "blank": SHOW,
    "form": SHOW,
    "off_topic": REPHRASE,
})
if set(RESPONSE) != set(MISS_CLASSES):
    raise ValueError("every miss class needs its response")
#: What a response leaves the check as.
_RESULT = MappingProxyType({COMPLETE: "assisted", SHOW: "shown"})


@dataclass(frozen=True, slots=True)
class Diagnosis:
    """A miss's class, and the target's misconception when it is one of them."""

    miss: str
    misconception: MisconceptionView | None = None

    def __post_init__(self) -> None:
        if self.miss not in MISS_CLASSES:
            raise ValueError(f"unknown miss class: {self.miss}")


@dataclass(frozen=True, slots=True)
class Rung:
    """The response that meets a miss, and where the check goes after it.

    ``charge`` is the miss class the response is charged to, "" for a rephrase, which
    spends nothing. ``again``: the same check stays open (a rephrase). Otherwise the check
    is closed with ``result`` (``assisted`` after ``complete``, ``shown`` after
    ``correct``) and the lesson goes on."""

    action: str
    charge: str
    again: bool

    @property
    def help(self) -> bool:
        """The move helps the learner with this check. A rephrase is no help."""
        return bool(self.charge)

    @property
    def result(self) -> str:
        """What the check is left as when this response closes it."""
        return _RESULT.get(self.action, "unassessed")


class RemediationPolicy:
    @staticmethod
    def classify(assessment: Assessment, target: TargetView) -> Diagnosis:
        """The miss class of an accepted partial or incorrect assessment."""
        if assessment.verdict not in ("partial", "incorrect"):
            raise ValueError("only a partial or incorrect answer is a miss")
        if assessment.intent == "dont_know" or assessment.reason == "non_answer":
            return Diagnosis("blank")
        if assessment.reason == "off_topic":
            return Diagnosis("off_topic")
        known = misconception_by_id(target, assessment.misconception)
        if known is not None:
            return Diagnosis("misconception", known)
        if assessment.reason == "form" and target.focus == "form":
            return Diagnosis("form")
        if assessment.verdict == "partial":
            return Diagnosis("partial")
        # A wrong idea the target does not list: still a misconception, set right.
        return Diagnosis("misconception")

    @staticmethod
    def respond(record: CheckRecord, diagnosis: Diagnosis) -> Rung:
        """The response to a miss on the asking ``record`` stands on: its class's, once.
        An answer off the point is rephrased only on the asking's first miss (one probe
        per question); the next is met as a blank."""
        action = RESPONSE[diagnosis.miss]
        if action == REPHRASE:
            if not record.misses:
                return Rung(REPHRASE, "", again=True)
            return Rung(SHOW, diagnosis.miss, again=False)
        return Rung(action, diagnosis.miss, again=False)
