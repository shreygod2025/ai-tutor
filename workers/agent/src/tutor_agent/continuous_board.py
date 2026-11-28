"""Append-only document layout. Viewport changes never mutate curriculum or ink."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import textwrap
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from tutor_agent.board import (
    BODY_SIZE,
    INK,
    MARGIN,
    OP_ELLIPSE,
    OP_HIGHLIGHT,
    OP_POLYLINE,
    OP_TEXT,
    SERIES_COLOURS,
    TEXT_ADVANCE,
    TITLE_SIZE,
    Frame,
    groups_height,
    key_points_height,
    render_board_tagged,
    split_parts,
    table_height,
)
from tutor_agent.board_source import board_ink_run, board_shown_ms, board_source_fields
from tutor_agent.chart_rings import RING_MARK, ring_stroke
from tutor_agent.diagram import diagram_figure_height
from tutor_agent.ink_markers import PEN_MARKS
from tutor_agent.limits import CANVAS, ENUMS

log = logging.getLogger("tutor-agent")


def _plain_board_content(value: Any) -> Any:
    """Consume reserved ink markers even when a model puts them in a drawing tool."""
    if isinstance(value, str):
        return value.replace("[[", "").replace("]]", "").strip()
    if isinstance(value, list):
        return [_plain_board_content(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain_board_content(item) for key, item in value.items()}
    return value


def board_title_identity(value: str) -> str:
    """Title casing does not turn an existing section into a new one."""
    return board_note_identity(value).casefold()


def board_note_identity(value: str) -> str:
    """Whitespace is presentation; case can be the lesson itself (US/us)."""
    return " ".join(_plain_board_content(value).split())


def board_visual_identity(kind: str, spec: dict[str, Any]) -> str:
    identity = dict(_plain_board_content(spec))
    identity["title"] = board_title_identity(str(spec.get("title") or ""))
    # The body can teach case itself (US/us), and asset ids are case sensitive.
    return json.dumps([kind, identity], sort_keys=True, ensure_ascii=False)


#: Notes use the left three quarters of the board, a comfortable reading line.
NOTE_COLUMN_FRACTION = 0.75
#: A lesson image's frame, as a fraction of one board height.
IMAGE_FRAME_FRACTION = 0.7
#: Baseline distance between the rows of one note, in font sizes.
NOTE_LINE_RATIO = 1.6


#: The board is not one colour: the lesson's own notes are blue, what the tutor adds as it
#: talks is dark ink, and a question stands out in teal.
NOTE_INK = SERIES_COLOURS[0]
OWN_NOTE_INK = INK
QUESTION_INK = "#0f766e"


#: Short notes sit side by side, this many to a row, so the board is written across as well
#: as down; a long note, a question, a heading or a diagram takes the full width.
NOTE_ROW_COLUMNS = 2

#: The tutor's pen on words already written: ``[[highlight: words]]``, ``[[circle: words]]``
#: and ``[[underline: words]]`` as the tutor says them (their words are spoken where the
#: mark stands inside a sentence, ``ink_markers.pen_spoken``). The highlighter is the same
#: yellow the board's own marks use; the pen is red, the way a teacher's correcting pen is.
#: Its ring inside a chart picture, ``[[ring: a feature's name]]``, is a silent mark of its
#: own (``ring``).
MARK_TOOLS = PEN_MARKS
#: The strokes the pen makes on words already up (``_mark_command``); everything else drawn
#: is content.
_PEN_STROKES = (OP_HIGHLIGHT, OP_ELLIPSE, OP_POLYLINE)
HIGHLIGHTER = "#fde047"
PEN = "#ef4444"


@dataclass
class _Block:
    """A diagram the board has reserved space for, written piece by piece: part 0 is its
    title, then one part per line, step, row, group or labelled part of a figure, in the
    order the tutor reaches them."""

    parts: list[list[dict[str, Any]]]
    drawn: set[int] = field(default_factory=set)
    title: str = ""
    #: Where the block starts on the document, for the brain log; unknown after a restore.
    y: float | None = None

    def snapshot(self) -> dict[str, Any]:
        # Committed commands are already in the document; retain only the ink still
        # owed, with its part number and position, so recovery never lays it out again.
        return {
            "parts": [part if index not in self.drawn else []
                      for index, part in enumerate(self.parts)],
            "drawn": sorted(self.drawn),
            "title": self.title,
        }


def _mark_command(
    kind: str, line: dict[str, Any], at: int, length: int,
) -> dict[str, Any]:
    """One pen or highlighter stroke over the ``length`` characters at ``at`` of the written
    ``line`` (a text command). Its geometry is an estimate from the line's font, the way
    the board wraps text; ``on`` carries the line and the phrase's place in it, so the
    browser puts the stroke on the words as its handwriting face really draws them. The
    estimate alone drifts with the phrase's place in its line: live, 5 Nov 2026, session
    c9c94fa7 (ledger 20.1), "intro –", the last words of its line, was highlighted past the
    line's end, and every other mark of that turn right of its words."""
    font = float(line.get("fontSize") or BODY_SIZE)
    advance = font * TEXT_ADVANCE
    left = float(line["x"]) + at * advance
    baseline = float(line["y"])
    width = length * advance
    on = {
        "text": str(line.get("text") or ""), "x": float(line["x"]), "y": baseline,
        "fontSize": font, "at": at, "length": length,
    }
    if kind == "highlight":
        return {
            "op": OP_HIGHLIGHT,
            "points": [
                {"x": round(left - font * 0.1, 1), "y": round(baseline - font * 0.3, 1)},
                {"x": round(left + width + font * 0.1, 1), "y": round(baseline - font * 0.34, 1)},
            ],
            "color": HIGHLIGHTER,
            "size": max(1, int(font * 0.9)),
            "on": on,
        }
    if kind == "circle":
        return {
            "op": OP_ELLIPSE,
            "x": round(left - font * 0.35, 1),
            "y": round(baseline - font * 0.95, 1),
            "w": round(width + font * 0.7, 1),
            "h": round(font * 1.4, 1),
            "color": PEN,
            "on": on,
        }
    return {
        "op": OP_POLYLINE,
        "points": [
            {"x": round(left, 1), "y": round(baseline + font * 0.15, 1)},
            {"x": round(left + width, 1), "y": round(baseline + font * 0.2, 1)},
        ],
        "color": PEN,
        "size": 3,
        "on": on,
    }


