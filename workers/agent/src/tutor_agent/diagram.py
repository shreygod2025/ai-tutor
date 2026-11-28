"""A diagram: a small labelled figure on its own frame, drawn by the board's pen.

A free-body diagram, a cycle, a Venn diagram, a labelled triangle, the parts of a structure,
a process sketch or a graph sketch is what a list, a flow or a table cannot show. The
compiler writes one as a spec on a fixed grid (``LIMITS.canvas.diagram``: x from 0 at the
left to ``gridWidth`` at the right, y from 0 at the top to ``gridHeight`` at the bottom, like
a page), and this module

* checks it against what one figure can physically hold (``diagram_problems``): every id a
  connector names exists, every position is on the grid, labels and element counts are within
  their caps. What the figure shows is the compiler's; code holds the physical limits only;
* deals it into the pieces the tutor reveals as it talks (``diagram_pieces``): the shapes in
  the order given, then the plots, then the connectors and force arrows, then the free labels.
  Each element with a label is one piece. An element without one goes up with the piece
  before it, and a connector without one with the later of the shapes it joins;
* lays it out in the closed draw-op vocabulary (``render_diagram``): the grid scaled evenly
  onto the board, a shape an ellipse or a closed polyline, a connector an arrow or a line
  (arrowheads are the arrow op's), every label placed where it crosses no stroke and no other
  label, each piece its stroke first and its words after.

Every coordinate the layout emits is board space, like ``board.py``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from tutor_agent.board import (
    BOARD_H,
    BOARD_W,
    CHAR_W,
    INK,
    LABEL_SIZE,
    MUTED,
    OP_ARROW,
    OP_ELLIPSE,
    OP_POLYLINE,
    ROW_RATIO,
    SERIES_COLOURS,
    SMALL_SIZE,
    TEXT_ADVANCE,
    TITLE_SIZE,
    BoardSpecError,
    Frame,
    _tag,
    _text,
    _title,
)
from tutor_agent.limits import CANVAS, ENUMS

DIAGRAM = CANVAS["diagram"]
GRID_W = float(DIAGRAM["gridWidth"])
GRID_H = float(DIAGRAM["gridHeight"])
MAX_SHAPES = int(DIAGRAM["maxShapes"])
MAX_CONNECTORS = int(DIAGRAM["maxConnectors"])
MAX_LABELS = int(DIAGRAM["maxLabels"])
MAX_PLOTS = int(DIAGRAM["maxPlots"])
MAX_PLOT_POINTS = int(DIAGRAM["maxPlotPoints"])
MAX_TICKS = int(DIAGRAM["maxTicks"])
MAX_LABEL_CHARS = int(DIAGRAM["maxLabelChars"])
DEFAULT_FORCE_LENGTH = float(DIAGRAM["defaultForceLength"])

SHAPES: tuple[str, ...] = tuple(ENUMS["diagramShape"])
RECT, CIRCLE, ELLIPSE, TRIANGLE, DIAMOND, DOT = SHAPES
DIRECTIONS: tuple[str, ...] = tuple(ENUMS["diagramDirection"])
#: A compass word is a multiple of one turn over the number of words: right is 0 degrees,
#: up a quarter turn, counter-clockwise as in mathematics.
DIRECTION_DEGREES = {name: index * 360 / len(DIRECTIONS) for index, name in enumerate(DIRECTIONS)}
LABEL_PLACES: tuple[str, ...] = tuple(ENUMS["diagramLabelAt"])
INSIDE, ABOVE, BELOW, LEFT, RIGHT = LABEL_PLACES
#: How many corners a shape has that ``corners`` and ``sides`` can name, in outline order.
CORNERS = {RECT: 4, DIAMOND: 4, TRIANGLE: 3}

# Presentation only, in board units: how thick a pen line is, how far a label sits from
# its stroke. None of it decides what the figure shows.
STROKE = 3
DOT_RADIUS = 6.0
#: Between a stroke and the label beside it, and between a shape and a connector's end.
GAP = 8.0
#: A text box is kept this far from every stroke and every other label.
PAD = 3.0
#: A connector and its reverse (A to B and B to A) are drawn this far either side of the line.
PAIR_OFFSET = 9.0
#: Room either side of the grid, and above and below it, for a label that hangs off it.
SIDE_ROOM = 72.0
TOP_ROOM = 48.0
#: Between the title and the figure.
FIGURE_PAD = 14.0
#: The web arrowhead: nine pen widths back from the tip, three either side.
HEAD_LENGTH = STROKE * 9.0
HEAD_SPREAD = STROKE * 3.0
#: An axis runs this far past its last value, so a tick never sits under its arrowhead.
AXIS_END_ROOM = 26.0
TICK = 7.0
#: A label longer than this may be written on two lines.
WRAP_CHARS = 18
#: How far a line of text reaches above and below its baseline, in font sizes.
ASCENT = 0.78
DESCENT = 0.24
ELLIPSE_SIDES = 40
SHAPE_INKS = (SERIES_COLOURS[0], SERIES_COLOURS[2], SERIES_COLOURS[1])
FORCE_INK = SERIES_COLOURS[3]

Point = tuple[float, float]


# -- reading a spec -----------------------------------------------------------------------


@dataclass(frozen=True)
class _Shape:
    id: str
    kind: str
    cx: float
    cy: float
    w: float
    h: float
    #: The outline in grid units: a polygon's corners in order, an ellipse sampled.
    outline: tuple[Point, ...]
    label: str
    label_at: str
    corners: tuple[str, ...]
    sides: tuple[str, ...]


@dataclass(frozen=True)
class _Connector:
    start: str | Point
    end: str | Point | None
    #: Degrees counter-clockwise from right, for a force arrow out of ``start``.
    degrees: float | None
    length: float
    label: str
    arrow: bool

    def shape_ends(self) -> list[str]:
        return [end for end in (self.start, self.end) if isinstance(end, str)]


@dataclass(frozen=True)
class _Label:
    x: float
    y: float
    text: str


@dataclass(frozen=True)
class _Plot:
    label: str
    points: tuple[Point, ...]
    join: bool


@dataclass(frozen=True)
class _Axes:
    ox: float
    oy: float
    width: float
    height: float
    x_label: str
    y_label: str
    x_range: Point
    y_range: Point
    x_ticks: tuple[float, ...]
    y_ticks: tuple[float, ...]


@dataclass
class _Figure:
    shapes: list[_Shape] = field(default_factory=list)
    connectors: list[_Connector] = field(default_factory=list)
    labels: list[_Label] = field(default_factory=list)
    axes: _Axes | None = None
    plots: list[_Plot] = field(default_factory=list)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _pair(value: Any) -> Point | None:
    if not isinstance(value, list | tuple) or len(value) != 2:
        return None
    x, y = _number(value[0]), _number(value[1])
    return None if x is None or y is None else (x, y)


def _words(value: Any) -> str | None:
    """A label as one line of words; None when it is not text (or a number) at all."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return f"{value:g}"
    if not isinstance(value, str):
        return None
    return " ".join(value.replace("[[", "").replace("]]", "").split())


