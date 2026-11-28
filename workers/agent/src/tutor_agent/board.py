"""Whiteboard renderers: a small structured spec in, validated draw ops out.

The LLM never draws. It calls a board tool with a kind from
``LIMITS.enums.boardKind`` and a few lists (labels, values, rows, lines), and
this module lays that out deterministically on the ``LIMITS.canvas`` board in
the closed ``LIMITS.enums.drawOp`` vocabulary the browser's parser accepts. A
malformed spec raises ``BoardSpecError`` and the tool reports it back to the
model instead of drawing something half-right.

Every renderer draws into a ``Frame`` — the whole board by default, or one
panel of it when several things share the board (``compose_board``): a chart
with the questions about it beside it, a table with an example under it. Fonts
stay the same size in a panel; what adapts is the layout and how much text a
line may carry, so a panel is still readable rather than a shrunken photocopy.

Every coordinate here is board space (``boardWidth`` x ``boardHeight``); the
SVG adapter scales it to the screen.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from typing import Any

from tutor_agent.limits import CANVAS, ENUMS

BOARD_W = int(CANVAS["boardWidth"])
BOARD_H = int(CANVAS["boardHeight"])
MAX_TEXT = int(CANVAS["maxTextLength"])

#: Draw ops addressed by name and checked against the shared enum at import.
_DRAW_OPS = frozenset(ENUMS["drawOp"])


def _op(name: str) -> str:
    if name not in _DRAW_OPS:
        raise KeyError(f"{name!r} is not a member of LIMITS.enums.drawOp")
    return name


OP_RECT = _op("rect")
OP_TEXT = _op("text")
OP_ARROW = _op("arrow")
OP_POLYLINE = _op("polyline")
OP_ELLIPSE = _op("ellipse")
OP_FREEHAND = _op("freehand")
OP_HIGHLIGHT = _op("highlight")

#: Which piece of a block a command belongs to, so the continuous board can write a list
#: line by line as the tutor reaches each one: 0 is the title (and a table's header row),
#: then one part per line, step, row or group card. Stripped before anything is published.
PART = "_part"


def _tag(commands: list[dict[str, Any]], part: int) -> list[dict[str, Any]]:
    for command in commands:
        command[PART] = part
    return commands


def split_parts(commands: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The commands grouped by part, in part order, tags removed. Untagged commands are
    part 0, so a block that is drawn in one go is one part."""
    last = max((int(command.get(PART, 0)) for command in commands), default=0)
    parts: list[list[dict[str, Any]]] = [[] for _ in range(last + 1)]
    for command in commands:
        parts[int(command.pop(PART, 0))].append(command)
    return parts


BOARD_KINDS: tuple[str, ...] = tuple(ENUMS["boardKind"])
CHART_KINDS = frozenset({"bar_chart", "line_chart", "table", "groups", "image", "diagram"})

# Palette. Presentation only; the browser re-validates colours.
INK = "#172033"
MUTED = "#6b7280"
GRID = "#d9dde3"
DIVIDER = "#e5e7eb"
SERIES_COLOURS = ("#2563eb", "#f59e0b", "#10b981", "#ef4444")

# Layout. Presentation only — how big a title is, not how the lesson behaves.
MARGIN = 64
PANEL_MARGIN = 28
TITLE_SIZE = 30
LABEL_SIZE = 20
SMALL_SIZE = 16
BODY_SIZE = 25
#: The sizes a table is set in, largest first: a table whose rows do not fit its panel
#: even without their padding is set at the next size, down to the smallest readable.
TABLE_SIZES = (LABEL_SIZE, SMALL_SIZE, 13)
#: Approximate advance width of one character as a fraction of the font size.
CHAR_W = 0.52
#: Width of one character as the browser lays text out (``layoutBoardText``). Rows
#: are wrapped with it so the browser never re-wraps a row into the next one.
TEXT_ADVANCE = float(CANVAS["textAdvanceRatio"])
#: Baseline-to-baseline distance between wrapped rows, in font sizes.
ROW_RATIO = 1.3
#: Baseline spacing between single-row key points, and the tightest a panel allows.
KEY_POINT_SPACING = 2.6
KEY_POINT_MIN_SPACING = 1.2
#: A title wraps onto at most this many rows.
MAX_TITLE_ROWS = 2
#: A groups visual holds at most this many groups, each with this many items.
MAX_GROUPS = 6
MAX_GROUP_ITEMS = 5
_CARD_FILLS = ("#eff6ff", "#fffbeb", "#ecfdf5", "#fef2f2")

MAX_CATEGORIES = 8
MAX_SERIES = len(SERIES_COLOURS)
MAX_ROWS = 8
MAX_COLUMNS = 5
MAX_LINES = 8
MAX_STEPS = 6
MAX_PANELS = 4

