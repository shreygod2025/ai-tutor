"""The eval package: ``eval.tutor_lab``, the gate for the lesson compiler, engine and prompts.

Running it
----------
    workers/agent/.venv/Scripts/python.exe -m eval.tutor_lab ...   # Windows
    workers/agent/.venv/bin/python -m eval.tutor_lab ...           # macOS / Linux

See ``eval/README.md``. The worker's interpreter is the one to use: this package
imports ``tutor_agent``, which needs the worker's dependencies.
"""

from __future__ import annotations

import sys
from pathlib import Path

#: This directory.
EVAL_ROOT = Path(__file__).resolve().parent

#: The repo root, found the same way ``tutor_agent.limits`` finds it - by the
#: marker file - rather than by counting ``..`` and breaking when someone moves
#: a directory.
REPO_ROOT = next(
    (parent for parent in EVAL_ROOT.parents if (parent / "AGENTS.md").is_file()),
    EVAL_ROOT.parent,
)

#: The worker source. Added to ``sys.path`` only when ``tutor_agent`` is not
#: already importable, so an editable install (``make bootstrap``) always wins
#: and this never shadows it with a stale copy.
WORKER_SRC = REPO_ROOT / "workers" / "agent" / "src"


def _ensure_worker_importable() -> None:
    """Make ``tutor_agent`` importable without an install, for a clean checkout."""
    try:
        import tutor_agent  # noqa: F401
    except ImportError:
        if WORKER_SRC.is_dir():
            sys.path.insert(0, str(WORKER_SRC))


_ensure_worker_importable()

__all__ = ["EVAL_ROOT", "REPO_ROOT", "WORKER_SRC"]