def _on_grid(x: float, y: float) -> bool:
    eps = 1e-6
    return -eps <= x <= GRID_W + eps and -eps <= y <= GRID_H + eps


GRID_TEXT = f"x 0-{GRID_W:g}, y 0-{GRID_H:g}"


class _Reader:
    """Reads a spec into a ``_Figure``, keeping every valid element and saying what is not."""

    def __init__(self) -> None:
        self.problems: list[str] = []

    def label(self, value: Any, where: str) -> str:
        text = _words(value)
        if text is None:
            self.problems.append(f"{where}: a label is text")
            return ""
        if len(text) > MAX_LABEL_CHARS:
            self.problems.append(
                f"{where}: the label {text!r} is longer than {MAX_LABEL_CHARS} characters"
            )
            return ""
        return text

    def shape(self, raw: Any, index: int, seen: set[str]) -> _Shape | None:
        where = f"diagram shape {index + 1}"
        if not isinstance(raw, dict):
            self.problems.append(f"{where}: each shape is an object")
            return None
        ident = _words(raw.get("id"))
        if not ident:
            self.problems.append(f"{where}: needs an id")
            return None
        where = f"diagram shape {ident!r}"
        if ident in seen:
            self.problems.append(f"{where}: the id is used twice")
            return None
        kind = str(raw.get("shape") or raw.get("type") or "").strip().lower()
        if kind not in SHAPES:
            self.problems.append(f"{where}: shape must be one of {', '.join(SHAPES)}")
            return None
        label = self.label(raw.get("label"), where)
        place = str(raw.get("labelAt") or "").strip().lower()
        if place and place not in LABEL_PLACES:
            self.problems.append(f"{where}: labelAt must be one of {', '.join(LABEL_PLACES)}")
            place = ""
        geometry = self._outline(raw, kind, where)
        if geometry is None:
            return None
        cx, cy, w, h, outline = geometry
        if not all(_on_grid(x, y) for x, y in outline):
            self.problems.append(f"{where}: lies outside the grid ({GRID_TEXT})")
            return None
        names: dict[str, tuple[str, ...]] = {}
        for key in ("corners", "sides"):
            given = raw.get(key) or []
            if not isinstance(given, list):
                self.problems.append(f"{where}: {key} is a list of labels")
                return None
            room = CORNERS.get(kind, 0)
            if len(given) > room:
                self.problems.append(f"{where}: a {kind} has {room} {key}, not {len(given)}")
                return None
            names[key] = tuple(self.label(item, f"{where} {key}") for item in given)
        seen.add(ident)
        return _Shape(
            id=ident, kind=kind, cx=cx, cy=cy, w=w, h=h, outline=outline, label=label,
            label_at=place, corners=names["corners"], sides=names["sides"],
        )

    def _outline(
        self, raw: dict[str, Any], kind: str, where: str
    ) -> tuple[float, float, float, float, tuple[Point, ...]] | None:
        if kind == TRIANGLE and raw.get("points") is not None:
            points = raw.get("points")
            corners = [_pair(p) for p in points] if isinstance(points, list) else []
            if len(corners) != 3 or any(p is None for p in corners):
                self.problems.append(f"{where}: points are three [x, y] corners")
                return None
            pts = [p for p in corners if p is not None]
            area = abs(
                (pts[1][0] - pts[0][0]) * (pts[2][1] - pts[0][1])
                - (pts[2][0] - pts[0][0]) * (pts[1][1] - pts[0][1])
            )
            if area < 1:
                self.problems.append(f"{where}: the three corners lie on one line")
                return None
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            cx, cy = sum(xs) / 3, sum(ys) / 3
            return cx, cy, max(xs) - min(xs), max(ys) - min(ys), tuple(pts)
        x, y = _number(raw.get("x")), _number(raw.get("y"))
        if x is None or y is None:
            self.problems.append(f"{where}: needs x and y, its centre on the grid")
            return None
        if kind == DOT:
            return x, y, 0.0, 0.0, ((x, y),)
        w = _number(raw.get("w"))
        if w is None and kind == CIRCLE and _number(raw.get("r")) is not None:
            w = 2 * float(raw["r"])
        h = w if kind == CIRCLE else _number(raw.get("h"))
        if w is None or h is None or w <= 0 or h <= 0:
            self.problems.append(f"{where}: needs a positive w and h" if kind != CIRCLE
                                 else f"{where}: needs a positive w, its diameter")
            return None
        left, top, right, bottom = x - w / 2, y - h / 2, x + w / 2, y + h / 2
        if kind == RECT:
            outline: tuple[Point, ...] = ((left, top), (right, top), (right, bottom),
                                          (left, bottom))
        elif kind == DIAMOND:
            outline = ((x, top), (right, y), (x, bottom), (left, y))
        elif kind == TRIANGLE:
            outline = ((x, top), (right, bottom), (left, bottom))
        else:
            outline = tuple(
                (x + w / 2 * math.cos(a), y + h / 2 * math.sin(a))
                for a in (2 * math.pi * i / ELLIPSE_SIDES for i in range(ELLIPSE_SIDES))
            )
        if kind == TRIANGLE:
            # The centre a label is written at is the triangle's, not its box's.
            return x, (top + 2 * bottom) / 3, w, h, outline
        return x, y, w, h, outline

    def end(self, value: Any, ids: set[str], where: str) -> str | Point | None:
        if isinstance(value, str) and value.strip():
            if value.strip() not in ids:
                self.problems.append(
                    f"{where} names shape {value.strip()!r}, which the diagram does not have"
                )
                return None
            return value.strip()
        point = _pair(value)
        if point is None:
            self.problems.append(f"{where}: an end is a shape id or an [x, y] point")
            return None
        if not _on_grid(*point):
            self.problems.append(f"{where}: the point {list(point)} is off the grid ({GRID_TEXT})")
            return None
        return point

    def connector(self, raw: Any, index: int, ids: set[str]) -> _Connector | None:
        where = f"diagram connector {index + 1}"
        if not isinstance(raw, dict):
            self.problems.append(f"{where}: each connector is an object")
            return None
        start = self.end(raw.get("from"), ids, f"{where} from")
        label = self.label(raw.get("label"), where)
        if start is None:
            return None
        direction = raw.get("direction")
        if direction is not None and raw.get("to") is None:
            degrees = _number(direction)
            if degrees is None:
                degrees = DIRECTION_DEGREES.get(str(direction).strip().lower())
            if degrees is None:
                self.problems.append(
                    f"{where}: direction is one of {', '.join(DIRECTIONS)} or degrees"
                )
                return None
            length = raw.get("length")
            size = DEFAULT_FORCE_LENGTH if length is None else _number(length)
            if size is None or size <= 0:
                self.problems.append(f"{where}: length is a positive number of grid units")
                return None
            return _Connector(start, None, degrees, size, label, True)
        end = self.end(raw.get("to"), ids, f"{where} to")
        if end is None:
            return None
        if end == start:
            self.problems.append(f"{where}: joins {start!r} to itself")
            return None
        arrow = raw.get("arrow", True)
        return _Connector(start, end, None, 0.0, label, arrow is not False)

    def free_label(self, raw: Any, index: int) -> _Label | None:
        where = f"diagram label {index + 1}"
        if not isinstance(raw, dict):
            self.problems.append(f"{where}: each label is an object with x, y and text")
            return None
        text = self.label(raw.get("text", raw.get("label")), where)
        x, y = _number(raw.get("x")), _number(raw.get("y"))
        if not text:
            self.problems.append(f"{where}: needs text")
            return None
        if x is None or y is None or not _on_grid(x, y):
            self.problems.append(f"{where}: needs x and y on the grid ({GRID_TEXT})")
            return None
        return _Label(x, y, text)

    def axes(self, raw: Any) -> tuple[_Axes | None, list[_Plot]]:
        where = "diagram axes"
        if not isinstance(raw, dict):
            self.problems.append(f"{where}: axes is an object")
            return None, []
        origin = _pair(raw.get("origin"))
        width, height = _number(raw.get("width")), _number(raw.get("height"))
        if origin is None or width is None or height is None or width <= 0 or height <= 0:
            self.problems.append(f"{where}: need an origin [x, y] and a positive width and height")
            return None, []
        ox, oy = origin
        if not (_on_grid(ox, oy) and _on_grid(ox + width, oy - height)):
            self.problems.append(
                f"{where}: run off the grid ({GRID_TEXT}); the y axis goes up from the origin"
            )
            return None, []
        ranges = []
        for key in ("xRange", "yRange"):
            span = _pair(raw.get(key)) if raw.get(key) is not None else (0.0, 10.0)
            if span is None or span[0] >= span[1]:
                self.problems.append(f"{where}: {key} is [lowest, highest]")
                return None, []
            ranges.append(span)
        ticks = []
        for key, (low, high) in zip(("xTicks", "yTicks"), ranges, strict=True):
            given = raw.get(key) or []
            values = [_number(v) for v in given] if isinstance(given, list) else [None]
            if any(v is None or not low <= v <= high for v in values):
                self.problems.append(f"{where}: {key} are numbers inside the axis range")
                return None, []
            if len(values) > MAX_TICKS:
                self.problems.append(f"{where}: at most {MAX_TICKS} {key}")
                return None, []
            ticks.append(tuple(float(v) for v in values if v is not None))
        axes = _Axes(
            ox, oy, width, height,
            self.label(raw.get("xLabel"), f"{where} xLabel"),
            self.label(raw.get("yLabel"), f"{where} yLabel"),
            ranges[0], ranges[1], ticks[0], ticks[1],
        )
        plots: list[_Plot] = []
        given = raw.get("plots") or []
        if not isinstance(given, list):
            self.problems.append(f"{where}: plots is a list")
            return axes, []
        if len(given) > MAX_PLOTS:
            self.problems.append(f"a diagram's axes hold at most {MAX_PLOTS} plots")
            return axes, []
        for index, plot in enumerate(given):
            at = f"{where} plot {index + 1}"
            points = plot.get("points") if isinstance(plot, dict) else None
            pairs = [_pair(p) for p in points] if isinstance(points, list) else []
            if not pairs or any(p is None for p in pairs) or len(pairs) > MAX_PLOT_POINTS:
                self.problems.append(
                    f"{at}: points are 1 to {MAX_PLOT_POINTS} [x, y] pairs in the axes' units"
                )
                continue
            inside = [
                p for p in pairs
                if p is not None and ranges[0][0] <= p[0] <= ranges[0][1]
                and ranges[1][0] <= p[1] <= ranges[1][1]
            ]
            if len(inside) != len(pairs):
                self.problems.append(f"{at}: a point lies outside xRange and yRange")
                continue
            join = plot.get("join", True) is not False
            plots.append(_Plot(self.label(plot.get("label"), at), tuple(inside), join))
        return axes, plots


