"""The lesson cursor: a state machine, and the one thing a barge-in restores.

W1-T09 / ADR-014 / AGENTS.md invariant #3.

What this replaces
------------------
This module used to be two dataclasses and a copy: ``checkpoint()`` snapshotted
the cursor, ``restore()`` copied the snapshot back, and the ``checkpoint`` field
was a string nobody advanced - ``publish.py`` hardcoded ``"taught"`` on every
``LESSON_CURSOR`` it sent. So the envelope that tells the client where the
lesson is said the same thing at the start of unit 1 and at the end of unit 2.

Three things changed:

1. **The checkpoint advances.** ``advance_to()`` walks ``LIMITS.enums.checkpoint``
   (``enter -> taught -> asked -> judged -> done``) and refuses to go backwards.
   ``publish.py`` now reports whatever this machine says.
2. **Position advances one step at a time.** ``advance_step()`` moves to the very
   next step of the plan and never jumps, so a unit cannot be skipped - not by an
   off-by-one, not by a mis-typed step id, not by a barge-in.
3. **``restore()`` is monotonic.** This is the whole of ADR-014 and the reason
   ``tests/test_cursor.py`` exists. A blind snapshot-copy restores wherever the
   session happened to be when someone last called ``checkpoint()`` - which,
   after the lesson has moved on, *rewinds the unit*. A student who interrupts
   in unit 2 must not be dropped back into unit 1. ``restore()`` therefore
   returns the furthest position reached and only rolls the checkpoint back
   inside the step the session is actually on.

Vocabulary
----------
Every checkpoint name is resolved through ``_checkpoint()`` against
``LIMITS.enums.checkpoint`` at import time, so renaming a member in
``packages/contracts/limits.json`` fails this module loudly on the next import
instead of silently producing an envelope the client cannot parse.

Nothing here is persisted. The cursor is in-process memory for the job
(``docs/reference/agent-worker.md``); the session record is written at session end.
"""

from __future__ import annotations

from dataclasses import dataclass

from tutor_agent.limits import ENUMS
from tutor_agent.ports import LessonPlan, LessonStep, LessonUnit

# ---------------------------------------------------------------------------
# Vocabulary - resolved from limits.json, never retyped as a list
# ---------------------------------------------------------------------------

#: ``LIMITS.enums.checkpoint`` in its mandated order. The order IS the state
#: machine: index 0 is where a step begins, the last index is where it ends.
CHECKPOINTS: tuple[str, ...] = tuple(ENUMS["checkpoint"])


def _checkpoint(name: str) -> str:
    """Bind a checkpoint name, failing at import if limits.json no longer has it.

    This is not ceremony. The alternative - writing ``"taught"`` inline - keeps
    working after the enum is renamed and produces an envelope the client
    rejects at runtime, in front of the client.
    """
    if name not in CHECKPOINTS:
        raise ValueError(f"{name!r} is not a member of LIMITS.enums.checkpoint {list(CHECKPOINTS)}")
    return name


CHECKPOINT_ENTER = _checkpoint("enter")
CHECKPOINT_TAUGHT = _checkpoint("taught")
CHECKPOINT_ASKED = _checkpoint("asked")
CHECKPOINT_JUDGED = _checkpoint("judged")
CHECKPOINT_DONE = _checkpoint("done")


class CursorRewindError(RuntimeError):
    """Raised when something tries to move the cursor backwards.

    ADR-014 in one exception: the lesson may pause, be interrupted, be resumed
    and be re-judged, but it may not un-happen. Raising here turns a whole class
    of "the tutor restarted the unit" demo failures into a stack trace on the
    line that caused it.
    """


@dataclass(frozen=True, slots=True)
class LessonCursorState:
    """Where the lesson is: one unit, one step, one checkpoint.

    Frozen on purpose. The saved snapshot and the live cursor are the same type,
    and a mutable one would let a caller edit history through the snapshot it
    was handed.
    """

    unit_id: str
    step_id: str
    checkpoint: str


