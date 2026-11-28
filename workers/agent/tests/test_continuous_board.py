import asyncio

import pytest

from tutor_agent.checkpoint import board_snapshot, restore_board
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.limits import CANVAS


class Publisher:
    def __init__(self):
        self.calls = []

    async def publish_board(self, commands, *, replace):
        self.calls.append((commands, replace))


def test_writing_appends_without_erasing_previous_work():
    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        await document.write("First concept")
        await document.write("Answer to a follow-up")
        assert all(not replace for _, replace in publisher.calls)
        # Two short notes share a row: the board is written across before it moves down.
        assert publisher.calls[1][0][0]["x"] > publisher.calls[0][0][0]["x"]
        assert publisher.calls[1][0][0]["y"] == publisher.calls[0][0][0]["y"]
        await document.write("First concept")
        assert len(publisher.calls) == 2
        await document.write("A third idea")
        assert publisher.calls[2][0][0]["x"] == publisher.calls[0][0][0]["x"]
        assert publisher.calls[2][0][0]["y"] > publisher.calls[0][0][0]["y"]

    asyncio.run(run())


@pytest.mark.parametrize("first", ["heading", "note", "diagram"])
def test_section_heading_and_visual_title_share_one_document_identity(first):
    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        if first == "heading":
            await document.heading("Find the evidence")
        elif first == "note":
            await document.write("Find the evidence")
        else:
            await document.diagram(
                "key_points", title="Find the evidence", lines=["Look for a matching meaning."]
            )
        await document.heading("Find   the evidence" if first == "note" else "FIND   THE EVIDENCE")
        await document.write("Find the evidence")
        await document.diagram(
            "key_points", title="Find the evidence", lines=["Read the whole statement."]
        )
        texts = [command["text"] for command in document.commands if command["op"] == "text"]
        # One title, however it is cased or spaced; a note saying the same words is
        # still written under it (a step's own note is never refused for echoing its
        # heading), and a note already up blocks a heading of the same words.
        assert sum(" ".join(text.casefold().split()) == "find the evidence"
                   for text in texts) == (1 if first == "note" else 2)
        assert "Read the whole statement." in texts
        if first == "diagram":
            assert "Look for a matching meaning." in texts
        assert all(not replace for _, replace in publisher.calls)

    asyncio.run(run())


def test_a_step_note_is_written_under_a_heading_of_the_same_words_once():
    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        document.start_step("s1")
        await document.heading("Content is the gatekeeper")
        heading_y = document.y
        await document.write("Content is the gatekeeper.")
        texts = [command["text"] for command in document.commands if command["op"] == "text"]
        assert texts == ["Content is the gatekeeper", "Content is the gatekeeper."]
        assert document.commands[-1]["y"] >= heading_y  # under the heading, not refused
        await document.write("Content is the gatekeeper.")
        assert len(publisher.calls) == 2  # the identical note is already up
        await document.heading("CONTENT IS THE GATEKEEPER")
        assert len(publisher.calls) == 2  # a heading is never written twice

    asyncio.run(run())


def test_notes_and_visuals_are_not_repeated_by_new_step_or_item_identity():
    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        document.start_step("teach")
        await document.write("A paraphrase keeps the meaning.")
        await document.diagram(
            "key_points", title="Check meaning", lines=["Read the whole statement."]
        )
        bottom = document.y
        document.start_step("example")
        await document.write("A  paraphrase keeps the meaning.")
        await document.diagram(
            "key_points", title="CHECK MEANING", lines=["Read the whole statement."]
        )
        assert len(publisher.calls) == 2
        assert document.y == bottom and document.notes_in_step == 0
        await document.write("Which statement matches?", flow=False)
        await document.write("Which statement matches?", flow=False)
        document.start_step("practice")
        await document.write("Which statement matches?", flow=False)
        assert len(publisher.calls) == 4
        await document.clear()
        await document.heading("Check meaning")
        await document.write("A paraphrase keeps the meaning.")
        assert len(publisher.calls) == 7

    asyncio.run(run())


def test_visual_identity_preserves_case_when_the_words_teach_different_meanings():
    async def run():
        document = ContinuousBoard(Publisher())
        await document.diagram("key_points", title="Words in context", lines=["US"])
        await document.diagram("key_points", title="Words in context", lines=["us"])
        texts = [command["text"] for command in document.commands if command["op"] == "text"]
        assert texts == ["Words in context", "US", "us"]

    asyncio.run(run())


