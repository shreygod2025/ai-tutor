"""The turn journal's writer: whole text, batches, retries under the same keys, a bounded
buffer, a refusal that stops it, and a close that never holds the session up."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from tutor_agent.limits import MATERIALS, SESSION
from tutor_agent.turn_journal import (
    JournalRefused,
    TurnJournal,
    journal_conversation_item,
    journal_tap,
)

JOURNAL = SESSION["journal"]
AT = datetime(2026, 11, 3, 10, 0, tzinfo=UTC)
LONG = "I think the reader pauses at the comma because the clause ends there. " * 60


class Web:
    """The internal route as the writer sees it: it stores rows by key and can fail."""

    def __init__(self, failures: int = 0, refuse: int | None = None) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.stored: dict[tuple[int, int], dict[str, Any]] = {}
        self.failures = failures
        self.refuse = refuse
        self.gate: asyncio.Event | None = None

    async def __call__(self, body: dict[str, Any]) -> dict[str, Any]:
        self.bodies.append(json.loads(json.dumps(body)))
        if self.gate is not None:
            await self.gate.wait()
        if self.refuse is not None:
            raise JournalRefused(self.refuse)
        if self.failures:
            self.failures -= 1
            raise OSError("connection reset")
        accepted = duplicates = 0
        for row in body["turns"]:
            key = (row["turnId"], row["seq"])
            if key in self.stored:
                duplicates += 1
            else:
                self.stored[key] = row
                accepted += 1
        return {"accepted": accepted, "duplicates": duplicates, "conflicts": []}


def journal(web: Web, lease: int = 1) -> TurnJournal:
    return TurnJournal(
        session_id="s1", tenant_id="t1", transport=web, lease_generation=lease, now=lambda: AT
    )


def test_rows_go_out_whole_numbered_by_turn_and_lease(monkeypatch) -> None:
    monkeypatch.setitem(JOURNAL, "flushSeconds", 0.01)

    async def run() -> Web:
        web = Web()
        writer = journal(web, lease=3)
        writer.tutor("Hello Asha. Have you tried Read Aloud?", kind="scripted")
        writer.learner(LONG, kind="said", beat="grade", target_id="s1", stage="check")
        writer.tutor(
            "Yes [[k1]]. What else?", kind="generated", heard="Yes.", spoken=True,
            interrupted=True, verdict="partial", action="elicit", latency_ms={"queueWait": 3.0},
        )
        writer.tutor("Here is the next idea.", kind="generated", heard="Here is the next idea.")
        writer.learner("hello", kind="said")
        writer.learner("are you there", kind="said")
        writer.tutor("Pinned.", kind="generated", turn=40)
        await writer.close()
        return web

    web = asyncio.run(run())
    base = 2 * int(JOURNAL["turnIdsPerLease"])
    rows = [row for body in web.bodies for row in body["turns"]][1:]
    # A learner turn and its answer share a turn; the tutor's next step is a turn of its own.
    assert [(row["turnId"], row["seq"], row["role"], row["kind"]) for row in rows] == [
        (base + 2, 0, "learner", "said"),
        (base + 2, 1, "tutor", "generated"),
        (base + 3, 0, "tutor", "generated"),
        (base + 4, 0, "learner", "said"),
        (base + 5, 0, "learner", "said"),
        (base + 40, 0, "tutor", "generated"),
    ]
    assert rows[0]["text"] == LONG and rows[0]["spoken"] is True and rows[0]["stage"] == "check"
    assert rows[1]["heard"] == "Yes." and rows[1]["interrupted"] is True
    assert rows[1]["latencyMs"] == {"queueWait": 3.0} and rows[1]["action"] == "elicit"
    assert rows[0]["at"] == "2026-11-03T10:00:00.000+00:00"
    assert all(body["tenantId"] == "t1" for body in web.bodies)


def test_words_postgres_cannot_keep_never_stop_the_rows_behind_them(monkeypatch, caplog) -> None:
    """A typed line with a NUL, or half of an emoji a client cut, is kept as Postgres can
    keep it; a row that cannot be written as JSON at all is dropped and counted, and the
    rows after it still go out."""
    monkeypatch.setitem(JOURNAL, "flushSeconds", 0.01)

    async def run() -> tuple[Web, TurnJournal]:
        web = Web()
        writer = journal(web)
        writer.learner("half an emoji \ud83d", kind="typed")
        writer.learner("a NUL\x00 inside", kind="typed")
        writer.tutor("Measured.", kind="generated", latency_ms={"decided": object()})
        writer.learner("still journalled", kind="said")
        await writer.close()
        return web, writer

    with caplog.at_level(logging.ERROR, logger="tutor-agent"):
        web, writer = asyncio.run(run())
    texts = [row["text"] for row in web.stored.values()]
    assert texts == ["half an emoji �", "a NUL inside", "still journalled"]
    assert all("\x00" not in json.dumps(body) for body in web.bodies)
    assert writer.stats.dropped == 1 and writer.stats.unsent_at_close == 0
    assert "journal row not encodable dropped" in caplog.text


def test_adding_a_row_never_waits_for_the_web_app(monkeypatch) -> None:
    monkeypatch.setitem(JOURNAL, "flushSeconds", 0.0)

    async def run() -> tuple[Web, int]:
        web = Web()
        web.gate = asyncio.Event()  # the web app hangs
        writer = journal(web)
        writer.learner("first", kind="said")
        await asyncio.sleep(0.01)  # the writer is now stuck in its post
        loop = asyncio.get_running_loop()
        started = loop.time()
        for n in range(2, 40):
            writer.learner(f"answer {n}", kind="typed")
        added_in = loop.time() - started
        web.gate.set()
        await writer.close()
        return web, round(added_in * 1000)

    web, added_ms = asyncio.run(run())
    assert added_ms < 50
    assert len(web.stored) == 39


def test_a_failed_post_is_sent_again_with_the_same_keys(monkeypatch, caplog) -> None:
    monkeypatch.setitem(JOURNAL, "flushSeconds", 0.0)
    monkeypatch.setitem(JOURNAL, "retrySeconds", 0.01)
    caplog.set_level(logging.WARNING, logger="tutor-agent")

    async def run() -> tuple[Web, TurnJournal]:
        web = Web(failures=2)
        writer = journal(web)
        writer.learner("the comma", kind="said")
        writer.tutor("Right.", kind="generated", heard="Right.")
        await asyncio.sleep(0.2)
        await writer.close()
        return web, writer

    web, writer = asyncio.run(run())
    assert len(web.bodies) == 3
    assert web.bodies[0] == web.bodies[1] == web.bodies[2]
    assert len(web.stored) == 2 and writer.stats.failures == 2 and writer.stats.sent == 2
    assert sum("journal post failed" in r.getMessage() for r in caplog.records) == 2


def test_a_refusal_stops_the_journal_and_is_logged(monkeypatch, caplog) -> None:
    monkeypatch.setitem(JOURNAL, "flushSeconds", 0.0)
    caplog.set_level(logging.ERROR, logger="tutor-agent")

    async def run() -> tuple[Web, TurnJournal]:
        web = Web(refuse=404)
        writer = journal(web)
        writer.learner("hello", kind="said")
        await asyncio.sleep(0.05)
        writer.learner("anyone?", kind="said")  # ignored: the session is gone
        await writer.close()
        return web, writer

    web, writer = asyncio.run(run())
    assert len(web.bodies) == 1
    assert writer.stats.refused == 404 and writer.stats.dropped == 1
    assert any("journal refused" in r.getMessage() for r in caplog.records)


def test_the_buffer_is_bounded_and_what_it_drops_is_counted(monkeypatch, caplog) -> None:
    monkeypatch.setitem(JOURNAL, "maxBufferedTurns", 5)
    monkeypatch.setitem(JOURNAL, "closeSeconds", 0.05)
    caplog.set_level(logging.ERROR, logger="tutor-agent")

    async def run() -> TurnJournal:
        web = Web()
        web.gate = asyncio.Event()  # never opens
        writer = journal(web)
        for n in range(9):
            writer.learner(f"words {n}", kind="said")
        await writer.close()
        return writer

    writer = asyncio.run(run())
    assert writer.stats.dropped == 4
    assert writer.stats.unsent_at_close == 5
    assert sum("journal full" in r.getMessage() for r in caplog.records) == 1
    assert any("unsent" in r.getMessage() for r in caplog.records)


def test_close_never_holds_the_session_past_its_bound(monkeypatch) -> None:
    monkeypatch.setitem(JOURNAL, "closeSeconds", 0.05)

    async def run() -> float:
        web = Web()
        web.gate = asyncio.Event()
        writer = journal(web)
        writer.learner("words", kind="said")
        loop = asyncio.get_running_loop()
        started = loop.time()
        await writer.close()
        return loop.time() - started

    assert asyncio.run(run()) < 1.0


def test_batches_keep_to_the_row_count_and_the_body_cap(monkeypatch) -> None:
    monkeypatch.setitem(JOURNAL, "flushSeconds", 0.0)
    monkeypatch.setitem(MATERIALS, "maxJsonBytes", 3000)

    async def run() -> tuple[Web, TurnJournal]:
        web = Web()
        writer = journal(web)
        for n in range(int(JOURNAL["maxBatchTurns"]) + 3):
            writer.learner(f"short answer {n}", kind="said")
        writer.learner("x" * 1200, kind="typed")
        writer.learner("y" * 1200, kind="typed")
        writer.learner("z" * 5000, kind="typed")  # can never fit: dropped and counted
        await writer.close()
        return web, writer

    web, writer = asyncio.run(run())
    assert all(len(body["turns"]) <= int(JOURNAL["maxBatchTurns"]) for body in web.bodies)
    assert all(len(json.dumps(body).encode()) <= 3000 for body in web.bodies)
    assert len(web.stored) == int(JOURNAL["maxBatchTurns"]) + 5
    assert writer.stats.dropped == 1


def test_the_session_journals_conversation_items_and_taps(monkeypatch) -> None:
    monkeypatch.setitem(JOURNAL, "flushSeconds", 0.0)
    assessment = SimpleNamespace(verdict="incorrect")
    decision = SimpleNamespace(action="hint")
    owner = SimpleNamespace(
        kind="grade", segment_id="s2", task_phase="", assessment=assessment, decision=decision,
    )
    live = SimpleNamespace(
        engine=SimpleNamespace(turn_no=6, stage="check"), current=owner,
        generated_text="Not quite [[ask]]. Which word carries the stress?",
    )

    async def run() -> Web:
        web = Web()
        writer = journal(web)
        user = SimpleNamespace(role="user", id="typed:1", text_content="ignored")
        journal_conversation_item(writer, live, user, owner=owner, scripted=False, words="stress")
        cut = SimpleNamespace(role="assistant", text_content="Not quite.", interrupted=True)
        journal_conversation_item(
            writer, live, cut, owner=owner, scripted=False, latency_ms={"decidedToHeard": 900.0}
        )
        replay = SimpleNamespace(
            role="assistant", text_content="Say that again.", interrupted=False
        )
        journal_conversation_item(writer, live, replay, owner=owner, scripted=True)
        journal_tap(SimpleNamespace(turn_journal=writer, live_lesson=live), "I'm confused.")
        await writer.close()
        return web

    rows = [row for body in asyncio.run(run()).bodies for row in body["turns"]]
    assert [(r["role"], r["kind"], r["text"]) for r in rows] == [
        ("learner", "typed", "stress"),
        ("tutor", "generated", "Not quite [[ask]]. Which word carries the stress?"),
        ("tutor", "scripted", "Say that again."),
        ("learner", "tapped", "I'm confused."),
    ]
    assert rows[1]["heard"] == "Not quite." and rows[1]["interrupted"] is True
    assert rows[1]["verdict"] == "incorrect" and rows[1]["action"] == "hint"
    assert rows[1]["beat"] == "grade" and rows[1]["targetId"] == "s2"
    assert rows[1]["latencyMs"] == {"decidedToHeard": 900.0}
    assert rows[0]["spoken"] is False


@pytest.mark.parametrize("status", [400, 401, 404, 413])
def test_http_refusals_that_cannot_change_are_final(monkeypatch, status) -> None:
    from urllib.error import HTTPError

    from tutor_agent import turn_journal

    def fail(*_args, **_kwargs):
        raise HTTPError("http://web.invalid", status, "no", {}, None)

    monkeypatch.setattr(turn_journal, "urlopen", fail)
    post = turn_journal.http_transport(
        base_url="http://web.invalid", secret="s", session_id="00000000-0000-0000-0000-000000000000"
    )
    with pytest.raises(JournalRefused):
        asyncio.run(post({"tenantId": "t", "turns": []}))


def test_http_failures_that_may_pass_are_retried(monkeypatch) -> None:
    from urllib.error import HTTPError

    from tutor_agent import turn_journal

    def fail(*_args, **_kwargs):
        raise HTTPError("http://web.invalid", 503, "busy", {}, None)

    monkeypatch.setattr(turn_journal, "urlopen", fail)
    post = turn_journal.http_transport(base_url="http://web.invalid", secret="s", session_id="x")
    with pytest.raises(HTTPError):
        asyncio.run(post({"tenantId": "t", "turns": []}))
