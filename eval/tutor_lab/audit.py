"""The redesign's measures over what already happened: a real session, or a lab lesson.

``audit`` reads real sessions' turn journals, each with the plan the session was pinned to
and, for a v3 session, its saved lesson (whose engine names the checks asked and the
credits given). The exports are made read-only by whoever pulls them (``session_turns``,
``lesson_plans``, ``session_checkpoints``); this command only reads files, and nothing it
writes or prints holds a word the learner said: the judges read the learner's words, the
report keeps criterion ids, counts and the tutor's own sentences. The judge model is
called without a call log, since its requests hold the learner's words.

``measure`` re-measures a lab lesson folder (``result.json``) with this tree's measures,
whichever arm's harness taught it: the A/B measures both arms this way.

    python -m eval.tutor_lab audit --session <dir> [--session <dir> ...] [--pdf <file>]
    python -m eval.tutor_lab audit --journal journal.json --plan plan.json [--checkpoint c.json]
    python -m eval.tutor_lab measure --lesson tmp/tutor-lab/lesson/<name> --blueprint <plan>

A session folder holds ``journal.json`` (the rows, in turn order), ``plan.json`` (the plan,
or ``{"blueprint": ...}``) and optionally ``checkpoint.json``.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from eval.tutor_lab import naturalness
from eval.tutor_lab.common import out_dir, write_json


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def session_files(args: Any) -> list[tuple[str, Path, Path, Path | None]]:
    """``(name, journal, plan, checkpoint)`` for each session the arguments name."""
    found = []
    for folder in getattr(args, "session", None) or []:
        folder = Path(folder)
        checkpoint = folder / "checkpoint.json"
        found.append((folder.name, folder / "journal.json", folder / "plan.json",
                      checkpoint if checkpoint.is_file() else None))
    if getattr(args, "journal", None):
        if not getattr(args, "plan", None):
            raise SystemExit("--journal needs --plan: the plan the session was pinned to")
        found.append((Path(args.journal).stem, Path(args.journal), Path(args.plan),
                      Path(args.checkpoint) if getattr(args, "checkpoint", None) else None))
    if not found:
        raise SystemExit("give --session <dir> or --journal <file> --plan <file>")
    return found


def expectations(pairs: list[str] | None) -> dict[str, str]:
    """``check=verdict`` pairs a reader marks, for gradeAgreement on a session."""
    marks = {}
    for pair in pairs or []:
        check, _, verdict = pair.partition("=")
        if not check or not verdict:
            raise SystemExit(f"--expect takes check=verdict, not {pair!r}")
        marks[check] = verdict
    return marks


def document_of(args: Any) -> list[tuple[str, str]]:
    """The lesson document's paragraphs, through the real ingest, when ``--pdf`` is given."""
    if not getattr(args, "pdf", None):
        return []
    from eval.tutor_lab.common import load_source

    source, _, _ = load_source(args)
    return [(p.id, p.text) for p in source.paragraphs]


def fidelity_of(args: Any) -> dict[str, Any] | None:
    """The fidelity block the guard holds a v2 run's sentences to: a v3 plan of the same
    document (``--fidelity-from``), whose block code computed from that document."""
    path = getattr(args, "fidelity_from", None)
    if not path:
        return None
    plan = read_json(Path(path))
    return dict(plan.get("blueprint", plan).get("fidelity") or {}) or None


def pooled(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """The judged check shares over every check of every report, and the counts summed."""
    checks = [c for r in reports for c in r.get("checks") or [] if "buildsOn" in c]

    def share(flag: str) -> float | None:
        return round(sum(bool(c[flag]) for c in checks) / len(checks), 2) if checks else None

    def total(name: str) -> int | None:
        values = [r.get(name) for r in reports if r.get(name) is not None]
        return sum(values) if values else None

    return {
        "sessions": len(reports), "checksJudged": len(checks),
        "echoAnswerable": share("echoAnswerable"), "trivialChecks": share("trivial"),
        "buildsOnLearnerOrInstance": round(
            sum(c["buildsOn"] in ("learner", "instance") for c in checks) / len(checks), 2
        ) if checks else None,
        **{name: total(name) for name in (
            "checkInventsMaterial", "framesBeforeMiss", "inventedExamClaims", "elaborations",
            "redundantTeachMoves", "checkFirstMissed", "ordinalErrors", "numberErrors",
            "falseCuts",
        )},
    }


async def run_audit(args: Any) -> int:
    from eval.tutor_lab.common import TutorModel

    judge = None if getattr(args, "no_judge", False) else TutorModel()
    document = document_of(args)
    fidelity = fidelity_of(args)
    marks = expectations(getattr(args, "expect", None))
    folder = out_dir("audit", getattr(args, "name", None))
    reports = []
    for name, journal, plan, checkpoint in session_files(args):
        conv = naturalness.from_journal(
            read_json(journal), read_json(plan),
            checkpoint=read_json(checkpoint) if checkpoint else None, expect=marks,
        )
        report = await naturalness.measure(
            conv, judge, document=document, guard=naturalness.live_guard(), fidelity=fidelity,
        )
        clean = naturalness.without_learner_text(report)
        clean.pop("guardFindings", None)
        gates = naturalness.lesson_gates(report)
        reports.append({"session": name, **clean,
                        "gates": [vars(gate) for gate in gates]})
        print(f"session  {name}")
        naturalness.print_report(clean, gates)
    summary = pooled(reports)
    print(f"pooled   {summary}")
    write_json(folder / "report.json", {"sessions": reports, "pooled": summary})
    print(f"report   {folder}")
    return 0


async def run_measure(args: Any) -> int:
    from eval.tutor_lab.common import SCENARIOS, RecordingModel, TutorModel

    lesson = Path(args.lesson)
    folder = lesson if lesson.is_dir() else lesson.parent
    result = read_json(folder / "result.json")
    scenario = None
    if getattr(args, "scenario", None):
        scenario = read_json(SCENARIOS / f"{args.scenario}.json")
    judge = None
    if not getattr(args, "no_judge", False):
        judge = RecordingModel(TutorModel(), folder / "model-calls.jsonl", role="naturalness")
    report = await naturalness.measure(
        naturalness.from_lesson(result, read_json(Path(args.blueprint)), scenario=scenario),
        judge, document=document_of(args), guard=naturalness.live_guard(),
        fidelity=fidelity_of(args),
    )
    gates = naturalness.lesson_gates(report, Path(getattr(args, "scenario", "") or "").name)
    write_json(folder / "naturalness.json",
               {**report, "gates": [vars(gate) for gate in gates]})
    naturalness.print_report(report, gates)
    return 0


def main_audit(args: Any) -> int:
    return asyncio.run(run_audit(args))


def main_measure(args: Any) -> int:
    return asyncio.run(run_measure(args))