def test_note_identity_preserves_case_within_steps_and_across_recovery():
    async def run():
        document = ContinuousBoard(Publisher())
        document.start_step("capital-letters")
        await document.heading("US")
        await document.write("US")  # a note saying the heading's words is still written
        await document.write("us")  # the pronoun is a different language example
        await document.write("Polish")
        await document.write("polish")
        saved = board_snapshot(document)
        publisher = Publisher()
        restored = ContinuousBoard(publisher)
        restore_board(restored, saved)
        restored.start_step("context")
        await restored.write("US")
        await restored.write("us")
        await restored.write("Polish")
        await restored.write("polish")
        assert publisher.calls == []
        texts = [command["text"] for command in restored.commands if command["op"] == "text"]
        assert texts == ["US", "US", "us", "Polish", "polish"]

    asyncio.run(run())


def test_progressive_visual_resumes_in_its_reserved_space_without_repeating_ink():
    async def run():
        document = ContinuousBoard(Publisher())
        document.start_step("explain")
        await document.heading("Meaning first")
        spec = {"title": "Meaning first", "lines": [
            "Read the whole sentence.", "Compare the meaning.", "Check for a contradiction."
        ]}
        await document.diagram("key_points", part=1, **spec)
        saved = board_snapshot(document)
        # Pending parts are saved once; committed ink is held by the document.
        block = next(iter(saved["blocks"].values()))
        assert block["parts"][0] == [] and block["parts"][1] == []
        assert block["parts"][2] and block["parts"][3]
        publisher = Publisher()
        restored = ContinuousBoard(publisher)
        restore_board(restored, saved)
        restored.start_step("next-explanation")
        bottom = restored.y
        await restored.diagram("key_points", part=1, **spec)
        assert publisher.calls == []
        await restored.diagram("key_points", part=2, **spec)
        await restored.diagram("key_points", part=3, **spec)
        texts = [command["text"] for commands, _ in publisher.calls
                 for command in commands if command["op"] == "text"]
        assert texts == ["Compare the meaning.", "Check for a contradiction."]
        assert restored.y == bottom
        assert max(command["y"] for command in restored.commands
                   if command["op"] == "text") < bottom
        await restored.diagram("key_points", **spec)
        assert len(publisher.calls) == 2

    asyncio.run(run())


def test_failed_progressive_publish_keeps_the_piece_owed_for_retry():
    class RetryPublisher(Publisher):
        async def publish_board(self, commands, *, replace):
            if not self.calls:
                self.calls.append(([], replace))
                raise OSError("transport unavailable")
            await super().publish_board(commands, replace=replace)

    async def run():
        publisher = RetryPublisher()
        document = ContinuousBoard(publisher)
        spec = {"title": "Meaning first", "lines": ["Read the whole sentence."]}
        with pytest.raises(OSError):
            await document.diagram("key_points", part=1, **spec)
        await document.diagram("key_points", part=1, **spec)
        texts = [command["text"] for command in publisher.calls[-1][0]
                 if command["op"] == "text"]
        assert texts == ["Meaning first", "Read the whole sentence."]
        assert document.commands == publisher.calls[-1][0]

    asyncio.run(run())


def test_legacy_board_checkpoint_keeps_its_committed_visual_after_recovery():
    import json

    async def run():
        document = ContinuousBoard(Publisher())
        spec = {"title": "Meaning first", "lines": ["Read the whole sentence."]}
        await document.diagram("key_points", **spec)
        saved = board_snapshot(document)
        saved.pop("blocks")
        saved["diagrams"] = [json.dumps(["old-step", "key_points", spec])]
        publisher = Publisher()
        restored = ContinuousBoard(publisher)
        restore_board(restored, saved)
        await restored.diagram("key_points", **spec)
        assert publisher.calls == []

    asyncio.run(run())


def test_real_board_serializes_concurrent_notes_and_keeps_space_across_steps():
    """Caption callbacks can enqueue notes together while lesson steps advance."""

    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        document.start_step("explain")
        await document.heading("Cooling cities: find evidence, then compare meaning")
        await asyncio.gather(
            document.write("Blocked airflow and dark surfaces warm the city. " * 5),
            document.write("A paraphrase keeps the meaning while changing the wording."),
        )
        document.start_step("worked-example")
        await document.write("Use the whole statement when checking for a contradiction.")
        bottom = 0.0
        for commands, replace in publisher.calls:
            assert not replace
            for command in commands:
                size = command["fontSize"]
                assert command["y"] - size >= bottom
                bottom = command["y"] + size * 0.25
        assert document.y > bottom
        assert len(publisher.calls) == 4

    asyncio.run(run())


def test_capacity_failure_preserves_existing_document():
    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        document.y = CANVAS["maxDocumentHeight"]
        try:
            await document.write("No room")
        except ValueError:
            pass
        else:
            raise AssertionError("expected capacity rejection")
        assert publisher.calls == []

    asyncio.run(run())


