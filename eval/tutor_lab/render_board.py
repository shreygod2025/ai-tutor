"""A plan's board items as pictures: what the tutor's pen would leave on the board.

``python -m eval.tutor_lab.render_board --blueprint plan.json --out DIR`` writes one PNG per
diagram board item of a compiled plan (``--all``: every board item), each laid out by the
worker's own code (``continuous_board.diagram_height``, ``board.render_board_tagged``) and
drawn op by op, so what the PNG shows is what the browser is sent. ``--spec FILE`` renders
one board item given as JSON instead. Text is set in a plain face at each command's font
size; the browser's handwriting face runs about as wide (``canvas.textAdvanceRatio`` is the
board's own estimate of both), so a label that crosses a stroke here crosses it there too.

For looking at a compiled figure, not for any gate: nothing here decides what a plan holds.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from tutor_agent.board import Frame, render_board_tagged
from tutor_agent.continuous_board import attach_marks, diagram_height
from tutor_agent.lesson.blueprint import BoardItem
from tutor_agent.limits import CANVAS

BOARD_W = float(CANVAS["boardWidth"])
HIGHLIGHTER = CANVAS["markHighlightColor"]
PEN = CANVAS["markCircleColor"]
#: Room around what is drawn, in board units.
PAD = 12
BACKGROUND = "#ffffff"


def _font(size: float) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """A plain face at ``size`` pixels: a system sans when there is one, else Pillow's own."""
    for name in ("arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, max(1, round(size)))
        except OSError:
            continue
    return ImageFont.load_default(size=max(1, round(size)))


def item_commands(item: BoardItem) -> list[dict[str, Any]]:
    """The draw ops ``item`` puts on the board, as one frame at the top of the document."""
    if item.kind == "note":
        from tutor_agent.continuous_board import layout_note

        return layout_note(item.text, float(PAD))[0]
    spec = item.spec()
    height = diagram_height(item.kind, spec)
    tagged = render_board_tagged(item.kind, Frame(0, 0, BOARD_W, height), **spec)
    return attach_marks(tagged, item.marks())


def _extent(commands: Iterable[dict[str, Any]]) -> tuple[float, float]:
    """The lowest and highest y anything reaches."""
    ys: list[float] = []
    for command in commands:
        if command.get("op") == "text":
            size = float(command.get("fontSize") or 20)
            ys += [float(command["y"]) - size, float(command["y"]) + size * 0.3]
        elif "points" in command:
            ys += [float(p["y"]) for p in command["points"]]
        elif "y1" in command:
            ys += [float(command["y1"]), float(command["y2"])]
        elif "y" in command:
            ys += [float(command["y"]), float(command["y"]) + float(command.get("h") or 0)]
    return (min(ys), max(ys)) if ys else (0.0, 0.0)


def _arrowhead(draw: ImageDraw.ImageDraw, x1: float, y1: float, x2: float, y2: float,
               color: str, width: int) -> None:
    length = math.hypot(x2 - x1, y2 - y1) or 1.0
    dx, dy = (x2 - x1) / length, (y2 - y1) / length
    back, spread = width * 9.0, width * 3.0
    bx, by = x2 - dx * back, y2 - dy * back
    draw.polygon(
        [(x2, y2), (bx + dy * spread, by - dx * spread), (bx - dy * spread, by + dx * spread)],
        fill=color,
    )


def draw_commands(commands: list[dict[str, Any]], path: Path, *, scale: float = 1.0) -> Path:
    """``commands`` drawn on a white board as wide as the board, cropped to their height."""
    top, bottom = _extent(commands)
    width = round(BOARD_W * scale)
    height = max(1, round((bottom - top + 2 * PAD) * scale))
    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)

    def at(x: float, y: float) -> tuple[float, float]:
        return (x * scale, (y - top + PAD) * scale)

    for command in commands:
        op = command.get("op")
        color = str(command.get("color") or "#172033")
        stroke = max(1, round(float(command.get("size") or 2) * scale))
        if op == "text":
            size = float(command.get("fontSize") or 20) * scale
            font = _font(size)
            x, y = at(float(command["x"]), float(command["y"]))
            text = str(command.get("text") or "")
            for mark in command.get("marks") or []:
                start = text.find(mark.get("text", ""))
                if start < 0:
                    continue
                left = x + draw.textlength(text[:start], font=font)
                right = left + draw.textlength(mark["text"], font=font)
                box = (left - 2, y - size * 0.85, right + 2, y + size * 0.25)
                if mark.get("kind") == "highlight":
                    draw.rectangle(box, fill=HIGHLIGHTER)
                else:
                    draw.ellipse(box, outline=PEN, width=max(2, stroke))
            draw.text((x, y), text, fill=color, font=font, anchor="ls")
        elif op in ("polyline", "freehand"):
            points = [at(float(p["x"]), float(p["y"])) for p in command["points"]]
            if len(points) > 1:
                draw.line(points, fill=color, width=stroke, joint="curve")
        elif op == "arrow":
            x1, y1 = at(float(command["x1"]), float(command["y1"]))
            x2, y2 = at(float(command["x2"]), float(command["y2"]))
            draw.line([(x1, y1), (x2, y2)], fill=color, width=stroke)
            _arrowhead(draw, x1, y1, x2, y2, color, stroke)
        elif op in ("ellipse", "rect", "highlight"):
            x0, y0 = at(float(command["x"]), float(command["y"]))
            x1 = x0 + float(command["w"]) * scale
            y1 = y0 + float(command["h"]) * scale
            fill = command.get("fill")
            if op == "ellipse":
                draw.ellipse((x0, y0, x1, y1), outline=color, width=stroke, fill=fill)
            elif op == "highlight":
                draw.rectangle((x0, y0, x1, y1), fill=HIGHLIGHTER)
            else:
                draw.rectangle((x0, y0, x1, y1), outline=color, width=stroke, fill=fill)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path


def render_item(item: BoardItem, path: Path, *, scale: float = 1.0) -> Path:
    """One board item as a PNG at ``path``."""
    return draw_commands(item_commands(item), path, scale=scale)


def board_items(plan: dict[str, Any], *, every: bool = False) -> Iterator[BoardItem]:
    """The board items of a stored plan (v3: targets, chunks, points), diagrams only unless
    ``every``."""
    for target in plan.get("targets") or []:
        for chunk in target.get("chunks") or []:
            for point in chunk.get("points") or []:
                for raw in point.get("board") or []:
                    item = BoardItem.model_validate(raw)
                    if every or item.kind == "diagram":
                        yield item


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.tutor_lab.render_board")
    given = parser.add_mutually_exclusive_group(required=True)
    given.add_argument("--blueprint", help="a compiled plan (JSON)")
    given.add_argument("--spec", help="one board item (JSON)")
    parser.add_argument("--out", required=True, help="folder for the PNGs")
    parser.add_argument("--all", action="store_true", help="every board item, not only diagrams")
    parser.add_argument("--prefix", default="", help="put before each file name")
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args(argv)
    out = Path(args.out)
    if args.spec:
        item = BoardItem.model_validate(json.loads(Path(args.spec).read_text(encoding="utf-8")))
        items = [item]
    else:
        plan = json.loads(Path(args.blueprint).read_text(encoding="utf-8"))
        items = list(board_items(plan, every=args.all))
    if not items:
        print("no board item to render", file=sys.stderr)
        return 1
    for item in items:
        path = render_item(item, out / f"{args.prefix}{item.id}.png", scale=args.scale)
        print(f"{path}  {item.summary()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
