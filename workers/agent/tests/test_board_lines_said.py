"""What is said and what is written sync, and nothing is drawn unspoken (user decision,
18 Oct 2026). A row token the model's own sentence follows draws its row with that
sentence, and so do row tokens back to back before one sentence: each goes up with it
(live, 5 Nov 2026, session e4a587d2). A bare row token (another kind of token at once, or
the end of the turn) draws nothing and is logged, so its chunk's card, put again, lists the
row as still to write. Code never puts a row's words into the tutor's mouth."""

from __future__ import annotations

from types import SimpleNamespace

from support import _noop, _stream, _table_item, _target, blueprint, speak
from support import _tone_live as _live
from tutor_agent.lesson.board_speech import (
    ASK_TOKEN,
    ROW_AT_END,
    ROW_FOLLOWED_BY_TOKEN,
    RowWriter,
    rows_unsaid,
    trailing_row_tokens,
)
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.prompts import TONE_PREFIX, ask_card


def test_a_row_token_with_its_own_sentence_stays_and_a_bare_one_goes():
    text, bare = rows_unsaid("[[s1b2.2]] one sentence [[s1b2.3]] [[s1b2.4]]")
    assert text.split() == ["[[s1b2.2]]", "one", "sentence"]
    assert bare == [("s1b2.3", ROW_AT_END), ("s1b2.4", ROW_AT_END)]
    # Back to back before one sentence, both go up with it.
    said = "[[s1b2.2]] one sentence [[s1b2.3]] [[s1b2.4]] more words."
    assert rows_unsaid(said) == (said, [])
    # A table cell is a row token too; a title, a note or an ask mark is not judged here.
    assert rows_unsaid("[[s1b3.1.1]] [[ask]] A and B?") == (
        " [[ask]] A and B?", [("s1b3.1.1", ROW_FOLLOWED_BY_TOKEN)]
    )
    assert rows_unsaid("[[s1b2]] [[ask]] Which one?") == ("[[s1b2]] [[ask]] Which one?", [])


def test_row_tokens_back_to_back_before_one_sentence_go_up_with_it():
    # Live, 5 Nov 2026 (session e4a587d2, ledger 2.1 and 11.1): "25 seconds to study" and
    # "Stress key information" were said in the sentence after their tokens and logged as
    # never said, because another row token came straight after each.
    said = ("[[t1c1b2]] [[t1c1b2.1]] [[t1c1b2.2]] You get twenty-five seconds to study the "
            "image and then you have forty seconds to speak about it.")
    assert rows_unsaid(said) == (said, [])
    said = ("[[t2c4b1]] [[t2c4b1.1]] [[t2c4b1.2]] [[t2c4b1.3]] A response sounds natural "
            "when you group words into meaningful phrases, stress the information that "
            "matters and keep clear of hesitations or false starts.")
    assert rows_unsaid(said) == (said, [])
    # Cells too; a run that ends on another kind of token, or on nothing, draws nothing.
    assert rows_unsaid("[[s1b3.1.1]] [[s1b3.1.2]] A and B.") == (
        "[[s1b3.1.1]] [[s1b3.1.2]] A and B.", []
    )
    text, bare = rows_unsaid("Next. [[s1b2.2]] [[s1b2.3]] [[ask]] Which one?")
    assert text.split() == ["Next.", "[[ask]]", "Which", "one?"]
    assert bare == [("s1b2.2", ROW_FOLLOWED_BY_TOKEN), ("s1b2.3", ROW_FOLLOWED_BY_TOKEN)]
    assert rows_unsaid("Done. [[s1b2.2]] [[s1b2.3]]")[1] == [
        ("s1b2.2", ROW_AT_END), ("s1b2.3", ROW_AT_END),
    ]


def test_a_row_token_a_sentence_ends_on_is_carried_to_the_next_sentence():
    assert trailing_row_tokens("Content is what you say [[s1b2.2]].") == (
        "Content is what you say.", "[[s1b2.2]]"
    )
    assert trailing_row_tokens("Content. [[s1b2.2]] [[s1b2.3]]") == (
        "Content.  ", "[[s1b2.2]] [[s1b2.3]]"
    )
    text = "[[s1b2.1]] Content is what you say."
    assert trailing_row_tokens(text) == (text, "")


