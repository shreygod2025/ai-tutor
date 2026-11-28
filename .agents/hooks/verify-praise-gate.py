#!/usr/bin/env python3
"""Fail if praiseAllowed can be set from the LLM or the code gate is gone."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRAISE = ROOT / "workers" / "agent" / "src" / "tutor_agent" / "praise.py"
#: Where a verdict becomes speech: the praise gate must be applied there, never bypassed.
LIVE = ROOT / "workers" / "agent" / "src" / "tutor_agent" / "lesson" / "live.py"
ADAPTER = ROOT / "workers" / "agent" / "src" / "tutor_agent" / "livekit_session.py"
EXPRESSION = ROOT / "workers" / "agent" / "src" / "tutor_agent" / "expression.py"
#: Where an accepted verdict becomes a decision: its praise flag comes from the gate.
PEDAGOGY = (
    ROOT / "workers" / "agent" / "src" / "tutor_agent" / "lesson" / "pedagogy" / "feedback.py"
)


def fail(msg: str) -> None:
    print(f"verify-praise-gate: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    if not PRAISE.is_file():
        fail(f"missing {PRAISE}")
    src = PRAISE.read_text(encoding="utf-8")
    if "def compute_praise_allowed" not in src:
        fail("compute_praise_allowed() must exist")
    if 'correctness == "correct"' not in src and "correctness == 'correct'" not in src:
        fail("gate must require correctness == correct")
    if "on_topic" not in src:
        fail("gate must require relevance == on_topic")
    if "strip_praise" not in src:
        fail("strip_praise() must exist for TTS copy")

    if not LIVE.is_file():
        fail(f"missing {LIVE}")
    live = LIVE.read_text(encoding="utf-8")
    if "strip_praise" not in live:
        fail("lesson/live.py must strip praise from a turn that may not praise")
    if "ExpressionGate(praise_allowed=praise_allowed" not in live:
        fail("live expression channels must use code-owned praise permission")
    if "live.stream(renderer, labelled=True" not in ADAPTER.read_text(encoding="utf-8"):
        fail("the provider adapter must require labelled expression")
    expression = EXPRESSION.read_text(encoding="utf-8")
    if "decision.praise_allowed" not in expression:
        fail("expression praise permission must come from the accepted decision")
    if "compute_praise_allowed(" not in PEDAGOGY.read_text(encoding="utf-8"):
        fail("a decision's praise flag must come from compute_praise_allowed()")
    # The behaviour behind these lines (a blocked praise span is removed, a decision's flag
    # follows the gate) is proven by tests/test_expression.py and tests/test_pedagogy.py.
    # The model's verdict never decides on its own: code keeps or overrules it.
    if "engine.decide(" not in live:
        fail("lesson/live.py must pass the model's verdict through engine.decide")
    if re.search(r"praise_allowed\s*=\s*(?:said|proposed|result\.get\()", live):
        fail("do not take praise_allowed from the model's text")

    print("verify-praise-gate: ok")


if __name__ == "__main__":
    main()
