"""A lesson source as numbered paragraphs: the unit the compiler plans over and cites.

A page arrives in one of two shapes. A page the web reader understood carries its
``blocks`` (DocumentIR, ``docs/reference/tasks.md``): headings with their level, paragraphs,
lists with their items, tables with their rows, figures, callouts and labels, each with its
emphasis, its role for the learner and how sure the reader is of both. A page without
blocks (a lesson stored before the reader emitted them, a plain text upload, a test page)
is hard-wrapped text, and its paragraphs, headings, list items and table rows are read
from the text. Both become the same ``Paragraph``: a stable id, a kind, and what the
document says about the block it came from, so the compiler can assign every part of the
document to exactly one segment and a quoted example can be checked against its page.
This module is deterministic and model-free.

A paragraph's id is ``P<n>``, numbered across the document: the id plans, coverage and
the session ledger cite. ``block_id`` is the id of the block it came from (``b<page>-<n>``,
the reader's own id when the page carried blocks): a list's items, a table's rows and the
questions of one practice block are paragraphs of one block. ``LessonSource.resolve``
takes either id.

A recording or an image the document links to is marked in the text where the link sits
(``{{media:A1}}``), or named on its block, and described beside it (``source["media"]``).
The marker is taken out of the text and the paragraph it sat in carries the id, so code,
not a model, knows which part of the lesson a recording belongs to.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from tutor_agent.limits import ENUMS, LESSON

_BULLET = re.compile(r"^(?:[-*•–·]|\(?\d{1,2}[.)]|\(?[a-z][.)])\s+")
_LABELLED = re.compile(r"^[A-Z][\w /'’-]{1,40}:\s")
_SENTENCE_END = re.compile(r"[.!?:;)\]\"'’”]$")
#: Typographic list markers drawn as characters: a bullet, a dash, a box or circle drawn
#: before an option, a symbol font's private-use bullet. Never a word of the document.
_MARKS = frozenset("•◦▪▫‣∙·⁃*-–—○●◯□■☐☑☒◻◼▢")

#: The vocabulary the reader names a document's parts by (``LIMITS.lesson.tasks.labels``).
LABELS = LESSON["tasks"]["labels"]
#: How sure a reader must be of a block's role for it to count (``extract.roleMinConfidence``).
ROLE_MIN_CONFIDENCE = float(LESSON["tasks"]["extract"]["roleMinConfidence"])
BLOCK_TYPES = tuple(ENUMS["documentBlockType"])
BLOCK_ROLES = tuple(ENUMS["documentBlockRole"])
#: Roles of what the learner does.
PRACTICE_ROLES = frozenset({"question", "instruction"})

#: Where the document links a recording or an image: ``{{media:A1}}``.
MEDIA_MARKER = re.compile(r"\{\{media:([A-Za-z0-9_-]+)\}\}")
MEDIA_KINDS = ("audio", "image")
#: A line the page set as a heading, by its font size (``extractPdfLesson.ts``).
HEADING_MARK = "## "
#: Where a table row's cells are joined (``extractPdfLesson.ts``).
CELL_SEPARATOR = " | "
#: Heading levels: a reader's own level runs 1 to 3; text read from a page has a heading
#: set by its size (``## ``) one level above a heading guessed from its shape.
DOCUMENT_HEADING_LEVEL = 2
SHAPE_HEADING_LEVEL = 3


def _starts_with(text: str, phrases: Iterable[str]) -> bool:
    """``text`` opens with one of ``phrases`` as whole words, after an optional section
    number ("8. Practice Task 1"), ignoring case after the first letter."""
    text = re.sub(r"^\d+\.\s+", "", text.strip())
    for phrase in phrases:
        if (
            text[: len(phrase)].casefold() == phrase.casefold()
            and text[:1].isupper()
            and not text[len(phrase) : len(phrase) + 1].isalnum()
        ):
            return True
    return False


#: A labelled summary box ends a practice run: it restates, it is not something to do.
_SUMMARY = tuple(LABELS["summary"])
#: What may follow a one-word task phrase in a heading that opens a task: its number, a
#: colon or a spaced dash before a subtitle, or nothing ("Exercise 2", "Exercise: Gaps").
_TASK_WORD_FOLLOWS = re.compile(r"\s*(?:$|:|\d|[-–—]\s)")


def is_practice_heading(text: str) -> bool:
    """A heading whose section is something the learner does: a practice section
    ("Practice questions", "Your turn: read it aloud"), or a task's own heading ("Practice
    Task 1", "Exercise 2"), matched at the heading's start. "Understand the task" and
    "Question Type Overview" teach."""
    text = re.sub(r"^\d+\.\s+", "", text.strip())
    if _starts_with(text, LABELS["practiceSections"]):
        return True
    return any(
        _starts_with(text, (phrase,))
        and (len(phrase.split()) > 1 or _TASK_WORD_FOLLOWS.match(text[len(phrase) :]))
        for phrase in LABELS["practice"]
    )


@dataclass(frozen=True, slots=True)
class SourceMedia:
    """A recording or an image the document links to."""

    id: str
    kind: str  # "audio" | "image"
    #: The stored copy the learner's browser plays or sees; "" in an offline compile.
    asset_id: str = ""
    title: str = ""
    #: For the tutor only: a recording's words, or what an image shows.
    about: str = ""
    mime_type: str = ""


@dataclass(frozen=True, slots=True)
class Emphasis:
    """A run of a block the document set apart: bold, italic, struck through or coloured."""

    text: str
    bold: bool = False
    italic: bool = False
    strike: bool = False
    colour: str = ""


@dataclass(frozen=True, slots=True)
class Paragraph:
    id: str
    source_id: str
    kind: str  # "heading" | "item" | "text"
    text: str
    #: Something the learner does (an exercise, a question put to them). Never skippable.
    practice: bool = False
    #: Recordings and images the document links from this paragraph, in its order.
    media: tuple[str, ...] = ()
    #: The page set this heading by its size (a reader's heading block, a ``## `` line),
    #: rather than a guess from the text's shape.
    document_heading: bool = False
    #: The block this paragraph came from (``b<page>-<n>``); a list's items, a table's
    #: rows and one practice block's questions share it.
    block_id: str = ""
    #: What the block is on the page (``LIMITS.enums.documentBlockType``).
    block_type: str = "paragraph"
    #: A heading's level, 1 the highest; 0 for anything else.
    level: int = 0
    #: The page the block is on, from 1.
    page: int = 0
    #: What the block does for the learner (``LIMITS.enums.documentBlockRole``); "" when the page
    #: carried no reading of it.
    role: str = ""
    #: How sure the reader was of the block's type and role, 0 to 1; 0 when it gave none.
    confidence: float = 0.0
    #: The runs of this paragraph the document emphasised, in its order.
    emphasis: tuple[Emphasis, ...] = ()
    #: A table row's cells, typographic marks taken off; () for anything else.
    cells: tuple[str, ...] = ()
    #: A table's header row.
    header: bool = False

    def has_role(self, *roles: str) -> bool:
        """The reader gave this paragraph one of ``roles`` and was sure enough of it."""
        return self.role in roles and self.confidence >= ROLE_MIN_CONFIDENCE


#: A question put to the learner, rather than a heading that happens to end in "?".
PRACTICE_QUESTION_MIN_WORDS = 8
#: Where one question to the learner ends and the next begins inside a practice block.
_QUESTION_BREAK = re.compile(r"(?<=\?)\s+(?=[A-Z\"“(])")


def questions_apart(block: str) -> list[str]:
    """A practice block that asks the learner several questions, one paragraph per question.

    Every question the document asks is a step of its own and the plan assigns whole
    paragraphs to segments, so a block holding seven questions could never be split across
    segments. The prose before the first question stays with it; a block with one question
    or none is returned whole.
    """
    pieces = [piece.strip() for piece in _QUESTION_BREAK.split(block) if piece.strip()]
    return pieces if len(pieces) > 1 else [block]


@dataclass(frozen=True, slots=True)
class LessonSource:
    title: str
    locale: str
    digest: str
    paragraphs: tuple[Paragraph, ...]
    media: tuple[SourceMedia, ...] = ()

    def media_by_id(self) -> dict[str, SourceMedia]:
        return {item.id: item for item in self.media}

    def media_of(self, paragraph_ids: Iterable[str]) -> list[SourceMedia]:
        """The recordings and images of these paragraphs, in the document's order."""
        wanted = set(paragraph_ids)
        known = self.media_by_id()
        return [
            known[media_id]
            for paragraph in self.paragraphs
            if paragraph.id in wanted
            for media_id in paragraph.media
            if media_id in known
        ]

    def text(self, ids: Iterable[str] | None = None) -> str:
        wanted = None if ids is None else set(ids)
        return "\n".join(p.text for p in self.paragraphs if wanted is None or p.id in wanted)

    def by_id(self) -> dict[str, Paragraph]:
        return {p.id: p for p in self.paragraphs}

    def blocks(self) -> list[tuple[str, tuple[Paragraph, ...]]]:
        """Every block in the document's order with its paragraphs."""
        grouped: dict[str, list[Paragraph]] = {}
        for paragraph in self.paragraphs:
            grouped.setdefault(paragraph.block_id, []).append(paragraph)
        return [(block_id, tuple(found)) for block_id, found in grouped.items()]

    def resolve(self, ids: Iterable[str]) -> list[str]:
        """The paragraph ids of ``ids``, each a paragraph id (``P7``) or a block id
        (``b3-2``, all its paragraphs), in the document's order; an unknown id is dropped."""
        wanted = set(ids)
        return [p.id for p in self.paragraphs if p.id in wanted or p.block_id in wanted]

    def figure_paragraph(self, media_id: str) -> Paragraph | None:
        """The paragraph an image is set in: its caption, or the text beside it."""
        return next((p for p in self.paragraphs if media_id in p.media), None)

    def figure_anchor(self, media_id: str) -> Paragraph | None:
        """The paragraph that introduces an image: the nearest text before the one the
        image is set in, in the document's order and across its pages. A figure belongs
        beside it ("the sample flowchart below"), whatever a plan makes of its caption.
        None for a recording, for an image in an exercise (it belongs to the task), and
        for an image nothing precedes."""
        known = self.media_by_id().get(media_id)
        figure = self.figure_paragraph(media_id)
        if known is None or known.kind != "image" or figure is None or figure.practice:
            return None
        at = self.paragraphs.index(figure)
        before = self.paragraphs[at - 1] if at else None
        # A heading between them: the figure opens a section and belongs to what follows.
        return before if before is not None and before.kind != "heading" else None


