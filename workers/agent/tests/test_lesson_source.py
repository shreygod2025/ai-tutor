"""A lesson source: the paragraphs the compiler plans over, from a page's text or from
the blocks the web reader understood it as (DocumentIR, ``docs/reference/tasks.md``).

A paragraph keeps its ``P<n>`` id (the id plans, coverage and the ledger cite) and carries
the block it came from: its id, type, heading level, page, role, confidence, emphasis and
a table row's cells. Read from blocks or from text, the same document gives the same
paragraphs and the same tasks.
"""

from __future__ import annotations

import hashlib

import pytest

import documents as d
from tutor_agent.lesson.source import HEADING_MARK, from_sources, unmarked, with_document
from tutor_agent.lesson.task_extract import extract_tasks, reading_problems
from tutor_agent.limits import LESSON


def test_the_worker_acts_on_every_reader_grade_but_a_guess() -> None:
    """The web reader grades its roles (``lesson.document.confidence``); the worker counts a
    role from ``roleMinConfidence``, which is the weakest grade it acts on."""
    grades = LESSON["document"]["confidence"]
    floor = LESSON["tasks"]["extract"]["roleMinConfidence"]
    assert grades["guess"] < floor == grades["weak"]
    assert all(value >= floor for name, value in grades.items() if name != "guess")


def text_page(text: str) -> list[dict[str, object]]:
    return [{"id": "page-1", "text": text}]


# -- read from text ----------------------------------------------------------------------


def test_a_page_of_text_keeps_its_paragraph_ids_and_names_its_blocks() -> None:
    src = from_sources(
        text_page(
            f"{HEADING_MARK}How marks are awarded\n"
            "Each item is scored on content and form.\n"
            "• Content: the words you say.\n"
            "•  Form: how many sentences.\n"
            "The five swaps\n"
            "Speaker says | On screen | Family\n"
            "○ expensive | extensive | Same start\n"
        ),
        title="t", locale="en",
    )
    heading, text, first, second, caption, header, row = src.paragraphs
    assert [p.id for p in src.paragraphs] == [f"P{n}" for n in range(1, 8)]
    assert (heading.kind, heading.level, heading.document_heading) == ("heading", 2, True)
    assert heading.block_id == "b1-1" and text.block_id == "b1-2" and text.page == 1
    # A list's items are one block; their bullet marks are not the document's words.
    assert first.block_id == second.block_id == "b1-3" and first.block_type == "list"
    assert (first.text, second.text) == ("Content: the words you say.", "Form: how many sentences.")
    # A short line set over a table is its title, never the end of the text above.
    assert (caption.kind, caption.level, caption.document_heading) == ("heading", 3, False)
    assert header.block_id == row.block_id and row.block_type == "table"
    assert row.cells == ("expensive", "extensive", "Same start")
    assert row.text == "expensive | extensive | Same start"
    assert src.resolve(["b1-3"]) == [first.id, second.id]
    assert src.resolve(["P1", "b1-5"]) == ["P1", header.id, row.id]
    assert [block for block, _found in src.blocks()] == [
        "b1-1", "b1-2", "b1-3", "b1-4", "b1-5",
    ]


def test_a_page_of_text_keeps_the_digest_it_had() -> None:
    page = text_page("Polite Requests\nUse could to turn a command into a polite request.\n")
    digest = hashlib.sha256(
        b"page-1\0" + str(page[0]["text"]).encode("utf-8") + b"\0"
    ).hexdigest()
    assert from_sources(page, title="t", locale="en").digest == digest


@pytest.mark.parametrize(
    ("heading", "practice"),
    [
        ("Understand the task", False),
        ("How the task works", False),
        ("1. Question Type Overview", False),
        ("3. What the Task Is Really Testing", False),
        ("Practice questions", True),
        ("8. Practice Task 1", True),
        ("Quick Practice", True),
        ("Exercise: fill in the gap", True),
        ("Exercise 2", True),
    ],
)
def test_practice_is_read_from_the_start_of_a_heading(heading: str, practice: bool) -> None:
    """The word "task" inside a heading that teaches ("Understand the task") marks
    nothing the learner does; a practice section's own words at its start do."""
    src = from_sources(
        text_page(f"{HEADING_MARK}{heading}\nRead the sentence and note its rhythm.\n"),
        title="t", locale="en",
    )
    assert src.paragraphs[1].practice is practice


def test_unmarked_takes_off_drawn_marks_and_keeps_the_words() -> None:
    assert unmarked("○ A") == "A"
    assert unmarked("  ") == ""
    assert unmarked("• Keep the pace") == "Keep the pace"
    assert unmarked("-5 degrees") == "-5 degrees"
    assert unmarked("✓") == "✓"


# -- read from blocks --------------------------------------------------------------------


def ir_page(*blocks: dict[str, object], media: list[dict[str, str]] | None = None):
    page: dict[str, object] = {"id": "page-2", "text": "", "blocks": list(blocks)}
    if media is not None:
        page["media"] = media
    return [page]