def _revealed_over(
    commands: list[dict[str, Any]], reveal_ms: int | None
) -> list[dict[str, Any]]:
    """``commands`` as sent when they are written over ``reveal_ms`` (what is left of their
    marker's sentence, or the show span of text put up before the words about it): each
    text row is written over its share of that span by its characters, so the pen
    finishes with the voice, or as fast as the learner can watch it go up. Copies; the
    document keeps the commands without it, so nothing redrawn later is timed by a
    sentence long gone."""
    if reveal_ms is None:
        return commands
    rows = [
        len(str(command.get("text") or ""))
        for command in commands
        if command.get("op") == OP_TEXT and command.get("text")
    ]
    total = sum(rows)
    if not total:
        return commands
    return [
        {**command, "revealMs": round(reveal_ms * len(str(command["text"])) / total)}
        if command.get("op") == OP_TEXT and command.get("text")
        else command
        for command in commands
    ]


def fits_a_row_cell(text: str) -> bool:
    """Whether ``text`` is short enough to be one line in one cell of a row of notes."""
    cell = (CANVAS["boardWidth"] - MARGIN * 2) / NOTE_ROW_COLUMNS
    return len(text) <= max(1, int(cell / (BODY_SIZE * TEXT_ADVANCE)))


def _note_row_chars() -> int:
    """How many characters one row of a note holds: the notes column at the body size."""
    column_width = (CANVAS["boardWidth"] - MARGIN * 2) * NOTE_COLUMN_FRACTION
    return max(1, int(column_width / (BODY_SIZE * TEXT_ADVANCE)))


def note_rows(text: str) -> int:
    """How many rows of the board ``text`` takes as a note on a line of its own
    (``layout_note``), as a question's line is written."""
    return len(textwrap.wrap(text, width=_note_row_chars(), break_on_hyphens=False))


def layout_note(
    text: str, y: float, color: str = NOTE_INK, x: float = MARGIN
) -> tuple[list[dict[str, Any]], float]:
    """Lay out complete wrapped rows and reserve their space for the next note."""
    lines = textwrap.wrap(text, width=_note_row_chars(), break_on_hyphens=False)
    line_height = BODY_SIZE * NOTE_LINE_RATIO
    height = len(lines) * line_height + BODY_SIZE
    return [
        {
            "op": "text",
            "x": x,
            "y": y + i * line_height,
            "text": line,
            "fontSize": BODY_SIZE,
            "color": color,
        }
        for i, line in enumerate(lines)
    ], height


