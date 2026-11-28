import asyncio
from types import SimpleNamespace

import pytest

from support import FakeParticipant
from tutor_agent.board import (
    BOARD_H,
    BOARD_KINDS,
    BOARD_W,
    BoardSpecError,
    render_bar_chart,
    render_board,
    render_flow,
    render_handwriting,
    render_key_points,
    render_line_chart,
    render_semantic_annotation,
    render_table,
)
from tutor_agent.limits import CANVAS, ENUMS
from tutor_agent.publish import EnvelopePublisher

DRAW_OPS = set(ENUMS["drawOp"])


def _extent(command: dict) -> list[tuple[float, float]]:
    if "points" in command:
        return [(p["x"], p["y"]) for p in command["points"]]
    if "x1" in command:
        return [(command["x1"], command["y1"]), (command["x2"], command["y2"])]
    x, y = command["x"], command["y"]
    return [(x, y), (x + command.get("w", 0), y + command.get("h", 0))]


def _assert_drawable(commands: list[dict]) -> None:
    assert commands, "a board must draw something"
    assert len(commands) <= CANVAS["maxCommandsPerBatch"]
    for command in commands:
        assert command["op"] in DRAW_OPS
        if "text" in command:
            assert 0 < len(command["text"]) <= CANVAS["maxTextLength"]
        for x, y in _extent(command):
            assert -1 <= x <= BOARD_W + 1, command
            assert -1 <= y <= BOARD_H + 1, command


def test_board_kinds_come_from_limits() -> None:
    assert BOARD_KINDS == tuple(ENUMS["boardKind"])


def test_bar_chart_draws_one_bar_per_label_per_series_within_the_board() -> None:
    commands = render_bar_chart(
        "Hours online",
        ["16-24", "25-34", "35-44"],
        ["2020", "2025"],
        [[28, 24, 18], [34, 30, 25]],
        unit="hours per week",
    )
    _assert_drawable(commands)
    bars = [c for c in commands if c["op"] == "rect" and c.get("fill") and c["h"] > 22]
    assert len(bars) == 6
    tallest = max(bars, key=lambda c: c["h"])
    assert tallest["h"] > 0 and tallest["y"] >= 130
    labels = {c["text"] for c in commands if c["op"] == "text"}
    assert {"Hours online", "16-24", "34", "2020", "2025"} <= labels


def test_line_chart_draws_one_polyline_per_series() -> None:
    commands = render_line_chart("Trend", ["2020", "2025"], ["16-24"], [[28, 34]])
    _assert_drawable(commands)
    lines = [c for c in commands if c["op"] == "polyline" and c.get("size") == 4]
    assert len(lines) == 1 and len(lines[0]["points"]) == 2


def test_table_key_points_and_flow_render() -> None:
    _assert_drawable(
        render_table("Change", ["Verb", "Noun"], [["rose", "a rise"], ["fell", "a fall"]])
    )
    _assert_drawable(render_key_points("Overview", ["Highest group", "Direction", "Gap"]))
    flow = render_flow("Shape", ["Paraphrase", "Overview", "Detail 1", "Detail 2"])
    _assert_drawable(flow)
    assert sum(1 for c in flow if c["op"] == "arrow") == 3


def test_grounded_image_renders_as_scoped_asset_not_a_url() -> None:
    commands = render_board(
        "image",
        title="Source diagram",
        asset_id="11111111-1111-4111-8111-111111111111",
        alt="A labelled process",
    )
    _assert_drawable(commands)
    image = next(command for command in commands if command["op"] == "image")
    assert image["assetId"] == "11111111-1111-4111-8111-111111111111"
    assert image["alt"] == "A labelled process"
    assert "url" not in image and "src" not in image


