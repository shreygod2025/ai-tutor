"""The development-only observation log (ADR-041): off by default, bounded, key-free."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

from support import _target, blueprint, speak, to_check
from tutor_agent.dev_trace import (
    DevTrace,
    record_beat,
    record_blueprint,
    record_paragraphs,
)
from tutor_agent.envelopes import DevTrace as DevTraceEnvelope
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.source import from_sources
from tutor_agent.limits import DATACHANNEL, ENUMS
from tutor_agent.publish import EnvelopePublisher

SESSION_ID = "11111111-1111-1111-1111-111111111111"
TRACE = DATACHANNEL["devTrace"]
PAGE = (
    "Read Aloud Basics\n"
    "Astronomy is a multifaceted scientific discipline that rewards a steady reader.\n"
    "Practice\n"
    "Why does a steady pace score better than a fast one in this task today?\n"
)


class FakeParticipant:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def publish_data(self, data: bytes, *, reliable: bool = True, topic: str = "") -> None:
        self.sent.append(json.loads(data.decode("utf-8")))


def publisher() -> tuple[EnvelopePublisher, FakeParticipant]:
    participant = FakeParticipant()
    room = SimpleNamespace(local_participant=participant, name=f"t__sess_{SESSION_ID}")
    return EnvelopePublisher(room, SESSION_ID), participant


def lesson_source() -> Any:
    return from_sources([{"id": "page-1", "text": PAGE}], title="Read Aloud", locale="en")


async def settle(trace: DevTrace) -> None:
    while trace._tasks:
        await asyncio.gather(*list(trace._tasks))


def test_a_disabled_trace_records_and_sends_nothing():
    async def run() -> tuple[int, int]:
        sender, participant = publisher()
        trace = DevTrace(sender, enabled=False)
        record_paragraphs(trace, lesson_source())
        trace.open()
        await settle(trace)
        return len(trace.entries), len(participant.sent)

    assert asyncio.run(run()) == (0, 0)
    assert DevTrace().enabled is False  # the default a ClassroomState starts with


def test_extraction_recorded_before_the_join_reaches_the_browser_in_order_and_replays():
    async def run() -> list[dict[str, Any]]:
        sender, participant = publisher()
        trace = DevTrace(sender, enabled=True)
        source = lesson_source()
        record_paragraphs(trace, source)
        record_blueprint(trace, blueprint(), source, cache_hit=True)
        assert participant.sent == []  # nobody is in the room yet
        trace.open()
        await settle(trace)
        first = len(participant.sent)
        trace.replay()
        await settle(trace)
        assert len(participant.sent) == 2 * first
        return participant.sent[:first]

    sent = asyncio.run(run())
    assert [entry["sequence"] for entry in sent] == list(range(len(sent)))
    assert {entry["kind"] for entry in sent} == {"DEV_TRACE"}
    assert {entry["category"] for entry in sent} <= set(ENUMS["devTraceCategory"])
    for entry in sent:
        DevTraceEnvelope.model_validate(entry)
    paragraphs = [ref for entry in sent for ref in entry.get("refs", []) if ref["id"] == "P2"]
    assert paragraphs and "Astronomy is a multifaceted" in paragraphs[0]["text"]
    target = next(entry for entry in sent if entry["title"].startswith("Target s1"))
    assert [ref["id"] for ref in target["refs"]] == ["P1"]
    assert "served from cache" in next(e for e in sent if e["category"] == "plan")["detail"]


def test_no_answer_key_ever_enters_the_log():
    sender, _ = publisher()
    trace = DevTrace(sender, enabled=True)
    source = lesson_source()
    record_paragraphs(trace, source)
    # The first target's chunks ask nothing: it closes on the document's question, keyed.
    lesson = blueprint(targets=[_target("s1", "Not a race", check=False),
                                _target("s2", "Thought groups", chunks=3)])
    record_blueprint(trace, lesson, source, cache_hit=False)
    live = LiveLesson(
        lesson,
        state=SimpleNamespace(
            dev_trace=trace,
            speak_in=lambda locale: None,
            paused=False,
        ),
        learner_name="Rakesh",
        session_seconds=None,
        start_reply=lambda card: None,
        schedule=lambda coro: coro.close(),
        session_id="test",
    )
    to_check(live.engine)
    assert live.engine.pending_check == "s1q1"
    key = lesson.targets[0].document_questions[0].key
    live.user_turn("Because it is steadier.")  # a grade beat: the open question has a key
    logged = json.dumps(trace.entries)
    assert key.expected not in logged
    assert any(entry["title"].startswith("Beat grade") for entry in trace.entries)


def test_entries_are_cut_to_the_contract_and_the_log_is_a_ring():
    sender, _ = publisher()
    trace = DevTrace(sender, enabled=True)
    refs = [{"id": f"r{i}"} for i in range(int(TRACE["maxRefs"]) + 5)]
    trace.record("turn", "t" * 999, detail="d" * 9999, refs=refs)
    entry = trace.entries[0]
    assert len(entry["title"]) == TRACE["maxTitleChars"]
    assert len(entry["detail"]) == TRACE["maxDetailChars"]
    assert len(entry["refs"]) == TRACE["maxRefs"] and "more" in entry["refs"][-1]["label"]
    DevTraceEnvelope.model_validate({"sessionId": SESSION_ID, "syncEpochUs": "1", **entry})
    for index in range(int(TRACE["maxEntries"]) + 10):
        trace.record("board", f"note {index}")
    assert len(trace.entries) == TRACE["maxEntries"]
    assert trace.entries[-1]["sequence"] == int(TRACE["maxEntries"]) + 10


def test_the_same_entry_recorded_twice_is_one_observation():
    sender, _ = publisher()
    trace = DevTrace(sender, enabled=True)
    for _ in range(2):
        trace.record("turn", "Turn grounded in s1", detail="step s1", dedupe=True)
    assert [entry["category"] for entry in trace.entries] == ["turn"]


def test_a_beat_names_its_target_and_the_paragraphs_behind_it():
    sender, _ = publisher()
    trace = DevTrace(sender, enabled=True)
    record_paragraphs(trace, lesson_source())
    lesson = blueprint()
    live = LiveLesson(
        lesson,
        state=SimpleNamespace(dev_trace=trace),
        learner_name="Rakesh",
        session_seconds=None,
        start_reply=lambda card: None,
        schedule=lambda coro: coro.close(),
        session_id="test",
    )
    record_beat(trace, live.engine.opening(), lesson)
    beat = trace.entries[-1]
    assert beat["category"] == "turn" and "target s1" in beat["title"]
    assert beat["refs"][0]["id"] == "P1" and beat["refs"][0]["text"] == "Read Aloud Basics"
    assert "may reveal: s1b1" in beat["detail"]


def test_a_v3_beat_is_traced_by_the_example_it_shows_and_the_check_it_asks():
    """A beat that puts a chunk's example up and hands over on its check, written live: the
    trace names both, as it names the point a beat explains."""
    sender, _ = publisher()
    trace = DevTrace(sender, enabled=True)
    lesson = blueprint()
    engine = LessonEngine(lesson)
    beat = engine.opening()
    while beat.then is None or not beat.then.asks:
        beat = speak(engine, beat).next_beat
    record_beat(trace, beat, lesson)
    detail = trace.entries[-1]["detail"]
    assert 'example s1x1 (passage): "Astronomy is a multifaceted scientific discipline"' in detail
    assert (
        "checks s1c2k (check), written live: They say what matters most in Not a race" in detail
    )


def test_a_v3_plan_is_traced_by_its_chunks_checks_and_tasks_never_a_task_s_answer():
    from test_blueprint_v3 import fixture

    plan, source = fixture("describe-image")
    sender, _ = publisher()
    trace = DevTrace(sender, enabled=True)
    record_blueprint(trace, plan, source, cache_hit=False)
    titles = [entry["title"] for entry in trace.entries]
    assert [t for t in titles if t.startswith("Target ")] == [
        f"Target {target.id}: {target.display_title or target.capability}"
        for target in plan.targets
    ]
    t1 = next(entry for entry in trace.entries if entry["title"].startswith("Target t1:"))
    assert "chunk t1c2" in t1["detail"] and "check t1c2k (apply)" in t1["detail"]
    assert "worked on case t1c2kc (picture): M1" in t1["detail"]
    assert "target check t1k" in t1["detail"]
    assert "worked on the learner's own words" in t1["detail"]
    # A task is named, never written out: its model answer is in the trace only as the
    # document's own blocks it cites, as every paragraph is.
    details = " ".join(str(entry.get("detail") or "") for entry in trace.entries)
    for task in plan.tasks():
        assert f"task {task.id} ({task.kind})" in details
        if task.model_response:
            assert task.model_response[:60] not in details
