"""The A/B of the teaching redesign (REDESIGN 6.3): compile, teach, measure, compare, and
one report with the pass bar (REDESIGN 6.4) gate by gate.

Arm A is tcy-prod1 25d5676 from a clean export, compiling its own v2 plans; arm B is this
tree, the integration tip, compiling v3 plans. Each arm runs its own ``pipeline`` and
``lesson`` commands in its own tree, on its own worker code (``PYTHONPATH`` names the arm's
``workers/agent/src``), with the same PDFs, the same scenarios (this tree's, by path), and
the same learner and judge model. This tree then measures both arms' lessons with the same
code (``naturalness``; arm B's ``lesson`` already did) and holds arm B to the pass bar,
each bound read from ``LIMITS.lesson.gates``.

Money: every paid step reads the DeepSeek balance first and does not start under the
floor, and the run stops before a step whose estimate would take the spend past the cap
(the spend is the balance it started with less the balance now). A step whose output is
already there is not run again, so a stopped run resumes where it stopped. ``--dry-run``
prints the steps and the estimate and calls nothing; ``--report-only`` writes the report
from what is there.

    python -m eval.tutor_lab.ab --round prototype --dry-run
    python -m eval.tutor_lab.ab --round prototype --cap-usd 6 --pdf-root <main checkout> \\
        --python-a <worker python> --python-b <worker python>
    python -m eval.tutor_lab.ab --round prototype --report-only
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import statistics
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from tutor_agent.limits import LESSON, LIMITS, SLO

from eval.tutor_lab.common import SCENARIOS
from eval.tutor_lab.naturalness import Gate
from eval.tutor_lab.runtime import REPO_ROOT

GATES = LESSON["gates"]
#: Arm A's tree: tcy-prod1 25d5676, exported clean (REDESIGN 6.3).
ARM_A = Path(r"C:\rw\25d5676")
#: The script the lanes run lab commands through: it puts the main checkout's provider keys
#: in the command's environment and never prints them.
KEY_RUNNER = Path(r"C:\rw\labrun.py")
#: Where a document's PDF is looked for under each root: TCY's own content is in the repo;
#: the other chapters are TCY's PDFs, kept out of git.
PDF_DIRS = ("content/tcy", "tmp/lesson/StudyPlanner PDF Docs")
#: The balance under which no paid step starts: a dollar leaves room for a step already
#: running to finish. An operator's choice, not a lesson limit (``--balance-floor-usd``).
BALANCE_FLOOR_USD = 1.0
#: The share of a lab lesson's budget a regression compile may take, in compiles: a larger
#: document, through the compact and parts paths (REDESIGN 2.5).
REGRESSION_COMPILES = 2


@dataclass(frozen=True)
class Document:
    """A chapter the A/B teaches: its PDF's file name, and the scenarios written for it."""

    file: str
    variants: Mapping[str, str] = field(default_factory=dict)


DOCUMENTS = {
    "describe-image": Document("PTE_Describe_Image_Lesson_2026.pdf"),
    "read-aloud": Document("PTE_Read_Aloud_Concise_Chapter-3.pdf", {
        "knows-early": "knows-early-read-aloud",
        "strong-in-asides": "strong-in-asides-read-aloud",
    }),
    "multiple-choice": Document("PTE_Reading_Multiple_Choice_Single_Answer_Chapter.pdf"),
    "repeat-sentence": Document("PTE_Repeat_Sentence_Concise_Chapter.pdf"),
    "answer-short-question": Document("PTE_Answer_Short_Question_Lesson_2026.pdf"),
}
#: Scenarios whose lines are one document's: on another document with no variant of its
#: own the cell is skipped, and the plan says so.
WRITTEN_FOR = {
    "knows-early": "describe-image",
    "strong-in-asides": "describe-image",
    "di-replay-30b8ffda": "describe-image",
}
#: The owner's session through the redesign, read beside its journal: arm B, Describe Image.
REPLAY = ("di-replay-30b8ffda", "describe-image")
#: Answers whose verdict is known whatever question the tutor writes (gradeAgreement): arm B,
#: on every document of the round.
GRADED = "graded-answers"
#: The scenarios only arm B runs: no arm A lesson to hold them to, and none of the gates that
#: hold every lesson of a scenario the arms share.
B_ONLY = (REPLAY[0], GRADED)
#: The image the real-path harness runs in where this machine's own interpreter cannot run
#: the real session's native code (``--realpath-in``): the worker's verification image, the
#: tree mounted read-only and only the harness's output folder writable, no network.
REALPATH_IMAGE = "tutor-agent-verification:revamp"
#: The Docker context that image is in (``--docker-context``).
DOCKER_CONTEXT = "default"
#: What a child interpreter runs to learn whether the real session's native code runs on
#: this machine: the worker runtime the harness loads, and LiveKit's sentence splitter, which
#: the session's voice runs on every reply and which crashes an interpreter whose C++
#: runtime is too old (an Anaconda-based venv on Windows: exit 3221225477).
REALPATH_PROBE = (
    "from eval.tutor_lab.runtime import load_worker_runtime; load_worker_runtime(); "
    "from livekit.agents.tokenize import blingfire; "
    "blingfire.SentenceTokenizer().tokenize('One sentence. And another one.')"
)


@dataclass(frozen=True)
class Round:
    documents: tuple[str, ...]
    scenarios: tuple[str, ...]
    compiles: int
    runs: int


PROTOTYPE_SCENARIOS = ("tcy-feedback", "weak-learner", "expert", "knows-early", "because-what")
ROUNDS = {
    "prototype": Round(("describe-image", "read-aloud"), PROTOTYPE_SCENARIOS, 2, 1),
    "full": Round(tuple(DOCUMENTS), (*PROTOTYPE_SCENARIOS, "strong-in-asides", "fragments"),
                  2, 1),
}


# -- what it costs -----------------------------------------------------------------------


@dataclass(frozen=True)
class Tokens:
    prompt: int
    cached: int
    completion: int

    def usd(self, rate: Mapping[str, Any]) -> float:
        million = float(LIMITS["cost"]["tokensPerMillion"])
        return (
            (self.prompt - self.cached) * float(rate["inputUsdPerMillionTokens"])
            + self.cached * float(rate["cachedInputUsdPerMillionTokens"])
            + self.completion * float(rate["outputUsdPerMillionTokens"])
        ) / million


#: What a unit of paid work spends, from the lab's own recorded runs (each call's usage in
#: ``model-calls.jsonl`` and the pipeline's ``report.json`` under ``tmp/tutor-lab``, 20-30
#: Oct 2026). A lesson: the tutor and the learner of the longest Describe Image lesson the
#: lab recorded (``r4-describe-image``: 78 tutor and 36 learner calls).
LESSON_TOKENS = Tokens(686_256, 310_016, 14_803)
#: The judges every ``lesson`` command runs: the fidelity judge (r4) and the opening judge
#: (``v21c-di-student``).
LESSON_JUDGE_TOKENS = Tokens(103_637, 78_336, 5_573)
#: The naturalness judges of one lesson: about twelve checks, forty tutor turns and, for a
#: v2 arm, twenty learner turns, the document or the criteria cached after the first call
#: of each judge and a short JSON reply each. An estimate, not a measurement.
NATURALNESS_TOKENS = Tokens(250_000, 230_000, 8_000)
#: One compile of a chapter (``v21c-describe``: 18 calls).
COMPILE_TOKENS = Tokens(97_928, 0, 19_874)