def test_drawing_tool_consumes_reserved_ink_markers_before_rendering_and_deduplication():
    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        await document.diagram(
            "key_points", title="[[Main idea]]", lines=["[[Details support the main idea.]]"]
        )
        await document.diagram(
            "key_points", title="Main idea", lines=["Details support the main idea."]
        )
        assert len(publisher.calls) == 1
        texts = [command["text"] for command in publisher.calls[0][0] if command["op"] == "text"]
        assert any("Details support the main idea." in text for text in texts)
        assert all("[[" not in text and "]]" not in text for text in texts)
        await document.write("[[Use evidence from the passage.]]")
        await document.write("Use evidence from the passage.")
        assert len(publisher.calls) == 2

    asyncio.run(run())


def test_complete_explanatory_notes_survive_every_stream_chunk_boundary():
    from tutor_agent.ink_markers import MAX_MARKER_CHARS, MarkerScanner

    note = (
        "An overview identifies the starting point, ending point and main change. "
        "Supporting details explain how the process moves between those points."
    )
    marked = f"Here is the rule: [[{note}]] Let's apply it."
    for split in range(len(marked) + 1):
        scanner = MarkerScanner()
        first, first_ink = scanner.feed(marked[:split])
        second, second_ink = scanner.feed(marked[split:])
        assert first + second + scanner.flush() == f"Here is the rule: {note} Let's apply it."
        assert [item.text for item in first_ink + second_ink] == [note]
    scanner = MarkerScanner()
    oversized = "x" * (MAX_MARKER_CHARS + 1)
    visible, markers = scanner.feed(f"[[{oversized}]]")
    assert visible == oversized and not markers


def test_key_points_frame_grows_so_wrapped_points_are_never_cut():
    async def run():
        publisher = Publisher()
        document = ContinuousBoard(publisher)
        point = (
            "IELTS listening includes diagrams and flowcharts to test your ability to follow "
            "visual information while you listen"
        )
        await document.diagram("key_points", title="IELTS listening key visuals", lines=[point] * 3)
        commands = publisher.calls[0][0]
        texts = [c["text"] for c in commands if c.get("op") == "text"]
        assert not any("…" in text for text in texts)
        assert " ".join(texts).count(point) == 3
        assert document.y > max(c["y"] for c in commands if c.get("op") == "text")

    asyncio.run(run())


