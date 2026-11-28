"""One learning target's state: where it is, what was delivered, what the learner showed.

``TargetState`` is immutable; every policy decision returns a new one, which the lesson
engine stores and checkpoints. Delivery (``delivered``), evidence and mastery (``status``)
are separate fields: a delivered explanation is not evidence, and evidence is not mastery
until the mastery policy says so.

- Where it is: ``stage``, the chunk it is at (``chunk_id``), the check open for an answer
  (``check_id``) and the delivery awaiting its receipt (``pending``).
- Evidence per chunk (``chunks``): its status, the criteria of its check met so far (by
  an answer or a credit of kind shown), the credits read for them, the ladder's rung.
- Evidence per check (``checks``): each check as it was asked (a live check written from
  its intent, the document's question, a task, the target check), its answers, the help
  given on the current asking and its best result.
- The target check's own criteria met and credits (``met``, ``credits``).

``to_json``/``from_json`` round-trip it; a saved state that claims mastery without an
unaided correct answer is refused rather than restored.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from tutor_agent.lesson.pedagogy.assessment import Credit
from tutor_agent.lesson.pedagogy.config import (
    ACTIONS,
    CHUNK_STATUSES,
    FLAGS,
    MISS_CLASSES,
    RESULTS,
    STAGES,
    STATUSES,
    VERSION,
)

#: Results that count as graded evidence about the target.
GRADED_RESULTS = ("independent", "assisted", "shown")
#: What a help move is charged to: a miss class, or an answer shown (``shown``).
CHARGES = (*MISS_CLASSES, "shown")
#: A chunk the walk is through with: answered, shown, credited or left.
SETTLED = ("passed", "assisted", "shown", "credited", "skipped")
#: Results from best to worst: a check's ``result`` keeps the best of its askings.
_RANK = ("independent", "assisted", "shown", "answered", "skipped", "unassessed")


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def best(one: str, other: str) -> str:
    """The better of two results (``independent`` first)."""
    return min(one, other, key=_RANK.index)


@dataclass(frozen=True, slots=True)
class ChunkRecord:
    """Where one teaching chunk is and what the learner showed of it: the criteria of its
    check met so far (by an answer, or a credit of kind shown), the credits read for them,
    the answers to its check and the ladder's rung; never what was said beyond the quotes
    the credits carry."""

    chunk_id: str
    #: unseen | taught | checking | passed | assisted | shown | credited | skipped.
    status: str = "unseen"
    #: The ids of its check's criteria met so far, in the order they were met.
    met: tuple[str, ...] = ()
    #: The credits read for its criteria, in the order they came.
    credits: tuple[Credit, ...] = ()
    #: Graded answers to its check, every asking counted.
    attempts: int = 0
    #: The hint ladder's rung reached on its check's current asking, 0 before a miss.
    rung: int = 0
    #: independent | assisted | shown | answered | skipped | unassessed (``results``).
    result: str = "unassessed"

    @property
    def settled(self) -> bool:
        return self.status in SETTLED

    def claimed(self) -> bool:
        """The learner said they know or do something this chunk checks."""
        return any(credit.kind == "claimed" for credit in self.credits)

    def to_json(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id, "status": self.status, "met": list(self.met),
            "credits": [credit.to_json() for credit in self.credits],
            "attempts": self.attempts, "rung": self.rung, "result": self.result,
        }

    @classmethod
    def from_json(cls, value: Any) -> ChunkRecord | None:
        if not isinstance(value, Mapping):
            return None
        credits = _credits(value.get("credits"))
        if credits is None:
            return None
        try:
            record = cls(
                chunk_id=value["chunk_id"], status=value["status"], met=_strings(value["met"]),
                credits=credits, attempts=value["attempts"], rung=value["rung"],
                result=value["result"],
            )
        except (KeyError, TypeError):
            return None
        return record if record.valid() else None

    def valid(self) -> bool:
        return (
            isinstance(self.chunk_id, str) and bool(self.chunk_id.strip())
            and self.status in CHUNK_STATUSES
            and _ids(self.met)
            and all(isinstance(credit, Credit) for credit in self.credits)
            and _count(self.attempts) and _count(self.rung)
            and self.result in RESULTS
            # A chunk passes only on an answer with no help.
            and not (self.status == "passed" and self.result != "independent")
        )


@dataclass(frozen=True, slots=True)
class CheckRecord:
    """One check as it was asked: a live check written from its intent, the document's own
    question, a task, or the target check. ``question_as_heard`` is the question the
    learner last heard (the engine sets it when the check opens), which their answer is
    judged against.

    An asking is one episode of the check: the first, and each new chance after it (the
    check after its chunk is taught when it was asked first, a fresh asking after a right
    answer that needed help, a retrieval). ``help`` and ``misses`` are the current
    asking's: the help moves given on it, in order (a right answer after any of them is
    assisted), and the miss classes of its wrong answers. The ladder's fresh check after a
    shown answer is the same asking, asked again on another case. ``attempts`` counts
    every graded answer; ``asked`` every time it was put to the learner; ``result`` is the
    best outcome of its askings.

    ``met`` is the criteria the current asking's answers met so far, and ``earlier`` those
    its earlier askings' answers met: a criterion met stays met, so a later answer on the
    check (to a narrower follow-up, or asked again) need not show it again."""

    check_id: str
    question_as_heard: str = ""
    attempts: int = 0
    help: tuple[str, ...] = ()
    #: independent | assisted | shown | answered | skipped | unassessed (``results``).
    result: str = "unassessed"
    misses: tuple[str, ...] = ()
    asked: int = 1
    met: tuple[str, ...] = ()
    earlier: tuple[str, ...] = ()

    @property
    def rung(self) -> int:
        """The hint ladder's rung the current asking stands on: one per help move."""
        return len(self.help)

    def to_json(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id, "question_as_heard": self.question_as_heard,
            "attempts": self.attempts, "help": list(self.help), "result": self.result,
            "misses": list(self.misses), "asked": self.asked, "met": list(self.met),
            "earlier": list(self.earlier),
        }

    @classmethod
    def from_json(cls, value: Any) -> CheckRecord | None:
        if not isinstance(value, Mapping):
            return None
        try:
            record = cls(
                check_id=value["check_id"], question_as_heard=value["question_as_heard"],
                attempts=value["attempts"], help=_strings(value["help"]),
                result=value["result"], misses=_strings(value["misses"]),
                asked=value["asked"], met=_strings(value.get("met", [])),
                earlier=_strings(value.get("earlier", [])),
            )
        except (KeyError, TypeError):
            return None
        return record if record.valid() else None

    def valid(self) -> bool:
        return (
            isinstance(self.check_id, str) and bool(self.check_id.strip())
            and isinstance(self.question_as_heard, str)
            and _count(self.attempts) and _count(self.asked) and self.asked >= 1
            and all(move in ACTIONS for move in self.help)
            and all(miss in MISS_CLASSES for miss in self.misses)
            and _ids(self.met) and _ids(self.earlier)
            and self.result in RESULTS
            # Independent success is answered, and unaided: a check asked once with help
            # cannot claim it (one asked again may have been unaided on another asking).
            and not (self.result == "independent" and (
                self.attempts < 1 or (self.help and self.asked == 1)
            ))
        )


