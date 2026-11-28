#!/usr/bin/env python3
"""PostToolUse: re-verify contracts only when a contract-bearing file was edited.

`PostToolUse` matchers select on tool NAME, not path, so a bare `Edit|Write` matcher
fires on every file in the repo. Contract drift is the #1 mechanical risk here, but
paying a Python start-up on each markdown save — and surfacing schema failures while
editing an unrelated file — trains people to ignore the hook. Filter by path first.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Editing any of these can desync the TS / JSON Schema / Python envelope trio.
WATCHED = (
    "packages/contracts/",
    "workers/agent/src/tutor_agent/envelopes.py",
    "workers/agent/src/tutor_agent/limits.py",
)

CHECKS = (
    ROOT / ".agents" / "hooks" / "verify-schemas.py",
    ROOT / ".agents" / "hooks" / "verify-limits.py",
)


def _edited_path(payload: dict) -> str:
    tool_input = payload.get("tool_input") or {}
    raw = tool_input.get("file_path") or tool_input.get("path") or ""
    return str(raw).replace("\\", "/")


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return

    path = _edited_path(payload)
    if not path or not any(marker in path for marker in WATCHED):
        return

    failures: list[str] = []
    for check in CHECKS:
        if not check.is_file():
            continue
        result = subprocess.run(
            [sys.executable, str(check)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            failures.append((result.stderr or result.stdout).strip())

    if failures:
        # Exit 2 feeds stderr back to the model so it can fix the drift immediately.
        print(
            "Contract drift detected after editing "
            + path
            + "\n"
            + "\n".join(failures)
            + "\nKeep packages/contracts, tutor_agent/envelopes.py and limits.json in lockstep.",
            file=sys.stderr,
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