HIGHLIGHT, CIRCLE = ENUMS["boardMark"]


def attach_marks(
    commands: list[dict[str, Any]], marks: list[dict[str, str]] | None
) -> list[dict[str, Any]]:
    """Hang each mark on the first written line that holds its phrase whole.

    Only the phrase travels: the browser finds it in the ink it actually rendered, because
    handwriting width cannot be known here. A phrase that a line break split is dropped.
    """
    for mark in marks or []:
        phrase = " ".join(str(mark.get("text") or "").split())
        if mark.get("kind") not in ENUMS["boardMark"] or not phrase:
            continue
        for command in commands:
            text = command.get("text") if command.get("op") == "text" else None
            held = command.get("marks") or []
            if not isinstance(text, str) or len(held) >= CANVAS["maxMarksPerText"]:
                continue
            at = text.casefold().find(phrase.casefold())
            if at < 0:
                continue
            command["marks"] = [*held, {"kind": mark["kind"], "text": text[at : at + len(phrase)]}]
            break
    return commands


class ContinuousBoard:
    def __init__(self, publisher: Any) -> None:
        self.publisher = publisher
        #: For the brain log: the session whose board this is, when the publisher knows.
        self.session_id: str = str(getattr(publisher, "session_id", "") or "")
        self.y = float(MARGIN)
        self.step_id = ""
        self._written: set[tuple[str, str]] = set()
        #: What the newest content sits under: the latest heading and the notes and
        #: titles written since it. A heading is refused only when its words are already
        #: there, so a part the lesson comes back to gets its own heading over what
        #: follows, never the last part's (TCY: "Process Diagram" over a map).
        self.section: set[tuple[str, str]] = set()
        self._diagrams: set[str] = set()
        self._blocks: dict[str, _Block] = {}
        self._notes_in_step = 0
        self._shape_count = 0
        self._lock = asyncio.Lock()
        self.commands: list[dict[str, Any]] = []
        #: The row of short notes being filled: where it sits, where the board stood after
        #: it, and how many cells are taken. Anything else written closes it.
        self._row_y = 0.0
        self._row_end = -1.0
        self._row_cells = 0
        #: Asks for a checkpoint save after the board changed. It never waits: the session's
        #: one writer saves the newest board (``checkpoint.CheckpointWriter``).
        self.on_change: Callable[[], None] | None = None
        #: Inside ``together()``: commands kept to go out in one batch with what follows.
        self._holding = 0
        self._held: list[dict[str, Any]] = []
        #: For the brain log: seconds since this board existed, and the lesson's position
        #: (turn, beat, segment) when the session knows it. Never consulted for drawing.
        self._clock0 = time.monotonic()
        self.context: Callable[[], dict[str, Any]] | None = None

    def start_step(self, step_id: str) -> None:
        if step_id != self.step_id:
            self._notes_in_step = 0
        self.step_id = step_id

    def block_snapshot(self) -> dict[str, Any]:
        return {key: block.snapshot() for key, block in self._blocks.items()}

    def restore_blocks(self, saved: dict[str, Any]) -> None:
        self._blocks = {
            key: _Block(
                parts=value["parts"], drawn=set(value["drawn"]), title=value.get("title", "")
            )
            for key, value in saved.items()
        }
        # Earlier checkpoints used step-scoped diagram identities and saved no
        # pending parts. Their committed visual stays on the board after recovery.
        diagrams = set()
        for key in self._diagrams:
            values = json.loads(key)
            kind, spec = values[-2:]
            diagrams.add(board_visual_identity(kind, spec))
        self._diagrams = diagrams

    def _has_title(self, title: str) -> bool:
        return (
            ("#heading", board_title_identity(title)) in self._written
            or ("#note", board_note_identity(title)) in self._written
        )

    @contextlib.asynccontextmanager
    async def together(self) -> AsyncIterator[None]:
        """The board operations inside go out as one batch: a part's heading and the first
        note under it reach the learner together. A batch whose send fails stays owed and
        leaves with the next one."""
        self._holding += 1
        try:
            yield
        finally:
            self._holding -= 1
            if not self._holding and self._held:
                async with self._lock:
                    await self._publish([])

    async def _publish(self, commands: list[dict[str, Any]]) -> None:
        if self._shape_count + len(self._held) + len(commands) > CANVAS["maxTotalShapes"]:
            self._brain(
                "capacity", reason="shape count", shapes=self._shape_count,
                commands=len(commands), y=round(self.y),
            )
            raise ValueError("board shape capacity reached; preserve existing notes")
        if self._holding:
            self._held.extend(commands)
            return
        batch = [*self._held, *commands]
        if not batch:
            return
        run = board_ink_run()
        # Written over its sentence when drawn as its marker is heard; over the show span
        # when put up whole before the words about it (``shown_whole``).
        reveal_ms = run.reveal_ms if run is not None else board_shown_ms()
        started = time.monotonic()
        segment = await self.publisher.publish_board(
            _revealed_over(batch, reveal_ms), replace=False
        )
        sent = time.monotonic()
        self._held = []
        self.commands.extend(batch)
        self._shape_count += len(batch)
        if run is not None:
            # For the marker's ``ink_run`` line: when its ink left, on which segment.
            run.published(started, sent, segment, len(batch))

    async def _save(self) -> None:
        """The board changed: a checkpoint save is asked for, never waited on. A burst of
        changes is one write (the writer coalesces)."""
        if self.on_change is None:
            return
        run = board_ink_run()
        if run is not None:
            run.queued_save()
        self.on_change()

    def _brain(self, op: str, **fields: Any) -> None:
        """One brain log line for a board operation, with the clock and, when the session
        set ``context``, the lesson's turn, beat and segment. Never raises."""
        from tutor_agent.lesson.brain_log import brain

        try:
            where = dict(self.context()) if self.context is not None else {}
        except Exception:  # noqa: BLE001 - a log line must not break a draw
            where = {}
        where.update(board_source_fields())
        taken = {"session", "t", "op", "step", *fields}
        where = {key: value for key, value in where.items() if key not in taken}
        brain(
            "board_tool", session=self.session_id or None, **where,
            t=round(time.monotonic() - self._clock0, 1), op=op, step=self.step_id or None,
            **fields,
        )

    async def clear(self) -> None:
        """Wipe the board: the learner asked for the lesson again from the start."""
        self._brain("clear", shapes=self._shape_count, y=round(self.y))
        async with self._lock:
            self.y = float(MARGIN)
            self.step_id = ""
            self._written.clear()
            self.section = set()
            self._diagrams.clear()
            self._blocks.clear()
            self._notes_in_step = 0
            self._shape_count = 0
            self.commands = []
            self._held = []
            self._row_y, self._row_end, self._row_cells = 0.0, -1.0, 0
            await self.publisher.publish_board([], replace=True)
            await self._save()

    @property
    def notes_in_step(self) -> int:
        return self._notes_in_step

    async def heading(self, title: str) -> None:
        """Write a concept's title as a heading. Headings never count against the note cap."""
        title = _plain_board_content(title)
        if not title.strip():
            return
        async with self._lock:
            key = ("#heading", board_title_identity(title))
            if key in self.section or ("#note", board_note_identity(title)) in self.section:
                self._brain(
                    "heading", title=title, written=False,
                    reason="the heading this content is already under", y=round(self.y),
                )
                return
            width = max(1, int((CANVAS["boardWidth"] - MARGIN * 2) / (TITLE_SIZE * TEXT_ADVANCE)))
            lines = textwrap.wrap(title, width=width)
            line_height = TITLE_SIZE * NOTE_LINE_RATIO
            height = len(lines) * line_height + BODY_SIZE
            self._check_space(height, what="heading")
            self._brain(
                "heading", title=title, written=True, y=round(self.y), lines=len(lines),
                height=round(height),
            )
            commands = [
                {
                    "op": "text",
                    "x": MARGIN,
                    "y": self.y + TITLE_SIZE * 0.4 + i * line_height,
                    "text": line,
                    "fontSize": TITLE_SIZE,
                    "color": INK,
                }
                for i, line in enumerate(lines)
            ]
            await self._publish(commands)
            self._written.add(key)
            self.section = {key}
            self.y += height
            await self._save()

    async def write(
        self,
        text: str,
        marks: list[dict[str, str]] | None = None,
        color: str = NOTE_INK,
        flow: bool = True,
        case_top: float | None = None,
    ) -> None:
        """Append one key note in reading order. Short notes fill a row left to right before
        the board moves down; ``flow=False`` (a question) always takes its own line.
        ``case_top``: the note is a question asked on a case already up, which begins at that
        board y (``top_of``). Each of its lines carries it as ``caseTop``: while the question
        is the newest content, the browser's camera keeps the case and the question in view
        together."""
        text = _plain_board_content(text)
        if not text.strip():
            return
        async with self._lock:
            identity = board_note_identity(text) if flow else board_title_identity(text)
            # Notes belong to the document, regardless of compiler item or step id.
            # A question may deliberately be asked again in a later task. A note that
            # says what the heading above it says is still written (user decision, 18 Oct
            # 2026): only an identical note already up is refused.
            key = ("#note" if flow else self.step_id, identity)
            role = "question" if not flow else "own" if color == OWN_NOTE_INK else "note"
            if key in self._written:
                self._brain(
                    "write", role=role, text=text, written=False, reason="already on the board",
                    y=round(self.y),
                )
                return
            short = flow and fits_a_row_cell(text)
            beside = (
                short
                and self._row_end == self.y
                and 0 < self._row_cells < NOTE_ROW_COLUMNS
            )
            if beside:
                # The next cell of the row the last short note opened: across, not down.
                cell = (CANVAS["boardWidth"] - MARGIN * 2) / NOTE_ROW_COLUMNS
                top, column = self._row_y, self._row_cells + 1
                commands, _height = layout_note(
                    text, self._row_y, color, x=MARGIN + self._row_cells * cell
                )
                await self._publish(attach_marks(commands, marks))
                self._row_cells += 1
            else:
                commands, height = layout_note(text, self.y, color)
                if case_top is not None and case_top < self.y:
                    commands = [{**command, "caseTop": round(case_top, 1)} for command in commands]
                self._check_space(height, what=role)
                top, column = self.y, 1
                await self._publish(attach_marks(commands, marks))
                self._row_y = self.y
                self.y += height
                self._row_end = self.y if short else -1.0
                self._row_cells = 1 if short else 0
            self._written.add(key)
            self.section.add(key)
            self._notes_in_step += 1
            log.info(
                "board note written step=%s words=%d beside=%s",
                self.step_id, len(text.split()), beside,
            )
            self._brain(
                "write", role=role, text=text, written=True, words=len(text.split()),
                beside=beside, col=column, lines=len(commands), color=color, y=round(top),
                marks=len(marks or []),
            )
            await self._save()

    async def visual(self, markup: str) -> bool:
        """Draw an inline ``<<kind: title | ...>>`` visual the moment it is heard."""
        parsed = parse_visual_markup(_plain_board_content(markup))
        if parsed is None:
            log.warning("inline visual not understood: %s", markup)
            self._brain(
                "visual", written=False, reason="markup not understood", chars=len(str(markup)),
            )
            return False
        kind, spec = parsed
        try:
            await self.diagram(kind, **spec)
        except ValueError as error:
            log.warning("inline visual not drawn (%s): %s", error, markup)
            return False
        return True

    def _check_space(self, height: float, what: str = "item") -> None:
        if self.y + height > CANVAS["maxDocumentHeight"]:
            self._brain(
                "capacity", reason="document height", what=what, y=round(self.y),
                height=round(height), shapes=self._shape_count,
            )
            raise ValueError("board document capacity reached; preserve existing notes")

    async def diagram(
        self,
        kind: str,
        marks: list[dict[str, str]] | None = None,
        part: int | None = None,
        **spec: Any,
    ) -> None:
        """Draw a block, or one piece of it. The first call reserves the block's space and
        draws its title once in the document. ``part=n`` adds its n-th line, step, row or
        group when it has not been drawn; ``part=None`` draws whatever is still missing.
        A list revealed with speech keeps its reserved position across turns and recovery."""
        spec = _plain_board_content(spec)
        async with self._lock:
            key = board_visual_identity(kind, spec)
            block = self._blocks.get(key)
            if block is None:
                if key in self._diagrams:
                    # A committed visual restored from an earlier checkpoint.
                    self._brain(
                        "diagram", kind=kind, part=part, written=False,
                        reason="restored from checkpoint",
                        title=str(spec.get("title") or "") or None, y=round(self.y),
                    )
                    return
                title = str(spec.get("title") or "")
                layout_spec = dict(spec)
                if self._has_title(title):
                    layout_spec["title"] = ""
                height = diagram_height(kind, layout_spec)
                self._check_space(height, what=kind)
                frame = Frame(0, self.y, CANVAS["boardWidth"], height)
                tagged = render_board_tagged(kind, frame, **layout_spec)
                block = _Block(
                    parts=split_parts(attach_marks(tagged, marks)),
                    title=str(layout_spec.get("title") or ""),
                    y=self.y,
                )
                self._blocks[key] = block
                self._diagrams.add(key)
                self.y += height
            if part is None:
                wanted: list[int] = list(range(len(block.parts)))
            elif 0 < part < len(block.parts):
                wanted = [0, part]
            else:
                wanted = [0]
            batch = [
                command
                for index in wanted
                if index not in block.drawn
                for command in block.parts[index]
            ]
            fresh = [index for index in wanted if index not in block.drawn]
            block_y = round(block.y) if block.y is not None else None
            self._brain(
                "diagram", kind=kind, part=part, parts_drawn=fresh or None,
                parts_total=len(block.parts),
                title=str(spec.get("title") or spec.get("alt") or "") or None,
                commands=len(batch), y=block_y,
                asset_id=str(spec.get("asset_id") or "") or None,
                written=bool(fresh),
                reason=None if fresh else "piece already drawn",
            )
            if batch:
                await self._publish(batch)
            for index in fresh:
                # One line per piece, as the learner saw it go up: the title, then each
                # line, step, row or group, with where it sits.
                texts = [
                    str(command.get("text") or "")
                    for command in block.parts[index]
                    if command.get("op") == OP_TEXT and command.get("text")
                ]
                ys = [float(command["y"]) for command in block.parts[index] if "y" in command]
                self._brain(
                    "piece", kind=kind, part=index, parts_total=len(block.parts),
                    text=" | ".join(texts) or (block.title if index == 0 else None),
                    y=round(min(ys)) if ys else block_y, commands=len(block.parts[index]),
                )
            if fresh:
                # A failed publish owes the same parts on retry. It must not claim
                # their title or content has reached the learner.
                block.drawn.update(fresh)
                title = str(spec.get("title") or "")
                if title:
                    self._written.add(("#heading", board_title_identity(title)))
                    self.section.add(("#heading", board_title_identity(title)))
                await self._save()

    async def mark(self, kind: str, phrase: str) -> bool:
        """The tutor's pen on words already on the board: a highlighter swipe, a ring or an
        underline over the latest written line that holds ``phrase``. Nothing new is
        written; the stroke carries the line and the phrase's place in it, and the browser
        lays it on the words as they are drawn (``_mark_command``)."""
        if kind not in MARK_TOOLS:
            return False
        phrase = " ".join(str(_plain_board_content(phrase)).split())
        wanted = phrase.casefold()
        if not wanted:
            return False
        async with self._lock:
            for command in reversed(self.commands):
                if command.get("op") != OP_TEXT:
                    continue
                text = str(command.get("text") or "")
                at = text.casefold().find(wanted)
                if at < 0:
                    continue
                stroke = _mark_command(kind, command, at, len(phrase))
                if stroke in self.commands:
                    # Words already marked this way are not marked again (TCY: "repeats
                    # highlights").
                    self._brain(
                        "mark", kind=kind, phrase=phrase, placed=False,
                        reason="already marked", on=text, token=f"{kind}: {phrase}",
                    )
                    return True
                await self._publish([stroke])
                await self._save()
                self._brain(
                    "mark", kind=kind, phrase=phrase, placed=True, on=text,
                    y=round(float(command["y"])), token=f"{kind}: {phrase}",
                )
                return True
        self._brain(
            "mark", kind=kind, phrase=phrase, placed=False, reason="no line holds it",
            y=round(self.y), token=f"{kind}: {phrase}",
        )
        return False

    def pictures_up(self) -> list[str]:
        """The asset ids of the pictures on the board, the latest drawn first, each once."""
        seen: list[str] = []
        for command in reversed(self.commands):
            asset_id = str(command.get("assetId") or "") if command.get("op") == "image" else ""
            if asset_id and asset_id not in seen:
                seen.append(asset_id)
        return seen

    async def ring(
        self, asset_id: str, box: tuple[float, float, float, float], pixels: tuple[int, int],
        *, name: str,
    ) -> bool:
        """The tutor's pen rings a feature inside a chart picture already up: an ellipse
        around ``box`` (fractions of the picture, ``pixels`` its size) in the frame the
        picture was drawn in, the latest time it was (``chart_rings.ring_stroke``). False
        when the picture is not on the board; a feature already ringed is not ringed again."""
        async with self._lock:
            frame = next(
                (
                    command for command in reversed(self.commands)
                    if command.get("op") == "image" and command.get("assetId") == asset_id
                ),
                None,
            )
            if frame is None:
                self._brain("mark", kind=RING_MARK, phrase=name, placed=False,
                            reason="the picture is not up", asset_id=asset_id)
                return False
            stroke = ring_stroke(frame, pixels, box, color=PEN)
            if stroke in self.commands:
                self._brain("mark", kind=RING_MARK, phrase=name, placed=False,
                            reason="already marked", asset_id=asset_id)
                return True
            await self._publish([stroke])
            await self._save()
            self._brain("mark", kind=RING_MARK, phrase=name, placed=True, asset_id=asset_id,
                        y=round(float(stroke["y"])), token=f"{RING_MARK}: {name}")
            return True

    def _note_at(self, text: str) -> tuple[int, int] | None:
        """Where the note ``text`` stands in the document, the latest time it was written:
        the commands of its first and last lines. None when it is not on the board."""
        lines = [
            str(line["text"]) for line in layout_note(str(_plain_board_content(text)), 0.0)[0]
        ]
        if not lines:
            return None
        rows = [at for at, command in enumerate(self.commands) if command.get("op") == OP_TEXT]
        for start in range(len(rows) - len(lines), -1, -1):
            if all(
                self.commands[rows[start + n]].get("text") == line for n, line in enumerate(lines)
            ):
                return rows[start], rows[start + len(lines) - 1]
        return None

    def top_of(self, *, text: str = "", asset_id: str = "") -> float | None:
        """Where a note (``text``) or a picture (``asset_id``) already up begins on the
        board: the ``y`` its first line or its frame was drawn at, the latest time it was
        drawn. None when it is not on the board."""
        if asset_id:
            for command in reversed(self.commands):
                if command.get("op") == "image" and command.get("assetId") == asset_id:
                    return float(command["y"])
            return None
        found = self._note_at(text) if text.strip() else None
        return float(self.commands[found[0]]["y"]) if found is not None else None

    def written_after(self, text: str) -> bool:
        """Whether anything but the pen's marks went up after the note ``text``: a reader
        following the newest ink has left it behind. False when it is not on the board."""
        found = self._note_at(text)
        return found is not None and any(
            command.get("op") not in _PEN_STROKES for command in self.commands[found[1] + 1 :]
        )

    async def point_at(self, kind: str, text: str, words: int) -> bool:
        """The pen points back at the note ``text``, already up: a mark over its first
        ``words`` words, which the camera glances at (a pen mark on earlier content), so the
        note is in view again. False when it is not on the board or those words are marked
        already."""
        if kind not in MARK_TOOLS:
            return False
        async with self._lock:
            found = self._note_at(text)
            if found is None:
                self._brain("mark", kind=kind, placed=False, reason="the note is not up",
                            on=text)
                return False
            command = self.commands[found[0]]
            line = str(command.get("text") or "")
            phrase = " ".join(line.split()[:words])
            stroke = _mark_command(kind, command, max(0, line.find(phrase)), len(phrase))
            if not phrase or stroke in self.commands:
                self._brain("mark", kind=kind, phrase=phrase, placed=False,
                            reason="already marked", on=line)
                return False
            await self._publish([stroke])
            await self._save()
            self._brain("mark", kind=kind, phrase=phrase, placed=True, on=line,
                        y=round(float(command["y"])), why="pointed back at")
            return True


