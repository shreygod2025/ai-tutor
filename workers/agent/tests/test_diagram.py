"""A diagram board item: validated against the board's physical limits, dealt into the
pieces the tutor names as it draws, laid out in the board's own draw ops with every label
clear of every stroke, planned per target by the compiler and spelled out on the cards."""

from __future__ import annotations

import asyncio
import copy
import json
import math
import re

import pytest

from compile_support import (
    ARTICLES_AUTHOR,
    ScriptedCompiler,
    articles_compiler,
    author,
    chunk,
    compiled,
    intent,
    plan_entry,
    plan_reply,
    point,
)
from tutor_agent.board import BOARD_KINDS, Frame, render_board_tagged, split_parts
from tutor_agent.continuous_board import ContinuousBoard, diagram_height
from tutor_agent.diagram import (
    DIRECTIONS,
    GRID_H,
    GRID_W,
    SHAPES,
    diagram_pieces,
    diagram_problems,
    diagram_texts,
)
from tutor_agent.lesson.blueprint import (
    BoardItem,
    board_problems,
    document_numbers,
    invented_numbers,
)
from tutor_agent.lesson.board_speech import RowWriter, owed_phrases
from tutor_agent.lesson.compiler import (
    DIAGRAM_RULES,
    PLAN_SYSTEM,
    _figure_listing,
    _figure_problems,
    _joined,
    planned_figure,
)
from tutor_agent.lesson.prompts import TUTOR_SYSTEM, _board_items, _board_line, _board_whole
from tutor_agent.lesson.source import from_sources
from tutor_agent.limits import CANVAS, ENUMS

DIAGRAM = CANVAS["diagram"]
BOARD_W = float(CANVAS["boardWidth"])

FREE_BODY = {
    "id": "t1c1b2",
    "kind": "diagram",
    "title": "Forces on a pushed box",
    "shapes": [{"id": "box", "shape": "rect", "x": 50, "y": 30, "w": 22, "h": 14,
                "label": "box, 5 kg"}],
    "connectors": [
        {"from": "box", "direction": "down", "length": 14, "label": "weight W = mg"},
        {"from": "box", "direction": "up", "length": 14, "label": "normal force N"},
        {"from": "box", "direction": "right", "length": 20, "label": "push F"},
        {"from": "box", "direction": "left", "length": 14, "label": "friction f"},
    ],
}
CYCLE = {
    "id": "t1c2b1",
    "kind": "diagram",
    "title": "The water cycle",
    "shapes": [
        {"id": "e", "shape": "circle", "x": 50, "y": 12, "w": 22, "label": "evaporation"},
        {"id": "c", "shape": "circle", "x": 80, "y": 30, "w": 22, "label": "condensation"},
        {"id": "p", "shape": "circle", "x": 50, "y": 48, "w": 22, "label": "precipitation"},
        {"id": "r", "shape": "circle", "x": 20, "y": 30, "w": 22, "label": "collection"},
    ],
    "connectors": [{"from": "e", "to": "c"}, {"from": "c", "to": "p"},
                   {"from": "p", "to": "r"}, {"from": "r", "to": "e"}],
}
VENN = {
    "id": "t2c1b1",
    "kind": "diagram",
    "title": "",
    "shapes": [
        {"id": "a", "shape": "circle", "x": 40, "y": 32, "w": 40, "label": "mammals",
         "labelAt": "above"},
        {"id": "b", "shape": "circle", "x": 62, "y": 32, "w": 40, "label": "can fly",
         "labelAt": "above"},
    ],
    "labels": [{"x": 51, "y": 32, "text": "bats"}, {"x": 30, "y": 32, "text": "dogs"},
               {"x": 72, "y": 32, "text": "eagles"}],
}
TRIANGLE = {
    "id": "t3c1b2",
    "kind": "diagram",
    "title": "A right-angled triangle",
    "shapes": [{"id": "t", "shape": "triangle", "points": [[25, 52], [80, 52], [25, 8]],
                "corners": ["A", "B", "C"], "sides": ["c", "a", "b"]}],
}
GRAPH = {
    "id": "t4c1b1",
    "kind": "diagram",
    "title": "Speed against time",
    "axes": {"origin": [15, 52], "width": 70, "height": 46, "xLabel": "time t (s)",
             "yLabel": "speed v (m/s)", "xRange": [0, 10], "yRange": [0, 20],
             "xTicks": [0, 5, 10], "yTicks": [0, 10, 20],
             "plots": [{"label": "v = u + at", "points": [[0, 4], [10, 18]]}]},
}
EXAMPLES = [FREE_BODY, CYCLE, VENN, TRIANGLE, GRAPH]