def test_a_page_the_reader_understood_is_read_from_its_blocks() -> None:
    src = from_sources(
        ir_page(
            {"id": "b2-1", "page": 2, "type": "heading", "level": 1, "text": "Read Aloud",
             "role": "teach", "confidence": 0.95},
            {"id": "b2-2", "page": 2, "type": "paragraph",
             "text": "Never restart a sentence once you begin.",
             "spans": [{"text": "Never restart", "bold": True}, {"text": "a sentence"}],
             "role": "teach", "confidence": 0.9},
            {"id": "b2-3", "page": 2, "type": "list", "text": "",
             "items": ["• Scan the passage.", "Mark the risks."], "role": "teach",
             "confidence": 0.8},
            {"id": "b2-4", "page": 2, "type": "table", "text": "", "headerRows": 1,
             "rows": [["Trait", "Scale"], ["Content", "0-3"]], "confidence": 0.9},
            {"id": "b2-5", "page": 2, "type": "figure", "text": "", "media": ["M1"]},
            {"id": "b2-6", "page": 2, "type": "paragraph", "text": "PTE Academic · Read Aloud",
             "role": "furniture", "confidence": 1},
            {"id": "b2-7", "page": 2, "type": "paragraph",
             "text": "Describe the chart in your own words.", "role": "instruction",
             "confidence": 0.9},
        ),
        title="t", locale="en",
    )
    by_block = {p.block_id: p for p in reversed(src.paragraphs)}
    heading = by_block["b2-1"]
    assert (heading.id, heading.kind, heading.level, heading.page) == ("P1", "heading", 1, 2)
    assert heading.document_heading and heading.role == "teach" and heading.confidence == 0.95
    rule = by_block["b2-2"]
    assert [(e.text, e.bold) for e in rule.emphasis] == [("Never restart", True)]
    items = [p for p in src.paragraphs if p.block_id == "b2-3"]
    assert [p.text for p in items] == ["Scan the passage.", "Mark the risks."]
    assert {p.kind for p in items} == {"item"}
    rows = [p for p in src.paragraphs if p.block_id == "b2-4"]
    assert [(p.cells, p.header) for p in rows] == [
        (("Trait", "Scale"), True), (("Content", "0-3"), False),
    ]
    # A figure with no caption: the text under it carries its picture.
    assert by_block["b2-6"].role == "furniture" and not by_block["b2-6"].practice
    instruction = by_block["b2-7"]
    assert instruction.practice  # what the learner does, by its role
    assert src.resolve(["b2-4"]) == [p.id for p in rows]


def test_a_figure_without_a_caption_lends_its_picture_to_the_text_after_it() -> None:
    src = from_sources(
        ir_page(
            {"id": "b2-1", "page": 2, "type": "figure", "text": "", "media": ["M1"]},
            {"id": "b2-2", "page": 2, "type": "paragraph", "text": "The chart compares holidays."},
            media=[{"id": "M1", "kind": "image", "assetId": "a1"}],
        ),
        title="t", locale="en",
    )
    (paragraph,) = src.paragraphs
    assert paragraph.media == ("M1",) and paragraph.block_id == "b2-2"
    assert [m.id for m in src.media] == ["M1"]


def test_what_the_reader_understood_changes_the_digest() -> None:
    blocks = ir_page({"id": "b2-1", "page": 2, "type": "paragraph", "text": "One idea."})
    other = ir_page(
        {"id": "b2-1", "page": 2, "type": "paragraph", "text": "One idea.", "role": "example"}
    )
    assert (
        from_sources(blocks, title="t", locale="en").digest
        != from_sources(other, title="t", locale="en").digest
    )


def test_the_claims_document_gives_each_page_its_blocks() -> None:
    """The claim hands the worker the DocumentIR beside the pages: page ``page-<n>`` is
    read from the blocks of page n, keeping its stored media; a page the document has no
    blocks for, and a lesson read before documents were kept, are read from their text."""
    pages = [
        {"id": "page-1", "text": "Title"},
        {"id": "page-2", "text": "Second page. {{media:M1}}",
         "media": [{"id": "M1", "kind": "image", "assetId": "a1"}]},
        {"id": "page-3", "text": "Third page, text only."},
    ]
    document = {
        "irVersion": "tutor.document-ir.v1",
        "blocks": [
            {"id": "b2-2", "page": 2, "order": 2, "type": "figure", "text": "", "media": ["M1"],
             "role": "teach", "confidence": 0.6},
            {"id": "b1-1", "page": 1, "order": 0, "type": "heading", "level": 1, "text": "Title",
             "role": "teach", "confidence": 0.7},
            {"id": "b2-1", "page": 2, "order": 1, "type": "paragraph", "text": "Second page.",
             "role": "teach", "confidence": 0.6},
        ],
        "media": [{"id": "M1", "kind": "picture", "page": 2, "label": ""}],
    }
    read = with_document(pages, document)
    assert [b["id"] for b in read[1]["blocks"]] == ["b2-1", "b2-2"]
    assert "blocks" not in read[2] and "blocks" not in pages[0]
    src = from_sources(read, title="t", locale="en")
    assert [(p.page, p.block_id, p.text, p.media) for p in src.paragraphs] == [
        (1, "b1-1", "Title", ()),
        (2, "b2-1", "Second page.", ("M1",)),
        (3, "b3-1", "Third page, text only.", ()),
    ]
    assert [m.asset_id for m in src.media] == ["a1"]
    assert with_document(pages, None) == pages


