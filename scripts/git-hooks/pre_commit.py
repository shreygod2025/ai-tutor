#!/usr/bin/env python3
"""Strict pre-commit: secrets, ruff, tsc, contract drift, praise gate."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".agents" / "hooks"))
from secret_policy import leaks_key  # noqa: E402 - the one shared secret policy

BLOCKED_NAMES = {".env", ".env.local", ".env.production"}
BLOCKED_SUFFIXES = (".pem", ".p12", ".pfx")


def fail(msg: str) -> None:
    print(f"pre-commit: {msg}", file=sys.stderr)
    sys.exit(1)


def staged_files() -> list[str]:
    out = subprocess.check_output(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=ROOT,
        text=True,
    )
    return [line.strip() for line in out.splitlines() if line.strip()]


def scan_secrets(files: list[str]) -> None:
    for rel in files:
        name = Path(rel).name
        if name in BLOCKED_NAMES or name.endswith(BLOCKED_SUFFIXES):
            fail(f"refusing to commit secret-like file {rel}")
        path = ROOT / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if leaks_key(text):
            fail(f"provider key pattern in {rel}")


def run(cmd: list[str], missing_ok: bool = False) -> None:
    print("+", " ".join(cmd))
    try:
        subprocess.check_call(cmd, cwd=ROOT)
    except FileNotFoundError:
        if missing_ok:
            print(f"pre-commit: skip (not installed): {cmd[0]}")
            return
        raise
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)


def main() -> None:
    os.chdir(ROOT)
    files = staged_files()
    scan_secrets(files)

    py = sys.executable
    hooks = ROOT / ".agents" / "hooks"
    run([py, str(hooks / "verify-schemas.py")])
    run([py, str(hooks / "verify-praise-gate.py")])
    run([py, str(hooks / "verify-limits.py")])
    run([py, str(hooks / "verify-forbidden.py")])
    run([py, str(hooks / "verify-harness.py")])
    run([py, str(hooks / "verify-forbidden.py"), "--docs"])
    run([py, str(ROOT / "scripts" / "verify-openapi.py")])
    run([py, str(ROOT / "scripts" / "checks.py"), "ruff"])

    npm = "npm.cmd" if os.name == "nt" else "npm"
    run([npm, "run", "typecheck", "-w", "@tutor/contracts"])
    run([npm, "run", "typecheck", "-w", "web"])
    print("pre-commit: ok")


if __name__ == "__main__":
    main()