def item(spec: dict) -> BoardItem:
    return BoardItem.model_validate(copy.deepcopy(spec))


def body(spec: dict) -> dict:
    return item(spec).spec()


def laid(spec: dict, top: float = 200.0) -> tuple[list[list[dict]], float]:
    """The parts the board writes, at ``top`` on the document, and the frame's height."""
    board = item(spec)
    height = diagram_height("diagram", board.spec())
    tagged = render_board_tagged("diagram", Frame(0, top, BOARD_W, height), **board.spec())
    return split_parts(tagged), height


def text_box(command: dict) -> tuple[float, float, float, float]:
    """The box the board's own estimate gives a text command (``textAdvanceRatio``)."""
    size = command["fontSize"]
    width = len(command["text"]) * size * float(CANVAS["textAdvanceRatio"])
    x, y = command["x"], command["y"]
    return x, y - size * 0.78, x + width, y + size * 0.24


def segments_of(command: dict) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    if command["op"] == "arrow":
        return [((command["x1"], command["y1"]), (command["x2"], command["y2"]))]
    if command["op"] == "polyline":
        points = [(p["x"], p["y"]) for p in command["points"]]
        return list(zip(points, points[1:], strict=False))
    if command["op"] == "ellipse":
        cx, cy = command["x"] + command["w"] / 2, command["y"] + command["h"] / 2
        ring = [(cx + command["w"] / 2 * math.cos(a / 40 * 2 * math.pi),
                 cy + command["h"] / 2 * math.sin(a / 40 * 2 * math.pi)) for a in range(41)]
        return list(zip(ring, ring[1:], strict=False))
    return []


def crosses(box, a, b) -> bool:
    """Whether a segment enters a box (sampled finely; the test needs no exact geometry)."""
    x0, y0, x1, y1 = box
    for i in range(101):
        x = a[0] + (b[0] - a[0]) * i / 100
        y = a[1] + (b[1] - a[1]) * i / 100
        if x0 < x < x1 and y0 < y < y1:
            return True
    return False


# -- the contract ----------------------------------------------------------------------


def test_diagram_is_a_board_kind_and_its_vocabulary_comes_from_limits():
    assert "diagram" in ENUMS["boardKind"]
    assert "diagram" in BOARD_KINDS
    assert SHAPES == tuple(ENUMS["diagramShape"])
    assert DIRECTIONS == tuple(ENUMS["diagramDirection"])
    assert (GRID_W, GRID_H) == (float(DIAGRAM["gridWidth"]), float(DIAGRAM["gridHeight"]))


@pytest.mark.parametrize("spec", EXAMPLES, ids=lambda s: s["id"])
def test_a_free_body_diagram_a_cycle_a_venn_a_triangle_and_a_graph_are_drawable(spec):
    assert diagram_problems(body(spec)) == []
    assert board_problems(item(spec), spec["id"]) == []


def test_any_other_kind_is_stored_without_a_diagrams_fields():
    """A plan with no figure is written exactly as before the kind existed."""
    note = BoardItem(id="t1c1b1", kind="note", text="F = ma").model_dump(by_alias=True)
    assert not {"shapes", "connectors", "labels", "axes"} & set(note)
    stored = item(FREE_BODY).model_dump(by_alias=True)
    assert stored["shapes"] == FREE_BODY["shapes"] and stored["axes"] is None
    assert BoardItem.model_validate(stored) == item(FREE_BODY)


# -- validation: physical limits only --------------------------------------------------


def broken(change) -> list[str]:
    spec = copy.deepcopy(FREE_BODY)
    change(spec)
    return diagram_problems(body(spec))