# Compact 5x7 pen glyphs.  The model supplies words, never coordinates; these
# deterministic rows are expanded into bounded freehand paths by
# ``render_handwriting``.  Unsupported characters use the question-mark glyph.
_PEN_FONT = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    "?": ("01110", "10001", "00010", "00100", "00100", "00000", "00100"),
}

ANNOTATION_REGIONS = {
    "top": (180.0, 150.0, 920.0, 120.0),
    "middle": (180.0, 330.0, 920.0, 120.0),
    "bottom": (180.0, 510.0, 920.0, 120.0),
    "left": (100.0, 250.0, 500.0, 180.0),
    "right": (680.0, 250.0, 500.0, 180.0),
}


class BoardSpecError(ValueError):
    """The spec cannot be drawn as asked. The message is safe to hand to the model."""


@dataclass(frozen=True, slots=True)
class Frame:
    """A rectangle of the board a renderer draws into (board coordinates)."""

    x: float
    y: float
    w: float
    h: float

    @property
    def margin(self) -> float:
        return MARGIN if self.w >= BOARD_W * 0.9 else PANEL_MARGIN

    @property
    def left(self) -> float:
        return self.x + self.margin

    @property
    def right(self) -> float:
        return self.x + self.w - self.margin

    @property
    def top(self) -> float:
        return self.y + self.margin * 0.6

    @property
    def bottom(self) -> float:
        return self.y + self.h - self.margin * 0.7

    @property
    def inner_w(self) -> float:
        return self.right - self.left

    def chars(self, font: int) -> int:
        """How many characters of ``font`` fit across the frame."""
        return max(6, int(self.inner_w / (font * CHAR_W)))


FULL = Frame(0, 0, BOARD_W, BOARD_H)

#: Fraction of the board height the writing area occupies: the lower part of the
#: board, where a visual drawn into ``WRITING`` lands.
WRITING_AREA_FRACTION = 0.45
WRITING = Frame(
    0,
    BOARD_H * (1 - WRITING_AREA_FRACTION),
    BOARD_W,
    BOARD_H * WRITING_AREA_FRACTION,
)


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    if len(text) > limit:
        text = text[: max(1, limit - 1)].rstrip() + "…"
    return text[:MAX_TEXT] or " "


def _wrap(text: str, width: int) -> list[str]:
    """Whole words over as many rows as they need; only an over-long word is split."""
    rows = textwrap.wrap(
        " ".join(str(text).split()),
        width=max(1, width),
        break_long_words=True,
        break_on_hyphens=False,
    )
    return rows or [" "]


def _text(
    x: float, y: float, text: str, *, size: int = LABEL_SIZE, color: str = INK
) -> dict[str, Any]:
    return {
        "op": OP_TEXT,
        "x": round(x, 1),
        "y": round(y, 1),
        "text": _clip(text, 150),
        "fontSize": size,
        "color": color,
    }


def _rect(
    x: float, y: float, w: float, h: float, *, color: str = INK, fill: str | None = None
) -> dict[str, Any]:
    command: dict[str, Any] = {
        "op": OP_RECT,
        "x": round(x, 1),
        "y": round(y, 1),
        "w": round(max(w, 1), 1),
        "h": round(max(h, 1), 1),
        "color": color,
    }
    if fill is not None:
        command["fill"] = fill
    return command


def _line(points: list[tuple[float, float]], *, color: str = INK, size: int = 2) -> dict[str, Any]:
    return {
        "op": OP_POLYLINE,
        "points": [{"x": round(x, 1), "y": round(y, 1)} for x, y in points],
        "color": color,
        "size": size,
    }


def _arrow(x1: float, y1: float, x2: float, y2: float, *, color: str = INK) -> dict[str, Any]:
    return {
        "op": OP_ARROW,
        "x1": round(x1, 1),
        "y1": round(y1, 1),
        "x2": round(x2, 1),
        "y2": round(y2, 1),
        "color": color,
        "size": 3,
    }


def _title(title: str, frame: Frame) -> tuple[list[dict[str, Any]], float]:
    """The title rows (wrapped, not cut), and the y where content may start."""
    if not title.strip():
        return [], frame.top + 10
    size = TITLE_SIZE if frame.w >= BOARD_W * 0.9 else BODY_SIZE
    chars = max(6, int(frame.inner_w / (size * TEXT_ADVANCE)))
    rows = _wrap(title, chars)
    if len(rows) > MAX_TITLE_ROWS:
        rows = [*rows[: MAX_TITLE_ROWS - 1], _clip(" ".join(rows[MAX_TITLE_ROWS - 1 :]), chars)]
    y = frame.top + size
    commands = [
        _text(frame.left, y + i * size * ROW_RATIO, row, size=size) for i, row in enumerate(rows)
    ]
    return commands, y + (len(rows) - 1) * size * ROW_RATIO + size * 0.9


def _nice_max(value: float) -> float:
    """A round axis ceiling just above the largest value (10 -> 10, 34 -> 40)."""
    if value <= 0:
        return 1.0
    magnitude = 10 ** max(0, len(str(int(value))) - 1)
    for step in (1, 2, 2.5, 5, 10):
        ceiling = step * magnitude
        if ceiling >= value:
            return float(ceiling)
    return float(10 * magnitude)


