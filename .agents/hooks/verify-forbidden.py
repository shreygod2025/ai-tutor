#!/usr/bin/env python3
"""Fail if code (or docs, with --docs) contains things CLAUDE.md's "Never" list forbids.

CODE MODE (default): scans apps/web/, workers/agent/src/, and packages/contracts/src/
for forbidden orchestrators (Pipecat/Vapi/Retell, ADR-023), OpenAI Realtime usage,
out-of-phase math features (KaTeX/MathShape), any LiveKit video-publish path, and
(inside apps/web/ only) provider SDK imports that would put keys in the browser.

DOCS MODE (--docs): fails if "pipecat" appears anywhere in the tree, unless the line
itself states the prohibition (mentions ADR-023, "forbidden" or "do not").
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path

SELF = Path(__file__).resolve()
ROOT = SELF.parents[2]

# Vendored / generated trees. Nothing under them is ours to claim or to fix, so
# walking them is pure cost. `.venv` dominated the docs scan: `workers/agent/.venv`
# alone holds ~11,887 files against ~176 real repo files — 98% of every walk, on a
# gate that runs on every commit. Adding `.venv` here and pruning the walk in
# `iter_files` took `npm run verify:docs` from 58.9s to 1.3s (W1-T06).
EXCLUDE_DIRS = {
    "node_modules",
    ".next",
    "__pycache__",
    ".git",
    ".ruff_cache",
    ".pytest_cache",
    ".venv",
}

CODE_DIRS = [
    ROOT / "apps" / "web",
    ROOT / "workers" / "agent" / "src",
    ROOT / "packages" / "contracts" / "src",
]

FORBIDDEN_ORCHESTRATOR = re.compile(r"\b(pipecat|vapi|retell)\b", re.IGNORECASE)
FORBIDDEN_REALTIME = re.compile(
    r"RealtimeClient|openai[^\n]{0,40}realtime|realtime[^\n]{0,40}openai", re.IGNORECASE
)
FORBIDDEN_MATH = re.compile(r"\b(katex|MathShape)\b", re.IGNORECASE)
FORBIDDEN_VIDEO = re.compile(
    r"createLocalVideoTrack|video\s*:\s*true|setCameraEnabled\(\s*true\s*\)", re.IGNORECASE
)
FORBIDDEN_PROVIDER_IMPORT = re.compile(
    r"(?:from\s+[\"'][^\"']*\b(?:sarvam|sarvamai|openai|anthropic)\b[^\"']*[\"']"
    r"|require\(\s*[\"'][^\"']*\b(?:sarvam|sarvamai|openai|anthropic)\b[^\"']*[\"']\s*\))",
    re.IGNORECASE,
)

DOCS_PIPECAT = re.compile(r"pipecat", re.IGNORECASE)
# A line whose job is to FORBID Pipecat is the desired end state, not a violation.
# Only an implementable/present-tense mention should fail.
DOCS_EXEMPT = re.compile(
    r"adr-023|superseded|do not|not pipecat|no pipecat|forbidden|rejected|escape hatch",
    re.IGNORECASE,
)

def fail(msg: str) -> None:
    print(f"verify-forbidden: {msg}", file=sys.stderr)
    sys.exit(1)


def iter_files(base: Path) -> Iterator[Path]:
    """Walk `base`, PRUNING excluded directories rather than filtering after the fact.

    `Path.rglob` descends into `node_modules` and `.venv` and only then discards
    the results, so the walk cost stays even when nothing is yielded. `os.walk`
    with in-place `dirnames` mutation never enters them at all — that is where
    the real saving is (W1-T06), not in the membership test below.
    """
    if not base.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        here = Path(dirpath)
        for name in filenames:
            path = here / name
            if path.is_file():
                yield path


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def check_code() -> list[str]:
    violations: list[str] = []
    for base in CODE_DIRS:
        for path in iter_files(base):
            text = read_text(path)
            if text is None:
                continue
            rel = path.relative_to(ROOT).as_posix()
            in_browser = rel.startswith("apps/web/")
            for lineno, line in enumerate(text.splitlines(), start=1):
                if FORBIDDEN_ORCHESTRATOR.search(line):
                    violations.append(f"{rel}:{lineno}: forbidden orchestrator: {line.strip()}")
                if FORBIDDEN_REALTIME.search(line):
                    violations.append(f"{rel}:{lineno}: forbidden OpenAI Realtime: {line.strip()}")
                if FORBIDDEN_MATH.search(line):
                    violations.append(f"{rel}:{lineno}: forbidden math feature: {line.strip()}")
                if FORBIDDEN_VIDEO.search(line):
                    violations.append(f"{rel}:{lineno}: forbidden video publish: {line.strip()}")
                if in_browser and FORBIDDEN_PROVIDER_IMPORT.search(line):
                    violations.append(
                        f"{rel}:{lineno}: provider SDK import in browser code: {line.strip()}"
                    )
    return violations


def check_docs() -> list[str]:
    violations: list[str] = []
    for path in iter_files(ROOT):
        if path == SELF:
            # This script's own source mentions the banned word by necessity
            # (it is the pattern being searched for); it is tooling, not a doc claim.
            continue
        rel = path.relative_to(ROOT).as_posix()
        text = read_text(path)
        if text is None:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if DOCS_PIPECAT.search(line) and not DOCS_EXEMPT.search(line):
                violations.append(f"{rel}:{lineno}: {line.strip()}")
    return violations


def main() -> None:
    docs_mode = "--docs" in sys.argv[1:]
    violations = check_docs() if docs_mode else check_code()
    if violations:
        mode = "docs" if docs_mode else "code"
        detail = "\n".join(f"  {v}" for v in violations)
        fail(f"{mode} mode found {len(violations)} forbidden reference(s):\n{detail}")
    print("verify-forbidden: ok")


if __name__ == "__main__":
    main()
