"""Rings inside a chart: where its features are, how they are checked, where a ring goes.

The tutor can ring a feature inside one of the document's chart pictures as it says why
that feature matters: the tallest bar, a pie's largest slice, a line's peak. A picture whose
description calls it a chart or a graph (``called_a_chart``) is looked at once more when the
lesson is prepared (``MediaUnderstanding.locate``).

The lesson model reads a chart well and places things on it badly: asked for boxes, it put
the bars of a grouped chart a bar's width or more off (12 Nov 2026, the holiday
accommodation chart of TCY's Describe Image lesson). So code finds where things are and the
model says what they are. Code finds every area of one solid colour in the picture
(``solid_regions``: a bar, a slice, a key's swatch), draws each one's box numbered on a copy
of the picture (``overlay``), and the model names what each box holds by the text the
picture prints for it: a bar's category and series, a slice's label, a key item's label
(``checked_features`` reads the reply). A line has no solid area to find, so for a line
graph the model places its points itself, and a point whose box holds none of the line's
ink is dropped. Code keeps a feature only when everything about it holds together: a bar is
a solid rectangle, the words of its labels are in the picture's description, no other
feature has its name, and every bar or slice of one series is the colour of that series'
key item. Then a second look: the kept boxes are drawn again, numbered in another order, and
the model names the feature each is drawn around; any box it names as something else is
dropped (``confirmed``). A ring on the wrong bar is worse than none, so a feature not
confirmed is never ringed. What is left is stored with the picture in the plan
(``blueprint.ChartLayout``), for the tutor only.

Live, the tutor writes ``[[ring: its name]]`` right before the words about that feature;
the mark is silent, and as those words are heard the board finds the picture's frame and
draws an ellipse around the feature's box in it (``ring_stroke``). The browser fits a
picture in its frame at the picture's own aspect ratio, centred, so a box given as
fractions of the picture lands exactly. Diagrams, maps, processes and photos are never
ringed: their descriptions do not call them charts, and a picture the model says is not a
bar, pie or line chart gets no features.

Every bound is ``LIMITS.lesson.prepare.chartRings`` and ``LIMITS.canvas`` (``ring*``).
"""

from __future__ import annotations

import io
import random
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from tutor_agent.board import OP_ELLIPSE
from tutor_agent.limits import CANVAS, LESSON

RINGS = LESSON["prepare"]["chartRings"]
#: The kinds of chart whose features are ringed, and the parts of one that can be.
CHART_KINDS: tuple[str, ...] = tuple(RINGS["kinds"])
PARTS: tuple[str, ...] = tuple(RINGS["parts"])
BAR, SLICE, POINT, KEY_PART = PARTS
#: The tutor's mark that rings a feature: ``[[ring: its name]]``. It is silent, as a board
#: token is: the name is never said, and the ring is drawn as the words after it are heard.
RING_MARK = "ring"
#: A box the model says holds none of a chart's features.
NONE_PART = "none"
LINE_KIND = CHART_KINDS[2]

_CHART_WORD = re.compile(
    r"\b(?:" + "|".join(re.escape(word) for word in RINGS["chartWords"]) + r")s?\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W_]+")

#: Why a feature is not kept (the prepare log and the lab read them).
NO_NAME = "no usable name"
NO_PART = "not a part a chart has"
NO_BOX = "no box"
OUTSIDE = "outside the picture"
NOT_A_BOX = "not a box"
TOO_SMALL = "too small to ring"
TOO_LARGE = "too large to be one feature"
NOT_SOLID = "a bar that is not one solid rectangle"
NO_INK = "a point with none of the line's ink in its box"
UNPRINTED = "labels the description does not hold"
SHARED_NAME = "another feature has its name"
OVERLAPS = "overlaps another feature"
OFF_COLOUR = "not the colour of its series"
OVER_CAP = "over the feature cap"
NOT_SEEN = "the second look named it as something else"
NOT_ANSWERED = "the second look gave no answer for it"


def called_a_chart(about: str) -> bool:
    """Whether a picture's description calls it a chart or a graph: only such a picture is
    looked at for features to ring. A process, a map, a diagram or a photo is not."""
    return bool(_CHART_WORD.search(about or ""))


def feature_key(name: str) -> str:
    """A feature's name as it is matched: its words, case and punctuation aside."""
    return " ".join(_WORD.findall(str(name or "").casefold()))


