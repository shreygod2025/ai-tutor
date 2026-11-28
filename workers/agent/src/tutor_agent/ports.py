"""The lesson plan as the cursor walks it. **Types only.**

Nothing here imports a vendor SDK, reads the environment, or performs I/O; a module that
does either belongs in ``plugins/``.

Enum-shaped values (``locale``, ``stepKind``, ``checkpoint``, ...) are owned by
``packages/contracts/limits.json`` and reachable as ``tutor_agent.limits.ENUMS``.
They are therefore typed as ``str`` here and validated against ``ENUMS`` at the
boundary; retyping them as ``Literal[...]`` would fork the source of truth,
which ``.agents/hooks/verify-limits.py`` exists to prevent.
"""

from __future__ import annotations

from dataclasses import dataclass

#: A member of ``LIMITS.enums.locale``. Kept as ``str`` because limits.json owns
#: the member list; validate against ``tutor_agent.limits.ENUMS["locale"]``,
#: never against a retyped Literal.
Locale = str

#: A member of ``LIMITS.enums.stepKind``.
StepKind = str


@dataclass(frozen=True, slots=True)
class LessonStep:
    """One step of a unit. ``kind`` is a member of ``LIMITS.enums.stepKind``."""

    step_id: str
    kind: StepKind
    prompt: str
    expected: str = ""


@dataclass(frozen=True, slots=True)
class LessonUnit:
    unit_id: str
    title: str
    steps: tuple[LessonStep, ...]
    objective: str = ""


@dataclass(frozen=True, slots=True)
class LessonPlan:
    """The units the lesson cursor walks: one per segment of the compiled lesson
    (``tutor_agent.lesson.live.lesson_plan``)."""

    lesson_plan_id: str
    title: str
    locale: Locale
    units: tuple[LessonUnit, ...]
    version: str | None = None
    exam_family: str | None = None
    estimated_minutes: int | None = None

    def first_cursor(self) -> tuple[str, str]:
        """``(unit_id, step_id)`` the session opens on.

        ``SessionMemory`` takes these as required arguments precisely so this is
        the only place a starting position can come from.
        """
        unit = self.units[0]
        return unit.unit_id, unit.steps[0].step_id


__all__ = [
    "LessonPlan",
    "LessonStep",
    "LessonUnit",
    "Locale",
    "StepKind",
]
