#!/usr/bin/env python3
"""Gate for the uploaded lesson-plan lane: a PDF a colleague chose, taught as a lesson.

The bench lane: a document NOBODY has approved, which the tutor must teach without
ever presenting it as TCY content or inventing anything it does not contain.

WHAT IT PROVES, in order:

  1. WIRING. The lane's files exist, the route sits at the path `limits.json`
     names, and the picker offers the upload. A lane the page cannot reach is a
     feature that does not exist.
  2. ONE SET OF CONTROLS. The route parses the options schema the picker builds
     its request from, and that schema is strict: a control added to one side
     and not the other fails here rather than answering 400 on the page.
  3. ITS OWN TENANT. The upload is registered under the bench tenant and nowhere
     else. An unapproved document that lands in a TCY tenant is a document that
     can later be mistaken for published TCY content.
  4. THE DOCUMENT IS IDENTIFIED BY ITS BYTES. The PDF parser takes ownership of
     the array it is given and DETACHES the buffer; a digest taken afterwards is
     the digest of an empty array — the same value for every upload, collapsing
     every uploaded plan onto one lesson id and one bench student. The digest is
     therefore required to be taken before the parser runs, and the behaviour is
     asserted on two real PDFs by the lane's own tests.
  5. THE LESSON. Extraction over real, checked-in PDFs, and the launch built from
     the registered lesson: it names the lesson by its bytes and carries none of
     its text, and the same document gives the same lesson twice. These run as
     the web workspace's own tests.

Offline by default. `--live` additionally walks a RUNNING deployment through the
upload lane over HTTP (`verify-lesson-journey.py`), which is the only way to see
what a reviewer sees. It says nothing about speech or teaching quality.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMITS = json.loads((ROOT / "packages/contracts/limits.json").read_text(encoding="utf-8"))

#: The lane's runtime files. Missing one means the upload cannot be reached.
REQUIRED_FILES = (
    "apps/web/lib/lessonPlan/extractPdfLesson.ts",
    "apps/web/lib/lessons/openLesson.ts",
    "apps/web/lib/lessons/registerLesson.ts",
    "apps/web/lib/dev/uploadedLesson.ts",
    "apps/web/lib/dev/lessonOptions.ts",
    "apps/web/app/api/dev/lesson-plan/route.ts",
    "apps/web/tests/uploaded-lesson.test.ts",
    "apps/web/tests/lesson-picker-lanes.test.ts",
)

#: The route the lesson picker starts.
UPLOAD_ROUTE = "apps/web/app/api/dev/lesson-plan/route.ts"

#: The bench tenant the upload is registered under; `lib/dev/uploadedLesson.ts` owns it.
UPLOAD_TENANT = "UPLOAD_TENANT_ID"

failures: list[str] = []
notes: list[str] = []


def fail(message: str) -> None:
    failures.append(message)
    print(f"verify-lesson-plan-lane: FAIL {message}", file=sys.stderr)


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def check_wiring() -> None:
    for relative in REQUIRED_FILES:
        if not (ROOT / relative).is_file():
            fail(f"the lane is missing {relative}")
            return
    upload_path = LIMITS["paths"]["devLessonPlanUpload"]
    route = ROOT / "apps/web/app" / upload_path.strip("/") / "route.ts"
    if not route.is_file():
        fail(f"limits.json names {upload_path} but {route.relative_to(ROOT).as_posix()} is missing")
    client = read("apps/web/lib/dev/startSession.ts")
    if "devLessonPlanUpload" not in client:
        fail("the client does not read the upload path from limits.json")
    page = read("apps/web/app/page.tsx")
    if "upload:lesson-plan" not in page or '"application/pdf"' not in page:
        fail("the lesson picker does not offer a lesson-plan PDF upload")
    print(f"verify-lesson-plan-lane: wiring — route at {upload_path}, picker offers the upload")


def check_shared_controls() -> None:
    """The route parses the options schema the picker builds, so both sides share each control."""
    source = read(UPLOAD_ROUTE)
    if "LessonOptionsSchema" not in source:
        fail(
            f"{UPLOAD_ROUTE} does not parse LessonOptionsSchema; a route with its own list of "
            "known fields silently refuses controls the picker sends"
        )
    schema = read("apps/web/lib/dev/lessonOptions.ts")
    for control in ("preferences", "learnerName", "durationMinutes"):
        if control not in schema:
            fail(f"the lesson options schema does not carry {control}")
    if ".strict()" not in schema:
        fail("the lesson options schema is not strict; an unknown control would be ignored")
    print("verify-lesson-plan-lane: controls — the route parses the schema the picker builds")


def check_own_tenant() -> None:
    source = read(UPLOAD_ROUTE)
    if UPLOAD_TENANT not in source or "@/lib/dev/uploadedLesson" not in source:
        fail(
            f"the upload route does not register under {UPLOAD_TENANT}: an unapproved document "
            "must never land in a TCY tenant"
        )
    if "@/lib/db/sessionContext" in source:
        fail("the upload route writes session context itself; only the initializer may")
    print("verify-lesson-plan-lane: isolation — the upload is registered under the bench tenant")


def check_digest_before_parse() -> None:
    """The digest is taken before the parser detaches the buffer it was handed."""
    source = read("apps/web/lib/lessonPlan/extractPdfLesson.ts")
    try:
        digested = source.index('createHash("sha256").update(bytes)')
    except ValueError:
        fail("extractPdfLesson does not digest the uploaded bytes at all")
        return
    try:
        parsed = source.index("getDocumentProxy(")
    except ValueError:
        fail("extractPdfLesson does not call the PDF parser")
        return
    if digested > parsed:
        fail(
            "extractPdfLesson digests the bytes AFTER handing them to the PDF parser. The "
            "parser detaches the buffer, so that digest is the digest of an empty array and "
            "every uploaded plan collapses onto one lesson id"
        )
    if "getDocumentProxy(bytes)" in source:
        fail(
            "the PDF parser is handed the caller's own array; give it a copy so the bytes "
            "survive the call"
        )
    print("verify-lesson-plan-lane: identity — the document is digested before it is parsed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="static checks only; the extraction and lesson assertions are not run",
    )
    parser.add_argument(
        "--live",
        metavar="BASE_URL",
        default=None,
        help="also walk a running deployment through the upload lane over HTTP",
    )
    parser.add_argument(
        "--demo-password",
        default=None,
        help="the team-demo password, for --live against a deployment that sets one",
    )
    args = parser.parse_args()

    started = time.monotonic()
    report: dict = {
        "gitCommit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "workingTreeModified": bool(
            subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)
        ),
        "stages": [],
        "excluded": [
            "speech, the board and teaching quality",
            "whether an uploaded plan is good teaching material — nobody approved it",
            "TCY's own publish and launch routes, which verify-tcy-handoff covers",
        ],
    }

    check_wiring()
    check_shared_controls()
    check_own_tenant()
    check_digest_before_parse()

    stages: list[tuple[str, list[str], Path]] = []
    if args.skip_tests:
        notes.append("--skip-tests: the extraction and lesson assertions were NOT run")
    else:
        # vitest runs from its own workspace: `npm exec` from the repository root
        # crashes tinypool's worker bootstrap on Windows, which would look like a
        # lesson failure rather than a runner problem.
        npx = shutil.which("npx.cmd" if os.name == "nt" else "npx") or "npx"
        stages.append(
            (
                "uploaded-lesson",
                [npx, "vitest", "run", "tests/uploaded-lesson.test.ts",
                 "tests/lesson-picker-lanes.test.ts"],
                ROOT / "apps" / "web",
            )
        )
    if args.live:
        command = [sys.executable, "scripts/verify-lesson-journey.py", "--base-url", args.live]
        if args.demo_password:
            command += ["--demo-password", args.demo_password]
        stages.append(("live-journey", command, ROOT))
    else:
        notes.append("--live was not given, so no running deployment was walked")

    for name, command, cwd in stages:
        print(f"\nlesson-plan lane: {name}", flush=True)
        completed = subprocess.run(command, cwd=cwd, check=False)
        report["stages"].append({"name": name, "exitCode": completed.returncode})
        if completed.returncode:
            fail(f"{name} failed")

    report["notes"] = notes
    report["failures"] = failures
    report["passed"] = not failures
    report["elapsedSeconds"] = round(time.monotonic() - started, 2)
    destination = ROOT / "output" / "verification" / "lesson-plan-lane.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nVerification manifest: {destination.relative_to(ROOT).as_posix()}")
    if failures:
        print(f"verify-lesson-plan-lane: {len(failures)} failure(s)", file=sys.stderr)
        return 1
    print("verify-lesson-plan-lane: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
