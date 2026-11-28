"""TCY #23, "important features are not circled": the tutor rings a feature inside one of
the document's chart pictures as it says why that feature matters (owner, 12 Nov 2026:
bar, pie and line charts only; a diagram, a map, a process or a photo is never ringed).

The lesson model reads a chart well and places things on it badly: asked for boxes, it put
the bars of TCY's grouped holiday accommodation chart a bar's width or more off (12 Nov
2026). So code finds where the solid areas are (``solid_regions``), the model only says
what each one is, every name is checked against the picture (its colour, its labels in the
description, a solid bar, one box per name) and confirmed by a second look, and a feature
not confirmed is never ringed. These tests hold that pipeline offline, on charts drawn here,
and what the plan stores of it; ``test_chart_rings_live`` holds the ring on the board.
"""

from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

from tutor_agent import chart_rings  # noqa: E402
from tutor_agent.chart_rings import (  # noqa: E402
    NO_INK,
    NOT_SEEN,
    NOT_SOLID,
    OFF_COLOUR,
    SHARED_NAME,
    UNPRINTED,
    Candidate,
    Located,
    called_a_chart,
    checked_features,
    confirmed,
    feature_name,
    ink_in,
    overlay,
    solid_regions,
)
from tutor_agent.lesson.blueprint import ChartLayout, Media  # noqa: E402

BLUE, ORANGE = (40, 90, 200), (240, 150, 40)
#: (category, Rail, Road) as the drawn chart prints them.
VALUES = [("Canada", 45, 20), ("India", 30, 38), ("Japan", 12, 26)]
ABOUT = (
    "This is a grouped bar chart titled 'Trips by rail and road'. Three categories along "
    "the bottom: Canada, India and Japan. A key below: Rail (blue) and Road (orange). Rail "
    "is highest in Canada; Road is highest in India."
)


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def bar_chart() -> tuple[bytes, dict[str, tuple[int, int, int, int]]]:
    """A grouped bar chart, and where each bar and key swatch really is, in pixels."""
    image = Image.new("RGB", (600, 400), "white")
    draw = ImageDraw.Draw(image)
    draw.line((60, 40, 60, 330), fill="black", width=2)
    draw.line((60, 330, 580, 330), fill="black", width=2)
    truth: dict[str, tuple[int, int, int, int]] = {}
    for index, (category, rail, road) in enumerate(VALUES):
        left = 100 + index * 160
        for offset, (series, value, colour) in enumerate(
            (("Rail", rail, BLUE), ("Road", road, ORANGE))
        ):
            x0, x1 = left + offset * 50, left + offset * 50 + 40
            y0 = 330 - value * 6
            draw.rectangle((x0, y0, x1 - 1, 329), fill=colour)
            truth[f"{category} {series}"] = (x0, y0, x1, 330)
        draw.text((left + 20, 340), category, fill="black")
    for index, (series, colour) in enumerate((("Rail", BLUE), ("Road", ORANGE))):
        x = 200 + index * 120
        draw.rectangle((x, 365, x + 15, 380), fill=colour)
        draw.text((x + 22, 367), series, fill="black")
        truth[f"{series} key"] = (x, 365, x + 16, 381)
    return _png(image), truth


def line_chart() -> tuple[bytes, list[tuple[str, tuple[float, float]]]]:
    """A line graph, and where each of its points is, as fractions of the picture."""
    image = Image.new("RGB", (500, 300), "white")
    draw = ImageDraw.Draw(image)
    points = [("2000", (100, 220)), ("2010", (250, 80)), ("2020", (400, 250))]
    draw.line([xy for _, xy in points], fill=(30, 90, 200), width=4)
    for _, (x, y) in points:
        draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=(30, 90, 200))
    return _png(image), [(label, (x / 500, y / 300)) for label, (x, y) in points]


def _near(box: tuple[float, ...], truth: tuple[int, int, int, int], size: tuple[int, int]
          ) -> bool:
    width, height = size
    return all(
        abs(found * scale - want) <= 2
        for found, want, scale in zip(box, truth, (width, height, width, height), strict=True)
    )