def model_rate() -> dict[str, Any]:
    """The configured model's rate (``cost.modelRates``): the peak rate, so every estimate
    is an upper bound."""
    llm = LIMITS["session"]["providers"]["llm"]
    return next(r for r in LIMITS["cost"]["modelRates"]
                if r["provider"] == llm["provider"] and r["model"] == llm["model"])


def units(rate: Mapping[str, Any]) -> dict[str, float]:
    return {
        "lesson": LESSON_TOKENS.usd(rate) + LESSON_JUDGE_TOKENS.usd(rate),
        "naturalness": NATURALNESS_TOKENS.usd(rate),
        "compile": COMPILE_TOKENS.usd(rate),
    }


# -- the plan of runs ---------------------------------------------------------------------


@dataclass
class Step:
    """One thing the run does. ``estimate`` is in dollars; a step that costs nothing
    (the real-path harness, re-reading a measure, the report) is not paid."""

    kind: str
    arm: str
    document: str = ""
    scenario: str = ""
    run: int = 0
    estimate: float = 0.0
    command: list[str] = field(default_factory=list)
    cwd: str = ""
    output: str = ""
    #: The scenario the cell is reported under (``knows-early`` for its Read Aloud
    #: variant).
    cell: str = ""
    #: A measure step's lesson folder.
    lesson: str = ""
    #: The command runs in the real-path harness's Docker image, not on the arm's own
    #: interpreter (``--realpath-in``).
    docker: bool = False

    @property
    def paid(self) -> bool:
        return self.estimate > 0

    def done(self) -> bool:
        out = Path(self.output) if self.output else None
        if out is None:
            return False
        if self.kind in ("compile", "regression"):
            return (out / "report.json").is_file()
        if self.kind in LESSON_KINDS:
            return (out / "score.json").is_file()
        if self.kind == "realpath":
            return (out / "result.json").is_file()
        return out.is_file()


@dataclass
class Plan:
    label: str
    round: str
    arms: dict[str, Path]
    pythons: dict[str, str]
    documents: dict[str, Path | None]
    steps: list[Step]
    skipped: list[str]
    owed: list[str]
    units: dict[str, float]
    folder: Path
    #: What stops an arm from running its steps (no lab command in its tree, no web ingest
    #: to read a PDF with): a paid run refuses until each is put right.
    blocked: list[str] = field(default_factory=list)
    #: The paid run's own arguments, every choice the dry run made written out.
    argv: list[str] = field(default_factory=list)
    #: The script that runs a command with the provider keys in its environment, never
    #: printing them (``--key-runner``); None when there is none.
    key_runner: Path | None = None
    #: Where the real-path harness runs: ``host`` or ``docker``; "" when arm B is not run.
    realpath_on: str = ""


#: The commands an arm's harness must have for its steps.
ARM_COMMANDS = ("pipeline", "lesson")
#: The steps that teach a lesson: a cell both arms run, the owner's session replayed, and
#: the graded answers.
LESSON_KINDS = ("lesson", "replay", "graded")


def arm_blocked(arm: str, root: Path) -> list[str]:
    """What stops ``arm``'s tree from running its steps: the lab with its ``pipeline`` and
    ``lesson`` commands, and the web app's ingest under ``vite-node``, which reads a PDF
    the way the bench lane does (``ingest.py``) and needs the tree's own ``npm ci``."""
    main = root / "eval" / "tutor_lab" / "__main__.py"
    if not main.is_file():
        return [f"arm {arm}: no tutor lab at {main.parent}"]
    text = main.read_text(encoding="utf-8")
    found = [f"arm {arm}: its lab has no {name!r} command" for name in ARM_COMMANDS
             if f'"{name}"' not in text]
    bin_dir = root / "node_modules" / ".bin"
    if not any((bin_dir / name).exists() for name in ("vite-node.cmd", "vite-node")):
        found.append(f"arm {arm}: no node_modules in {root}: its ingest runs the web "
                     f"extractor under vite-node (run `npm.cmd ci` in {root})")
    return found


def paid_argv(args: argparse.Namespace, round_name: str, label: str,
              arms: Mapping[str, Path], pythons: Mapping[str, str],
              pdfs: Mapping[str, Path | None]) -> list[str]:
    """The arguments of the paid run this dry run plans, every choice written out (the
    arms, their interpreters, each document's PDF as found), so the paid run plans the
    same steps whoever starts it."""
    out = ["--round", round_name, "--name", label, "--arm-a", str(arms["A"]),
           "--arm-b", str(arms["B"]), "--python-a", pythons["A"], "--python-b", pythons["B"]]
    for flag in ("documents", "scenarios", "arms", "runs", "compiles"):
        value = getattr(args, flag, None)
        if value:
            out += [f"--{flag}", str(value)]
    out += [arg for name, pdf in pdfs.items() if pdf is not None
            for arg in ("--pdf", f"{name}={pdf}")]
    out += [arg for value in args.regression or [] for arg in ("--regression", value)]
    for flag, default in (("realpath_in", "auto"), ("realpath_image", REALPATH_IMAGE),
                          ("docker_context", DOCKER_CONTEXT)):
        value = getattr(args, flag, None)
        if value and value != default:
            out += [f"--{flag.replace('_', '-')}", str(value)]
    if args.balance_floor_usd != BALANCE_FLOOR_USD:
        out += ["--balance-floor-usd", str(args.balance_floor_usd)]
    out += ["--cap-usd", str(args.cap_usd) if args.cap_usd is not None else "<USD>"]
    return out


def scenario_for(scenario: str, document: str) -> str | None:
    """The scenario a cell runs: the document's own variant, the scenario itself, or None
    when its lines are another document's."""
    variant = DOCUMENTS[document].variants.get(scenario)
    if variant:
        return variant
    if WRITTEN_FOR.get(scenario, document) != document:
        return None
    return scenario


def find_pdf(name: str, roots: Sequence[Path], given: Mapping[str, str]) -> Path | None:
    if name in given:
        return Path(given[name]).resolve()
    file = DOCUMENTS[name].file
    for root in roots:
        for folder in PDF_DIRS:
            found = sorted((root / folder).rglob(file)) if (root / folder).is_dir() else []
            if found:
                return found[0].resolve()
    return None


def lab(python: str, *args: str) -> list[str]:
    return [python, "-m", "eval.tutor_lab", *args]


