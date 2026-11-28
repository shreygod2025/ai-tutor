"""The per-learner record at the worker: what a fresh lesson carries in from it, and the
field the session record gains for it, both only while ``lesson.pedagogy.learnerRecord``
is true."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from support import _target, plan_of
from tutor_agent.launch import parse_dispatch_handoff
from tutor_agent.lesson import learner_record
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.pedagogy import CheckRecord, ChunkRecord, TargetState, TargetStates
from tutor_agent.limits import LESSON, MATERIALS, SESSION

PLAN = "pte-read-aloud"


def _engine() -> LessonEngine:
    targets = [_target(f"s{n}", f"Part {n}") for n in range(1, 6)]
    return LessonEngine(plan_of(targets), clock=lambda: 100.0)


def _saved() -> dict[str, Any]:
    """The record of a lesson that ended part-way: s1 mastered on its document question,
    s2 open on its second chunk's check after a rephrase, s3 never reached and carried
    over, s4 assisted on that check (its answer completed) and carried over, s5 shown on
    its question and done, and a target this plan no longer has."""
    states = {
        "s1": TargetState(
            "s1", status="mastered", stage="done",
            chunks={"s1c1": ChunkRecord("s1c1", "taught"),
                    "s1c2": ChunkRecord("s1c2", "passed", met=("s1c2k.1",), attempts=1,
                                        result="independent")},
            checks=(CheckRecord("s1c2k", attempts=1, result="independent"),
                    CheckRecord("s1q1", attempts=1, result="independent")),
            delivered=("s1c1", "s1c2", "s1x1"), decided_by="s1q1",
            started_at=5.0, closed_at=80.0,
        ),
        "s2": TargetState(
            "s2", status="in_progress", stage="chunks", check_id="s2c2k", chunk_id="s2c2",
            delivered=("s2c1", "s2c2", "s2x1"),
            chunks={"s2c1": ChunkRecord("s2c1", "taught"),
                    "s2c2": ChunkRecord("s2c2", "checking", attempts=1)},
            checks=(CheckRecord("s2c2k", attempts=1, misses=("off_topic",)),),
            started_at=90.0,
        ),
        "s3": TargetState("s3", flags=("carried_over",)),
        "s4": TargetState(
            "s4", status="assisted", stage="mastery",
            chunks={"s4c2": ChunkRecord("s4c2", "assisted", met=("s4c2k.1",), attempts=1,
                                        rung=1, result="assisted")},
            checks=(CheckRecord("s4c2k", attempts=1, help=("complete",), misses=("partial",),
                                result="assisted"),),
            remediation=("partial",), flags=("retrieve", "carried_over"), started_at=200.0,
        ),
        "s5": TargetState(
            "s5", status="shown", stage="done",
            checks=(CheckRecord("s5q1", attempts=1, help=("correct",),
                                misses=("misconception",), result="shown"),),
            remediation=("misconception",), decided_by="s5q1",
            started_at=300.0, closed_at=400.0,
        ),
        "gone": TargetState("gone", flags=("carried_over",)),
    }
    return {**TargetStates(states).to_json(), "planId": _engine().plan_id}


def _brain(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "tutor-agent.brain"]


# -- LessonEngine.carry_in ----------------------------------------------------------------


def test_a_fresh_lesson_carries_in_only_what_the_last_one_left_unfinished(caplog) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = _engine()
    before = engine.snapshot()
    saved = _saved()

    assert engine.carry_in(saved) == ["s2", "s3", "s4"]

    restored = TargetStates.from_json(saved).states
    # Done targets (mastered, shown) and a target the plan no longer has stay fresh.
    assert engine.states["s1"] == TargetState("s1")
    assert engine.states["s5"] == TargetState("s5")
    assert "gone" not in engine.states
    # An unfinished target comes in whole (open check, evidence, flags); only the previous
    # session's clock stays behind.
    assert engine.states["s2"] == replace(restored["s2"], started_at=-1.0)
    assert engine.states["s3"] == restored["s3"]
    assert engine.states["s4"] == replace(restored["s4"], started_at=-1.0)
    # Nothing but the target states changed.
    after = engine.snapshot()
    assert {k: v for k, v in after.items() if k != "targets"} == {
        k: v for k, v in before.items() if k != "targets"
    }
    lines = [line for line in _brain(caplog) if "event=carried_in" in line]
    assert len(lines) == 1 and "s2" in lines[0] and "s4" in lines[0]


def test_a_record_from_another_policy_version_carries_nothing_in(caplog) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = _engine()
    fresh = dict(engine.states)
    saved = {**_saved(), "policyVersion": "an.older.policy"}

    assert engine.carry_in(saved) == []
    assert engine.states == fresh
    assert sum("event=carried_in" in line for line in _brain(caplog)) == 1


def test_what_one_lesson_records_the_next_one_carries_in() -> None:
    first = _engine()
    first.carry_in(_saved())
    record = first.learner_record()

    second = _engine()
    # s1 and s5 were never taught in the first: they come in unseen, as they were left.
    assert second.carry_in(record["targets"]) == ["s1", "s2", "s3", "s4", "s5"]
    assert second.states == first.states
    assert second.states["s2"].check_id == "s2c2k"
    assert second.states["s2"].check("s2c2k").misses == ("off_topic",)


# -- the flag, at session start and at session end ----------------------------------------


class _Engine:
    def __init__(self) -> None:
        self.carried: list[dict[str, Any]] = []

    def carry_in(self, saved: dict[str, Any]) -> list[str]:
        self.carried.append(saved)
        return ["s2"]

    def learner_record(self) -> dict[str, Any]:
        return {"targets": {"policyVersion": "v", "targets": []},
                "preferences": {"teachFirst": False, "locale": "en"}}


def _handoff(record: dict[str, Any] | None) -> Any:
    root = next(p for p in Path(__file__).resolve().parents if (p / "AGENTS.md").is_file())
    launch = json.loads(
        (root / "apps/web/tests/fixtures/tcy-demo-handoff.json").read_text(encoding="utf-8")
    )
    body: dict[str, Any] = {
        "contractVersion": SESSION["launchContractVersion"],
        "sessionId": "00000000-0000-4000-8000-000000000001",
        "tenantId": "tcy-local",
        "studentId": launch["student"]["id"],
        "launch": launch,
    }
    if record is not None:
        body["learnerRecord"] = record
    return parse_dispatch_handoff(json.dumps(body))


@pytest.fixture
def record_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(LESSON["pedagogy"], "learnerRecord", True)


def test_the_learner_record_is_off_by_default() -> None:
    engine = _Engine()
    handoff = _handoff({"targets": _saved(), "preferences": {}})

    assert LESSON["pedagogy"]["learnerRecord"] is False
    assert learner_record.carry_in(engine, handoff) == []
    assert engine.carried == []
    assert learner_record.record_field(engine, PLAN) is None


def test_the_session_context_hands_the_record_to_the_engine(record_on) -> None:
    engine = _Engine()
    saved = _saved()
    handoff = _handoff({"targets": saved, "preferences": {"teachFirst": True}})

    assert handoff.learner_record is not None
    assert handoff.learner_record.preferences == {"teachFirst": True}
    assert learner_record.carry_in(engine, handoff) == ["s2"]
    assert engine.carried == [saved]
    # No record for this lesson, or none at all: nothing to carry in.
    assert learner_record.carry_in(engine, _handoff({"targets": None, "preferences": {}})) == []
    assert learner_record.carry_in(engine, _handoff(None)) == []
    assert len(engine.carried) == 1


def test_the_session_record_carries_the_lesson_under_its_plan_id(record_on, monkeypatch) -> None:
    engine = _Engine()
    field = learner_record.record_field(engine, PLAN)
    assert field == {"lessonPlanId": PLAN, **engine.learner_record()}
    # Past the web app's bounds the field is left out, never the record.
    assert learner_record.record_field(engine, "") is None
    too_long = "p" * (int(SESSION["blueprint"]["maxIdChars"]) + 1)
    assert learner_record.record_field(engine, too_long) is None
    big = "x" * int(MATERIALS["checkpoint"]["maxPayloadBytes"])
    monkeypatch.setattr(engine, "learner_record", lambda: {"targets": {"pad": big},
                                                           "preferences": {}})
    assert learner_record.record_field(engine, PLAN) is None

    # The field reaches the session-end callback's body as it is.
    sent: list[dict[str, Any]] = []

    class _Response:
        status = 204

        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    def fake_urlopen(request: Any, timeout: float) -> _Response:
        sent.append(json.loads(request.data.decode("utf-8")))
        return _Response()

    from tutor_agent import record_writer

    monkeypatch.setattr(record_writer, "urlopen", fake_urlopen)
    payload = {"sessionId": "00000000-0000-4000-8000-000000000001", "learnerRecord": field}
    asyncio.run(record_writer.post_session_record(
        SimpleNamespace(as_payload=lambda: payload), base_url="http://web", secret="s",
    ))
    assert sent == [payload]


def test_states_kept_under_another_plan_carry_nothing_in(caplog) -> None:
    # Review, 3 Nov: the record is kept under the topic, but target ids (t1) belong to one
    # compiled plan; after a re-plan, t1 is another target. States carry in only into the
    # plan they were taught from.
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = _engine()
    fresh = dict(engine.states)
    assert engine.carry_in({**_saved(), "planId": "a plan compiled before this one"}) == []
    assert engine.carry_in({k: v for k, v in _saved().items() if k != "planId"}) == []
    assert engine.states == fresh
    assert engine.learner_record()["targets"]["planId"] == engine.plan_id
