"""The per-learner record, at the worker's two ends of a session.

At the start, the target states the learner record holds for this lesson come in with the
session context and the engine carries in the ones the last lesson left unfinished
(``LessonEngine.carry_in``). At the end, the session record carries the lesson's target
states and the learner's preferences under the lesson plan id, and the web app merges them
into ``learner_profile``. Both happen only while ``LIMITS.lesson.pedagogy.learnerRecord``
is true; off, neither side reads or writes anything.
"""

from __future__ import annotations

import json
from typing import Any

from tutor_agent.limits import LESSON, MATERIALS, SESSION

#: The web app's bounds on the field (the session-end route); a field past them is left
#: out rather than costing the whole session record.
MAX_PLAN_ID_CHARS = int(SESSION["blueprint"]["maxIdChars"])
MAX_RECORD_BYTES = int(MATERIALS["checkpoint"]["maxPayloadBytes"])


def enabled() -> bool:
    """Whether the learner record is on (``lesson.pedagogy.learnerRecord``)."""
    return bool(LESSON["pedagogy"].get("learnerRecord", False))


def carry_in(engine: Any, handoff: Any) -> list[str]:
    """Start a fresh lesson from the learner record's states for it: the ids carried in.
    Nothing when the record is off or holds nothing for this lesson."""
    if not enabled():
        return []
    record = getattr(handoff, "learner_record", None)
    saved = getattr(record, "targets", None)
    if not isinstance(saved, dict):
        return []
    return list(engine.carry_in(saved))


def record_field(engine: Any, lesson_plan_id: str) -> dict[str, Any] | None:
    """The session record's ``learnerRecord``: the lesson plan id, the lesson's target
    states and the learner's preferences. None when the record is off or the lesson has no
    plan id to keep it under, or when it is past the web app's bounds."""
    if not enabled() or not lesson_plan_id or len(lesson_plan_id) > MAX_PLAN_ID_CHARS:
        return None
    field = {"lessonPlanId": lesson_plan_id, **engine.learner_record()}
    size = len(json.dumps(field, ensure_ascii=False).encode("utf-8"))
    return field if size <= MAX_RECORD_BYTES else None


__all__ = ["carry_in", "enabled", "record_field"]
