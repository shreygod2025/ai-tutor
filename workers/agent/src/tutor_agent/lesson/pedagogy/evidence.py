"""Per-question learning evidence, kept apart from the lesson cursor and from mastery.

Each question keeps its own record (attempts, criteria met and missing, misconception,
the learner's quote, assistance, result); another question can never overwrite it, and a
checkpoint from another policy version restores none of it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from typing import Any

from tutor_agent.lesson.pedagogy.assessment import Assessment, _criteria
from tutor_agent.lesson.pedagogy.config import MEMORY, POLICY, TEACH
from tutor_agent.lesson.pedagogy.feedback import TeachingDecision

#: The responses that help with the question: an answer completed or set right. A
#: rephrase (the question in fresh words) is no help.
HELP = ("complete", "correct")


@dataclass(frozen=True, slots=True)
class QuestionEvidence:
    """One question's complete outcome; another question can never overwrite it."""

    question_id: str
    target_id: str
    question: str
    attempts: int = 0
    verdicts: tuple[str, ...] = ()
    met_criteria: tuple[str, ...] = ()
    missing_criteria: tuple[str, ...] = ()
    misconception: str = ""
    assisted: bool = False
    result: str = "unassessed"
    graded: bool = True
    evidence: str = ""


class LearningEvidence:
    """Session-local coordinator of immutable question records, checkpointable as JSON."""

    def __init__(self) -> None:
        self.questions: dict[str, QuestionEvidence] = {}
        self.required: dict[str, tuple[str, ...]] = {}
        self._assisted: set[str] = set()

    def mark_assisted(self, question_id: str) -> None:
        self._assisted.add(question_id)
        if question_id in self.questions:
            previous = self.questions[question_id]
            self.questions[question_id] = replace(
                previous,
                assisted=True,
                result="assisted" if previous.result == "independent" else previous.result,
            )

    def mark_shown(self, question_id: str) -> None:
        """A delivered answer changes its result without creating another attempt."""
        self.mark_assisted(question_id)
        previous = self.questions.get(question_id)
        if previous is not None:
            self.questions[question_id] = replace(previous, result="shown")

    def record(
        self,
        question_id: str,
        target_id: str,
        question: str,
        assessment: Assessment,
        decision: TeachingDecision,
        *,
        assisted: bool = False,
        expected_question_ids: Iterable[str] = (),
        graded: bool = True,
        provides_assistance: bool = True,
    ) -> QuestionEvidence:
        """Record accepted evidence once the engine commits its teaching decision."""
        if decision.action not in POLICY["actions"] or decision.result not in POLICY["results"]:
            raise ValueError("unknown teaching decision")
        if assessment.verdict not in POLICY["verdicts"]:
            raise ValueError("unknown assessment verdict")
        previous = self.questions.get(question_id)
        if previous is not None and previous.target_id != target_id:
            raise ValueError("a question cannot change learning target")
        supported = (
            assisted or question_id in self._assisted or bool(previous and previous.assisted)
        )
        # Every help move on the question is help: a frame (scaffold) and a recast too.
        supported = supported or (provides_assistance and decision.action in HELP)
        if supported:
            self._assisted.add(question_id)
        result = decision.result
        if result == "independent" and supported:
            result = "assisted"
        # Clarification does not erase an earlier accepted assessment of this question.
        evidence = assessment
        if previous is not None and not decision.counts_attempt and result == "unassessed":
            result = previous.result
            evidence = replace(
                assessment,
                met_criteria=previous.met_criteria,
                missing_criteria=previous.missing_criteria,
                misconception=previous.misconception,
                evidence=previous.evidence,
            )
        prior_attempts = previous.attempts if previous else 0
        attempts = prior_attempts + int(decision.counts_attempt)
        verdicts = (*previous.verdicts, assessment.verdict) if previous else (assessment.verdict,)
        # What the learner showed accumulates across their attempts at one question: a
        # criterion met once stays met, and is missing no longer.
        met = tuple(dict.fromkeys((
            *(previous.met_criteria if previous else ()), *evidence.met_criteria,
        )))
        missing = tuple(item for item in evidence.missing_criteria if item not in met)
        record = QuestionEvidence(
            question_id=question_id,
            target_id=target_id,
            question=question,
            attempts=attempts,
            verdicts=verdicts[-int(TEACH["maxHistoryItems"]):],
            met_criteria=met,
            missing_criteria=missing,
            misconception=evidence.misconception,
            assisted=supported,
            result=result,
            graded=graded and decision.action != "acknowledge",
            evidence=" ".join(evidence.evidence.split()[:int(MEMORY["maxLineWords"])]),
        )
        self.questions[question_id] = record
        self.required[target_id] = tuple(dict.fromkeys((
            *self.required.get(target_id, ()), *expected_question_ids,
        )))
        return record

    def has_assistance(self, question_id: str) -> bool:
        return question_id in self._assisted

    def target_result(self, target_id: str, required_question_ids: Iterable[str] = ()) -> str:
        """Require every required question; an unresolved item stays unresolved."""
        required = tuple(dict.fromkeys((
            *self.required.get(target_id, ()), *required_question_ids,
        )))
        records = [item for item in self.questions.values()
                   if item.target_id == target_id and item.graded
                   and (not required or item.question_id in required)]
        if any(qid not in self.questions or self.questions[qid].target_id != target_id
               or not self.questions[qid].graded for qid in required):
            return "unassessed"
        if not records:
            return "unassessed"
        results = {item.result for item in records}
        if "unassessed" in results or "answered" in results:
            return "unassessed"
        if "shown" in results:
            return "shown"
        if "skipped" in results:
            return "skipped"
        if "assisted" in results:
            return "assisted"
        return "independent"

    def snapshot(self) -> dict[str, Any]:
        return {
            "policyVersion": POLICY["policyVersion"],
            "questions": [{
                **asdict(item),
                "verdicts": list(item.verdicts),
                "met_criteria": list(item.met_criteria),
                "missing_criteria": list(item.missing_criteria),
            } for item in self.questions.values()],
            "required": {target: list(ids) for target, ids in self.required.items()},
            "assisted": sorted(self._assisted),
        }

    def restore(self, saved: Any) -> None:
        """Old checkpoints have no evidence; they cannot manufacture independent success."""
        self.questions.clear()
        self.required.clear()
        self._assisted.clear()
        if not isinstance(saved, dict) or saved.get("policyVersion") != POLICY["policyVersion"]:
            return
        entries = saved.get("questions")
        if not isinstance(entries, list):
            return
        for value in entries:
            if not isinstance(value, dict):
                continue
            try:
                record = QuestionEvidence(
                    question_id=value["question_id"],
                    target_id=value["target_id"],
                    question=value["question"],
                    attempts=value["attempts"],
                    verdicts=tuple(value["verdicts"]),
                    met_criteria=tuple(value["met_criteria"]),
                    missing_criteria=tuple(value["missing_criteria"]),
                    misconception=value["misconception"],
                    assisted=value["assisted"],
                    result=value["result"],
                    graded=value["graded"],
                    evidence=value.get("evidence", ""),
                )
            except (KeyError, TypeError):
                continue
            if not self._valid_record(record):
                continue
            self.questions[record.question_id] = record
            if record.assisted:
                self._assisted.add(record.question_id)
        required = saved.get("required", {})
        if isinstance(required, dict):
            for target, ids in required.items():
                if isinstance(target, str) and isinstance(ids, list):
                    self.required[target] = _criteria(ids)
        assisted = saved.get("assisted", [])
        if isinstance(assisted, list):
            self._assisted.update(_criteria(assisted))

    @staticmethod
    def _valid_record(record: QuestionEvidence) -> bool:
        return (
            all(isinstance(x, str) and bool(x.strip()) for x in (
                record.question_id, record.target_id, record.question,
            ))
            and isinstance(record.attempts, int) and not isinstance(record.attempts, bool)
            and record.attempts >= 0
            and all(verdict in POLICY["verdicts"] for verdict in record.verdicts)
            and all(isinstance(x, str) for x in (*record.met_criteria, *record.missing_criteria))
            and isinstance(record.misconception, str)
            and isinstance(record.evidence, str)
            and isinstance(record.assisted, bool)
            and isinstance(record.graded, bool)
            and record.result in POLICY["results"]
            and not (record.result == "independent" and (
                record.assisted or record.attempts < 1 or not record.graded
            ))
        )

    def summary(self) -> str:
        """An honest recap source, including supplied answers and unresolved questions."""
        lines = []
        for record in self.questions.values():
            question = " ".join(record.question.split()[:int(MEMORY["maxLineWords"])])
            lines.append(
                f"- [{record.target_id}/{record.question_id}] {question}: {record.result}; "
                f"attempts={record.attempts}; assistance={'yes' if record.assisted else 'no'}."
            )
        return "\n".join(lines)[:int(MEMORY["maxRecordChars"])]

