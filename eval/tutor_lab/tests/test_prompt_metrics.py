"""Prompt reports use production marker acceptance rather than a second token grammar."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from tutor_agent.lesson.engine import LessonEngine

from eval.tutor_lab import prompts
from eval.tutor_lab.tests.support import ScriptedModel, blueprint


@pytest.mark.parametrize("extra,expected", [("", []), ("[[unknown]]", ["unknown"])])
def test_prompt_metrics_accept_short_asks_and_controls_but_report_unknown_ink(
    tmp_path, monkeypatch, extra, expected,
):
    plan = blueprint()
    path = tmp_path / "blueprint.json"
    path.write_text(plan.model_dump_json(by_alias=True), encoding="utf-8")
    engine = LessonEngine(plan)
    beat = engine.opening()
    model = ScriptedModel(
        f"TONE: warm\n<speech>{extra}[[supported]] [[ask: Which fits?]] Which fits?</speech>"
    )
    monkeypatch.setattr(prompts, "TutorModel", lambda: model)
    monkeypatch.setattr(prompts, "out_dir", lambda *_args: tmp_path)
    monkeypatch.setattr(prompts, "cases", lambda *_args: [{
        "name": "marker acceptance", "engine": engine, "beat": beat, "expect": "question_last",
    }])
    result = asyncio.run(prompts.run(SimpleNamespace(
        blueprint=str(path), samples=1, learner_name="Rakesh", name="offline",
    )))
    assert result == 0
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    case = report["cases"]["marker acceptance"]
    assert case["rows"][0]["badTokens"] == expected
    assert case["rows"][0]["askMarked"] and case["summary"]["askMarkedRate"] == 1.0
    assert case["rows"][0]["adHocNotes"] == []  # controls are never notes


def test_the_cases_are_the_turns_a_session_sends_on_the_documents_question_at_mastery():
    """Each case is taken from the target as a session teaches it: its first teaching move,
    the learner speaking over it, the document's keyed question at mastery answered four
    ways, and the recap."""
    found = {case["name"]: case for case in prompts.cases(blueprint(), "Rakesh")}
    assert list(found) == [
        "teach first move", "reply doubt", "grade right", "grade half", "grade wrong",
        "grade question", "recap",
    ]
    assert found["teach first move"]["beat"].kind == "teach"
    assert found["teach first move"]["expect"] == "question_last"
    assert found["reply doubt"]["beat"].kind == "reply"
    graded = found["grade right"]
    assert graded["beat"].grades and graded["expect"] == "verdict:correct"
    assert graded["engine"].pending_check == "s1q1"
    assert graded["engine"].open_check.check_id == "s1q1"
    assert found["recap"]["beat"].kind == "recap"


@pytest.mark.parametrize("name", ["describe-image", "read-aloud"])
def test_a_v3_plan_s_cases_are_walked_through_the_check_on_the_floor(name) -> None:
    """Harness 3 on a v3 plan: the target is walked by the check on the floor and its
    assessment context, never a v2 item; every kind of turn is a case."""
    from eval.tutor_lab.tests.test_pipeline_score import fixture

    plan, _source = fixture(name)
    found = {case["name"]: case for case in prompts.cases(plan, "Rakesh")}
    # Each chunk is taught first in a turn of its own that ends on its check, on its
    # case; a target with a second chunk taught whole has a last teaching move too.
    assert set(found) - {"teach last move"} == {
        "teach first move", "reply doubt", "respond right", "respond wrong",
        "respond question", "grade right", "grade half", "grade wrong", "grade question",
        "recap",
    }
    assert found["teach first move"]["expect"] == "question_last"
    if "teach last move" in found:
        assert found["teach last move"]["expect"] == "question_last"
    target = plan.targets[prompts._taught_target(plan)]
    for role in ("respond", "grade"):
        engine = found[f"{role} right"]["engine"]
        assert engine.open_check is not None and found[f"{role} right"]["beat"].grades
    assert found["grade right"]["engine"].open_check.check_id == target.target_check.id
    assert found["respond right"]["engine"].open_check.check_id in {
        chunk.check.id for chunk in target.chunks if chunk.check is not None
    }
    # The copy measure's reference is what the plan teaches: its chunks' points.
    assert target.chunks[0].points[0].text in prompts.teaching_text(plan)