def _at_list_step(live) -> str:
    """Make the lesson's first beat current (its first chunk's board carries the s1b2
    list) and return the header lines that beat's stream opens with."""
    beat = live.engine.opening()
    assert any(i.id == "s1b2" for i in beat.board)
    live.current = beat
    return f"{TONE_PREFIX} cheerful\n"


def test_the_live_stream_draws_a_row_with_its_sentence_and_nothing_for_a_bare_token():
    tones: list[str] = []
    live = _live(tones, blueprint(stated=False))
    head = _at_list_step(live)
    out = _stream(
        live,
        [
            f"{head}[[s1b2]] Three things. [[s1b2.1]] Content is what you say. ",
            "[[s1b2.2]] Pronunciation is next. [[s1b2.3]] [[ask]] Which worries you most?",
        ],
    )
    assert "[[s1b2.2]] Pronunciation is next." in out
    assert "[[s1b2.3]]" not in out and "Fluency" not in out  # drawn nothing, said nothing
    assert out.rstrip().endswith("[[ask]] Which worries you most?")


def test_the_live_stream_carries_a_trailing_row_token_to_the_sentence_that_follows():
    tones: list[str] = []
    live = _live(tones, blueprint(stated=False))
    head = _at_list_step(live)
    out = _stream(
        live,
        [
            f"{head}[[s1b2]] Three things. [[s1b2.1]] Content is what you say [[s1b2.2]]. ",
            "Pronunciation comes next. [[s1b2.3]]",
        ],
    )
    assert "Content is what you say. [[s1b2.2]] Pronunciation comes next." in out
    assert "[[s1b2.3]]" not in out and "Fluency" not in out


def test_the_lab_finisher_leaves_a_bare_row_unrevealed_for_the_next_card():
    engine = LessonEngine(blueprint(stated=False), learner_name="Rakesh")
    beat = engine.opening()
    assert [item.id for item in beat.board] == ["s1b1", "s1b2"]
    turn = speak(
        engine,
        beat,
        "[[s1b2]] Three things. [[s1b2.1]] Content is what you say. [[s1b2.3]] "
        "Fluency is the steady pace. [[s1b2.2]] [[ask]] Which of these worries you?",
    )
    # The turn ends on s1c2's check, whose question goes up as it is asked.
    rows = [item.id for item in turn.reveals if not item.id.startswith(ASK_TOKEN)]
    assert rows == ["s1b2", "s1b2.1", "s1b2.3"]
    assert turn.rejected_tokens == []
    assert "Pronunciation" not in turn.speech
    # The chunk's card, put again, lists the bare row as still to write.
    card = engine._teach_beat(0, beat.policy).card
    assert "[[s1b2.2]]" in card and "still to write" in card
    assert "[[s1b2.1]]" not in card and "[[s1b2.3]]" not in card


def test_the_ask_card_asks_the_question_alone():
    card = ask_card("What have you seen before?")
    assert "the question alone" in card and "no number" in card


# -- tables: a cell is written as it is said ----------------------------------------------


def test_a_table_is_written_cell_by_cell_with_row_and_column_tokens():
    item = _table_item()
    assert item.parts() == 2 and item.pieces() == 6
    assert item.piece_index("1.1") == 1 and item.piece_index("2.3") == 6
    assert item.piece_index("3.1") is None and item.piece_index("1.4") is None
    assert item.piece_index("2") is None  # a bare line number names no cell
    assert item.piece_token(4) == "2.1" and item.piece_phrase(4) == "C"
    assert item.piece_row("2.3") == 2