def _read(spec: dict[str, Any]) -> tuple[_Figure, list[str]]:
    reader = _Reader()
    figure = _Figure()
    lists = {}
    for key in ("shapes", "connectors", "labels"):
        value = spec.get(key) or []
        if not isinstance(value, list):
            reader.problems.append(f"diagram {key} is a list")
            value = []
        lists[key] = value
    caps = (("shapes", MAX_SHAPES), ("connectors", MAX_CONNECTORS), ("labels", MAX_LABELS))
    for key, cap in caps:
        if len(lists[key]) > cap:
            reader.problems.append(f"a diagram holds at most {cap} {key}")
    seen: set[str] = set()
    for index, raw in enumerate(lists["shapes"][:MAX_SHAPES]):
        shape = reader.shape(raw, index, seen)
        if shape is not None:
            figure.shapes.append(shape)
    ids = {shape.id for shape in figure.shapes}
    for index, raw in enumerate(lists["connectors"][:MAX_CONNECTORS]):
        link = reader.connector(raw, index, ids)
        if link is not None:
            figure.connectors.append(link)
    for index, raw in enumerate(lists["labels"][:MAX_LABELS]):
        label = reader.free_label(raw, index)
        if label is not None:
            figure.labels.append(label)
    if spec.get("axes") is not None:
        figure.axes, figure.plots = reader.axes(spec.get("axes"))
    if not (figure.shapes or figure.connectors or figure.labels or figure.axes):
        reader.problems.append("a diagram needs at least one shape, connector, label or axes")
    if not reader.problems:
        reader.problems.extend(_geometry_problems(figure))
    return figure, reader.problems


