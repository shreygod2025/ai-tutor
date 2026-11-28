"""``python -m eval.tutor_lab {pipeline,lesson,prompts,realpath,audit,measure}``: run from the
repo root, worker venv. The teaching redesign's A/B is ``python -m eval.tutor_lab.ab``."""

from __future__ import annotations

import argparse
import sys


def _source_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--pdf", help="lesson PDF, through the real web ingest")
    parser.add_argument("--source-id", help="only this page of the lesson (e.g. page-2)")
    parser.add_argument("--minutes", type=float, default=20)
    parser.add_argument("--learner-name", default="Rakesh")
    parser.add_argument("--name", help="report folder name under tmp/tutor-lab/<kind>/")


def main() -> None:
    from eval.tutor_lab.runtime import load_worker_runtime

    load_worker_runtime()

    parser = argparse.ArgumentParser(prog="python -m eval.tutor_lab")
    sub = parser.add_subparsers(dest="command", required=True)

    pipeline = sub.add_parser(
        "pipeline", help="compile a source N times and score the lessons"
    )
    _source_args(pipeline)
    pipeline.add_argument("--runs", type=int, default=3)

    lesson = sub.add_parser(
        "lesson", help="teach a compiled lesson to a simulated learner"
    )
    _source_args(lesson)
    lesson.add_argument("--blueprint", required=True)
    lesson.add_argument(
        "--scenario", default="tcy-feedback", help="name in eval/tutor_lab/scenarios"
    )
    lesson.add_argument(
        "--opening-variant", help="replay this prepared opening variant by its id"
    )
    lesson.add_argument(
        "--tutor-model",
        help="a Claude model id in the tutor's seat (e.g. claude-haiku-5-5); the learner "
        "and the judge stay on the session's model. Needs ANTHROPIC_API_KEY in .env",
    )
    lesson.add_argument(
        "--effort", default="low", help="output_config.effort for --tutor-model"
    )
    lesson.add_argument(
        "--no-fidelity",
        dest="fidelity",
        action="store_false",
        help="skip the document-fidelity and opening-quality judges (need --pdf)",
    )

    prompts = sub.add_parser(
        "prompts", help="sample every beat type and score prompt reliability"
    )
    prompts.add_argument("--blueprint", required=True)
    prompts.add_argument("--samples", type=int, default=5)
    prompts.add_argument("--learner-name", default="Rakesh")
    prompts.add_argument("--name")

    realpath = sub.add_parser(
        "realpath",
        help="the real session, offline: a scenario on a virtual clock with production's "
        "save latency, held to LIMITS.slo (no model call, nothing billed)",
    )
    realpath.add_argument(
        "--blueprint", default="eval/tutor_lab/fixtures/realpath-lesson.json",
        help="the compiled lesson to teach",
    )
    realpath.add_argument(
        "--scenario", default="steady", help="name in eval/tutor_lab/scenarios/realpath"
    )
    realpath.add_argument("--name")

    audit = sub.add_parser(
        "audit",
        help="the redesign's measures over real sessions' turn journals, exported read-only; "
        "nothing the learner said is written or printed",
    )
    _source_args(audit)
    audit.add_argument("--session", action="append",
                       help="a folder with journal.json, plan.json and optionally "
                       "checkpoint.json; repeat for more sessions")
    audit.add_argument("--journal", help="one session's turn journal rows (JSON)")
    audit.add_argument("--plan", help="the plan that session was pinned to (JSON)")
    audit.add_argument("--checkpoint", help="that session's saved lesson (JSON), if any")
    _measure_args(audit)
    audit.add_argument("--expect", action="append",
                       help="check=verdict: the verdict a reader expects of that check's "
                       "answer (gradeAgreement); repeat")

    measure = sub.add_parser(
        "measure", help="the redesign's measures over a lab lesson already run, by either "
        "arm's harness",
    )
    _source_args(measure)
    measure.add_argument("--lesson", required=True, help="the lesson folder (result.json)")
    measure.add_argument("--blueprint", required=True, help="the plan it taught")
    measure.add_argument("--scenario", help="the scenario it ran (its expect marks, gates)")
    _measure_args(measure)

    args = parser.parse_args()
    if args.command == "realpath":
        from eval.tutor_lab.realpath import main as run
    elif args.command == "pipeline":
        from eval.tutor_lab.pipeline import main as run
    elif args.command == "lesson":
        from eval.tutor_lab.lesson import main as run
    elif args.command == "audit":
        from eval.tutor_lab.audit import main_audit as run
    elif args.command == "measure":
        from eval.tutor_lab.audit import main_measure as run
    else:
        from eval.tutor_lab.prompts import main as run
    sys.exit(run(args))


def _measure_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--fidelity-from",
        help="a v3 plan of the same document: the fidelity block the live guard holds a v2 "
        "run's sentences to",
    )
    parser.add_argument("--no-judge", action="store_true",
                        help="the counted measures only; no judge model is called")


if __name__ == "__main__":
    main()