@pytest.mark.parametrize(
    ("kind", "spec"),
    [
        ("bar_chart", {"labels": ["a"], "series_names": ["s"], "values": [[1, 2]]}),
        ("bar_chart", {"labels": [], "series_names": ["s"], "values": [[1]]}),
        ("bar_chart", {"labels": ["a"], "series_names": ["s"], "values": [["x"]]}),
        ("line_chart", {"labels": ["a"], "series_names": ["s"], "values": [[1]]}),
        ("table", {"headers": ["a", "b"], "rows": [["only one"]]}),
        ("key_points", {"lines": []}),
        ("flow", {"steps": [str(i) for i in range(9)]}),
        ("image", {}),
        ("pie_chart", {}),
    ],
)
def test_invalid_specs_are_rejected_not_half_drawn(kind: str, spec: dict) -> None:
    with pytest.raises(BoardSpecError):
        render_board(kind, title="t", **spec)


def _texts(commands: list[dict]) -> list[str]:
    return [c["text"] for c in commands if c.get("op") == "text"]


def test_key_points_wrap_a_long_point_instead_of_cutting_it() -> None:
    point = (
        "IELTS listening includes diagrams and flowcharts to test your ability to follow "
        "visual information while you listen"
    )
    texts = _texts(render_key_points("IELTS listening key visuals", [point, "Short one"]))
    assert texts[0] == "IELTS listening key visuals"
    assert " ".join(texts[1:-1]) == point
    assert len(texts) > 3
    assert texts[-1] == "Short one"
    assert not any("…" in text for text in texts)
    assert all(len(text) <= CANVAS["maxTextLength"] for text in texts)


def test_a_point_too_long_for_its_panel_is_rejected_not_cut() -> None:
    with pytest.raises(BoardSpecError):
        render_key_points("t", ["word " * CANVAS["maxTextLength"]])


def test_flow_labels_wrap_inside_their_boxes() -> None:
    steps = ["Read the instructions and note the word limit", "Look at the diagram", "Predict"]
    texts = _texts(render_flow("Plan", steps))
    assert "Read the instructions and note the word limit" in " ".join(texts)
    assert not any("…" in text for text in texts)


def test_publish_board_sync_tag_then_batches_and_erases_the_previous_board() -> None:
    participant = FakeParticipant()
    publisher = EnvelopePublisher(
        SimpleNamespace(local_participant=participant), "11111111-1111-1111-1111-111111111111"
    )
    many = [
        {"op": "text", "x": 1, "y": 1, "text": str(i)}
        for i in range(CANVAS["maxCommandsPerBatch"] + 5)
    ]

    async def exercise() -> None:
        await publisher.publish_board(render_key_points("first", ["a", "b"]))
        await publisher.publish_board(many)

    asyncio.run(exercise())

    kinds = [body["kind"] for _, body in participant.sent]
    assert kinds[0] == "AUDIO_SYNC_TAG" and kinds[1] == "STROKE_BATCH"
    assert participant.sent[0][1]["durationUs"] == "0"
    assert "wordBoundaries" not in participant.sent[0][1]
    first_batch = participant.sent[1][1]
    assert all(c["op"] != "erase" for c in first_batch["commands"])
    second_tag_index = kinds.index("AUDIO_SYNC_TAG", 1)
    second_batches = [body for _, body in participant.sent[second_tag_index + 1 :]]
    assert len(second_batches) == 2
    erase = second_batches[0]["commands"][0]
    assert erase["op"] == "erase"
    assert erase["shapeIds"] == [
        f"tutor_{first_batch['batchId']}_{i}" for i in range(len(first_batch["commands"]))
    ]
    assert all(len(b["commands"]) <= CANVAS["maxCommandsPerBatch"] for b in second_batches)
    assert second_batches[0]["audioSegmentId"] == second_batches[1]["audioSegmentId"]
    assert [b["sequence"] for b in second_batches] == [1, 2]