def host_runs_realpath(python: str, root: Path) -> bool:
    """Whether ``python`` runs the real session's native code in ``root``'s tree: the probe
    in a child process, whose crash cannot take this one down."""
    env = {**os.environ, "PYTHONPATH": str(root / "workers" / "agent" / "src")}
    try:
        probe = subprocess.run([python, "-c", REALPATH_PROBE], cwd=root, env=env,
                               capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


def realpath_in(args: argparse.Namespace, python: str, root: Path) -> str:
    """Where the real-path harness runs: ``host`` (arm B's own interpreter) or ``docker``
    (``REALPATH_IMAGE``). ``auto`` asks the host first and keeps it where it works."""
    chosen = getattr(args, "realpath_in", "auto") or "auto"
    if chosen != "auto":
        return chosen
    return "host" if host_runs_realpath(python, root) else "docker"


def docker_lab(root: Path, image: str, context: str, *args: str) -> list[str]:
    """The lab command ``args`` in ``image``: ``root`` mounted read-only at /workspace with
    its worker code on ``PYTHONPATH``, the real-path harness's output folder mounted
    writable over it, no network (nothing it runs calls a provider)."""
    output = root / "tmp" / "tutor-lab" / "realpath"
    return [
        "docker", "--context", context, "run", "--rm", "--network=none",
        "-e", "PYTHONPATH=/workspace/workers/agent/src", "-e", "PYTHONIOENCODING=utf-8",
        "-v", f"{root.as_posix()}:/workspace:ro",
        "-v", f"{output.as_posix()}:/workspace/tmp/tutor-lab/realpath",
        "-w", "/workspace", image, "python", "-m", "eval.tutor_lab", *args,
    ]


def out(arm_root: Path, kind: str, name: str) -> Path:
    """Where an arm's own harness writes a run: its tree's ``tmp/tutor-lab``."""
    return arm_root / "tmp" / "tutor-lab" / kind / name


def pairs(values: Iterable[str] | None, flag: str) -> dict[str, str]:
    found = {}
    for value in values or []:
        name, _, path = value.partition("=")
        if not name or not path:
            raise SystemExit(f"{flag} takes name=path, not {value!r}")
        found[name] = path
    return found


def build_plan(args: argparse.Namespace) -> Plan:
    chosen = ROUNDS[args.round]
    documents = _listed(args.documents, chosen.documents, DOCUMENTS)
    scenarios = _listed(args.scenarios, chosen.scenarios, None)
    compiles = args.compiles or chosen.compiles
    runs = args.runs or chosen.runs
    label = args.name or f"ab-{args.round}"
    arm_b = Path(args.arm_b).resolve()
    arms = {"A": Path(args.arm_a), "B": arm_b}
    wanted = [arm for arm in ("A", "B") if arm in (args.arms or "A,B").split(",")]
    pythons = {"A": args.python_a or sys.executable, "B": args.python_b or sys.executable}
    roots = [arm_b, arms["A"], *(Path(r) for r in args.pdf_root or [])]
    given = pairs(args.pdf, "--pdf")
    pdfs = {name: find_pdf(name, roots, given) for name in documents}
    cost = units(model_rate())
    steps: list[Step] = []
    compiled: dict[tuple[str, str], Path] = {}
    for arm in wanted:
        for name in documents:
            folder = out(arms[arm], "pipeline", f"{label}-{arm}-{name}")
            compiled[(arm, name)] = folder / "blueprint-1.json"
            steps.append(Step(
                "compile", arm, name, estimate=compiles * cost["compile"],
                command=lab(pythons[arm], "pipeline", "--pdf", str(pdfs[name] or name),
                            "--runs", str(compiles), "--name", folder.name),
                cwd=str(arms[arm]), output=str(folder),
            ))
    regressions = pairs(args.regression, "--regression")
    for name, path in regressions.items():
        folder = out(arm_b, "pipeline", f"{label}-regression-{name}")
        steps.append(Step(
            "regression", "B", name, estimate=REGRESSION_COMPILES * cost["compile"],
            command=lab(pythons["B"], "pipeline", "--pdf", str(Path(path).resolve()), "--runs",
                        "1", "--name", folder.name),
            cwd=str(arm_b), output=str(folder),
        ))
    skipped: list[str] = []
    folder = out(arm_b, "ab", label)
    cells = [(name, scenario) for name in documents for scenario in scenarios]
    if REPLAY[1] in documents and "B" in wanted:
        cells.append((REPLAY[1], REPLAY[0]))
    if "B" in wanted:
        cells += [(name, GRADED) for name in documents]
    for name, scenario in cells:
        chosen_scenario = scenario_for(scenario, name)
        if chosen_scenario is None:
            skipped.append(f"{scenario} on {name}: its lines are {WRITTEN_FOR[scenario]}'s "
                           "and it has no variant for this document")
            continue
        kind = ("replay" if (scenario, name) == (REPLAY[0], REPLAY[1])
                else "graded" if scenario == GRADED else "lesson")
        for arm in (["B"] if scenario in B_ONLY else wanted):
            for run in range(1, runs + 1):
                lesson = out(arms[arm], "lesson", f"{label}-{arm}-{name}-{scenario}-{run}")
                steps.append(Step(
                    kind, arm, name, chosen_scenario, run,
                    estimate=cost["lesson"] + (cost["naturalness"] if arm == "B" else 0.0),
                    command=lab(pythons[arm], "lesson", "--blueprint", str(compiled[(arm, name)]),
                                "--pdf", str(pdfs[name] or name), "--scenario",
                                str(SCENARIOS / chosen_scenario), "--name", lesson.name),
                    cwd=str(arms[arm]), output=str(lesson), cell=scenario,
                ))
                steps.append(Step(
                    "measure", arm, name, chosen_scenario, run,
                    # Arm B's lesson measured itself; arm A's is measured here.
                    estimate=cost["naturalness"] if arm == "A" else 0.0,
                    output=str(folder / "measures" / f"{lesson.name}.json"),
                    lesson=str(lesson), cell=scenario,
                ))
    realpath_on = ""
    if "B" in wanted:
        realpath_on = realpath_in(args, pythons["B"], arm_b)
        image = getattr(args, "realpath_image", None) or REALPATH_IMAGE
        context = getattr(args, "docker_context", None) or DOCKER_CONTEXT
        for scenario in sorted((SCENARIOS / "realpath").glob("*.json")):
            run_folder = out(arm_b, "realpath", f"{label}-{scenario.stem}")
            run_args = ("realpath", "--scenario", scenario.stem, "--name", run_folder.name)
            steps.append(Step(
                "realpath", "B", scenario=scenario.stem,
                command=(docker_lab(arm_b, image, context, *run_args)
                         if realpath_on == "docker" else lab(pythons["B"], *run_args)),
                cwd=str(arm_b), output=str(run_folder), docker=realpath_on == "docker",
            ))
    owed = [
        "7. Live: one local voice session on DeepSeek (Read Aloud) with the live driver, then "
        "the owner's own production session on Describe Image after deploy",
    ]
    if not regressions:
        owed.append("1. Compile-only regressions: the production Describe Image copy that "
                    "failed on IR roles and the Finance manual that truncated (--regression "
                    "name=path, the stored PDFs fetched read-only)")
    owed += [f"PDF for {name}: not found under {', '.join(str(r) for r in roots)} "
             f"(--pdf {name}=<path> or --pdf-root <dir>)" for name, pdf in pdfs.items()
             if pdf is None]
    if realpath_on == "docker" and shutil.which("docker") is None:
        owed.append("6. Real-path harness: this machine's interpreter cannot run the real "
                    "session's native code and docker is not on PATH (--realpath-in host to "
                    "try it anyway)")
    blocked = [line for arm in wanted for line in arm_blocked(arm, arms[arm])]
    runner = Path(args.key_runner) if getattr(args, "key_runner", None) else None
    return Plan(label, args.round, arms, pythons, pdfs, steps, skipped, owed, cost, folder,
                blocked, paid_argv(args, args.round, label, arms, pythons, pdfs),
                runner if runner is not None and runner.is_file() else None,
                realpath_on)


def _listed(value: str | None, default: Sequence[str], known: Mapping[str, Any] | None
            ) -> tuple[str, ...]:
    if not value:
        return tuple(default)
    names = tuple(v.strip() for v in value.split(",") if v.strip())
    unknown = [n for n in names if (known is not None and n not in known)
               or (known is None and not (SCENARIOS / f"{n}.json").is_file())]
    if unknown:
        raise SystemExit(f"unknown: {', '.join(unknown)}")
    return names


def print_plan(plan: Plan) -> None:
    rate = model_rate()
    llm = LIMITS["session"]["providers"]["llm"]
    print(f"A/B {plan.round} round '{plan.label}'")
    for arm, root in plan.arms.items():
        env = ("its .env" if (root / ".env").is_file()
               else "the provider keys from the key runner" if plan.key_runner is not None
               else "no .env: the provider keys must be in the environment")
        print(f"arm {arm}    {root} (python {plan.pythons[arm]}; {env})")
    for name, pdf in plan.documents.items():
        print(f"pdf      {name}: {pdf or 'NOT FOUND'}")
    if plan.realpath_on:
        where = ("in docker, this machine's interpreter cannot run the real session's native "
                 "code" if plan.realpath_on == "docker" else "on arm B's own interpreter")
        print(f"realpath {where}")
    print(
        f"rate     {llm['provider']}:{llm['model']} input ${rate['inputUsdPerMillionTokens']}/M, "
        f"cached ${rate['cachedInputUsdPerMillionTokens']}/M, output "
        f"${rate['outputUsdPerMillionTokens']}/M (the peak rate: an upper bound)"
    )
    print(
        f"units    a lesson ${plan.units['lesson']:.3f} (tutor, learner, fidelity and opening "
        f"judges), its naturalness judges ${plan.units['naturalness']:.3f}, a compile "
        f"${plan.units['compile']:.3f}"
    )
    print(f"{'#':>3}  {'step':<10} {'arm':<3} {'document':<22} {'scenario':<28} {'est $':>7}  "
          "state")
    for number, step in enumerate(plan.steps, 1):
        state = "done" if step.done() else "to run"
        print(f"{number:>3}  {step.kind:<10} {step.arm:<3} {step.document:<22} "
              f"{(step.scenario or '-'):<28} {step.estimate:>7.3f}  {state}")
    for line in plan.skipped:
        print(f"skipped  {line}")
    for line in plan.owed:
        print(f"owed     {line}")
    for line in plan.blocked:
        print(f"blocked  {line}")
    todo = [s for s in plan.steps if s.paid and not s.done()]
    by_kind: dict[str, float] = {}
    for step in todo:
        by_kind[step.kind] = by_kind.get(step.kind, 0.0) + step.estimate
    total = sum(by_kind.values())
    lessons = sum(1 for s in plan.steps if s.kind in LESSON_KINDS)
    compiles = sum(round(s.estimate / plan.units["compile"]) for s in plan.steps
                   if s.kind in ("compile", "regression"))
    print(
        f"estimate {len(todo)} paid steps to run (the plan holds {lessons} lessons and "
        f"{compiles} compiles' worth): ${total:.2f} "
        + "(" + ", ".join(f"{kind} ${usd:.2f}" for kind, usd in sorted(by_kind.items())) + ")"
    )
    print_commands(plan)


def _quoted(arg: str) -> str:
    """``arg`` as a shell reads it back whole: in double quotes when it holds a space or a
    backslash (a Windows path), which bash and cmd both keep as written."""
    return f'"{arg}"' if any(c in arg for c in ' \\"') else arg


def _env_line(root: Path, command: Sequence[str]) -> str:
    """``command`` as run in ``root``, on that tree's own worker code."""
    source = root / "workers" / "agent" / "src"
    line = " ".join(_quoted(str(arg)) for arg in command)
    return f"cd {_quoted(str(root))} && PYTHONPATH={_quoted(str(source))} {line}"


def print_commands(plan: Plan) -> None:
    """The commands the paid run is: the one that starts it (the provider keys reach it
    through the key runner and are never printed), then each step's own, as the run starts
    it in the arm's tree with that tree's worker code on ``PYTHONPATH``. A measure step
    runs inside the paid run's own process."""
    python = plan.pythons["B"]
    start = [python, "-m", "eval.tutor_lab.ab", *plan.argv]
    if plan.key_runner is not None:
        start = [python, str(plan.key_runner), *start]
    keys = ("with the provider keys from the key runner" if plan.key_runner is not None
            else "with DEEPSEEK_API_KEY in the environment (no key runner found)")
    print(f"command  the paid run, {keys}:")
    print(f"         {_env_line(plan.arms['B'], start)}")
    for number, step in enumerate(plan.steps, 1):
        if step.docker:
            # Git Bash rewrites a /workspace argument into a Windows path unless told not to.
            line = " ".join(_quoted(str(arg)) for arg in step.command)
            print(f"{number:>3}      cd {_quoted(step.cwd)} && MSYS_NO_PATHCONV=1 {line}")
        elif step.command:
            print(f"{number:>3}      {_env_line(Path(step.cwd), step.command)}")
        elif step.kind == "measure":
            print(f"{number:>3}      (in the paid run's process) naturalness.measure over "
                  f"{step.lesson}{' with the judge' if step.paid else ', copied'}")


# -- the balance --------------------------------------------------------------------------


def deepseek_balance(key: str, base_url: str) -> float | None:
    """The account's total balance in US dollars (``/user/balance``), None when it cannot be
    read. The key is sent and never printed or kept."""
    parsed = urlparse(base_url)
    request = urllib.request.Request(
        f"{parsed.scheme}://{parsed.netloc}/user/balance",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            read = json.load(reply)
    except Exception:  # noqa: BLE001 - an unreadable balance stops the run, never passes
        return None
    if not read.get("is_available", True):
        return 0.0
    found = [float(info.get("total_balance") or 0) for info in read.get("balance_infos") or []
             if info.get("currency") == "USD"]
    return sum(found) if found else None


def configured_balance() -> float | None:
    """The balance of the key the lab's model calls are billed to (the worker's settings,
    which read it from the environment the way a session does)."""
    from eval.tutor_lab.common import settings

    try:
        key = settings().deepseek_api_key
    except Exception:  # noqa: BLE001 - settings that cannot load leave the balance unknown
        return None
    return deepseek_balance(key, LIMITS["session"]["providers"]["llm"]["baseUrl"])


# -- running it ---------------------------------------------------------------------------


@dataclass
class Outcome:
    step: int
    kind: str
    status: str
    detail: str = ""


def execute(
    plan: Plan,
    *,
    cap: float,
    floor: float,
    balance: Callable[[], float | None],
    run_step: Callable[[Step], tuple[str, str]],
) -> tuple[list[Outcome], dict[str, float | None]]:
    """Run the plan's steps in order. Before a paid step the balance is read: unknown or
    under ``floor``, or the spend so far plus the step's estimate past ``cap``, and the run
    stops there. A step already done is not run again."""
    outcomes: list[Outcome] = []
    start = now = None
    for number, step in enumerate(plan.steps, 1):
        if step.done():
            outcomes.append(Outcome(number, step.kind, "done"))
            continue
        if step.paid:
            now = balance()
            start = now if start is None else start
            spent = (start - now) if start is not None and now is not None else 0.0
            reason = (
                "the balance could not be read" if now is None
                else f"the balance ${now:.2f} is under the floor ${floor:.2f}" if now < floor
                else f"${spent:.2f} spent and this step's ${step.estimate:.2f} would pass the "
                f"cap ${cap:.2f}" if spent + step.estimate > cap
                else ""
            )
            if reason:
                outcomes.append(Outcome(number, step.kind, "stopped", reason))
                print(f"stopped  before step {number} ({step.kind}): {reason}")
                break
        status, detail = run_step(step)
        outcomes.append(Outcome(number, step.kind, status, detail))
        print(f"step {number:>3} {step.kind:<10} {step.arm} {step.document} {step.scenario} "
              f"{status}{': ' + detail if detail else ''}", flush=True)
    end = balance() if start is not None else None
    spend = {"startUsd": start, "endUsd": end,
             "spentUsd": round(start - end, 4) if start is not None and end is not None else None}
    return outcomes, spend


def subprocess_step(plan: Plan, step: Step) -> tuple[str, str]:
    """Run an arm's own harness command in its tree, on its own worker code."""
    if step.kind == "measure":
        return measure_step(plan, step)
    if step.kind in LESSON_KINDS:
        blueprint = Path(step.command[step.command.index("--blueprint") + 1])
        if not blueprint.is_file():
            return "blocked", f"no plan at {blueprint} (its compile failed or did not run)"
    if step.docker:
        # The output folder the image writes through must be there before it is mounted.
        Path(step.output).parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONPATH": str(Path(step.cwd) / "workers" / "agent" / "src"),
           "PYTHONIOENCODING": "utf-8"}
    log = plan.folder / "logs" / f"{Path(step.output).name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as sink:
        code = subprocess.call(step.command, cwd=step.cwd, env=env, stdout=sink,
                               stderr=subprocess.STDOUT)
    if step.done():
        return "ok", f"exit {code}; {log.name}"
    return "failed", f"exit {code}, no output; {log.name}"


def measure_step(plan: Plan, step: Step) -> tuple[str, str]:
    """This tree's measures over an arm's lesson: arm B's, already measured by its own
    ``lesson``, are copied; arm A's are measured here, the live guard holding them to the
    fidelity block arm B's compile of the same document computed."""
    lesson = Path(step.lesson)
    if not (lesson / "score.json").is_file():
        return "blocked", "the lesson did not run"
    score = read(lesson / "score.json")
    target = Path(step.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    if step.arm == "B":
        if "naturalness" not in score:
            return "failed", "arm B's lesson has no naturalness measures"
        write(target, score["naturalness"])
        return "ok", "copied"
    from eval.tutor_lab import naturalness
    from eval.tutor_lab.common import RecordingModel, TutorModel

    plan_a = lesson_blueprint(plan, step)
    fidelity = None
    plan_b = out(plan.arms["B"], "pipeline", f"{plan.label}-B-{step.document}") / "blueprint-1.json"
    if plan_b.is_file():
        fidelity = read(plan_b).get("fidelity") or None
    report = asyncio.run(naturalness.measure(
        naturalness.from_lesson(read(lesson / "result.json"), read(plan_a),
                                scenario=read(SCENARIOS / f"{step.scenario}.json")),
        RecordingModel(TutorModel(), lesson / "model-calls.jsonl", role="naturalness"),
        document=document_paragraphs(plan, step.document),
        guard=naturalness.live_guard(), fidelity=fidelity,
    ))
    write(target, report)
    return "ok", "measured"


def lesson_blueprint(plan: Plan, step: Step) -> Path:
    return out(plan.arms[step.arm], "pipeline", f"{plan.label}-{step.arm}-{step.document}"
               ) / "blueprint-1.json"


_PARAGRAPHS: dict[str, list[tuple[str, str]]] = {}


def document_paragraphs(plan: Plan, name: str) -> list[tuple[str, str]]:
    """The document's paragraphs through the real ingest, once per document."""
    if name not in _PARAGRAPHS:
        from eval.tutor_lab.common import load_source

        pdf = plan.documents.get(name)
        if pdf is None:
            return []
        source, _, _ = load_source(argparse.Namespace(
            pdf=str(pdf), minutes=20, learner_name="Rakesh", source_id=None))
        _PARAGRAPHS[name] = [(p.id, p.text) for p in source.paragraphs]
    return _PARAGRAPHS[name]


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str),
                    encoding="utf-8")


