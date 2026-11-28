#!/usr/bin/env python3
"""Platform-independent runner for the check suite.

`make` is not present on every dev machine (notably plain Windows), but the Makefile
targets are the documented interface. This script is what the npm scripts call, so
`npm run verify` and `make verify` do the same thing and cannot drift apart.

It also resolves the project venv, so pytest/ruff never depend on whichever python
happens to be first on PATH — a conda base env can carry a broken pytest.

Usage:  python scripts/checks.py [verify | verify-docs | pytest | ruff | all]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / ".agents" / "hooks"

VERIFY_HOOKS = (
    "verify-schemas.py",
    "verify-praise-gate.py",
    "verify-limits.py",
    "verify-forbidden.py",
    "verify-harness.py",
)
#: Each pytest suite runs in its own process from the repo root: the worker's tests under
#: workers/agent/pyproject.toml, and the tutor lab and load-run tests under eval/.
PYTEST_SUITES = ("workers/agent/tests", "eval")
#: Python the lint covers; ruff.toml at the root holds the rules.
RUFF_PATHS = ("workers/agent", "eval", "scripts", ".agents/hooks")


def venv_python() -> str:
    """The project interpreter, falling back to the one running this script."""
    for candidate in (
        ROOT / "workers" / "agent" / ".venv" / "Scripts" / "python.exe",
        ROOT / "workers" / "agent" / ".venv" / "bin" / "python",
    ):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def run(cmd: list[str]) -> int:
    print("+ " + " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=ROOT)


def verify(docs: bool = False) -> int:
    failed = 0
    for name in VERIFY_HOOKS:
        hook = HOOKS / name
        if not hook.is_file():
            # A deleted hook is a broken gate, never a passing one.
            print(f"checks: missing hook {name}", file=sys.stderr)
            failed = 1
            continue
        failed |= run([sys.executable, str(hook)])
    if docs:
        failed |= run([sys.executable, str(HOOKS / "verify-forbidden.py"), "--docs"])
    return failed


def pytest(py: str) -> int:
    failed = 0
    for suite in PYTEST_SUITES:
        failed |= run([py, "-m", "pytest", suite, "-q"])
    return failed


def main() -> int:
    target = sys.argv[1] if len(sys.argv) > 1 else "verify"
    py = venv_python()

    if target == "verify":
        return verify()
    if target == "verify-docs":
        return run([sys.executable, str(HOOKS / "verify-forbidden.py"), "--docs"])
    if target == "pytest":
        return pytest(py)
    if target == "ruff":
        return run([py, "-m", "ruff", "check", *RUFF_PATHS])
    if target == "all":
        return verify(docs=True) | pytest(py)

    print(f"checks: unknown target {target!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
