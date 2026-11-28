"""TCY #23 live: the tutor rings a feature inside a chart on the board by the name its card
lists (``[[ring: name]]``), a silent mark drawn as the words after it are heard, and only
when those words are about that feature; an unknown name, or a chart that is not up, draws
nothing and is logged. The ring lands in the picture where the browser draws it. The cards
list a chart's features only where the tutor talks the picture through, never where a
question works on it, and never for a diagram, a map, a process or a photo."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from support import BRAIN, _lines, picture_plan
from tutor_agent.chart_rings import (
    NOT_ABOUT_IT,
    picture_area,
    ring_stroke,
    ring_words,
    rings_unsaid,
)
from tutor_agent.continuous_board import PEN, ContinuousBoard
from tutor_agent.ink_markers import INK_WRITE, MarkerScanner, voiced
from tutor_agent.lesson.blueprint import ChartLayout, Media
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.prompts import (
    TUTOR_SYSTEM,
    _example_lines,
    _media_lines,
    ring_line,
    task_demo_card,
    task_model_card,
)
from tutor_agent.limits import CANVAS
from tutor_agent.speech_markers import SpeechMarkerTimeline

ASSET = "asset-1"
CHART = ChartLayout(kind="bar", width=600, height=400, features=[
    {"name": "Canada Rail", "part": "bar", "box": (0.17, 0.2, 0.23, 0.82),
     "category": "Canada", "series": "Rail"},
    {"name": "Rail key", "part": "key", "box": (0.33, 0.91, 0.36, 0.95), "series": "Rail"},
])


def _chart_plan() -> Any:
    plan = picture_plan()
    plan.media = [
        item.model_copy(update={"chart": CHART}) if item.id == "M1" else item
        for item in plan.media
    ]
    return plan


class _Publisher:
    session_id = "test"

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def publish_board(self, commands, *, replace=False):
        self.sent.extend(commands)
        return "seg-1"


def _live() -> tuple[LiveLesson, _Publisher]:
    publisher = _Publisher()
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=ContinuousBoard(publisher),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    live = LiveLesson(
        _chart_plan(), state=state, learner_name="Asha", session_seconds=None,
        start_reply=nothing, schedule=lambda coro: coro.close(), session_id="test",
        on_complete=nothing, known=[],
    )
    live.current = live.engine.opening()
    return live, publisher


def _rings(publisher: _Publisher) -> list[dict[str, Any]]:
    return [c for c in publisher.sent if c.get("op") == "ellipse"]


def test_a_ring_is_drawn_inside_the_chart_on_the_board_by_the_name_the_card_listed(caplog):
    live, publisher = _live()

    async def run() -> None:
        await live.state.document.diagram("image", title="", asset_id=ASSET, alt="Trips")
        await live.board_token("ring: canada rail")
        await live.board_token("ring: Canada Rail")  # the same feature again draws nothing

    caplog.set_level(logging.INFO, logger=BRAIN)
    asyncio.run(run())
    picture = next(c for c in publisher.sent if c.get("op") == "image")
    [ring] = _rings(publisher)
    assert picture["x"] <= ring["x"] and ring["x"] + ring["w"] <= picture["x"] + picture["w"]
    assert picture["y"] <= ring["y"] and ring["y"] + ring["h"] <= picture["y"] + picture["h"]
    pens = _lines(caplog, "pen")
    assert pens and pens[0]["tool"] == "ring" and pens[0]["placed"] == "yes"


def test_an_unknown_name_or_a_chart_not_up_draws_nothing_and_says_why(caplog):
    live, publisher = _live()

    async def run() -> None:
        await live.board_token("ring: Canada Rail")  # the chart is not on the board yet
        await live.state.document.diagram("image", title="", asset_id=ASSET, alt="Trips")
        await live.board_token("ring: the tallest bar")

    caplog.set_level(logging.INFO)
    asyncio.run(run())
    assert _rings(publisher) == []
    reasons = [line.get("reason") for line in _lines(caplog, "pen")]
    assert reasons == [
        "no chart picture is on the board",
        "no chart on the board has a feature of that name",
    ]
    assert sum("board ring not placed" in r.getMessage() for r in caplog.records) == 2


def test_a_ring_before_words_about_another_feature_never_reaches_the_board(caplog):
    live, _publisher = _live()
    caplog.set_level(logging.INFO, logger=BRAIN)
    text = (
        "Rail leads everywhere. [[ring: Canada Rail]] Road is the second choice in Canada. "
        "[[ring: Canada Rail]] Canada's rail bar is the tallest."
    )
    kept = live._rings_said(text)
    assert kept == (
        "Rail leads everywhere.  Road is the second choice in Canada. "
        "[[ring: Canada Rail]] Canada's rail bar is the tallest."
    )
    [line] = _lines(caplog, "ring_unsaid")
    assert line["name"] == "Canada Rail"


# -- the cards ---------------------------------------------------------------------------


def test_the_card_lists_a_charts_features_and_never_a_diagrams():
    chart = Media(id="M1", kind="image", assetId=ASSET, about="A bar chart of trips.",
                  chart=CHART)
    diagram = Media(id="M2", kind="image", assetId="a2", about="A process diagram.")
    unseen = Media(id="M3", kind="image", assetId="a3", about="", chart=CHART)
    line = ring_line((chart,))
    assert "Canada Rail (bar); Rail key (key)" in line and "[[ring: its name]]" in line
    assert ring_line((diagram,)) == ""
    # A picture the tutor has not seen (its description dropped) is never ringed.
    assert ring_line((unseen,)) == ""
    # A picture the question works on is the learner's to find: no rings on that card.
    assert any("Canada Rail" in text for text in _media_lines((chart,)))
    assert not any("Canada Rail" in text for text in _media_lines((chart,), asked_on=True))


def test_a_chart_talked_through_as_an_example_offers_its_rings():
    chart = Media(id="M1", kind="image", assetId=ASSET, about="A bar chart of trips.",
                  chart=CHART)
    example = SimpleNamespace(id="s1x1", kind="picture", media=["M1"], use="Rail leads.")
    for pointed in (False, True):
        lines = _example_lines(example, (chart,), pointed=pointed)
        assert any("Canada Rail (bar)" in text for text in lines)


def test_the_worked_example_and_the_model_answer_walk_through_offer_a_charts_rings():
    plan = _chart_plan()
    target = plan.targets[0]
    task = SimpleNamespace(
        instruction="Describe the image.", procedure="", items=[], heading="Worked example",
        role="worked", id="t1",
    )
    chart = plan.media_by_id()["M1"]
    demo = task_demo_card(target, task, media=(chart,))
    assert "Canada Rail (bar)" in demo
    model = task_model_card(target, task, item=0, media=(chart,))
    assert "Canada Rail (bar)" in model and "still up on the board" in model
    assert "Canada Rail" not in task_model_card(target, task, item=0)


def test_the_tutor_is_taught_the_ring_and_where_it_never_goes():
    assert "[[ring: a feature's name]]" in TUTOR_SYSTEM
    assert "a diagram, a map, a process, a photo" in TUTOR_SYSTEM


# -- the guard on what a ring is drawn with ---------------------------------------------


def test_a_ring_is_drawn_only_with_words_about_the_feature_it_names():
    """12 Nov 2026, the worked Describe Image example sampled on the session's model:
    "[[ring: Northern Ireland Camping]] In contrast, caravan use was highest there" rang the
    camping bar over words about caravans. A ring whose sentence, after the mark, does not
    say what tells its feature from its neighbours is not drawn; the mark is silent, so
    nothing said changes."""
    features = {
        "northern ireland camping": SimpleNamespace(
            name="Northern Ireland Camping", part="bar", category="Northern Ireland",
            series="Camping"),
        "england hotel": SimpleNamespace(
            name="England Hotel", part="bar", category="England", series="Hotel"),
        "hotel key": SimpleNamespace(name="Hotel key", part="key", category="",
                                     series="Hotel"),
        "rent": SimpleNamespace(name="Rent", part="slice", category="Rent", series=""),
    }

    def find(name: str):
        return features.get(" ".join(name.casefold().split()))

    wrong = "[[ring: Northern Ireland Camping]] In contrast, caravan use was highest there."
    assert rings_unsaid(wrong, find) == (
        " In contrast, caravan use was highest there.",
        [("Northern Ireland Camping", NOT_ABOUT_IT)],
    )
    right = "[[ring: England Hotel]] England's hotels are the tallest bars of all."
    assert rings_unsaid(right, find) == (right, [])
    # What tells a grouped bar from its neighbours is its series; a slice its own label.
    assert ring_words("bar", "England", "Hotel") == {"hotel"}
    assert ring_words("bar", "Canada", "") == {"canada"}
    assert ring_words("slice", "Rent", "") == {"rent"}
    assert ring_words("key", "", "Self-catering") == {"self", "catering"}
    # Words before the mark are not the words it is drawn with.
    late = "Hotels lead, reaching [[ring: England Hotel]] about 55 percent in England."
    assert rings_unsaid(late, find)[1] == [("England Hotel", NOT_ABOUT_IT)]
    # A name no chart has is left for the board, which logs it.
    unknown = "[[ring: Wales Caravan]] Caravans in Wales."
    assert rings_unsaid(unknown, find) == (unknown, [])
    assert rings_unsaid("[[ring: Hotel key]] The red squares are hotels.", find)[1] == []


# -- the board ---------------------------------------------------------------------------


def test_a_box_lands_where_the_browser_draws_the_picture_in_its_frame():
    # A wide frame and a square picture: the picture is fitted by its height and centred.
    frame = {"x": 40, "y": 100, "w": 1200, "h": 400}
    assert picture_area(frame, (300, 300)) == (440.0, 100.0, 400.0, 400.0)
    # A tall frame and a wide picture: fitted by its width.
    assert picture_area({"x": 0, "y": 0, "w": 600, "h": 600}, (600, 300)) == (
        0.0, 150.0, 600.0, 300.0
    )
    stroke = ring_stroke(frame, (300, 300), (0.25, 0.25, 0.5, 0.75), color=PEN)
    left, top = 440 + 100, 100 + 100
    width, height = 100, 200
    grow, pad = float(CANVAS["ringGrow"]), float(CANVAS["ringMinPad"])
    assert stroke["op"] == "ellipse" and stroke["color"] == PEN
    assert stroke["size"] == int(CANVAS["ringStrokeWidth"])
    assert stroke["x"] == round(left - max(width * grow, pad), 1)
    assert stroke["y"] == round(top - max(height * grow, pad), 1)
    assert stroke["w"] == round(width + 2 * max(width * grow, pad), 1)
    # A box at the picture's edge is ringed inside the picture, never outside its frame.
    edge = ring_stroke(frame, (300, 300), (0.0, 0.0, 0.1, 0.1), color=PEN)
    assert edge["x"] >= 440 and edge["y"] >= 100


def test_the_board_rings_a_feature_inside_the_picture_once_and_only_while_it_is_up():
    sent: list[dict[str, Any]] = []

    async def publish_board(commands, replace=False):
        sent.extend(commands)

    board = ContinuousBoard(SimpleNamespace(publish_board=publish_board))

    async def run():
        box = (0.1, 0.2, 0.2, 0.8)
        before = await board.ring("asset-1", box, (600, 400), name="Canada Rail")
        await board.diagram("image", title="", asset_id="asset-1", alt="Trips")
        await board.write("Rail leads in Canada")
        await board.diagram("image", title="", asset_id="asset-2", alt="Other")
        first = await board.ring("asset-1", box, (600, 400), name="Canada Rail")
        again = await board.ring("asset-1", box, (600, 400), name="Canada Rail")
        return before, first, again, board.pictures_up()

    before, first, again, up = asyncio.run(run())
    assert (before, first, again) == (False, True, True)
    assert up == ["asset-2", "asset-1"]
    picture = next(c for c in sent if c.get("op") == "image" and c["assetId"] == "asset-1")
    rings = [c for c in sent if c.get("op") == "ellipse"]
    assert len(rings) == 1  # the second ring of the same feature drew nothing
    left, top, width, height = picture_area(picture, (600, 400))
    ring = rings[0]
    assert left <= ring["x"] and ring["x"] + ring["w"] <= left + width
    assert top <= ring["y"] and ring["y"] + ring["h"] <= top + height
    assert ring["x"] + ring["w"] / 2 == pytest.approx(left + 0.15 * width, abs=1)


# -- the mark ----------------------------------------------------------------------------


def test_a_ring_is_silent_wherever_it_stands_and_is_drawn_with_the_words_after_it():
    """A ring's name is a label, not words of the tutor's sentence: said inside one it
    garbles it ("...and Scotland Hotel it gives Scotland's hotel figure", 12 Nov 2026, a
    sampled walk-through of the worked Describe Image example). So it is never said, and
    the mark is reached as the next word after it is heard."""
    inside = "It picks England's bar, and [[ring: Canada Rail]] it gives Canada's figure."
    assert " ".join(voiced(inside).split()) == (
        "It picks England's bar, and it gives Canada's figure."
    )
    between = "Look at the chart. [[ring: Canada Rail]] Rail leads in Canada."
    assert " ".join(voiced(between).split()) == "Look at the chart. Rail leads in Canada."
    timeline = SpeechMarkerTimeline()
    said = timeline.feed(between) + timeline.finish()
    assert "Canada Rail" not in said
    assert timeline.heard("Look at the chart.") == []
    [marker] = timeline.heard(" Rail")
    assert (marker.mode, marker.text) == (INK_WRITE, "ring: Canada Rail")
    scanner = MarkerScanner(speak_notes=False)
    _said, markers = scanner.feed(inside)
    assert [(m.mode, m.text) for m in markers] == [(INK_WRITE, "ring: Canada Rail")]


def test_the_worked_example_rings_its_main_feature_and_its_exception():
    """TCY #23: in the live demonstration of the holiday chart (12 Nov 2026, session
    5eaaee84) the tutor rang none of the fourteen features it could ring."""
    from pathlib import Path

    from tutor_agent.lesson import prompts

    source = Path(prompts.__file__).read_text(encoding="utf-8")
    assert "Ring the feature the model answer's main point names as you say it" in source
