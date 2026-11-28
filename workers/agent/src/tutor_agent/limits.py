"""Runtime view of packages/contracts/limits.json — the repo's single source of truth.

Import values from here; never retype them. `.agents/hooks/verify-limits.py` fails the
build when a value from limits.json reappears as a bare literal anywhere in the tree.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "AGENTS.md").is_file():
            return parent
    return Path.cwd()


LIMITS_PATH = _repo_root() / "packages" / "contracts" / "limits.json"

LIMITS: dict[str, Any] = json.loads(LIMITS_PATH.read_text(encoding="utf-8"))

# Top-level sections of limits.json. Mirrored by LIMIT_SECTIONS in limits.ts.
LIMIT_SECTIONS: tuple[str, ...] = (
    "jwt",
    "livekit",
    "session",
    "materials",
    "billing",
    "database",
    "privacy",
    "character",
    "canvas",
    "datachannel",
    "upload",
    "rateLimit",
    "cost",
    "lesson",
    "slo",
    "enums",
    "paths",
)

JWT = LIMITS["jwt"]
LIVEKIT = LIMITS["livekit"]
SESSION = LIMITS["session"]
MATERIALS = LIMITS["materials"]
BILLING = LIMITS["billing"]
# How long a schema migration waits for a lock: the web image's migration runner reads it.
DATABASE = LIMITS["database"]
# Erasure and retention of a session's learner data; the web app enforces both.
PRIVACY = LIMITS["privacy"]
# BP11 Appendix A viseme timings. The worker clamps what it publishes to these.
CHARACTER = LIMITS["character"]
CANVAS = LIMITS["canvas"]
DATACHANNEL = LIMITS["datachannel"]
UPLOAD = LIMITS["upload"]
RATE_LIMIT = LIMITS["rateLimit"]
COST = LIMITS["cost"]
# Lesson blueprint compiler and the beat engine that teaches a compiled lesson.
LESSON = LIMITS["lesson"]
SLO = LIMITS["slo"]
ENUMS = LIMITS["enums"]
PATHS = LIMITS["paths"]
# Source outline budget, board pen speed, quiz option bounds and chat length cap.
SLIDES = SESSION["slides"]

__all__ = [
    "BILLING",
    "CANVAS",
    "CHARACTER",
    "COST",
    "DATABASE",
    "DATACHANNEL",
    "ENUMS",
    "JWT",
    "LIMITS",
    "LIMITS_PATH",
    "LESSON",
    "LIMIT_SECTIONS",
    "LIVEKIT",
    "MATERIALS",
    "PATHS",
    "PRIVACY",
    "RATE_LIMIT",
    "SESSION",
    "SLIDES",
    "SLO",
    "UPLOAD",
]
