import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tutor_agent.continuous_board import ContinuousBoard, parse_visual_markup, visual_markup
from tutor_agent.ink_markers import INK_VISUAL, MarkerScanner, strip_markers


class _Publisher:
    def __init__(self) -> None:
        self.calls: list[list[dict]] = []

    async def publish_board(self, commands, *, replace):
        self.calls.append(commands)


def test_an_inline_visual_is_lifted_out_of_speech_across_chunk_boundaries():
    scanner = MarkerScanner()
    chunks = [
        "Animals come in two types. <<gro",
        "ups: Types of animals | Herbivores: cow, deer | Carni",
        "vores: lion>> Herbivores eat plants.",
    ]
    visible = ""
    markers = []
    for chunk in chunks:
        text, found = scanner.feed(chunk)
        visible += text
        markers.extend(found)
    visible += scanner.flush()
    assert visible == "Animals come in two types. Herbivores eat plants."
    assert [(marker.mode, marker.text) for marker in markers] == [
        (INK_VISUAL, "groups: Types of animals | Herbivores: cow, deer | Carnivores: lion")
    ]
    assert strip_markers("Look <<flow: Plan | a | b>> here.") == "Look here."


@pytest.mark.parametrize(
    ("markup", "kind", "field"),
    [
        ("flow: Plan | Read | Predict | Listen", "flow", "steps"),
        ("points: Tips | Read first | Predict the answer", "key_points", "lines"),
        ("table: Diets | Animal ; Food | Cow ; grass | Lion ; meat", "table", "rows"),
        ("groups: Types of animals | Herbivores: cow, deer | Carnivores: lion", "groups", "groups"),
        ("bar: Scores | Before: 40 | After: 65 | unit: %", "bar_chart", "values"),
    ],
)
def test_each_inline_form_parses_to_a_drawable_board_visual(markup, kind, field):
    parsed = parse_visual_markup(markup)
    assert parsed is not None and parsed[0] == kind and parsed[1][field]

    async def draw():
        publisher = _Publisher()
        await ContinuousBoard(publisher).diagram(parsed[0], **parsed[1])
        assert publisher.calls and publisher.calls[0]

    asyncio.run(draw())


def test_unreadable_markup_is_ignored():
    assert parse_visual_markup("pie: Share | a: 1") is None
    assert parse_visual_markup("bar: Scores | Before: many") is None
    assert parse_visual_markup("flow: only a title") is None
    assert parse_visual_markup("no kind at all") is None


def test_planned_visuals_round_trip_through_their_inline_form():
    spec = {
        "title": "Types of animals",
        "groups": [
            {"name": "Herbivores", "items": ["cow", "deer"]},
            {"name": "Carnivores: big", "items": ["lion, tiger"]},
        ],
    }
    markup = visual_markup("groups", spec)
    assert markup is not None and markup.startswith("<<groups: ") and markup.endswith(">>")
    parsed = parse_visual_markup(markup[2:-2])
    assert parsed is not None and parsed[0] == "groups"
    assert [group["name"] for group in parsed[1]["groups"]] == ["Herbivores", "Carnivores big"]
    two_series = {
        "title": "T",
        "labels": ["a", "b"],
        "series_names": ["x", "y"],
        "values": [[1, 2], [3, 4]],
    }
    assert visual_markup("bar_chart", two_series) is None


def test_the_board_draws_an_inline_visual_once_and_rejects_nonsense():
    async def run():
        publisher = _Publisher()
        document = ContinuousBoard(publisher)
        markup = "groups: Types of animals | Herbivores: cow, deer | Carnivores: lion"
        assert await document.visual(markup)
        assert await document.visual(markup)
        assert len(publisher.calls) == 1
        assert not await document.visual("pie: nope | x")

    asyncio.run(run())


def test_the_caption_sink_draws_visuals_as_they_are_heard_and_still_writes_notes():
    from tutor_agent.livekit_session import TutorCaptionOutput

    drawn: list[str] = []
    written: list[str] = []
    scheduled: list = []

    async def draw(markup: str) -> None:
        drawn.append(markup)

    async def write(text: str) -> None:
        written.append(text)

    output = TutorCaptionOutput(
        SimpleNamespace(publish_caption=AsyncMock()),
        scheduled.append,
        write_board=write,
        draw_board=draw,
    )

    async def run():
        await output.capture_text("Two types. <<groups: Animals | Plant eaters: cow>> ")
        await output.capture_text("Remember [[herbivores eat plants]].")
        for job in scheduled:
            await job

    asyncio.run(run())
    assert drawn == ["groups: Animals | Plant eaters: cow"]
    assert written == ["herbivores eat plants"]


def test_a_board_note_is_written_but_never_spoken():
    scanner = MarkerScanner(speak_notes=False)
    visible = ""
    markers = []
    for chunk in ["Here is the trick. [[Predict the word ty", "pe first.]] Look at each gap."]:
        text, found = scanner.feed(chunk)
        visible += text
        markers.extend(found)
    visible += scanner.flush()
    assert visible == "Here is the trick. Look at each gap."
    assert [(marker.mode, marker.text) for marker in markers] == [
        ("write", "Predict the word type first.")
    ]
    assert strip_markers("Say [[this]] here.") == "Say this here."
    assert strip_markers("Say [[this]] here.", speak_notes=False) == "Say here."


def test_the_board_voice_and_captions_leave_notes_out():
    from tutor_agent.ink_markers import strip_markers_stream
    from tutor_agent.livekit_session import TutorCaptionOutput

    written: list[str] = []
    scheduled: list = []
    publisher = SimpleNamespace(publish_caption=AsyncMock())

    async def write(text: str) -> None:
        written.append(text)

    output = TutorCaptionOutput(publisher, scheduled.append, write_board=write, speak_notes=False)

    async def source():
        for chunk in ["Look. [[Predict", " first.]] Then listen."]:
            yield chunk

    async def run():
        await output.capture_text("Look. [[Predict first.]] ")
        await output.capture_text("Then listen.")
        output.flush()
        for job in scheduled:
            await job
        return "".join([chunk async for chunk in strip_markers_stream(source(), speak_notes=False)])

    spoken = asyncio.run(run())
    assert spoken == "Look. Then listen."
    assert written == ["Predict first."]
    captions = [call.kwargs["text"] for call in publisher.publish_caption.call_args_list]
    assert captions and all("Predict" not in caption for caption in captions)
