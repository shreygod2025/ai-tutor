"""What the browser sends is bounded and strict before any of it is acted on."""

from __future__ import annotations

import json
from types import SimpleNamespace

from tutor_agent.limits import DATACHANNEL
from tutor_agent.livekit_session import parse_student_action
from tutor_agent.publish import TOPIC_CONTROL

SESSION_ID = "session"


def _packet(payload: dict, *, pad: int = 0) -> SimpleNamespace:
    data = json.dumps(payload).encode() + b" " * pad
    return SimpleNamespace(topic=TOPIC_CONTROL, data=data)


def _chat(**extra: object) -> dict:
    return {
        "kind": "STUDENT_ACTION",
        "sessionId": SESSION_ID,
        "syncEpochUs": "7",
        "action": "chat",
        "text": "hello",
        **extra,
    }


def test_a_well_formed_action_is_read() -> None:
    action = parse_student_action(_packet(_chat()), SESSION_ID)
    assert action is not None and action.text == "hello"


def test_an_oversized_envelope_is_dropped_not_read() -> None:
    limit = int(DATACHANNEL["maxEnvelopeBytes"])
    fits = _packet(_chat())
    room = limit - len(fits.data)
    assert parse_student_action(_packet(_chat(), pad=room), SESSION_ID)
    assert parse_student_action(_packet(_chat(), pad=room + 1), SESSION_ID) is None


def test_an_unknown_key_or_another_session_is_refused() -> None:
    assert parse_student_action(_packet(_chat(__proto__={"admin": True})), SESSION_ID) is None
    assert parse_student_action(_packet(_chat(constructor={})), SESSION_ID) is None
    assert parse_student_action(_packet(_chat(sessionId="someone-else")), SESSION_ID) is None
