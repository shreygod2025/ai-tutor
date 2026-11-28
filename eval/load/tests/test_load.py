"""The load run's own arithmetic: the launch it signs, and the report it writes.

workers/agent/.venv/Scripts/python.exe -m pytest eval/load/tests -q
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

from eval.load import launch, report
from eval.load.launch import LIMITS, REPO_ROOT

GUIDE = REPO_ROOT / "docs/integration/lesson-v1"


def test_the_launch_digest_is_the_one_in_tcys_guide() -> None:
    example = json.loads((GUIDE / "launch.example.json").read_text(encoding="utf-8"))
    claims = json.loads((GUIDE / "jwt-claims.example.json").read_text(encoding="utf-8"))
    assert launch.launch_sha256(example) == claims["launchSha256"]


def test_a_student_token_signs_its_launch_and_carries_the_claims_the_tutor_checks() -> None:
    body = launch.lesson_launch("688557", "100140", "load-ab12-001", 5, "ab12")
    claims = launch.student_claims(
        body, org="tcy", issuer="https://tcyonline.com", now=1_800_000_000
    )
    assert claims["sub"] == body["student"]["id"] and claims["sid"] == body["plannerSessionId"]
    assert claims["topicId"] == body["topicId"] and claims["role"] == "student"
    assert claims["launchSha256"] == launch.launch_sha256(body)
    assert claims["exp"] - claims["iat"] == LIMITS["jwt"]["maxTtlSeconds"]

    token = launch.sign_hs256(claims, "secret")
    header, payload, signature = token.split(".")
    expected = hmac.new(b"secret", f"{header}.{payload}".encode(), hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)) == expected
    assert json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))) == claims
    # A token is used once: two learners never share a jti.
    assert claims["jti"] != launch.student_claims(body, org="tcy", issuer="i")["jti"]


def test_the_learner_dials_livekit_where_a_browser_would() -> None:
    local = "ws://127.0.0.1:7880"
    assert launch.livekit_url(local, "https://tutor.example.com") == "wss://tutor.example.com"
    assert launch.livekit_url(local, "http://localhost:3000") == local
    assert launch.livekit_url("wss://lk.example.com", "https://tutor.example.com") == (
        "wss://lk.example.com"
    )


def test_launches_are_spaced_under_the_rate_limit() -> None:
    limit = LIMITS["rateLimit"]["sessionInitPerMinutePerIp"]
    assert launch.launch_spacing(limit) * limit == LIMITS["session"]["secondsPerMinute"]


def _learner(**over: object) -> dict:
    base = {
        "learner": "load-x-001",
        "sessionId": "s1",
        "firstTutorAudioSeconds": 2.0,
        "replySeconds": [1.5, 2.5],
        "unanswered": 0,
        "droppedEarly": False,
    }
    return {**base, **over}


def test_a_clean_run_passes_and_reports_both_clocks() -> None:
    target = LIMITS["slo"]["voiceLoopP95Ms"]
    records = [{"sessionId": "s1", "voiceLoopP95Ms": target - 100}]
    summary = report.summarise([_learner()], records, planned=1)
    assert summary["failed"] == []
    assert summary["learnerClock"] == {
        "firstTutorAudioP95Ms": 2000,
        "replyP50Ms": 1500,
        "replyP95Ms": 2500,
    }
    assert summary["workerClock"]["sessionsOverTarget"] == 0
    assert any("PASS" in line for line in report.lines(summary))


def test_a_miss_is_reported_as_a_miss() -> None:
    target = LIMITS["slo"]["voiceLoopP95Ms"]
    learners = [
        _learner(),
        _learner(
            learner="load-x-002", sessionId="s2", firstTutorAudioSeconds=None, replySeconds=[]
        ),
        _learner(learner="load-x-003", sessionId="s3", unanswered=1, droppedEarly=True),
        {"learner": "load-x-004", "error": "429 rate_limited"},
    ]
    records = [
        {"sessionId": "s1", "voiceLoopP95Ms": target + 1},
        {"sessionId": "s3", "voiceLoopP95Ms": None},
    ]
    summary = report.summarise(learners, records, planned=4)
    assert summary["failed"] == [
        "launch",
        "tutorHeard",
        "unanswered",
        "droppedEarly",
        "recordsMissing",
        "voiceLoopP95Ms",
    ]
    assert summary["launchRefused"] == ["429 rate_limited"]
    assert summary["workerClock"]["sessionsOverTarget"] == 1


def test_a_run_that_could_not_read_the_records_says_so() -> None:
    summary = report.summarise([_learner()], None, planned=1)
    assert "workerClock" not in summary and summary["failed"] == []
    assert any("not read" in line for line in report.lines(summary))
    assert report.percentile([], 0.95) is None
