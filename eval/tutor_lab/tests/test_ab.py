"""The A/B runner, offline: its plan of runs and cost estimate, the balance floor and the
cap that stop it, resuming where it stopped, and the pass bar read from LIMITS. Nothing
here calls a model, a provider or a subprocess."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from tutor_agent.limits import LESSON

from eval.tutor_lab import ab
from eval.tutor_lab import naturalness as n
from eval.tutor_lab.tests.test_naturalness import FALSE_CUT, FakeJudge, fake_guard, plan_v3, session

GATES = LESSON["gates"]


def args(tmp_path: Path, *extra: str) -> list[str]:
    """A plan over two empty trees, every PDF named and the real path on the host, so nothing
    depends on this machine and nothing probes its interpreter."""
    pdfs = [f"--pdf={name}={tmp_path / doc.file}" for name, doc in ab.DOCUMENTS.items()]
    where = [] if "--realpath-in" in extra else ["--realpath-in", "host"]
    return ["--arm-a", str(tmp_path / "a"), "--arm-b", str(tmp_path / "b"), *pdfs, *where,
            *extra]


def plan_of(tmp_path: Path, *extra: str) -> ab.Plan:
    return ab.build_plan(ab.parser().parse_args(args(tmp_path, *extra)))


def test_dry_run_prints_the_plan_of_runs_and_its_cost_estimate(tmp_path, capsys) -> None:
    assert ab.main([*args(tmp_path), "--dry-run"]) == 0
    printed = capsys.readouterr().out
    rows = [line.split() for line in printed.splitlines() if line[:3].strip().isdigit()]
    kinds = [row[1] for row in rows]
    # Two arms x two documents compiled twice; five scenarios x two documents x two arms, one
    # run each, each measured; the owner's session replayed on arm B and the graded answers
    # on arm B for each document; the real-path harness.
    assert kinds.count("compile") == 4
    assert kinds.count("lesson") == 20 and kinds.count("replay") == 1
    assert kinds.count("graded") == 2
    assert kinds.count("measure") == 23
    assert kinds.count("realpath") == len(list((ab.SCENARIOS / "realpath").glob("*.json")))
    assert ["read-aloud", "knows-early-read-aloud"] in [row[3:5] for row in rows]
    assert ["B", "read-aloud", "graded-answers"] in [row[2:5] for row in rows]
    unit = ab.units(ab.model_rate())
    # Every lesson is measured once: arm B's by its own lesson command, arm A's after it.
    expected = 8 * unit["compile"] + 23 * (unit["lesson"] + unit["naturalness"])
    estimate = next(line for line in printed.splitlines() if line.startswith("estimate"))
    assert f"${expected:.2f}" in estimate
    assert "23 lessons and 8 compiles' worth" in printed
    assert "owed     1. Compile-only regressions" in printed and "owed     7. Live" in printed
    assert "deepseek" in printed and "an upper bound" in printed


def test_the_full_round_names_the_cells_it_cannot_run(tmp_path, capsys) -> None:
    ab.main([*args(tmp_path, "--round", "full", "--regression", "finance=f.pdf"), "--dry-run"])
    printed = capsys.readouterr().out
    skipped = [line for line in printed.splitlines() if line.startswith("skipped")]
    assert len(skipped) == 6  # knows-early and strong-in-asides on three other documents
    assert "Compile-only regressions" not in printed
    plan = plan_of(tmp_path, "--round", "full")
    lessons = [s for s in plan.steps if s.kind == "lesson"]
    assert len(lessons) == 7 * 5 * 2 - 2 * 6


def test_a_subset_under_a_cap(tmp_path) -> None:
    plan = plan_of(tmp_path, "--documents", "describe-image", "--scenarios", "knows-early",
                   "--arms", "B")
    assert [(s.kind, s.arm, s.scenario) for s in plan.steps if s.paid] == [
        ("compile", "B", ""), ("lesson", "B", "knows-early"),
        ("replay", "B", "di-replay-30b8ffda"), ("graded", "B", "graded-answers"),
    ]
    lesson = next(s for s in plan.steps if s.kind == "lesson")
    assert lesson.command[lesson.command.index("--scenario") + 1] == str(
        ab.SCENARIOS / "knows-early")
    assert lesson.command[lesson.command.index("--blueprint") + 1].endswith(
        str(Path("pipeline") / "ab-prototype-B-describe-image" / "blueprint-1.json"))
    with pytest.raises(SystemExit, match="unknown"):
        plan_of(tmp_path, "--scenarios", "no-such-learner")


def done_by(step: ab.Step) -> None:
    """What a step leaves behind, so it reads as done."""
    folder = Path(step.output)
    if step.kind == "measure":
        folder.parent.mkdir(parents=True, exist_ok=True)
        folder.write_text("{}", encoding="utf-8")
        return
    folder.mkdir(parents=True, exist_ok=True)
    name = {"compile": "report.json", "regression": "report.json", "realpath": "result.json"}
    (folder / name.get(step.kind, "score.json")).write_text("{}", encoding="utf-8")


def test_the_balance_floor_and_the_cap_stop_the_run_and_it_resumes(tmp_path) -> None:
    plan = plan_of(tmp_path, "--documents", "describe-image", "--scenarios", "expert")
    ran: list[str] = []
    wallet = {"usd": 5.0}

    def run_step(step: ab.Step) -> tuple[str, str]:
        ran.append(step.kind)
        done_by(step)
        wallet["usd"] -= step.estimate  # each step spends its estimate
        return "ok", ""

    unit = ab.units(ab.model_rate())
    floor = 5.0 - 1.5 * 2 * unit["compile"]  # the two compiles take the balance under it
    outcomes, spend = ab.execute(plan, cap=10.0, floor=floor, balance=lambda: wallet["usd"],
                                 run_step=run_step)
    assert ran == ["compile", "compile"]
    assert outcomes[-1].status == "stopped" and "under the floor" in outcomes[-1].detail
    assert spend["startUsd"] == 5.0 and spend["spentUsd"] == round(4 * unit["compile"], 4)
    # Run again: the compiles are done; the cap leaves room for arm A's lesson, not its
    # measure as well.
    cap = unit["lesson"] + unit["naturalness"] / 2
    outcomes, _ = ab.execute(plan, cap=cap, floor=1.0, balance=lambda: wallet["usd"],
                             run_step=run_step)
    assert [o.status for o in outcomes[:2]] == ["done", "done"]
    assert ran[2:] == ["lesson"]
    assert "would pass the cap" in outcomes[-1].detail
    unknown, _ = ab.execute(plan, cap=99.0, floor=1.0, balance=lambda: None, run_step=run_step)
    assert unknown[-1].detail == "the balance could not be read" and ran[3:] == []


def test_the_balance_is_read_from_the_providers_reply(monkeypatch) -> None:
    class Reply:
        def __init__(self, body: dict) -> None:
            self.body = json.dumps(body).encode()

        def read(self, *_: object) -> bytes:
            return self.body

        def __enter__(self) -> Reply:
            return self

        def __exit__(self, *_: object) -> None:
            return None

    seen = {}

    def opened(request, timeout):  # noqa: ANN001 - the urllib signature
        seen["url"], seen["auth"] = request.full_url, request.get_header("Authorization")
        return Reply({"is_available": True, "balance_infos": [
            {"currency": "USD", "total_balance": "7.25"}, {"currency": "CNY",
                                                            "total_balance": "100"}]})

    monkeypatch.setattr(ab.urllib.request, "urlopen", opened)
    assert ab.deepseek_balance("sk-test", "https://api.deepseek.com/v1") == 7.25
    assert seen == {"url": "https://api.deepseek.com/user/balance", "auth": "Bearer sk-test"}

    def broken(request, timeout):  # noqa: ANN001
        raise OSError("down")

    monkeypatch.setattr(ab.urllib.request, "urlopen", broken)
    assert ab.deepseek_balance("sk-test", "https://api.deepseek.com/v1") is None


def lesson(arm: str, scenario: str, natural: dict, **score: object) -> ab.Lesson:
    base = {"fidelity": {"inventedExamFacts": 0, "groundedShare": 0.8},
            "conversation": {"silentTurns": 0, "handedOverWithoutRepair": 1.0},
            "questions": {"praiseWithoutCorrect": []}, "tasks": {"gatesFailed": []},
            "lesson": {"estimatedMinutes": 20.0}}
    base.update(score)
    return ab.Lesson(arm, "describe-image", scenario, 1, base, natural)


def owners_session() -> dict:
    return asyncio.run(n.measure(session(), FakeJudge(), guard=fake_guard(FALSE_CUT),
                                 fidelity=plan_v3()["fidelity"]))


def good_lesson() -> dict:
    check = {"buildsOn": "instance", "echoAnswerable": False, "trivial": False,
             "inventsMaterial": False, "frame": False}
    return {
        "checks": [check] * 10, "graded": [{"agrees": True}] * 10,
        "ordinalErrors": 0, "numberErrors": 0, "inventedExamClaims": 0, "elaborations": 3,
        "checkInventsMaterial": 0,
        "falseCuts": 0, "wordsBetweenFloors": {"median": 40, "max": 90},
        "longestMonologueSeconds": 36.0, "learnerTalkShare": 0.4, "learnerTurnsPerMinute": 3.0,
        "redundantTeachMoves": 0, "turnsToFirstNewCheck": 1, "checksPerTarget": {"median": 2},
    }


def test_the_real_path_runs_in_docker_where_the_host_cannot_run_its_native_code(
        tmp_path, monkeypatch, capsys) -> None:
    """``auto`` asks the host first (a child interpreter running the session's native code)
    and keeps it where it works; else each real-path step runs in the worker's verification
    image, the tree read-only and only the harness's output folder writable, no network."""
    asked = []

    def host(python: str, root: Path) -> bool:
        asked.append(root)
        return False

    monkeypatch.setattr(ab, "host_runs_realpath", host)
    plan = plan_of(tmp_path, "--realpath-in", "auto", "--documents", "describe-image")
    assert asked == [(tmp_path / "b").resolve()] and plan.realpath_on == "docker"
    steps = [s for s in plan.steps if s.kind == "realpath"]
    assert steps and all(s.docker and not s.paid for s in steps)
    command = steps[0].command
    root = (tmp_path / "b").resolve()
    assert command[:6] == ["docker", "--context", "default", "run", "--rm", "--network=none"]
    assert f"{root.as_posix()}:/workspace:ro" in command
    output = (root / "tmp" / "tutor-lab" / "realpath").as_posix()
    assert f"{output}:/workspace/tmp/tutor-lab/realpath" in command
    assert command[command.index(ab.REALPATH_IMAGE) + 1:][:4] == [
        "python", "-m", "eval.tutor_lab", "realpath"]
    assert Path(steps[0].output).parent == root / "tmp" / "tutor-lab" / "realpath"
    ab.print_plan(plan)
    printed = capsys.readouterr().out
    assert "realpath in docker" in printed
    assert "MSYS_NO_PATHCONV=1 docker --context default run" in printed
    # Where the host runs it, the host keeps it; an explicit choice is never probed.
    monkeypatch.setattr(ab, "host_runs_realpath", lambda python, root: True)
    plan = plan_of(tmp_path, "--realpath-in", "auto", "--documents", "describe-image")
    step = next(s for s in plan.steps if s.kind == "realpath")
    assert plan.realpath_on == "host" and not step.docker
    assert step.command[1:4] == ["-m", "eval.tutor_lab", "realpath"]
    monkeypatch.setattr(ab, "host_runs_realpath", lambda python, root: pytest.fail("probed"))
    plan = plan_of(tmp_path, "--realpath-in", "docker", "--realpath-image", "other:tag",
                   "--documents", "describe-image")
    step = next(s for s in plan.steps if s.kind == "realpath")
    assert step.docker and "other:tag" in step.command
    assert "--realpath-in docker" in " ".join(plan.argv)
    assert "--realpath-image other:tag" in " ".join(plan.argv)


def test_grade_agreement_pools_every_marked_answer_of_arm_b() -> None:
    """The graded answers are arm B's alone: they are held to nothing a shared scenario is,
    and their marked answers, with any other lesson's, make the grade agreement."""
    agreed = {"graded": [{"agrees": True}] * 5}
    missed = {"graded": [{"agrees": False}] * 2}
    lessons = [lesson("B", ab.GRADED, {**good_lesson(), **agreed}),
               lesson("B", "expert", {**good_lesson(), "graded": []}),
               lesson("B", ab.REPLAY[0], {**good_lesson(), **missed,
                                          "longestMonologueSeconds": 600.0})]
    gates = {gate.name: gate for _, gate in ab.pass_bar(lessons, {}, [])}
    assert gates["gradeAgreement"].value == "0.71 over 7 marked answers"
    assert gates["gradeAgreement"].verdict == "FAIL"
    assert gates["longestMonologueSeconds"].verdict == "PASS"  # the replay is not held to it


def test_the_pass_bar_holds_arm_b_to_limits_and_to_arm_a() -> None:
    a = owners_session()
    lessons = [lesson("A", name, a) for name in ab.PROTOTYPE_SCENARIOS]
    lessons += [lesson("B", name, good_lesson()) for name in ab.PROTOTYPE_SCENARIOS]
    compiled = {"compile B describe-image": {"ran": True, "arm": "B", "runs": 2, "refused": 0,
                                             "problems": 0}}
    gates = {gate.name: gate for _, gate in ab.pass_bar(lessons, compiled, [("steady", 0)])}
    assert {g.verdict for g in gates.values()} == {"PASS", "OWED"}
    assert gates["turnsToFirstNewCheck (knows-early)"].verdict == "PASS"
    talk = gates["learnerTalkShare B >= A + gain"]
    assert talk.value == "describe-image: B 0.4 A 0.18 (one run)"
    bound = gates["echoAnswerable"].bound
    assert bound == f"<= maxEchoAnswerableShare {GATES['maxEchoAnswerableShare']}"
    # Arm B the owner's own session: it fails what the owner heard.
    lessons = [lesson("A", name, a) for name in ab.PROTOTYPE_SCENARIOS]
    lessons += [lesson("B", name, a) for name in ab.PROTOTYPE_SCENARIOS]
    failed = {gate.name for _, gate in ab.pass_bar(lessons, compiled, [("steady", 1)])
              if gate.verdict == "FAIL"}
    assert failed >= {
        "echoAnswerable", "trivialChecks", "buildsOnLearnerOrInstance",
        "max words between floors", "longestMonologueSeconds",
        "learnerTalkShare B >= A + gain", "inventedExamClaims",
        "redundantTeachMoves (knows-early)", "gradeAgreement", "real-path harness (LIMITS.slo)",
    }
    assert "median words between floors B <= A" not in failed  # no worse than itself


def test_a_spread_wider_than_the_difference_is_no_difference() -> None:
    def runs(arm: str, values: list[float]) -> list[ab.Lesson]:
        return [ab.Lesson(arm, "read-aloud", "expert", i, {}, {"learnerTurnsPerMinute": v})
                for i, v in enumerate(values)]

    # Two scenarios of one run each: what differs between them is no run-to-run spread.
    one = [ab.Lesson("A", "read-aloud", name, 1, {}, {"learnerTurnsPerMinute": v})
           for name, v in (("expert", 3.0), ("weak-learner", 2.0))]
    one += [ab.Lesson("B", "read-aloud", "expert", 1, {}, {"learnerTurnsPerMinute": 2.4})]
    gate = ab._against_a("turns", one, ab._nat("learnerTurnsPerMinute"),
                         lambda b, a, s: ab._no_worse(b, a, s, higher=True), "")
    assert gate.verdict == "FAIL" and gate.value == "read-aloud: B 2.4 A 2.5 (one run)"

    gate = ab._against_a("turns", runs("A", [3.0, 2.0]) + runs("B", [2.4, 2.6]),
                         ab._nat("learnerTurnsPerMinute"),
                         lambda b, a, s: ab._no_worse(b, a, s, higher=True), "")
    assert gate.verdict == "PASS" and "spread 1.0" in gate.value
    gate = ab._against_a("turns", runs("A", [3.0, 3.0]) + runs("B", [2.4, 2.6]),
                         ab._nat("learnerTurnsPerMinute"),
                         lambda b, a, s: ab._no_worse(b, a, s, higher=True), "")
    assert gate.verdict == "FAIL"


def test_report_only_writes_one_report_from_what_ran(tmp_path, capsys) -> None:
    plan = plan_of(tmp_path, "--documents", "describe-image", "--scenarios", "expert")
    for step in plan.steps:
        if step.kind == "measure":
            Path(step.output).parent.mkdir(parents=True, exist_ok=True)
            Path(step.output).write_text(json.dumps(good_lesson()), encoding="utf-8")
    assert ab.main([*args(tmp_path, "--documents", "describe-image", "--scenarios", "expert"),
                    "--report-only"]) == 1  # nothing compiled, no real-path run: not a pass
    report = json.loads((plan.folder / "report.json").read_text(encoding="utf-8"))
    verdicts = {g["name"]: g["verdict"] for g in report["passBar"]}
    assert verdicts[
        "every compile and regression succeeds, validate_v3 passes, no target degraded"
    ] == "MISSING"
    assert verdicts["echoAnswerable"] == "PASS"
    assert (plan.folder / "report.md").read_text(encoding="utf-8").startswith(
        "# A/B prototype round: ab-prototype")
    assert "PASS" in capsys.readouterr().out


def ready_arm(root: Path) -> Path:
    """A tree an arm can run in: the lab with its commands, and the web ingest's vite-node."""
    lab = root / "eval" / "tutor_lab"
    lab.mkdir(parents=True, exist_ok=True)
    (lab / "__main__.py").write_text('sub.add_parser("pipeline")\nsub.add_parser("lesson")\n',
                                     encoding="utf-8")
    bin_dir = root / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "vite-node.cmd").write_text("", encoding="utf-8")
    return root