#: Inline visual kinds as the tutor writes them, and the board kind each one draws.
MARKUP_KINDS = {
    "flow": "flow",
    "flowchart": "flow",
    "table": "table",
    "groups": "groups",
    "points": "key_points",
    "key_points": "key_points",
    "bar": "bar_chart",
    "bar_chart": "bar_chart",
    "line": "line_chart",
    "line_chart": "line_chart",
}
_KIND_MARKUP = {
    "flow": "flow",
    "table": "table",
    "groups": "groups",
    "key_points": "points",
    "bar_chart": "bar",
    "line_chart": "line",
}


def _cell(value: Any, separators: str = "") -> str:
    """One piece of inline markup: a single line with no separator it would break on."""
    text = str(value).replace("|", " ").replace("<<", " ").replace(">>", " ")
    for token in separators:
        text = text.replace(token, " ")
    return " ".join(text.split())


def parse_visual_markup(markup: str) -> tuple[str, dict[str, Any]] | None:
    """``kind: Title | part | part`` to a board ``(kind, spec)``, or None if unreadable.

    flow: steps. points: lines. table: ``Header ; Header`` then rows of ``cell ; cell``.
    groups: ``Heading: item, item``. bar and line: ``label: number``, optional ``unit: %``.
    """
    head, colon, body = str(markup).partition(":")
    kind = MARKUP_KINDS.get(head.strip().lower().replace(" ", "_"))
    parts = [part.strip() for part in body.split("|") if part.strip()]
    if kind is None or not colon or len(parts) < 2:
        return None
    title, items = parts[0], parts[1:]
    if kind == "flow":
        return kind, {"title": title, "steps": items}
    if kind == "key_points":
        return kind, {"title": title, "lines": items}
    if kind == "table":
        table = [[cell.strip() for cell in item.split(";")] for item in items]
        return kind, {"title": title, "headers": table[0], "rows": table[1:]}
    if kind == "groups":
        groups = []
        for item in items:
            name, _, rest = item.partition(":")
            entries = [entry.strip() for entry in rest.split(",") if entry.strip()]
            groups.append({"name": name.strip(), "items": entries})
        return kind, {"title": title, "groups": groups}
    labels: list[str] = []
    values: list[float] = []
    unit = ""
    for item in items:
        label, _, number = item.rpartition(":")
        if label.strip().lower() == "unit":
            unit = number.strip()
            continue
        try:
            values.append(float(number.strip().rstrip("%").replace(",", "")))
        except ValueError:
            return None
        labels.append(label.strip())
    if not labels:
        return None
    spec = {"title": title, "labels": labels, "series_names": [title], "values": [values]}
    return kind, {**spec, "unit": unit}