def _named(regions: list[chart_rings.Region], truth: dict, size: tuple[int, int]) -> dict:
    """Which truth name each region is, by where it really is."""
    names = {}
    for index, region in enumerate(regions):
        for name, box in truth.items():
            if _near(region.box, box, size):
                names[index] = name
    return names


def _reply(regions, numbered, truth, size, *, rename: dict[str, str] | None = None) -> dict:
    """The first look a model that reads the chart right would give: every numbered box
    named by its category and series, ``rename`` putting a wrong name on some."""
    named = _named(regions, truth, size)
    boxes = []
    for number, index in numbered.items():
        name = (rename or {}).get(named.get(index, ""), named.get(index, ""))
        if not name:
            boxes.append({"number": number, "part": "none"})
        elif name.endswith(" key"):
            boxes.append({"number": number, "part": "key", "category": "",
                          "series": name.removesuffix(" key")})
        else:
            category, series = name.rsplit(" ", 1)
            boxes.append({"number": number, "part": "bar", "category": category,
                          "series": series})
    return {"kind": "bar", "boxes": boxes, "points": []}


# -- which pictures are looked at --------------------------------------------------------


@pytest.mark.parametrize(
    ("about", "chart"),
    [
        ("This is a grouped bar chart titled ...", True),
        ("A pie chart of a student's budget.", True),
        ("Two line graphs compare ...", True),
        ("This is a black-and-white process diagram of glass bottle making.", False),
        ("Two side-by-side maps of Stokeford in 1930 and 2010.", False),
        ("A photograph of a library desk.", False),
        ("", False),
    ],
)
def test_only_a_picture_its_description_calls_a_chart_or_a_graph_is_looked_at(about, chart):
    assert called_a_chart(about) is chart


def test_a_feature_is_named_by_the_text_the_picture_prints_for_it():
    assert feature_name("bar", "England", "Hotel") == "England Hotel"
    assert feature_name("bar", "Canada", "") == "Canada"
    assert feature_name("slice", "Rent", "") == "Rent"
    assert feature_name("point", "2008", "") == "2008"
    # A key item is never the name of the bar or slice it stands for.
    assert feature_name("key", "", "Hotel") == "Hotel key"
    assert feature_name("key", "", "") == ""


# -- where things are: code finds them ---------------------------------------------------


def test_every_bar_and_key_swatch_is_found_exactly_and_nothing_else():
    data, truth = bar_chart()
    regions = solid_regions(data)
    named = _named(regions, truth, (600, 400))
    # Six bars and two swatches, each within two pixels; no axis, letter or background.
    assert sorted(named.values()) == sorted(truth)
    assert len(regions) == len(truth)
    colours = {named[i]: regions[i].colour for i in named}
    assert colours["Canada Rail"] == BLUE and colours["India Road"] == ORANGE


def test_a_lines_point_is_moved_onto_its_ink_and_a_box_in_empty_space_has_none():
    data, points = line_chart()
    placed = ink_in(data)
    label, (x, y) = points[1]
    # The model's box a little above and left of the peak still holds some of the line.
    box = (x - 0.04, y - 0.07, x + 0.02, y + 0.03)
    moved = placed(box)
    assert moved is not None
    centre = ((moved[0] + moved[2]) / 2, (moved[1] + moved[3]) / 2)
    assert abs(centre[0] - x) < 0.02 and abs(centre[1] - y) < 0.03
    assert placed((0.05, 0.05, 0.1, 0.1)) is None


# -- what the model says, checked -------------------------------------------------------


def test_a_chart_named_right_keeps_every_bar_and_key_item_in_its_place():
    data, truth = bar_chart()
    regions = solid_regions(data)
    _, numbered = overlay(data, [r.box for r in regions], seed="first")
    kind, kept, rejected = checked_features(
        _reply(regions, numbered, truth, (600, 400)), regions, numbered, ABOUT
    )
    assert kind == "bar" and rejected == []
    assert sorted(c.name for c in kept) == sorted(truth)
    for candidate in kept:
        assert _near(candidate.box, truth[candidate.name], (600, 400)), candidate.name


