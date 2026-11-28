import json
from pathlib import Path

import pytest

from tutor_agent.launch import Preferences, parse_dispatch_handoff
from tutor_agent.limits import ENUMS, SESSION


def _launch() -> dict:
    root = next(
        parent
        for parent in Path(__file__).resolve().parents
        if (parent / "AGENTS.md").is_file()
    )
    fixture = root / "apps/web/tests/fixtures/tcy-demo-handoff.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


def _handoff(launch: dict):
    return parse_dispatch_handoff(json.dumps({
        "contractVersion": SESSION["launchContractVersion"],
        "sessionId": "00000000-0000-4000-8000-000000000001",
        "tenantId": "tcy-local",
        "studentId": launch["student"]["id"],
        "launch": launch,
    }))


def test_dispatch_metadata_supplies_the_lesson_reference_and_tuning() -> None:
    launch = {**_launch(), "lesson": {"lessonId": "lesson-1", "version": "a" * 64}}
    handoff = _handoff(launch)

    assert handoff.lesson_plan_id == launch["lessonPlanId"]
    lesson = handoff.launch.lesson
    assert lesson is not None
    assert (lesson.lesson_id, lesson.version) == ("lesson-1", "a" * 64)
    assert handoff.launch.session_duration.seconds == (
        launch["sessionDuration"]["value"] * SESSION["secondsPerMinute"]
    )
    # The demo ships with NO history: the tutor must not "remember" a lesson that
    # never happened. Real history arrives from TCY.
    assert handoff.launch.student.history.weaknesses == []
    assert handoff.launch.session_duration.seconds == 15 * SESSION["secondsPerMinute"]


def test_a_launch_the_web_app_sends_today_still_parses_without_a_lesson() -> None:
    # The page skeleton, sources and question bank ride along; the worker ignores them.
    launch = {**_launch(), "blueprintSources": [{"id": "p1", "text": "A page."}], "questions": []}
    handoff = _handoff(launch)
    assert handoff.launch.lesson is None
    assert handoff.lesson_plan_id == launch["lessonPlanId"]


def test_the_lesson_id_names_the_plan_when_the_launch_has_no_plan_id() -> None:
    launch = {**_launch(), "lesson": {"lessonId": "lesson-1", "version": "a" * 64}}
    del launch["lessonPlanId"]
    assert _handoff(launch).lesson_plan_id == "lesson-1"


def test_dispatch_rejects_identity_mismatch() -> None:
    launch = _launch()
    with pytest.raises(ValueError, match="student"):
        parse_dispatch_handoff(json.dumps({
            "contractVersion": SESSION["launchContractVersion"],
            "sessionId": "00000000-0000-4000-8000-000000000001",
            "tenantId": "tcy-local",
            "studentId": "somebody-else",
            "launch": launch,
        }))


def test_preferences_carry_no_gender_and_name_the_configured_model_and_a_speaker() -> None:
    provider = ENUMS["llmProvider"][0]
    prefs = Preferences.model_validate({"llmProvider": provider, "rumikVoice": "siya"})
    assert prefs.rumik_voice == ENUMS["rumikVoice"][0] == "siya"
    assert not hasattr(prefs, "gender") and not hasattr(prefs, "voice")
    assert "maleVoices" not in SESSION["sarvam"] and "femaleVoices" not in SESSION["sarvam"]
    assert "tutorVoice" not in ENUMS
    # No speaker means the configured one; a stale Sarvam voice is ignored, not refused.
    assert Preferences.model_validate({"llmProvider": provider}).rumik_voice is None
    stale = Preferences.model_validate({"llmProvider": provider, "voice": "shruti"})
    assert stale.rumik_voice is None

    with pytest.raises(ValueError):
        Preferences.model_validate({"llmProvider": provider, "rumikVoice": "shubh"})
    with pytest.raises(ValueError):
        Preferences.model_validate({"llmProvider": "mock"})