def test_a_connector_must_name_a_shape_the_diagram_has():
    problems = broken(lambda s: s["connectors"].append({"from": "box", "to": "ice"}))
    assert any("'ice'" in p and "does not have" in p for p in problems)


def test_a_shape_off_the_grid_is_refused():
    problems = broken(lambda s: s["shapes"][0].update(x=GRID_W - 2))
    assert any("outside the grid" in p for p in problems)


def test_a_point_off_the_grid_is_refused():
    problems = broken(lambda s: s["connectors"].append({"from": [5, 5], "to": [5, GRID_H + 1]}))
    assert any("off the grid" in p for p in problems)


def test_a_force_arrow_that_runs_off_the_grid_is_refused():
    problems = broken(lambda s: s["connectors"][0].update(length=GRID_H))
    assert any("runs off the grid" in p for p in problems)


def test_a_label_longer_than_the_cap_is_refused():
    long = "w" * (int(DIAGRAM["maxLabelChars"]) + 1)
    problems = broken(lambda s: s["shapes"][0].update(label=long))
    assert any("longer than" in p for p in problems)


def test_element_counts_are_capped():
    extra = [{"id": f"d{i}", "shape": "dot", "x": 5 + i, "y": 5} for i in
             range(int(DIAGRAM["maxShapes"]) + 1)]
    problems = broken(lambda s: s.update(shapes=extra, connectors=[]))
    assert any(f"at most {DIAGRAM['maxShapes']} shapes" in p for p in problems)
    links = [{"from": [5, 5], "to": [9, 9]}] * (int(DIAGRAM["maxConnectors"]) + 1)
    assert any("connectors" in p for p in broken(lambda s: s.update(connectors=links)))


def test_unknown_shapes_and_touching_ends_are_refused():
    assert any("shape must be one of" in p
               for p in broken(lambda s: s["shapes"][0].update(shape="star")))
    touching = {
        "shapes": [{"id": "a", "shape": "rect", "x": 40, "y": 30, "w": 20, "h": 10},
                   {"id": "b", "shape": "rect", "x": 60, "y": 30, "w": 20, "h": 10}],
        "connectors": [{"from": "a", "to": "b"}],
    }
    assert any("touch" in p for p in diagram_problems(touching))


def test_axes_hold_their_plots_inside_their_ranges():
    spec = copy.deepcopy(GRAPH)
    spec["axes"]["plots"][0]["points"].append([12, 4])
    assert any("outside xRange" in p for p in diagram_problems(body(spec)))
    assert diagram_problems({"shapes": [], "connectors": []}) == [
        "a diagram needs at least one shape, connector, label or axes"
    ]


def test_a_malformed_figure_is_a_board_problem_never_a_parse_error():
    """The body is read loosely, so one bad figure is sent back to its author and then
    dropped, and never costs the point it is on."""
    board = BoardItem.model_validate(
        {"id": "t1c1b1", "kind": "diagram", "shapes": [{"shape": 7}], "connectors": ["x"],
         "axes": "none"}
    )
    problems = board_problems(board, "t1c1b1")
    assert problems and all(p.startswith("t1c1b1:") for p in problems)
    assert board.parts() == 0


# -- pieces ------------------------------------------------------------------------------


def test_pieces_go_shapes_then_connectors_then_labels():
    assert diagram_pieces(body(FREE_BODY)) == [
        "box, 5 kg", "weight W = mg", "normal force N", "push F", "friction f",
    ]
    assert diagram_pieces(body(VENN)) == ["mammals", "can fly", "bats", "dogs", "eagles"]
    # A shape named only by its corners is its corners.
    assert diagram_pieces(body(TRIANGLE)) == ["A B C"]


def test_an_unlabelled_connector_goes_up_with_the_later_shape_it_joins():
    parts, _ = laid(CYCLE)
    assert len(parts) == 5  # the title, then one part per circle
    arrows = [[c for c in part if c["op"] == "arrow"] for part in parts]
    # e->c with condensation (2), c->p with precipitation (3), p->r and r->e with
    # collection (4); evaporation (1) has none of its own.
    assert [len(a) for a in arrows] == [0, 0, 1, 1, 2]