def test_a_picture_the_model_says_is_no_chart_keeps_nothing():
    data, _truth = bar_chart()
    regions = solid_regions(data)
    _, numbered = overlay(data, [r.box for r in regions], seed="first")
    assert checked_features({"kind": "other", "boxes": []}, regions, numbered, ABOUT) == (
        "", [], []
    )


def test_a_bar_named_with_another_series_colour_is_dropped():
    """The model calls Canada's blue bar "Road": blue is the Rail key's colour."""
    data, truth = bar_chart()
    regions = solid_regions(data)
    _, numbered = overlay(data, [r.box for r in regions], seed="first")
    reply = _reply(regions, numbered, truth, (600, 400), rename={"Canada Rail": "Canada Road"})
    _, kept, rejected = checked_features(reply, regions, numbered, ABOUT)
    names = {c.name for c in kept}
    # Two boxes are now called "Canada Road": neither can be told apart, so both go.
    assert "Canada Road" not in names and ("Canada Road", SHARED_NAME) in rejected
    reply = _reply(regions, numbered, truth, (600, 400), rename={"Canada Rail": "Canada Road",
                                                                  "Canada Road": "Canada Rail"})
    _, kept, rejected = checked_features(reply, regions, numbered, ABOUT)
    names = {c.name for c in kept}
    # Swapped: each is the other series' colour.
    assert "Canada Road" not in names and "Canada Rail" not in names
    assert ("Canada Road", OFF_COLOUR) in rejected and ("Canada Rail", OFF_COLOUR) in rejected
    assert "India Rail" in names


def test_a_label_the_description_does_not_hold_is_a_guess():
    data, truth = bar_chart()
    regions = solid_regions(data)
    _, numbered = overlay(data, [r.box for r in regions], seed="first")
    reply = _reply(regions, numbered, truth, (600, 400), rename={"Japan Rail": "Brazil Rail"})
    _, kept, rejected = checked_features(reply, regions, numbered, ABOUT)
    assert ("Brazil Rail", UNPRINTED) in rejected
    assert "Brazil Rail" not in {c.name for c in kept}


def test_a_bar_that_is_not_one_solid_rectangle_is_dropped():
    regions = [chart_rings.Region((0.1, 0.1, 0.3, 0.9), BLUE, 0.4, (0.1, 0.1, 0.3, 0.9))]
    reply = {"kind": "bar", "boxes": [
        {"number": 1, "part": "bar", "category": "Canada", "series": ""}]}
    _, kept, rejected = checked_features(reply, regions, {1: 0}, ABOUT)
    assert kept == [] and rejected == [("Canada", NOT_SOLID)]


def test_a_lines_points_are_kept_only_on_its_ink():
    data, points = line_chart()
    about = "A line graph of visitors in 2000, 2010 and 2020."
    reply = {"kind": "line", "boxes": [], "points": [
        {"category": "2010", "series": "",
         "box": [points[1][1][0] - 0.03, points[1][1][1] - 0.03,
                 points[1][1][0] + 0.03, points[1][1][1] + 0.03]},
        {"category": "2000", "series": "", "box": [0.02, 0.02, 0.06, 0.06]},
    ]}
    kind, kept, rejected = checked_features(reply, [], {}, about, ink=ink_in(data))
    assert kind == "line"
    assert [c.name for c in kept] == ["2010"] and rejected == [("2000", NO_INK)]
    # The peak given again as a turning point, in the same place, is one point; a second
    # "2010" somewhere else is no name for either.
    again = {**reply, "points": [reply["points"][0], dict(reply["points"][0])]}
    assert [c.name for c in checked_features(again, [], {}, about, ink=ink_in(data))[1]] == [
        "2010"
    ]
    elsewhere = {**reply, "points": [
        reply["points"][0], {"category": "2010", "series": "", "box": [0.7, 0.7, 0.76, 0.76]},
    ]}
    assert checked_features(elsewhere, [], {}, about, ink=ink_in(data))[1] == []