def feature_name(part: str, category: str, series: str) -> str:
    """A feature's name from the text the picture prints for it: a bar or a point by its
    category and then its series ("England Hotel", "2008"), a slice by its own label, a key
    item by its label and the word key ("Hotel key"), so it is never the name of the bar or
    slice it stands for."""
    if part == KEY_PART:
        label = series or category
        return f"{label} {KEY_PART}" if label else ""
    if part == SLICE:
        return category or series
    return " ".join(label for label in (category, series) if label)


Box = tuple[float, float, float, float]
Colour = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Region:
    """An area of one solid colour in a picture: its box as fractions of the picture
    (``x0, y0, x1, y1`` from the top left), its colour, how much of its box it fills, and
    its core: the box ``coreSpread`` standard deviations either side of its centre, inside
    its box, which a slice is ringed by (a wedge's own box holds as much of its neighbours
    as of it)."""

    box: Box
    colour: Colour
    fill: float
    core: Box


@dataclass(frozen=True, slots=True)
class Candidate:
    """A feature of a chart: its name, its part (a bar, a slice, a point, a key item), its
    box as fractions of the picture, the series it belongs to (a key item's is its own
    label), the colour it is drawn in (None for a point, whose box is the model's) and its
    category."""

    name: str
    part: str
    box: Box
    series: str = ""
    colour: Colour | None = None
    category: str = ""

    def plan(self) -> dict[str, Any]:
        return {"name": self.name, "part": self.part, "box": list(self.box),
                "category": self.category, "series": self.series}


def ring_words(part: str, category: str, series: str) -> set[str]:
    """The words the sentence a ring is drawn with must say for the ring to be on what it
    is about: the label that tells the feature from its neighbours. A bar or a point of a
    series by its series ("Hotel" for England's hotel bar: England has four bars), one with
    no series by its category, a slice and a key item by their own label."""
    if part == KEY_PART:
        label = series or category
    elif part == SLICE:
        label = category or series
    else:
        label = series or category
    return {_stem(word) for word in _WORD.findall(label.casefold())}


def _stem(word: str) -> str:
    """A word with a plural's s taken off, so "hotels" says "hotel"."""
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


_RING_TOKEN = re.compile(r"\[\[\s*" + RING_MARK + r"\s*:([^\]]*)\]\]", re.IGNORECASE)
_ANY_TOKEN = re.compile(r"\[\[[^\]]*\]\]")
#: Why a ring is not drawn though its name is a chart's.
NOT_ABOUT_IT = "the words after it are not about it"


def rings_unsaid(
    sentence: str, find: Callable[[str], Any],
) -> tuple[str, list[tuple[str, str]]]:
    """``sentence`` without each ring whose words after it, to the sentence's end, do not
    say the feature it names (``ring_words``), and ``(name, why)`` for each: a ring on a bar
    the sentence is not about is worse than none (12 Nov 2026, the worked Describe Image
    example sampled: "[[ring: Northern Ireland Camping]] In contrast, caravan use was
    highest there"). The ring mark is silent, so nothing said changes. ``find`` gives the
    plan's feature of a name (``ChartLayout.feature``), None for a name no chart has: that
    ring is left for the board, which logs it."""
    out, last, dropped = "", 0, []
    for found in _RING_TOKEN.finditer(sentence):
        name = " ".join(found.group(1).split())
        feature = find(name)
        if feature is None:
            continue
        after = _ANY_TOKEN.sub(" ", sentence[found.end() :]).casefold()
        said = {_stem(word) for word in _WORD.findall(after)}
        wanted = ring_words(feature.part, feature.category, feature.series) or {
            _stem(word) for word in _WORD.findall(feature.name.casefold())
        }
        if wanted <= said:
            continue
        out += sentence[last : found.start()]
        last = found.end()
        dropped.append((name, NOT_ABOUT_IT))
    return out + sentence[last:], dropped


@dataclass
class Located:
    """What locating a picture's features gave: the chart's kind, the picture's size in
    pixels, the features kept and those dropped with why."""

    kind: str
    width: int
    height: int
    features: list[Candidate] = field(default_factory=list)
    rejected: list[tuple[str, str]] = field(default_factory=list)

    def layout(self) -> dict[str, Any]:
        """The plan's form of it (``blueprint.ChartLayout``)."""
        return {
            "kind": self.kind, "width": self.width, "height": self.height,
            "features": [feature.plan() for feature in self.features],
        }