def visual_markup(kind: str, spec: dict[str, Any]) -> str | None:
    """The inline form of a planned visual, or None when it has none (a multi-series chart)."""
    head = _KIND_MARKUP.get(kind)
    title = _cell(spec.get("title") or "")
    if head is None or not title:
        return None
    if kind == "flow":
        parts = [_cell(step) for step in spec.get("steps") or []]
    elif kind == "key_points":
        parts = [_cell(line) for line in spec.get("lines") or []]
    elif kind == "table":
        table = [spec.get("headers") or [], *(spec.get("rows") or [])]
        parts = [" ; ".join(_cell(cell, ";") for cell in row) for row in table]
    elif kind == "groups":
        parts = [
            _cell(group.get("name", ""), ":")
            + ": "
            + ", ".join(_cell(item, ",:") for item in group.get("items") or [])
            for group in spec.get("groups") or []
            if isinstance(group, dict)
        ]
    else:
        series = spec.get("values") or []
        labels = spec.get("labels") or []
        if len(series) != 1 or len(series[0]) != len(labels):
            return None
        parts = [
            f"{_cell(label, ':')}: {float(value):g}"
            for label, value in zip(labels, series[0], strict=True)
        ]
        if spec.get("unit"):
            parts.append(f"unit: {_cell(spec['unit'], ':')}")
    parts = [part for part in parts if part.strip()]
    if not parts:
        return None
    return f"<<{head}: {title} | " + " | ".join(parts) + ">>"


