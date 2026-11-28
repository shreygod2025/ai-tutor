"""Which target the Lesson Engine takes next: no target blocks the ones that need it, an
earlier target is asked its target check again after the configured spacing, and a short
session teaches fewer targets fully and carries the rest over."""

from __future__ import annotations

import pytest

from pedagogy_support import (
    CLOCK,
    answer,
    blank,
    built,
    chunk,
    correct,
    deliver,
    di,
    drive,
    intent,
    plan,
    shown,
)
from tutor_agent.lesson.pedagogy import (
    DEFAULT,
    CheckRecord,
    Clock,
    Evidence,
    Prefs,
    SessionPolicy,
    TargetState,
    TeachingPolicy,
)

SESSION = SessionPolicy()
POLICY = TeachingPolicy()
SPACING = DEFAULT.retrieval_spacing
SECONDS = DEFAULT.move_seconds


def ended(ident: str, status: str, at: float, **changes) -> TargetState:
    """A target that ended ``status`` at second ``at``, with the evidence that status
    needs: its target check answered."""
    result = {"mastered": "independent", "assisted": "assisted", "shown": "shown"}.get(status)
    checks = (CheckRecord(f"{ident}k", attempts=1, result=result),) if result else ()
    return TargetState(ident, status=status, stage="done", checks=checks,
                       decided_by=f"{ident}k" if result else "", started_at=at - 5,
                       closed_at=at, **changes)


def lesson(n: int, **per_target) -> list:
    """``n`` targets of one checked chunk and a target check each."""
    return [
        built(f"t{k}", chunks=[chunk(f"t{k}c1")], target_check=intent(f"t{k}k"),
              **per_target.get(f"t{k}", {}))
        for k in range(1, n + 1)
    ]


def finish(goal, state: TargetState | None, clock: Clock, first=correct) -> TargetState:
    """Teach ``goal`` to its end, the first answer ``first()``, the rest right."""
    move = drive(POLICY, goal, state, clock=clock)
    move = answer(POLICY, goal, move, first(), clock=clock)
    while not move.state.done:
        move = deliver(POLICY, goal, move, clock=clock)
        if not move.state.done:
            move = answer(POLICY, goal, move, correct(), clock=clock)
    return move.state


# -- order and blocking ---------------------------------------------------------------------


def test_targets_are_taken_in_lesson_order_and_a_started_one_is_finished_first() -> None:
    goals = lesson(3)
    states = {goal.id: TargetState(goal.id) for goal in goals}
    assert SESSION.next_target(goals, states, CLOCK).target_id == "t1"
    states["t2"] = drive(POLICY, goals[1]).state
    pick = SESSION.next_target(goals, states, CLOCK)
    assert (pick.target_id, pick.mode) == ("t2", "teach")


@pytest.mark.parametrize("status", ["skipped", "shown", "taught", "assisted"])
def test_no_target_blocks_the_ones_that_need_it(status: str) -> None:
    goals = lesson(2, t2={"needs": ["t1"]})
    states = {"t1": ended("t1", status, 10.0), "t2": TargetState("t2")}
    pick = SESSION.next_target(goals, states, CLOCK)
    assert (pick.target_id, pick.mode) == ("t2", "teach")


def test_a_move_on_choice_blocks_nothing() -> None:
    goals = lesson(2, t2={"needs": ["t1"]})
    left = POLICY.next_move(goals[0], drive(POLICY, goals[0]).state, Evidence.move_on(), CLOCK)
    assert left.state.status == "skipped" and left.state.flagged("moved_on")
    pick = SESSION.next_target(goals, {"t1": left.state, "t2": TargetState("t2")}, CLOCK)
    assert (pick.target_id, pick.mode) == ("t2", "teach")


# -- retrieval ------------------------------------------------------------------------------


def test_retrieval_comes_after_the_configured_spacing_and_reuses_the_target_check() -> None:
    goals = lesson(SPACING + 2)
    states = {"t1": ended("t1", "assisted", 10.0)}
    for k in range(2, SPACING + 1):
        states[f"t{k}"] = ended(f"t{k}", "mastered", 10.0 * k)
    assert SESSION.due_retrieval(goals, states) is None
    states[f"t{SPACING + 1}"] = ended(f"t{SPACING + 1}", "mastered", 100.0)
    assert SESSION.due_retrieval(goals, states) == "t1"
    pick = SESSION.next_target(goals, states, CLOCK)
    assert (pick.target_id, pick.mode) == ("t1", "retrieve")
    move = POLICY.next_move(goals[0], pick.states["t1"], None, CLOCK)
    # The target check, asked again live, in a new way.
    assert (move.check_id, move.card_inputs["purpose"]) == ("t1k", "retrieval")
    assert move.card_inputs["retry"] is True