def test_each_piece_is_its_stroke_then_its_words():
    parts, _ = laid(FREE_BODY)
    assert [c["op"] for c in parts[0]] == ["text"]  # the title alone
    for part in parts[1:]:
        assert part[0]["op"] in ("polyline", "arrow", "ellipse")
        assert part[-1]["op"] == "text"


def test_axes_go_up_with_the_title_and_each_plot_is_a_piece():
    parts, _ = laid(GRAPH)
    first = parts[0]
    assert sum(1 for c in first if c["op"] == "arrow") == 2  # the two axes
    texts = {c["text"] for c in first if c["op"] == "text"}
    assert {"time t (s)", "speed v (m/s)", "5", "10", "20"} <= texts
    assert [c["op"] for c in parts[1]] == ["polyline", "text"]


# -- layout ------------------------------------------------------------------------------


@pytest.mark.parametrize("spec", EXAMPLES, ids=lambda s: s["id"])
def test_layout_uses_the_board_ops_and_stays_in_its_frame(spec):
    top = 300.0
    parts, height = laid(spec, top)
    commands = [c for part in parts for c in part]
    assert {c["op"] for c in commands} <= set(ENUMS["drawOp"])
    for command in commands:
        if command["op"] == "text":
            x0, y0, x1, y1 = text_box(command)
            xs, ys = [x0, x1], [y0, y1]
        elif command["op"] == "arrow":
            xs, ys = [command["x1"], command["x2"]], [command["y1"], command["y2"]]
        elif "points" in command:
            xs = [p["x"] for p in command["points"]]
            ys = [p["y"] for p in command["points"]]
        else:
            xs = [command["x"], command["x"] + command["w"]]
            ys = [command["y"], command["y"] + command["h"]]
        assert 0 <= min(xs) and max(xs) <= BOARD_W, command
        assert top <= min(ys) and max(ys) <= top + height, command


@pytest.mark.parametrize("spec", EXAMPLES, ids=lambda s: s["id"])
def test_no_label_crosses_a_stroke_or_another_label(spec):
    parts, _ = laid(spec)
    commands = [c for part in parts[1:] for c in part] + [
        c for c in parts[0] if c["op"] != "text" or c["fontSize"] < 30
    ]
    texts = [c for c in commands if c["op"] == "text"]
    strokes = [seg for c in commands for seg in segments_of(c)]
    for text in texts:
        box = text_box(text)
        assert not any(crosses(box, a, b) for a, b in strokes), text["text"]
    for i, one in enumerate(texts):
        a = text_box(one)
        for other in texts[i + 1:]:
            b = text_box(other)
            assert not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]), (
                one["text"], other["text"])


def test_a_label_that_fits_is_written_inside_its_shape():
    parts, _ = laid(FREE_BODY)
    outline, label = parts[1][0], parts[1][1]
    xs = [p["x"] for p in outline["points"]]
    ys = [p["y"] for p in outline["points"]]
    x0, y0, x1, y1 = text_box(label)
    assert min(xs) < x0 and x1 < max(xs) and min(ys) < y0 and y1 < max(ys)


def test_force_arrows_leave_the_shape_and_point_the_way_they_say():
    parts, _ = laid(FREE_BODY)
    box = parts[1][0]
    xs = [p["x"] for p in box["points"]]
    ys = [p["y"] for p in box["points"]]
    down, up, right, left = (part[0] for part in parts[2:])
    assert down["y1"] > max(ys) and down["y2"] > down["y1"] and down["x1"] == down["x2"]
    assert up["y1"] < min(ys) and up["y2"] < up["y1"]
    assert right["x1"] > max(xs) and right["x2"] > right["x1"]
    assert left["x1"] < min(xs) and left["x2"] < left["x1"]