def diagram_height(kind: str, spec: dict[str, Any]) -> float:
    """How tall a document frame ``kind`` needs.

    Wrapped text (key points, categories) is measured: the document scrolls, so the
    frame grows instead of the text being cut short. Everything else keeps its fixed
    proportions, capped at one board height.
    """
    width = float(CANVAS["boardWidth"])
    title = str(spec.get("title") or "")
    if kind == "key_points":
        return key_points_height(title, list(spec.get("lines") or []), width)
    if kind == "groups":
        return groups_height(title, list(spec.get("groups") or []), width)
    if kind == "table":
        return table_height(
            title,
            list(spec.get("headers") or []),
            [list(r) for r in spec.get("rows") or []],
            width,
        )
    if kind == "diagram":
        # Measured like a list: the figure's own extent, labels included, under its title.
        return diagram_figure_height(title, spec, width)
    if kind == "image":
        # A lesson picture fits on screen with its title; nobody should scroll to see it.
        return float(CANVAS["boardHeight"]) * IMAGE_FRAME_FRACTION
    height = float(CANVAS["boardHeight"])
    if kind == "flow":
        height = MARGIN * 3 + (1 if len(spec.get("steps", [])) <= 3 else 2) * BODY_SIZE * 6
    return min(height, float(CANVAS["boardHeight"]))