# -- pieces -------------------------------------------------------------------------------

Key = tuple[str, int]


def _plan(figure: _Figure) -> tuple[list[str], dict[Key, int]]:
    """The phrase of each piece (piece n is ``phrases[n - 1]``) and the part each element
    goes up in: 0 is the title and the axes."""
    phrases: list[str] = []
    part_of: dict[Key, int] = {}
    shape_part: dict[str, int] = {}

    def take(phrase: str) -> int:
        phrases.append(phrase)
        return len(phrases)

    for index, shape in enumerate(figure.shapes):
        phrase = shape.label or " ".join(name for name in shape.corners if name)
        part = take(phrase) if phrase else len(phrases)
        part_of[("shape", index)] = shape_part[shape.id] = part
    for index, plot in enumerate(figure.plots):
        part_of[("plot", index)] = take(plot.label) if plot.label else len(phrases)
    for index, link in enumerate(figure.connectors):
        if link.label:
            part = take(link.label)
        else:
            joined = [shape_part[end] for end in link.shape_ends()]
            part = max(joined) if joined else len(phrases)
        part_of[("connector", index)] = part
    for index, label in enumerate(figure.labels):
        part_of[("label", index)] = take(label.text)
    return phrases, part_of


def diagram_pieces(spec: dict[str, Any]) -> list[str]:
    """The words each piece of a diagram puts on the board, in drawing order; [] for a spec
    the board cannot draw."""
    figure, problems = _read(spec)
    return [] if problems else _plan(figure)[0]


def diagram_problems(spec: dict[str, Any]) -> list[str]:
    """What stops the board drawing this diagram; [] when it can."""
    return _read(spec)[1]


def diagram_texts(spec: dict[str, Any]) -> list[str]:
    """Every word and number the diagram writes: labels, corner and side names, axis names
    and tick values."""
    figure, _ = _read(spec)
    texts = [shape.label for shape in figure.shapes]
    for shape in figure.shapes:
        texts += [*shape.corners, *shape.sides]
    texts += [link.label for link in figure.connectors]
    texts += [label.text for label in figure.labels]
    texts += [plot.label for plot in figure.plots]
    if figure.axes is not None:
        texts += [figure.axes.x_label, figure.axes.y_label]
        texts += [f"{tick:g}" for tick in (*figure.axes.x_ticks, *figure.axes.y_ticks)]
    return [text for text in texts if text]


def diagram_summary(spec: dict[str, Any]) -> str:
    """The pieces, as one line the tutor model can read."""
    return " | ".join(diagram_pieces(spec)) or "a figure"


# -- geometry -----------------------------------------------------------------------------


def _unit(dx: float, dy: float) -> Point:
    length = math.hypot(dx, dy)
    return (0.0, 0.0) if length == 0 else (dx / length, dy / length)


def _heading(degrees: float) -> Point:
    """Degrees counter-clockwise from right as a direction on the board, where y grows down."""
    radians = math.radians(degrees)
    return (math.cos(radians), -math.sin(radians))


def _exit(outline: list[Point], centre: Point, d: Point) -> float:
    """How far along ``d`` a ray from ``centre`` leaves the polygon ``outline``."""
    best = 0.0
    cx, cy = centre
    for (x1, y1), (x2, y2) in zip(outline, [*outline[1:], outline[0]], strict=True):
        ex, ey = x2 - x1, y2 - y1
        denominator = d[0] * ey - d[1] * ex
        if abs(denominator) < 1e-12:
            continue
        t = ((x1 - cx) * ey - (y1 - cy) * ex) / denominator
        u = ((x1 - cx) * d[1] - (y1 - cy) * d[0]) / denominator
        if t > 0 and -1e-9 <= u <= 1 + 1e-9:
            best = max(best, t)
    return best


@dataclass
class _Placed:
    """A shape laid out in board units (still relative to the grid's corner)."""

    shape: _Shape
    centre: Point
    outline: list[Point]
    rx: float
    ry: float

    def boundary(self, d: Point) -> Point:
        """Where a ray from the centre in direction ``d`` crosses the outline."""
        cx, cy = self.centre
        if self.shape.kind in (CIRCLE, ELLIPSE, DOT):
            denominator = math.hypot(d[0] / self.rx, d[1] / self.ry)
            t = 0.0 if denominator == 0 else 1 / denominator
        else:
            t = _exit(self.outline, self.centre, d)
        return (cx + d[0] * t, cy + d[1] * t)


def _ellipse_outline(cx: float, cy: float, rx: float, ry: float) -> list[Point]:
    return [
        (cx + rx * math.cos(a), cy + ry * math.sin(a))
        for a in (2 * math.pi * i / ELLIPSE_SIDES for i in range(ELLIPSE_SIDES))
    ]


def _place_shape(shape: _Shape, scale: float) -> _Placed:
    centre = (shape.cx * scale, shape.cy * scale)
    if shape.kind == DOT:
        outline = _ellipse_outline(*centre, DOT_RADIUS, DOT_RADIUS)
        return _Placed(shape, centre, outline, DOT_RADIUS, DOT_RADIUS)
    rx, ry = shape.w * scale / 2, shape.h * scale / 2
    outline = [(x * scale, y * scale) for x, y in shape.outline]
    return _Placed(shape, centre, outline, rx, ry)


@dataclass
class _Line:
    """A connector or a force arrow laid out: its two ends and whether it is an arrow."""

    start: Point
    end: Point
    arrow: bool
    force: bool


