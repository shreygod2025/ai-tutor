"""Stage 1: a lesson PDF becomes the lesson the worker would receive.

The upload (bench) lane, through the web app's real extractor (``ingest.ts`` under
``vite-node``), which prints the launch and the lesson's sources as the lesson row
stores them, and writes each picture to a file in the bytes the lesson stores.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eval.tutor_lab.runtime import REPO_ROOT


@dataclass
class Ingested:
    lane: str
    launch: dict[str, Any]
    extraction: dict[str, Any] | None
    timings_ms: dict[str, float]
    #: The lesson's pages as the lesson row stores them (``sources`` in ``lessons``).
    sources: list[dict[str, Any]]
    #: The DocumentIR the claim hands the worker with them (``documents.ir``).
    ir: dict[str, Any] | None = None
    #: Each picture's stored file by its asset id in ``sources``: ``file``, ``mimeType``,
    #: ``sha256``, ``mediaId`` and ``page``.
    assets: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def title(self) -> str:
        return str(self.launch.get("topicTitle") or "")

    @property
    def locale(self) -> str:
        return str(self.launch.get("locale", "en"))

    @property
    def minutes(self) -> float:
        return float(self.launch["sessionDuration"]["value"]) / 60


def _vite_node() -> str:
    for name in ("vite-node.cmd", "vite-node"):
        candidate = REPO_ROOT / "node_modules" / ".bin" / name
        if candidate.exists():
            return str(candidate)
    found = shutil.which("vite-node")
    if found:
        return found
    raise RuntimeError("vite-node not found; run npm install at the repo root")


def ingest_pdf(
    pdf: Path, minutes: float, learner_name: str | None, *, assets: Path | None = None
) -> Ingested:
    """``assets``: the folder the pictures are written to; by default ``ingest.ts``'s own,
    ``tmp/tutor-lab/ingest/<digest>/``."""
    command = [
        _vite_node(),
        "--config",
        str(REPO_ROOT / "apps" / "web" / "vitest.config.mts"),
        str(REPO_ROOT / "eval" / "tutor_lab" / "ingest.ts"),
        str(pdf.resolve()),
        str(minutes),
    ]
    if learner_name:
        command.append(learner_name)
    if assets is not None:
        command += ["--assets", str(assets.resolve())]
    completed = subprocess.run(
        command, cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=180
    )
    if completed.returncode != 0:
        raise RuntimeError(f"ingest failed: {completed.stderr.strip() or completed.stdout[-400:]}")
    data = json.loads(completed.stdout)
    return Ingested(
        data["lane"], data["launch"], data["extraction"], data["timingsMs"], data["sources"],
        data.get("ir"), data.get("assets") or {},
    )