def test_the_second_look_keeps_only_the_boxes_it_names_as_themselves():
    kept = [
        Candidate("England Hotel", "bar", (0.1, 0.2, 0.15, 0.8)),
        Candidate("England Camping", "bar", (0.16, 0.6, 0.2, 0.8)),
        Candidate("Hotel key", "key", (0.5, 0.9, 0.52, 0.95)),
    ]
    numbered = {1: 2, 2: 0, 3: 1}
    reply = {"boxes": [
        {"number": 1, "feature": "hotel KEY"},
        {"number": 2, "feature": "England Hotel"},
        {"number": 3, "feature": "England Caravan"},
    ]}
    still, rejected = confirmed(reply, numbered, kept)
    assert [c.name for c in still] == ["England Hotel", "Hotel key"]
    assert rejected == [("England Camping", f"{NOT_SEEN} ('England Caravan')")]
    still, rejected = confirmed({"boxes": []}, numbered, kept)
    assert still == [] and len(rejected) == 3


def test_boxes_are_numbered_in_a_shuffled_order_the_same_way_every_time():
    data, _ = bar_chart()
    boxes = [r.box for r in solid_regions(data)]
    first, numbered = overlay(data, boxes, seed="abc")
    again, renumbered = overlay(data, boxes, seed="abc")
    assert first == again and numbered == renumbered
    assert sorted(numbered.values()) == list(range(len(boxes)))
    assert list(numbered.values()) != list(range(len(boxes)))
    with Image.open(io.BytesIO(first)) as drawn:
        assert drawn.size == (600, 400)


# -- the model's two looks, end to end ---------------------------------------------------


def test_locate_finds_names_checks_and_confirms_a_chart_in_two_calls(monkeypatch):
    import json

    from tutor_agent.plugins import media_understanding

    data, truth = bar_chart()
    seen: list[tuple[list, dict[int, int]]] = []
    real = media_understanding.overlay

    def recording(picture: bytes, boxes, *, seed: str):
        drawn, numbered = real(picture, boxes, seed=seed)
        seen.append((list(boxes), numbered))
        return drawn, numbered

    calls: list[str] = []
    regions = solid_regions(data)

    async def look(self, prompt, picture, mime_type, *, max_tokens, look):
        calls.append(prompt)
        if len(calls) == 1:
            return json.dumps(_reply(regions, seen[0][1], truth, (600, 400)))
        # The second look, which reads the Japan Road box as India's.
        boxes, numbered = seen[1]
        answers = []
        for number, index in numbered.items():
            name = next(n for n, box in truth.items() if _near(boxes[index], box, (600, 400)))
            answers.append({"number": number,
                            "feature": "India Road" if name == "Japan Road" else name})
        return json.dumps({"boxes": answers})

    monkeypatch.setattr(media_understanding, "overlay", recording)
    monkeypatch.setattr(media_understanding.MediaUnderstanding, "_look", look)
    understanding = media_understanding.MediaUnderstanding(SimpleNamespace())
    located = asyncio.run(understanding.locate(data, "image/png", ABOUT))
    assert isinstance(located, Located) and located.kind == "bar"
    assert (located.width, located.height) == (600, 400)
    assert len(calls) == 2 and "Numbered magenta boxes" in calls[0] and ABOUT in calls[0]
    names = {c.name for c in located.features}
    assert names == set(truth) - {"Japan Road"}
    assert located.rejected == [("Japan Road", f"{NOT_SEEN} ('India Road')")]