def test_semantic_pen_renderers_are_deterministic_and_use_existing_ops() -> None:
    first = render_handwriting("Fix 2")
    assert first == render_handwriting("Fix 2")
    assert first and {command["op"] for command in first} == {"freehand"}
    assert all(command["points"] for command in first)

    annotation = render_semantic_annotation("middle", "retry")
    assert annotation[0]["op"] == "highlight"
    assert annotation[1]["op"] == "polyline"
    assert {command["op"] for command in annotation[2:]} == {"freehand"}

    with pytest.raises(BoardSpecError, match="region must be one of"):
        render_semantic_annotation("somewhere")


def test_writing_area_fits_the_documented_maxima() -> None:
    from tutor_agent.board import WRITING, render_board

    _assert_drawable(
        render_board("table", WRITING, title="T", headers=["a", "b"], rows=[["1", "2"]] * 5)
    )
    _assert_drawable(render_board("key_points", WRITING, title="K", lines=["x"] * 6))
    _assert_drawable(render_board("flow", WRITING, title="F", steps=["s"] * 6))
    _assert_drawable(
        render_board(
            "line_chart",
            WRITING,
            title="L",
            labels=["a", "b", "c"],
            series_names=["s"],
            values=[[1, 2, 3]],
        )
    )
    with pytest.raises(BoardSpecError):
        render_board("table", WRITING, title="T", headers=["a"], rows=[["1"]] * 8)


def test_a_squeezed_table_keeps_every_line_inside_its_row() -> None:
    from tutor_agent.board import BOARD_W, TABLE_SIZES, Frame, render_table, table_height

    rows = [["a long cell that wraps onto three lines in this narrow column", "short"]] * 4
    width = BOARD_W * 0.5
    needed = table_height("T", ["A", "B"], rows, width)
    commands = render_table("T", ["A", "B"], rows, Frame(0, 0, width, needed * 0.7))
    _assert_drawable(commands)
    texts = [c for c in commands if c["op"] == "text" and c["_part"] > 0]
    assert texts and all(c["fontSize"] in TABLE_SIZES for c in texts)
    # The grid is part 0 (the box goes up first); each cell's words are their own part,
    # so a cell's rect is found by where it is, not by its part.
    rects = [c for c in commands if c["op"] == "rect"]
    assert all(c["_part"] == 0 for c in rects)
    for line in texts:
        rect = next(
            c for c in rects
            if c["x"] <= line["x"] < c["x"] + c["w"] and c["y"] <= line["y"] <= c["y"] + c["h"]
        )
        assert rect["y"] <= line["y"] - line["fontSize"] * 0.75
        assert line["y"] + line["fontSize"] * 0.25 <= rect["y"] + rect["h"]
    with pytest.raises(BoardSpecError):
        render_table("T", ["A", "B"], rows, Frame(0, 0, width, needed * 0.3))


def test_panels_compose_without_overlap_and_keep_fonts_readable() -> None:
    from tutor_agent.board import compose_board, panel_frames

    frames = panel_frames(["bar_chart", "key_points"])
    assert frames[0].y == 0 and frames[1].y == frames[0].h  # chart on top, notes under it
    frames = panel_frames(["key_points", "key_points"])
    assert frames[0].x == 0 and frames[1].x == frames[0].w  # text panels side by side

    chart = {
        "title": "Hours",
        "labels": ["a", "b", "c"],
        "series_names": ["2020", "2025"],
        "values": [[1, 2, 3], [2, 3, 4]],
        "unit": "h",
    }
    points = {"title": "Questions", "lines": ["Which is highest?", "Direction of change?"]}
    commands = compose_board([("bar_chart", chart), ("key_points", points)])
    _assert_drawable(commands)
    fonts = {c["fontSize"] for c in commands if c.get("op") == "text"}
    assert min(fonts) >= 16
    four = compose_board([("key_points", points)] * 4)
    _assert_drawable(four)
    with pytest.raises(BoardSpecError):
        compose_board([("key_points", points)] * 5)