# -- comparing the arms: the pass bar -----------------------------------------------------


@dataclass
class Lesson:
    """One lesson of one arm, as the report reads it."""

    arm: str
    document: str
    scenario: str
    run: int
    score: dict[str, Any]
    natural: dict[str, Any]


def collect(plan: Plan) -> list[Lesson]:
    found = []
    for step in plan.steps:
        if step.kind != "measure" or not Path(step.output).is_file():
            continue
        score_path = Path(step.lesson) / "score.json"
        found.append(Lesson(step.arm, step.document, step.cell, step.run,
                            read(score_path) if score_path.is_file() else {},
                            read(Path(step.output))))
    return found


def compiles(plan: Plan) -> dict[str, dict[str, Any]]:
    """Each compile step's outcome: its runs, refusals and plan problems."""
    found = {}
    for step in plan.steps:
        if step.kind not in ("compile", "regression"):
            continue
        report = Path(step.output) / "report.json"
        if not report.is_file():
            found[f"{step.kind} {step.arm} {step.document}"] = {"ran": False, "arm": step.arm}
            continue
        read_report = read(report)
        runs = read_report.get("runs") or []
        found[f"{step.kind} {step.arm} {step.document}"] = {
            "ran": True, "arm": step.arm, "runs": len(runs),
            "refused": len(read_report.get("refused") or []),
            "problems": sum(len(r.get("validation") or []) for r in runs),
            # The targets a failed call degraded (``pipeline.degraded``); an arm A report
            # predates the field and reports none.
            "degradedTargets": sorted({
                t for r in runs for t in (r.get("degraded") or {}).get("targets") or []
            }),
        }
    return found