def test_retrieval_takes_the_statuses_in_their_priority_and_each_target_once() -> None:
    goals = lesson(4)
    states = {"t1": ended("t1", "mastered", 10.0), "t2": ended("t2", "shown", 20.0),
              "t3": ended("t3", "mastered", 30.0), "t4": ended("t4", "mastered", 40.0)}
    assert DEFAULT.retrieval_statuses.index("shown") < DEFAULT.retrieval_statuses.index(
        "mastered")
    assert SESSION.due_retrieval(goals, states) == "t2"
    states["t2"] = ended("t2", "shown", 20.0, retrievals=("shown",))
    assert SESSION.due_retrieval(goals, states) == "t1"


def test_a_target_with_no_target_check_is_never_asked_again() -> None:
    later = lesson(SPACING + 1)[1:]
    goals = [di("t2"), *later]
    states = {goal.id: ended(goal.id, "mastered", 20.0 + n) for n, goal in enumerate(later)}
    states["t2"] = TargetState("t2", status="shown", stage="done", started_at=5.0,
                               closed_at=10.0)
    assert SESSION.due_retrieval(goals, states) is None


def test_retrieval_waits_while_the_session_is_short() -> None:
    goals = lesson(4)
    states = {"t1": ended("t1", "assisted", 10.0), "t2": ended("t2", "mastered", 20.0),
              "t3": ended("t3", "mastered", 30.0), "t4": TargetState("t4")}
    roomy = SESSION.next_target(goals, states, Clock(40.0, 3600.0))
    assert roomy.mode == "retrieve"
    tight = Clock(40.0, 40.0 + DEFAULT.recap_reserve_seconds + 1)
    assert SESSION.next_target(goals, states, tight).mode != "retrieve"


# -- the estimate and short sessions ----------------------------------------------------------


def test_the_estimate_counts_chunks_to_teach_instances_to_show_and_askings_to_come() -> None:
    goal = di("t1")
    fresh = SESSION.estimate(goal, TargetState("t1"))
    # Two chunks taught, and two askings: t1c2k, its chart going up with it, and the
    # target check on its own case. A practice case is put up as its check is asked.
    assert fresh == 2 * SECONDS["explain"] + 2 * SECONDS["chunk"]
    credited = POLICY.credit(goal, None, [shown("t1c2k.1"), shown("t1c2k.2")])
    assert SESSION.estimate(goal, credited) == SECONDS["explain"] + SECONDS["chunk"]
    expert = TargetState("t1", status="in_progress", flags=("expert",))
    assert SESSION.estimate(goal, expert) == SECONDS["chunk"]
    assert SESSION.estimate(goal, ended("t1", "mastered", 1.0)) == 0
    # A task is an asking per item; a brief target only its teaching.
    assert SESSION.estimate(di("t10"), TargetState("t10")) == SECONDS["chunk"]
    assert SESSION.estimate(di("t2"), TargetState("t2")) == 3 * SECONDS["explain"]


def test_a_short_session_teaches_fewer_targets_fully_and_carries_the_rest_over() -> None:
    goals = lesson(4)
    states = {goal.id: TargetState(goal.id) for goal in goals}
    one = SESSION.estimate(goals[0], states["t1"], Prefs())
    clock = Clock(0.0, DEFAULT.recap_reserve_seconds + 2 * one + 1)
    short = SESSION.plan(goals, states, clock)
    assert short.teach == ("t1", "t2") and short.carry_over == ("t3", "t4") and short.short
    roomy = SESSION.plan(goals, states, CLOCK)
    assert roomy.teach == ("t1", "t2", "t3", "t4") and not roomy.short


def test_optional_targets_give_way_before_core_ones_and_dependants_follow_their_needs() -> None:
    goals = lesson(4, t1={"priority": "optional"}, t3={"needs": ["t2"]}, t4={"needs": ["t1"]})
    states = {goal.id: TargetState(goal.id) for goal in goals}
    one = SESSION.estimate(goals[0], states["t1"], Prefs())
    short = SESSION.plan(goals, states, Clock(0.0, DEFAULT.recap_reserve_seconds + 2 * one))
    assert short.teach == ("t2", "t3") and short.carry_over == ("t1", "t4")


def test_a_target_already_started_is_always_finished() -> None:
    goals = lesson(2)
    states = {"t1": TargetState("t1"), "t2": drive(POLICY, goals[1]).state}
    short = SESSION.plan(goals, states, Clock(0.0, 1.0))
    assert short.teach == ("t2",) and short.carry_over == ("t1",)