def _mark(char: str) -> bool:
    return char in _MARKS or unicodedata.category(char) in ("Co", "Cn")


def unmarked(text: str) -> str:
    """``text`` with the typographic marks before it taken off (a bullet, a box drawn
    before an option, a symbol font's private-use glyph): the words the document says. A
    tick or a cross is a word of the document and stays."""
    text = text.strip()
    at = 0
    while at < len(text):
        char = text[at]
        if char.isspace():
            at += 1
            continue
        if not _mark(char):
            break
        # A dash or a star is a mark only when a space follows it ("- item", never "-5").
        if char in "-*–—" and not text[at + 1 : at + 2].isspace():
            break
        at += 1
    return text[at:].strip()


def _is_heading(line: str, next_line: str) -> bool:
    words = line.split()
    if not words or len(words) > 10 or len(line) > 80 or _SENTENCE_END.search(line):
        return False
    capitalised = sum(1 for w in words if w[:1].isupper() or w[:1].isdigit())
    # A short capitalised line followed by more text reads as a heading, not a wrapped line.
    return capitalised / len(words) >= 0.5 and bool(next_line)


def _is_caption(line: str, next_line: str) -> bool:
    """A short line with no sentence end set directly over a table is the table's title
    ("The five swaps" over "Speaker says | On screen | Family"), never the end of the
    paragraph above it."""
    words = line.split()
    return (
        bool(words)
        and len(words) <= 10
        and len(line) <= 80
        and not _SENTENCE_END.search(line)
        and CELL_SEPARATOR in next_line
        and line[:1].isupper()
    )


