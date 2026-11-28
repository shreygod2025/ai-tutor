"""Development-only: what the tutor and the learner actually said, one Markdown file per
session, and the board as the learner saw it, one ledger per session beside it.

Set ``TUTOR_DEV_TRANSCRIPT_DIR`` locally to compare a lesson turn by turn with its script or
with another tutor's transcript. Off by default: learner speech is personal data, so this
never runs in a deployment. Writing is best-effort and never raises, so it cannot break a turn.

``transcript-<session>.md`` is appended one turn at a time. ``board-<session>.md`` is the
board ledger (``tutor_agent.board_ledger``): it is rebuilt from the brain log as the session
runs and rewritten whole on every board event, so a crash leaves the last complete board.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from tutor_agent.board_ledger import BoardLedger, parse_brain_line

log = logging.getLogger("tutor-agent")

_WHO = {"assistant": "Tutor", "user": "Learner"}
BRAIN_LOGGER = "tutor-agent.brain"


def append_turn(
    directory: str, session_id: str, role: str, text: str, *, interrupted: bool
) -> None:
    if not directory or not text.strip() or role not in _WHO:
        return
    try:
        path = Path(directory) / f"transcript-{session_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not path.exists()
        with path.open("a", encoding="utf-8") as handle:
            if fresh:
                handle.write(f"# Lesson transcript {session_id}\n\n")
            stamp = datetime.now(UTC).strftime("%H:%M:%S")
            cut = " _(cut off)_" if interrupted else ""
            handle.write(f"**{_WHO[role]}** `{stamp}`{cut}: {' '.join(text.split())}\n\n")
    except OSError as error:
        log.warning("dev transcript not written session=%s: %s", session_id, error)


class BoardLedgerFile(logging.Handler):
    """Listens to the brain logger for one session and keeps its ledger file current."""

    def __init__(self, directory: str, session_id: str) -> None:
        super().__init__(level=logging.INFO)
        self.session_id = session_id
        self.path = Path(directory) / f"board-{session_id}.md"
        self.ledger = BoardLedger(session_id)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            fields = parse_brain_line(record.getMessage())
            if fields and fields.get("session") == self.session_id and self.ledger.feed(fields):
                self.write()
        except Exception:  # noqa: BLE001 - a ledger must never break a turn
            pass

    def write(self) -> None:
        """The whole ledger, replaced atomically and flushed to disk."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".md.tmp")
            with temporary.open("w", encoding="utf-8") as handle:
                handle.write(self.ledger.render())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except OSError as error:
            log.warning("board ledger not written session=%s: %s", self.session_id, error)


def start_board_ledger(directory: str, session_id: str) -> BoardLedgerFile | None:
    """Attach a ledger to the brain logger when the transcript folder is set; else None."""
    if not directory:
        return None
    try:
        handler = BoardLedgerFile(directory, session_id)
        logger = logging.getLogger(BRAIN_LOGGER)
        if logger.getEffectiveLevel() > logging.INFO:
            # The ledger is made of INFO lines: a quieter LOG_LEVEL would leave it empty.
            logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        handler.write()
        return handler
    except Exception as error:  # noqa: BLE001 - dev aid only
        log.warning("board ledger not started session=%s: %s", session_id, error)
        return None


def stop_board_ledger(handler: BoardLedgerFile | None) -> None:
    """Write the final ledger and detach it."""
    if handler is None:
        return
    try:
        logging.getLogger(BRAIN_LOGGER).removeHandler(handler)
        handler.write()
    except Exception:  # noqa: BLE001
        pass


__all__ = ["BoardLedgerFile", "append_turn", "start_board_ledger", "stop_board_ledger"]