def test_the_session_ends_with_carried_over_targets_flagged_and_unchanged() -> None:
    goals = lesson(3)
    states = {"t1": ended("t1", "mastered", 10.0), "t2": TargetState("t2"),
              "t3": TargetState("t3")}
    pick = SESSION.next_target(goals, states, Clock(3000.0, 3000.0))
    assert pick.target_id is None and pick.mode == "end"
    assert set(pick.states) == {"t2", "t3"}
    assert all(state.flagged("carried_over") and state.status == "unseen"
               for state in pick.states.values())


# -- whole lessons ---------------------------------------------------------------------------


def test_a_lesson_runs_end_to_end_with_retrieval_interleaved() -> None:
    goals = lesson(SPACING + 2)
    states = {goal.id: TargetState(goal.id) for goal in goals}
    clock = Clock(0.0, 3600.0)
    order = []
    for _ in range(50):
        pick = SESSION.next_target(goals, states, clock)
        states.update(pick.states)
        if pick.mode == "end":
            break
        goal = next(goal for goal in goals if goal.id == pick.target_id)
        order.append((pick.mode, goal.id))
        # The first target needs help at its chunk; everything else is right first time.
        helped = goal.id == "t1" and pick.mode == "teach"
        states[goal.id] = finish(goal, states[goal.id], clock, blank if helped else correct)
        clock = Clock(clock.elapsed + 60.0, clock.stop)
    assert order[: SPACING + 1] == [("teach", f"t{k}") for k in range(1, SPACING + 2)]
    assert ("retrieve", "t1") in order
    assert all(states[goal.id].done for goal in goals)


def test_describe_image_runs_whole_and_ends_every_target() -> None:
    goals = list(plan("describe-image").targets)
    states: dict[str, TargetState] = {}
    clock = Clock(0.0, 3600.0)
    for _ in range(30):
        pick = SESSION.next_target(goals, states, clock)
        states.update(pick.states)
        if pick.mode == "end":
            break
        goal = next(goal for goal in goals if goal.id == pick.target_id)
        move = drive(POLICY, goal, states.get(goal.id), clock=clock)
        while not move.state.done:
            if move.check_id == "T1":
                move = POLICY.next_move(goal, move.state, Evidence.task("T1", "assisted"), clock)
            else:
                move = answer(POLICY, goal, move, correct(), clock=clock)
            move = deliver(POLICY, goal, move, clock=clock)
        states[goal.id] = move.state
        clock = Clock(clock.elapsed + 120.0, clock.stop)
    assert {g.id: states[g.id].status for g in goals} == {
        "t1": "mastered", "t2": "taught", "t3": "mastered", "t4": "mastered",
        "t10": "assisted",
    }


# -- the planned pace (lesson.pace) ----------------------------------------------------------


def test_a_lesson_is_planned_for_base_minutes_or_what_its_document_needs() -> None:
    """TCY #1 (owner, 12 Nov 2026): a lesson is planned for lesson.pace.baseMinutes; a
    document that needs more is planned longer, never cut to fit."""
    from tutor_agent.limits import LESSON

    base = float(LESSON["pace"]["baseMinutes"]) * 60
    assert DEFAULT.base_seconds == base
    small = lesson(2)
    assert SESSION.planned_seconds(small) == base
    big = lesson(60)
    teaching = sum(SESSION.estimate(goal, TargetState(goal.id)) for goal in big)
    assert teaching + DEFAULT.recap_reserve_seconds > base
    assert SESSION.planned_seconds(big) == teaching + DEFAULT.recap_reserve_seconds


def test_a_lesson_is_behind_its_pace_when_its_time_and_teaching_left_run_past_the_plan() -> None:
    goals = lesson(3)
    planned = SESSION.planned_seconds(goals)
    states: dict[str, TargetState] = {}
    left = sum(SESSION.estimate(goal, TargetState(goal.id)) for goal in goals)
    on_time = planned - left - DEFAULT.recap_reserve_seconds
    assert not SESSION.behind(goals, states, 0.0, planned)
    assert not SESSION.behind(goals, states, on_time, planned)
    assert SESSION.behind(goals, states, on_time + 1, planned)
    # Teaching done counts: with every target ended, nothing is left to fall behind on.
    done = {goal.id: ended(goal.id, "mastered", 100.0) for goal in goals}
    assert not SESSION.behind(goals, done, planned - DEFAULT.recap_reserve_seconds, planned)