def _series(
    labels: list[str], series_names: list[str], values: list[list[float]]
) -> tuple[list[str], list[str], list[list[float]]]:
    if not labels:
        raise BoardSpecError("labels must name at least one category")
    if len(labels) > MAX_CATEGORIES:
        raise BoardSpecError(f"at most {MAX_CATEGORIES} categories fit on the board")
    if not series_names or not values:
        raise BoardSpecError("series_names and values are required for a chart")
    if len(series_names) != len(values):
        raise BoardSpecError("series_names and values must have the same length")
    if len(series_names) > MAX_SERIES:
        raise BoardSpecError(f"at most {MAX_SERIES} series fit on the board")
    cleaned: list[list[float]] = []
    for name, row in zip(series_names, values, strict=True):
        if len(row) != len(labels):
            raise BoardSpecError(f"series {name!r} needs one value per label ({len(labels)})")
        try:
            numbers = [float(v) for v in row]
        except (TypeError, ValueError) as error:
            raise BoardSpecError(f"series {name!r} has a non-numeric value") from error
        if any(v < 0 for v in numbers):
            raise BoardSpecError("values must be zero or positive")
        cleaned.append(numbers)
    return (
        [_clip(label, 18) for label in labels],
        [_clip(name, 24) for name in series_names],
        cleaned,
    )


def _plot_area(frame: Frame, content_top: float) -> tuple[float, float, float, float]:
    """left, top, right, bottom of the axes inside ``frame`` below the title."""
    left = frame.left + 56
    top = content_top + 34
    right = frame.right
    bottom = frame.bottom - 34
    if bottom - top < 80 or right - left < 120:
        raise BoardSpecError("the panel is too small for a chart")
    return left, top, right, bottom


def _axes(
    unit: str, ceiling: float, plot: tuple[float, float, float, float]
) -> list[dict[str, Any]]:
    left, top, right, bottom = plot
    commands = [_line([(left, top), (left, bottom), (right, bottom)], color=INK, size=3)]
    ticks = 4
    for i in range(ticks + 1):
        value = ceiling * i / ticks
        y = bottom - (bottom - top) * i / ticks
        if i > 0:
            commands.append(_line([(left, y), (right, y)], color=GRID, size=1))
        label = f"{value:g}"
        commands.append(
            _text(left - 12 - 9 * len(label), y + 6, label, size=SMALL_SIZE, color=MUTED)
        )
    if unit.strip():
        commands.append(_text(left, top - 12, _clip(unit, 30), size=SMALL_SIZE, color=MUTED))
    return commands


def _legend(
    series_names: list[str], plot: tuple[float, float, float, float]
) -> list[dict[str, Any]]:
    left, top, right, _ = plot
    commands: list[dict[str, Any]] = []
    slot = min(200.0, (right - left) / max(1, len(series_names)))
    x = right - slot * len(series_names) + 20
    for index, name in enumerate(series_names):
        colour = SERIES_COLOURS[index]
        commands.append(_rect(x, top - 30, 20, 20, color=colour, fill=colour))
        commands.append(_text(x + 28, top - 13, _clip(name, 18), size=SMALL_SIZE, color=INK))
        x += slot
    return commands


def render_bar_chart(
    title: str,
    labels: list[str],
    series_names: list[str],
    values: list[list[float]],
    unit: str = "",
    frame: Frame = FULL,
) -> list[dict[str, Any]]:
    labels, series_names, values = _series(labels, series_names, values)
    ceiling = _nice_max(max(max(row) for row in values))
    commands, content_top = _title(title, frame)
    plot = _plot_area(frame, content_top)
    left, top, right, bottom = plot
    commands += _axes(unit, ceiling, plot) + _legend(series_names, plot)
    group_w = (right - left) / len(labels)
    bar_w = min(70.0, group_w * 0.7 / len(series_names))
    for c, label in enumerate(labels):
        group_left = left + group_w * c + (group_w - bar_w * len(series_names)) / 2
        for s, row in enumerate(values):
            h = (bottom - top) * (row[c] / ceiling) if ceiling else 0
            x = group_left + bar_w * s
            colour = SERIES_COLOURS[s]
            commands.append(_rect(x, bottom - h, bar_w, h, color=colour, fill=colour))
            value = f"{row[c]:g}"
            commands.append(
                _text(x + bar_w / 2 - 4.5 * len(value), bottom - h - 7, value, size=SMALL_SIZE)
            )
        commands.append(
            _text(
                left + group_w * c + group_w / 2 - 5 * len(label),
                bottom + 26,
                label,
                size=LABEL_SIZE if group_w > 90 else SMALL_SIZE,
            )
        )
    return commands


