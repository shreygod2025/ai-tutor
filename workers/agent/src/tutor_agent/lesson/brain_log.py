"""One log line per decision the tutor brain makes, so a session can be traced afterwards.

Every line starts with ``brain `` and names its event, then ``key=value`` fields, with the
session and the turn number first. A value with spaces is quoted; text is clipped to
``LIMITS.lesson.brainLog.maxTextChars``, a whole card (DEBUG only) to ``maxCardChars``.
Nothing here ever raises, and nothing here changes what is taught.

The lines are read back with ``scripts/brain-trace.py``, which turns a worker log into a
per-session timeline. The logger is ``tutor-agent.brain``; ``LOG_LEVEL=DEBUG`` adds the
cards the model was handed.
"""

from __future__ import annotations

import logging
from typing import Any

from tutor_agent.limits import LESSON

log = logging.getLogger("tutor-agent.brain")

BRAIN = LESSON["brainLog"]
PREFIX = "brain"


def clip(text: Any, limit: int | None = None) -> str:
    """``text`` on one line, cut to ``limit`` characters (the text limit by default)."""
    flat = " ".join(str(text if text is not None else "").split())
    cap = int(BRAIN["maxTextChars"]) if limit is None else int(limit)
    return flat if len(flat) <= cap else flat[: max(0, cap - 1)].rstrip() + "…"


def _value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.2f}"
    if isinstance(value, list | tuple | set | frozenset):
        return ",".join(_value(v) for v in value) or "-"
    text = clip(value) if not isinstance(value, int) else str(value)
    if text == "":
        return '""'
    if any(ch.isspace() for ch in text) or "=" in text or '"' in text:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def format_line(event: str, fields: dict[str, Any]) -> str:
    """``brain event=... key=value ...``: the line as it is logged."""
    parts = [PREFIX, f"event={event}"]
    for key, value in fields.items():
        if value is None:
            continue
        parts.append(f"{key}={_value(value)}")
    return " ".join(parts)


#: The record attribute that carries a brain line's event and fields for a handler that
#: measures them (``tutor_agent.turn_metrics``). Its leading underscore keeps it out of what
#: LiveKit's log formatters print; its values are plain (a number, a flag, a string) so the
#: record still pickles when a job process forwards it to the worker's log handler.
RECORD_ATTRIBUTE = "_brain"


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return _value(value)


def brain(event: str, **fields: Any) -> None:
    """Log one decision at INFO. Never raises: a log line must not break a turn."""
    try:
        carried = (event, {key: _plain(value) for key, value in fields.items()})
        log.info(format_line(event, fields), extra={RECORD_ATTRIBUTE: carried})
    except Exception:  # noqa: BLE001 - logging never stops the lesson
        pass


def brain_debug(event: str, **fields: Any) -> None:
    """Log the fuller picture (a card, a raw model reply) at DEBUG."""
    if not log.isEnabledFor(logging.DEBUG):
        return
    try:
        log.debug(format_line(event, fields))
    except Exception:  # noqa: BLE001
        pass


def card_text(card: str) -> str:
    """A card clipped for a DEBUG line."""
    return clip(card, int(BRAIN["maxCardChars"]))


__all__ = [
    "BRAIN",
    "PREFIX",
    "RECORD_ATTRIBUTE",
    "brain",
    "brain_debug",
    "card_text",
    "clip",
    "format_line",
]
