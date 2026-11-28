"""The lesson cursor is a state machine, and ``restore()`` must not rewind it.

W1-T09 / ADR-014 / AGENTS.md invariant #3.

The load-bearing test in this file is ``test_restore_does_not_rewind_the_unit``.
Everything else guards the machinery around it.

Why that one matters: the previous implementation of ``restore()`` copied a saved
snapshot back over the live cursor, unconditionally. That is correct exactly
while nothing has happened since the save, and silently wrong the moment the
lesson has moved on - a student who interrupts during unit 2 gets dropped back
into unit 1 and the tutor re-teaches a unit they already finished. That is the
single most visible way this product can fail in front of a client, and it looks
like a feature ("it restored the cursor!") in every log.
"""

from __future__ import annotations

import pytest

from tutor_agent.cursor import (
    CHECKPOINT_ASKED,
    CHECKPOINT_DONE,
    CHECKPOINT_ENTER,
    CHECKPOINT_JUDGED,
    CHECKPOINT_TAUGHT,
    CHECKPOINTS,
    CursorRewindError,
    SessionMemory,
)
from tutor_agent.limits import ENUMS
from tutor_agent.ports import LessonPlan, LessonStep, LessonUnit

SESSION_ID = "22222222-2222-2222-2222-222222222222"


def load_lesson_plan() -> LessonPlan:
    """Two units of two steps each: the shape a compiled lesson's cursor walks."""
    return LessonPlan(
        lesson_plan_id="lesson",
        title="Two units",
        locale="en",
        units=tuple(
            LessonUnit(
                unit_id=f"u{index}",
                title=f"Unit {index}",
                steps=(
                    LessonStep(step_id=f"u{index}-teach", kind="explain", prompt="Teach"),
                    LessonStep(step_id=f"u{index}-check", kind="ask", prompt="Ask", expected="x"),
                ),
            )
            for index in (1, 2)
        ),
    )


def _memory() -> SessionMemory:
    return SessionMemory.from_plan(SESSION_ID, load_lesson_plan())


def _flat(memory: SessionMemory) -> list[tuple[str, str]]:
    plan = memory.plan
    assert plan is not None
    return [(unit.unit_id, step.step_id) for unit in plan.units for step in unit.steps]


# --- ADR-014: the one that matters -----------------------------------------


def test_restore_does_not_rewind_the_unit() -> None:
    """A barge-in in unit 2 must not resume in unit 1. ADR-014, in one test."""
    memory = _memory()
    start_unit = memory.cursor.unit_id

    # Commit early - this is the snapshot a naive restore() would return to.
    memory.advance_to(CHECKPOINT_TAUGHT)
    memory.commit()
    saved_unit = memory.saved.unit_id
    assert saved_unit == start_unit

    # Teach on until the lesson is genuinely in a later unit.
    while memory.cursor.unit_id == start_unit:
        assert memory.advance_step(), "the fixture pack must contain a second unit"
    later_unit = memory.cursor.unit_id
    assert later_unit != start_unit

    resumed = memory.restore()

    assert resumed.unit_id == later_unit, (
        f"restore() rewound the unit: {later_unit} -> {resumed.unit_id}. "
        "A barge-in restores the cursor; it never restarts the unit (ADR-014)."
    )
    assert memory.cursor.unit_id == later_unit


def test_restore_does_not_rewind_the_step_either() -> None:
    memory = _memory()
    memory.commit()
    first = memory.cursor.step_id
    assert memory.advance_step()
    second = memory.cursor.step_id
    assert first != second

    assert memory.restore().step_id == second


def test_restore_returns_the_commit_when_nothing_moved() -> None:
    """The ordinary case still works: resume where the client was last told."""
    memory = _memory()
    memory.advance_to(CHECKPOINT_TAUGHT)
    memory.commit()
    committed = memory.cursor

    memory.advance_to(CHECKPOINT_ASKED)  # published but never committed
    resumed = memory.restore()

    assert resumed == committed
    assert resumed.checkpoint == CHECKPOINT_TAUGHT


def test_restore_rolls_the_checkpoint_back_only_inside_the_same_step() -> None:
    memory = _memory()
    memory.advance_to(CHECKPOINT_TAUGHT)
    memory.commit()
    assert memory.advance_step()
    memory.advance_to(CHECKPOINT_ASKED)

    resumed = memory.restore()

    # Different step: the checkpoint of the step we are actually on survives.
    assert resumed.checkpoint == CHECKPOINT_ASKED
    assert resumed.step_id == memory.cursor.step_id