# -- the picture's pixels -------------------------------------------------------------------


def _rgb(data: bytes) -> Any:
    """The picture as an RGB image."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as source:
        return source.convert("RGB")


def picture_size(data: bytes) -> tuple[int, int]:
    """A picture's width and height in pixels."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        return int(image.width), int(image.height)


def _components(mask: Any) -> list[list[float]]:
    """The 4-connected areas of ``mask`` (a 2-D boolean array), each as ``[x0, y0, x1, y1,
    area, sum x, sum y, sum x squared, sum y squared]`` (corners inclusive): each row's runs
    joined to the runs above that touch them."""
    import numpy as np

    parent: list[int] = []
    stats: list[list[float]] = []

    def find(label: int) -> int:
        while parent[label] != label:
            parent[label] = parent[parent[label]]
            label = parent[label]
        return label

    def squares(last: int) -> int:
        """0 squared plus 1 squared and so on up to ``last`` squared."""
        return last * (last + 1) * (2 * last + 1) // 6 if last > 0 else 0

    previous: list[tuple[int, int, int]] = []
    for y in range(mask.shape[0]):
        row = mask[y]
        if not row.any():
            previous = []
            continue
        edges = np.flatnonzero(np.diff(np.concatenate(([False], row, [False])).astype(np.int8)))
        current = []
        above = 0
        for start, end in zip(edges[0::2].tolist(), edges[1::2].tolist(), strict=True):
            label = len(parent)
            parent.append(label)
            run = end - start
            stats.append([
                start, y, end - 1, y, run, run * (start + end - 1) / 2, run * y,
                squares(end - 1) - squares(start - 1), run * y * y,
            ])
            while above < len(previous) and previous[above][1] <= start:
                above += 1
            touching = above
            while touching < len(previous) and previous[touching][0] < end:
                root, other = find(label), find(previous[touching][2])
                if root != other:
                    parent[other] = root
                touching += 1
            current.append((start, end, label))
        previous = current
    merged: dict[int, list[float]] = {}
    for label, entry in enumerate(stats):
        root = find(label)
        if root not in merged:
            merged[root] = list(entry)
            continue
        box = merged[root]
        box[0], box[1] = min(box[0], entry[0]), min(box[1], entry[1])
        box[2], box[3] = max(box[2], entry[2]), max(box[3], entry[3])
        for index in range(4, 9):
            box[index] += entry[index]
    return list(merged.values())