def _sequence(plan: LessonPlan) -> tuple[tuple[str, str], ...]:
    """Every ``(unit_id, step_id)`` of the plan, in teaching order.

    Flattening once is what makes "never skip a unit" checkable: advancing is
    ``index + 1`` over this tuple, so there is no arithmetic in which a unit
    boundary can be jumped.
    """
    return tuple((unit.unit_id, step.step_id) for unit in plan.units for step in unit.steps)


class SessionMemory:
    """Where this session is in the lesson, and where a barge-in returns to.

    ``unit_id`` and ``step_id`` are REQUIRED. The starting position has exactly one
    source, the plan itself:

        memory = SessionMemory.from_plan(session_id, plan)

    Passing ``plan`` is what enables ``advance_step()`` and gives ``restore()``
    an ordering to be monotonic against. Without it the cursor still tracks a
    checkpoint for a single position - enough for a unit test, not enough to
    teach a lesson.

    See ``LessonPlan.first_cursor()``.
    """

    def __init__(
        self,
        session_id: str,
        unit_id: str,
        step_id: str,
        plan: LessonPlan | None = None,
    ) -> None:
        self.session_id = session_id
        self._plan = plan
        self._order = _sequence(plan) if plan is not None else ((unit_id, step_id),)
        try:
            self._index = self._order.index((unit_id, step_id))
        except ValueError as exc:  # only reachable when a plan was supplied
            plan_id = plan.lesson_plan_id if plan is not None else "(none)"
            raise ValueError(
                f"({unit_id!r}, {step_id!r}) is not a position in lesson plan "
                f"{plan_id!r}. A session cannot open on a step the pack does not contain."
            ) from exc
        self.cursor = LessonCursorState(
            unit_id=unit_id, step_id=step_id, checkpoint=CHECKPOINT_ENTER
        )
        self._saved = self.cursor

    # -- construction -------------------------------------------------------

    @classmethod
    def from_plan(cls, session_id: str, plan: LessonPlan) -> SessionMemory:
        """The production constructor: opening position comes from the pack."""
        unit_id, step_id = plan.first_cursor()
        return cls(session_id, unit_id, step_id, plan)

    # -- reading ------------------------------------------------------------

    @property
    def plan(self) -> LessonPlan | None:
        return self._plan

    @property
    def saved(self) -> LessonCursorState:
        """The last committed position - what a barge-in resumes from."""
        return self._saved

    @property
    def remaining_steps(self) -> int:
        """How many steps are left, this one included. Never negative."""
        return len(self._order) - self._index

    @property
    def finished(self) -> bool:
        """True once the last step of the last unit has reached ``done``."""
        return self._index == len(self._order) - 1 and self.cursor.checkpoint == CHECKPOINT_DONE

    def unit(self) -> LessonUnit | None:
        """The unit the cursor is in, when a plan was supplied."""
        if self._plan is None:
            return None
        return next(
            (unit for unit in self._plan.units if unit.unit_id == self.cursor.unit_id), None
        )

    def step(self) -> LessonStep | None:
        """The step the cursor is on, when a plan was supplied."""
        unit = self.unit()
        if unit is None:
            return None
        return next((step for step in unit.steps if step.step_id == self.cursor.step_id), None)

    # -- advancing ----------------------------------------------------------

    def advance_to(self, checkpoint: str) -> LessonCursorState:
        """Move the checkpoint forward to ``checkpoint``. Never backwards.

        Re-entering the checkpoint the cursor already holds is allowed and is a
        no-op: a step that is re-taught after a barge-in has not gone backwards.

        Not every step visits every checkpoint. An ``explain`` step is never
        ``asked`` and never ``judged``; it goes ``enter -> taught -> done``.
        "In order" means monotonic along ``LIMITS.enums.checkpoint``, not that
        every member is stamped on the way past.
        """
        if checkpoint not in CHECKPOINTS:
            raise ValueError(
                f"{checkpoint!r} is not a member of LIMITS.enums.checkpoint {list(CHECKPOINTS)}"
            )
        current = CHECKPOINTS.index(self.cursor.checkpoint)
        target = CHECKPOINTS.index(checkpoint)
        if target < current:
            raise CursorRewindError(
                f"refusing to move the checkpoint back from {self.cursor.checkpoint!r} to "
                f"{checkpoint!r} on {self.cursor.unit_id}/{self.cursor.step_id} (ADR-014)"
            )
        self.cursor = LessonCursorState(
            unit_id=self.cursor.unit_id,
            step_id=self.cursor.step_id,
            checkpoint=checkpoint,
        )
        return self.cursor

    def advance_checkpoint(self) -> LessonCursorState:
        """Move to the next checkpoint in order. At ``done`` this is a no-op."""
        current = CHECKPOINTS.index(self.cursor.checkpoint)
        if current == len(CHECKPOINTS) - 1:
            return self.cursor
        return self.advance_to(CHECKPOINTS[current + 1])

    def advance_step(self) -> bool:
        """Move to the very next step of the plan. ``False`` when none is left.

        One step at a time, by construction: the position is an index into the
        flattened plan and this is the only place it moves. A unit boundary is
        just the point where consecutive entries change ``unit_id``, so there is
        no path through this method that skips a unit.
        """
        if self._index >= len(self._order) - 1:
            return False
        self._index += 1
        unit_id, step_id = self._order[self._index]
        self.cursor = LessonCursorState(
            unit_id=unit_id, step_id=step_id, checkpoint=CHECKPOINT_ENTER
        )
        return True

    # -- committing and resuming -------------------------------------------

    def commit(self) -> None:
        """Mark the current position as reached. This is the resume point.

        Called after each ``LESSON_CURSOR`` publish: the client has been told
        where the lesson is, so that is the position a barge-in resumes from.
        (Formerly ``checkpoint()``, which read as a verb form of the ``checkpoint``
        field and was neither.)
        """
        self._saved = self.cursor

    def restore(self) -> LessonCursorState:
        """The resume point after a barge-in. **Never rewinds the unit** (ADR-014).

        The naive implementation - copy the snapshot back - is a bug the moment
        the lesson advances between a commit and an interruption: the student
        interrupts during unit 2 and gets dropped into unit 1, which is exactly
        the "tutor restarted the lesson" failure the invariant names.

        So this returns the furthest position reached. Only when nothing has
        been committed past the save point is the snapshot adopted wholesale;
        otherwise the unit and step stay where the lesson actually is and only
        the checkpoint rolls back, and then only inside that same step.
        """
        saved, live = self._saved, self.cursor
        if self._rank(saved) >= self._rank(live):
            self.cursor = saved
            self._index = self._position(saved)
            return self.cursor
        same_step = (saved.unit_id, saved.step_id) == (live.unit_id, live.step_id)
        self.cursor = LessonCursorState(
            unit_id=live.unit_id,
            step_id=live.step_id,
            checkpoint=saved.checkpoint if same_step else live.checkpoint,
        )
        return self.cursor

    def restart(self) -> LessonCursorState:
        """The learner asked for the lesson again from its very first step: the cursor goes
        back to the plan's first step, at ``enter``, and that is the resume point.

        The one rewind there is, and only on that request. A barge-in still goes through
        ``restore``, which never rewinds (ADR-014).
        """
        self._index = 0
        unit_id, step_id = self._order[0]
        self.cursor = LessonCursorState(
            unit_id=unit_id, step_id=step_id, checkpoint=CHECKPOINT_ENTER
        )
        self._saved = self.cursor
        return self.cursor

    # -- ordering -----------------------------------------------------------

    def _position(self, state: LessonCursorState) -> int:
        """Index of ``state`` in the flattened plan, or the live index if unknown."""
        try:
            return self._order.index((state.unit_id, state.step_id))
        except ValueError:
            return self._index

    def _rank(self, state: LessonCursorState) -> tuple[int, int]:
        """Total order over positions: (step index, checkpoint index).

        Comparable with ``<`` / ``>=``, which is what makes "never rewind"
        a comparison rather than a pile of special cases.
        """
        return (self._position(state), CHECKPOINTS.index(state.checkpoint))


__all__ = [
    "CHECKPOINTS",
    "CHECKPOINT_ASKED",
    "CHECKPOINT_DONE",
    "CHECKPOINT_ENTER",
    "CHECKPOINT_JUDGED",
    "CHECKPOINT_TAUGHT",
    "CursorRewindError",
    "LessonCursorState",
    "SessionMemory",
]