def test_restore_is_idempotent() -> None:
    memory = _memory()
    memory.advance_to(CHECKPOINT_TAUGHT)
    memory.commit()
    assert memory.advance_step()

    first = memory.restore()
    second = memory.restore()
    assert first == second


# --- checkpoints advance in order ------------------------------------------


def test_checkpoints_come_from_limits_json() -> None:
    assert list(CHECKPOINTS) == ENUMS["checkpoint"]
    assert CHECKPOINTS[0] == CHECKPOINT_ENTER
    assert CHECKPOINTS[-1] == CHECKPOINT_DONE


def test_a_session_opens_on_enter() -> None:
    assert _memory().cursor.checkpoint == CHECKPOINT_ENTER


def test_advance_checkpoint_walks_the_enum_in_order() -> None:
    memory = _memory()
    seen = [memory.cursor.checkpoint]
    for _ in range(len(CHECKPOINTS)):
        seen.append(memory.advance_checkpoint().checkpoint)
    assert seen[: len(CHECKPOINTS)] == list(CHECKPOINTS)
    # `done` is terminal: advancing past it is a no-op, not an error.
    assert seen[-1] == CHECKPOINT_DONE


def test_advance_to_refuses_to_go_backwards() -> None:
    memory = _memory()
    memory.advance_to(CHECKPOINT_JUDGED)
    with pytest.raises(CursorRewindError):
        memory.advance_to(CHECKPOINT_TAUGHT)


def test_advance_to_the_same_checkpoint_is_allowed() -> None:
    """Re-teaching a step after a barge-in has not moved the lesson backwards."""
    memory = _memory()
    memory.advance_to(CHECKPOINT_TAUGHT)
    assert memory.advance_to(CHECKPOINT_TAUGHT).checkpoint == CHECKPOINT_TAUGHT


def test_a_step_may_skip_checkpoints_it_never_visits() -> None:
    """An `explain` step is never asked and never judged: enter -> taught -> done."""
    memory = _memory()
    memory.advance_to(CHECKPOINT_TAUGHT)
    assert memory.advance_to(CHECKPOINT_DONE).checkpoint == CHECKPOINT_DONE


def test_an_unknown_checkpoint_is_rejected() -> None:
    memory = _memory()
    with pytest.raises(ValueError):
        memory.advance_to("finished")


# --- positions advance one step at a time, never skipping a unit ------------


def test_advance_step_visits_every_step_of_every_unit_in_order() -> None:
    memory = _memory()
    walked = [(memory.cursor.unit_id, memory.cursor.step_id)]
    while memory.advance_step():
        walked.append((memory.cursor.unit_id, memory.cursor.step_id))

    assert walked == _flat(memory), "the cursor skipped or reordered a step"

    units_in_order = list(dict.fromkeys(unit for unit, _ in walked))
    plan = memory.plan
    assert plan is not None
    assert units_in_order == [unit.unit_id for unit in plan.units], "a unit was skipped"


def test_advance_step_resets_the_checkpoint() -> None:
    memory = _memory()
    memory.advance_to(CHECKPOINT_DONE)
    assert memory.advance_step()
    assert memory.cursor.checkpoint == CHECKPOINT_ENTER


def test_advance_step_reports_the_end_of_the_plan() -> None:
    memory = _memory()
    steps = len(_flat(memory))
    for _ in range(steps - 1):
        assert memory.advance_step()
    assert memory.advance_step() is False
    assert memory.remaining_steps == 1


def test_finished_only_at_the_last_done() -> None:
    memory = _memory()
    assert not memory.finished
    while memory.advance_step():
        pass
    assert not memory.finished, "the last step is not finished until it is done"
    memory.advance_to(CHECKPOINT_DONE)
    assert memory.finished


# --- the cursor can read the pack it was built from ------------------------


def test_step_and_unit_resolve_against_the_plan() -> None:
    memory = _memory()
    unit = memory.unit()
    step = memory.step()
    assert unit is not None and step is not None
    assert unit.unit_id == memory.cursor.unit_id
    assert step.step_id == memory.cursor.step_id
    assert step.kind in ENUMS["stepKind"]


def test_a_position_outside_the_plan_is_refused() -> None:
    """A session cannot open on a step the pack does not contain."""
    plan = load_lesson_plan()
    with pytest.raises(ValueError):
        SessionMemory(SESSION_ID, "u-nope", "s-nope", plan)


def test_without_a_plan_the_cursor_still_tracks_one_position() -> None:
    memory = SessionMemory(SESSION_ID, "u1", "s1")
    assert memory.plan is None
    assert memory.advance_to(CHECKPOINT_TAUGHT).checkpoint == CHECKPOINT_TAUGHT
    assert memory.advance_step() is False
