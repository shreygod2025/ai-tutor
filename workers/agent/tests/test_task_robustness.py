"""The task reader holds on all 26 of TCY's documents however they are worded.

Three promises, each over every document in ``fixtures/documents``, read both from its
pages' text and from the web reader's blocks:

* the floor: every task ``fixtures/document-tasks.json`` lists is found under the same
  heading with the same kind, instruction, key and item keys, and its script starts with
  the same words and is never shown;
* the vocabulary: the same lessons labelled in another publisher's words (``Exercise``
  for ``Practice Task``, ``Question 1`` for ``Practice 1``, ``Solution:`` for ``Key:``,
  ``AUDIO TEXT`` for ``TRANSCRIPT``) read to the same tasks, and nothing the tutor holds
  back reaches the plan or a stimulus;
* a miss is the task's, not the lesson's: with one task's instruction taken out, every
  other task is unchanged, that task is asked with the instruction its section or its
  sibling sets or is left out and reported, and nothing is given away or refused.

The harness rewrites the extracted pages (``documents``), never a PDF.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import documents as d
from tutor_agent.lesson.task_extract import ExtractedTask, reading_problems

FLOOR = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "document-tasks.json").read_text("utf-8")
)
#: The one task the earlier reading got wrong: its transcript ran on into "The five swaps"
#: table and the scoring table after it, which became a sixth, blank item to find.
OVERRAN = ("PTE_Listening_Highlight_Incorrect_Words_Chapter", "7. Worked Example")


def tasks(found: list[ExtractedTask]) -> dict[str, ExtractedTask]:
    return {item.heading: item for item in found}


@pytest.mark.parametrize("reading", d.READINGS)
@pytest.mark.parametrize("name", d.NAMES)
def test_every_task_of_the_floor_is_found_as_it_was(name: str, reading: str) -> None:
    src, found = d.reading(d.pages(name, reading))
    assert not [p for p in reading_problems(src, found) if p.blocking]
    now = tasks(found)
    for row in FLOOR[name]:
        item = now.get(row["heading"])
        assert item is not None and item.task is not None, row["heading"]
        task = item.task
        assert (task.kind, task.role, task.instruction) == (
            row["kind"], row["role"], row["instruction"]
        )
        assert task.stimulus.hidden_text.startswith(row["scriptStart"])
        if (name, row["heading"]) == OVERRAN:
            assert row["key"].startswith(task.key) and len(task.key) < len(row["key"])
            assert [i.key for i in task.items] == row["itemKeys"][:5]
            continue
        assert task.key == row["key"]
        assert [i.key for i in task.items] == row["itemKeys"]
    for item in found:
        task = item.task
        if task is None or not task.stimulus.hidden_text:
            continue
        # The script stays with the tutor: no shown text, option or prompt carries it whole
        # (a gapped text or a summary to choose shares its words by design), and a
        # sentence to reproduce shows nothing at all.
        script = " ".join(task.stimulus.hidden_text.split())
        shown = [task.instruction, task.stimulus.text, *task.stimulus.options]
        shown += [i.prompt for i in task.items]
        assert not any(script in " ".join(text.split()) for text in shown if text)
        if task.kind == "reproduce":
            assert task.stimulus.text == ""


@pytest.mark.parametrize("reading", d.READINGS)
def test_the_highlight_incorrect_transcript_ends_where_its_tables_begin(reading: str) -> None:
    name, heading = OVERRAN
    src, found = d.reading(d.pages(name, reading))
    task = tasks(found)[heading].task
    assert task is not None
    assert "The five swaps" not in task.stimulus.hidden_text
    assert "Listener" not in task.stimulus.hidden_text
    assert len(task.items) == 5 and all(i.prompt and i.key for i in task.items)


@pytest.mark.parametrize("reading", d.READINGS)
@pytest.mark.parametrize("label", sorted(d.RENAMES))
@pytest.mark.parametrize("name", d.NAMES)
def test_another_publishers_labels_read_to_the_same_tasks(
    name: str, label: str, reading: str
) -> None:
    change = d.RENAMES[label]
    before = d.reading(d.pages(name, reading))
    after = d.reading(d.rewrite(d.pages(name, reading), change))
    assert not [p for p in reading_problems(*after) if p.blocking]
    assert len(after[1]) == len(before[1])
    for old, new in zip(before[1], after[1], strict=True):
        assert (old.task is None) == (new.task is None)
        if old.task is None or new.task is None:
            continue
        assert new.heading == change(old.heading)
        assert (new.task.kind, new.task.role) == (old.task.kind, old.task.role)
        assert new.task.instruction == change(old.task.instruction)
        assert new.task.key == change(old.task.key)
        assert [i.key for i in new.task.items] == [change(i.key) for i in old.task.items]
        assert new.task.stimulus.hidden_text == change(old.task.stimulus.hidden_text)
    assert d.exposed(before, after) == set()


def _instruction_cases() -> list[tuple[str, str, str]]:
    """Each document's last practice task whose instruction the block itself prints, read
    each way."""
    cases = []
    for reading in d.READINGS:
        for name in d.NAMES:
            src, found = d.reading(d.pages(name, reading))
            printed = [
                item for item in found
                if item.task is not None and item.task.role == "practice"
                and " ".join(item.task.instruction.split()[:6]) in src.text(item.paragraph_ids)
            ]
            if printed:
                cases.append((name, printed[-1].heading, reading))
    return cases


@pytest.mark.parametrize(("name", "heading", "reading"), _instruction_cases())
def test_a_missing_instruction_leaves_out_one_task_at_most(
    name: str, heading: str, reading: str
) -> None:
    before = d.reading(d.pages(name, reading))
    target = tasks(before[1])[heading]
    assert target.task is not None
    after = d.reading(d.without(d.pages(name, reading), target.task.instruction, after=heading))
    assert after[0].text() != before[0].text()
    # Nothing blocks and nothing the tutor holds back is shown.
    assert not [p for p in reading_problems(*after) if p.blocking]
    assert d.exposed(before, after) == set()
    # A practice section that is one task by its instruction alone (Read Aloud's "Quick
    # Practice") is taught as it is without one: its questions stay the document's.
    if heading not in tasks(after[1]):
        headings = {p.id for p in before[0].paragraphs if p.kind == "heading"}
        assert target.task.kind == "read_aloud" and target.paragraph_ids[0] in headings
        assert [i.heading for i in after[1]] == [
            i.heading for i in before[1] if i.heading != heading
        ]
        return
    # Every other task is read exactly as before.
    assert [i.heading for i in after[1]] == [i.heading for i in before[1]]
    for old, new in zip(before[1], after[1], strict=True):
        if old.heading != heading:
            assert _content(new) == _content(old)
    # The task itself is asked with the instruction its document frames it with, or is
    # left out with a warning; its paragraphs stay the task's either way.
    hit = tasks(after[1])[heading]
    assert hit.paragraph_ids
    if hit.task is None:
        assert [p.severity for p in hit.problems] == ["warning"]
    else:
        assert hit.task.kind == target.task.kind


def _content(item: ExtractedTask) -> tuple[object, ...]:
    task = item.task
    if task is None:
        return (item.heading, None)
    return (
        task.kind, task.instruction, task.procedure, task.key, task.stimulus.hidden_text,
        task.stimulus.text, task.stimulus.options, [(i.prompt, i.key) for i in task.items],
        task.model_response,
    )


def test_the_missing_instruction_cases_cover_both_families() -> None:
    names = {name for name, _heading, reading in _instruction_cases() if reading == "blocks"}
    assert len(names) >= 20
    assert "PTE_Academic_Read_Aloud_Lesson" in names
    assert "PTE_Reading_Reorder_Paragraph_Chapter" in names
