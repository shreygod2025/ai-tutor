"""Load the real worker modules outside a LiveKit job, and record what they publish.

Two things stand between the harness and ``tutor_agent.livekit_session``:

1. ``livekit.agents`` imports ``livekit.local_inference``, a native end-of-turn
   extension that crashes on some Windows builds before any Python runs. The
   harness never detects end of turn from audio, so that one module is replaced
   by an inert stand-in *only when it cannot load*. Nothing else is stubbed.
2. Every classroom object publishes envelopes through ``EnvelopePublisher``,
   which needs a room. ``RecordingPublisher`` accepts the same calls and keeps
   them, timestamped, so board writes and cursor moves become measurable.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def _native_eot_loads() -> bool:
    """Probe the native module in a child process: a crash there cannot take us down."""
    probe = subprocess.run(
        [sys.executable, "-c", "import livekit.local_inference"],
        capture_output=True,
        timeout=60,
    )
    return probe.returncode == 0


def load_worker_runtime() -> None:
    """Import ``livekit.agents`` safely. Idempotent."""
    if "livekit.agents" in sys.modules:
        return
    if os.environ.get("TUTOR_STYLE_NATIVE_EOT") != "1" and not _native_eot_loads():
        stub = types.ModuleType("livekit.local_inference")
        for name in ("EOT", "VAD", "init_eot", "init_vad"):
            setattr(stub, name, object)
        stub.EOT_MAX_SAMPLES = 0  # type: ignore[attr-defined]
        stub.VAD_WINDOW_SAMPLES = 0  # type: ignore[attr-defined]
        sys.modules["livekit.local_inference"] = stub
    import livekit.agents  # noqa: F401


@dataclass
class Envelope:
    at: float
    kind: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]


@dataclass
class RecordingPublisher:
    """Stands in for ``EnvelopePublisher``: every ``publish_*`` call is kept, in order."""

    clock: Any = time.monotonic
    envelopes: list[Envelope] = field(default_factory=list)
    lesson_title: str | None = None
    lesson_subtitle: str | None = None

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("publish_"):
            raise AttributeError(name)

        async def record(*args: Any, **kwargs: Any) -> str:
            self.envelopes.append(Envelope(self.clock(), name, args, kwargs))
            return ""

        return record

    def of(self, kind: str) -> list[Envelope]:
        return [envelope for envelope in self.envelopes if envelope.kind == kind]

    def board_texts(self) -> list[str]:
        """Every text line the board received, in order (notes and headings)."""
        texts: list[str] = []
        for envelope in self.of("publish_board"):
            commands = envelope.args[0] if envelope.args else envelope.kwargs.get("commands", [])
            texts.extend(
                str(command.get("text", ""))
                for command in commands
                if isinstance(command, dict) and command.get("op") == "text"
            )
        return texts