def test_marks_ride_the_line_that_holds_the_phrase_whole():
    from tutor_agent.continuous_board import attach_marks
    from tutor_agent.limits import CANVAS, ENUMS

    highlight, circle = ENUMS["boardMark"]
    lines = [
        {"op": "text", "x": 64, "y": 90, "text": "You have Fifteen Seconds"},
        {"op": "text", "x": 64, "y": 130, "text": "to answer, once."},
        {"op": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
    ]
    marked = attach_marks(
        lines,
        [
            {"kind": highlight, "text": "fifteen  seconds"},
            {"kind": circle, "text": "once"},
            {"kind": circle, "text": "seconds to"},  # split by the line break: dropped
            {"kind": "underline", "text": "answer"},  # not a mark the board knows
        ],
    )
    # The phrase travels exactly as it is written, and no geometry travels with it.
    assert marked[0]["marks"] == [{"kind": highlight, "text": "Fifteen Seconds"}]
    assert marked[1]["marks"] == [{"kind": circle, "text": "once"}]
    assert "marks" not in marked[2]
    crowded = attach_marks(
        [{"op": "text", "x": 0, "y": 40, "text": "a b c d"}],
        [{"kind": circle, "text": letter} for letter in "abcd"],
    )
    assert len(crowded[0]["marks"]) == CANVAS["maxMarksPerText"]


def test_a_board_item_only_marks_short_phrases_it_really_wrote():
    from tutor_agent.lesson.blueprint import BoardItem
    from tutor_agent.limits import ENUMS, LESSON

    highlight, circle = ENUMS["boardMark"]
    item = BoardItem(
        id="s1b1",
        kind="note",
        text="Mic opens: 15 seconds to answer",
        highlight="15 seconds",
        circle="replay",
    )
    assert item.marks() == [{"kind": highlight, "text": "15 seconds"}]
    wordy = " ".join(["answer"] * (int(LESSON["compile"]["maxMarkWords"]) + 1))
    assert BoardItem(id="s1b2", kind="note", text=wordy, circle=wordy).marks() == []
    # A note the live tutor rings itself (``*words*``) keeps its ring.
    own = BoardItem(
        id="adhoc1", kind="note", text="Chunks beat single words", circle="single words"
    )
    assert own.marks() == [{"kind": circle, "text": "single words"}]
    # A titled list: its title is set apart by the layout, never highlighted by code, and
    # a list is never ringed (TCY: "circles things for no reason"). Its own highlight stays.
    points = BoardItem(
        id="s1b3",
        kind="key_points",
        title="Scored on",
        lines=["Content", "Oral fluency"],
        circle="oral fluency",
    )
    assert points.marks() == []
    from tutor_agent.lesson.blueprint import board_problems

    assert board_problems(points, "s1b3") == []
    timed = points.model_copy(
        update={"highlight": "15 seconds", "lines": ["Audio plays", "15 seconds"]}
    )
    assert timed.marks() == [{"kind": highlight, "text": "15 seconds"}]
    unwritten = points.model_copy(update={"highlight": "not there"})
    assert unwritten.marks() == []


def test_a_compiled_plan_rings_nothing_and_a_stored_ring_still_loads():
    from support import blueprint
    from tutor_agent.lesson.blueprint import BlueprintV3

    stored = blueprint().model_dump(by_alias=True)
    point = stored["targets"][0]["chunks"][0]["points"][0]
    point["board"][0]["circle"] = "steady pace"
    point["board"][1]["circle"] = "Fluency"
    plan = BlueprintV3.model_validate(stored)
    board = plan.targets[0].chunks[0].points[0].board
    assert board and all(item.circle == "" for item in board)
    assert all(mark["kind"] != "circle" for item in board for mark in item.marks())


def test_a_heading_goes_up_plain_and_comes_back_over_a_part_the_lesson_returns_to():
    """A heading is set apart by its size, with no highlighter swipe (TCY: "repeats
    highlights"). It is refused only over content already under it: a part the lesson
    comes back to gets its own heading again, never the last part's (TCY: "Process
    Diagram" over a map)."""
    import asyncio
    from types import SimpleNamespace

    from tutor_agent.continuous_board import ContinuousBoard

    sent: list[dict] = []

    async def publish_board(commands, replace=False):
        sent.extend(commands)

    board = ContinuousBoard(SimpleNamespace(publish_board=publish_board))

    async def run():
        await board.heading("Worked Example 1 - Bar Chart")
        await board.heading("Worked Example 1 - Bar Chart")
        await board.heading("Practice 2 - Map")
        await board.heading("Worked Example 1 - Bar Chart")

    asyncio.run(run())
    texts = [c["text"] for c in sent if c.get("op") == "text"]
    assert texts == [
        "Worked Example 1 - Bar Chart", "Practice 2 - Map", "Worked Example 1 - Bar Chart",
    ]
    assert not any(c.get("marks") for c in sent)


def test_words_already_marked_are_not_marked_again():
    import asyncio
    from types import SimpleNamespace

    from tutor_agent.continuous_board import ContinuousBoard

    sent: list[dict] = []

    async def publish_board(commands, replace=False):
        sent.extend(commands)

    board = ContinuousBoard(SimpleNamespace(publish_board=publish_board))

    async def run():
        await board.write("Select three key features")
        first = await board.mark("highlight", "key features")
        again = await board.mark("highlight", "key features")
        ring = await board.mark("circle", "key features")
        return first, again, ring

    assert asyncio.run(run()) == (True, True, True)
    strokes = [c for c in sent if c.get("op") != "text"]
    assert len(strokes) == 2  # one highlight, one ring: the repeat drew nothing


def test_short_notes_are_written_across_the_board_before_it_moves_down():
    import asyncio

    from tutor_agent.continuous_board import MARGIN, NOTE_ROW_COLUMNS, ContinuousBoard

    class Publisher:
        async def publish_board(self, commands, replace=False):
            pass

    async def run():
        board = ContinuousBoard(Publisher())
        board.start_step("s1")
        await board.write("Chunks beat single words")
        await board.write("Hold it as blocks")
        await board.write("Keep your voice moving")
        await board.write(
            "A long note that explains the whole idea in many words and so cannot share a "
            "row with anything else on the board at all"
        )
        await board.write("Short again")
        await board.write("What matters most to you?", flow=False)
        return [(c["text"], c["x"], c["y"]) for c in board.commands if c["op"] == "text"]

    rows = asyncio.run(run())
    first, second, third = rows[0], rows[1], rows[2]
    # Two to a row: the second sits beside the first, the third starts the next row.
    assert NOTE_ROW_COLUMNS == 2
    assert first[1] == MARGIN and second[1] > first[1] and second[2] == first[2]
    assert third[1] == MARGIN and third[2] > first[2]
    # A long note and a question each take their own line, from the margin.
    long_rows = [r for r in rows if r[0].startswith(("A long note", "row with"))]
    assert all(r[1] == MARGIN and r[2] > third[2] for r in long_rows)
    question = rows[-1]
    short_again = rows[-2]
    assert question[1] == MARGIN and question[2] > short_again[2]