def solid_regions(data: bytes) -> list[Region]:
    """Every area of one solid colour in the picture large enough to be a bar, a slice or a
    key's swatch, the largest first, at most ``maxRegions``. The picture's own background
    is none; a line, a letter or an outline fills too little of its box to be one. A colour
    is matched within ``colourTolerance``, so a JPEG's speckle stays inside its area."""
    import numpy as np

    image = _rgb(data)
    longest = max(image.size)
    if longest > int(RINGS["regionMaxSide"]):
        scale = int(RINGS["regionMaxSide"]) / longest
        image = image.resize(
            (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        )
    pixels = np.asarray(image, dtype=np.int16)
    height, width, _ = pixels.shape
    step = int(RINGS["colourStep"])
    binned = pixels // step
    keys = (binned[..., 0] * 4096 + binned[..., 1] * 64 + binned[..., 2]).ravel()
    values, counts = np.unique(keys, return_counts=True)
    order = np.argsort(-counts)
    least = max(1, int(height * width * float(RINGS["minRegionShare"])))
    tolerance = float(RINGS["colourTolerance"])
    taken = np.zeros((height, width), dtype=bool)
    flat = pixels.reshape(-1, 3)
    found: list[Region] = []
    for rank, index in enumerate(order.tolist()):
        if counts[index] < least:
            break
        colour = flat[keys == values[index]].mean(axis=0)
        near = np.sqrt(((pixels - colour) ** 2).sum(axis=2)) <= tolerance
        if rank == 0:
            taken |= near  # the background
            continue
        mask = near & ~taken
        taken |= near
        spread = float(RINGS["coreSpread"])
        for x0, y0, x1, y1, area, sx, sy, sxx, syy in _components(mask):
            box_w, box_h = x1 - x0 + 1, y1 - y0 + 1
            fill = area / (box_w * box_h)
            if area < least or min(box_w, box_h) < int(RINGS["minRegionSidePixels"]):
                continue
            if fill < float(RINGS["minRegionFill"]):
                continue
            mx, my = sx / area, sy / area
            dx = spread * max(0.0, sxx / area - mx * mx) ** 0.5
            dy = spread * max(0.0, syy / area - my * my) ** 0.5
            found.append(Region(
                (round(x0 / width, 4), round(y0 / height, 4),
                 round((x1 + 1) / width, 4), round((y1 + 1) / height, 4)),
                (int(colour[0]), int(colour[1]), int(colour[2])),
                round(fill, 3),
                (round(max(x0, mx - dx) / width, 4), round(max(y0, my - dy) / height, 4),
                 round(min(x1 + 1, mx + dx + 1) / width, 4),
                 round(min(y1 + 1, my + dy + 1) / height, 4)),
            ))
    found.sort(key=lambda r: -(r.box[2] - r.box[0]) * (r.box[3] - r.box[1]) * r.fill)
    return sorted(found[: int(RINGS["maxRegions"])], key=lambda r: (r.box[0], r.box[1]))


def ink_in(data: bytes) -> Callable[[Box], Box | None]:
    """Where a line's point is, near a box the model placed it in: the box moved onto the
    ink around it (the centre of the pixels of another colour than the background, in the
    box and half its size again on each side), or None when less than ``minPointInk`` of
    the box is ink: nothing of the line is there."""
    import numpy as np

    pixels = np.asarray(_rgb(data), dtype=np.int16)
    height, width, _ = pixels.shape
    step = int(RINGS["colourStep"])
    edge = np.concatenate([pixels[0, :], pixels[-1, :], pixels[:, 0], pixels[:, -1]])
    values, counts = np.unique(edge // step, axis=0, return_counts=True)
    background = (values[np.argmax(counts)] + 0.5) * step
    ink = np.sqrt(((pixels - background) ** 2).sum(axis=2)) > float(RINGS["colourTolerance"])

    def span(low: float, high: float, size: int) -> tuple[int, int]:
        first = min(size - 1, max(0, int(low * size)))
        return first, max(first + 1, min(size, int(high * size)))

    def placed(box: Box) -> Box | None:
        x0, x1 = span(box[0], box[2], width)
        y0, y1 = span(box[1], box[3], height)
        if ink[y0:y1, x0:x1].mean() < float(RINGS["minPointInk"]):
            return None
        half_w, half_h = (box[2] - box[0]) / 2, (box[3] - box[1]) / 2
        wx0, wx1 = span(box[0] - half_w, box[2] + half_w, width)
        wy0, wy1 = span(box[1] - half_h, box[3] + half_h, height)
        rows, cols = np.nonzero(ink[wy0:wy1, wx0:wx1])
        cx = (float(cols.mean()) + wx0 + 0.5) / width
        cy = (float(rows.mean()) + wy0 + 0.5) / height
        shift_x = min(1 - half_w, max(half_w, cx)) - (box[0] + half_w)
        shift_y = min(1 - half_h, max(half_h, cy)) - (box[1] + half_h)
        return (round(box[0] + shift_x, 4), round(box[1] + shift_y, 4),
                round(box[2] + shift_x, 4), round(box[3] + shift_y, 4))

    return placed


# -- what the model says --------------------------------------------------------------------


def _box(raw: Any) -> Box | None | str:
    """``raw`` as a box inside the picture; None when it is no box, ``OUTSIDE`` or
    ``NOT_A_BOX`` when it is one that cannot be ringed."""
    if not isinstance(raw, Sequence) or isinstance(raw, str) or len(raw) != 4:
        return None
    try:
        values = [float(value) for value in raw]
    except (TypeError, ValueError):
        return None
    slack = float(RINGS["edgeSlack"])
    if any(value != value or value < -slack or value > 1 + slack for value in values):
        return OUTSIDE
    x0, y0, x1, y1 = (min(1.0, max(0.0, value)) for value in values)
    if x1 <= x0 or y1 <= y0:
        return NOT_A_BOX
    return (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))


def _overlap(a: Box, b: Box) -> float:
    """Intersection over union of two boxes."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _labels(raw: Mapping[str, Any]) -> tuple[str, str]:
    return (" ".join(str(raw.get("category") or "").split()),
            " ".join(str(raw.get("series") or "").split()))


def _same(a: Colour, b: Colour) -> bool:
    return sum((x - y) ** 2 for x, y in zip(a, b, strict=True)) ** 0.5 <= float(
        RINGS["colourTolerance"]
    )


def _in_colour(candidates: list[Candidate]) -> tuple[list[Candidate], list[tuple[str, str]]]:
    """Every bar or slice of a series in the colour of that series: the colour of its key
    item when there is one, else the colour most of them share. A slice stands for its own
    label, so a key item with that label gives its colour too. One in another colour is
    named wrongly, and so is a key item none of whose series is its colour."""
    keys = {feature_key(c.series): c for c in candidates if c.part == KEY_PART}
    groups: dict[str, list[Candidate]] = {}
    for candidate in candidates:
        if candidate.colour is None or candidate.part == KEY_PART:
            continue
        label = candidate.series or (candidate.name if candidate.part == SLICE else "")
        if label:
            groups.setdefault(feature_key(label), []).append(candidate)
    wrong: set[Candidate] = set()
    for label, members in groups.items():
        key = keys.get(label)
        if key is not None and key.colour is not None:
            reference = key.colour
        else:
            reference = max(
                (m.colour for m in members if m.colour is not None),
                key=lambda colour: sum(_same(colour, m.colour) for m in members if m.colour),
            )
        off = [m for m in members if m.colour is not None and not _same(m.colour, reference)]
        wrong.update(off)
        if key is not None and len(off) == len(members):
            wrong.add(key)
    kept = [c for c in candidates if c not in wrong]
    return kept, [(c.name, OFF_COLOUR) for c in candidates if c in wrong]


def checked_features(
    reply: Mapping[str, Any],
    regions: Sequence[Region],
    numbered: Mapping[int, int],
    about: str,
    *,
    ink: Callable[[Box], Box | None] | None = None,
) -> tuple[str, list[Candidate], list[tuple[str, str]]]:
    """``(kind, kept, rejected)`` from the model's naming reply (``LOCATE_PROMPT``): the
    chart's kind (``""`` for any other picture, which keeps nothing), the features that hold
    together, and ``(name, why)`` for each one dropped. ``regions`` are the solid areas code
    found and ``numbered`` which of them each number on the picture is; a bar, a slice or a
    key item takes its box and colour from its region, and a line graph's point its box
    from the model, kept only when ``ink`` finds the line in it. Each is named by code from
    the labels the model read off it (``feature_name``). A feature is kept only when a bar
    is one solid rectangle, a box is neither too small to ring nor too large to be one
    feature, the words of its labels are in the picture's description (a label the picture
    does not print is a guess), no other feature has its name, no other kept box overlaps
    it by more than ``maxOverlap``, and it is in its series' colour (``_in_colour``); at
    most ``maxFeatures`` are kept."""
    kind = str(reply.get("kind") or "").strip().casefold()
    if kind not in CHART_KINDS:
        return "", [], []
    described = set(_WORD.findall(str(about or "").casefold()))
    min_side, max_area = float(RINGS["minSide"]), float(RINGS["maxArea"])
    rejected: list[tuple[str, str]] = []
    placed: list[Candidate] = []
    named: list[tuple[str, str, str, Any, Region | None]] = []

    raw_boxes = reply.get("boxes")
    for raw in raw_boxes if isinstance(raw_boxes, list) else []:
        if not isinstance(raw, Mapping):
            continue
        part = str(raw.get("part") or "").strip().casefold()
        if part == NONE_PART:
            continue
        category, series = _labels(raw)
        try:
            region = regions[numbered[int(raw.get("number"))]]
        except (KeyError, TypeError, ValueError, IndexError):
            rejected.append((feature_name(part, category, series), NO_BOX))
            continue
        if part not in (BAR, SLICE, KEY_PART):
            rejected.append((feature_name(part, category, series), NO_PART))
            continue
        named.append((part, category, series, region.box, region))
    raw_points = reply.get("points") if kind == LINE_KIND else None
    points: dict[str, Box] = {}
    for raw in raw_points if isinstance(raw_points, list) else []:
        if isinstance(raw, Mapping):
            category, series = _labels(raw)
            box = _box(raw.get("box"))
            key = feature_key(feature_name(POINT, category, series))
            if isinstance(box, tuple):
                seen = points.setdefault(key, box)
                if seen is not box and _overlap(seen, box) > float(RINGS["maxOverlap"]):
                    continue  # one point given twice (the peak, and a turn there): it is one
            named.append((POINT, category, series, box, None))
    # A name the model gave more than one box is no name for any of them.
    given = [feature_key(feature_name(part, category, series))
             for part, category, series, _, _ in named]
    shared = {key for key in given if key and given.count(key) > 1}

    def take(part: str, category: str, series: str, box: Any, region: Region | None) -> None:
        name = feature_name(part, category, series)
        if not feature_key(name) or len(name) > int(RINGS["maxNameChars"]):
            rejected.append((name, NO_NAME))
            return
        if feature_key(name) in shared:
            rejected.append((name, SHARED_NAME))
            return
        if box is None or isinstance(box, str):
            rejected.append((name, box or NO_BOX))
            return
        width, height = box[2] - box[0], box[3] - box[1]
        if width < min_side or height < min_side:
            rejected.append((name, TOO_SMALL))
        elif width * height > max_area:
            rejected.append((name, TOO_LARGE))
        elif part == BAR and region is not None and region.fill < float(RINGS["barFill"]):
            rejected.append((name, NOT_SOLID))
        elif part == POINT and (ink is None or ink(box) is None):
            rejected.append((name, NO_INK))
        elif not set(feature_key(f"{category} {series}").split()) <= described:
            rejected.append((name, UNPRINTED))
        else:
            # A key item's series is its own label, whichever field the model read it into.
            label = (series or category) if part == KEY_PART else series
            if part == POINT and ink is not None:
                box = ink(box) or box  # on the line's ink
            elif part == SLICE and region is not None:
                box = region.core
            placed.append(Candidate(
                name, part, box, label, region.colour if region is not None else None,
                "" if part == KEY_PART else category,
            ))

    for entry in named:
        take(*entry)
    unique = placed
    crowded = {
        index for i, first in enumerate(unique) for j in range(i + 1, len(unique))
        if _overlap(first.box, unique[j].box) > float(RINGS["maxOverlap"]) for index in (i, j)
    }
    rejected += [(c.name, OVERLAPS) for i, c in enumerate(unique) if i in crowded]
    coloured, off = _in_colour([c for i, c in enumerate(unique) if i not in crowded])
    rejected += off
    cap = int(RINGS["maxFeatures"])
    rejected += [(c.name, OVER_CAP) for c in coloured[cap:]]
    return kind, coloured[:cap], rejected


# -- the boxes drawn for the model ----------------------------------------------------------

#: The colour boxes are drawn in for the model, with a white edge: a colour charts rarely
#: use, so a box never melts into a bar.
_OVERLAY_INK = (230, 0, 210)
_OVERLAY_EDGE = (255, 255, 255)


def overlay(data: bytes, boxes: Sequence[Box], *, seed: str) -> tuple[bytes, dict[int, int]]:
    """The picture as PNG with each box drawn on it and numbered, and which box (its index
    in ``boxes``) each number is. The numbers follow a shuffled order (``seed``: the same
    picture is numbered the same way every time), so neither look can read its answers off
    in the order the boxes were found."""
    from PIL import ImageDraw, ImageFont

    order = list(range(len(boxes)))
    random.Random(seed).shuffle(order)
    numbered = {number: index for number, index in enumerate(order, start=1)}
    image = _rgb(data)
    width, height = image.size
    draw = ImageDraw.Draw(image)
    # The numbers a thirtieth of the picture's shorter side, the lines a tenth of that.
    size = max(11, round(min(width, height) / 30))
    stroke = max(1, size // 10)
    try:
        font: Any = ImageFont.load_default(size=size)
    except TypeError:  # a Pillow before 10.1 has one bitmap size
        font = ImageFont.load_default()
    for number, index in numbered.items():
        x0, y0, x1, y1 = boxes[index]
        box = (x0 * width, y0 * height, max(x0 * width, x1 * width - 1),
               max(y0 * height, y1 * height - 1))
        draw.rectangle(box, outline=_OVERLAY_EDGE, width=stroke + 2)
        draw.rectangle(box, outline=_OVERLAY_INK, width=stroke)
        label = str(number)
        left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
        tag_w, tag_h = right - left + 4, bottom - top + 4
        # The number sits just above the box's top-left corner, or inside it when the box
        # starts at the picture's top.
        tag_x = min(max(0.0, box[0]), width - tag_w)
        tag_y = box[1] - tag_h if box[1] - tag_h >= 0 else box[1]
        draw.rectangle((tag_x, tag_y, tag_x + tag_w, tag_y + tag_h), fill=_OVERLAY_INK)
        draw.text((tag_x + 2 - left, tag_y + 2 - top), label, fill=_OVERLAY_EDGE, font=font)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue(), numbered


def confirmed(
    reply: Mapping[str, Any],
    numbered: Mapping[int, int],
    candidates: Sequence[Candidate],
) -> tuple[list[Candidate], list[tuple[str, str]]]:
    """``(kept, rejected)`` after the second look (``CONFIRM_PROMPT``): a candidate is kept,
    in the order of ``candidates``, when the model named its numbered box as that very
    feature; anything else, or no answer, drops it."""
    said: dict[int, str] = {}
    for entry in reply.get("boxes") or []:
        if not isinstance(entry, Mapping):
            continue
        try:
            number = int(entry.get("number"))
        except (TypeError, ValueError):
            continue
        said.setdefault(number, str(entry.get("feature") or ""))
    seen: set[int] = set()
    rejected: list[tuple[str, str]] = []
    for number, index in numbered.items():
        candidate = candidates[index]
        answer = said.get(number)
        if answer is None:
            rejected.append((candidate.name, NOT_ANSWERED))
        elif feature_key(answer) != feature_key(candidate.name):
            rejected.append((candidate.name, f"{NOT_SEEN} ({' '.join(answer.split())!r})"))
        else:
            seen.add(index)
    return [c for index, c in enumerate(candidates) if index in seen], rejected


# -- the board ------------------------------------------------------------------------------


def picture_area(
    frame: Mapping[str, Any], pixels: tuple[int, int],
) -> tuple[float, float, float, float]:
    """Where a picture of ``pixels`` (width, height) is drawn inside its board ``frame`` (an
    image command's ``x``, ``y``, ``w``, ``h``): fitted whole at its own aspect ratio and
    centred, as the browser draws it (``preserveAspectRatio="xMidYMid meet"``)."""
    x, y = float(frame["x"]), float(frame["y"])
    w, h = float(frame["w"]), float(frame["h"])
    pw, ph = max(1, int(pixels[0])), max(1, int(pixels[1]))
    scale = min(w / pw, h / ph)
    drawn_w, drawn_h = pw * scale, ph * scale
    return x + (w - drawn_w) / 2, y + (h - drawn_h) / 2, drawn_w, drawn_h


def ring_stroke(
    frame: Mapping[str, Any],
    pixels: tuple[int, int],
    box: Sequence[float],
    *,
    color: str,
) -> dict[str, Any]:
    """The ellipse that rings ``box`` (fractions of the picture) in the picture drawn in
    ``frame``: the box grown by ``ringGrow`` of its size on each side, and at least
    ``ringMinPad`` board units, kept inside the picture."""
    left, top, width, height = picture_area(frame, pixels)
    x0, y0 = left + float(box[0]) * width, top + float(box[1]) * height
    x1, y1 = left + float(box[2]) * width, top + float(box[3]) * height
    grow, pad = float(CANVAS["ringGrow"]), float(CANVAS["ringMinPad"])
    pad_x = max((x1 - x0) * grow, pad)
    pad_y = max((y1 - y0) * grow, pad)
    rx0, ry0 = max(left, x0 - pad_x), max(top, y0 - pad_y)
    rx1, ry1 = min(left + width, x1 + pad_x), min(top + height, y1 + pad_y)
    return {
        "op": OP_ELLIPSE,
        "x": round(rx0, 1),
        "y": round(ry0, 1),
        "w": round(max(1.0, rx1 - rx0), 1),
        "h": round(max(1.0, ry1 - ry0), 1),
        "color": color,
        "size": int(CANVAS["ringStrokeWidth"]),
    }


__all__ = [
    "CHART_KINDS",
    "PARTS",
    "RING_MARK",
    "Candidate",
    "Located",
    "Region",
    "called_a_chart",
    "checked_features",
    "confirmed",
    "feature_key",
    "feature_name",
    "ink_in",
    "overlay",
    "picture_area",
    "picture_size",
    "ring_stroke",
    "ring_words",
    "rings_unsaid",
    "solid_regions",
]
