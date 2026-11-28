"""The pipeline harness scores a v3 plan: lane A's Describe Image and Read Aloud fixtures,
on the documents they were written against (``test_blueprint_v3.fixture``)."""

from __future__ import annotations

import sys

import pytest

from eval.tutor_lab import pipeline
from eval.tutor_lab.runtime import REPO_ROOT

WORKER_TESTS = REPO_ROOT / "workers" / "agent" / "tests"


def fixture(name: str):  # noqa: ANN201 - (BlueprintV3, LessonSource), lane A's loader
    if str(WORKER_TESTS) not in sys.path:
        sys.path.insert(0, str(WORKER_TESTS))
    from test_blueprint_v3 import fixture as load

    return load(name)


@pytest.mark.parametrize("name", ["describe-image", "read-aloud"])
def test_a_v3_plan_is_scored_by_validate_v3_and_its_chunks(name: str) -> None:
    blueprint, source = fixture(name)
    scored = pipeline.score(blueprint, source)
    assert scored["shape"] == 3 and scored["validation"] == []
    chunks = sum(len(t.chunks) for t in blueprint.targets)
    checked = sum(1 for t in blueprint.targets for c in t.chunks if c.check or c.checked_by)
    assert scored["chunks"]["count"] == chunks and scored["chunks"]["withCheck"] == checked
    assert [t["id"] for t in scored["targetList"]] == [t.id for t in blueprint.targets]
    assert scored["sections"]["count"] == len(blueprint.sections)


def test_the_bar_chart_is_placed_as_t1s_picture_case() -> None:
    blueprint, source = fixture("describe-image")
    scored = pipeline.score(blueprint, source)
    assert scored["figures"]["inPlace"] == scored["figures"]["total"]
    assert scored["figures"]["asInstance"] == 1  # M1, the worked example's chart
    t1 = scored["targetList"][0]
    # t1's target check is worked on the learner's own words: nothing is made for it.
    assert t1["examples"] == {} and t1["cases"] == {"picture": 1}
    assert t1["checks"] == {"apply": 1, "explain": 1}
    pipeline.print_v3(1, {**scored, "compile": {k: None for k in (
        "wallSeconds", "calls", "promptTokens", "completionTokens", "repaired", "usd")}})


def test_the_compile_gate_reads_refusals_problems_and_targets_a_failed_call_degraded() -> None:
    blueprint, source = fixture("describe-image")
    clean = pipeline.score(blueprint, source)
    assert clean["degraded"] == {"degraded": False, "degradedBy": [], "targets": []}
    assert pipeline.compile_gate([clean, clean], [])["passed"]
    hurt = blueprint.model_copy(update={"usage": {
        **blueprint.usage, "degraded": True,
        "degradedBy": ["t3: its author call failed", "the welcome could not be written"],
    }})
    scored = pipeline.score(hurt, source)
    # A reason that names no target (the welcome) is reported and degrades no target.
    assert scored["degraded"]["targets"] == ["t3"] and len(scored["degraded"]["degradedBy"]) == 2
    gate = pipeline.compile_gate([clean, scored], [])
    assert not gate["passed"] and gate["degradedTargets"] == ["t3"]
    assert not pipeline.compile_gate([clean], ["the plan reply was cut off"])["passed"]
    assert not pipeline.compile_gate([], [])["passed"]
    broken = {**clean, "validation": ["t1: a problem"]}
    assert pipeline.compile_gate([broken], [])["problems"] == 1