def _is_labelled_heading(line: str, next_line: str) -> bool:
    """A sentence-case heading with a colon ("Exercise: fill in the gap", "On: days and
    dates"): short, no sentence end, not wrapped mid-list, and a new sentence under it. A
    labelled item ("Examples: at noon, at night.") ends a sentence or runs on."""
    words = line.split()
    if not _LABELLED.match(line) or len(words) > 8 or _SENTENCE_END.search(line):
        return False
    return not line.endswith(",") and bool(next_line) and next_line[:1].isupper()


@dataclass(slots=True)
class _Piece:
    """One block read from a page, before it is numbered."""

    kind: str
    text: str
    media: tuple[str, ...] = ()
    block_type: str = "paragraph"
    level: int = 0
    document_heading: bool = False
    role: str = ""
    confidence: float = 0.0
    emphasis: tuple[Emphasis, ...] = ()
    cells: tuple[str, ...] = ()
    header: bool = False
    #: Pieces of one block share it; set when the page's pieces are numbered.
    group: int = -1


def split_page(text: str) -> list[tuple[str, str]]:
    """``(kind, text)`` blocks from one page of hard-wrapped extracted text."""
    return [(piece.kind, piece.text) for piece in _split(text)]


def _row(line: str) -> tuple[str, tuple[str, ...]]:
    """A table row's text and its cells, marks taken off each cell."""
    cells = tuple(unmarked(cell) for cell in line.split(CELL_SEPARATOR.strip()))
    return CELL_SEPARATOR.join(cell for cell in cells if cell), cells