def test_a_picture_not_called_a_chart_costs_no_call(monkeypatch):
    from tutor_agent.plugins import media_understanding

    async def look(*_args, **_kwargs):
        raise AssertionError("no call for a process diagram")

    monkeypatch.setattr(media_understanding.MediaUnderstanding, "_look", look)
    understanding = media_understanding.MediaUnderstanding(SimpleNamespace())
    data, _ = bar_chart()
    assert asyncio.run(
        understanding.locate(data, "image/png", "A process diagram of six stages.")
    ) is None


# -- the plan ----------------------------------------------------------------------------


def test_the_tutor_rings_a_feature_by_its_name_whatever_its_case():
    layout = ChartLayout(kind="bar", width=600, height=400, features=[
        {"name": "England Hotel", "part": "bar", "box": (0.1, 0.2, 0.15, 0.8)},
    ])
    assert layout.feature("england hotel").name == "England Hotel"
    assert layout.feature(" England  Hotel. ").name == "England Hotel"
    assert layout.feature("Hotel England") is None
    assert layout.feature("England Hotel bar") is None
    media = Media.model_validate({"id": "M1", "kind": "image", "assetId": "a1",
                                  "about": ABOUT, "chart": layout.model_dump()})
    assert media.chart == layout
    # A plan made before charts were located has none.
    assert Media.model_validate({"id": "M1", "kind": "image"}).chart is None


def test_prepare_stores_a_charts_features_with_its_picture_and_only_a_charts(monkeypatch):
    from compile_support import recording_compiler
    from support import IMAGE, Understands, sources
    from tutor_agent.lesson.prepare import prepare_lesson
    from tutor_agent.lesson.source import from_sources

    class Charts(Understands):
        def __init__(self, about: str) -> None:
            super().__init__()
            self.about = about

        async def describe(self, data: bytes, mime_type: str) -> str:
            self.calls.append(("describe", mime_type))
            return self.about

        async def locate(self, data: bytes, mime_type: str, about: str):
            self.calls.append(("locate", mime_type))
            return Located("bar", 600, 400, [
                Candidate("Content", "bar", (0.1, 0.2, 0.2, 0.8), "", BLUE),
            ], [("Fluency", "the second look named it as something else")])

    async def load_asset(asset_id: str) -> tuple[str, bytes]:
        return ("audio/mpeg", b"mp3") if asset_id != IMAGE else ("image/png", b"png")

    lesson = from_sources(sources(), title="Repeat Sentence", locale="en")
    for about, located in (
        ("A bar chart of the scoring table: Content, Pronunciation and Fluency.", True),
        ("A table with three rows: content, pronunciation and oral fluency.", False),
    ):
        understanding = Charts(about)
        prepared = asyncio.run(prepare_lesson(
            sources(), title="Repeat Sentence", locale="en", load_asset=load_asset,
            understanding=understanding, model=recording_compiler(lesson),
        ))
        picture = prepared.blueprint.media_by_id()["I1"]
        assert ("locate", "image/png") in understanding.calls if located else (
            ("locate", "image/png") not in understanding.calls
        )
        if located:
            assert picture.chart is not None and picture.chart.kind == "bar"
            assert [f.name for f in picture.chart.features] == ["Content"]
        else:
            assert picture.chart is None
        assert prepared.blueprint.media_by_id()["A1"].chart is None


def test_a_chart_whose_location_fails_is_taught_with_no_rings():
    from tutor_agent.lesson.prepare import locate_charts

    class Fails:
        async def locate(self, data, mime_type, about):
            raise RuntimeError("provider down")

    async def load_asset(asset_id: str) -> tuple[str, bytes]:
        return "image/png", b"png"

    pages = [{"id": "p1", "media": [{"id": "M1", "kind": "image", "assetId": "a1",
                                     "about": "A bar chart of trips."}]}]
    assert asyncio.run(locate_charts(pages, load_asset=load_asset, understanding=Fails())) == {}
    # An understanding that cannot locate leaves every picture without rings.
    assert asyncio.run(
        locate_charts(pages, load_asset=load_asset, understanding=SimpleNamespace())
    ) == {}
