"""The worker tells the web whether an uploaded lesson compiled: "Start lesson" waits for it."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from tutor_agent.lesson import status
from tutor_agent.limits import LIMITS, SESSION


def test_the_status_url_is_the_internal_lesson_route_or_nothing():
    settings = SimpleNamespace(web_internal_url="https://web.internal/", worker_shared_secret="s")
    assert status.lesson_status_url(settings, "abc") == (
        "https://web.internal" + LIMITS["paths"]["sessionLesson"].replace("{sessionId}", "abc")
    )
    assert status.lesson_status_url(SimpleNamespace(web_internal_url=""), "abc") == ""


def test_ready_and_failed_are_posted_with_the_worker_secret(monkeypatch):
    sent: list[tuple[str, dict, dict]] = []

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def fake_urlopen(request, timeout):
        sent.append((request.full_url, dict(request.headers), json.loads(request.data)))
        return Response()

    monkeypatch.setattr(status, "urlopen", fake_urlopen)
    settings = SimpleNamespace(web_internal_url="https://web.internal", worker_shared_secret="s3")
    ok = asyncio.run(
        status.report_lesson_status(settings, session_id="sid", tenant_id="t", status="ready")
    )
    failed = asyncio.run(
        status.report_lesson_status(
            settings,
            session_id="sid",
            tenant_id="t",
            status="failed",
            error="x" * (int(SESSION["lessonStatus"]["maxErrorChars"]) + 50),
        )
    )
    assert ok and failed
    assert sent[0][1]["Authorization"] == "Bearer s3"
    assert sent[0][2] == {"tenantId": "t", "status": "ready"}
    assert sent[1][2]["status"] == "failed"
    assert len(sent[1][2]["error"]) == int(SESSION["lessonStatus"]["maxErrorChars"])


def test_a_status_that_cannot_be_reported_never_raises(monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("web down")

    monkeypatch.setattr(status, "urlopen", broken)
    settings = SimpleNamespace(web_internal_url="https://web.internal", worker_shared_secret="s")
    assert not asyncio.run(
        status.report_lesson_status(settings, session_id="sid", tenant_id="t", status="ready")
    )
    with pytest.raises(ValueError):
        asyncio.run(
            status.report_lesson_status(settings, session_id="sid", tenant_id="t", status="done")
        )