def render_line_chart(
    title: str,
    labels: list[str],
    series_names: list[str],
    values: list[list[float]],
    unit: str = "",
    frame: Frame = FULL,
) -> list[dict[str, Any]]:
    labels, series_names, values = _series(labels, series_names, values)
    if len(labels) < 2:
        raise BoardSpecError("a line chart needs at least two labels")
    ceiling = _nice_max(max(max(row) for row in values))
    commands, content_top = _title(title, frame)
    plot = _plot_area(frame, content_top)
    left, top, right, bottom = plot
    commands += _axes(unit, ceiling, plot) + _legend(series_names, plot)
    step = (right - left) / (len(labels) - 1)
    for s, row in enumerate(values):
        colour = SERIES_COLOURS[s]
        points = [
            (left + step * i, bottom - (bottom - top) * (v / ceiling)) for i, v in enumerate(row)
        ]
        commands.append(_line(points, color=colour, size=4))
        for (x, y), v in zip(points, row, strict=True):
            commands.append(
                {
                    "op": OP_ELLIPSE,
                    "x": round(x - 6, 1),
                    "y": round(y - 6, 1),
                    "w": 12,
                    "h": 12,
                    "color": colour,
                    "fill": colour,
                }
            )
            commands.append(_text(x - 4.5 * len(f"{v:g}"), y - 13, f"{v:g}", size=SMALL_SIZE))
    for i, label in enumerate(labels):
        commands.append(
            _text(left + step * i - 5 * len(label), bottom + 26, label, size=LABEL_SIZE)
        )
    return commands


def table_title(title: str, headers: list[str]) -> str:
    """``title``, or "" when it only writes out the table's header row, a cell per column
    between bars: the header row right under it says it already (live, 5 Nov 2026, session
    e4a587d2: "Criterion | Score | What the score reflects" over that very header row).
    The notes sheet prints none either (``tableTitle``)."""
    cells = [cell.strip() for cell in title.split("|")]
    return "" if len(headers) > 1 and len(cells) == len(headers) and all(cells) else title


def render_table(
    title: str, headers: list[str], rows: list[list[str]], frame: Frame = FULL
) -> list[dict[str, Any]]:
    if not headers:
        raise BoardSpecError("headers are required for a table")
    if len(headers) > MAX_COLUMNS:
        raise BoardSpecError(f"at most {MAX_COLUMNS} columns fit on the board")
    if len(rows) > MAX_ROWS:
        raise BoardSpecError(f"at most {MAX_ROWS} rows fit on the board")
    for row in rows:
        if len(row) != len(headers):
            raise BoardSpecError("every row needs one cell per header")
    commands, top = _title(table_title(title, headers), frame)
    _tag(commands, 0)
    top += 6
    font, col_w, laid = _table_rows(headers, rows, frame)
    room = frame.bottom - top
    for size in (font, *(size for size in TABLE_SIZES if size < font)):
        # A fixed panel: rows give up their padding, never their words, and when that
        # is not enough the whole table is set smaller. Nothing is ever shrunk around
        # text that no longer fits it.
        font, col_w, laid = _table_rows(headers, rows, frame, font=size)
        squeezed = _squeezed_rows(laid, room, font)
        if squeezed is not None:
            laid = squeezed
            break
    else:
        raise BoardSpecError("too many rows for this panel")
    y = top
    width = len(headers)
    for r, (cells, row_h) in enumerate(laid):
        # The grid and the header row belong with the title (part 0): the box goes up
        # first, empty. Each body cell's words are their own part, row by row, so a
        # cell is written as the tutor talks about it (user decision, 14 Oct 2026).
        for c in range(width):
            x = frame.left + col_w * c
            fill = "#eef2ff" if r == 0 else "#ffffff"
            commands.extend(_tag([_rect(x, y, col_w, row_h, color=INK, fill=fill)], 0))
        for c, lines in enumerate(cells):
            x = frame.left + col_w * c
            # Every word of a cell is written: a long cell wraps onto more lines and its
            # row grows, so nothing on the board ever ends in a cut.
            first = y + row_h / 2 - (len(lines) - 1) * font * ROW_RATIO / 2 + font * 0.38
            texts = [
                _text(x + 12, first + j * font * ROW_RATIO, line, size=font)
                for j, line in enumerate(lines)
            ]
            commands.extend(_tag(texts, 0 if r == 0 else (r - 1) * width + c + 1))
        y += row_h
    return commands


def _squeezed_rows(
    laid: list[tuple[list[list[str]], float]], room: float, font: int
) -> list[tuple[list[list[str]], float]] | None:
    """``laid`` fitted into ``room``: as it is when it fits, else every row cut to its
    share, but never below the height its own wrapped lines need. ``None`` when even
    that is too tall."""
    needed = sum(row_h for _, row_h in laid)
    if needed <= room:
        return laid
    scale = room / needed
    out = []
    for cells, row_h in laid:
        tallest = max(len(lines) for lines in cells)
        least = font * ROW_RATIO * tallest + font * 0.4
        out.append((cells, max(row_h * scale, least)))
    return out if sum(row_h for _, row_h in out) <= room + 0.5 else None


