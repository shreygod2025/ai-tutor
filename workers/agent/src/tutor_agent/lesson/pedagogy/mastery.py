"""Mastery policy: when a target may legitimately count as learned, and what blocks what.

A target is ``unseen`` until taught, ``in_progress`` while taught, and ends as one of:

- ``mastered``: an unaided correct answer to its deciding check (``ChecksPolicy.
  deciding``: the target check, else the last keyed mastery question of the document,
  else the last task). Never from an assisted or shown answer, never from a credit, and
  never from a chunk's check: chunk results are evidence and flags.
- ``assisted``: the deciding check was answered right only with help, or its answer in
  the right direction was completed by the tutor. Flagged for retrieval.
- ``shown``: the deciding check's answer was shown and taught after a miss. Flagged for
  retrieval. No failure that stops the lesson.
- ``taught``: nothing decides it. A target of a brief or reference section asks nothing
  by design and ends here, as does one whose only questions were asked ungraded. It is not
  asked again as retrieval.
- ``skipped``: left without its deciding check because the learner chose to move on
  (``moved_on``: the target put aside, or its deciding check skipped) or a short session
  carried it over (``carried_over``). A target the learner moved on from is never asked
  again.

No status blocks another target: ``mastered``, ``assisted``, ``shown`` and ``taught``
satisfy the ``needs`` of what follows, and a skip never blocks. A retrieval asking never
makes a target less than it was; an unaided right one makes it mastered.
"""

from __future__ import annotations

from dataclasses import replace

from tutor_agent.lesson.pedagogy.checks import ChecksPolicy
from tutor_agent.lesson.pedagogy.config import DEFAULT, PolicyConfig
from tutor_agent.lesson.pedagogy.state import ChunkRecord, TargetState
from tutor_agent.lesson.pedagogy.target import TargetView

#: Why a target ended: completed its stages, or the learner moved on.
CLOSE_REASONS = ("complete", "moved_on")
#: What the deciding check's best result makes the target.
_STATUS_OF = {
    "independent": "mastered", "assisted": "assisted", "shown": "shown", "skipped": "skipped",
}
#: A chunk the learner left before it was through is skipped.
_LEFT = ("unseen", "checking")


class MasteryPolicy:
    def __init__(self, config: PolicyConfig = DEFAULT, checks: ChecksPolicy | None = None) -> None:
        self.config = config
        self.checks = checks or ChecksPolicy(config)

    @staticmethod
    def result(*, helped: bool) -> str:
        """A right answer's result: independent with no help on this asking."""
        return "assisted" if helped else "independent"

    def decided(self, target: TargetView, state: TargetState) -> str | None:
        """mastered, assisted or shown from the deciding check's answers, or skipped when
        the learner moved on from it; None when it was not answered, or answered
        ungraded, or nothing decides the target."""
        deciding = self.checks.deciding(target)
        record = state.check(deciding) if deciding else None
        return _STATUS_OF.get(record.result) if record is not None else None

    def close(
        self, target: TargetView, state: TargetState, *, reason: str, at: float,
    ) -> TargetState:
        """The target's state once it ends, for ``reason``."""
        if reason not in CLOSE_REASONS:
            raise ValueError(f"unknown close reason: {reason}")
        decided = self.decided(target, state)
        flags: tuple[str, ...] = ()
        if reason == "complete":
            status = decided or "taught"
            if status == "skipped":
                flags = ("moved_on",)
        else:
            # What they showed before moving on still stands; what they left is skipped.
            kept = decided in ("mastered", "assisted")
            status, flags = (decided if kept else "skipped"), ("moved_on",)
            for chunk in target.chunks:
                record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
                if record.status in _LEFT:
                    state = state.with_chunk(replace(record, status="skipped", result="skipped"))
        if status in ("assisted", "shown") and "moved_on" not in flags:
            flags = (*flags, "retrieve")
        deciding = self.checks.deciding(target)
        closed = replace(
            state, status=status, stage="done", check_id="", chunk_id="", pending="",
            closed_at=at, decided_by=deciding if state.check(deciding) is not None else "",
        )
        return closed.with_flags(*flags)

    @staticmethod
    def after_retrieval(state: TargetState, check_id: str, result: str, *,
                        unaided: bool) -> TargetState:
        """A retrieval asking of ``check_id`` is over: its result is recorded with the
        target, and an unaided right answer makes the target mastered, decided by it;
        nothing makes the target less than it was."""
        mastered = unaided and result == "independent"
        return replace(
            state, status="mastered" if mastered else state.status,
            decided_by=check_id if mastered else state.decided_by,
            stage="done", check_id="", chunk_id="", pending="",
            retrievals=(*state.retrievals, result),
        )
