#!/usr/bin/env python3
"""PreToolUse: deny Bash commands that would dump secrets or .env files.

Claude Code invokes PreToolUse with a JSON payload on stdin shaped like:

    {"tool_name": "Bash", "tool_input": {"command": "...", ...}, ...}

and read the decision as JSON on stdout:

    {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                            "permissionDecision": "deny"|"allow",
                            "permissionDecisionReason": "..."}}

The rule itself lives in ``secret_policy.py``, shared with the pre-commit scan.

Fails CLOSED: any error parsing the payload is treated as a deny, not an allow.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from secret_policy import AGENT_MESSAGE, USER_MESSAGE, blocked


def emit(decision: str, reason: str | None = None) -> None:
    specific: dict[str, object] = {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
    }
    if reason:
        specific["permissionDecisionReason"] = reason
    print(json.dumps({"hookSpecificOutput": specific}))


def main() -> None:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw or "{}")
    except json.JSONDecodeError:
        # Fail closed: cannot verify the command is safe, so deny it.
        emit("deny", USER_MESSAGE)
        return

    if not isinstance(payload, dict):
        emit("deny", USER_MESSAGE)
        return

    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        # No command to inspect: nothing to deny on, allow through.
        emit("allow")
        return

    command = tool_input.get("command")
    if command is None:
        emit("allow")
        return

    if blocked(command):
        print(AGENT_MESSAGE, file=sys.stderr)
        emit("deny", USER_MESSAGE)
        return

    emit("allow")


if __name__ == "__main__":
    main()
