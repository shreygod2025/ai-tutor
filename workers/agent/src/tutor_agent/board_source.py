"""Internal correlation for one caption marker's queued board operation."""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

_SOURCE: ContextVar[tuple[str, str] | None] = ContextVar("board_source", default=None)


@dataclass
class InkRun:
    """How one heard marker's board operation went, for the ``ink_run`` brain line.

    ``heard_at`` is ``time.monotonic()`` when the marker fired and ``released_at`` when its
    hold for the voice ended and the operation began. The board records each publish and
    each checkpoint save it asked for (``saves_queued``: asked, never waited on).
    ``reveal_ms`` is the only field read for drawing: the span of the marker's
    sentence its text is written over (``revealMs``), ``reveal`` saying whether the voice
    had measured it or it was estimated at the voice's pace.
    """

    heard_at: float
    released_at: float | None = None
    reveal_ms: int | None = None
    reveal: str = ""
    published_at: float | None = None
    published_wall_ms: int | None = None
    send_ms: float = 0.0
    saves_queued: int = 0
    shapes: int = 0
    segments: list[str] = field(default_factory=list)

    def published(self, started: float, sent: float, segment: object, shapes: int) -> None:
        if self.published_at is None:
            self.published_at = started
            self.published_wall_ms = int(time.time() * 1000 - (sent - started) * 1000)
        self.send_ms += (sent - started) * 1000
        self.shapes += shapes
        if isinstance(segment, str) and segment:
            self.segments.append(segment)

    def queued_save(self) -> None:
        self.saves_queued += 1


_RUN: ContextVar[InkRun | None] = ContextVar("board_ink_run", default=None)
_SHOWN: ContextVar[int | None] = ContextVar("board_shown", default=None)


@contextmanager
def board_source(source_id: str, token: str, run: InkRun | None = None) -> Iterator[None]:
    restore = _SOURCE.set((source_id, token))
    restore_run = _RUN.set(run)
    try:
        yield
    finally:
        _RUN.reset(restore_run)
        _SOURCE.reset(restore)


def board_source_fields() -> dict[str, str]:
    source = _SOURCE.get()
    return {"source_id": source[0], "source_token": source[1]} if source is not None else {}


def board_ink_run() -> InkRun | None:
    """The run of the marker whose board operation is in progress, if any."""
    return _RUN.get()


@contextmanager
def shown_whole(reveal_ms: int) -> Iterator[None]:
    """The board operations inside put up text the tutor talks about once it is there (a
    task's model answer, a step's example or passage): each of their text commands is
    written over ``reveal_ms``, split across its rows by characters (``revealMs``)."""
    restore = _SHOWN.set(reveal_ms)
    try:
        yield
    finally:
        _SHOWN.reset(restore)


def board_shown_ms() -> int | None:
    """The span text drawn inside ``shown_whole`` is written over, if any."""
    return _SHOWN.get()