@dataclass(frozen=True, slots=True)
class TargetState:
    """Where one target is and what is known of the learner on it."""

    target_id: str
    #: unseen | in_progress | mastered | assisted | shown | taught | skipped (MasteryPolicy).
    status: str = "unseen"
    #: entry | chunks | practice | mastery | retrieval | done (``stages``).
    stage: str = "entry"
    #: The check asked and awaiting an answer (a check intent's, a document question's or
    #: a task's id), else "".
    check_id: str = ""
    #: The chunk the target is at, else "" (before its chunks and after them).
    chunk_id: str = ""
    #: The delivery awaiting its receipt: a chunk's id (its teaching) or an example's.
    pending: str = ""
    #: Deliveries heard, in order (chunk and example ids).
    delivered: tuple[str, ...] = ()
    #: Help moves spent on the target, each charged to a miss class or ``shown``.
    remediation: tuple[str, ...] = ()
    #: Always 0: an assisted answer to the deciding check is asked again only as a
    #: retrieval. The field keeps the checkpoint's shape.
    confirmations: int = 0
    flags: tuple[str, ...] = ()
    #: Retrieval outcomes later in the lesson: a result each.
    retrievals: tuple[str, ...] = ()
    #: The session clock (seconds) when the target started and ended; -1 when not yet.
    started_at: float = -1.0
    closed_at: float = -1.0
    #: Each chunk reached or credited, by its id.
    chunks: Mapping[str, ChunkRecord] = field(default_factory=dict, hash=False)
    #: Each check asked, in the order first asked.
    checks: tuple[CheckRecord, ...] = ()
    #: The target check's criteria met so far, and the credits read for them.
    met: tuple[str, ...] = ()
    credits: tuple[Credit, ...] = ()
    #: The check that decided the target when it ended (its deciding check), else "".
    decided_by: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "chunks", MappingProxyType(dict(self.chunks)))

    # -- reading --------------------------------------------------------------------------

    @property
    def done(self) -> bool:
        return self.stage == "done"

    def chunk(self, chunk_id: str) -> ChunkRecord | None:
        return self.chunks.get(chunk_id)

    def check(self, check_id: str) -> CheckRecord | None:
        return next((check for check in self.checks if check.check_id == check_id), None)

    def spent(self, charge: str | None = None) -> int:
        """Help moves spent in all, or charged to one miss class."""
        if charge is None:
            return len(self.remediation)
        return sum(1 for value in self.remediation if value == charge)

    def flagged(self, flag: str) -> bool:
        return flag in self.flags

    def claimed(self) -> bool:
        """The learner said they know or do what the target check checks."""
        return any(credit.kind == "claimed" for credit in self.credits)

    # -- changing (each returns a new state) ------------------------------------------------

    def with_chunk(self, record: ChunkRecord) -> TargetState:
        return replace(self, chunks={**self.chunks, record.chunk_id: record})

    def with_check(self, record: CheckRecord) -> TargetState:
        checks = tuple(
            record if check.check_id == record.check_id else check for check in self.checks
        )
        if self.check(record.check_id) is None:
            checks = (*checks, record)
        return replace(self, checks=checks)

    def heard(self, check_id: str, question: str) -> TargetState:
        """The open check as the learner heard it: the engine keeps the question the tutor
        wrote live, which the answer is judged against."""
        record = self.check(check_id)
        if record is None:
            raise ValueError(f"a check not asked: {check_id}")
        return self.with_check(replace(record, question_as_heard=question))

    def with_flags(self, *flags: str) -> TargetState:
        unknown = [flag for flag in flags if flag not in FLAGS]
        if unknown:
            raise ValueError(f"unknown target flag: {unknown}")
        return replace(self, flags=tuple(dict.fromkeys((*self.flags, *flags))))

    # -- checkpoint -----------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id, "status": self.status, "stage": self.stage,
            "check_id": self.check_id, "chunk_id": self.chunk_id, "pending": self.pending,
            "delivered": list(self.delivered), "remediation": list(self.remediation),
            "confirmations": self.confirmations, "flags": list(self.flags),
            "retrievals": list(self.retrievals),
            "started_at": self.started_at, "closed_at": self.closed_at,
            "chunks": [record.to_json() for record in self.chunks.values()],
            "checks": [record.to_json() for record in self.checks],
            "met": list(self.met), "credits": [credit.to_json() for credit in self.credits],
            "decided_by": self.decided_by,
        }

    @classmethod
    def from_json(cls, value: Any) -> TargetState | None:
        """The saved state, or None when it is not one this policy wrote. Nothing is
        repaired into a different claim: an inconsistent state is refused whole."""
        if not isinstance(value, Mapping):
            return None
        raw_chunks, raw_checks = value.get("chunks"), value.get("checks")
        if not all(isinstance(raw, list) for raw in (raw_chunks, raw_checks)):
            return None
        chunks = [ChunkRecord.from_json(chunk) for chunk in raw_chunks]
        checks = [CheckRecord.from_json(check) for check in raw_checks]
        credits = _credits(value.get("credits"))
        if None in chunks or None in checks or credits is None:
            return None
        try:
            state = cls(
                target_id=value["target_id"], status=value["status"], stage=value["stage"],
                check_id=value["check_id"], chunk_id=value["chunk_id"],
                pending=value["pending"], delivered=_strings(value["delivered"]),
                remediation=_strings(value["remediation"]),
                confirmations=value["confirmations"], flags=_strings(value["flags"]),
                retrievals=_strings(value["retrievals"]),
                started_at=float(value["started_at"]), closed_at=float(value["closed_at"]),
                chunks={chunk.chunk_id: chunk for chunk in chunks if chunk is not None},
                checks=tuple(check for check in checks if check is not None),
                met=_strings(value["met"]), credits=credits, decided_by=value["decided_by"],
            )
        except (KeyError, TypeError, ValueError):
            return None
        return state if state.valid() else None

    def valid(self) -> bool:
        return (
            isinstance(self.target_id, str) and bool(self.target_id.strip())
            and self.status in STATUSES
            and self.stage in STAGES
            and all(isinstance(text, str) for text in (
                self.check_id, self.chunk_id, self.pending, self.decided_by,
            ))
            and all(charge in CHARGES for charge in self.remediation)
            and _count(self.confirmations)
            and all(flag in FLAGS for flag in self.flags)
            and all(result in RESULTS for result in self.retrievals)
            and all(key == record.chunk_id and record.valid()
                    for key, record in self.chunks.items())
            and all(check.valid() for check in self.checks)
            and len({check.check_id for check in self.checks}) == len(self.checks)
            and _ids(self.met)
            and all(isinstance(credit, Credit) for credit in self.credits)
            and (self.status != "mastered" or self._unaided_mastery())
        )

    def _unaided_mastery(self) -> bool:
        """The check that decided the target was answered right with no help."""
        decided = self.check(self.decided_by) if self.decided_by else None
        return decided is not None and decided.result == "independent"