def _mean(values: Sequence[float]) -> float | None:
    return round(statistics.mean(values), 3) if values else None


def _spread(values: Sequence[float]) -> float | None:
    return round(max(values) - min(values), 3) if len(values) > 1 else None


def _values(lessons: Iterable[Lesson], read_one: Callable[[Lesson], Any]) -> list[float]:
    out_values = []
    for lesson in lessons:
        value = read_one(lesson)
        if isinstance(value, int | float) and not isinstance(value, bool):
            out_values.append(float(value))
    return out_values


def _every(name: str, lessons: Sequence[Lesson], read_one: Callable[[Lesson], Any],
           ok: Callable[[float], bool], bound: str) -> Gate:
    """A gate every lesson in ``lessons`` must hold; the worst value is reported."""
    if not lessons:
        return Gate(name, None, bound, "MISSING")
    values = [read_one(lesson) for lesson in lessons]
    if any(v is None for v in values):
        return Gate(name, None, bound, "MISSING")
    failed = [f"{x.document}/{x.scenario}#{x.run}={v}"
              for x, v in zip(lessons, values, strict=True) if not ok(v)]
    return Gate(name, failed or f"all {len(values)} hold", bound, "FAIL" if failed else "PASS")


def _pooled(name: str, lessons: Sequence[Lesson], flag: Callable[[dict], bool],
            ok: Callable[[float], bool], bound: str) -> Gate:
    """A share over every judged check of ``lessons``."""
    checks = [c for lesson in lessons for c in lesson.natural.get("checks") or []
              if "buildsOn" in c]
    if not checks:
        return Gate(name, None, bound, "MISSING")
    share = round(sum(flag(c) for c in checks) / len(checks), 2)
    return Gate(name, f"{share} over {len(checks)} checks", bound,
                "PASS" if ok(share) else "FAIL")