def test_a_plain_line_is_a_polyline_and_a_connector_and_its_reverse_stay_apart():
    spec = {
        "shapes": [{"id": "a", "shape": "rect", "x": 25, "y": 30, "w": 16, "h": 10, "label": "A"},
                   {"id": "b", "shape": "rect", "x": 75, "y": 30, "w": 16, "h": 10, "label": "B"}],
        "connectors": [{"from": "a", "to": "b", "label": "forward"},
                       {"from": "b", "to": "a", "label": "back"},
                       {"from": [10, 55], "to": [90, 55], "arrow": False}],
    }
    parts = split_parts(render_board_tagged("diagram", Frame(0, 0, BOARD_W, 600), **spec))
    commands = [c for part in parts for c in part]
    arrows = [c for c in commands if c["op"] == "arrow"]
    assert len(arrows) == 2 and arrows[0]["y1"] != arrows[1]["y1"]
    assert any(c["op"] == "polyline" and len(c["points"]) == 2 for c in commands)


def test_the_frame_is_as_tall_as_the_figure_needs():
    flat = {"shapes": [{"id": "a", "shape": "rect", "x": 50, "y": 30, "w": 30, "h": 6,
                        "label": "a thin bar"}]}
    assert diagram_height("diagram", flat) < diagram_height("diagram", body(CYCLE))
    assert diagram_height("diagram", body(CYCLE)) <= float(CANVAS["boardHeight"])


# -- the board item, the continuous board and the pen --------------------------------------


def test_a_board_item_reveals_its_figure_piece_by_piece():
    board = item(FREE_BODY)
    assert board.parts() == board.pieces() == 5
    assert board.piece_index("2") == 2 and board.piece_index("6") is None
    assert board.piece_phrase(2) == "weight W = mg"
    assert board.summary().startswith('diagram "Forces on a pushed box": box, 5 kg | weight')
    assert "friction f" in board.texts()
    assert owed_phrases(board)[:2] == ["Forces on a pushed box", "box, 5 kg"]
    # The words its writer highlights may be any of its labels.
    lit = item({**FREE_BODY, "highlight": "mg"})
    assert {"kind": "highlight", "text": "mg"} in lit.marks()


def test_the_continuous_board_draws_a_figure_part_by_part_and_the_pen_finds_its_labels():
    class Publisher:
        def __init__(self):
            self.calls = []

        async def publish_board(self, commands, *, replace):
            self.calls.append(commands)

    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        board = item(FREE_BODY)
        await document.diagram("diagram", marks=board.marks(), part=0, **board.spec())
        await document.diagram("diagram", marks=board.marks(), part=2, **board.spec())
        assert [c["text"] for c in publisher.calls[0]] == ["Forces on a pushed box"]
        assert [c["op"] for c in publisher.calls[1]] == ["arrow", "text"]
        assert publisher.calls[1][1]["text"] == "weight W = mg"
        await document.diagram("diagram", marks=board.marks(), **board.spec())
        rest = publisher.calls[2]
        assert sum(1 for c in rest if c["op"] == "arrow") == 3  # the three not yet drawn
        # The tutor's pen finds a diagram's label like any written line.
        assert await document.mark("circle", "push F")
        assert await document.mark("highlight", "mg")

    asyncio.run(run())


def test_a_part_goes_up_with_the_sentence_that_names_it():
    board = item(FREE_BODY)
    writer = RowWriter(lambda ident: board if ident == board.id else None)
    writer.feed("[[t1c1b2]] Here are the forces on our box.")
    said = writer.feed("Its weight W pulls down, and W equals mg.")
    assert said.startswith("[[t1c1b2.2]] ")


# -- the cards ----------------------------------------------------------------------------


def test_the_card_lists_each_part_with_its_token():
    line = _board_line(item(FREE_BODY))
    assert "[[t1c1b2]] then ONE sentence" in line
    assert '[[t1c1b2.1]] "box, 5 kg" | [[t1c1b2.2]] "weight W = mg"' in line
    later = _board_line(item(FREE_BODY), frozenset({"t1c1b2", "t1c1b2.1", "t1c1b2.2"}))
    assert "already on the board" in later
    assert "[[t1c1b2.2]]" not in later and "[[t1c1b2.3]]" in later
    untitled = _board_line(item(VENN))
    assert untitled.startswith("  It has no title, so [[t2c1b1]] is not written")
    spec = _board_items(item(FREE_BODY))
    assert spec.startswith('[[t1c1b2]] "Forces on a pushed box", then the figure')
    assert '[[t1c1b2.5]] "friction f"' in spec
    whole = _board_whole(item(FREE_BODY))
    assert whole.startswith('[[t1c1b2]] "Forces on a pushed box": a figure of box, 5 kg |')