def _lay_connectors(
    figure: _Figure, placed: dict[str, _Placed], scale: float
) -> list[_Line | None]:
    pairs = {
        (link.start, link.end) for link in figure.connectors
        if isinstance(link.start, str) and isinstance(link.end, str)
    }
    lines: list[_Line | None] = []
    for link in figure.connectors:
        a = placed[link.start].centre if isinstance(link.start, str) else (
            link.start[0] * scale, link.start[1] * scale)
        if link.degrees is not None:
            d = _heading(link.degrees)
            start = a
            if isinstance(link.start, str):
                edge = placed[link.start].boundary(d)
                start = (edge[0] + d[0] * GAP / 2, edge[1] + d[1] * GAP / 2)
            tip = (start[0] + d[0] * link.length * scale, start[1] + d[1] * link.length * scale)
            lines.append(_Line(start, tip, True, True))
            continue
        assert link.end is not None
        b = placed[link.end].centre if isinstance(link.end, str) else (
            link.end[0] * scale, link.end[1] * scale)
        d = _unit(b[0] - a[0], b[1] - a[1])
        start, end = a, b
        if isinstance(link.start, str):
            edge = placed[link.start].boundary(d)
            start = (edge[0] + d[0] * GAP, edge[1] + d[1] * GAP)
        if isinstance(link.end, str):
            edge = placed[link.end].boundary((-d[0], -d[1]))
            end = (edge[0] - d[0] * GAP, edge[1] - d[1] * GAP)
        if (end[0] - start[0]) * d[0] + (end[1] - start[1]) * d[1] <= GAP:
            lines.append(None)
            continue
        if (link.end, link.start) in pairs:
            # A and its reverse each keep to their own left, so both are seen.
            nx, ny = d[1] * PAIR_OFFSET, -d[0] * PAIR_OFFSET
            start, end = (start[0] + nx, start[1] + ny), (end[0] + nx, end[1] + ny)
        lines.append(_Line(start, end, link.arrow, False))
    return lines


def _geometry_problems(figure: _Figure) -> list[str]:
    """What the grid positions make impossible to draw: a connector between shapes that
    touch, a force arrow that runs off the grid. Measured at the scale the board draws at."""
    problems = []
    scale = _scale(Frame(0, 0, BOARD_W, BOARD_H))
    placed = {shape.id: _place_shape(shape, scale) for shape in figure.shapes}
    for index, (link, line) in enumerate(
        zip(figure.connectors, _lay_connectors(figure, placed, scale), strict=True)
    ):
        where = f"diagram connector {index + 1}"
        if line is None:
            problems.append(f"{where}: its two ends touch; move the shapes apart")
        elif link.degrees is not None and not _on_grid(line.end[0] / scale, line.end[1] / scale):
            problems.append(f"{where}: the arrow runs off the grid ({GRID_TEXT}); shorten it")
    return problems


# -- text boxes ---------------------------------------------------------------------------


@dataclass
class _Box:
    x0: float
    y0: float
    x1: float
    y1: float

    def grow(self, by: float) -> _Box:
        return _Box(self.x0 - by, self.y0 - by, self.x1 + by, self.y1 + by)

    def overlaps(self, other: _Box) -> bool:
        across = self.x0 < other.x1 and other.x0 < self.x1
        return across and self.y0 < other.y1 and other.y0 < self.y1

    def corners(self) -> list[Point]:
        return [(self.x0, self.y0), (self.x1, self.y0), (self.x1, self.y1), (self.x0, self.y1)]


def _crosses(box: _Box, a: Point, b: Point) -> bool:
    """Whether the segment a-b enters ``box`` (Liang-Barsky)."""
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - box.x0), (dx, box.x1 - a[0]), (-dy, a[1] - box.y0),
                 (dy, box.y1 - a[1])):
        if p == 0:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True