def _table_rows(
    headers: list[str], rows: list[list[str]], frame: Frame, font: int | None = None
) -> tuple[int, float, list[tuple[list[list[str]], float]]]:
    """The font, the column width, and every row (header first) as its wrapped cells with
    the height that row needs. ``font`` sets the table smaller than its columns would."""
    col_w = frame.inner_w / len(headers)
    if font is None:
        font = LABEL_SIZE if col_w > 200 else SMALL_SIZE
    cell_chars = max(6, int((col_w - 24) / (font * TEXT_ADVANCE)))
    laid: list[tuple[list[list[str]], float]] = []
    for cells in [headers, *rows]:
        wrapped = [_wrap(cell, cell_chars) for cell in cells]
        tallest = max(len(lines) for lines in wrapped)
        laid.append((wrapped, font * ROW_RATIO * tallest + font * 1.1))
    return font, col_w, laid


def table_height(title: str, headers: list[str], rows: list[list[str]], width: float) -> float:
    """How tall a ``width``-wide frame must be to hold this table with nothing cut."""
    if not headers:
        raise BoardSpecError("headers are required for a table")
    frame = Frame(0, 0, width, BOARD_H)
    _, top = _title(table_title(title, headers), frame)
    _, _, laid = _table_rows(headers, rows, frame)
    return top + 6 + sum(row_h for _, row_h in laid) + frame.margin * 0.7


def _check_key_points(lines: list[str]) -> None:
    if not lines:
        raise BoardSpecError("lines are required for key points")
    if len(lines) > MAX_LINES:
        raise BoardSpecError(f"at most {MAX_LINES} lines fit on the board")


def _key_point_rows(lines: list[str], frame: Frame) -> tuple[int, list[list[str]]]:
    """The body font for ``frame`` and every point wrapped to the panel width."""
    font = BODY_SIZE if frame.w >= BOARD_W * 0.6 else LABEL_SIZE
    chars = max(8, int((frame.inner_w - 30) / (font * TEXT_ADVANCE)))
    return font, [_wrap(line, chars) for line in lines]


def render_key_points(title: str, lines: list[str], frame: Frame = FULL) -> list[dict[str, Any]]:
    """Bulleted points. A long point wraps onto more rows; it is never cut short."""
    _check_key_points(lines)
    commands, y = _title(title, frame)
    _tag(commands, 0)
    font, points = _key_point_rows(lines, frame)
    y += font
    row_h = font * ROW_RATIO
    wrapped = sum(len(rows) - 1 for rows in points) * row_h
    gap = min(font * KEY_POINT_SPACING, (frame.bottom - y + font - wrapped) / len(lines))
    if gap < font * KEY_POINT_MIN_SPACING:
        raise BoardSpecError("too many lines for this panel")
    for part, rows in enumerate(points, start=1):
        line = [
            {
                "op": OP_ELLIPSE,
                "x": round(frame.left, 1),
                "y": round(y - font * 0.55, 1),
                "w": 12,
                "h": 12,
                "color": INK,
                "fill": INK,
            }
        ]
        for j, row in enumerate(rows):
            line.append(_text(frame.left + 26, y + j * row_h, row, size=font))
        commands.extend(_tag(line, part))
        y += gap + (len(rows) - 1) * row_h
    return commands


def key_points_height(title: str, lines: list[str], width: float) -> float:
    """How tall a ``width``-wide frame must be to hold these key points uncut."""
    _check_key_points(lines)
    frame = Frame(0, 0, width, BOARD_H)
    _, y = _title(title, frame)
    font, points = _key_point_rows(lines, frame)
    wrapped = sum(len(rows) - 1 for rows in points) * font * ROW_RATIO
    bottom = y + wrapped + len(lines) * font * KEY_POINT_SPACING
    return bottom + frame.margin * 0.7 + font * 0.5


