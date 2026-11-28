"""The real-path harness's own parts: the virtual clock, the scenarios, the gates, and one
scenario run end to end from the command line. The 2 Nov reproductions are in
``workers/agent/tests/test_real_path.py``."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from eval.tutor_lab import realpath
from eval.tutor_lab.common import SCENARIOS
from eval.tutor_lab.runtime import load_worker_runtime

FIXTURE = Path(realpath.__file__).parent / "fixtures" / "realpath-lesson.json"
SCENARIO_PATHS = sorted((SCENARIOS / "realpath").glob("*.json"))
STEPS = {"say", "type", "pause", "resume", "tap", "wait", "pieces"}
MOMENTS = {"floor", "speaking", "next", "handover", "now"}


def test_virtual_time_costs_nothing_and_keeps_order() -> None:
    clock = realpath.VirtualClock()
    loop = realpath.VirtualLoop(clock)
    seen: list[tuple[str, float]] = []

    async def at(name: str, seconds: float) -> None:
        await asyncio.sleep(seconds)
        seen.append((name, loop.time()))

    async def all_three() -> None:
        await asyncio.gather(at("late", 90.0), at("early", 1.75), at("mid", 12))

    started = time.perf_counter()
    try:
        loop.run_until_complete(all_three())
    finally:
        loop.close()
    assert seen == [("early", 1.75), ("mid", 12.0), ("late", 90.0)]
    assert time.perf_counter() - started < 2.0


def test_a_run_that_waits_on_nothing_stops_instead_of_hanging() -> None:
    loop = realpath.VirtualLoop(realpath.VirtualClock(), stall_seconds=0.05)
    try:
        with pytest.raises(realpath.HarnessStalled):
            loop.run_until_complete(loop.create_future())
    finally:
        loop.close()


@pytest.mark.parametrize("path", SCENARIO_PATHS, ids=lambda path: path.stem)
def test_every_real_path_scenario_is_one_the_harness_plays(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) <= {
        "description", "steps", "latency", "settle", "plan", "credits", "expressions", "reply",
        "leadOn",
    }
    assert data["description"].strip()
    steps, latency, settle = realpath.load_scenario(path)
    assert steps and settle > 0 and latency.checkpoint_save > 0
    options = realpath.scenario_options(path)
    assert set(options["credits"]) <= {"assessment", "reading", "evidence"}
    assert all(on in ("any", "teach", "handover", "reply") for on, _ in options["expressions"])
    plan = realpath.scenario_plan(path)
    assert plan is None or plan.is_file()
    # A reply of the scenario's own is a spoken turn as the model writes one.
    reply = options["reply"]
    assert reply is None or (reply.startswith("TONE: ") and "<speech>" in reply)
    for step in steps:
        assert step.do in STEPS and step.when in MOMENTS, step
        assert step.text.strip() or step.do not in ("say", "type"), step
        assert bool(step.pieces) == (step.do == "pieces"), step
        assert all(piece.text.strip() and piece.seconds > 0 for piece in step.pieces), step


def test_the_answer_in_pieces_scenario_is_one_answer_with_feedback(tmp_path, monkeypatch) -> None:
    """The owner's three pieces from the command line: one turn, assessed whole, and the
    learner hears feedback (the 4 Nov reproduction is in ``test_real_path.py``)."""
    load_worker_runtime()
    from eval.tutor_lab import common

    monkeypatch.setattr(common, "OUT_ROOT", tmp_path)
    args = SimpleNamespace(blueprint=str(FIXTURE), scenario="answer-in-pieces", name="pieces")
    assert realpath.main(args) == 0
    report = json.loads((tmp_path / "realpath" / "pieces" / "result.json").read_text("utf-8"))
    assert report["passed"] and report["crashes"] == []
    said = [s["text"] for s in report["speeches"] if s["audible"] is not None]
    assert not any(text.startswith("I'm here") for text in said)


def test_the_default_lesson_is_a_valid_plan() -> None:
    from tutor_agent.lesson.blueprint import BlueprintV3

    plan = BlueprintV3.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
    assert [target.id for target in plan.targets] == ["s1", "s2"]


def _run(**fields) -> realpath.RealPathRun:
    base = dict(
        speeches=[], brain=[], envelopes=[], saves=[], crashes=[], journal=[], metrics={},
        turns=[], problems=[], learner_turns=[],
    )
    return realpath.RealPathRun(**{**base, **fields})


def test_the_gates_measure_what_the_learner_waited_for() -> None:
    speech = realpath.SpeechRecord(id="s", source="say", created=20.0, decided=8.0, audible=20.4)
    run = _run(
        speeches=[speech],
        brain=[
            (8.0, "llm", {"phase": "replay"}),
            (9.0, "student_action_received", {"kind": "pause"}),
            (9.3, "student_action", {"kind": "pause"}),
            (10.0, "student_action_received", {"kind": "pause"}),
            (30.0, "speech", {}),
        ],
        learner_turns=[2.0, 15.0],
        turns=[SimpleNamespace(silent=True), SimpleNamespace(silent=False)],
    )
    assert [round(ms) for ms in run.replay_heard_ms] == [12400]
    # The second pause was never handled: it counts to the end of the run.
    assert [round(ms) for ms in run.pause_ack_ms] == [300, 20000]
    assert run.stale_spoken == [speech]  # decided at 8 s, said after the learner's turn at 15 s
    gates = run.gates()
    assert {name: row["ok"] for name, row in gates.items()} == {
        "silentTurns": False, "staleSpoken": False, "replayHeardMs": False, "pauseAckMs": False,
        "fidelitySentenceMs": True,
    }
    assert not run.passed


def test_the_guard_s_slowest_sentence_is_gated_on_its_slo() -> None:
    from tutor_agent.limits import SLO

    limit = SLO["fidelitySentenceMs"]
    run = _run(brain=[
        (1.0, "fidelity_checked", {"sentences": 3, "ms_max": limit / 4, "ms_total": limit / 2}),
        (2.0, "fidelity_checked", {"sentences": 2, "ms_max": limit + 4, "ms_total": limit + 5}),
    ])
    assert run.gates()["fidelitySentenceMs"] == {"value": limit + 4, "limit": limit,
                                                 "ok": False}
    assert not run.passed
    assert _run(brain=[(1.0, "fidelity_checked", {"ms_max": limit / 4})]).passed


def test_the_command_line_runs_a_scenario_offline(tmp_path, monkeypatch) -> None:
    load_worker_runtime()
    from eval.tutor_lab import common

    monkeypatch.setattr(common, "OUT_ROOT", tmp_path)
    args = SimpleNamespace(blueprint=str(FIXTURE), scenario="steady", name="steady")
    assert realpath.main(args) == 0
    report = json.loads((tmp_path / "realpath" / "steady" / "result.json").read_text("utf-8"))
    assert report["passed"] and report["crashes"] == []
    # The greeting is said by script; every turn after it is a reply, at least one for each
    # of the learner's three answers (a teaching move heard chains the next without them).
    sources = [s["source"] for s in report["speeches"]]
    assert sources[0] == "say" and set(sources[1:]) == {"reply"} and len(sources) >= 4


def test_a_scenario_with_the_stand_in_surface_runs_from_the_command_line(
    tmp_path, monkeypatch,
) -> None:
    """The fidelity guard's scenario on the plan it names, with its scripted turns: three
    sentences are cut and never heard, and the report carries the latency the redesign
    measures (REDESIGN 3.9)."""
    load_worker_runtime()
    from eval.tutor_lab import common

    monkeypatch.setattr(common, "OUT_ROOT", tmp_path)
    args = SimpleNamespace(blueprint=str(FIXTURE), scenario="fidelity-guard", name="guard")
    assert realpath.main(args) == 0
    report = json.loads((tmp_path / "realpath" / "guard" / "result.json").read_text("utf-8"))
    assert report["passed"] and report["crashes"] == []
    assert report["latency"]["fidelityGuard"]["cut"] == 3
    said = " ".join(s["text"] for s in report["speeches"] if s["audible"] is not None)
    assert "35 seconds" not in said and "weather" not in said
    assert set(report["latency"]["voiceLoop"]) >= {"limitMs", "p95Ms", "byKind"}


def test_a_check_whose_question_the_guard_cut_opens_nothing_and_the_repair_asks_it() -> None:
    """The fidelity guard's scenario: the hand-over's question (a made-up quotation) is cut,
    so the turn handed nothing over. No check opens on a sentence of its teaching; the ask
    repair restates the check, and the check opens on the question that turn asked."""
    load_worker_runtime()
    from eval.tutor_lab.common import load_blueprint

    path = SCENARIOS / "realpath" / "fidelity-guard.json"
    steps, latency, settle = realpath.load_scenario(path)
    plan_path = realpath.scenario_plan(path)
    assert plan_path is not None
    run = realpath.run_realpath(
        load_blueprint(plan_path), steps, latency=latency, settle=settle,
        **realpath.scenario_options(path),
    )
    assert run.passed, run.gates()
    assert run.crashes == [] and run.problems == []
    unheard = [fields for _at, fields in run.events("check_unheard")]
    repaired = [fields for _at, fields in run.events("ask_repair") if fields.get("repair")]
    assert unheard and repaired and repaired[0]["repair"] == "ask"
    opened = [str(fields.get("question") or "") for _at, fields in run.events("check_opened")]
    assert opened and not any("Here is the idea of this part" in q for q in opened)
    assert not any("weather" in q for q in opened)
    # The check the cut turn was to hand over is the one the repair opened.
    assert unheard[0]["check"] in {
        fields.get("check") for _at, fields in run.events("check_opened")
    }


def test_the_quiet_before_feedback_scenario_finds_the_voices_socket_open(
    tmp_path, monkeypatch,
) -> None:
    """The owner's long answer at production's voice timings (latency step 1): Rumik closed
    the voice's socket while the learner spoke, and no sentence is sent on it."""
    load_worker_runtime()
    from eval.tutor_lab import common

    monkeypatch.setattr(common, "OUT_ROOT", tmp_path)
    args = SimpleNamespace(blueprint=str(FIXTURE), scenario="quiet-before-feedback", name="quiet")
    assert realpath.main(args) == 0
    report = json.loads((tmp_path / "realpath" / "quiet" / "result.json").read_text("utf-8"))
    assert report["passed"] and report["crashes"] == []
    assert report["voice"]["sentOnClosed"] == 0 and report["voice"]["sockets"] >= 2
    assert not any("rumik sentence sent again" in problem for problem in report["problems"])


@pytest.mark.parametrize("scenario", ["presence-after-quiet", "next-beat-after-long-reply"])
def test_the_tutor_speaking_on_its_own_after_a_quiet_finds_the_voices_socket_open(
    scenario, tmp_path, monkeypatch,
) -> None:
    """The listening line and the next beat after a long reply, at production's voice timings
    (4 Nov 2026, 85492cd4): every line goes on an open socket the voice's keeper made fresh,
    none on one Rumik had closed, and no request opens one itself."""
    load_worker_runtime()
    from eval.tutor_lab import common

    monkeypatch.setattr(common, "OUT_ROOT", tmp_path)
    args = SimpleNamespace(blueprint=str(FIXTURE), scenario=scenario, name=scenario)
    assert realpath.main(args) == 0
    report = json.loads((tmp_path / "realpath" / scenario / "result.json").read_text("utf-8"))
    assert report["passed"] and report["crashes"] == []
    voice = report["voice"]
    assert voice["sentOnClosed"] == 0 and voice["requestOpens"] == 0 and voice["refreshes"] >= 2
    assert not any("rumik sentence sent again" in problem for problem in report["problems"])
