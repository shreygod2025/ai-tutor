from tutor_agent.envelopes import TurnState


def test_prototype_polluting_keys_are_discarded_by_python_boundary() -> None:
    parsed = TurnState.model_validate(
        {
            "kind": "TURN_STATE",
            "topic": "tutor.control.v1",
            "sessionId": "11111111-1111-4111-8111-111111111111",
            "state": "listening",
            "syncEpochUs": "1",
            "__proto__": {"polluted": True},
        }
    )
    assert "__proto__" not in parsed.model_dump()


def test_an_ended_turn_state_says_why_and_only_with_a_listed_reason() -> None:
    import pytest

    sid = "4ca1560a-dbec-4084-9957-0c790d49bbb9"
    ended = TurnState(sessionId=sid, syncEpochUs="1", state="ended", reason="voice_unavailable")
    assert ended.model_dump(by_alias=True, exclude_none=True)["reason"] == "voice_unavailable"
    plain = TurnState(sessionId=sid, syncEpochUs="1", state="speaking")
    assert "reason" not in plain.model_dump(by_alias=True, exclude_none=True)
    with pytest.raises(Exception):
        TurnState(sessionId=sid, syncEpochUs="1", state="ended", reason="sunspots")