def _strings(values: Any) -> tuple[str, ...]:
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise TypeError("expected a list of strings")
    return tuple(values)


def _ids(values: tuple[str, ...]) -> bool:
    """Distinct, non-empty ids."""
    return (
        all(isinstance(value, str) and bool(value.strip()) for value in values)
        and len(set(values)) == len(values)
    )


def _credits(values: Any) -> tuple[Credit, ...] | None:
    if not isinstance(values, list):
        return None
    credits = [Credit.from_json(credit) for credit in values]
    if any(credit is None for credit in credits):
        return None
    return tuple(credit for credit in credits if credit is not None)


@dataclass(frozen=True, slots=True)
class TargetStates:
    """Every target's state for a checkpoint, under the policy version that wrote it."""

    states: Mapping[str, TargetState] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "policyVersion": VERSION,
            "targets": [state.to_json() for state in self.states.values()],
        }

    @classmethod
    def from_json(cls, saved: Any) -> TargetStates:
        """A checkpoint from another policy version restores nothing: its states were
        decided by other rules and cannot vouch for evidence under these."""
        if not isinstance(saved, Mapping) or saved.get("policyVersion") != VERSION:
            return cls({})
        entries = saved.get("targets")
        if not isinstance(entries, list):
            return cls({})
        restored = (TargetState.from_json(entry) for entry in entries)
        return cls({state.target_id: state for state in restored if state is not None})


def fresh(target_ids: Iterable[str]) -> dict[str, TargetState]:
    """Unseen states for a lesson's targets."""
    return {target_id: TargetState(target_id) for target_id in target_ids}
