"""Session policy: which target the Lesson Engine takes next, given the time left.

- A target already started is finished first.
- Short session: the targets still to teach are estimated from what each has left
  (``moveSeconds``: ``explain`` per chunk still to teach, ``example`` per instance still to
  show, ``chunk`` per asking still to come: a chunk's check or its guided go, the
  document's question, a task item, the target check). When they do not all fit in the
  time before the recap reserve (``lesson.pace.recapReserveSeconds``), fewer targets are
  taught fully, never all of them thinly: core targets in lesson order while they fit
  and their prerequisites are taught, then optional ones; the rest are carried over with
  their state (flag ``carried_over``) for the next session.
- Retrieval: an earlier target that ended ``assisted``, ``shown`` or ``mastered``
  (``retrieval.statuses``, in that priority) is asked its target check again once
  ``spacingTargets`` later targets have ended after it, at most ``perTarget`` times, and
  only when the time left has room for it beyond the targets still to teach. A target
  with no target check, or one the learner moved on from, is not asked again.
- Nothing blocks: every status satisfies the ``needs`` of what follows, and a skipped
  target (the learner moved on, or a short session carried it over) blocks nothing.
- Planned pace (``lesson.pace``): a lesson is planned for ``baseMinutes``, or for the
  whole plan's estimate with the recap's time when the document needs more
  (``planned_seconds``); it is behind its pace while the time gone and the teaching still
  to come would run past that (``behind``). Nothing is dropped for it: the cards tighten.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from tutor_agent.lesson.pedagogy.checks import ChecksPolicy, all_met
from tutor_agent.lesson.pedagogy.config import DEFAULT, PolicyConfig
from tutor_agent.lesson.pedagogy.state import TargetState
from tutor_agent.lesson.pedagogy.target import TargetView, question_by_id, task_by_id
from tutor_agent.lesson.pedagogy.teaching import GUIDE_SUFFIX, Clock, Prefs

PICK_MODES = ("teach", "retrieve", "end")


@dataclass(frozen=True, slots=True)
class SessionPlan:
    """The targets still to teach that fit the time, and those carried over."""

    teach: tuple[str, ...]
    carry_over: tuple[str, ...]

    @property
    def short(self) -> bool:
        return bool(self.carry_over)


@dataclass(frozen=True, slots=True)
class Pick:
    """The Lesson Engine's next target: taught, asked again (retrieval), or none left.
    ``states`` are the states this choice changed; the engine stores them."""

    target_id: str | None
    mode: str
    plan: SessionPlan
    states: Mapping[str, TargetState] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.mode not in PICK_MODES:
            raise ValueError(f"unknown pick mode: {self.mode}")


class SessionPolicy:
    def __init__(self, config: PolicyConfig = DEFAULT) -> None:
        self.config = config
        self.checks = ChecksPolicy(config)

    def estimate(self, target: TargetView, state: TargetState, prefs: Prefs = Prefs()) -> float:
        """Seconds the rest of ``target`` will take, from the moves it has left: each chunk
        still to teach, each instance still to show and each asking still to come. An
        expert passes over the chunks; a chunk the learner showed is not taught."""
        if state.done:
            return 0.0
        seconds = self.config.move_seconds
        teach = examples = asks = 0
        if not state.flagged("expert"):
            for chunk in target.chunks:
                record = state.chunk(chunk.id)
                status = record.status if record is not None else "unseen"
                placed = [
                    q for q in self.checks.placed(target, chunk.id)
                    if state.check(q.id) is None and q.id != chunk.checked_by
                ]
                asks += len(placed)
                if (record is not None and record.settled) or (
                    status == "unseen" and all_met(chunk, record)
                ):
                    continue
                if status == "unseen":
                    teach += 1
                examples += sum(1 for e in chunk.examples if e.id not in state.delivered)
                checked = chunk.check is not None or (
                    bool(chunk.checked_by) and state.check(chunk.checked_by) is None
                    and question_by_id(target, chunk.checked_by) is not None
                )
                guided = self.checks.guides(target, chunk) and (
                    f"{chunk.id}{GUIDE_SUFFIX}" not in state.delivered
                )
                asks += int(checked or guided)
        for ident in self.checks.left(target, state):
            task = task_by_id(target, ident)
            asks += max(1, len(task.items)) if task is not None else 1
        return (
            teach * seconds["explain"] + examples * seconds["example"]
            + asks * seconds["chunk"]
        )

    def planned_seconds(
        self, targets: Sequence[TargetView], prefs: Prefs = Prefs(),
    ) -> float:
        """The length the lesson is planned for: ``lesson.pace.baseMinutes``, or the whole
        plan's teaching estimate with the recap's time when the document needs more. Read
        once, at the start: nothing is dropped to fit it."""
        teaching = sum(self.estimate(target, TargetState(target.id), prefs) for target in targets)
        return max(self.config.base_seconds, teaching + self.config.recap_reserve_seconds)

    def behind(
        self,
        targets: Sequence[TargetView],
        states: Mapping[str, TargetState],
        elapsed: float,
        planned: float,
        prefs: Prefs = Prefs(),
    ) -> bool:
        """Whether the lesson runs behind its planned pace: the time gone, the teaching
        still to come (``estimate``) and the recap's time run past ``planned``."""
        left = sum(
            self.estimate(target, self._state(states, target), prefs) for target in targets
        )
        return elapsed + left + self.config.recap_reserve_seconds > planned

    def plan(
        self,
        targets: Sequence[TargetView],
        states: Mapping[str, TargetState],
        clock: Clock,
        prefs: Prefs = Prefs(),
    ) -> SessionPlan:
        """Which of the targets not yet done fit the time left, taught fully."""
        budget = clock.remaining(self.config.recap_reserve_seconds)
        open_targets = [
            target for target in targets if not self._state(states, target).done
        ]
        kept: list[str] = []
        for target in open_targets:
            if self._state(states, target).status == "in_progress":
                kept.append(target.id)
                budget -= self.estimate(target, self._state(states, target), prefs)
        known = {other.id for other in targets}
        for priority in ("core", "optional"):
            for target in open_targets:
                state = self._state(states, target)
                if target.id in kept or target.priority != priority:
                    continue
                ready = all(
                    need in kept or (need in states and states[need].done) or need not in known
                    for need in target.needs
                )
                cost = self.estimate(target, state, prefs)
                if ready and cost <= budget:
                    kept.append(target.id)
                    budget -= cost
        teach = tuple(target.id for target in open_targets if target.id in kept)
        carry = tuple(target.id for target in open_targets if target.id not in kept)
        return SessionPlan(teach, carry)

    def next_target(
        self,
        targets: Sequence[TargetView],
        states: Mapping[str, TargetState],
        clock: Clock,
        prefs: Prefs = Prefs(),
    ) -> Pick:
        """The target to take now, at a boundary between targets."""
        plan = self.plan(targets, states, clock, prefs)
        for target in targets:
            state = self._state(states, target)
            if state.stage == "retrieval" and state.status != "unseen":
                return Pick(target.id, "retrieve", plan)
            if state.status == "in_progress" and not state.done:
                return Pick(target.id, "teach", plan)
        due = self.due_retrieval(targets, states, prefs)
        if due is not None and not plan.short:
            planned = sum(
                self.estimate(target, self._state(states, target), prefs)
                for target in targets if target.id in plan.teach
            )
            room = clock.remaining(self.config.recap_reserve_seconds) - planned
            if room >= self.config.move_seconds["chunk"]:
                state = replace(states[due], stage="retrieval", check_id="", chunk_id="",
                                pending="")
                return Pick(due, "retrieve", plan, {due: state})
        changed: dict[str, TargetState] = {}
        for target in targets:
            if target.id not in plan.teach:
                continue
            state = self._state({**states, **changed}, target)
            if state.status != "unseen":
                continue
            return Pick(target.id, "teach", plan, changed)
        for target_id in plan.carry_over:
            state = {**states, **changed}.get(target_id, TargetState(target_id))
            if not state.done:
                changed[target_id] = state.with_flags("carried_over")
        return Pick(None, "end", plan, changed)

    def due_retrieval(
        self,
        targets: Sequence[TargetView],
        states: Mapping[str, TargetState],
        prefs: Prefs = Prefs(),
    ) -> str | None:
        """The earlier target due to be asked its target check again, or None."""
        order = {target.id: n for n, target in enumerate(targets)}
        ended = [
            (state.closed_at, order[target_id], target_id)
            for target_id, state in states.items()
            if target_id in order and state.done and state.started_at >= 0
        ]
        for status in self.config.retrieval_statuses:
            due = []
            for target in targets:
                state = self._state(states, target)
                if (
                    target.target_check is None or state.flagged("moved_on")
                    or not state.done or state.status != status or state.started_at < 0
                    or len(state.retrievals) >= self.config.retrieval_per_target
                ):
                    continue
                mark = (state.closed_at, order[target.id])
                later = sum(1 for at, n, _ in ended if (at, n) > mark)
                if later >= self.config.retrieval_spacing:
                    due.append((mark, target.id))
            if due:
                return min(due)[1]
        return None

    @staticmethod
    def _state(states: Mapping[str, TargetState], target: TargetView) -> TargetState:
        return states.get(target.id) or TargetState(target.id)