def _split(text: str, boundaries: Collection[str] = ()) -> list[_Piece]:
    """The page's blocks. Markers are read per line and removed before the lines are
    grouped, so a linked recording never changes how the text is split. A marker in
    ``boundaries`` (a picture drawn on the page) ends its block: the text after a picture
    is a paragraph of its own, whatever its first line looks like."""
    lines: list[str] = []
    marked: list[tuple[str, ...]] = []
    carried: tuple[str, ...] = ()
    for raw in text.splitlines():
        ids = tuple(MEDIA_MARKER.findall(raw))
        line = " ".join(MEDIA_MARKER.sub(" ", raw).split())
        if not line:
            carried += ids  # a marker alone on its line belongs to the text that follows
            continue
        lines.append(line)
        marked.append(carried + ids)
        carried = ()
    if carried and marked:
        marked[-1] += carried
    pieces: list[_Piece] = []
    current: list[str] = []
    current_media: tuple[str, ...] = ()
    kind, block_type = "text", "paragraph"

    def flush() -> None:
        nonlocal current, current_media, kind, block_type
        if current:
            joined = " ".join(current)
            if block_type == "list":
                joined = unmarked(joined) or joined
            pieces.append(_Piece(kind, joined, current_media, block_type))
        current, current_media, kind, block_type = [], (), "text", "paragraph"

    def heading(line: str, media: tuple[str, ...], *, document: bool = False) -> None:
        level = DOCUMENT_HEADING_LEVEL if document else SHAPE_HEADING_LEVEL
        pieces.append(_Piece("heading", line, media, "heading", level, document))

    for index, line in enumerate(lines):
        following = lines[index + 1] if index + 1 < len(lines) else ""
        closes = any(media_id in boundaries for media_id in marked[index])
        # The page's own structure, read from its geometry: a heading by its font size, a
        # table row with its cells. Each is a block of its own.
        if line.startswith(HEADING_MARK):
            flush()
            heading(line[len(HEADING_MARK) :].strip(), marked[index], document=True)
            continue
        if CELL_SEPARATOR in line:
            flush()
            row, cells = _row(line)
            pieces.append(_Piece("item", row, marked[index], "table", cells=cells))
            continue
        # Text with no geometry (a plain upload, a test page): a sentence-case heading
        # with a colon still opens a block of its own, and so does a table's title. A line
        # with a picture on it is that picture's caption, never a heading, whatever shape
        # it takes.
        opens = not current or _SENTENCE_END.search(current[-1])
        if not closes and opens and (
            _is_labelled_heading(line, following) or _is_caption(line, following)
        ):
            flush()
            heading(line, marked[index])
            continue
        if _BULLET.match(line) or _LABELLED.match(line):
            flush()
            kind = "item"
            block_type = "list" if _BULLET.match(line) else "paragraph"
            current, current_media = [line], marked[index]
            if closes:
                flush()
            continue
        if not current and not closes and _is_heading(line, following):
            heading(line, marked[index])
            continue
        if (
            current
            and not closes
            and _is_heading(line, following)
            and _SENTENCE_END.search(current[-1])
        ):
            flush()
            heading(line, marked[index])
            continue
        current.append(line)
        current_media += marked[index]
        # A line that ends a sentence and is visibly short ends the paragraph; so does
        # a line with a picture on it.
        if closes or (
            _SENTENCE_END.search(line) and len(line) < 0.6 * max(len(x) for x in lines)
        ):
            flush()
    flush()
    # A list's items and a table's rows, one after another, are one block.
    group = -1
    for at, piece in enumerate(pieces):
        before = pieces[at - 1] if at else None
        if not (
            before is not None
            and piece.block_type in ("list", "table")
            and piece.block_type == before.block_type
        ):
            group += 1
        piece.group = group
    return pieces