def test_the_tutor_is_told_diagrams_go_up_piece_by_piece_and_their_labels_take_the_pen():
    assert "A list, flow, table, group or diagram goes up piece by piece" in TUTOR_SYSTEM
    assert "each labelled part of a diagram" in TUTOR_SYSTEM
    assert "the label of a diagram's part you point at" in TUTOR_SYSTEM


# -- the compiler ------------------------------------------------------------------------

NEWTON_PAGE = """## Newton's second law
- The net force on a body equals its mass times its acceleration: F = ma.
- A box of mass 5 kg is pushed across the floor with a force F of 20 N.
- Its weight W = mg acts down and the normal force N acts up.
"""
#: P1 heading, P2 the law, P3 the pushed box, P4 the weight and the normal force.
FIGURE = "the box with its weight, the normal force and the push"


def newton_source():
    return from_sources([{"id": "page-1", "text": NEWTON_PAGE}], title="Newton", locale="en")


def newton_plan(figure: str = FIGURE) -> dict:
    return plan_reply(
        [("P1", "P1", "skip", []), ("P2", "P4", "in_depth", ["t1"])],
        [plan_entry("t1", ["P2-P4"], capability="Apply F = ma to a pushed box",
                    evidence="Works out the net force on a body from its mass and "
                             "acceleration", figure=figure)],
        title="Newton's second law", goal="Apply F = ma",
    )


NEWTON_CHECK = intent(
    "They work out the net force on a body of their own from its mass and acceleration.",
    "apply", [("Multiplies the mass by the acceleration to get the net force", ["P2"])],
    uses="learner",
)


def newton_author(*board: dict) -> dict:
    return author(
        [chunk("c1", [point("The net force on a body is its mass times its acceleration.",
                            ["P2"], {"kind": "note", "text": "F = ma"}),
                      point("The pushed box has its weight down, the normal force up and the "
                            "push forward.", ["P3", "P4"], *board)],
               check=NEWTON_CHECK)],
        target_check=NEWTON_CHECK,
    )


def figure_spec(**changes) -> dict:
    spec = {k: v for k, v in copy.deepcopy(FREE_BODY).items() if k != "id"}
    spec["connectors"] = [
        {"from": "box", "direction": "down", "length": 14, "label": "weight W = mg"},
        {"from": "box", "direction": "up", "length": 14, "label": "normal force N"},
        {"from": "box", "direction": "right", "length": 20, "label": "push F = 20 N"},
    ]
    return {**spec, **changes}


def newton_compiler(*authors: dict) -> ScriptedCompiler:
    return ScriptedCompiler(newton_source(), plan=newton_plan(),
                            authors={"t1": list(authors)})


def diagrams(plan) -> list[BoardItem]:
    return [item for item in plan.board_items().values() if item.kind == "diagram"]


def test_the_plan_decides_each_targets_figure():
    assert '"figure": ""' in PLAN_SYSTEM
    assert "THE TARGET'S FIGURE" in PLAN_SYSTEM
    assert planned_figure({"figure": "  the box   and its forces "}) == "the box and its forces"
    assert planned_figure({"figure": None}) == planned_figure({}) == ""


def test_the_author_is_taught_the_diagram_with_numbers_from_limits():
    assert DIAGRAM_RULES.startswith("DIAGRAMS.")
    assert f"x from 0 at the left to {DIAGRAM['gridWidth']}" in DIAGRAM_RULES
    assert ", ".join(ENUMS["diagramShape"]) in DIAGRAM_RULES
    assert ", ".join(ENUMS["diagramDirection"]) in DIAGRAM_RULES
    assert not re.findall(r"\{(?:grid\w+|max\w+|shapes|labelAt|directions)\}", DIAGRAM_RULES)
    assert diagram_texts(body(GRAPH))[-3:] == ["0", "10", "20"]