def _against_a(name: str, lessons: Sequence[Lesson], read_one: Callable[[Lesson], Any],
               holds: Callable[[float, float, float | None], bool], bound: str) -> Gate:
    """A comparison of arm B's mean with arm A's, per document, over its scenarios. A
    difference inside one run's spread on that document's cells (the widest of either arm's
    runs of one scenario) is read as no difference (``holds`` gets the spread); with one run
    a cell there is no spread."""
    found, failed = [], []
    for document in sorted({lesson.document for lesson in lessons}):
        a = _values([x for x in lessons if x.arm == "A" and x.document == document], read_one)
        b = _values([x for x in lessons if x.arm == "B" and x.document == document], read_one)
        if not a or not b:
            continue
        spreads = [
            _spread(_values([x for x in lessons if (x.arm, x.document, x.scenario)
                             == (arm, document, scenario)], read_one))
            for arm in ("A", "B")
            for scenario in {x.scenario for x in lessons if x.document == document}
        ]
        spread = max((s for s in spreads if s is not None), default=None)
        mean_a, mean_b = _mean(a), _mean(b)
        assert mean_a is not None and mean_b is not None
        found.append(f"{document}: B {mean_b} A {mean_a}"
                     + (f" spread {spread}" if spread is not None else " (one run)"))
        if not holds(mean_b, mean_a, spread):
            failed.append(document)
    if not found:
        return Gate(name, None, bound, "MISSING")
    return Gate(name, "; ".join(found), bound, "FAIL" if failed else "PASS")


def _no_worse(b: float, a: float, spread: float | None, *, higher: bool) -> bool:
    if (b >= a) if higher else (b <= a):
        return True
    return spread is not None and abs(b - a) <= spread


def _nat(name: str) -> Callable[[Lesson], Any]:
    return lambda lesson: lesson.natural.get(name)


def _score(*path: str) -> Callable[[Lesson], Any]:
    def read_one(lesson: Lesson) -> Any:
        value: Any = lesson.score
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        return value
    return read_one