def test_the_renderer_draws_the_grid_first_and_each_cells_words_as_their_own_part():
    from tutor_agent.board import render_table

    commands = render_table("Who cooks", ["Mother", "Daughter"], [["A", "B"], ["C", "D"]])
    rects = [c for c in commands if c["op"] == "rect"]
    assert rects and all(c["_part"] == 0 for c in rects)
    words = {c["text"]: c["_part"] for c in commands if c["op"] == "text"}
    assert words["Mother"] == 0 and words["Daughter"] == 0  # the header row goes with the grid
    assert words["A"] == 1 and words["B"] == 2 and words["C"] == 3 and words["D"] == 4


def test_a_bare_cell_token_draws_nothing_and_says_nothing():
    said = "[[s1b3.1.2]] So that is the first row. [[s1b3.1.1]] [[ask]] Which one?"
    text, bare = rows_unsaid(said)
    assert text.split() == [
        "[[s1b3.1.2]]", "So", "that", "is", "the", "first", "row.", "[[ask]]", "Which", "one?",
    ]
    assert bare == [("s1b3.1.1", ROW_FOLLOWED_BY_TOKEN)]
    text = "[[s1b3.1.3]] And their speciality is cooking."
    assert rows_unsaid(text) == (text, [])


def test_the_engine_reveals_a_cell_by_its_row_and_column():
    from tutor_agent.lesson.engine import Beat

    item = _table_item()
    engine = LessonEngine(blueprint(stated=False), learner_name="Rakesh")
    beat = Beat("teach", "", "s1", board=(item,))
    cell = engine.reveal(beat, "s1b3.2.3")
    assert cell is not None and cell.id == "s1b3.2.3" and cell.piece_index("2.3") == 6
    assert engine.reveal(beat, "s1b3.2.3") is None  # once
    assert engine.reveal(beat, "s1b3.3.1") is None  # no such row


def test_the_table_card_has_each_row_explained_by_what_it_shows():
    # Live, 14 Oct 2026: a listing with quotes and pipes was read aloud as speech. TCY #11
    # (live, 10 Nov 2026): a tutor narrated a table's columns and cells one by one. A table
    # is explained by what it shows: a row's tokens go together before the one sentence
    # about that row, and its cells are data to read, never a line to say.
    first = _target("s1", "Not a race")
    first["chunks"][0]["points"][0]["board"] = [_table_item().model_dump(by_alias=True)]
    engine = LessonEngine(blueprint(targets=[first, _target("s2", "Thought groups")],
                                    stated=False))
    [line] = [line for line in engine.opening().card.splitlines() if "[[s1b3]]" in line]
    assert " | " not in line and '"A"' not in line
    assert "(its columns: Mother, Daughter, Speciality), then explained by what it shows" in line
    assert ("each row's tokens together right before the ONE sentence that says what that "
            "row tells them, never its cells or columns read out") in line
    assert ("row 1: [[s1b3.1.1]] [[s1b3.1.2]] [[s1b3.1.3]] (Mother: A; Daughter: B; "
            "Speciality: cooking)") in line
    assert "row 2:" in line and "Speciality: baking)" in line
    assert "cell by cell, each said" not in line and "ties it to its row" not in line
    # Said that way, every cell of the row stays to be drawn with that sentence.
    said = "[[s1b3.1.1]] [[s1b3.1.2]] [[s1b3.1.3]] A's daughter B is the one who cooks."
    assert rows_unsaid(said) == (said, [])


# -- a row goes up when its words are said after the title token (18 Oct 2026) ------------

IMAGE_TYPES = ["graph", "chart", "table", "map", "photograph", "process diagram"]
SAID_TYPES = [
    "The image may be a graph.", "Or a chart.", "Or a table.", "A map as well.",
    "Sometimes a photograph.", "And sometimes a process diagram.",
]


def _image_types_engine() -> LessonEngine:
    target = _target("s1", "Describe Image")
    target["chunks"][0]["points"][0]["board"][1]["title"] = "The image may be a..."
    target["chunks"][0]["points"][0]["board"][1]["lines"] = list(IMAGE_TYPES)
    return LessonEngine(
        blueprint(targets=[target, _target("s2", "Thought groups")], stated=False),
        learner_name="Rakesh",
    )