# -- a page the reader understood (DocumentIR blocks) ------------------------------------


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _emphasis(raw: Mapping[str, Any]) -> list[Emphasis]:
    found = []
    for span in raw.get("spans") or []:
        text = " ".join(str(span.get("text") or "").split())
        colour = str(span.get("colour") or span.get("color") or "")
        bold, italic, strike = (bool(span.get(k)) for k in ("bold", "italic", "strike"))
        if text and (bold or italic or strike or colour):
            found.append(Emphasis(text, bold, italic, strike, colour))
    return found


def _block_pieces(raw: Mapping[str, Any]) -> list[_Piece]:
    """One reader block as the paragraphs the compiler plans over: a heading, a label or
    a paragraph is one; a list is one per item and a table one per row."""
    block_type = str(raw.get("type") or "paragraph")
    if block_type not in BLOCK_TYPES:
        block_type = "paragraph"
    role = str(raw.get("role") or "")
    role = role if role in BLOCK_ROLES else ""
    confidence = max(0.0, min(1.0, _number(raw.get("confidence"))))
    media = tuple(str(m) for m in raw.get("media") or [] if str(m))
    text = " ".join(MEDIA_MARKER.sub(" ", str(raw.get("text") or "")).split())
    spans = _emphasis(raw)
    common = {"role": role, "confidence": confidence}
    pieces: list[_Piece] = []
    if block_type in ("heading", "label"):
        level = int(_number(raw.get("level"), SHAPE_HEADING_LEVEL)) or SHAPE_HEADING_LEVEL
        if block_type == "label":
            level = SHAPE_HEADING_LEVEL
        if text:
            pieces.append(
                _Piece("heading", text, media, block_type, level, block_type == "heading", **common)
            )
    elif block_type == "list":
        items = [unmarked(" ".join(str(i).split())) for i in raw.get("items") or []]
        for item in [i for i in items if i] or ([unmarked(text)] if text else []):
            pieces.append(_Piece("item", item, (), "list", **common))
    elif block_type == "table":
        header_rows = int(_number(raw.get("headerRows")))
        for number, row in enumerate(raw.get("rows") or []):
            cells = tuple(unmarked(" ".join(str(c).split())) for c in row)
            joined = CELL_SEPARATOR.join(c for c in cells if c)
            if joined:
                pieces.append(
                    _Piece(
                        "item", joined, (), "table", cells=cells, header=number < header_rows,
                        **common,
                    )
                )
        if not pieces and text:
            pieces.append(_Piece("item", text, (), "table", **common))
    elif text:
        kind = "item" if _LABELLED.match(text) else "text"
        pieces.append(_Piece(kind, text, (), block_type, **common))
    for piece in pieces:
        piece.emphasis = tuple(s for s in spans if s.text in piece.text)
    if pieces:
        pieces[0].media = media
    elif media:
        # A figure with no caption: the next text carries its pictures.
        pieces.append(_Piece("text", "", media, block_type, **common))
    return pieces


# -- the document ------------------------------------------------------------------------


def _source_media(source: Mapping[str, Any]) -> list[SourceMedia]:
    found = []
    for raw in source.get("media") or []:
        media_id, kind = str(raw.get("id") or ""), str(raw.get("kind") or "")
        if media_id and kind in MEDIA_KINDS:
            found.append(
                SourceMedia(
                    id=media_id,
                    kind=kind,
                    asset_id=str(raw.get("assetId") or ""),
                    title=" ".join(str(raw.get("title") or "").split()),
                    about=" ".join(str(raw.get("about") or "").split()),
                    mime_type=str(raw.get("mimeType") or ""),
                )
            )
    return found


@dataclass
class _Reading:
    """What reading the pages in order carries from one block to the next."""

    in_practice: bool = False
    owed_ahead: tuple[str, ...] = ()  # pictures before any text: the first text carries them
    carried_ahead: dict[str, SourceMedia] = field(default_factory=dict)


