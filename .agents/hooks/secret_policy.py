#!/usr/bin/env python3
"""The single secret-leak deny policy behind the agent hooks and the pre-commit scan.

This module is the one place the rule lives; ``deny-secrets.py`` and the
pre-commit hook are thin adapters over it. That mirrors the repo's ``limits.json``
discipline: the rule is written once and imported, never retyped.

Covers CLAUDE.md's "Never" list: no .env, no provider keys, no LiveKit secrets.
"""
from __future__ import annotations

import re

_ENV_FILE = r"\.env"
_READERS = r"cat|type|Get-Content|grep|head|tail|less|more|sed|awk"
_KEY_NAMES = r"OPENAI|DEEPGRAM|CARTESIA|LIVEKIT_API_SECRET|PLATFORM_JWT_HS_SECRET"

DENY = re.compile(
    rf"({_READERS})\s+[^\n]*{_ENV_FILE}"
    rf"|print" + r"env"
    rf"|echo\s+\$\{{?({_KEY_NAMES})"
    rf"|Set-Content\s+[^\n]*{_ENV_FILE}"
    r"|Get-ChildItem\s+[^\n]*\benv:"
    r"|\$env:\w*"
    r"|docker\s+compose\s+config"
    r"|\bsops\b"
    r"|curl[^\n]*(-H|--header)[^\n]*(api[_-]?key|authorization)",
    re.IGNORECASE,
)

USER_MESSAGE = "Blocked: this command looks like it would dump secrets or .env files."
AGENT_MESSAGE = (
    "Do not print .env, provider keys, or LiveKit secrets. Use placeholders instead."
)


def blocked(command: object) -> bool:
    """True when the command must be denied. Non-strings are treated as unsafe."""
    return not isinstance(command, str) or bool(DENY.search(command))


_SECRET_NAMES = (
    r"(?:SARVAM|DEEPSEEK|RUMIK|ANTHROPIC|OPENAI)_API_KEY|LIVEKIT_API_SECRET"
    r"|PLATFORM_JWT_HS_SECRET|WORKER_SHARED_SECRET"
)
#: A key in a file's text: an ``sk-`` key (DeepSeek, Anthropic, OpenAI), a Google key, or a
#: named secret assigned a random-looking value. A ``process.env`` reference or a hyphenated
#: placeholder is not a value.
LEAKED_KEY = re.compile(
    r"\bsk-[A-Za-z0-9_-]{20,}"
    r"|\bAIza[0-9A-Za-z_-]{20,}"
    rf"|\b(?:{_SECRET_NAMES})\s*[=:]\s*['\"]?[A-Za-z0-9_]{{24,}}"
)


def leaks_key(text: str) -> bool:
    """True when ``text`` holds something that looks like a provider key or secret."""
    return bool(LEAKED_KEY.search(text))


__all__ = ["AGENT_MESSAGE", "DENY", "LEAKED_KEY", "USER_MESSAGE", "blocked", "leaks_key"]
