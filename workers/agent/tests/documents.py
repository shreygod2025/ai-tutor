"""TCY's lesson documents as the web reader extracts them, and a harness that rewrites
them the way another publisher would write the same lesson.

``fixtures/documents/<name>.json`` holds one reading of a PDF by the web app's own
extractor (``extractPdfLesson``): ``pages``, the pages exactly as the lesson row stores
them (each page's text with ``## `` headings and `` | `` table cells, and the pictures it
links, as ``eval/tutor_lab/ingest.ts`` prints them), and ``ir``, the DocumentIR the claim
hands the worker beside them (boxes left out). The 24 lesson PDFs are ``tmp/lesson/
StudyPlanner PDF Docs`` in the main checkout and the two concise chapters ``content/tcy``;
the PDFs are TCY's and only their readings are kept here. A document is read two ways:
from its pages' text (``pages``), and from the blocks the IR gives each page
(``ir_pages``), which is how a lesson published since the reader kept documents is read.

The harness never edits a PDF. It rewrites the extracted text and blocks, so a test can
ask what the task reader makes of the same lesson labelled in other words or with an
instruction missing.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Iterable
from functools import cache
from pathlib import Path
from typing import Any

from tutor_agent.lesson.blueprint import Task
from tutor_agent.lesson.source import LessonSource, from_sources, with_document
from tutor_agent.lesson.task_extract import ExtractedTask, extract_tasks, task_paragraph_ids
from tutor_agent.limits import LESSON

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "documents"
NAMES = tuple(sorted(path.stem for path in FIXTURES.glob("*.json")))
#: The two ways a document is read: its pages' text, or the reader's blocks.
READINGS = ("text", "blocks")

Pages = list[dict[str, Any]]


@cache
def _reading(name: str) -> str:
    return (FIXTURES / f"{name}.json").read_text(encoding="utf-8")


def pages(name: str, reading: str = "text") -> Pages:
    """The document's pages, carrying the reader's blocks for the ``blocks`` reading."""
    stored = json.loads(_reading(name))
    if reading == "blocks":
        return with_document(stored["pages"], stored["ir"])
    return stored["pages"]


def read(pages: Pages, name: str = "lesson") -> LessonSource:
    return from_sources(pages, title=name, locale="en")


def source(name: str, reading: str = "text") -> LessonSource:
    return read(pages(name, reading), name)


# -- the same pages read into blocks ------------------------------------------------------


def as_blocks(
    pages: Pages, role: Callable[[str, str], str | None] = lambda _type, _text: None
) -> Pages:
    """The pages with the DocumentIR blocks the text reads as: a heading with its level,
    a list with its items, a table with its rows, a paragraph; ``role`` gives a block's
    role from its type and text (none by default, as a reader that is not sure)."""
    src = read(pages)
    by_page: dict[str, list[dict[str, Any]]] = {}
    for block_id, found in src.blocks():
        first = found[0]
        block: dict[str, Any] = {
            "id": block_id, "page": first.page, "order": len(by_page.get(first.source_id, [])),
            "type": first.block_type,
            "text": " ".join(p.text for p in found),
            "spans": [],
            "media": [m for p in found for m in p.media],
            "confidence": 1.0,
        }
        if first.block_type == "heading":
            block["level"] = first.level
        if first.block_type == "list":
            block["items"] = [p.text for p in found]
        if first.block_type == "table":
            block["rows"] = [list(p.cells) for p in found]
        given = role(block["type"], block["text"])
        if given:
            block["role"] = given
        by_page.setdefault(first.source_id, []).append(block)
    out = copy.deepcopy(pages)
    for page in out:
        page["blocks"] = by_page.get(page["id"], [])
    return out


# -- rewriting the lesson -----------------------------------------------------------------


def rewrite(pages: Pages, change: Callable[[str], str]) -> Pages:
    """The pages with ``change`` applied to every text a reader reads: the page's text
    and, when it carries blocks, each block's text, items and cells."""
    out = copy.deepcopy(pages)
    for page in out:
        page["text"] = change(str(page.get("text") or ""))
        for block in page.get("blocks") or []:
            block["text"] = change(str(block.get("text") or ""))
            if "items" in block:
                block["items"] = [change(item) for item in block["items"]]
            if "rows" in block:
                block["rows"] = [[change(cell) for cell in row] for row in block["rows"]]
    return out


def renamed(pattern: str, replacement: str) -> Callable[[str], str]:
    compiled = re.compile(pattern)
    return lambda text: compiled.sub(replacement, text)


