"""Shared helpers for the Pedagogical Engine's tests: the redesign's two plans, small
targets built for what the plans do not hold, the assessor's readings, and drivers that
report deliveries and answers the way the Lesson Engine does.

The plans are lane A's fixtures (``fixtures/plans/describe-image.v3.json`` and
``read-aloud.v3.json``) read through ``test_blueprint_v3.fixture``: Describe Image's t1
(a brief chunk, then "main features, not labels" with the bar chart M1 as its picture
and a check on it, then the target check), t2 (brief chunks only), t3 and t4 (checks on
the chart and on the learner's own words), t10 (the worked task T1); Read Aloud's t1
(brief only), t2 (made examples) and t3 (a pair example, a performance target check).
"""

from __future__ import annotations

from functools import cache
from typing import Any

from test_blueprint_v3 import fixture
from tutor_agent.lesson.blueprint import BlueprintV3, TargetV3
from tutor_agent.lesson.pedagogy import (
    Assessment,
    Clock,
    Credit,
    Evidence,
    Move,
    Prefs,
    TargetState,
    TeachingPolicy,
)

CLOCK = Clock(elapsed=10.0, stop=3600.0)


@cache
def plan(name: str) -> BlueprintV3:
    return fixture(name)[0]


def di(target_id: str) -> TargetV3:
    """A Describe Image target."""
    found = plan("describe-image").target(target_id)
    assert found is not None, target_id
    return found


def ra(target_id: str) -> TargetV3:
    """A Read Aloud target."""
    found = plan("read-aloud").target(target_id)
    assert found is not None, target_id
    return found


def built(ident: str = "q1", *, chunks: list[dict[str, Any]], questions=(), tasks=(),
          target_check: dict[str, Any] | None = None, **fields: Any) -> TargetV3:
    """A small target with what the fixtures do not hold: the document's own questions."""
    return TargetV3.model_validate({
        "id": ident, "kind": "know", "capability": "Use the idea.", "evidence": "Uses it.",
        "sources": [{"blockId": "P1", "role": "teach"}],
        "chunks": chunks, "documentQuestions": list(questions), "tasks": list(tasks),
        "targetCheck": target_check, **fields,
    })


def chunk(ident: str, *, check: bool = True, checked_by: str = "",
          examples: tuple[str, ...] = ()) -> dict[str, Any]:
    """A chunk of ``built``: one point, its check unless ``check`` is False."""
    body: dict[str, Any] = {
        "id": ident,
        "points": [{"id": f"{ident}p1", "text": "The idea, said plainly.", "cites": ["P1"]}],
        "material": {"blockIds": ["P1"], "text": "The idea as the document says it."},
        "examples": [
            {"id": example, "kind": "case", "text": "A case of it.", "cites": ["P1"]}
            for example in examples
        ],
        "checkedBy": checked_by,
    }
    if check:
        body["check"] = intent(f"{ident}k")
    return body


def case_chunk(ident: str) -> dict[str, Any]:
    """A chunk of ``built`` whose check works on a practice case of its own: taught first,
    its case put up after the teaching; it opens on the case only when the document sets
    its check to be tried first (``tried``)."""
    body = chunk(ident)
    body["check"] = {
        **intent(f"{ident}k", uses=f"{ident}kc"),
        "case": {"id": f"{ident}kc", "kind": "case", "text": "A case of the idea.",
                 "cites": ["P1"]},
    }
    return body


def tried(goal: TargetV3, *check_ids: str) -> TargetV3:
    """``goal`` with the named checks (every check worked on a case when none is named)
    marked as the document's own try-first questions (``target.TRY_FIRST``): each opens on
    its case before any teaching. The plan carries no such mark yet, so it is set on a
    copy."""
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST, has_case

    copy = goal.model_copy(deep=True)
    checks = [c.check for c in copy.chunks if c.check is not None]
    for check in checks:
        if check.id in check_ids or (not check_ids and has_case(check)):
            object.__setattr__(check, TRY_FIRST, True)
    return copy


def in_depth(goal: TargetV3, *chunk_ids: str) -> TargetV3:
    """``goal`` with the named chunks resting on a section taught in depth, as a plan's
    sections set them when it is read (``Chunk.said_in_passing``): taught whole, a move of
    their own, check or none. A target built outside a plan has no sections to go by."""
    copy = goal.model_copy(deep=True)
    for item in copy.chunks:
        if item.id in chunk_ids:
            item._stated = False
    return copy