@pytest.mark.parametrize("name", d.NAMES)
def test_a_document_read_from_blocks_reads_as_it_does_from_text(name: str) -> None:
    pages = d.pages(name)
    text = d.read(pages)
    blocks = d.read(d.as_blocks(pages))
    assert [(p.id, p.kind, p.text, p.practice, p.media, p.block_id, p.cells) for p in
            blocks.paragraphs] == [
        (p.id, p.kind, p.text, p.practice, p.media, p.block_id, p.cells) for p in text.paragraphs
    ]
    assert [i.task for i in extract_tasks(blocks)] == [i.task for i in extract_tasks(text)]


# -- what a block's role tells the task reader --------------------------------------------


TASK_BLOCKS = (
    {"id": "b3-1", "page": 3, "type": "heading", "level": 2, "text": "Exercise 1"},
    {"id": "b3-2", "page": 3, "type": "paragraph", "role": "instruction", "confidence": 0.9,
     "text": "Spot the words that differ from what the speaker says."},
    {"id": "b3-3", "page": 3, "type": "paragraph", "role": "question", "confidence": 0.9,
     "text": "The cost of producing books fell drastically."},
    {"id": "b3-4", "page": 3, "type": "paragraph", "role": "script", "confidence": 0.9,
     "text": "The cost of producing books fell dramatically."},
    {"id": "b3-5", "page": 3, "type": "paragraph", "role": "furniture", "confidence": 1,
     "text": "Page 3"},
    {"id": "b3-6", "page": 3, "type": "paragraph", "role": "answer", "confidence": 0.9,
     "text": "drastically (said: dramatically)."},
    {"id": "b3-7", "page": 3, "type": "heading", "level": 2, "text": "Common mistakes"},
    {"id": "b3-8", "page": 3, "type": "paragraph", "text": "Do not click every doubt."},
)


def test_a_script_and_an_answer_the_page_prints_without_a_label_stay_the_tutors() -> None:
    src = from_sources(ir_page(*TASK_BLOCKS), title="t", locale="en")
    found = extract_tasks(src)
    (item,) = found
    task = item.task
    assert task is not None and reading_problems(src, found) == []
    assert task.instruction == "Spot the words that differ from what the speaker says."
    assert task.kind == "find_in_text"
    assert task.stimulus.text == "The cost of producing books fell drastically."
    assert task.stimulus.hidden_text == "The cost of producing books fell dramatically."
    assert task.key == "drastically (said: dramatically)."
    assert [(i.prompt, i.key) for i in task.items] == [("drastically", "dramatically")]
    assert "Page 3" not in task.stimulus.text + task.key
    # The section heading after it ends the task.
    assert src.resolve(["b3-7", "b3-8"])[0] not in item.paragraph_ids


def test_a_role_the_reader_is_unsure_of_counts_for_nothing() -> None:
    unsure = [
        {**block, "confidence": 0.3} if block.get("role") == "script" else block
        for block in TASK_BLOCKS
    ]
    src = from_sources(ir_page(*unsure), title="t", locale="en")
    (item,) = extract_tasks(src)
    assert item.task is not None and item.task.stimulus.hidden_text == ""


def test_a_script_no_task_holds_stops_the_lesson() -> None:
    src = from_sources(
        ir_page(
            {"id": "b4-1", "page": 4, "type": "heading", "level": 2, "text": "Listening"},
            {"id": "b4-2", "page": 4, "type": "paragraph", "role": "script", "confidence": 0.9,
             "text": "Bees dance to show where the flowers are."},
        ),
        title="t", locale="en",
    )
    found = extract_tasks(src)
    assert found == []
    (problem,) = reading_problems(src, found)
    assert problem.blocking and problem.paragraph_id == "P2"


def test_a_transcript_relabelled_but_marked_by_its_role_stays_hidden() -> None:
    """Remove every transcript label from Highlight Incorrect Words and let the reader's
    role say what the blocks are: the scripts stay the tutor's."""
    name = "PTE_Listening_Highlight_Incorrect_Words_Chapter"
    _src, before = d.reading(d.pages(name))
    scripts = {
        " ".join(item.task.stimulus.hidden_text.split()[:6])
        for item in before if item.task is not None and item.task.stimulus.hidden_text
    }

    def role(_type: str, text: str) -> str | None:
        return "script" if any(text.startswith(s) for s in scripts) else None

    labelled = d.as_blocks(d.pages(name), role)
    unlabelled = d.rewrite(
        labelled, d.renamed(r"^(TRANSCRIPT|What the speaker says:)$", "")
    )
    after = d.reading(unlabelled)
    assert not [p for p in reading_problems(*after) if p.blocking]
    held = [item.task.stimulus.hidden_text for item in after[1] if item.task is not None]
    assert all(held) and len(held) == 3
    assert d.exposed((_src, before), after) == set()