#: The labels another publisher writes for the same parts (the vocabulary's variants).
RENAMES: dict[str, Callable[[str], str]] = {
    "Practice Task -> Exercise": renamed(r"Practice [Tt]ask", "Exercise"),
    "Practice 1 -> Question 1": renamed(r"Practice(?: [Tt]ask)? (\d)", r"Question \1"),
    "Key: -> Solution:": renamed(r"\bKey( \(\d+\))?:", r"Solution\1:"),
    "TRANSCRIPT -> AUDIO TEXT": renamed(r"\bTRANSCRIPT\b|\bTranscript\b", "AUDIO TEXT"),
}


def without(pages: Pages, words: str, *, after: str = "") -> Pages:
    """The pages without the first printing of ``words`` that comes after ``after`` (a
    task's heading), however the page wrapped them: one instruction taken out, from the
    page's text or, when the page carries blocks, from the block that prints it."""
    pattern = re.compile(r"\s+".join(re.escape(token) for token in words.split()))
    marker = re.compile(r"\s+".join(re.escape(t) for t in after.split())) if after else None
    out = copy.deepcopy(pages)
    texts: list[tuple[dict[str, Any], str]] = []
    for page in out:
        if page.get("blocks"):
            texts += [(block, "text") for block in page["blocks"]]
        else:
            texts.append((page, "text"))
    seen = marker is None
    for holder, key in texts:
        text = str(holder.get(key) or "")
        start = 0
        if not seen and marker is not None:
            found = marker.search(text)
            if found is None:
                continue
            seen, start = True, found.end()
        match = pattern.search(text, start)
        if match is not None:
            holder[key] = text[: match.start()] + text[match.end() :]
            return out
    return out


# -- what a reading gives away ------------------------------------------------------------


#: As many consecutive words of a held-back text as the live board guard refuses, and the
#: words a short secret needs before it is recognised whole.
_HIDDEN_RUN = int(LESSON["tasks"]["taskTurns"]["hiddenRunWords"])
_LEAK_MIN_WORDS = int(LESSON["tasks"]["extract"]["leakMinWords"])
_TOKEN = re.compile(r"[\w'’-]+", re.UNICODE)


def gives_away(text: str, secret: str) -> bool:
    """``text`` is all of ``secret``, carries ``hiddenRunWords`` consecutive words of it,
    or holds a short one of ``leakMinWords`` words or more whole."""
    words = [w.casefold() for w in _TOKEN.findall(text)]
    hidden = [w.casefold() for w in _TOKEN.findall(secret)]
    if not words or not hidden:
        return False
    if words == hidden:
        return True
    if len(hidden) < _HIDDEN_RUN:
        phrase, said = f" {' '.join(hidden)} ", f" {' '.join(words)} "
        return len(hidden) >= _LEAK_MIN_WORDS and phrase in said
    runs = {tuple(hidden[i : i + _HIDDEN_RUN]) for i in range(len(hidden) - _HIDDEN_RUN + 1)}
    return any(
        tuple(words[i : i + _HIDDEN_RUN]) in runs for i in range(len(words) - _HIDDEN_RUN + 1)
    )


def secrets(task: Task) -> list[str]:
    """What a task holds back that is long enough to be recognised in other text."""
    held = [task.stimulus.hidden_text, task.model_response, task.key]
    held += [item.key for item in task.items]
    return [s for s in held if len(s.split()) >= 3]


def shown(item: ExtractedTask) -> list[str]:
    """What a prepared task shows the learner before the reveal."""
    if item.task is None:
        return []
    task = item.task
    return [
        task.instruction, task.stimulus.text, *task.stimulus.options,
        " ".join(task.stimulus.word_box),
        *(i.prompt for i in task.items),
    ]


def public(src: LessonSource, found: list[ExtractedTask]) -> list[str]:
    """What the plan may teach: every paragraph no task holds."""
    owned = task_paragraph_ids(found)
    return [p.text for p in src.paragraphs if p.id not in owned and p.role != "furniture"]


def given_away(
    held: Iterable[str], src: LessonSource, found: list[ExtractedTask]
) -> set[str]:
    """The secrets in ``held`` that the plan or a task's stimulus would show."""
    places = public(src, found) + [text for item in found for text in shown(item)]
    return {secret for secret in held if any(gives_away(text, secret) for text in places if text)}


def exposed(
    before: tuple[LessonSource, list[ExtractedTask]],
    after: tuple[LessonSource, list[ExtractedTask]],
) -> set[str]:
    """What the rewritten lesson gives away that the original did not (the document's
    own teaching may print a key; that is the document's to give)."""
    held = [s for item in before[1] if item.task is not None for s in secrets(item.task)]
    return given_away(held, *after) - given_away(held, *before)


def reading(pages: Pages) -> tuple[LessonSource, list[ExtractedTask]]:
    src = read(pages)
    return src, extract_tasks(src)
