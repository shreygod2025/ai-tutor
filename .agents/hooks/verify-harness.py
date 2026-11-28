#!/usr/bin/env python3
"""Fail if the agent harnesses drift apart.

The shared `.agents/` source and the Claude Code `.claude/` directory each need
their own files, so the same rule can be copied and then silently diverge. It
already had: `.claude/skills/` once ran definitions two weeks older than
`.agents/skills/`.

`.agents/` is the source of truth. This hook enforces two properties:

1. Every skill under `.agents/skills/` is byte-identical in `.claude/skills/`
   (Claude Code only discovers skills under `.claude/`, so the copy must exist;
   it must never be edited directly).
2. The agent hook and the pre-commit scan import the secret patterns rather than
   carrying their own copy, and the hook config holds no absolute machine-specific
   path. Policy lives in `.agents/hooks/secret_policy.py`.

Run by `npm run verify` via scripts/checks.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE_SKILLS = ROOT / ".agents" / "skills"
MIRROR_SKILLS = ROOT / ".claude" / "skills"
POLICY = ROOT / ".agents" / "hooks" / "secret_policy.py"
ADAPTERS = (
    ROOT / ".agents" / "hooks" / "deny-secrets.py",
    ROOT / "scripts" / "git-hooks" / "pre_commit.py",
)
HOOK_CONFIGS = (ROOT / ".claude" / "settings.json",)

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)


def check_skills() -> None:
    if not SOURCE_SKILLS.is_dir():
        fail(f"missing skill source {SOURCE_SKILLS}")
        return
    for source in sorted(SOURCE_SKILLS.glob("*/SKILL.md")):
        mirror = MIRROR_SKILLS / source.parent.name / "SKILL.md"
        if not mirror.is_file():
            fail(f"{source.parent.name}: missing mirror {mirror.relative_to(ROOT)}")
            continue
        a = source.read_text(encoding="utf-8").replace("\r\n", "\n")
        b = mirror.read_text(encoding="utf-8").replace("\r\n", "\n")
        if a != b:
            fail(
                f"{source.parent.name}: .claude/skills copy has drifted from "
                f".agents/skills. Edit the .agents/ original, then copy it across."
            )


def check_secret_policy() -> None:
    if not POLICY.is_file():
        fail(f"missing shared policy {POLICY}")
        return
    for adapter in ADAPTERS:
        if not adapter.is_file():
            fail(f"missing hook adapter {adapter.relative_to(ROOT)}")
            continue
        text = adapter.read_text(encoding="utf-8")
        if "secret_policy" not in text:
            fail(
                f"{adapter.relative_to(ROOT)} does not import secret_policy; "
                f"harness hooks must share one deny pattern, not copy it."
            )
        if "re.compile" in text:
            fail(
                f"{adapter.relative_to(ROOT)} defines its own pattern. "
                f"Change .agents/hooks/secret_policy.py instead."
            )


def check_hook_paths() -> None:
    for config in HOOK_CONFIGS:
        if not config.is_file():
            continue
        text = config.read_text(encoding="utf-8")
        if ":\\\\" in text or ":/Users/" in text or ":\\Users\\" in text:
            fail(
                f"{config.relative_to(ROOT)} contains an absolute machine path; "
                f"hook commands must be repo-relative."
            )
        for stale in (".claude/hooks", ".claude\\hooks"):
            if stale in text:
                fail(
                    f"{config.relative_to(ROOT)} points at {stale}; "
                    f"hooks live in .agents/hooks/."
                )


def main() -> int:
    check_skills()
    check_secret_policy()
    check_hook_paths()
    if failures:
        for msg in failures:
            print(f"verify-harness: {msg}", file=sys.stderr)
        return 1
    print("verify-harness: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