def test_dry_run_prints_the_exact_commands_of_the_paid_run(tmp_path, capsys) -> None:
    runner = tmp_path / "labrun.py"
    runner.write_text("", encoding="utf-8")
    ready_arm(tmp_path / "a")
    ready_arm(tmp_path / "b")
    assert ab.main([*args(tmp_path, "--key-runner", str(runner), "--cap-usd", "6"),
                    "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    start = lines[lines.index(next(line for line in lines if line.startswith("command  "))) + 1]
    # The paid run starts through the key runner, in arm B's tree on its own worker code,
    # every choice of the dry run written out (no --dry-run, the cap, each PDF).
    q = ab._quoted
    assert q(str(runner)) in start and "-m eval.tutor_lab.ab --round prototype" in start
    assert f"cd {q(str(tmp_path / 'b'))} " in start and "--dry-run" not in start
    assert "--cap-usd 6.0" in start and start.count("--pdf ") == 2
    assert f"--arm-a {q(str(tmp_path / 'a'))}" in start
    plan = plan_of(tmp_path)
    numbered = [line for line in lines if line[:3].strip().isdigit() and "cd " in line]
    with_commands = [step for step in plan.steps if step.command]
    assert len(numbered) == len(with_commands)
    first = with_commands[0]
    source = Path(first.cwd) / "workers" / "agent" / "src"
    assert f"cd {q(first.cwd)} && PYTHONPATH={q(str(source))} " in numbered[0]
    assert "-m eval.tutor_lab pipeline --pdf" in numbered[0]
    assert not any(line.startswith("blocked") for line in lines)
    # A Windows path, with its spaces and backslashes, reaches a shell whole.
    assert q(r"C:\a b\x.py") == '"C:\\a b\\x.py"' and q("plain") == "plain"


def test_an_arm_that_cannot_run_its_steps_is_named_and_a_paid_run_refuses(tmp_path,
                                                                          capsys) -> None:
    ready_arm(tmp_path / "b")
    (tmp_path / "a").mkdir()
    ab.main([*args(tmp_path), "--dry-run"])
    blocked = [line for line in capsys.readouterr().out.splitlines()
               if line.startswith("blocked")]
    assert blocked == [f"blocked  arm A: no tutor lab at {tmp_path / 'a' / 'eval' / 'tutor_lab'}"]
    lab = ready_arm(tmp_path / "a")
    import shutil

    shutil.rmtree(lab / "node_modules")
    assert any("no node_modules" in line and "npm.cmd ci" in line
               for line in plan_of(tmp_path).blocked)
    with pytest.raises(SystemExit, match="cannot run its steps"):
        ab.main([*args(tmp_path), "--cap-usd", "1"])


def test_a_target_degraded_by_a_failed_call_fails_the_compile_gate(tmp_path) -> None:
    plan = plan_of(tmp_path, "--documents", "describe-image", "--arms", "B")
    (compile_step,) = [step for step in plan.steps if step.kind == "compile"]
    report = Path(compile_step.output) / "report.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    run = {"validation": [], "degraded": {"degraded": True, "targets": ["t3"],
                                          "degradedBy": ["t3: its author call failed"]}}
    report.write_text(json.dumps({"runs": [run, {"validation": []}], "refused": []}),
                      encoding="utf-8")
    compiled = ab.compiles(plan)
    (entry,) = compiled.values()
    assert entry["degradedTargets"] == ["t3"]
    gate = dict(ab.pass_bar([], compiled, []))["1. Compile"]
    assert gate.verdict == "FAIL"


def test_a_paid_run_needs_a_cap(tmp_path) -> None:
    with pytest.raises(SystemExit, match="--cap-usd"):
        ab.main(args(tmp_path))
