"""scripts/latency-breakdown.py cuts each learner turn's wait into its stages, and times the
session's startup, from the worker's log as Railway prints it or as LiveKit's JSON handler
writes it."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "latency-breakdown.py"
SESSION_ID = "aaaaaaaa-1111-4111-8111-111111111111"
OTHER = "bbbbbbbb-2222-4222-8222-222222222222"
ROOM = f"tenant_tcy__sess_{SESSION_ID}"
T0 = datetime(2026, 11, 10, 7, 0, tzinfo=UTC)


def _load():
    spec = importlib.util.spec_from_file_location("latency_breakdown", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


lb = _load()


def railway(
    at: float, message: str, *, session: str = SESSION_ID, logger: str = "tutor-agent.brain",
) -> str:
    """A line as Railway prints it: its own arrival time first, the record's time last."""
    record = (T0 + timedelta(seconds=at)).isoformat()
    arrived = (T0 + timedelta(seconds=at + 0.3)).strftime("%Y-%m-%dT%H:%M:%S.%f") + "123Z"
    return (
        f'{arrived} [INFO] {message} name="{logger}" pid=7 job_id="AJ_x" '
        f'room="tenant_tcy__sess_{session}" timestamp="{record}"'
    )


def wrapped(at: float, message: str, *, session: str = SESSION_ID) -> str:
    """The same record as LiveKit's JSON handler writes it."""
    return json.dumps({
        "message": message, "level": "INFO", "name": "tutor-agent.brain", "pid": 7,
        "room": f"tenant_tcy__sess_{session}",
        "timestamp": (T0 + timedelta(seconds=at)).isoformat(),
    })


def speech(at: float, what: str, **fields: str) -> str:
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    return railway(
        at, f"brain event=speech session={SESSION_ID} turn=0 t={at:.1f} what={what}{extra}",
    )


def brain(at: float, event: str, fields: str) -> str:
    return railway(at, f"brain event={event} session={SESSION_ID} {fields}")


def session_log(*, joined: bool = True) -> list[str]:
    lines = [
        json.dumps({"message": "received job request", "level": "INFO", "name": "livekit.agents",
                    "room": ROOM, "timestamp": T0.isoformat()}),
        railway(0.4, f"teaching the compiled lesson session={SESSION_ID} targets=9",
                logger="tutor-agent"),
        railway(1.0, f"official LiveKit AgentSession started room={ROOM} session={SESSION_ID}",
                logger="tutor-agent"),
    ]
    if joined:
        lines.append(speech(10.0, "learner_joined"))
    lines += [
        railway(10.7, f"student joined room={ROOM} identity=student_x; greeting",
                logger="tutor-agent"),
        speech(11.5, "state", state="speaking"),
        speech(20.0, "state", state="listening"),
        # A reply: no assessor.
        brain(30.0, "heard", 'text="What does trend mean?"'),
        brain(30.001, "learner_turn", "turn=1 spoken=yes chars=21 paused=no"),
        brain(30.002, "turn_ended", "turn=2 eot=1.20 stt=0.80"),
        brain(30.010, "llm", "turn=2 phase=expression beat=reply tools=0"),
        speech(30.012, "state", state="thinking"),
        brain(31.410, "first_sentence", "turn=2 ttft=1.00 seconds=1.40 repair=0"),
        speech(31.900, "state", state="speaking"),
        speech(33.000, "first_byte", ttfb="0.40", reopened="no", quiet="3.0"),
        railway(40.0, f"turn latency role=assistant session={SESSION_ID} llm_ttft=1.00s "
                      "tts_ttfb=0.40s e2e=3.10s", logger="tutor-agent"),
        speech(40.0, "state", state="listening"),
        # An answer the private assessor reads.
        brain(50.0, "heard", 'text="the line goes up"'),
        brain(50.001, "learner_turn", "turn=3 spoken=yes chars=16 paused=no"),
        brain(50.002, "turn_ended", "turn=4 eot=1.00 stt=0.60"),
        brain(51.503, "llm", "turn=4 phase=assessment chars=40 seconds=1.50 ttft=0.70 halted=no"),
        brain(51.505, "llm", "turn=4 phase=expression beat=grade tools=0"),
        brain(52.705, "first_sentence", "turn=4 ttft=0.90 seconds=1.20 repair=0"),
        speech(53.300, "state", state="speaking"),
        speech(53.400, "first_byte", ttfb="0.50", reopened="no", quiet="13.0"),
    ]
    # The worker logs some lines twice, plain and JSON-wrapped: counted once.
    lines.append(wrapped(53.300, f"brain event=speech session={SESSION_ID} turn=0 t=53.3 "
                                 "what=state state=speaking"))
    return lines


