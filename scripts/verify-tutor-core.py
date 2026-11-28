#!/usr/bin/env python3
"""Run the shared tutor engineering gates and write an honest verification manifest.

No provider calls, curriculum approval, deployment or student sessions are created.
Live voice and TCY staging acceptance remain a separate, documented lane.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--docker-image", help="Immutable ID of the agent verification target"
    )
    parser.add_argument("--docker-context", default="default")
    args = parser.parse_args()
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        parser.error("npm is required")
    if os.name == "nt" and not args.docker_image:
        parser.error("Windows requires --docker-image for native LiveKit Linux tests")
    docker = ["docker", "--context", args.docker_context]
    if args.docker_image:
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", args.docker_image):
            parser.error("--docker-image must be an immutable sha256 image ID")
        actual = subprocess.check_output(
            [*docker, "image", "inspect", args.docker_image, "--format", "{{.Id}}"],
            text=True,
        ).strip()
        if actual != args.docker_image:
            parser.error("Docker image identity mismatch")
        agent_test = [
            *docker,
            "run",
            "--rm",
            "--network=none",
            "-e",
            "PYTHONPATH=/workspace/workers/agent/src",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-v",
            f"{ROOT}:/workspace:ro",
            "-w",
            "/workspace",
            args.docker_image,
            "python",
            "-m",
            "pytest",
            "workers/agent/tests",
            "-q",
            "-p",
            "no:cacheprovider",
        ]
    else:
        agent_test = [sys.executable, "scripts/checks.py", "pytest"]
    stages = [
        ("invariants", [npm, "run", "verify"]),
        ("types-and-lint", [npm, "run", "typecheck"]),
        ("contracts", [npm, "run", "test", "-w", "@tutor/contracts"]),
        ("web", [npm, "run", "test", "-w", "web"]),
        ("worker", agent_test),
        ("tcy-handoff", [npm, "run", "verify:tcy-handoff"]),
        ("documentation", [npm, "run", "verify:docs"]),
    ]
    report = {
        "gitCommit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "workingTreeModified": bool(
            subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)
        ),
        "agentImage": args.docker_image,
        "stages": [],
        "excluded": [
            "real-provider learner acceptance",
            "TCY staging and load acceptance",
            "opt-in database integration tests",
            "production Next build",
        ],
        "note": "Default web service integration skips are not counted as executed acceptance.",
    }
    destination = ROOT / "output" / "verification" / "tutor-core.json"
    result = 1
    try:
        for name, command in stages:
            print(f"\nTutor core: {name}", flush=True)
            started = time.monotonic()
            completed = subprocess.run(command, cwd=ROOT, check=False)
            report["stages"].append(
                {
                    "name": name,
                    "exitCode": completed.returncode,
                    "elapsedSeconds": round(time.monotonic() - started, 2),
                }
            )
            if completed.returncode:
                return completed.returncode
        result = 0
        return result
    finally:
        report["passed"] = result == 0
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Verification manifest: {destination}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
