"""What the document reader and the board give every plan: paragraphs that keep every
word, headings, a board item the renderer can draw, and where a segment's notes go."""

from __future__ import annotations

from tutor_agent.lesson.blueprint import BoardItem, board_problems
from tutor_agent.lesson.source import from_sources

PAGE = """PTE Read Aloud
The core idea: Read Aloud is not a race. A strong response combines accurate words
and a smooth flow.
Fluency: Keep the Sentence Moving
Fluency does not mean speaking fast. It means maintaining continuity at a natural pace.
Quick Practice
Renewable energy technologies have developed rapidly in recent decades, allowing
many countries to reduce dependence.
Before you read: Which words might slow you down? Where would you take one quick breath?
Remember: Read Aloud is not a race. Fluency means continuity at a natural pace, with
accurate words and a smooth flow.
"""


def source():
    return from_sources([{"id": "p1", "text": PAGE}], title="Read Aloud", locale="en")


def test_paragraphs_keep_every_word_and_mark_what_the_learner_does():
    src = source()
    assert " ".join(p.text for p in src.paragraphs).split() == PAGE.split()
    practice = [p.text.split()[0] for p in src.paragraphs if p.practice]
    # The passage and its questions, one paragraph per question, not the summary box.
    assert practice == ["Renewable", "Before", "Where"]


def test_sentence_case_headings_with_a_colon_are_headings_and_open_practice():
    """A handout written in sentence case ("Exercise: fill in the gap") still splits at its
    headings, so the practice under one is marked as what the learner does; a labelled
    item ("Examples: at noon, at night.") is still an item."""
    from tutor_agent.lesson.source import split_page

    page = (
        "On: days and dates\n"
        "Use on for a particular day or date.\n"
        "Examples: on Monday, on Friday morning, on my birthday.\n"
        "Exercise: fill in the gap\n"
        "Choose at, on or in for each sentence. Say the whole sentence aloud.\n"
        "1. The meeting starts ___ nine o'clock.\n"
        "Your turn: read it aloud\n"
        "Now read this short paragraph aloud once, slowly.\n"
    )
    kinds = [(kind, text.split(":")[0]) for kind, text in split_page(page)]
    assert kinds == [
        ("heading", "On"),
        ("text", "Use on for a particular day or date."),
        ("item", "Examples"),
        ("heading", "Exercise"),
        ("text", "Choose at, on or in for each sentence. Say the whole sentence aloud."),
        ("item", "1. The meeting starts ___ nine o'clock."),
        ("heading", "Your turn"),
        ("text", "Now read this short paragraph aloud once, slowly."),
    ]
    # A labelled line wrapped mid-list is not a heading.
    wrapped = "Examples: at 7 o'clock, at noon,\nat midnight and at night.\n"
    assert [kind for kind, _ in split_page(wrapped)] == ["item"]


def test_a_board_item_is_rejected_unless_the_board_can_draw_it():
    ragged = BoardItem(
        id="b", kind="table", title="Scores", headers=["Area", "Lowers it"], rows=[["Content"]]
    )
    assert any("one cell per header" in p for p in board_problems(ragged, "b"))
    # Length is the compiler's call; only what cannot be drawn comes back.
    long_note = BoardItem(id="n", kind="note", text=" ".join(["word"] * 40))
    assert board_problems(long_note, "n") == []
    assert board_problems(BoardItem(id="e", kind="note", text="  "), "e")
    good = BoardItem(
        id="g",
        kind="flow",
        title="Prepare",
        steps=["Scan", "Mark risks", "Read forward"],
        circle="Mark risks",
    )
    assert board_problems(good, "g") == []


def test_the_dev_transcript_is_off_unless_a_folder_is_set(tmp_path):
    from tutor_agent.dev_transcript import append_turn

    append_turn("", "s", "assistant", "Hello", interrupted=False)
    assert not list(tmp_path.iterdir())
    append_turn(str(tmp_path), "s", "assistant", "All right, let's go.", interrupted=False)
    append_turn(str(tmp_path), "s", "user", "ready", interrupted=False)
    text = (tmp_path / "transcript-s.md").read_text(encoding="utf-8")
    assert "**Tutor**" in text and "All right, let's go." in text and "**Learner**" in text