def _fit_box_text(text: str, box_w: float, box_h: float, font: int) -> tuple[int, list[str]]:
    """A flow label wrapped inside its box, dropping to the small font before cutting."""
    size, rows, chars = font, [" "], 6
    for size in dict.fromkeys((font, SMALL_SIZE)):
        chars = max(6, int((box_w - 28) / (size * CHAR_W)))
        rows = _wrap(text, chars)
        if len(rows) * size * ROW_RATIO <= box_h - 8:
            return size, rows
    fit = max(1, int((box_h - 8) // (size * ROW_RATIO)))
    return size, [*rows[: fit - 1], _clip(" ".join(rows[fit - 1 :]), chars)]


def render_flow(title: str, steps: list[str], frame: Frame = FULL) -> list[dict[str, Any]]:
    if not steps:
        raise BoardSpecError("steps are required for a flow")
    if len(steps) > MAX_STEPS:
        raise BoardSpecError(f"at most {MAX_STEPS} steps fit on the board")
    commands, top = _title(title, frame)
    _tag(commands, 0)
    top += 16
    wide = frame.w >= BOARD_W * 0.6
    per_row = 3 if len(steps) > 4 else (2 if len(steps) == 4 else max(1, min(3, len(steps))))
    if not wide:
        per_row = 1
    rows = (len(steps) + per_row - 1) // per_row
    gap_x = 60.0
    gap_y = 44.0
    box_w = (frame.inner_w - gap_x * (per_row - 1)) / per_row
    box_h = min(96.0, (frame.bottom - top - gap_y * (rows - 1)) / rows)
    if box_h < 40:
        raise BoardSpecError("too many steps for this panel")
    font = LABEL_SIZE if box_w > 220 else SMALL_SIZE
    for i, step in enumerate(steps):
        row, col = divmod(i, per_row)
        x = frame.left + col * (box_w + gap_x)
        y = top + row * (box_h + gap_y)
        color = SERIES_COLOURS[i % len(SERIES_COLOURS)]
        box = [
            _rect(
                x,
                y,
                box_w,
                box_h,
                color=color,
                fill=("#eff6ff", "#fffbeb", "#ecfdf5", "#fef2f2")[i % len(SERIES_COLOURS)],
            )
        ]
        size, label = _fit_box_text(step, box_w, box_h, font)
        row_h = size * ROW_RATIO
        first = y + box_h / 2 - (len(label) - 1) * row_h / 2 + size * 0.38
        box.extend(_text(x + 14, first + j * row_h, row, size=size) for j, row in enumerate(label))
        commands.extend(_tag(box, i + 1))
        if i + 1 < len(steps):
            # The arrow into the next step is drawn with that step, never ahead of it.
            if col + 1 < per_row:
                link = [_arrow(x + box_w + 4, y + box_h / 2, x + box_w + gap_x - 6, y + box_h / 2)]
            else:
                # Elbow down to the start of the next row.
                mid_y = y + box_h + gap_y / 2
                next_x = frame.left + box_w / 2
                link = [
                    _line(
                        [(x + box_w / 2, y + box_h + 2), (x + box_w / 2, mid_y), (next_x, mid_y)],
                        color=INK,
                        size=3,
                    ),
                    _arrow(next_x, mid_y, next_x, y + box_h + gap_y - 4),
                ]
            commands.extend(_tag(link, i + 2))
    return commands


#: One group card: x, y, width, height, name rows, example rows, colour index.
_Card = tuple[float, float, float, float, list[str], list[list[str]], int]


def _check_groups(groups: list[Any]) -> list[tuple[str, list[str]]]:
    if not groups:
        raise BoardSpecError("groups are required")
    if len(groups) > MAX_GROUPS:
        raise BoardSpecError(f"at most {MAX_GROUPS} groups fit on the board")
    cleaned: list[tuple[str, list[str]]] = []
    for group in groups:
        if not isinstance(group, dict):
            raise BoardSpecError("each group needs a name and its items")
        name = " ".join(str(group.get("name") or "").split())
        items = [" ".join(str(item).split()) for item in group.get("items") or []]
        items = [item for item in items if item]
        if not name:
            raise BoardSpecError("each group needs a name")
        if len(items) > MAX_GROUP_ITEMS:
            raise BoardSpecError(f"at most {MAX_GROUP_ITEMS} items per group")
        cleaned.append((name, items))
    return cleaned


def _group_cards(
    groups: list[tuple[str, list[str]]], frame: Frame, top: float
) -> tuple[list[_Card], int, int, float]:
    """Card boxes with their wrapped heading and items, row by row, and the bottom edge."""
    per_row = min(3, len(groups)) if frame.w >= BOARD_W * 0.6 else 1
    gap = 28.0
    card_w = (frame.inner_w - gap * (per_row - 1)) / per_row
    head = LABEL_SIZE if card_w > 220 else SMALL_SIZE
    item = SMALL_SIZE
    head_chars = max(6, int((card_w - 28) / (head * TEXT_ADVANCE)))
    item_chars = max(6, int((card_w - 44) / (item * TEXT_ADVANCE)))
    cards: list[_Card] = []
    y = top
    for start in range(0, len(groups), per_row):
        laid = []
        for name, items in groups[start : start + per_row]:
            name_rows = _wrap(name, head_chars)
            item_rows = [_wrap(entry, item_chars) for entry in items]
            rows = sum(len(entry) for entry in item_rows)
            height = 16 + len(name_rows) * head * ROW_RATIO + 10 + rows * item * ROW_RATIO + 16
            laid.append((name_rows, item_rows, height))
        row_h = max(height for _, _, height in laid)
        for col, (name_rows, item_rows, _) in enumerate(laid):
            x = frame.left + col * (card_w + gap)
            cards.append((x, y, card_w, row_h, name_rows, item_rows, start + col))
        y += row_h + gap
    return cards, head, item, y - gap


def render_groups(title: str, groups: list[Any], frame: Frame = FULL) -> list[dict[str, Any]]:
    """Items sorted under headings: one coloured card per group, its items inside.

    Headings and items wrap inside their card; nothing is cut short. Each card is its
    box, then its heading, then its items, so the board writes one card at a time.
    """
    cleaned = _check_groups(groups)
    commands, top = _title(title, frame)
    _tag(commands, 0)
    cards, head, item, bottom = _group_cards(cleaned, frame, top + 12)
    if bottom > frame.bottom:
        raise BoardSpecError("too many groups for this panel")
    for x, y, w, h, name_rows, item_rows, i in cards:
        colour = SERIES_COLOURS[i % len(SERIES_COLOURS)]
        card = [_rect(x, y, w, h, color=colour, fill=_CARD_FILLS[i % len(_CARD_FILLS)])]
        baseline = y + 16 + head
        for row in name_rows:
            card.append(_text(x + 14, baseline, row, size=head, color=colour))
            baseline += head * ROW_RATIO
        baseline = y + 16 + len(name_rows) * head * ROW_RATIO + 10 + item
        for rows in item_rows:
            for j, row in enumerate(rows):
                prefix = "\u2022 " if j == 0 else "  "
                card.append(_text(x + 14, baseline, prefix + row, size=item))
                baseline += item * ROW_RATIO
        commands.extend(_tag(card, i + 1))
    return commands


def groups_height(title: str, groups: list[Any], width: float) -> float:
    """How tall a ``width``-wide frame must be to hold these groups uncut."""
    cleaned = _check_groups(groups)
    frame = Frame(0, 0, width, BOARD_H)
    _, top = _title(title, frame)
    _, _, _, bottom = _group_cards(cleaned, frame, top + 12)
    return bottom + frame.margin * 0.7 + SMALL_SIZE


def render_handwriting(text: str, *, line: int = 0, color: str = INK) -> list[dict[str, Any]]:
    """Render short semantic text as deterministic pen strokes.

    One command is emitted per visible glyph.  This keeps interruption and batch
    limits meaningful while avoiding model-generated coordinates.  The block-pen
    alphabet is intentionally simple: this is scratch work, not body copy.
    """
    cleaned = " ".join(str(text).upper().split())
    if not cleaned:
        raise BoardSpecError("handwriting text is required")
    cell = 7.0
    advance = cell * 6
    left = float(MARGIN)
    top = float(MARGIN + 70 + max(0, line) * 95)
    available = max(1, int((BOARD_W - 2 * MARGIN) / advance))
    cleaned = cleaned[:available]
    commands: list[dict[str, Any]] = []
    for index, character in enumerate(cleaned):
        if character == " ":
            continue
        rows = _PEN_FONT.get(character, _PEN_FONT["?"])
        points: list[dict[str, float]] = []
        # A serpentine scan gives every glyph one continuous pen command.  Repeated
        # points lift no virtual pen, but the sparse 5x7 grid keeps joins short and
        # gives the writing a visibly hand-drawn rather than typeset character.
        for row_index, row in enumerate(rows):
            columns = range(5) if row_index % 2 == 0 else range(4, -1, -1)
            for column in columns:
                if row[column] == "1":
                    points.append(
                        {
                            "x": round(left + index * advance + column * cell, 1),
                            "y": round(top + row_index * cell, 1),
                        }
                    )
        if points:
            commands.append({"op": OP_FREEHAND, "points": points, "color": color, "size": 3})
    return commands


def render_semantic_annotation(region: str, note: str = "") -> list[dict[str, Any]]:
    """Highlight a named board region and optionally add a handwritten note."""
    bounds = ANNOTATION_REGIONS.get(region)
    if bounds is None:
        raise BoardSpecError(f"region must be one of {', '.join(ANNOTATION_REGIONS)}")
    x, y, width, height = bounds
    commands: list[dict[str, Any]] = [
        {
            "op": OP_HIGHLIGHT,
            "points": [
                {"x": x, "y": y + height / 2},
                {"x": x + width, "y": y + height / 2},
            ],
            "color": "#fde047",
            "size": max(18, int(height / 2)),
        },
        _line(
            [(x, y), (x + width, y), (x + width, y + height), (x, y + height), (x, y)],
            color="#d97706",
            size=3,
        ),
    ]
    if note.strip():
        commands.extend(render_handwriting(note, line=5, color="#92400e"))
    return commands


def render_board(kind: str, frame: Frame = FULL, **spec: Any) -> list[dict[str, Any]]:
    """Dispatch on ``kind`` (a member of ``LIMITS.enums.boardKind``), as one block."""
    commands = render_board_tagged(kind, frame, **spec)
    for command in commands:
        command.pop(PART, None)
    return commands


def render_board_tagged(kind: str, frame: Frame = FULL, **spec: Any) -> list[dict[str, Any]]:
    """``render_board`` with each command tagged by ``PART``: ``split_parts`` turns it into
    the pieces the continuous board writes one at a time."""
    title = str(spec.get("title") or "")
    if kind == "bar_chart":
        return render_bar_chart(
            title,
            list(spec.get("labels") or []),
            list(spec.get("series_names") or []),
            list(spec.get("values") or []),
            str(spec.get("unit") or ""),
            frame,
        )
    if kind == "line_chart":
        return render_line_chart(
            title,
            list(spec.get("labels") or []),
            list(spec.get("series_names") or []),
            list(spec.get("values") or []),
            str(spec.get("unit") or ""),
            frame,
        )
    if kind == "table":
        return render_table(
            title,
            list(spec.get("headers") or []),
            [list(r) for r in spec.get("rows") or []],
            frame,
        )
    if kind == "key_points":
        return render_key_points(title, list(spec.get("lines") or []), frame)
    if kind == "flow":
        return render_flow(title, list(spec.get("steps") or []), frame)
    if kind == "groups":
        return render_groups(title, list(spec.get("groups") or []), frame)
    if kind == "diagram":
        # A figure on its own grid (``tutor_agent.diagram``), which builds on this module.
        from tutor_agent.diagram import render_diagram

        return render_diagram(title, spec, frame)
    if kind == "image":
        asset_id = str(spec.get("asset_id") or "").strip()
        if not asset_id:
            raise BoardSpecError("asset_id is required for an image")
        commands, content_top = _title(title, frame)
        image_top = content_top + 10
        image_height = frame.bottom - image_top
        if image_height < 80:
            raise BoardSpecError("the panel is too small for an image")
        commands.append(
            {
                "op": _op("image"),
                "assetId": asset_id,
                "x": round(frame.left, 1),
                "y": round(image_top, 1),
                "w": round(frame.inner_w, 1),
                "h": round(image_height, 1),
                "alt": _clip(str(spec.get("alt") or title or "Lesson diagram"), 150),
            }
        )
        return commands
    raise BoardSpecError(f"kind must be one of {', '.join(BOARD_KINDS)}")


def panel_frames(kinds: list[str]) -> list[Frame]:
    """Where each of up to four panels goes.

    A chart or table is wide, so it takes the top and the rest go underneath;
    text-only panels share the board side by side. Fixed layouts, not a solver:
    predictable is what a student's eye needs from a board that keeps changing.
    """
    n = len(kinds)
    if n == 0:
        return []
    if n > MAX_PANELS:
        raise BoardSpecError(f"at most {MAX_PANELS} panels fit on the board")
    if n == 1:
        return [FULL]
    wide_first = kinds[0] in CHART_KINDS
    if n == 2:
        if wide_first:
            split = BOARD_H * 0.6
            return [Frame(0, 0, BOARD_W, split), Frame(0, split, BOARD_W, BOARD_H - split)]
        half = BOARD_W / 2
        return [Frame(0, 0, half, BOARD_H), Frame(half, 0, half, BOARD_H)]
    if n == 3:
        split = BOARD_H * 0.58 if wide_first else BOARD_H * 0.5
        half = BOARD_W / 2
        return [
            Frame(0, 0, BOARD_W, split),
            Frame(0, split, half, BOARD_H - split),
            Frame(half, split, half, BOARD_H - split),
        ]
    half_w, half_h = BOARD_W / 2, BOARD_H / 2
    return [
        Frame(0, 0, half_w, half_h),
        Frame(half_w, 0, half_w, half_h),
        Frame(0, half_h, half_w, half_h),
        Frame(half_w, half_h, half_w, half_h),
    ]


def compose_board(panels: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Render several (kind, spec) panels onto one board, with dividers between them."""
    frames = panel_frames([kind for kind, _ in panels])
    commands: list[dict[str, Any]] = []
    for (kind, spec), frame in zip(panels, frames, strict=True):
        commands += render_board(kind, frame, **spec)
    for frame in frames[1:]:
        if frame.x > 0 and frame.h >= BOARD_H * 0.9:
            commands.append(_line([(frame.x, 40), (frame.x, BOARD_H - 40)], color=DIVIDER, size=2))
        elif frame.y > 0 and frame.x == 0:
            commands.append(_line([(40, frame.y), (BOARD_W - 40, frame.y)], color=DIVIDER, size=2))
    if len(commands) > int(CANVAS["maxTotalShapes"]):
        raise BoardSpecError("too much for one board")
    return commands


__all__ = [
    "groups_height",
    "key_points_height",
    "render_groups",
    "BOARD_H",
    "BOARD_KINDS",
    "BOARD_W",
    "FULL",
    "WRITING",
    "WRITING_AREA_FRACTION",
    "MAX_LINES",
    "MAX_PANELS",
    "BoardSpecError",
    "Frame",
    "compose_board",
    "panel_frames",
    "render_bar_chart",
    "render_board",
    "render_flow",
    "render_key_points",
    "render_line_chart",
    "render_handwriting",
    "render_semantic_annotation",
    "render_table",
]