def test_a_list_row_goes_up_with_the_sentence_that_says_its_words():
    # Live, 18 Oct 2026: the title went up and six sentences named the six types with no
    # row tokens; nothing was drawn under the title.
    engine = _image_types_engine()
    beat = engine.opening()
    assert "s1b2" in [item.id for item in beat.board]
    events: list[dict] = []
    engine._brain = lambda event, **fields: events.append({"event": event, **fields})
    turn = speak(engine, beat, "[[s1b2]] " + " ".join(SAID_TYPES) + " Which one worries you?")
    rows = [item.id for item in turn.reveals if not item.id.startswith(ASK_TOKEN)]
    assert rows == ["s1b2", *(f"s1b2.{n}" for n in range(1, 7))]
    assert turn.speech == " ".join(SAID_TYPES) + " Which one worries you?"
    said = [(e["token"], e["text"]) for e in events if e["event"] == "row_said"]
    assert said == [(f"s1b2.{n}", sentence) for n, sentence in enumerate(SAID_TYPES, start=1)]
    # A sentence that names no row draws nothing; a row token the model wrote still draws.
    other = _image_types_engine()
    beat = other.opening()
    turn = speak(
        other, beat,
        "[[s1b2]] There are six kinds. [[s1b2.4]] One of them you will know well. "
        "The first is a graph. Which one worries you?",
    )
    rows = [item.id for item in turn.reveals if not item.id.startswith(ASK_TOKEN)]
    assert rows == ["s1b2", "s1b2.4", "s1b2.1"]


def test_the_live_stream_puts_a_row_up_as_its_words_are_said():
    engine = _image_types_engine()
    live = LiveLesson(
        engine.blueprint, state=SimpleNamespace(speak_in=lambda locale: None, paused=False),
        learner_name="Rakesh", session_seconds=None, start_reply=_noop,
        schedule=lambda coro: coro.close(), session_id="test",
    )
    live.current = live.engine.opening()
    events: list[dict] = []
    live._brain = lambda event, **fields: events.append({"event": event, **fields})
    out = _stream(
        live,
        [
            f"{TONE_PREFIX} cheerful\n[[s1b2]] The image may be a graph. Or a chart. ",
            "Or a table. A map as well. Sometimes a photo", "graph. And sometimes a process ",
            "diagram. [[ask]] Which one worries you?",
        ],
    )
    for n, sentence in enumerate(SAID_TYPES, start=1):
        assert f"[[s1b2.{n}]] {sentence}" in out
    assert out.index("[[s1b2]]") < out.index("[[s1b2.1]]")
    assert "[[s1b2." not in out.split("[[ask]]")[1]
    assert [(e["token"], e["text"]) for e in events if e["event"] == "row_said"] == [
        (f"s1b2.{n}", sentence) for n, sentence in enumerate(SAID_TYPES, start=1)
    ]


def test_function_words_are_literal_lesson_content_for_row_matching():
    from tutor_agent.lesson.blueprint import BoardItem

    item = BoardItem(id="s1b2", kind="key_points", title="Articles", lines=["a", "an", "the"])
    writer = RowWriter(lambda ident: item if ident == item.id else None)
    assert writer.feed("[[s1b2]] Articles.") == "[[s1b2]] Articles."
    assert writer.feed("Say a.") == "[[s1b2.1]] Say a."
    assert writer.feed("Then an.") == "[[s1b2.2]] Then an."
    assert writer.feed("Finally the.") == "[[s1b2.3]] Finally the."
    assert writer.feed("Say a again.") == "Say a again."


def test_row_tokens_are_not_words_spoken_for_other_rows():
    from tutor_agent.lesson.blueprint import BoardItem

    item = BoardItem(id="s1b2", kind="key_points", title="Numbers", lines=["two", "several"])
    writer = RowWriter(lambda ident: item if ident == item.id else None)
    writer.feed("[[s1b2]] Numbers.")
    assert writer.feed("[[s1b2.2]] This row.") == "[[s1b2.2]] This row."
    assert writer.said == []