def pass_bar(lessons: Sequence[Lesson], compiled: Mapping[str, Mapping[str, Any]],
             realpath: Sequence[tuple[str, int | None]]) -> list[tuple[str, Gate]]:
    """REDESIGN 6.4, gate by gate, on arm B (and arm A where B is held to it). Every bound
    is ``LIMITS``'; a zero is "none allowed"."""
    b = [lesson for lesson in lessons if lesson.arm == "B"]
    named = [lesson for lesson in b if lesson.scenario not in B_ONLY]
    shared = [lesson for lesson in lessons if lesson.scenario not in B_ONLY]

    def scenario(name: str) -> list[Lesson]:
        return [lesson for lesson in named if lesson.scenario == name]

    none = "none"
    mine = {key: c for key, c in compiled.items() if c.get("arm") == "B"}
    unrun = [key for key, c in mine.items() if not c.get("ran")]
    compile_failed = [key for key, c in mine.items() if c.get("ran")
                      and (c.get("refused") or c.get("problems") or not c.get("runs")
                           or c.get("degradedTargets"))]
    gates: list[tuple[str, Gate]] = [
        ("1. Compile", Gate(
            "every compile and regression succeeds, validate_v3 passes, no target degraded",
            compile_failed or unrun or f"{len(mine)} compile steps", none,
            "FAIL" if compile_failed else "MISSING" if unrun or not mine else "PASS")),
        ("2. Fidelity", _every("inventedExamFacts", named, _score("fidelity", "inventedExamFacts"),
                               lambda v: v == 0, none)),
        ("2. Fidelity", _every("ordinalErrors", named, _nat("ordinalErrors"),
                               lambda v: v == 0, "none heard")),
        ("2. Fidelity", _every("numberErrors", named, _nat("numberErrors"),
                               lambda v: v == 0, "none heard")),
        ("2. Fidelity", _every("inventedExamClaims", named, _nat("inventedExamClaims"),
                               lambda v: v == 0, none)),
        ("2. Fidelity", _every("checkInventsMaterial", named, _nat("checkInventsMaterial"),
                               lambda v: v == 0, none)),
        ("2. Fidelity", _against_a(
            "groundedShare B >= A", shared,
            _score("fidelity", "groundedShare"),
            lambda mb, ma, s: _no_worse(mb, ma, s, higher=True), "per document")),
        ("2. Fidelity", _every("falseCuts", named, _nat("falseCuts"),
                               lambda v: v <= GATES["maxFalseCutsPerLesson"],
                               f"<= maxFalseCutsPerLesson {GATES['maxFalseCutsPerLesson']}")),
        ("3. Naturalness", _pooled("echoAnswerable", named, lambda c: c["echoAnswerable"],
                                   lambda v: v <= GATES["maxEchoAnswerableShare"],
                                   f"<= maxEchoAnswerableShare {GATES['maxEchoAnswerableShare']}")),
        ("3. Naturalness", _pooled("trivialChecks", named, lambda c: c["trivial"],
                                   lambda v: v <= GATES["maxTrivialCheckShare"],
                                   f"<= maxTrivialCheckShare {GATES['maxTrivialCheckShare']}")),
        ("3. Naturalness", _pooled(
            "buildsOnLearnerOrInstance", named,
            lambda c: c["buildsOn"] in ("learner", "instance"),
            lambda v: v >= GATES["minChecksOnLearnerOrInstance"],
            f">= minChecksOnLearnerOrInstance {GATES['minChecksOnLearnerOrInstance']}")),
        ("3. Naturalness", _against_a(
            "median words between floors B <= A", shared,
            lambda x: (x.natural.get("wordsBetweenFloors") or {}).get("median"),
            lambda mb, ma, s: _no_worse(mb, ma, s, higher=False), "per document")),
        ("3. Naturalness", _every(
            "max words between floors", named,
            lambda x: (x.natural.get("wordsBetweenFloors") or {}).get("max"),
            lambda v: v <= GATES["maxTutorWordsBetweenFloors"],
            f"<= maxTutorWordsBetweenFloors {GATES['maxTutorWordsBetweenFloors']}")),
        ("3. Naturalness", _every("longestMonologueSeconds", named,
                                  _nat("longestMonologueSeconds"),
                                  lambda v: v <= GATES["maxMonologueSeconds"],
                                  f"<= maxMonologueSeconds {GATES['maxMonologueSeconds']}")),
        ("3. Naturalness", _against_a(
            "learnerTalkShare B >= A + gain", shared,
            _nat("learnerTalkShare"),
            lambda mb, ma, s: mb - ma >= GATES["minLearnerTalkShareGain"],
            f"minLearnerTalkShareGain {GATES['minLearnerTalkShareGain']}")),
        ("3. Naturalness", _against_a(
            "learner turns per minute B >= A", shared,
            _nat("learnerTurnsPerMinute"),
            lambda mb, ma, s: _no_worse(mb, ma, s, higher=True), "per document")),
        ("4. Prior knowledge", _every(
            "redundantTeachMoves (knows-early)", scenario("knows-early"),
            _nat("redundantTeachMoves"), lambda v: v <= GATES["maxRedundantTeachMoves"],
            f"<= maxRedundantTeachMoves {GATES['maxRedundantTeachMoves']}")),
        ("4. Prior knowledge", _every(
            "turnsToFirstNewCheck (knows-early)", scenario("knows-early"),
            _nat("turnsToFirstNewCheck"), lambda v: v <= GATES["maxTurnsToFirstNewCheck"],
            f"<= maxTurnsToFirstNewCheck {GATES['maxTurnsToFirstNewCheck']}")),
        ("5. Length", _every(
            "virtual minutes (weak-learner, DI and RA)",
            [x for x in scenario("weak-learner") if x.document in ("describe-image",
                                                                   "read-aloud")],
            _score("lesson", "estimatedMinutes"), lambda v: v <= GATES["maxWeakLearnerMinutes"],
            f"<= maxWeakLearnerMinutes {GATES['maxWeakLearnerMinutes']}")),
        ("5. Length", _every(
            "median checksPerTarget (weak-learner)", scenario("weak-learner"),
            lambda x: (x.natural.get("checksPerTarget") or {}).get("median"),
            lambda v: v <= GATES["maxMedianChecksPerTarget"],
            f"<= maxMedianChecksPerTarget {GATES['maxMedianChecksPerTarget']}")),
        ("6. Mechanics", _every("silent turns", named, _score("conversation", "silentTurns"),
                                lambda v: v <= SLO["maxSilentTurns"],
                                f"<= slo.maxSilentTurns {SLO['maxSilentTurns']}")),
        ("6. Mechanics", _every(
            "hand-overs without repair", named,
            _score("conversation", "handedOverWithoutRepair"),
            lambda v: v >= GATES["minHandedOverWithoutRepair"],
            f">= minHandedOverWithoutRepair {GATES['minHandedOverWithoutRepair']}")),
        ("6. Mechanics", _every(
            "forbidden praise", named,
            lambda x: len(_score("questions", "praiseWithoutCorrect")(x) or [])
            if x.score else None, lambda v: v == 0, none)),
        ("6. Mechanics", _every(
            "task gates", named,
            lambda x: len(_score("tasks", "gatesFailed")(x) or []) if x.score else None,
            lambda v: v == 0, "LIMITS.lesson.gates.taskGates")),
        ("6. Mechanics", _grade_agreement(b)),
        ("6. Mechanics", Gate(
            "real-path harness (LIMITS.slo)",
            [f"{name} exit {code}" for name, code in realpath] or None, "every scenario exits 0",
            "MISSING" if not realpath or any(code is None for _, code in realpath)
            else "PASS" if all(code == 0 for _, code in realpath) else "FAIL")),
        ("7. Live", Gate("one local voice session, then the owner's own", None,
                         "by hand", "OWED")),
    ]
    return gates


def _grade_agreement(lessons: Sequence[Lesson]) -> Gate:
    """The assessor's verdict against its author's mark, over every marked answer of arm B's
    lessons: ``graded-answers`` marks five a lesson, by what each meets of the question the
    tutor wrote."""
    graded = [g for lesson in lessons for g in lesson.natural.get("graded") or []]
    bound = f">= minGradeAgreement {GATES['minGradeAgreement']}"
    if not graded:
        return Gate("gradeAgreement", None, bound, "MISSING")
    share = round(sum(g["agrees"] for g in graded) / len(graded), 2)
    return Gate("gradeAgreement", f"{share} over {len(graded)} marked answers", bound,
                "PASS" if share >= GATES["minGradeAgreement"] else "FAIL")


def realpath_codes(plan: Plan) -> list[tuple[str, int | None]]:
    """Each real-path scenario and whether it held ``LIMITS.slo`` (its result's gates)."""
    found = []
    for step in plan.steps:
        if step.kind != "realpath":
            continue
        result = Path(step.output) / "result.json"
        if not result.is_file():
            found.append((step.scenario, None))
            continue
        found.append((step.scenario, 0 if read(result).get("passed") else 1))
    return found