def test_a_planned_figure_reaches_its_author_and_is_drawn():
    model = newton_compiler(newton_author(figure_spec()))
    plan = compiled(model)
    [system] = {system for stage, system, _ in model.calls if stage == "author"}
    assert "DIAGRAMS." in system
    assert f"FIGURE PLANNED FOR THIS TARGET, decided for the whole lesson: {FIGURE}." in (
        model.messages("author")[0])
    [figure] = diagrams(plan)
    assert figure.id == "t1c1b2" and figure.piece_phrase(4) == "push F = 20 N"
    assert not [w for w in plan.warnings if "FIGURE PLANNED" in w]


def test_every_figure_the_author_is_shown_is_one_the_board_draws():
    shown = DIAGRAM_RULES[DIAGRAM_RULES.index("Five examples"):]
    decoder = json.JSONDecoder()
    figures, at = [], 0
    while (at := shown.find('{"kind": "diagram"', at)) >= 0:
        figure, at = decoder.raw_decode(shown, at)
        figures.append(figure)
    assert len(figures) == 5
    for n, figure in enumerate(figures):
        assert board_problems(BoardItem.model_validate({"id": f"x{n}", **figure}), "x") == []


def test_a_lesson_with_no_figure_is_never_taught_the_diagram():
    model = articles_compiler()
    compiled(model)
    assert all("DIAGRAMS." not in system for stage, system, _ in model.calls)
    assert _figure_listing({"figure": ""}) == "" and _figure_listing({}) == ""


def test_a_planned_figure_left_out_is_asked_for_once_more():
    model = newton_compiler(newton_author(), newton_author(figure_spec()))
    plan = compiled(model)
    repairs = [m for m in model.messages("author") if "FIGURE PLANNED says" in m]
    assert repairs and f"draw {FIGURE!r} as one \"diagram\" board item" in repairs[0]
    assert len(diagrams(plan)) == 1


def test_a_planned_figure_never_drawn_is_a_warning_and_the_target_is_still_taught():
    plan = compiled(newton_compiler(newton_author()))
    assert diagrams(plan) == []
    assert any("FIGURE PLANNED says" in w and "taught without it" in w for w in plan.warnings)
    assert plan.targets[0].chunks


def test_a_figure_that_writes_a_number_the_document_does_not_give_is_sent_back_then_dropped():
    invented = figure_spec()
    invented["connectors"][2]["label"] = "push F = 35 N"
    model = newton_compiler(newton_author(invented))
    plan = compiled(model)
    assert any("35" in m for m in model.messages("author")[1:])
    assert diagrams(plan) == []
    assert any("board t1c1b2 dropped" in w for w in plan.warnings)
    assert invented_numbers(" ".join(item({**invented, "id": "x"}).texts()),
                            document_numbers(newton_source())) == ["35"]


def test_a_figure_the_board_cannot_draw_is_sent_back_then_dropped():
    undrawable = figure_spec()
    undrawable["connectors"].append({"from": "box", "to": "ice"})
    model = newton_compiler(newton_author(undrawable))
    plan = compiled(model)
    assert any("'ice'" in m for m in model.messages("author")[1:])
    assert diagrams(plan) == []


def test_targets_joined_to_fit_keep_both_figures():
    first = plan_entry("t1", ["P2"], figure="the box and its forces")
    second = plan_entry("t2", ["P3"], figure="")
    third = plan_entry("t3", ["P4"], figure="the cycle")
    assert _joined(first, second)["figure"] == "the box and its forces"
    assert _joined(first, third)["figure"] == "the box and its forces; the cycle"


def test_a_figure_check_reads_the_stored_target():
    target = {"id": "t1", "chunks": [{"points": [{"board": [{"kind": "note"}]}]}]}
    assert _figure_problems(target, {"figure": FIGURE}) == [
        f"target t1: FIGURE PLANNED says draw {FIGURE!r} as one \"diagram\" board item; "
        "no point's board has one"
    ]
    target["chunks"][0]["points"][0]["board"].append({"kind": "diagram"})
    assert _figure_problems(target, {"figure": FIGURE}) == []
    assert _figure_problems({"id": "t1", "chunks": []}, {"figure": ""}) == []
    assert ARTICLES_AUTHOR  # the articles lesson draws no figure (above)