def _page_pieces(
    source: Mapping[str, Any], page: int, pictures: frozenset[str]
) -> tuple[list[_Piece], list[str]]:
    """The page's pieces and their block ids, from its blocks when the reader gave them,
    else from its text."""
    blocks = source.get("blocks")
    if isinstance(blocks, Sequence) and not isinstance(blocks, str) and blocks:
        pieces: list[_Piece] = []
        ids: list[str] = []
        for number, raw in enumerate(blocks):
            if not isinstance(raw, Mapping):
                continue
            block_id = str(raw.get("id") or f"b{page}-{number + 1}")
            for piece in _block_pieces(raw):
                pieces.append(piece)
                ids.append(block_id)
        return pieces, ids
    pieces = _split(str(source.get("text") or ""), pictures)
    return pieces, [f"b{page}-{piece.group + 1}" for piece in pieces]


def _page_of(raw: Mapping[str, Any], ordinal: int) -> int:
    blocks = raw.get("blocks")
    if isinstance(blocks, Sequence) and blocks and isinstance(blocks[0], Mapping):
        found = int(_number(blocks[0].get("page")))
        if found > 0:
            return found
    return ordinal


def from_sources(sources: Iterable[Mapping[str, Any]], *, title: str, locale: str) -> LessonSource:
    """A stored lesson's ``sources`` (one per page) to numbered paragraphs."""
    paragraphs: list[Paragraph] = []
    media: dict[str, SourceMedia] = {}
    digest = hashlib.sha256()
    reading = _Reading()
    for ordinal, source in enumerate(sources, start=1):
        source_id = str(source.get("id") or "")
        text = str(source.get("text") or "")
        blocks = source.get("blocks") or []
        if not source_id or not (text.strip() or blocks):
            continue
        digest.update(source_id.encode("utf-8") + b"\0" + text.encode("utf-8") + b"\0")
        if blocks:
            # What the reader understood of the page changes the lesson as its text does.
            digest.update(json.dumps(blocks, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        linked = {item.id: item for item in _source_media(source) if item.id not in media}
        linked.update(reading.carried_ahead)
        reading.carried_ahead = {}
        for item in linked.values():
            # What the tutor is told about a recording changes the lesson; so does the file.
            digest.update(
                "\0".join((item.id, item.kind, item.asset_id, item.about)).encode("utf-8") + b"\0"
            )
        placed: set[str] = set()
        owed: tuple[str, ...] = ()  # markers on a heading go to the text under it
        pictures = frozenset(i for i, item in linked.items() if item.kind == "image")
        page = _page_of(source, ordinal)
        pieces, block_ids = _page_pieces(source, page, pictures)
        for piece, block_id in zip(pieces, block_ids, strict=True):
            ids = tuple(i for i in piece.media if i in linked and i not in placed)
            if not piece.text:
                # A figure with no caption belongs to the text it is set under on its page
                # ("Look at the graph below."), else to the text after it.
                before = paragraphs[-1] if paragraphs else None
                if ids and before is not None and before.source_id == source_id and (
                    before.kind != "heading"
                ):
                    paragraphs[-1] = replace(before, media=before.media + ids)
                    placed.update(ids)
                else:
                    owed += ids
                continue
            furniture = piece.role == "furniture" and piece.confidence >= ROLE_MIN_CONFIDENCE
            if piece.kind == "heading" and not furniture:
                reading.in_practice = is_practice_heading(piece.text)
                practice = False
                owed += ids
                ids = ()
            else:
                if _starts_with(piece.text, _SUMMARY):
                    reading.in_practice = False
                asks_learner = (
                    "?" in piece.text and len(piece.text.split()) >= PRACTICE_QUESTION_MIN_WORDS
                )
                by_role = piece.role in PRACTICE_ROLES and piece.confidence >= ROLE_MIN_CONFIDENCE
                practice = (reading.in_practice or asks_learner or by_role) and not furniture
                ids, owed, reading.owed_ahead = reading.owed_ahead + owed + ids, (), ()
            placed.update(ids)
            # A list item or a table row is one unit of the page, whatever it asks.
            whole = piece.block_type in ("list", "table")
            parts = questions_apart(piece.text) if practice and not whole else [piece.text]
            for number, part in enumerate(parts):
                paragraphs.append(
                    Paragraph(
                        id=f"P{len(paragraphs) + 1}",
                        source_id=source_id,
                        kind=piece.kind,
                        text=part,
                        practice=practice,
                        media=ids if number == 0 else (),
                        document_heading=piece.kind == "heading" and piece.document_heading,
                        block_id=block_id,
                        block_type=piece.block_type,
                        level=piece.level if piece.kind == "heading" else 0,
                        page=page,
                        role=piece.role,
                        confidence=piece.confidence,
                        emphasis=tuple(e for e in piece.emphasis if e.text in part),
                        cells=piece.cells,
                        header=piece.header,
                    )
                )
        # A recording with no marker, or one under a heading with no text: it still belongs
        # to this page, so its last paragraph of text carries it. A page that is nothing
        # but a picture has no text of its own: the picture goes with the text before it,
        # on the page before, and failing that with the first text after it.
        unplaced = tuple(i for i in linked if i not in placed)
        target = next(
            (at for at in range(len(paragraphs) - 1, -1, -1) if paragraphs[at].kind != "heading"),
            len(paragraphs) - 1 if paragraphs else None,
        )
        if unplaced and target is not None:
            old = paragraphs[target]
            paragraphs[target] = replace(old, media=old.media + unplaced)
            placed.update(unplaced)
        elif unplaced:
            reading.owed_ahead += unplaced
            reading.carried_ahead.update({key: linked[key] for key in unplaced})
        media.update({key: item for key, item in linked.items() if key in placed})
    return LessonSource(
        title=title,
        locale=locale,
        digest=digest.hexdigest(),
        paragraphs=tuple(paragraphs),
        media=tuple(media.values()),
    )


#: A page source's id names its page: ``page-<n>`` (``registerLesson``, the lab's ingest).
_PAGE_ID = re.compile(r"^page-(\d+)$")


def with_document(
    sources: Iterable[Mapping[str, Any]], document: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    """The lesson's pages with the blocks the web reader read each one into: the
    DocumentIR the claim hands the worker beside the pages (``ir``). Page ``page-<n>``
    takes the blocks of page n in reading order; a page with none, or a lesson read before
    documents were kept (no document), is read from its text. The pages keep their text and
    their stored media, which the blocks anchor by id."""
    pages: dict[int, list[Mapping[str, Any]]] = {}
    for raw in (document or {}).get("blocks") or []:
        if isinstance(raw, Mapping):
            pages.setdefault(int(_number(raw.get("page"))), []).append(raw)
    out = []
    for source in sources:
        page = dict(source)
        found = _PAGE_ID.match(str(page.get("id") or ""))
        blocks = pages.get(int(found.group(1))) if found else None
        if blocks:
            page["blocks"] = sorted(blocks, key=lambda b: _number(b.get("order")))
        out.append(page)
    return out


def read_lesson(
    sources: Iterable[Mapping[str, Any]],
    document: Mapping[str, Any] | None,
    *,
    title: str,
    locale: str,
    plan_digest: str = "",
) -> LessonSource:
    """A stored lesson's paragraphs as its plan names them: the one reading the compile
    plans over and the session teaches from. Each page is read from the blocks of
    ``document`` (the DocumentIR the claim hands over beside the pages, ``with_document``);
    a page it has no blocks for, and a lesson with no document, from its text. A plan cites
    ``P<n>`` ids, and the same pages read another way number their paragraphs differently.

    ``plan_digest`` is the taught plan's ``sourceDigest``: a plan compiled from the pages'
    text alone, though the lesson keeps a document, is read from that text, as it was
    planned."""
    pages = list(sources)
    read = from_sources(with_document(pages, document), title=title, locale=locale)
    if document and plan_digest and read.digest != plan_digest:
        text = from_sources(pages, title=title, locale=locale)
        if text.digest == plan_digest:
            return text
    return read


def normalise_quote(text: str) -> str:
    """For checking a quoted example against its page: case, spacing and dashes ignored."""
    text = text.casefold().replace("–", "-").replace("—", "-").replace("’", "'")
    text = re.sub(r"[\"“”‘]", "", text)
    return " ".join(re.sub(r"\s*/\s*", " / ", text).split())