def cells(lessons: Sequence[Lesson]) -> list[dict[str, Any]]:
    """Each document and scenario, the arms side by side: means, spreads, run counts."""
    measures = {
        "echoAnswerable": _nat("echoAnswerable"), "trivialChecks": _nat("trivialChecks"),
        "buildsOnLearnerOrInstance": _nat("buildsOnLearnerOrInstance"),
        "inventedExamClaims": _nat("inventedExamClaims"),
        "elaborations": _nat("elaborations"),
        "wordsBetweenFloorsMedian": lambda x: (x.natural.get("wordsBetweenFloors") or {}
                                               ).get("median"),
        "longestMonologueSeconds": _nat("longestMonologueSeconds"),
        "learnerTalkShare": _nat("learnerTalkShare"),
        "learnerTurnsPerMinute": _nat("learnerTurnsPerMinute"),
        "redundantTeachMoves": _nat("redundantTeachMoves"),
        "checksPerTargetMedian": lambda x: (x.natural.get("checksPerTarget") or {}).get("median"),
        "minutes": _score("lesson", "estimatedMinutes"),
        "groundedShare": _score("fidelity", "groundedShare"),
    }
    rows = []
    for document, scenario in sorted({(x.document, x.scenario) for x in lessons}):
        row: dict[str, Any] = {"document": document, "scenario": scenario}
        for arm in ("A", "B"):
            mine = [x for x in lessons if (x.arm, x.document, x.scenario) == (arm, document,
                                                                              scenario)]
            row[arm] = {"runs": len(mine), **{
                name: {"mean": _mean(_values(mine, how)), "spread": _spread(_values(mine, how))}
                for name, how in measures.items()
            }}
        rows.append(row)
    return rows


def report(plan: Plan, outcomes: Sequence[Outcome] = (),
           spend: Mapping[str, Any] | None = None) -> int:
    """The one report: the pass bar gate by gate, the cells side by side, what ran, what
    was skipped and what is owed. Returns 0 when every gate passes."""
    lessons = collect(plan)
    gates = pass_bar(lessons, compiles(plan), realpath_codes(plan))
    plan.folder.mkdir(parents=True, exist_ok=True)
    write(plan.folder / "report.json", {
        "round": plan.round, "label": plan.label,
        "arms": {k: str(v) for k, v in plan.arms.items()},
        "documents": {k: str(v) if v else None for k, v in plan.documents.items()},
        "passBar": [{"section": section, **asdict(gate)} for section, gate in gates],
        "cells": cells(lessons), "compiles": compiles(plan),
        "steps": [asdict(o) for o in outcomes], "spend": dict(spend or {}),
        "skipped": plan.skipped, "owed": plan.owed,
    })
    lines = [f"# A/B {plan.round} round: {plan.label}", "",
             f"Arm A `{plan.arms['A']}`, arm B `{plan.arms['B']}`. "
             f"{len(lessons)} lessons measured.", ""]
    if spend:
        lines += [f"Spend: ${spend.get('spentUsd')} (balance ${spend.get('startUsd')} to "
                  f"${spend.get('endUsd')}).", ""]
    lines += ["## Pass bar (REDESIGN 6.4)", "", "| Section | Gate | Value | Bound | Verdict |",
              "|---|---|---|---|---|"]
    for section, gate in gates:
        lines.append(f"| {section} | {gate.name} | {gate.value} | {gate.bound} | "
                     f"**{gate.verdict}** |")
    lines += ["", "## Cells", "", "| Document | Scenario | Measure | A | B |",
              "|---|---|---|---|---|"]
    for row in cells(lessons):
        for name in row["B"]:
            if name == "runs":
                continue
            a, b = row["A"][name], row["B"][name]
            lines.append(f"| {row['document']} | {row['scenario']} | {name} | "
                         f"{a['mean']} | {b['mean']} |")
    lines += ["", "## Skipped and owed", ""]
    lines += [f"- skipped: {line}" for line in plan.skipped]
    lines += [f"- owed: {line}" for line in plan.owed]
    (plan.folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for section, gate in gates:
        print(f"{gate.verdict:<8} {section:<18} {gate.name} = {gate.value} ({gate.bound})")
    print(f"report   {plan.folder}")
    return 0 if all(gate.verdict == "PASS" for _, gate in gates
                    if gate.verdict not in ("REPORTED", "OWED")) else 1


# -- the command --------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    found = argparse.ArgumentParser(prog="python -m eval.tutor_lab.ab", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    found.add_argument("--round", choices=sorted(ROUNDS), default="prototype")
    found.add_argument("--documents", help="a subset, comma-separated: "
                       + ", ".join(DOCUMENTS))
    found.add_argument("--scenarios", help="a subset of the round's scenarios, comma-separated")
    found.add_argument("--arms", default="A,B", help="A, B or A,B")
    found.add_argument("--runs", type=int, help="lessons per arm per cell (the round's: 1)")
    found.add_argument("--compiles", type=int, help="compiles per arm per document (2)")
    found.add_argument("--arm-a", default=str(ARM_A), help="arm A's tree (25d5676, exported)")
    found.add_argument("--arm-b", default=str(REPO_ROOT), help="arm B's tree (this one)")
    found.add_argument("--python-a", help="arm A's worker interpreter (default: this one)")
    found.add_argument("--python-b", help="arm B's worker interpreter (default: this one)")
    found.add_argument("--pdf", action="append", help="name=path: a document's PDF")
    found.add_argument("--pdf-root", action="append",
                       help="another tree to look for the PDFs in (content/tcy, "
                       "tmp/lesson/StudyPlanner PDF Docs)")
    found.add_argument("--regression", action="append",
                       help="name=path: a compile-only regression PDF (arm B)")
    found.add_argument("--cap-usd", type=float,
                       help="the most the run may spend; a paid run needs one")
    found.add_argument("--balance-floor-usd", type=float, default=BALANCE_FLOOR_USD)
    found.add_argument("--name", help="the run's label (default ab-<round>)")
    found.add_argument("--realpath-in", choices=("auto", "host", "docker"), default="auto",
                       help="where the real-path harness runs: arm B's own interpreter, the "
                       "worker's verification image, or (auto) the host where its native "
                       "code runs, else docker")
    found.add_argument("--realpath-image", default=REALPATH_IMAGE,
                       help="the image the real-path harness runs in under docker")
    found.add_argument("--docker-context", default=DOCKER_CONTEXT,
                       help="the Docker context that image is in")
    found.add_argument("--key-runner", default=str(KEY_RUNNER),
                       help="a script that runs a command with the provider keys in its "
                       "environment, never printing them (the dry run prints the paid "
                       "run's command through it)")
    found.add_argument("--dry-run", action="store_true",
                       help="print the plan of runs and the cost estimate; call nothing")
    found.add_argument("--report-only", action="store_true",
                       help="write the report from what has run; call nothing")
    return found


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    plan = build_plan(args)
    print_plan(plan)
    if args.dry_run:
        return 0
    if args.report_only:
        return report(plan)
    if args.cap_usd is None:
        raise SystemExit("a paid run needs --cap-usd (the owner's approved budget)")
    if any(pdf is None for pdf in plan.documents.values()):
        raise SystemExit("a document's PDF is missing: see 'owed' above")
    if plan.blocked:
        raise SystemExit("an arm cannot run its steps: see 'blocked' above")
    from eval.tutor_lab.runtime import load_worker_runtime

    load_worker_runtime()
    outcomes, spend = execute(
        plan, cap=args.cap_usd, floor=args.balance_floor_usd, balance=configured_balance,
        run_step=lambda step: subprocess_step(plan, step),
    )
    return report(plan, outcomes, spend)


if __name__ == "__main__":
    sys.exit(main())