def other_session() -> list[str]:
    return [railway(5.0, f"brain event=learner_turn session={OTHER} turn=1 spoken=yes",
                    session=OTHER)]


def _measured(lines: list[str]) -> dict:
    sessions = lb.read_sessions(lines)
    return lb.measure(sessions[SESSION_ID])


def test_each_turn_is_cut_into_its_stages_from_the_end_of_speech() -> None:
    result = _measured(session_log())
    reply, graded = result["turns"]

    expected_reply = {
        "final": 0.80, "turn": 1.20, "decided": 1.209, "first_token": 2.209,
        "released": 2.609, "voice": 3.009, "audible": 3.099,
    }
    expected_graded = {
        "final": 0.60, "turn": 1.00, "decided": 2.504, "first_token": 3.404,
        "released": 3.704, "voice": 4.204, "audible": 4.299,
    }
    for row, expected in ((reply, expected_reply), (graded, expected_graded)):
        for stage, seconds in expected.items():
            assert row["since_speech_s"][stage] == pytest.approx(seconds, abs=0.002), stage
    assert not reply["graded"] and graded["graded"] and graded["assess_s"] == 1.50
    assert reply["heard"] == "What does trend mean?"
    # Each stage's own share follows the one before; the final and the end of turn both
    # count from the voice stopping.
    shares = graded["stage_s"]
    assert shares["final"] == pytest.approx(0.60) and shares["turn"] == pytest.approx(1.00)
    assert shares["decided"] == pytest.approx(1.504, abs=0.002)
    assert shares["audible"] == pytest.approx(0.095, abs=0.002)
    summary = result["summary"]
    assert summary["since_speech.audible"]["n"] == 2
    assert summary["since_speech.audible"]["max"] == pytest.approx(4.299, abs=0.002)
    assert summary["livekit_e2e"]["p50"] == pytest.approx(3.10)


def test_startup_is_timed_from_the_job_and_from_the_learner_joining() -> None:
    startup = _measured(session_log())["startup"]
    assert startup["job_to_loaded_s"] == pytest.approx(0.4)
    assert startup["job_to_ready_s"] == pytest.approx(1.0)
    assert startup["join_to_audible_s"] == pytest.approx(1.5)
    assert startup["job_to_audible_s"] == pytest.approx(11.5)
    assert startup["join_estimated"] is False
    # An older log has no learner_joined line: the greeting's line, less its delay.
    older = _measured(session_log(joined=False))["startup"]
    assert older["join_estimated"] is True
    assert older["join_to_audible_s"] == pytest.approx(11.5 - (10.7 - 0.6))


def test_a_log_reads_the_same_as_railway_prints_it_and_as_json() -> None:
    plain = _measured(session_log())
    as_json = []
    for line in session_log():
        read = lb.read_line(line)
        assert read is not None
        at, _session, message = read
        as_json.append(json.dumps({
            "message": message, "room": ROOM,
            "timestamp": datetime.fromtimestamp(at, UTC).isoformat(),
        }))
    assert _measured(as_json)["turns"] == plain["turns"]


def test_the_script_reads_the_latest_session_or_every_one(tmp_path: Path) -> None:
    log = tmp_path / "worker.log"
    log.write_text("\n".join(other_session() + session_log()), encoding="utf-8")
    out = tmp_path / "latency.json"
    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(log), "--all", "--json", str(out)],
        capture_output=True, text=True, check=True,
    )
    assert f"session {SESSION_ID}" in done.stdout and "all 2 sessions" in done.stdout
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["all"]["turns"] == 2 + 1
    latest = subprocess.run(
        [sys.executable, str(SCRIPT), str(log)], capture_output=True, text=True, check=True,
    )
    assert SESSION_ID in latest.stdout and OTHER not in latest.stdout
    listed = subprocess.run(
        [sys.executable, str(SCRIPT), str(log), "--list"],
        capture_output=True, text=True, check=True,
    )
    assert SESSION_ID in listed.stdout and OTHER in listed.stdout
