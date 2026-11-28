"""Every scenario is one the lesson harness can play as written.

A scripted line whose moment, task or item does not exist is never played, so its probe is
never checked. These checks catch that offline, before a paid run passes without it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.limits import ENUMS, LESSON, SESSION

from eval.tutor_lab.ab import PROTOTYPE_SCENARIOS
from eval.tutor_lab.common import SCENARIOS
from eval.tutor_lab.lesson import ANSWER_AIMS, GRADED, MOMENTS, PROBES, SPEAKS, VALUED_PROBES

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "tasks"
#: What ``lesson.run_lesson``, ``Learner`` and ``opening.record_opening`` read.
SCENARIO_KEYS = {
    "description", "persona", "maxTurns", "script", "silent", "fixture",
    "openingVariantId", "previousOpeningId", "sessionId", "stopAfterScript", "fragments",
    "leadOn",
}
#: What ``Learner.scripted`` and the harness's floor read from a line; ``segment`` is the
#: number of the target the line is for; ``expect`` the verdict its author expects of the
#: answer (``naturalness``'s gradeAgreement); ``over`` a ``teach`` line said over a turn that
#: teaches its segment, not at a floor (``lesson.OVER``); ``answer`` what a ``graded`` line
#: has the learner model aim for (``lesson.ANSWER_AIMS``).
LINE_KEYS = {
    "when", "segment", "task", "item", "say", "silence", "speaks", "probe", "expect", "over",
    "answer",
}
#: The teaching redesign's scenarios (REDESIGN 6.2) and their variants for one document.
REDESIGN = (
    "knows-early", "knows-early-read-aloud", "because-what", "di-replay-30b8ffda",
    "strong-in-asides", "strong-in-asides-read-aloud", "graded-answers",
)
#: The lesson harness's scenarios; ``realpath/`` holds the real-path harness's own.
PATHS = sorted(p for p in SCENARIOS.rglob("*.json") if "realpath" not in p.parts)


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", PATHS, ids=lambda path: path.relative_to(SCENARIOS).as_posix())
def test_every_line_names_a_moment_probe_and_task_the_harness_knows(path: Path) -> None:
    scenario = load(path)
    assert set(scenario) <= SCENARIO_KEYS
    assert scenario["description"].strip()
    tasks = {}
    if "fixture" in scenario:
        plan = BlueprintV3.model_validate_json(
            (FIXTURES / f"{scenario['fixture']}.json").read_text(encoding="utf-8")
        )
        tasks = {task.id: task for task in plan.tasks()}
    assert int(scenario.get("fragments", 1)) >= 1
    for line in scenario.get("script", []):
        assert set(line) <= LINE_KEYS, line
        assert line.get("when") in MOMENTS, line
        assert not (line.get("say") and line.get("silence")), line
        if line.get("over"):
            assert line["when"] == "teach" and line.get("say"), line
        said = line.get("say", "")
        # A list is one answer in speech-to-text fragments, each its own learner turn.
        assert isinstance(said, str) or (said and all(p.strip() for p in said)), line
        assert line.get("speaks", "english") in SPEAKS, line
        probes = line.get("probe") or []
        for probe in probes if isinstance(probes, list) else [probes]:
            kind, _, value = probe.partition(":")
            assert probe in PROBES or (kind in VALUED_PROBES and value), line
            if kind == "task":
                assert value in ENUMS["taskPhase"], line
            if kind == "graded":
                assert set(value.split("|")) <= set(LESSON["pedagogy"]["verdicts"]), line
        if "answer" in line:
            # The learner model's words, aimed: said only where a graded question is open.
            assert line["when"] == GRADED and line["answer"] in ANSWER_AIMS, line
            assert not line.get("say") and line.get("expect"), line
        if "expect" in line:
            assert line.get("say") or line.get("answer"), line
            assert set(line["expect"].split("|")) <= set(LESSON["pedagogy"]["verdicts"]), line
        if line.get("when") in ENUMS["taskPhase"] and tasks:
            assert line.get("task") in tasks, line
        if "task" in line:
            assert line["task"] in tasks, f"{line} names a task the fixture does not have"
            assert line.get("item", 0) < max(len(tasks[line["task"]].items), 1), line


def test_every_task_fixture_has_a_scenario() -> None:
    named = {load(path).get("fixture") for path in PATHS}
    assert {path.stem for path in FIXTURES.glob("*.json")} <= named


def test_the_redesigns_scenarios_load() -> None:
    assert set(REDESIGN) <= {path.stem for path in PATHS}
    for name in REDESIGN:
        assert load(SCENARIOS / f"{name}.json")["script"], name


def test_the_replay_is_the_owners_session_word_for_word_in_order() -> None:
    journal = json.loads(
        (FIXTURES.parent / "session-30b8ffda" / "journal.json").read_text(encoding="utf-8")
    )
    said = [row["text"] for row in journal if row["role"] == "learner"]
    script = load(SCENARIOS / "di-replay-30b8ffda.json")["script"]
    replayed = [piece for line in script
                for piece in (line["say"] if isinstance(line["say"], list) else [line["say"]])]
    assert replayed == said
    assert script[0]["when"] == "open" and {line["when"] for line in script[1:]} == {"next"}
    assert load(SCENARIOS / "knows-early.json")["script"][0]["say"] == said[0]


@pytest.mark.parametrize("name", [*PROTOTYPE_SCENARIOS, "knows-early-read-aloud"])
def test_the_session_clock_ends_an_ab_scenarios_lesson_not_its_turn_cap(name: str) -> None:
    """The A/B's lessons run on the session's own clock (the safety stop): a lesson that
    gives the learner the floor as often as ``minLearnerTurnsPerMinute`` asks still reaches
    the stop before the turn cap, which only stops a runaway. In the 4 Nov trial the caps of
    40 to 60 turns ended seven of ten arm-B lessons first, most before any document task."""
    scenario = json.loads((SCENARIOS / f"{name}.json").read_text(encoding="utf-8"))
    floors = float(SESSION["safetyStopMinutes"]) * float(
        LESSON["gates"]["minLearnerTurnsPerMinute"])
    assert scenario["maxTurns"] >= floors, name