def _inside(point: Point, polygon: list[Point]) -> bool:
    x, y = point
    hit = False
    for (x1, y1), (x2, y2) in zip(polygon, [*polygon[1:], polygon[0]], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


@dataclass
class _Text:
    """Lines of text set at one size, centred on a point.

    A line is centred by ``CHAR_W``, about as wide as the board's handwriting runs; its box
    reaches ``TEXT_ADVANCE`` per character from where it starts, the board's own estimate,
    which no handwriting outruns. So the words look centred and the box still holds them.
    """

    lines: list[str]
    size: int
    cx: float
    cy: float

    @property
    def height(self) -> float:
        return self.size * (ASCENT + DESCENT) + (len(self.lines) - 1) * self.size * ROW_RATIO

    def _start(self, line: str) -> float:
        return self.cx - len(line) * self.size * CHAR_W / 2

    @property
    def box(self) -> _Box:
        widest = max(self.lines, key=len)
        left = self._start(widest)
        top = self.cy - self.height / 2
        return _Box(left, top, left + len(widest) * self.size * TEXT_ADVANCE, top + self.height)

    def commands(self, color: str) -> list[dict[str, Any]]:
        top = self.cy - self.height / 2 + self.size * ASCENT
        return [
            _text(self._start(line), top + i * self.size * ROW_RATIO, line, size=self.size,
                  color=color)
            for i, line in enumerate(self.lines)
        ]


def _split(text: str) -> list[str] | None:
    """``text`` on two lines broken between words, as even as it goes; None for one word."""
    words = text.split()
    if len(words) < 2:
        return None
    best = min(
        range(1, len(words)),
        key=lambda at: abs(len(" ".join(words[:at])) - len(" ".join(words[at:]))),
    )
    return [" ".join(words[:best]), " ".join(words[best:])]


def _layouts(text: str) -> list[list[str]]:
    """One line, and two when the words are long enough to wrap."""
    two = _split(text) if len(text) > WRAP_CHARS else None
    return [[text], two] if two else [[text]]


def _beside(lines: list[str], size: int, anchor: Point, d: Point, gap: float = GAP) -> _Text:
    """Text set just off ``anchor`` in direction ``d``: its nearest edge ``gap`` away."""
    probe = _Text(lines, size, 0.0, 0.0)
    # How far the box reaches back toward the anchor from its own centre.
    reach = max(-(x * d[0] + y * d[1]) for x, y in probe.box.corners())
    distance = gap + reach
    return _Text(lines, size, anchor[0] + d[0] * distance, anchor[1] + d[1] * distance)


class _Labeller:
    """Places each label at the first candidate that crosses no stroke and no other label,
    inside the room the figure allows; when none is clear, at the one that crosses least."""

    def __init__(self, segments: list[tuple[Point, Point]], area: _Box) -> None:
        self.segments = segments
        self.area = area
        self.boxes: list[_Box] = []

    def cost(self, text: _Text, within: list[Point] | None) -> int:
        box = text.box.grow(PAD)
        cost = 0
        if not (self.area.x0 <= box.x0 and box.x1 <= self.area.x1
                and self.area.y0 <= box.y0 and box.y1 <= self.area.y1):
            cost += 4
        cost += sum(1 for a, b in self.segments if _crosses(box, a, b))
        cost += sum(3 for other in self.boxes if other.overlaps(box))
        if within is not None and not all(_inside(p, within) for p in box.corners()):
            cost += 6
        return cost

    def place(self, candidates: list[tuple[_Text, list[Point] | None]]) -> _Text:
        best: tuple[int, int, _Text] | None = None
        for order, (text, within) in enumerate(candidates):
            cost = self.cost(text, within)
            if best is None or (cost, order) < best[:2]:
                best = (cost, order, text)
            if cost == 0:
                break
        assert best is not None
        self.boxes.append(best[2].box)
        return best[2]


_PLACE_DIRECTIONS = {ABOVE: (0.0, -1.0), BELOW: (0.0, 1.0), LEFT: (-1.0, 0.0), RIGHT: (1.0, 0.0)}


def _shape_candidates(item: _Placed, text: str) -> list[tuple[_Text, list[Point] | None]]:
    """Inside the shape (a dot has no inside), then beside it; ``labelAt`` goes first."""
    inside: list[tuple[_Text, list[Point] | None]] = []
    if item.shape.kind != DOT:
        two = _split(text)
        for size in (LABEL_SIZE, SMALL_SIZE):
            for lines in [[text], *([two] if two else [])]:
                inside.append((_Text(lines, size, *item.centre), item.outline))
    xs = [x for x, _ in item.outline]
    ys = [y for _, y in item.outline]
    cx, cy = item.centre
    edges = {
        ABOVE: (cx, min(ys)), BELOW: (cx, max(ys)), LEFT: (min(xs), cy), RIGHT: (max(xs), cy),
    }
    beside = {
        place: [
            (_beside(lines, LABEL_SIZE, edges[place], _PLACE_DIRECTIONS[place]), None)
            for lines in _layouts(text)
        ]
        for place in edges
    }
    order = [RIGHT, ABOVE, BELOW, LEFT] if item.shape.kind == DOT else [BELOW, ABOVE, RIGHT, LEFT]
    wanted = item.shape.label_at
    if wanted in beside:
        order.remove(wanted)
        order.insert(0, wanted)
        return [*beside[wanted], *inside, *(c for place in order[1:] for c in beside[place])]
    return [*inside, *(c for place in order for c in beside[place])]


def _around(anchor: Point, d: Point, text: str, size: int = LABEL_SIZE,
            gap: float = GAP) -> list[tuple[_Text, list[Point] | None]]:
    """Candidates off a point: straight out along ``d`` first, then turning either way."""
    out = []
    for turn in (0, 30, -30, 60, -60, 90, -90, 135, -135, 180):
        r = math.radians(turn)
        rotated = (d[0] * math.cos(r) - d[1] * math.sin(r), d[0] * math.sin(r) + d[1] * math.cos(r))
        for lines in _layouts(text):
            out.append((_beside(lines, size, anchor, rotated, gap), None))
    return out


# -- layout -------------------------------------------------------------------------------


def _scale(frame: Frame) -> float:
    """Grid units to board units: as wide as the frame allows with room for labels either
    side, and never taller than one board height with a title above it."""
    wide = (frame.inner_w - 2 * SIDE_ROOM) / GRID_W
    tall = (BOARD_H - 2 * frame.margin - 2 * TITLE_SIZE - TOP_ROOM) / GRID_H
    return max(1.0, min(wide, tall))


def _closed(points: list[Point], color: str) -> dict[str, Any]:
    ring = [*points, points[0]]
    return {
        "op": OP_POLYLINE,
        "points": [{"x": round(x, 1), "y": round(y, 1)} for x, y in ring],
        "color": color,
        "size": STROKE,
    }


def _outline_command(item: _Placed, color: str) -> dict[str, Any]:
    kind = item.shape.kind
    if kind in (CIRCLE, ELLIPSE, DOT):
        cx, cy = item.centre
        command: dict[str, Any] = {
            "op": OP_ELLIPSE,
            "x": round(cx - item.rx, 1),
            "y": round(cy - item.ry, 1),
            "w": round(2 * item.rx, 1),
            "h": round(2 * item.ry, 1),
            "color": color,
            "size": STROKE,
        }
        if kind == DOT:
            command["fill"] = color
        return command
    return _closed(item.outline, color)


def _line_command(line: _Line, color: str) -> dict[str, Any]:
    (x1, y1), (x2, y2) = line.start, line.end
    if line.arrow:
        return {
            "op": OP_ARROW,
            "x1": round(x1, 1), "y1": round(y1, 1), "x2": round(x2, 1), "y2": round(y2, 1),
            "color": color, "size": STROKE,
        }
    return {
        "op": OP_POLYLINE,
        "points": [{"x": round(x1, 1), "y": round(y1, 1)}, {"x": round(x2, 1), "y": round(y2, 1)}],
        "color": color,
        "size": STROKE,
    }


def _strokes_of(line: _Line) -> list[tuple[Point, Point]]:
    """The segments a line's ink covers, its arrowhead included."""
    segments = [(line.start, line.end)]
    if line.arrow:
        d = _unit(line.end[0] - line.start[0], line.end[1] - line.start[1])
        base = (line.end[0] - d[0] * HEAD_LENGTH, line.end[1] - d[1] * HEAD_LENGTH)
        for side in (1, -1):
            wing = (base[0] + side * d[1] * HEAD_SPREAD, base[1] - side * d[0] * HEAD_SPREAD)
            segments.append((line.end, wing))
    return segments


def _ring(points: list[Point]) -> list[tuple[Point, Point]]:
    return list(zip(points, [*points[1:], points[0]], strict=True))


@dataclass
class _Ink:
    """Everything the figure draws, by part, in drawing order, in grid-corner board units."""

    commands: list[tuple[int, dict[str, Any]]] = field(default_factory=list)

    def add(self, part: int, *commands: dict[str, Any]) -> None:
        self.commands.extend((part, command) for command in commands)


def _extent(command: dict[str, Any]) -> _Box:
    if "points" in command:
        xs = [p["x"] for p in command["points"]]
        ys = [p["y"] for p in command["points"]]
        return _Box(min(xs), min(ys), max(xs), max(ys))
    if command["op"] == OP_ARROW:
        reach = HEAD_SPREAD
        return _Box(min(command["x1"], command["x2"]) - reach, min(command["y1"], command["y2"])
                    - reach, max(command["x1"], command["x2"]) + reach,
                    max(command["y1"], command["y2"]) + reach)
    if "w" in command:
        return _Box(command["x"], command["y"], command["x"] + command["w"],
                    command["y"] + command["h"])
    size = float(command.get("fontSize") or LABEL_SIZE)
    width = len(command["text"]) * size * TEXT_ADVANCE
    return _Box(command["x"], command["y"] - size * ASCENT, command["x"] + width,
                command["y"] + size * DESCENT)


def _shift(command: dict[str, Any], dx: float, dy: float) -> dict[str, Any]:
    moved = dict(command)
    if "points" in command:
        moved["points"] = [
            {"x": round(p["x"] + dx, 1), "y": round(p["y"] + dy, 1)} for p in command["points"]
        ]
    for key, by in (("x", dx), ("y", dy), ("x1", dx), ("y1", dy), ("x2", dx), ("y2", dy)):
        if key in command:
            moved[key] = round(command[key] + by, 1)
    return moved


def _draw(figure: _Figure, scale: float) -> _Ink:
    _, part_of = _plan(figure)
    placed = {shape.id: _place_shape(shape, scale) for shape in figure.shapes}
    lines = _lay_connectors(figure, placed, scale)
    segments: list[tuple[Point, Point]] = []
    for item in placed.values():
        segments += _ring(item.outline)
    for line in lines:
        if line is not None:
            segments += _strokes_of(line)
    axis_ink: list[dict[str, Any]] = []
    plot_ink: list[tuple[list[dict[str, Any]], Point | None, str]] = []
    axes_texts: list[tuple[list[tuple[_Text, list[Point] | None]], str]] = []
    fixed_texts: list[tuple[_Text, str]] = []
    if figure.axes is not None:
        axis_ink, plot_ink, axes_texts, fixed_texts = _lay_axes(figure, scale, segments)
    area = _Box(-SIDE_ROOM, -TOP_ROOM, GRID_W * scale + SIDE_ROOM, GRID_H * scale + TOP_ROOM)
    labeller = _Labeller(segments, area)
    labeller.boxes.extend(text.box for text, _ in fixed_texts)
    ink = _Ink()
    # Part 0: the axes, their ticks and their names, with the title.
    ink.add(0, *axis_ink)
    for text, color in fixed_texts:
        ink.add(0, *text.commands(color))
    for candidates, color in axes_texts:
        ink.add(0, *labeller.place(candidates).commands(color))
    # Labels are placed in this order, each one an obstacle for the next; ink is added in
    # teaching order below, each element's stroke before its words.
    shape_words: dict[str, list[tuple[_Text, str]]] = {}
    for shape in figure.shapes:
        item = placed[shape.id]
        words: list[tuple[_Text, str]] = []
        if shape.label:
            words.append((labeller.place(_shape_candidates(item, shape.label)), INK))
        centre = item.centre
        for corner, name in zip(item.outline, shape.corners, strict=False):
            if name:
                d = _unit(corner[0] - centre[0], corner[1] - centre[1])
                words.append((labeller.place(_around(corner, d, name)), INK))
        for (a, b), name in zip(_ring(item.outline), shape.sides, strict=False):
            if name:
                middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                d = _unit(middle[0] - centre[0], middle[1] - centre[1])
                normal = _unit(b[1] - a[1], -(b[0] - a[0]))
                if normal[0] * d[0] + normal[1] * d[1] < 0:
                    normal = (-normal[0], -normal[1])
                words.append((labeller.place(_around(middle, normal, name)), INK))
        shape_words[shape.id] = words
    plot_words: list[tuple[_Text, str] | None] = []
    for (_, last, color), plot in zip(plot_ink, figure.plots, strict=True):
        if plot.label and last is not None:
            plot_words.append((labeller.place(_around(last, (1.0, 0.0), plot.label)), color))
        else:
            plot_words.append(None)
    link_words: list[tuple[_Text, str] | None] = []
    for link, line in zip(figure.connectors, lines, strict=True):
        if not link.label or line is None:
            link_words.append(None)
            continue
        color = FORCE_INK if line.force else INK
        d = _unit(line.end[0] - line.start[0], line.end[1] - line.start[1])
        if line.force:
            candidates = _around(line.end, d, link.label)
        else:
            # Above a line that runs across, to the right of one that runs up or down.
            normal = (d[1], -d[0])
            if abs(normal[1]) > 1e-9:
                up = normal if normal[1] < 0 else (-normal[0], -normal[1])
            else:
                up = normal if normal[0] > 0 else (-normal[0], -normal[1])
            candidates = []
            for share in (0.5, 0.35, 0.65):
                at = (line.start[0] + (line.end[0] - line.start[0]) * share,
                      line.start[1] + (line.end[1] - line.start[1]) * share)
                for normal in (up, (-up[0], -up[1])):
                    for layout in _layouts(link.label):
                        candidates.append((_beside(layout, LABEL_SIZE, at, normal), None))
        link_words.append((labeller.place(candidates), color))
    free_words = []
    for label in figure.labels:
        at = (label.x * scale, label.y * scale)
        candidates = [(_Text(lines, LABEL_SIZE, *at), None) for lines in _layouts(label.text)]
        candidates += _around(at, (0.0, -1.0), label.text, gap=2.0)
        free_words.append(labeller.place(candidates))
    # Teaching order: shapes, plots, connectors and force arrows, free labels.
    for index, shape in enumerate(figure.shapes):
        part = part_of[("shape", index)]
        ink.add(part, _outline_command(placed[shape.id], SHAPE_INKS[index % len(SHAPE_INKS)]))
        for text, color in shape_words[shape.id]:
            ink.add(part, *text.commands(color))
    for index, ((commands, _, _), words) in enumerate(zip(plot_ink, plot_words, strict=True)):
        part = part_of[("plot", index)]
        ink.add(part, *commands)
        if words is not None:
            ink.add(part, *words[0].commands(words[1]))
    for index, (line, words) in enumerate(zip(lines, link_words, strict=True)):
        if line is None:
            continue
        part = part_of[("connector", index)]
        ink.add(part, _line_command(line, FORCE_INK if line.force else INK))
        if words is not None:
            ink.add(part, *words[0].commands(words[1]))
    for index, text in enumerate(free_words):
        ink.add(part_of[("label", index)], *text.commands(INK))
    return ink


def _lay_axes(
    figure: _Figure, scale: float, segments: list[tuple[Point, Point]]
) -> tuple[
    list[dict[str, Any]],
    list[tuple[list[dict[str, Any]], Point | None, str]],
    list[tuple[list[tuple[_Text, list[Point] | None]], str]],
    list[tuple[_Text, str]],
]:
    axes = figure.axes
    assert axes is not None
    ox, oy = axes.ox * scale, axes.oy * scale
    x_end, y_end = ox + axes.width * scale, oy - axes.height * scale
    span_x = max(1.0, axes.width * scale - AXIS_END_ROOM)
    span_y = max(1.0, axes.height * scale - AXIS_END_ROOM)
    (x0, x1), (y0, y1) = axes.x_range, axes.y_range

    def at(x: float, y: float) -> Point:
        return (ox + (x - x0) / (x1 - x0) * span_x, oy - (y - y0) / (y1 - y0) * span_y)

    x_axis = _Line((ox, oy), (x_end, oy), True, False)
    y_axis = _Line((ox, oy), (ox, y_end), True, False)
    ink = [_line_command(x_axis, INK), _line_command(y_axis, INK)]
    segments += _strokes_of(x_axis) + _strokes_of(y_axis)
    fixed: list[tuple[_Text, str]] = []
    corner = x0 in axes.x_ticks
    for tick in axes.x_ticks:
        x, _ = at(tick, y0)
        mark = ((x, oy), (x, oy + TICK))
        ink.append(_line_command(_Line(*mark, False, False), INK) | {"size": 2})
        segments.append(mark)
        fixed.append(
            (_beside([f"{tick:g}"], SMALL_SIZE, (x, oy + TICK), (0.0, 1.0), GAP / 2), MUTED)
        )
    for tick in axes.y_ticks:
        _, y = at(x0, tick)
        mark = ((ox - TICK, y), (ox, y))
        ink.append(_line_command(_Line(*mark, False, False), INK) | {"size": 2})
        segments.append(mark)
        if corner and tick == y0:
            continue  # the corner's value is written once, under the x axis
        fixed.append(
            (_beside([f"{tick:g}"], SMALL_SIZE, (ox - TICK, y), (-1.0, 0.0)), MUTED)
        )
    names = []
    below = oy + TICK + (SMALL_SIZE * (ASCENT + DESCENT) + GAP / 2 if axes.x_ticks else 0.0)
    if axes.x_label:
        # Under the end of the x axis, its right edge at the arrow's tip.
        probe = _Text([axes.x_label], LABEL_SIZE, 0.0, 0.0).box
        candidates = [
            (_Text([axes.x_label], LABEL_SIZE, x_end - probe.x1,
                   below + GAP / 2 + LABEL_SIZE * (ASCENT + DESCENT) / 2), None),
            (_beside([axes.x_label], LABEL_SIZE, (x_end, oy), (1.0, 0.0)), None),
        ]
        names.append((candidates, INK))
    if axes.y_label:
        # Over the top of the y axis, starting just right of it.
        probe = _Text([axes.y_label], LABEL_SIZE, 0.0, 0.0).box
        candidates = [
            (_Text([axes.y_label], LABEL_SIZE, ox + GAP - probe.x0,
                   y_end - GAP - LABEL_SIZE * (ASCENT + DESCENT) / 2), None),
            (_beside([axes.y_label], LABEL_SIZE, (ox, y_end), (0.0, -1.0)), None),
            (_beside([axes.y_label], LABEL_SIZE, (ox, y_end), (-1.0, 0.0)), None),
        ]
        names.append((candidates, INK))
    plots = []
    for index, plot in enumerate(figure.plots):
        color = SERIES_COLOURS[index % len(SERIES_COLOURS)]
        points = [at(x, y) for x, y in plot.points]
        commands: list[dict[str, Any]] = []
        if plot.join and len(points) > 1:
            commands.append({
                "op": OP_POLYLINE,
                "points": [{"x": round(x, 1), "y": round(y, 1)} for x, y in points],
                "color": color,
                "size": STROKE,
            })
            segments += list(zip(points, points[1:], strict=False))
        else:
            for x, y in points:
                commands.append({
                    "op": OP_ELLIPSE, "x": round(x - DOT_RADIUS, 1), "y": round(y - DOT_RADIUS, 1),
                    "w": DOT_RADIUS * 2, "h": DOT_RADIUS * 2, "color": color, "fill": color,
                })
                segments += _ring(_ellipse_outline(x, y, DOT_RADIUS, DOT_RADIUS))
        plots.append((commands, points[-1] if points else None, color))
    return ink, plots, names, fixed


def _laid(title: str, spec: dict[str, Any], frame: Frame) -> tuple[list[dict[str, Any]], float]:
    figure, problems = _read(spec)
    if problems:
        raise BoardSpecError(problems[0])
    scale = _scale(frame)
    ink = _draw(figure, scale)
    commands, content_top = _title(title, frame)
    _tag(commands, 0)
    if not ink.commands:
        raise BoardSpecError("the diagram draws nothing")
    extents = [_extent(command) for _, command in ink.commands]
    left = min(box.x0 for box in extents)
    right = max(box.x1 for box in extents)
    top = min(box.y0 for box in extents)
    bottom = max(box.y1 for box in extents)
    # The figure is centred across the frame and starts under the title.
    dx = frame.left + max(0.0, (frame.inner_w - (right - left)) / 2) - left
    dy = content_top + FIGURE_PAD - top
    for part, command in ink.commands:
        commands.extend(_tag([_shift(command, dx, dy)], part))
    height = content_top - frame.y + FIGURE_PAD + (bottom - top) + frame.margin * 0.7
    return commands, height


def render_diagram(title: str, spec: dict[str, Any], frame: Frame) -> list[dict[str, Any]]:
    """The diagram in ``frame``, each command tagged with its part (``board.PART``)."""
    return _laid(title, spec, frame)[0]


def diagram_figure_height(title: str, spec: dict[str, Any], width: float) -> float:
    """How tall a ``width``-wide frame must be to hold the diagram and its title."""
    return _laid(title, spec, Frame(0, 0, width, BOARD_H))[1]


__all__ = [
    "GRID_H",
    "GRID_W",
    "diagram_figure_height",
    "diagram_pieces",
    "diagram_problems",
    "diagram_summary",
    "diagram_texts",
    "render_diagram",
]