def intent(ident: str, uses: str = "") -> dict[str, Any]:
    return {
        "id": ident, "intent": "They use the idea on a case.", "kind": "apply", "uses": uses,
        "criteria": [{"id": f"{ident}.1", "says": "Uses the idea.", "cites": ["P1"]},
                     {"id": f"{ident}.2", "says": "Says why it fits.", "cites": ["P1"]}],
    }


def question(ident: str, stage: str, *, chunk_id: str = "", keyed: bool = True) -> dict[str, Any]:
    return {
        "id": ident, "blockId": "P1", "prompt": f"The document asks {ident}.",
        "chunk": chunk_id, "stage": stage,
        "key": {"expected": "The document's answer.", "cites": ["P1"]} if keyed else None,
    }


# -- the assessor's readings ---------------------------------------------------------------


def correct(**changes: Any) -> Assessment:
    return Assessment("correct", "demonstrated", **changes)


def partial(missing: tuple[str, ...] = ()) -> Assessment:
    return Assessment("partial", "missing", missing_criteria=missing)


def blank() -> Assessment:
    return Assessment("incorrect", "non_answer", intent="dont_know")


def wrong(misconception: str = "") -> Assessment:
    return Assessment("incorrect", "misconception", misconception=misconception)


def form_miss() -> Assessment:
    return Assessment("incorrect", "form", form_slip="I walked there.")


def off_topic() -> Assessment:
    return Assessment("incorrect", "off_topic")


def asked() -> Assessment:
    """A question of their own in place of an answer."""
    return Assessment("question", "question", intent="question")


def shown(criterion: str, quote: str = "the highs and the lows", turn: int = 1) -> Credit:
    return Credit(criterion, quote, turn, "shown")


def claimed(criterion: str, quote: str = "I look for the main features", turn: int = 1) -> Credit:
    return Credit(criterion, quote, turn, "claimed")


# -- drivers -------------------------------------------------------------------------------


def deliver(policy: TeachingPolicy, goal: Any, move: Move, prefs: Prefs = Prefs(),
            clock: Clock = CLOCK) -> Move:
    """Report each delivery heard until a check is open or the target is done."""
    while move.state.pending and not move.state.done:
        move = policy.next_move(goal, move.state, Evidence.delivered(move.ref), clock, prefs)
    return move


def drive(policy: TeachingPolicy, goal: Any, state: TargetState | None = None,
          prefs: Prefs = Prefs(), clock: Clock = CLOCK) -> Move:
    """Start (or resume) the target and hear its deliveries up to the first check."""
    return deliver(policy, goal, policy.next_move(goal, state, None, clock, prefs), prefs, clock)


def answer(policy: TeachingPolicy, goal: Any, move: Move, assessment: Assessment,
           prefs: Prefs = Prefs(), clock: Clock = CLOCK) -> Move:
    """Answer the open check; the response's own move is returned, deliveries not heard."""
    assert move.check_id, f"no check open after {move.action}"
    return policy.next_move(goal, move.state, Evidence.answer(move.check_id, assessment),
                            clock, prefs)


def walk(policy: TeachingPolicy, goal: Any, state: TargetState | None = None, *,
         answers: tuple[Assessment, ...] = (), prefs: Prefs = Prefs(),
         task: str = "independent") -> list[Move]:
    """Every move of the target to its end: each delivery heard, each check answered by
    the next of ``answers`` (then right), each task finished with ``task``."""
    left = list(answers)
    moves = [policy.next_move(goal, state, None, CLOCK, prefs)]
    while not moves[-1].state.done:
        move = moves[-1]
        if move.state.pending:
            evidence = Evidence.delivered(move.ref)
        elif any(t.id == move.check_id for t in goal.tasks):
            evidence = Evidence.task(move.check_id, task)
        else:
            evidence = Evidence.answer(move.state.check_id, left.pop(0) if left else correct())
        moves.append(policy.next_move(goal, move.state, evidence, CLOCK, prefs))
        assert len(moves) < 200, "the target never ends"
    return moves


def heard(moves: list[Move]) -> list[tuple[str, str]]:
    """What the learner heard, move by move: (action, the chunk, example or check)."""
    return [(move.action, move.ref or move.check_id or "") for move in moves]
