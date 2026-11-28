"""The local stack load's own pieces: what a request to the web app is counted as, and the
learner every session plays.

workers/agent/.venv/Scripts/python.exe -m pytest eval/load/tests -q
"""

from __future__ import annotations

import json
from urllib.request import Request

from eval.load import stack

BASE = "http://web.test/api/internal/session/6d5f6c2e-0b1a-4c55-9b8e-0c2b7f3a9e10"


def _post(path: str, body: dict | None = None) -> Request:
    data = json.dumps(body).encode() if body is not None else None
    return Request(path, data=data, method="POST" if data else "GET")


def test_each_request_is_counted_by_what_it_does() -> None:
    assert stack.request_kind(_post(f"{BASE}/checkpoint")) == "checkpoint.read"
    for operation in ("claim", "join"):
        assert stack.request_kind(_post(f"{BASE}/checkpoint", {"operation": operation})) == (
            f"checkpoint.{operation}"
        )
    # A save carries the lesson; one without it only renews the lease.
    assert stack.request_kind(
        _post(f"{BASE}/checkpoint", {"operation": "save", "checkpoint": {"kind": "lesson"}})
    ) == "checkpoint.save"
    assert stack.request_kind(_post(f"{BASE}/checkpoint", {"operation": "save"})) == (
        "checkpoint.lease"
    )
    assert stack.request_kind(_post(f"{BASE}/turns", {"turns": []})) == "journal"
    assert stack.request_kind(_post(f"{BASE}/lesson", {"status": "ready"})) == "lesson.status"
    assert stack.request_kind(_post("http://web.test/api/internal/lessons/claim", {})) == (
        "lesson.claim"
    )
    assert stack.request_kind(
        _post("http://web.test/api/session/6d5f6c2e-0b1a-4c55-9b8e-0c2b7f3a9e10/end", {})
    ) == "record"


def test_the_learner_answers_each_turn_and_asks_again_and_pauses_now_and_then() -> None:
    steps = stack.script(12)
    said = [step for step in steps if step.do == "say"]
    assert len(said) == 12
    assert [step.do for step in steps].count("pause") == 2
    assert [step.do for step in steps].count("resume") == 2
    # "Say that again" comes right after an answer, while a graded question is open.
    again = [i for i, step in enumerate(said) if step.assessment == stack.AGAIN]
    assert again == [2, 8]
    assert all(said[i - 1].assessment is None for i in again)
    # Every turn waits for the tutor's floor: the learner never talks over a reply.
    assert all(step.when == "floor" for step in said)
