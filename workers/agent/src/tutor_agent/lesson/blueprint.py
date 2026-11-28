"""The compiled lesson, and every rule it must satisfy before a learner meets it.

``BlueprintV3`` is the plan's shape (``schemaVersion`` 3, ``LIMITS.lesson.
blueprintSchemaVersion``): the document's blocks in sections, each with the stress the
lesson gives it and why, and the learning targets that teach them. A target is one
observable capability with the evidence that shows it, what it needs and the bridge into
it, the blocks it is built from (each with the role code gives it), its teaching chunks,
its target check, the document's own questions, the wrong ideas it invites and the
document's tasks (ADR-048). A chunk is one idea a tutor teaches before the learner does
something: its points in plain words with their board notes, a second angle, the slice
of the document they rest on (``material``), real instances of the idea the tutor shows
and explains (``examples``), and the check intent that says what a check written live
must verify, never the question itself, with the practice case the learner works it on
(``case``), which nobody explains first. The plan holds no question, frame or hint the
compiler wrote.

The models hold each field to its type and to its enum in ``limits.json``. ``validate_v3``
holds a plan to its document and to itself (rules V1-V17, one helper each) and returns every
problem at once; ``check_gaps`` is V10, a target taught in depth that nothing decides, which
is a warning and never a refusal, and ``stated_checks`` is V17, no check on what a section
only states. Code sets roles (``source_role_of``), material
(``chunk_material``), the fidelity block, document-question prompts and keys, media and
every id; no model writes them.

``Task``, ``BoardItem``, ``Media``, ``OpeningVariant``, ``Section``, ``SourceRef`` and
``ItemKey`` (the document's key to one of its questions) are the plan's parts besides its
targets.
"""

from __future__ import annotations

import functools
import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from tutor_agent.board import BoardSpecError, Frame, render_board
from tutor_agent.chart_rings import feature_key
from tutor_agent.continuous_board import diagram_height
from tutor_agent.diagram import diagram_pieces, diagram_problems, diagram_summary, diagram_texts
from tutor_agent.lesson.source import LessonSource, Paragraph, normalise_quote
from tutor_agent.limits import CANVAS, ENUMS, LESSON

log = logging.getLogger("tutor-agent")
COMPILE = LESSON["compile"]
#: Ranked: a target is never easier than something it needs.
DIFFICULTIES = tuple(ENUMS["targetDifficulty"])
PRIORITIES = tuple(ENUMS["targetPriority"])


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


#: The fields only a diagram board item carries.
DIAGRAM_FIELDS = ("shapes", "connectors", "labels", "axes")


class BoardItem(_Model):
    id: str
    kind: Literal["note", "key_points", "flow", "table", "groups", "diagram"]
    title: str = ""
    text: str = ""
    lines: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    groups: list[dict[str, Any]] = Field(default_factory=list)
    #: A diagram's figure on the grid of ``LIMITS.canvas.diagram`` (``tutor_agent.diagram``):
    #: its shapes, its connectors and force arrows, its free labels and its axes. Read
    #: loosely here: what the board cannot draw is a board problem (``board_problems``), sent
    #: back to the author and then dropped with a warning, never a parse error that costs
    #: the point it is on.
    shapes: list[Any] = Field(default_factory=list)
    connectors: list[Any] = Field(default_factory=list)
    labels: list[Any] = Field(default_factory=list)
    axes: Any = None
    #: A phrase of this item's own words to swipe with the highlighter: the one number or
    #: term the learner must not miss.
    highlight: str = ""
    #: A phrase the live tutor rings in a note of its own (``*words*``). A compiled plan
    #: carries none: ``Point`` clears it, and a stored plan that has one still loads.
    circle: str = ""
    #: The step (1-based) this item is said in; 0 when the section did not say, and the
    #: items are then dealt out one per step in order.
    step: int = 0

    @model_serializer(mode="wrap")
    def _figure_only_on_a_diagram(self, handler: SerializerFunctionWrapHandler) -> Any:
        """A stored item of any other kind is written without a diagram's fields, exactly
        as it was before the kind existed."""
        data = handler(self)
        if self.kind != "diagram" and isinstance(data, dict):
            for key in DIAGRAM_FIELDS:
                data.pop(key, None)
        return data

    def parts(self) -> int:
        """How many rows the item goes on the board in after its title: a list's lines,
        a flow's steps, a table's rows, a group's cards, a diagram's labelled parts. A note
        is written whole. A table is spoken cell by cell (``pieces``, tokens ``[[id.r.c]]``);
        its rows are what a long table is windowed by."""
        if self.kind == "key_points":
            return len(self.lines)
        if self.kind == "flow":
            return len(self.steps)
        if self.kind == "table":
            return len(self.rows)
        if self.kind == "groups":
            return len(self.groups)
        if self.kind == "diagram":
            return len(diagram_pieces(self.spec()))
        return 0

    def pieces(self) -> int:
        """How many tokens write the item after its title: a table's cells, row by row
        (``[[id.r.c]]``); for every other kind the same as ``parts``."""
        if self.kind == "table":
            return len(self.rows) * len(self.headers)
        return self.parts()

    def piece_index(self, suffix: str) -> int | None:
        """The piece a token's suffix names, 1-based: ``"3"`` is line three; for a table
        ``"2.3"`` is row two, cell three. None when it names no piece of this item."""
        if self.kind == "table":
            row, _dot, col = suffix.partition(".")
            width = len(self.headers)
            if not (row.isdigit() and col.isdigit() and width):
                return None
            r, c = int(row), int(col)
            if not (1 <= r <= len(self.rows) and 1 <= c <= width):
                return None
            return (r - 1) * width + c
        if not suffix.isdigit() or not 1 <= int(suffix) <= self.parts():
            return None
        return int(suffix)

    def piece_row(self, suffix: str) -> int:
        """The line, step, row or group a token's suffix belongs to (a table cell's row)."""
        head = suffix.partition(".")[0]
        return int(head) if head.isdigit() else 0

    def piece_token(self, number: int) -> str:
        """The token suffix of piece ``number``: ``"3"``, or ``"2.3"`` for a table cell."""
        if self.kind == "table" and self.headers:
            r, c = divmod(number - 1, len(self.headers))
            return f"{r + 1}.{c + 1}"
        return str(number)

    def piece_phrase(self, number: int) -> str:
        """The words piece ``number`` puts on the board: a line, a step, a cell, a group's
        name. "" when there is no such piece."""
        if number < 1:
            return ""
        if self.kind == "key_points" and number <= len(self.lines):
            return self.lines[number - 1]
        if self.kind == "flow" and number <= len(self.steps):
            return self.steps[number - 1]
        if self.kind == "table" and self.headers:
            r, c = divmod(number - 1, len(self.headers))
            if r < len(self.rows) and c < len(self.rows[r]):
                return str(self.rows[r][c])
        if self.kind == "groups" and number <= len(self.groups):
            return str(self.groups[number - 1].get("name") or "")
        if self.kind == "diagram":
            phrases = diagram_pieces(self.spec())
            return phrases[number - 1] if number <= len(phrases) else ""
        return ""

    def entries(self) -> list[str]:
        """The rows of a list-shaped item, in reading order (a diagram's words, every label
        it writes); a note has none."""
        cells = [cell for row in self.rows for cell in row]
        grouped = [str(entry) for group in self.groups for entry in group.get("items") or []]
        drawn = diagram_texts(self.spec()) if self.kind == "diagram" else []
        return [
            entry for entry in [*self.lines, *self.steps, *cells, *grouped, *drawn]
            if entry.strip()
        ]

    def _picked(self, phrase: str) -> str:
        """``phrase`` when it is short and really written in this item's own words: code
        never chooses the words it marks."""
        pool = " ".join(self.entries() or [self.text]).casefold()
        picked = phrase.strip()
        if picked and _words(picked) <= int(COMPILE["maxMarkWords"]) and picked.casefold() in pool:
            return picked
        return ""

    def marks(self) -> list[dict[str, str]]:
        """The item's emphasis: the highlight its writer picked, short and really written
        there. A list's title is set apart by the board's layout, never by a mark. A ring
        is drawn only on a note the live tutor wrote and ringed itself: a compiled plan
        carries no ring (TCY: "circles things for no reason")."""
        highlight, circle = ENUMS["boardMark"]
        marks: list[dict[str, str]] = []
        if lit := self._picked(self.highlight):
            marks.append({"kind": highlight, "text": lit})
        ringed = self._picked(self.circle) if self.kind == "note" else ""
        if ringed and ringed != lit:
            marks.append({"kind": circle, "text": ringed})
        return marks

    def spec(self) -> dict[str, Any]:
        """What ``render_board`` / ``ContinuousBoard.diagram`` take for this kind."""
        if self.kind == "key_points":
            return {"title": self.title, "lines": self.lines}
        if self.kind == "flow":
            return {"title": self.title, "steps": self.steps}
        if self.kind == "table":
            return {"title": self.title, "headers": self.headers, "rows": self.rows}
        if self.kind == "groups":
            return {"title": self.title, "groups": self.groups}
        if self.kind == "diagram":
            return {
                "title": self.title,
                "shapes": self.shapes,
                "connectors": self.connectors,
                "labels": self.labels,
                "axes": self.axes,
            }
        return {"text": self.text}

    def summary(self) -> str:
        """One line the tutor model can read to know what it is revealing."""
        if self.kind == "note":
            return f'note "{self.text}"'
        if self.kind == "key_points":
            return f'points "{self.title}": ' + " | ".join(self.lines)
        if self.kind == "flow":
            return f'flow "{self.title}": ' + " → ".join(self.steps)
        if self.kind == "table":
            rows = " | ".join(" ; ".join(r) for r in self.rows)
            return f'table "{self.title}": ' + " ; ".join(self.headers) + " | " + rows
        if self.kind == "diagram":
            return f'diagram "{self.title}": ' + diagram_summary(self.spec())
        groups = " | ".join(
            f"{g.get('name')}: {', '.join(g.get('items') or [])}" for g in self.groups
        )
        return f'groups "{self.title}": {groups}'

    def texts(self) -> list[str]:
        parts = [self.title, self.text, *self.lines, *self.steps, *self.headers]
        parts += [cell for row in self.rows for cell in row]
        for group in self.groups:
            parts.append(str(group.get("name") or ""))
            parts.extend(str(item) for item in group.get("items") or [])
        if self.kind == "diagram":
            parts.extend(diagram_texts(self.spec()))
        return [p for p in parts if p]


_ACOUSTIC_CRITERION = re.compile(
    r"\b(?:pronounc\w*|intonation|prosod\w*|pitch|accent|articulat\w*|phonem\w*|"
    r"stress(?:es|ed|ing)?|fluently|smoothly|fluency|rhythm|tempo|volume|"
    r"paus\w*|hesitat\w*|pace|speed)\b",
    re.IGNORECASE,
)


class ChartFeature(_Model):
    """A feature inside a chart picture the tutor may ring (``chart_rings``): a bar, a
    slice, a line's point or a key item, named by the text the picture prints, and its box
    as fractions of the picture, ``[x0, y0, x1, y1]`` from the top left, confirmed by a
    second look when the lesson was prepared. ``category`` and ``series`` are the labels it
    is named from, which the sentence a ring is drawn with says
    (``chart_rings.rings_unsaid``)."""

    name: str
    part: str
    box: tuple[float, float, float, float]
    category: str = ""
    series: str = ""


class ChartLayout(_Model):
    """Where a chart picture's features are: its kind (``chartRings.kinds``), its size in
    pixels (the board fits it in its frame at that aspect ratio) and the features the tutor
    may ring, for the tutor only."""

    kind: str
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    features: list[ChartFeature] = Field(default_factory=list)

    def feature(self, name: str) -> ChartFeature | None:
        """The feature the tutor's ``[[ring: name]]`` names: its name, case and punctuation
        aside; None for any other name."""
        wanted = feature_key(name)
        return next((f for f in self.features if feature_key(f.name) == wanted), None)


class Media(_Model):
    """A recording the learner plays, or an image they see, that the document links to."""

    id: str
    kind: Literal["audio", "image"]
    #: The stored copy the learner's browser plays or shows.
    asset_id: str = Field(alias="assetId", default="")
    title: str = ""
    #: For the tutor only: a recording's words, or what an image shows.
    about: str = ""
    mime_type: str = Field(alias="mimeType", default="")
    #: For a chart picture only: where its features are, so the tutor can ring one. None
    #: for any other picture and a recording, and on a plan made before charts were located.
    chart: ChartLayout | None = None


TASKS = LESSON["tasks"]
TASK_KINDS = tuple(ENUMS["taskKind"])


class TaskItem(_Model):
    """One item of a task that has several (three sentences to repeat, ten errors to find,
    four essay prompts, five gaps): its own text, options and key, under the task's one
    instruction. ``media`` names the recording this item plays, when each has its own."""

    id: str
    #: The item as the document prints it: the sentence, the gap sentence, the prompt.
    prompt: str = ""
    #: Options for this item, as printed, labels kept ("A. ...", or the dropdown words).
    options: list[str] = Field(default_factory=list)
    #: The key for this item: a letter, a word, an order ("E C B A D"), a corrected form.
    key: str = ""
    #: Other answers the document accepts, as printed.
    accepted: list[str] = Field(default_factory=list)
    media: list[str] = Field(default_factory=list)


class TaskStimulus(_Model):
    """What the task shows or plays. ``text`` is shown to the learner; ``hidden_text`` (a
    transcript, a script) is the tutor's only until the task's ``reveal`` moment."""

    kind: Literal[
        "image", "recording", "passage", "sentence", "options", "word_box", "situation", "none"
    ] = "none"
    media: list[str] = Field(default_factory=list)
    text: str = ""
    hidden_text: str = Field(alias="hiddenText", default="")
    #: Shared options (a single-answer or multiple-answer choice), or the boxes to reorder.
    options: list[str] = Field(default_factory=list)
    word_box: list[str] = Field(alias="wordBox", default_factory=list)
    spares: list[str] = Field(default_factory=list)


class TaskTiming(_Model):
    """The task's clock as the document states it; ``LIMITS.lesson.tasks.timing`` fills
    what it leaves out, per kind."""

    prepare_seconds: int = Field(alias="prepareSeconds", default=0)
    respond_seconds: int = Field(alias="respondSeconds", default=0)
    total_minutes: float = Field(alias="totalMinutes", default=0.0)
    preview_seconds: int = Field(alias="previewSeconds", default=0)
    min_words: int = Field(alias="minWords", default=0)
    max_words: int = Field(alias="maxWords", default=0)
    sentence_limit: int = Field(alias="sentenceLimit", default=0)


class Task(_Model):
    """What the document sets the learner to do, as the document frames it (ADR-048).

    The instruction is asked word for word. The procedure (a "Tutor:" paragraph) sets the
    turns and the clock when the document gives one. A worked example carries its model
    response and is demonstrated after the learner's own attempt, never before. A key, a
    transcript or a model is the worker's until ``reveal`` says otherwise. ``focus`` and
    ``checklist`` are what the attempt is graded against, never questions to ask;
    ``reflection`` is asked, ungraded, after the attempt. The attempt is judged by the
    model on the private assessment card, against the key, the focus and the checklist;
    ``kind`` decides only how the live session listens.
    """

    id: str
    kind: Literal[
        "read_aloud", "reproduce", "short_answer", "speak_about", "write_text",
        "find_in_text", "fill_blanks", "select_one", "select_many", "reorder",
    ]
    role: Literal["worked", "practice"] = "practice"
    #: A worked example the document has the learner try before its model is shown (its
    #: heading, lead, instruction or tutor note carries one of ``lesson.tasks.labels.
    #: tryFirst``); every other worked example is a demonstration, shown and explained with
    #: no attempt first (TCY #19). Always False for a practice task. Set by the task reader.
    try_first: bool = Field(alias="tryFirst", default=False)
    heading: str = ""
    instruction: str
    #: The instruction as a teacher jots it on the whiteboard: the action and the clock in
    #: key words ("Describe image: prepare 25 s, speak 40 s"), at most
    #: ``lesson.compile.maxBoardLineWords`` words, every number the document's, nothing the
    #: task holds back. Written by the compiler; "" when it wrote none or code cleared an
    #: invalid one, and the board then shows the instruction itself. Spoken: never; the
    #: instruction is said word for word.
    board: str = ""
    procedure: str = ""
    stimulus: TaskStimulus = Field(default_factory=TaskStimulus)
    items: list[TaskItem] = Field(default_factory=list)
    timing: TaskTiming = Field(default_factory=TaskTiming)
    response_mode: Literal[
        "spoken_monologue", "spoken_short", "spoken_items", "typed_text", "selection",
        "ordering", "blanks",
    ] = Field(alias="responseMode")
    reveal: Literal["never", "after_attempt", "after_each_item", "after_answers"] = (
        "after_attempt"
    )
    #: The task's overall key, as printed, when it is not per item.
    key: str = ""
    model_response: str = Field(alias="modelResponse", default="")
    why_it_works: str = Field(alias="whyItWorks", default="")
    #: "Student Focus" lines: what this attempt is for; graded against, never asked.
    focus: list[str] = Field(default_factory=list)
    #: The self-check or feedback list: the rubric, never a question.
    checklist: list[str] = Field(default_factory=list)
    #: "Review:" after the attempt, ungraded.
    reflection: str = ""
    #: A hint the document gives for a miss.
    feedback_hint: str = Field(alias="feedbackHint", default="")
    scoring: str = ""
    paragraph_ids: list[str] = Field(alias="paragraphIds", default_factory=list)

    @field_validator("kind")
    @classmethod
    def known_kind(cls, value: str) -> str:
        if value not in TASK_KINDS:
            raise ValueError(f"task kind {value!r} is not one of {TASK_KINDS}")
        return value

    @field_validator("instruction")
    @classmethod
    def instruction_fits(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a task needs its instruction, word for word")
        if len(value) > int(TASKS["maxInstructionChars"]):
            raise ValueError("task instruction too long")
        return value

    @field_validator("items")
    @classmethod
    def items_fit(cls, value: list[TaskItem]) -> list[TaskItem]:
        if len(value) > int(TASKS["maxItemsPerTask"]):
            raise ValueError("too many items in one task")
        for item in value:
            if len(item.options) > int(TASKS["maxOptionsPerItem"]):
                raise ValueError(f"too many options on item {item.id}")
        return value

    @property
    def spoken(self) -> bool:
        return self.response_mode in ("spoken_monologue", "spoken_short", "spoken_items")

    @property
    def monologue(self) -> bool:
        return self.response_mode == "spoken_monologue"

    def clock(self) -> TaskTiming:
        """The task's timing with the kind's defaults filled in for what the document
        did not state."""
        defaults = TASKS["timing"].get(self.kind, {})
        filled = {
            "prepareSeconds": self.timing.prepare_seconds or int(defaults.get("prepareSeconds", 0)),
            "respondSeconds": self.timing.respond_seconds or int(defaults.get("respondSeconds", 0)),
            "totalMinutes": self.timing.total_minutes or float(defaults.get("totalMinutes", 0)),
            "previewSeconds": self.timing.preview_seconds,
            "minWords": self.timing.min_words or int(defaults.get("minWords", 0)),
            "maxWords": self.timing.max_words or int(defaults.get("maxWords", 0)),
            "sentenceLimit": self.timing.sentence_limit,
        }
        return TaskTiming.model_validate(filled)


#: Opening approaches no compile writes and no session opens with
#: (``LIMITS.lesson.opening.retiredApproaches``: ``scenario``, a situation, person or friend
#: the learner was asked to imagine). A plan's welcome of one is read as absent
#: (``BlueprintV3.without_retired_openings``).
RETIRED_APPROACHES = tuple(LESSON["opening"]["retiredApproaches"])
if set(RETIRED_APPROACHES) & set(LESSON["opening"]["approaches"]):
    raise ValueError("opening.retiredApproaches names an approach opening.approaches still has")


class OpeningVariant(_Model):
    """A prepared introduction and conversational question, selected together."""

    id: str
    approach: str
    introduction: str
    question: str
    paragraph_ids: list[str] = Field(alias="paragraphIds", default_factory=list)

    @field_validator("approach")
    @classmethod
    def known_approach(cls, value: str) -> str:
        if value not in LESSON["opening"]["approaches"]:
            raise ValueError("unknown opening approach")
        return value

    @field_validator("id", "introduction", "question")
    @classmethod
    def nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("opening fields must not be empty")
        return value.strip()


def _words(text: str) -> int:
    return len(re.findall(r"[\w'’-]+", text))


#: A number the plan states is a fact, and facts come from the document.
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def document_numbers(source: LessonSource) -> frozenset[str]:
    """Every number the document states: in figures ("40", "30–40" gives both), with or
    without a thousands comma, and in words ("forty", "three")."""
    from tutor_agent.lesson.text import words

    text = source.text()
    found = set(_NUMBER.findall(text)) | {word for word in words(text) if word.isdigit()}
    return frozenset(found | {number.replace(",", "") for number in found})


def invented_numbers(text: str, numbers: frozenset[str]) -> list[str]:
    """The numbers in ``text`` the document never states, each once, in order."""
    invented: list[str] = []
    for number in _NUMBER.findall(text):
        if number not in numbers and number.replace(",", "") not in numbers:
            if number not in invented:
                invented.append(number)
    return invented


def board_problems(item: BoardItem, where: str) -> list[str]:
    """Only what the board cannot draw. How long a note is, how many lines a list has and
    what is ringed are the compiler's judgement; the renderer is the one rule."""
    problems: list[str] = []
    if item.kind == "note":
        if not item.text.strip():
            problems.append(f"{where}: a note needs text")
        return problems
    if item.kind == "key_points" and not item.lines:
        problems.append(f"{where}: key_points needs lines")
    if item.kind == "flow" and not item.steps:
        problems.append(f"{where}: flow needs steps")
    if item.kind == "table":
        if not item.headers or not item.rows:
            problems.append(f"{where}: a table needs headers and rows")
        if any(len(row) != len(item.headers) for row in item.rows):
            problems.append(f"{where}: every table row needs one cell per header")
    if item.kind == "groups":
        if not item.groups:
            problems.append(f"{where}: groups needs groups")
        for group in item.groups:
            if not str(group.get("name") or "").strip() or not (group.get("items") or []):
                problems.append(f"{where}: each group needs a name and items")
    if item.kind == "diagram":
        problems.extend(f"{where}: {problem}" for problem in diagram_problems(item.spec()))
    if not problems:
        spec = item.spec()
        try:
            frame = Frame(0, 0, float(CANVAS["boardWidth"]), diagram_height(item.kind, spec))
            render_board(item.kind, frame, **spec)
        except (BoardSpecError, ValueError, TypeError) as error:
            problems.append(f"{where}: the board cannot draw it ({error})")
    return problems


#: The document speaks to the learner as "you" or to themselves as "I" ("Did I read the words
#: accurately?"); the tutor asks the learner. Both read the same once pronouns agree.
_PERSON = {
    "i": "you", "me": "you", "my": "your", "mine": "yours", "am": "are", "myself": "yourself"
}


def _plain(text: str) -> str:
    words = re.findall(r"[a-z0-9']+", text.casefold().replace("’", "'"))
    return " ".join(_PERSON.get(word, word) for word in words)


def says_recording(about: str, text: str) -> bool:
    """``text`` repeats enough of a recording's words to give it away before it is heard."""
    from tutor_agent.lesson.text import copy_share

    return copy_share(about, text) >= float(LESSON["prepare"]["heardCopyShare"])


#: A key this short ("C", "B and D") is a letter the teaching may use for anything else.
_LEAK_MIN_WORDS = int(TASKS["extract"]["leakMinWords"])


def leaks(secret: str, text: str) -> bool:
    """``text`` gives ``secret`` away: it repeats enough of a long one, or holds a short
    one whole (``says_recording`` needs runs of ``COPY_NGRAM`` words)."""
    from tutor_agent.lesson.text import COPY_NGRAM

    words = _words(secret)
    if words < _LEAK_MIN_WORDS:
        return False
    if words < COPY_NGRAM:
        return normalise_quote(secret) in normalise_quote(text)
    return says_recording(secret, text)


#: What a number the document never states is told, wherever it stands.
NUMBER_PROBLEM = "gives a number the document never states; every number comes from it"


def task_secrets(task: Task) -> list[str]:
    """What a task holds back while it is presented, as the live guard reads it
    (``response.task_hidden_secrets``): its transcript, keys, model response and why it
    works, less anything the learner is shown anyway."""
    hidden = [task.stimulus.hidden_text, task.key, task.model_response, task.why_it_works]
    for item in task.items:
        hidden += [item.key, *item.accepted]
    public = {
        " ".join(text.split()).casefold()
        for text in (
            task.instruction, task.stimulus.text, *task.stimulus.options, *task.stimulus.word_box
        )
        if text.strip()
    }
    return list(dict.fromkeys(
        " ".join(text.split())
        for text in hidden
        if text.strip() and " ".join(text.split()).casefold() not in public
    ))


# -- Versions, enums, sections and sources ---------------------------------------------

SCHEMA_VERSION = int(LESSON["blueprintSchemaVersion"])
TREATMENTS = tuple(ENUMS["sectionTreatment"])
TARGET_KINDS = tuple(ENUMS["targetKind"])
SOURCE_ROLES = tuple(ENUMS["sourceRole"])
FOCI = tuple(LESSON["pedagogy"]["assessmentFocus"])


def _one_of(value: str, allowed: tuple[str, ...], name: str) -> str:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {', '.join(allowed)}, not {value!r}")
    return value


def _said(value: str, name: str) -> str:
    if not value.strip():
        raise ValueError(f"{name} must not be empty")
    return value.strip()


def _ids(values: list[str]) -> list[str]:
    """Ids as listed, stripped, each once, in order."""
    return list(dict.fromkeys(v.strip() for v in values if v.strip()))


def _repeats(ids: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    repeated: list[str] = []
    for value in ids:
        if value in seen and value not in repeated:
            repeated.append(value)
        seen.add(value)
    return repeated


class SourceRef(_Model):
    """A block a target is built from, and what it is to the target."""

    block_id: str = Field(alias="blockId")
    role: str = "teach"

    @field_validator("block_id")
    @classmethod
    def named(cls, value: str) -> str:
        return _said(value, "blockId")

    @field_validator("role")
    @classmethod
    def known_role(cls, value: str) -> str:
        return _one_of(value, SOURCE_ROLES, "source role")


class Section(_Model):
    """A run of the document's blocks under one heading, and the stress the lesson gives
    it: taught in depth, briefly, through practice, kept as reference, or skipped (a page
    header, a title, a pure restatement). ``reason`` says why."""

    block_ids: list[str] = Field(alias="blockIds")
    heading: str = ""
    treatment: str
    reason: str
    target_ids: list[str] = Field(alias="targetIds", default_factory=list)

    @field_validator("treatment")
    @classmethod
    def known_treatment(cls, value: str) -> str:
        return _one_of(value, TREATMENTS, "treatment")

    @field_validator("reason")
    @classmethod
    def reasoned(cls, value: str) -> str:
        return _said(value, "a section's reason")

    @field_validator("block_ids", "target_ids")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)

    @model_validator(mode="after")
    def addressed(self) -> Section:
        if not self.block_ids:
            raise ValueError("a section holds at least one block")
        if self.skipped and self.target_ids:
            raise ValueError("a skipped section is taught by no target")
        if not self.skipped and not self.target_ids:
            raise ValueError(f"a {self.treatment} section maps to at least one target")
        return self

    @property
    def skipped(self) -> bool:
        return self.treatment == "skip"


# -- The document's own key to a question ------------------------------------------


class ItemKey(_Model):
    """What a right answer is, what else is accepted, the observable criteria it is
    judged on, and the blocks that support it."""

    expected: str
    accept: list[str] = Field(default_factory=list)
    criteria: list[str] = Field(default_factory=list)
    cites: list[str] = Field(default_factory=list)

    @field_validator("expected")
    @classmethod
    def answered(cls, value: str) -> str:
        return _said(value, "a key's expected answer")

    @field_validator("accept", "criteria")
    @classmethod
    def clean_lines(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(item.strip() for item in value if item.strip()))

    @field_validator("cites")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)


# -- What a plan's rules read from its document ------------------------------------------


def block_role(paragraph: Paragraph) -> str:
    """What a block is to the lesson: the reader's role when the document was read into
    typed blocks and the reader was sure enough of it (``Paragraph.has_role``: a guess is
    reported, never acted on), else read from the paragraph's kind. A block of a practice
    run that asks something is a question, the rest of the run an instruction, and every
    other block teaches. Code makes such a block practice (``block_source_role``), and a
    practice block that is a question is asked word for word; the plan may tag it
    reference or example instead when it is part of the teaching."""
    role = str(getattr(paragraph, "role", "") or "")
    if role and paragraph.has_role(role):
        return role
    if paragraph.practice and paragraph.kind != "heading":
        return "question" if "?" in paragraph.text else "instruction"
    return "teach"


@dataclass(frozen=True)
class SourceFacts:
    """What the plan's rules read from the document, once per compile."""

    #: Every number the document states (``document_numbers``).
    numbers: frozenset[str]
    #: The document's words as ``_plain`` reads them, padded: a phrase found here is the
    #: document's own, copied.
    plain: str
    #: The document's text as ``normalise_quote`` reads it, for exact quotes.
    quoted: str
    #: What each task holds back that the document does not print outside its tasks:
    #: ``(task id, what it is, the text)``.
    secrets: tuple[tuple[str, str, str], ...] = ()


def source_facts(source: LessonSource, tasks: Iterable[Task] = ()) -> SourceFacts:
    tasks = list(tasks)
    owned = {pid for task in tasks for pid in task.paragraph_ids}
    printed = source.text(p.id for p in source.paragraphs if p.id not in owned)
    secrets = []
    for task in tasks:
        held = [
            ("transcript", task.stimulus.hidden_text), ("key", task.key),
            ("model response", task.model_response),
            *((f"item {item.id} key", item.key) for item in task.items),
        ]
        # A secret the document's own teaching prints (the dictation sentence used as the
        # chunking example) is the document's to give away, not the compiler's.
        secrets += [
            (task.id, label, text)
            for label, text in held
            if text.strip() and not leaks(text, printed)
        ]
    return SourceFacts(
        numbers=document_numbers(source),
        plain=f" {_plain(source.text())} ",
        quoted=normalise_quote(source.text()),
        secrets=tuple(secrets),
    )


def asks_block(prompt: str, paragraph: Paragraph) -> bool:
    """``prompt`` asks the question ``paragraph`` prints, word for word."""
    plain = _plain(prompt)
    return bool(plain) and f" {plain} " in f" {_plain(paragraph.text)} "


#: What may end a quoted sentence without being part of the document's words.
_QUOTE_ENDS = " .,;:!?"


def acoustic_criterion(kind: str, expected: str, criterion: str) -> bool:
    """A criterion on a performance (an item of kind perform: the learner reads aloud or
    speaks, and only a transcript of it is judged) that a transcript cannot establish:
    pronunciation, pace, pauses. A criterion that is the expected utterance itself is
    words to reproduce; an item that asks the learner to explain such a quality is judged
    on what they say about it."""
    return (
        kind == "perform"
        and normalise_quote(criterion) != normalise_quote(expected)
        and _ACOUSTIC_CRITERION.search(criterion) is not None
    )


def asked_blocks(target: TargetV3, source: LessonSource) -> list[Paragraph]:
    """The document's questions this target puts to the learner word for word: the blocks
    the plan cites as practice whose role is a question, outside the target's tasks."""
    known = source.by_id()
    return [
        known[ref.block_id]
        for ref in target.sources
        if ref.role == "practice"
        and ref.block_id in known
        and ref.block_id not in target.task_block_ids
        and block_role(known[ref.block_id]) == "question"
    ]


def treatments_of(sections: Iterable[Section], target_id: str) -> list[str]:
    """The treatments of the sections a target teaches."""
    return [s.treatment for s in sections if target_id in s.target_ids]


# -- Blueprint v3: chunks, check intents and the document's own questions -----------------
#
# The plan's shape (``schemaVersion`` 3). A target is taught in chunks: the points of one
# idea with their board notes, a second angle, the slice of the document they rest on and
# real instances of the idea. A check intent says what a check written live must verify;
# the document's own questions are asked word for word with the document's own keys.

EXAMPLE_KINDS = tuple(ENUMS["exampleKind"])
CHECK_KINDS = tuple(ENUMS["checkKind"])
QUESTION_STAGES = tuple(ENUMS["documentQuestionStage"])
#: A picture the document links: an example kind that is not the document's words quoted
#: exactly.
PICTURE = "picture"
#: The tutor's own illustration of an idea the document gives no instance of: written in
#: full on the board (a sentence, or a right and a wrong version a line each), citing the
#: block whose idea it shows, stating nothing about the document's own material and never
#: a scenario to imagine. An example only: never a practice case (TCY #6).
ILLUSTRATION = "illustration"
#: Where a document question is asked right after the teaching of the chunk it names, and
#: the stage whose keyed question can decide a target (``deciding_check``).
ON_CHUNK, MASTERY = "chunk", "mastery"
if not ({PICTURE, ILLUSTRATION} <= set(EXAMPLE_KINDS)
        and {ON_CHUNK, MASTERY} <= set(QUESTION_STAGES)):
    raise ValueError("enums.exampleKind and enums.documentQuestionStage lost a kind code reads")
#: The kinds that are the document's own words, quoted exactly from the blocks they cite.
QUOTED_KINDS = tuple(kind for kind in EXAMPLE_KINDS if kind not in (PICTURE, ILLUSTRATION))
#: The kinds a practice case may be: the document's own picture or words, never the
#: tutor's illustration.
CASE_KINDS = tuple(kind for kind in EXAMPLE_KINDS if kind != ILLUSTRATION)
#: Instance kinds no compile writes and no lesson teaches (``LIMITS.lesson.compile.
#: retiredInstanceKinds``: ``made``, an example or case the compiler made where the
#: document had none, scenarios among them). A stored plan that still holds one is read
#: with it absent (``TargetV3.without_retired``).
RETIRED_KINDS = tuple(COMPILE["retiredInstanceKinds"])
if set(RETIRED_KINDS) & set(EXAMPLE_KINDS):
    raise ValueError("compile.retiredInstanceKinds names a kind enums.exampleKind still has")
#: A check built on the learner's own words rather than on an instance (``uses``).
USES_LEARNER = "learner"
#: The check kinds worked on a practice case of their own (``LIMITS.lesson.compile.
#: caseCheckKinds``); every target check is too.
CASE_CHECK_KINDS = tuple(COMPILE["caseCheckKinds"])
if not set(CASE_CHECK_KINDS) <= set(CHECK_KINDS):
    raise ValueError("compile.caseCheckKinds names a kind enums.checkKind does not have")
#: A practice case's id is its check's and this: ``t4c1kc``, ``t4kc``.
CASE_SUFFIX = "c"
#: The plan role code gives a block, from the role the document reader gave it.
SOURCE_ROLE_OF: dict[str, str] = dict(COMPILE["sourceRoleOf"])
#: The classes of unit a number can be bound to (``LIMITS.lesson.fidelity.units``).
UNIT_CLASSES = tuple(LESSON["fidelity"]["units"])
IN_DEPTH = "in_depth"
#: The treatments of a section that is stated, never practised: what rests only on them
#: takes no check (``LIMITS.lesson.compile.uncheckedTreatments``; design 1.3).
UNCHECKED = tuple(COMPILE["uncheckedTreatments"])
if not set(UNCHECKED) <= set(TREATMENTS) or IN_DEPTH in UNCHECKED:
    raise ValueError("compile.uncheckedTreatments names a treatment that is practised or none")


class Criterion(_Model):
    """One thing a right answer shows, observable in a transcript, and the blocks that make
    it right. Its id is its check's and a number: ``t4c1k.1``."""

    id: str
    says: str
    cites: list[str] = Field(default_factory=list)

    @field_validator("id", "says")
    @classmethod
    def written(cls, value: str) -> str:
        return _said(value, "a criterion's id and what it says")

    @field_validator("cites")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)


class PracticeCase(_Model):
    """The case a check is worked on: what the learner uses the idea on, put up when the
    check is asked and never explained first, so nobody has told them the answer. It is
    not the chunk's example, which the tutor shows and explains. ``kind`` is an example's
    (``CASE_KINDS``): a picture the document links (``media``, with no text; its
    ``about`` is what the tutor knows of it), the document's words quoted exactly from the
    blocks it cites (a passage, a sample, a case no chunk shows). It is always the
    document's own: no case is made for the lesson, an illustration of the tutor's own is
    never one, and no case is a task's (a worked example is a demonstration). Its text
    never states what the check's criteria ask for. Its id is its check's and ``c``:
    ``t4c1kc``, ``t4kc``."""

    id: str
    kind: str
    text: str = ""
    media: list[str] = Field(default_factory=list)
    cites: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def named(cls, value: str) -> str:
        return _said(value, "a practice case's id")

    @field_validator("kind")
    @classmethod
    def known_kind(cls, value: str) -> str:
        return _one_of(value, CASE_KINDS, "practice case kind")

    @field_validator("media", "cites")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)

    @property
    def picture(self) -> bool:
        return self.kind == PICTURE

    @property
    def use(self) -> str:
        """Nothing to notice is said of a case before the learner works on it: what a right
        answer finds in it is its check's criteria."""
        return ""


class CheckIntent(_Model):
    """What a check must verify, never the question: the tutor writes the question in the
    turn that asks it, from the intent, the material and the learner's last words.
    ``kind`` is what it has the learner do with the idea (``enums.checkKind``: never
    recall); ``case`` is the practice case it is worked on, always the document's own;
    ``uses`` is what it is built on: its case's id (or the case an earlier check put up),
    ``learner`` (their own words or experience) or "" (the chunk's material alone), never a
    chunk's example. A check of a kind in ``CASE_CHECK_KINDS``, and every target check, is
    worked on a case or on the learner's own words (``worked_on``). Its id is ``t4c1k`` for
    a chunk's check and ``t4k`` for a target's."""

    id: str
    intent: str
    kind: str
    criteria: list[Criterion] = Field(default_factory=list)
    uses: str = ""
    case: PracticeCase | None = None

    @field_validator("id", "intent")
    @classmethod
    def written(cls, value: str) -> str:
        return _said(value, "a check intent's id and intent")

    @field_validator("kind")
    @classmethod
    def known_kind(cls, value: str) -> str:
        return _one_of(value, CHECK_KINDS, "check kind")

    @field_validator("uses")
    @classmethod
    def stripped(cls, value: str) -> str:
        return value.strip()

    def criterion(self, criterion_id: str) -> Criterion | None:
        return next((c for c in self.criteria if c.id == criterion_id), None)



def case_required(kind: str, *, whole: bool) -> bool:
    """A check is worked on something of its own, the document's practice case or the
    learner's own words (``worked_on``), when its kind is one of ``CASE_CHECK_KINDS``, or
    it is a target's check (``whole``), which is asked unaided."""
    return whole or kind in CASE_CHECK_KINDS


def worked_on(uses: str, cases: Iterable[str]) -> bool:
    """What a check is built on (``uses``) is something to work on: a practice case put
    up by then (``cases``), always the document's own, or the learner's own words or
    experience. Nothing is made for the lesson to work on."""
    return uses == USES_LEARNER or uses in set(cases)


class ChunkExample(_Model):
    """A real instance of the chunk's idea, never a restatement of it (``kind``,
    ``enums.exampleKind``): a picture the document links (``media``, with no text; its
    ``about`` is what the tutor knows of it), the document's words quoted exactly from the
    blocks it cites (a sample answer, a case, a right and a wrong version a line each, a
    passage). The document's own comes first; only where it gives no instance of the idea
    may the example be an ``illustration`` of the tutor's own (``ILLUSTRATION``), written in
    full on the board, citing the block whose idea it shows, stating nothing about the
    document's own material and never a scenario to imagine. ``use`` is what to notice."""

    id: str
    kind: str
    text: str = ""
    media: list[str] = Field(default_factory=list)
    cites: list[str] = Field(default_factory=list)
    use: str = ""

    @field_validator("id")
    @classmethod
    def named(cls, value: str) -> str:
        return _said(value, "an example's id")

    @field_validator("kind")
    @classmethod
    def known_kind(cls, value: str) -> str:
        return _one_of(value, EXAMPLE_KINDS, "example kind")

    @field_validator("media", "cites")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)

    @property
    def picture(self) -> bool:
        return self.kind == PICTURE

    @property
    def illustration(self) -> bool:
        return self.kind == ILLUSTRATION


class Point(_Model):
    """One or two plain spoken sentences of a chunk's explanation, close to the meaning of
    the blocks it cites, and the board notes it says (ids ``t4c1b1``)."""

    id: str
    text: str
    cites: list[str]
    board: list[BoardItem] = Field(default_factory=list)

    @field_validator("id", "text")
    @classmethod
    def written(cls, value: str) -> str:
        return _said(value, "a point's id and text")

    @field_validator("cites")
    @classmethod
    def cited(cls, value: list[str]) -> list[str]:
        value = _ids(value)
        if not value:
            raise ValueError("a point cites the blocks it rests on")
        return value

    @field_validator("board")
    @classmethod
    def no_compiled_rings(cls, value: list[BoardItem]) -> list[BoardItem]:
        return [item.model_copy(update={"circle": ""}) if item.circle else item for item in value]


class Material(_Model):
    """The slice of the document a chunk rests on, which code sets (``chunk_material``):
    the blocks its points, examples and criteria cite, less any that gives away what a
    task holds back, and those blocks' own words, one block a line in the order of
    ``block_ids``. Cards carry it, so no session needs the document to teach or judge a
    check."""

    block_ids: list[str] = Field(alias="blockIds", default_factory=list)
    text: str = ""


class Chunk(_Model):
    """One idea: what a tutor teaches before the learner does something. ``check`` is its
    check intent, None when nothing there matters to get wrong; ``checked_by`` names the
    document's own question that checks it instead."""

    id: str
    points: list[Point]
    alt_angle: str = Field(alias="altAngle", default="")
    material: Material = Field(default_factory=Material)
    examples: list[ChunkExample] = Field(default_factory=list)
    check: CheckIntent | None = None
    checked_by: str = Field(alias="checkedBy", default="")
    #: Whether none of the blocks its points cite lies in a section taught in depth, set
    #: from the plan's sections when its plan is read (``BlueprintV3``); None for a chunk
    #: read outside a plan.
    _stated: bool | None = PrivateAttr(default=None)

    @field_validator("id")
    @classmethod
    def named(cls, value: str) -> str:
        return _said(value, "a chunk's id")

    @property
    def said_in_passing(self) -> bool:
        """Said in passing, a sentence or two with its notes, nothing asked on it: a chunk
        nothing checks none of whose blocks lies in a section taught in depth (it rests on
        brief, reference or practice sections). Its treatment comes from its sections, never
        from whether it has a check: a chunk resting on a section taught in depth is taught,
        a teaching move of its own, even with no check of its own (live, 5 Nov 2026, session
        c97eccc0). Read outside a plan, with no sections to go by, a chunk nothing checks
        is."""
        checked = self.check is not None or bool(self.checked_by)
        if self._stated is None:
            return not checked
        return self._stated and not checked

    @field_validator("points")
    @classmethod
    def taught(cls, value: list[Point]) -> list[Point]:
        if not value:
            raise ValueError("a chunk teaches at least one point")
        return value

    @field_validator("checked_by")
    @classmethod
    def stripped(cls, value: str) -> str:
        return value.strip()

    def example(self, example_id: str) -> ChunkExample | None:
        return next((e for e in self.examples if e.id == example_id), None)

    def cited_block_ids(self) -> list[str]:
        """The blocks its points, examples, check criteria and practice case cite, each
        once, in order."""
        cited = [b for point in self.points for b in point.cites]
        cited += [b for example in self.examples for b in example.cites]
        if self.check is not None:
            cited += [b for criterion in self.check.criteria for b in criterion.cites]
            if self.check.case is not None:
                cited += self.check.case.cites
        return _ids(cited)


class DocumentQuestion(_Model):
    """The document's own question, asked word for word: ``prompt`` is its block's words,
    filled by code. ``stage`` (``enums.documentQuestionStage``) places it right after the
    teaching of ``chunk``, or after the chunks at practice or mastery. ``key`` is the
    document's own answer, set by code; None when the document gives none, and it is then
    asked ungraded. ``media`` is the recording it plays."""

    id: str
    block_id: str = Field(alias="blockId")
    prompt: str
    chunk: str = ""
    stage: str
    key: ItemKey | None = None
    media: list[str] = Field(default_factory=list)

    @field_validator("id", "block_id", "prompt")
    @classmethod
    def written(cls, value: str) -> str:
        return _said(value, "a document question's id, block and prompt")

    @field_validator("stage")
    @classmethod
    def known_stage(cls, value: str) -> str:
        return _one_of(value, QUESTION_STAGES, "document question stage")

    @field_validator("chunk")
    @classmethod
    def stripped(cls, value: str) -> str:
        return value.strip()

    @field_validator("media")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)

    @property
    def graded(self) -> bool:
        return self.key is not None


class Misconception(_Model):
    """A wrong idea the document warns about or the capability invites, and the blocks
    that settle it. The assessor names it by id; the hint after a miss is written live
    from it and the material."""

    id: str
    wrong_idea: str = Field(alias="wrongIdea")
    cites: list[str] = Field(default_factory=list)

    @field_validator("id", "wrong_idea")
    @classmethod
    def written(cls, value: str) -> str:
        return _said(value, "a misconception's id and wrong idea")

    @field_validator("cites")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)


class TargetV3(_Model):
    """One capability the learner leaves the lesson with (Viji rule 6: an observable verb),
    what shows it, and everything that teaches and decides it. ``chunks`` are in teaching
    order; ``target_check`` is the check of the whole capability, asked at mastery, and
    again for entry and retrieval. A target that only runs the document's tasks teaches no
    chunk."""

    id: str
    kind: str
    capability: str
    evidence: str
    focus: str = FOCI[0]
    needs: list[str] = Field(default_factory=list)
    difficulty: str = DIFFICULTIES[1]
    priority: str = PRIORITIES[0]
    display_title: str = Field(alias="displayTitle", default="")
    source_heading: str = Field(alias="sourceHeading", default="")
    bridge: str = ""
    sources: list[SourceRef]
    chunks: list[Chunk] = Field(default_factory=list)
    target_check: CheckIntent | None = Field(alias="targetCheck", default=None)
    document_questions: list[DocumentQuestion] = Field(
        alias="documentQuestions", default_factory=list
    )
    misconceptions: list[Misconception] = Field(default_factory=list)
    tasks: list[Task] = Field(default_factory=list)

    @field_validator("id", "capability", "evidence")
    @classmethod
    def written(cls, value: str) -> str:
        return _said(value, "a target's id, capability and evidence")

    @field_validator("kind")
    @classmethod
    def known_kind(cls, value: str) -> str:
        return _one_of(value, TARGET_KINDS, "target kind")

    @field_validator("focus")
    @classmethod
    def known_focus(cls, value: str) -> str:
        return _one_of(value, FOCI, "focus")

    @field_validator("difficulty")
    @classmethod
    def known_difficulty(cls, value: str) -> str:
        return _one_of(value, DIFFICULTIES, "difficulty")

    @field_validator("priority")
    @classmethod
    def known_priority(cls, value: str) -> str:
        return _one_of(value, PRIORITIES, "priority")

    @field_validator("needs")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)

    @field_validator("sources")
    @classmethod
    def sourced(cls, value: list[SourceRef]) -> list[SourceRef]:
        if not value:
            raise ValueError("a target names the blocks it is built from")
        return value

    @field_validator("tasks")
    @classmethod
    def tasks_fit(cls, value: list[Task]) -> list[Task]:
        if len(value) > int(TASKS["maxTasksPerSegment"]):
            raise ValueError("too many tasks in one target")
        return value

    @model_validator(mode="before")
    @classmethod
    def without_retired(cls, data: Any) -> Any:
        """A stored target read with every instance of a retired kind absent
        (``RETIRED_KINDS``): each such example, and each check worked on such a case, its
        own or one an earlier check put up, as its intent and criteria were written on it.
        Nothing is put in their place: a chunk whose check goes flows on unchecked, and a
        target whose target check goes is decided by the document's question or task, or
        ends taught. A plan compiled now holds none (the compile refuses the kind)."""
        if not isinstance(data, dict) or not RETIRED_KINDS:
            return data

        def retired(item: Any) -> bool:
            return isinstance(item, dict) and item.get("kind") in RETIRED_KINDS

        whole_key = "targetCheck" if "targetCheck" in data else "target_check"
        chunks = [dict(c) if isinstance(c, dict) else c for c in data.get("chunks") or []]
        whole = data.get(whole_key)
        checks = [c["check"] for c in chunks if isinstance(c, dict)
                  and isinstance(c.get("check"), dict)]
        checks += [whole] if isinstance(whole, dict) else []
        gone_cases = {check["case"].get("id") for check in checks if retired(check.get("case"))}
        absent: list[str] = []

        def kept(check: Any) -> Any:
            if isinstance(check, dict) and (
                retired(check.get("case")) or check.get("uses") in gone_cases
            ):
                absent.append(str(check.get("id")))
                return None
            return check

        for chunk in chunks:
            if not isinstance(chunk, dict):
                continue
            examples = chunk.get("examples") or []
            if any(retired(e) for e in examples):
                absent.extend(str(e.get("id")) for e in examples if retired(e))
                chunk["examples"] = [e for e in examples if not retired(e)]
            chunk["check"] = kept(chunk.get("check"))
        whole = kept(whole)
        if not absent:
            return data
        log.info("plan target %s read without what was made for the lesson: %s",
                 data.get("id"), ", ".join(absent))
        return {**data, "chunks": chunks, whole_key: whole}

    @model_validator(mode="after")
    def teaches_or_runs(self) -> TargetV3:
        """A target teaches a chunk, runs a task or asks the document's own questions (a
        practice section of inline questions)."""
        if not self.chunks and not self.tasks and not self.document_questions:
            raise ValueError(
                f"target {self.id}: teaches no chunk and runs no task or document question"
            )
        return self

    @property
    def block_ids(self) -> list[str]:
        return [ref.block_id for ref in self.sources]

    @property
    def task_block_ids(self) -> frozenset[str]:
        return frozenset(pid for task in self.tasks for pid in task.paragraph_ids)

    def chunk(self, chunk_id: str) -> Chunk | None:
        return next((c for c in self.chunks if c.id == chunk_id), None)

    def checks(self) -> list[CheckIntent]:
        """Its chunks' check intents in teaching order, then its target check."""
        found = [chunk.check for chunk in self.chunks if chunk.check is not None]
        return [*found, self.target_check] if self.target_check is not None else found

    def examples(self) -> list[ChunkExample]:
        return [example for chunk in self.chunks for example in chunk.examples]

    def cases(self) -> list[PracticeCase]:
        """Its checks' practice cases, in teaching order."""
        return [check.case for check in self.checks() if check.case is not None]

    def instances(self) -> list[ChunkExample | PracticeCase]:
        """What it puts in front of the learner besides its points: its chunks' examples
        and its checks' practice cases."""
        return [*self.examples(), *self.cases()]

    def document_question(self, question_id: str) -> DocumentQuestion | None:
        return next((q for q in self.document_questions if q.id == question_id), None)


class Sequence(_Model):
    """An ordered list the document states, its items in its order, and the blocks that
    state it: a list's items, a table's first column, or one the author declared and code
    found in order."""

    id: str
    items: list[str]
    cites: list[str]

    @field_validator("id")
    @classmethod
    def named(cls, value: str) -> str:
        return _said(value, "a sequence's id")

    @field_validator("items")
    @classmethod
    def listed(cls, value: list[str]) -> list[str]:
        value = [item.strip() for item in value if item.strip()]
        if not value:
            raise ValueError("a sequence lists its items")
        return value

    @field_validator("cites")
    @classmethod
    def clean_ids(cls, value: list[str]) -> list[str]:
        return _ids(value)


class FidelityNumber(_Model):
    """A number the document states (``document_numbers``): its value in figures, the
    words the document writes it as, and the classes of unit (``LIMITS.lesson.fidelity.
    units``) the document binds it to in the same clause."""

    value: str
    forms: list[str] = Field(default_factory=list)
    units: list[str] = Field(default_factory=list)

    @field_validator("value")
    @classmethod
    def written(cls, value: str) -> str:
        return _said(value, "a number's value")

    @field_validator("units")
    @classmethod
    def known_units(cls, value: list[str]) -> list[str]:
        return [_one_of(unit, UNIT_CLASSES, "unit class") for unit in _ids(value)]


class Fidelity(_Model):
    """What the real-time guard holds the tutor's sentences to, computed by code from the
    document at compile time, never by a model."""

    numbers: list[FidelityNumber] = Field(default_factory=list)
    sequences: list[Sequence] = Field(default_factory=list)


#: What a document can be for (``enums.documentRole``).
DOCUMENT_ROLES = tuple(ENUMS["documentRole"])


class DocumentProfile(_Model):
    """What the planner recognised the document as: ``role`` is what it is for
    (``enums.documentRole``: a teacher's lesson plan, teaching notes, a set of questions,
    one question, reference, or a mix), ``kind`` a few words on what the material is
    ("poem", "Describe Image task with five image types", "grammar rule: articles") and
    ``approach`` one or two sentences on how a natural teacher teaches that kind of
    material. The live tutor teaches in that style; a plan without one is taught as
    before."""

    role: str
    kind: str = ""
    approach: str = ""

    @field_validator("role")
    @classmethod
    def known_role(cls, value: str) -> str:
        return _one_of(value, DOCUMENT_ROLES, "document role")

    @field_validator("kind", "approach")
    @classmethod
    def stripped(cls, value: str) -> str:
        return " ".join(value.split())


class BlueprintV3(_Model):
    """The lesson as sections of the document and the learning targets that teach them.

    ``profile`` is what the planner recognised the document as and how it is taught (None
    on a plan made before it was planned). ``gist`` is what the lesson is about and why,
    said after the learner's first reply. ``targets`` are in teaching order: a target's
    ``needs`` name earlier targets. ``warnings`` are what the compiler reported and did not
    refuse the lesson for."""

    schema_version: int = Field(alias="schemaVersion")
    compiler_version: str = Field(alias="compilerVersion")
    pedagogy_version: str = Field(alias="pedagogyVersion")
    source_digest: str = Field(alias="sourceDigest")
    locale: str
    title: str
    subtitle: str = ""
    goal: str
    gist: str = ""
    profile: DocumentProfile | None = None
    opening: str = ""
    opening_question: str = Field(alias="openingQuestion", default="")
    opening_variants: list[OpeningVariant] = Field(alias="openingVariants", default_factory=list)
    closing: str = ""
    sections: list[Section]
    targets: list[TargetV3]
    fidelity: Fidelity = Field(default_factory=Fidelity)
    media: list[Media] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("schema_version")
    @classmethod
    def current_schema(cls, value: int) -> int:
        if value != SCHEMA_VERSION:
            raise ValueError(f"schemaVersion {value} is not {SCHEMA_VERSION}")
        return value

    @model_validator(mode="before")
    @classmethod
    def without_retired_openings(cls, data: Any) -> Any:
        """A plan read with every welcome of a retired approach absent
        (``RETIRED_APPROACHES``), a stored one or one a compile just wrote. When the
        legacy welcome (``opening``, ``openingQuestion``) was one of them, it follows the
        first welcome kept, or is empty, and the session opens as a plan with none does
        (``turns.select_opening``)."""
        if not isinstance(data, dict) or not RETIRED_APPROACHES:
            return data
        key = "openingVariants" if "openingVariants" in data else "opening_variants"
        bank = data.get(key)
        if not isinstance(bank, list):
            return data
        gone = [v for v in bank if isinstance(v, dict) and v.get("approach") in RETIRED_APPROACHES]
        if not gone:
            return data
        kept = [v for v in bank if v not in gone]
        q_key = "openingQuestion" if "openingQuestion" in data else "opening_question"
        legacy = " ".join(str(data.get(q_key) or "").split())
        out = {**data, key: kept}
        if legacy and any(legacy == " ".join(str(v.get("question") or "").split()) for v in gone):
            first = next((v for v in kept if isinstance(v, dict)), None)
            out["opening"] = str(first.get("introduction") or "") if first else ""
            out[q_key] = str(first.get("question") or "") if first else ""
        log.info("plan read without a retired welcome: %s",
                 ", ".join(str(v.get("id")) for v in gone))
        return out

    @model_validator(mode="after")
    def holds_a_lesson(self) -> BlueprintV3:
        """The engine's physical cap on one lesson's targets, and at least one core."""
        most = int(COMPILE["maxTargets"])
        if not 1 <= len(self.targets) <= most:
            raise ValueError(f"{len(self.targets)} targets, a plan holds 1-{most}")
        if all(t.priority == "optional" for t in self.targets):
            raise ValueError("at least one target is core")
        return self

    @model_validator(mode="after")
    def treated_by_sections(self) -> BlueprintV3:
        """Each chunk knows whether any block it rests on lies in a section taught in
        depth, from its sections (``Chunk.said_in_passing``)."""
        in_depth = {b for s in self.sections if s.treatment == IN_DEPTH for b in s.block_ids}
        for target in self.targets:
            for chunk in target.chunks:
                chunk._stated = not any(
                    block in in_depth for point in chunk.points for block in point.cites
                )
        return self

    def target(self, target_id: str) -> TargetV3 | None:
        return next((t for t in self.targets if t.id == target_id), None)

    def section_of(self, block_id: str) -> Section | None:
        return next((s for s in self.sections if block_id in s.block_ids), None)

    def tasks(self) -> list[Task]:
        return [task for target in self.targets for task in target.tasks]

    def public_text(self) -> str:
        """What the lesson says about itself in the open: the words an opening may use."""
        return " ".join([
            self.title, self.subtitle, self.goal, self.gist,
            *(t.display_title for t in self.targets), *(t.capability for t in self.targets),
            *(p.text for t in self.targets for c in t.chunks for p in c.points),
        ])

    def board_items(self) -> dict[str, BoardItem]:
        return {
            item.id: item
            for target in self.targets
            for chunk in target.chunks
            for point in chunk.points
            for item in point.board
        }

    def media_by_id(self) -> dict[str, Media]:
        return {item.id: item for item in self.media}


# -- Blueprint v3: what code sets -------------------------------------------------------


def source_role_of(role: str) -> str:
    """The plan role (``enums.sourceRole``) of a block the document reader gave ``role``
    (``enums.documentBlockRole``), through ``LIMITS.lesson.compile.sourceRoleOf``. A plan
    role is its own; anything else is "" (code assigns every role)."""
    if role in SOURCE_ROLE_OF:
        return SOURCE_ROLE_OF[role]
    return role if role in SOURCE_ROLES else ""


def block_source_role(paragraph: Paragraph) -> str:
    """The role code gives a block for the target built from it: what the block is to the
    lesson (``block_role``) through ``sourceRoleOf``."""
    return source_role_of(block_role(paragraph))


def _block_line(paragraph: Paragraph) -> str:
    return " ".join(paragraph.text.split())


def later_blocks(chunks: Iterable[Chunk], chunk_id: str) -> frozenset[str]:
    """The blocks the points of the chunks after ``chunk_id`` in its target cite: the
    ideas still to come when it is taught."""
    listed = list(chunks)
    at = next((n for n, chunk in enumerate(listed) if chunk.id == chunk_id), len(listed))
    return frozenset(block for chunk in listed[at + 1:] for point in chunk.points
                     for block in point.cites)


def ideas_ahead(chunks: Iterable[Chunk], chunk_id: str) -> tuple[Chunk, ...]:
    """The chunks after ``chunk_id`` in its target whose points cite a block its material
    keeps: ideas its slice holds that are a later chunk's to teach. One block can hold two
    chunks' ideas, and a block its own check needs stays in its slice (``chunk_material``),
    so the slice alone cannot keep the next idea out of a turn that teaches this one: the
    card names these as held back (live, 5 Nov 2026, session 99897a8e: t1c1 and t1c2 both
    rest on P11, and the reply to t1c1's first try said t1c2's point before its case)."""
    listed = list(chunks)
    at = next((n for n, chunk in enumerate(listed) if chunk.id == chunk_id), len(listed))
    if at == len(listed):
        return ()
    kept = set(listed[at].material.block_ids)
    return tuple(
        chunk for chunk in listed[at + 1:]
        if any(block in kept for point in chunk.points for block in point.cites)
    )


def chunk_material(chunk: Chunk, source: LessonSource, secrets: Iterable[str] = (), *,
                   later: Iterable[str] = ()) -> Material:
    """A chunk's material as code sets it: the blocks its points, examples
    and criteria cite, in the document's order, less any block that gives away one of
    ``secrets`` (``plan_secrets``: what the plan's tasks hold back), and those blocks' own
    words, one block a line. A block a later chunk of its target teaches (``later``,
    ``later_blocks``) is that idea's: it stays out of this chunk's slice, so a turn that
    teaches this chunk never has the next one's point in front of it, unless this chunk's
    own check needs it (live, 5 Nov 2026, session c97eccc0: t1c1's material held P11,
    t1c2's point, and the reply to t1c1's first try taught t1c2 before its case)."""
    needed: set[str] = set()
    if chunk.check is not None:
        needed = {b for criterion in chunk.check.criteria for b in criterion.cites}
        if chunk.check.case is not None:
            needed |= set(chunk.check.case.cites)
    cited = set(chunk.cited_block_ids()) - (set(later) - needed)
    held = [secret for secret in secrets if secret.strip()]
    blocks = [
        p for p in source.paragraphs
        if p.id in cited and not any(leaks(secret, p.text) for secret in held)
    ]
    return Material.model_validate({
        "blockIds": [p.id for p in blocks], "text": "\n".join(_block_line(p) for p in blocks),
    })


def plan_secrets(source: LessonSource, tasks: Iterable[Task]) -> list[str]:
    """What the plan's tasks hold back that the document does not print outside them."""
    return [text for _task, _label, text in source_facts(source, tasks).secrets]


def chunk_in_depth(chunk: Chunk, sections: Iterable[Section]) -> bool:
    """A chunk is taught in depth when every block its points cite lies in a section taught
    in depth. It has a check where something there is worth testing; one with nothing worth
    testing has none and is worked through with the learner, ungraded."""
    treatment = {block: s.treatment for s in sections for block in s.block_ids}
    cited = [block for point in chunk.points for block in point.cites]
    return bool(cited) and all(treatment.get(block) == IN_DEPTH for block in cited)


def chunk_stated(chunk: Chunk, sections: Iterable[Section]) -> bool:
    """A chunk is only stated when every block its points cite lies in a section that is
    stated, never practised (``UNCHECKED``: brief or reference); it then has no check of
    its own (V17). A chunk that also rests on a section practised may have one."""
    treatment = {block: s.treatment for s in sections for block in s.block_ids}
    cited = [block for point in chunk.points for block in point.cites]
    return bool(cited) and all(treatment.get(block) in UNCHECKED for block in cited)


def target_stated(target_id: str, sections: Iterable[Section]) -> bool:
    """A target is only stated when every section it teaches is (``UNCHECKED``); it then
    has no target check (V17)."""
    treatments = treatments_of(sections, target_id)
    return bool(treatments) and all(t in UNCHECKED for t in treatments)


def stated_checks(target: TargetV3, sections: Iterable[Section]) -> list[str]:
    """V17: no check on what the plan only states (design 1.3): a chunk whose points rest
    only on brief or reference sections has no check intent, and a target whose sections
    are all brief or reference has no target check. The document's own questions are its
    own, and stay."""
    sections = list(sections)
    named = ", ".join(UNCHECKED)
    problems = [
        f"target {target.id} {chunk.check.id}: its chunk {chunk.id} rests only on sections "
        f"stated, not practised ({named}), and has no check"
        for chunk in target.chunks
        if chunk.check is not None and chunk_stated(chunk, sections)
    ]
    if target.target_check is not None and target_stated(target.id, sections):
        problems.append(f"target {target.id} {target.target_check.id}: its sections are all "
                        f"stated, not practised ({named}), and it has no target check")
    return problems


def deciding_check(target: TargetV3) -> str:
    """What decides a target, by id: its target check, else its last keyed
    document question at mastery, else its last task; "" when nothing does, and the target
    ends taught."""
    if target.target_check is not None:
        return target.target_check.id
    keyed = [q for q in target.document_questions if q.stage == MASTERY and q.graded]
    if keyed:
        return keyed[-1].id
    return target.tasks[-1].id if target.tasks else ""


#: What V10 says of a target taught in depth that nothing decides.
UNDECIDED = (
    "is taught in depth and nothing decides it: no target check, keyed document question "
    "at mastery or task"
)


def check_gaps(blueprint: BlueprintV3) -> list[str]:
    """V10: a target taught in depth that nothing decides. A chunk taught in depth with no
    check is no gap: a chunk with nothing worth testing has none, and the tutor works
    through it with the learner, ungraded (TCY #2, #9). The author is asked to fill a
    gap; what a repair leaves is a warning, never a refusal, and code fills nothing."""
    return [
        f"target {target.id}: {UNDECIDED}"
        for target in blueprint.targets
        if IN_DEPTH in treatments_of(blueprint.sections, target.id)
        and not deciding_check(target)
    ]


# -- Blueprint v3: what a plan must meet against its document ---------------------------


def _numbered(value: str, prefix: str) -> bool:
    """``value`` is ``prefix`` and a number from 1: ``t4c1`` under ``t4c``."""
    rest = value[len(prefix):] if value.startswith(prefix) else ""
    return rest.isdigit() and not rest.startswith("0")


def _owned_ids(target: TargetV3) -> list[str]:
    ids = [target.id]
    for chunk in target.chunks:
        ids.append(chunk.id)
        ids += [p.id for p in chunk.points]
        ids += [item.id for p in chunk.points for item in p.board]
        ids += [e.id for e in chunk.examples]
    for check in target.checks():
        ids.append(check.id)
        ids += [c.id for c in check.criteria]
        ids += [check.case.id] if check.case is not None else []
    ids += [q.id for q in target.document_questions]
    ids += [m.id for m in target.misconceptions]
    ids += [task.id for task in target.tasks]
    return ids


def _id_scheme(target: TargetV3) -> list[str]:
    """Ids are code's and say where they belong: ``t4c1``, ``t4c1p1``, ``t4c1b1``,
    ``t4c1x1``, ``t4c1k``, ``t4k``, ``t4c1k.1``, ``t4c1kc``, ``t4q1``, ``t4m1``."""
    wrong: list[tuple[str, str]] = []
    for chunk in target.chunks:
        if not _numbered(chunk.id, f"{target.id}c"):
            wrong.append((chunk.id, f"{target.id}c<n>"))
        wrong += [(p.id, f"{chunk.id}p<n>") for p in chunk.points
                  if not _numbered(p.id, f"{chunk.id}p")]
        wrong += [(item.id, f"{chunk.id}b<n>") for p in chunk.points for item in p.board
                  if not _numbered(item.id, f"{chunk.id}b")]
        wrong += [(e.id, f"{chunk.id}x<n>") for e in chunk.examples
                  if not _numbered(e.id, f"{chunk.id}x")]
        if chunk.check is not None and chunk.check.id != f"{chunk.id}k":
            wrong.append((chunk.check.id, f"{chunk.id}k"))
    if target.target_check is not None and target.target_check.id != f"{target.id}k":
        wrong.append((target.target_check.id, f"{target.id}k"))
    for check in target.checks():
        wrong += [(c.id, f"{check.id}.<n>") for c in check.criteria
                  if not _numbered(c.id, f"{check.id}.")]
        if check.case is not None and check.case.id != f"{check.id}{CASE_SUFFIX}":
            wrong.append((check.case.id, f"{check.id}{CASE_SUFFIX}"))
    wrong += [(q.id, f"{target.id}q<n>") for q in target.document_questions
              if not _numbered(q.id, f"{target.id}q")]
    wrong += [(m.id, f"{target.id}m<n>") for m in target.misconceptions
              if not _numbered(m.id, f"{target.id}m")]
    return [f"target {target.id}: id {found} is not {shape}" for found, shape in wrong]


def _uses_problem(check: CheckIntent, cases: set[str], examples: set[str], at: str,
                  *, whole: bool) -> list[str]:
    """V4 for what a check is built on: its own practice case when it has one, else a case
    an earlier check put up (``cases``), the learner's own words or nothing; never one of
    the chunks' examples (``examples``), which the tutor shows and explains. A check that
    is worked on something of its own (``case_required``) uses a case or the learner's own
    words (``worked_on``)."""
    where = f"{at} {check.id}"
    if check.case is not None and check.uses != check.case.id:
        return [f"{where}: has the practice case {check.case.id} and is built on "
                f"{check.uses or 'nothing'}"]
    if check.uses in examples:
        return [f"{where}: uses {check.uses}, an example the tutor shows and explains; a "
                "check is worked on a practice case of its own"]
    if check.uses not in ("", USES_LEARNER) and check.uses not in cases:
        return [f"{where}: uses {check.uses}, which is no practice case put up by then (a "
                f"case's id, {USES_LEARNER} or nothing)"]
    if case_required(check.kind, whole=whole) and not worked_on(check.uses, cases):
        what = "the target check, asked unaided," if whole else f"a check of kind {check.kind}"
        return [f"{where}: is {what} and has nothing to work on: a practice case from the "
                f"document, or the learner's own words ({USES_LEARNER})"]
    return []


def _plan_references_v3(blueprint: BlueprintV3) -> list[str]:
    """V4 across the plan: ids unique across the plan; sections and targets name each other;
    needs point backwards."""
    problems: list[str] = []
    order = {target.id: at for at, target in enumerate(blueprint.targets)}
    owned = [value for target in blueprint.targets for value in _owned_ids(target)]
    owned += [sequence.id for sequence in blueprint.fidelity.sequences]
    problems += [f"id {value} repeats across the plan" for value in _repeats(owned)]
    named = {t for section in blueprint.sections for t in section.target_ids}
    for section in blueprint.sections:
        problems += [
            f"section {section.heading or section.block_ids[0]!r}: maps to unknown target {t}"
            for t in section.target_ids if t not in order
        ]
    problems += [f"target {t.id}: teaches no section" for t in blueprint.targets
                 if t.id not in named]
    for target in blueprint.targets:
        at = f"target {target.id}"
        for needed in target.needs:
            if needed == target.id:
                problems.append(f"{at}: needs itself")
            elif needed not in order:
                problems.append(f"{at}: needs unknown target {needed}")
            elif order[needed] >= order[target.id]:
                problems.append(f"{at}: comes before {needed}, which it needs")
    return problems


def _target_references_v3(target: TargetV3, shown: Iterable[str],
                          plan_media: Iterable[str], examples: Iterable[str] = ()) -> list[str]:
    """V4 within a target: ids in their shape; ``checkedBy`` and a document question's
    ``chunk`` agree; ``uses`` names the check's own practice case or one put up by then
    (``shown``: the cases of earlier targets), never an example (``examples``: the plan's,
    the target's own besides); media are the plan's (``plan_media``)."""
    at = f"target {target.id}"
    problems = _id_scheme(target)
    seen = set(shown)
    demonstrations = set(examples) | {example.id for example in target.examples()}
    chunks = {chunk.id for chunk in target.chunks}
    questions = {q.id: q for q in target.document_questions}
    for question in target.document_questions:
        if question.chunk and question.chunk not in chunks:
            problems.append(f"{at} {question.id}: is placed on unknown chunk "
                            f"{question.chunk}")
        if bool(question.chunk) != (question.stage == ON_CHUNK):
            problems.append(f"{at} {question.id}: names a chunk exactly when its stage is "
                            f"{ON_CHUNK}")
    for chunk in target.chunks:
        if chunk.checked_by:
            question = questions.get(chunk.checked_by)
            if question is None:
                problems.append(f"{at} {chunk.id}: is checked by unknown document "
                                f"question {chunk.checked_by}")
            elif question.chunk != chunk.id:
                problems.append(f"{at} {chunk.id}: is checked by {question.id}, which is "
                                "not placed on it")
        if chunk.check is not None:
            seen |= {chunk.check.case.id} if chunk.check.case is not None else set()
            problems += _uses_problem(chunk.check, seen, demonstrations, at, whole=False)
    if target.target_check is not None:
        check = target.target_check
        seen |= {check.case.id} if check.case is not None else set()
        problems += _uses_problem(check, seen, demonstrations, at, whole=True)
    media = set(plan_media)
    referenced = [m for e in target.instances() for m in e.media]
    referenced += [m for q in target.document_questions for m in q.media]
    referenced += [m for task in target.tasks for m in task.stimulus.media]
    referenced += [m for task in target.tasks for item in task.items for m in item.media]
    problems += [f"{at}: media {m} is not one of the plan's media"
                 for m in dict.fromkeys(referenced) if m not in media]
    return problems


def _sections_v3(blueprint: BlueprintV3, source: LessonSource) -> list[str]:
    """V1-V3: the sections are the document's blocks in order, each once; a skipped
    section loses nothing taught nowhere else; every block of a taught section that is not
    a heading is a source of one of its targets or a task's block."""
    from tutor_agent.lesson.text import uncovered_skips

    known = source.by_id()
    order = [p.id for p in source.paragraphs]
    listed = [b for section in blueprint.sections for b in section.block_ids]
    problems = [f"lesson: unknown block {b} in a section" for b in listed if b not in known]
    problems += [f"lesson: block {b} is in more than one section" for b in _repeats(listed)]
    missing = [b for b in order if b not in listed]
    if missing:
        problems.append(f"lesson: blocks in no section: {', '.join(missing)}")
    if not missing and listed != order:
        problems.append("lesson: the sections are not the document's blocks in order")
    skipped = [known[b] for s in blueprint.sections if s.skipped for b in s.block_ids
               if b in known]
    taught = [b for s in blueprint.sections if not s.skipped for b in s.block_ids]
    dropped = uncovered_skips(
        skipped, source.text(taught), min_words=int(COMPILE["skipMinContentWords"]),
        covered_share=float(COMPILE["skipCoveredShare"]),
    )
    if dropped:
        problems.append(
            f"lesson: skipped blocks teach content found nowhere else: {', '.join(dropped)}"
        )
    skipped_ids = {p.id for p in skipped}
    for section in blueprint.sections:
        if section.skipped:
            continue
        mine = [t for t in blueprint.targets if t.id in section.target_ids]
        cited = {b for t in mine for b in [*t.block_ids, *t.task_block_ids]}
        lost = [b for b in section.block_ids
                if b in known and known[b].kind != "heading" and b not in cited]
        if lost:
            problems.append(
                f"section {section.heading or section.block_ids[0]!r}: blocks no target of "
                f"it teaches: {', '.join(lost)}"
            )
    problems += [f"target {t.id}: is built from a skipped section" for t in blueprint.targets
                 if any(b in skipped_ids for b in t.block_ids)]
    return problems


def _quoted_lines(text: str, quoted: str) -> list[str]:
    """The lines of ``text`` that are not ``quoted``'s words exactly (case, spacing,
    dashes and a quoted sentence's end punctuation aside)."""
    return [
        line for line in (line.strip() for line in text.splitlines())
        if line and normalise_quote(line).strip(_QUOTE_ENDS) not in quoted
    ]


def _material_problems(chunk: Chunk, source: LessonSource, secrets: list[str],
                       at: str, later: Iterable[str] = ()) -> list[str]:
    expected = chunk_material(chunk, source, secrets, later=later)
    if chunk.material.block_ids != expected.block_ids:
        return [f"{at}: its material is not the blocks it cites, in order, less a task's "
                f"held-back ones and a later chunk's ({', '.join(expected.block_ids)})"]
    if chunk.material.text != expected.text:
        return [f"{at}: its material text is not its blocks' own words, one block a line"]
    return []


def _citations_v3(target: TargetV3, source: LessonSource, secrets: list[str],
                  practice_tasks: Iterable[str],
                  instances: Mapping[str, ChunkExample | PracticeCase],
                  task_blocks: Iterable[str] = ()) -> list[str]:
    """V6: every cite names a block of the document; a point, a criterion and a
    misconception rest on the target's own blocks, a criterion also on the blocks of the
    case its check uses (``instances``: the plan's examples and cases by id), so a check
    may draw on any earlier chunk of its target; material is what code assembles; an
    example may cite any block but a practice task's, and an illustration the target's own
    blocks only (the idea it shows is the target's); a practice case cites no task's block
    at all (``task_blocks``: a worked example is a demonstration, never a case)."""
    at = f"target {target.id}"
    known = source.by_id()
    sources = set(target.block_ids)
    practice_tasks = set(practice_tasks)
    task_blocks = set(task_blocks) | practice_tasks
    problems: list[str] = []

    def cite(where: str, cites: Iterable[str], allowed: set[str] | None) -> None:
        cites = list(cites)
        problems.extend(f"{where}: cites {b}, no block of the document"
                        for b in cites if b not in known)
        if allowed is not None:
            stray = [b for b in cites if b in known and b not in allowed]
            if stray:
                problems.append(f"{where}: cites {', '.join(stray)}, blocks this target is "
                                "not built from")

    def instance_cites(instance: ChunkExample | PracticeCase) -> None:
        own = isinstance(instance, ChunkExample) and instance.illustration
        cite(f"{at} {instance.id}", instance.cites, sources if own else None)
        if own and not instance.cites:
            problems.append(f"{at} {instance.id}: an illustration cites the block whose "
                            "idea it shows")
        spoiled = [b for b in instance.cites if b in practice_tasks]
        if spoiled:
            problems.append(f"{at} {instance.id}: cites {', '.join(spoiled)}, a practice "
                            "task's block, which it would give away")
        demonstrated = [b for b in instance.cites if b in task_blocks and b not in spoiled]
        if isinstance(instance, PracticeCase) and demonstrated:
            problems.append(f"{at} {instance.id}: a practice case cites "
                            f"{', '.join(demonstrated)}, a worked example's block; a worked "
                            "example is demonstrated, never a case: work the check on the "
                            "learner's own words (uses learner, no case), on a case of the "
                            "document's that is no task's, or leave the check out")

    def check_cites(check: CheckIntent) -> None:
        used = check.case or instances.get(check.uses)
        allowed = sources | set(used.cites if used is not None else [])
        for criterion in check.criteria:
            cite(f"{at} {criterion.id}", criterion.cites, allowed)
        if check.case is not None:
            instance_cites(check.case)

    for chunk in target.chunks:
        for point in chunk.points:
            cite(f"{at} {point.id}", point.cites, sources)
        for example in chunk.examples:
            instance_cites(example)
        if chunk.check is not None:
            check_cites(chunk.check)
        cite(f"{at} {chunk.id} material", chunk.material.block_ids, None)
        problems += _material_problems(chunk, source, secrets, f"{at} {chunk.id}",
                                       later_blocks(target.chunks, chunk.id))
    if target.target_check is not None:
        check_cites(target.target_check)
    for misconception in target.misconceptions:
        cite(f"{at} {misconception.id}", misconception.cites, sources)
    for question in target.document_questions:
        if question.key is not None:
            cite(f"{at} {question.id} key", question.key.cites, None)
    return problems


def unseen_picture(media: Iterable[str], source: LessonSource) -> list[str]:
    """The images of a picture case that the tutor knows nothing of (no ``about``): an
    answer worked on a picture nobody described cannot be judged."""
    known = source.media_by_id()
    return [m for m in media if m in known and not known[m].about.strip()]


def _instance_problems(instance: ChunkExample | PracticeCase, where: str,
                       source: LessonSource) -> list[str]:
    """V7 for one example or practice case: quoted words are the document's exactly, a
    picture an image its cited block links; a picture case is one the tutor has a
    description of; an illustration is the tutor's own words, written whole, with no
    media (what it may say is the review's to judge)."""
    what = "practice case" if isinstance(instance, PracticeCase) else "example"
    if isinstance(instance, ChunkExample) and instance.illustration:
        problems = [f"{where}: an illustration shows no media"] if instance.media else []
        if not instance.text.strip():
            problems.append(f"{where}: an illustration needs its text, written in full")
        return problems
    media = source.media_by_id()
    if instance.picture:
        linked = {m.id for m in source.media_of(instance.cites)}
        problems = []
        if instance.text.strip():
            problems.append(f"{where}: a picture has no text; its about says what it shows")
        if not instance.media:
            problems.append(f"{where}: a picture names the image it shows")
        problems += [
            f"{where}: {m} is not an image linked from a block it cites"
            for m in instance.media
            if m not in linked or media[m].kind != "image"
        ]
        if isinstance(instance, PracticeCase):
            problems += [
                f"{where}: picture {m} has no description, so an answer on it cannot be judged"
                for m in unseen_picture(instance.media, source)
            ]
        return problems
    problems = [f"{where}: only a picture shows media"] if instance.media else []
    if not instance.text.strip():
        return [*problems, f"{where}: a {instance.kind} {what} needs its text"]
    quoted = normalise_quote(source.text(instance.cites))
    return problems + [
        f"{where}: a {instance.kind} {what} is the document's words exactly, from the "
        f"blocks it cites, and {line!r} is not"
        for line in _quoted_lines(instance.text, quoted)
    ]


def _examples_v3(target: TargetV3, source: LessonSource) -> list[str]:
    """V7: a quoted example or practice case is the document's words exactly, from the
    blocks it cites, a line each; a picture names an image linked from a block it cites and
    says nothing; a picture case is one the tutor has a description of."""
    at = f"target {target.id}"
    return [problem for instance in target.instances()
            for problem in _instance_problems(instance, f"{at} {instance.id}", source)]


def _checks_v3(target: TargetV3, facts: SourceFacts) -> list[str]:
    """V8 and V9: a check intent says what to verify, never a question, with at least one
    criterion; every criterion cites a block; a criterion, a point, its board, a second
    angle and an illustration state only numbers the document states."""
    at = f"target {target.id}"
    problems: list[str] = []
    for check in target.checks():
        if check.intent.rstrip().endswith("?"):
            problems.append(f"{at} {check.id}: a check intent says what to verify; it is "
                            "never a question")
        if not check.criteria:
            problems.append(f"{at} {check.id}: has no criterion a right answer meets")
        for criterion in check.criteria:
            if not criterion.cites:
                problems.append(f"{at} {criterion.id}: cites no block that makes it right")
            problems += [f"{at} {criterion.id}: {NUMBER_PROBLEM} ({x})"
                         for x in invented_numbers(criterion.says, facts.numbers)]
    for chunk in target.chunks:
        for point in chunk.points:
            said = " ".join([point.text, *(t for item in point.board for t in item.texts())])
            problems += [f"{at} {point.id}: {NUMBER_PROBLEM} ({x})"
                         for x in invented_numbers(said, facts.numbers)]
        problems += [f"{at} {chunk.id} altAngle: {NUMBER_PROBLEM} ({x})"
                     for x in invented_numbers(chunk.alt_angle, facts.numbers)]
        problems += [f"{at} {example.id}: {NUMBER_PROBLEM} ({x})"
                     for example in chunk.examples if example.illustration
                     for x in invented_numbers(f"{example.text} {example.use}", facts.numbers)]
    return problems


def _questions_v3(target: TargetV3, source: LessonSource) -> list[str]:
    """V11: the target asks each question it cites as practice, word for word, from its
    own block; a key cites the block that gives it and is the document's own words."""
    at = f"target {target.id}"
    known = source.by_id()
    asked = {block.id: block for block in asked_blocks(target, source)}
    problems = [
        f"{at}: {block_id} is the document's question to the learner; it is asked as a "
        "document question, word for word"
        for block_id in asked
        if not any(q.block_id == block_id for q in target.document_questions)
    ]
    for question in target.document_questions:
        where = f"{at} {question.id}"
        block = known.get(question.block_id)
        if block is None:
            problems.append(f"{where}: asks unknown block {question.block_id}")
            continue
        if question.block_id not in asked:
            problems.append(f"{where}: {question.block_id} is not a question this target "
                            "cites as practice")
        if not asks_block(question.prompt, block):
            problems.append(f"{where}: asks {question.block_id}'s question word for word")
        key = question.key
        if key is None:
            continue
        if not key.cites:
            problems.append(f"{where}: its key cites the block that gives it")
            continue
        given = normalise_quote(source.text(key.cites))
        problems += [
            f"{where}: its key is the document's own, and {answer!r} is not in the blocks "
            "it cites"
            for answer in [key.expected, *key.accept]
            if normalise_quote(answer).strip(_QUOTE_ENDS) not in given
        ]
    return problems


def _said_v3(target: TargetV3) -> list[tuple[str, str]]:
    """``(where, text)`` for what the tutor says, writes or works from while teaching the
    target, before its practice: a task's secret and a recording's words never stand
    there."""
    at = f"target {target.id}"
    texts = [(f"{at} bridge", target.bridge)]
    for chunk in target.chunks:
        for point in chunk.points:
            texts.append((f"{at} {point.id}", point.text))
            texts += [(f"{at} {point.id} board {item.id}", " ".join(item.texts()))
                      for item in point.board]
        texts.append((f"{at} {chunk.id} altAngle", chunk.alt_angle))
        texts += [(f"{at} {e.id}", f"{e.text} {e.use}") for e in chunk.examples]
    for check in target.checks():
        texts.append((f"{at} {check.id}", check.intent))
        texts += [(f"{at} {c.id}", c.says) for c in check.criteria]
        if check.case is not None:
            texts.append((f"{at} {check.case.id}", check.case.text))
    return [(where, text) for where, text in texts if text.strip()]


def _held_back_v3(target: TargetV3, source: LessonSource, facts: SourceFacts) -> list[str]:
    """V12 and V13: no task's secret in what the target teaches or in its material, and
    no recording's words in anything said before the learner hears it."""
    said = _said_v3(target)
    material = [(f"target {target.id} {c.id} material", c.material.text)
                for c in target.chunks]
    problems = [
        f"{where}: gives away task {task_id}'s {label}"
        for task_id, label, secret in facts.secrets
        for where, text in [*said, *material]
        if leaks(secret, text)
    ]
    teaching = [b for b in target.block_ids if b not in target.task_block_ids]
    heard = [m for m in source.media_of(teaching) if m.kind == "audio" and m.about]
    problems += [
        f"{where}: says recording {recording.id}'s words before the learner hears it"
        for recording in heard
        for where, text in said
        if says_recording(recording.about, text)
    ]
    return problems


def _images_placed_v3(blueprint: BlueprintV3, source: LessonSource) -> list[str]:
    """V14 across the plan: each image a taught block links outside a task is shown once:
    as a picture example or a picture case, or by the document question whose block holds
    it; a worked example's image may also be a picture example, once (a demonstration,
    never a case)."""
    media = source.media_by_id()
    shown = [m for t in blueprint.targets for e in t.instances() if e.picture for m in e.media]
    shown += [m for t in blueprint.targets for q in t.document_questions for m in q.media
              if m in media and media[m].kind == "image"]
    problems = [f"lesson: image {m} is shown more than once" for m in _repeats(shown)]
    for target in blueprint.targets:
        teaching = [b for b in target.block_ids if b not in target.task_block_ids]
        problems += [
            f"target {target.id}: image {found.id} is shown nowhere: no picture example, "
            "practice case or document question shows it"
            for found in source.media_of(teaching)
            if found.kind == "image" and found.id not in shown
        ]
    return problems


def _target_placed_v3(target: TargetV3, source: LessonSource) -> list[str]:
    """V14 within a target: each recording linked from a block it asks as a document
    question is played once, by its document question (a recording that no task and no
    document question plays is not placed, and the plan says so: ``unshown_media``); a
    question plays only what its target's blocks link; a perform check asks nothing a
    transcript cannot show."""
    at = f"target {target.id}"
    asked = [block.id for block in asked_blocks(target, source)]
    played = [m for q in target.document_questions for m in q.media]
    problems = [
        f"{at}: recording {found.id} is played by exactly one document question"
        for found in source.media_of(asked)
        if found.kind == "audio" and played.count(found.id) != 1
    ]
    linked = {found.id for found in source.media_of(target.block_ids)}
    problems += [
        f"{at} {q.id}: shows or plays {m}, which the target's blocks do not link"
        for q in target.document_questions for m in q.media if m not in linked
    ]
    problems += [
        f"{at} {criterion.id}: needs acoustic evidence a transcript cannot give: "
        f"{criterion.says!r}"
        for check in target.checks() if check.kind == "perform"
        for criterion in check.criteria
        if acoustic_criterion(check.kind, "", criterion.says)
    ]
    return problems


def _sequences_v3(blueprint: BlueprintV3, source: LessonSource) -> list[str]:
    """V15: every sequence's items occur in its cited blocks, in that order."""
    known = source.by_id()
    problems: list[str] = []
    for sequence in blueprint.fidelity.sequences:
        where = f"fidelity sequence {sequence.id}"
        unknown = [b for b in sequence.cites if b not in known]
        if not sequence.cites or unknown:
            problems.append(f"{where}: cites the blocks that state it"
                            + (f"; {', '.join(unknown)} is no block" if unknown else ""))
            continue
        text, at = normalise_quote(source.text(sequence.cites)), 0
        for item in sequence.items:
            wanted = normalise_quote(item)
            found = text.find(wanted, at)
            if found < 0:
                problems.append(f"{where}: {item!r} is not in its blocks after the item "
                                "before it")
                break
            at = found + len(wanted)
    return problems


def _drawn_and_run_v3(target: TargetV3) -> list[str]:
    """V16: every board note can be drawn, and the target is built from every block of
    the tasks it runs."""
    at = f"target {target.id}"
    problems = [
        problem
        for chunk in target.chunks for point in chunk.points for item in point.board
        for problem in board_problems(item, f"{at} {point.id} board {item.id}")
    ]
    sources = set(target.block_ids)
    for task in target.tasks:
        missing = [b for b in task.paragraph_ids if b not in sources]
        if missing:
            problems.append(f"{at}: runs task {task.id} but is not built from its blocks "
                            f"{', '.join(missing)}")
    return problems


def target_rules(
    target: TargetV3, source: LessonSource, facts: SourceFacts, *,
    practice_tasks: Iterable[str] = (), task_blocks: Iterable[str] = (),
    instances: Mapping[str, ChunkExample | PracticeCase] | None = None,
    shown: Iterable[str] = (), plan_media: Iterable[str] | None = None,
) -> list[str]:
    """The rules of ``validate_v3`` one target meets on its own (V4 within it, V5-V9,
    V11-V13, V14 within it, V16): what the compiler sends back to that target's author.
    ``practice_tasks`` are the blocks of the plan's practice tasks, ``task_blocks`` every
    task's, which no practice case a compile writes cites (a worked example is a
    demonstration; ``validate_v3`` passes none, so a stored plan worked on one still
    loads), ``instances`` every example and practice case of the plan by id (the target's
    own when None), ``shown`` the practice cases of earlier targets and ``plan_media`` the
    plan's media (the document's when None)."""
    instances = {e.id: e for e in target.instances()} if instances is None else instances
    media = [m.id for m in source.media] if plan_media is None else plan_media
    secrets = [text for _task, _label, text in facts.secrets]
    examples = [i for i, instance in instances.items() if isinstance(instance, ChunkExample)]
    problems = _target_references_v3(target, shown, media, examples)
    problems += [
        f"target {target.id}: source {ref.block_id} has role {ref.role!r}, not one of "
        f"{', '.join(SOURCE_ROLES)}"
        for ref in target.sources if ref.role not in SOURCE_ROLES
    ]
    problems += _citations_v3(target, source, secrets, practice_tasks, instances, task_blocks)
    problems += _examples_v3(target, source)
    problems += _checks_v3(target, facts)
    problems += _questions_v3(target, source)
    problems += _held_back_v3(target, source, facts)
    problems += _target_placed_v3(target, source)
    problems += _drawn_and_run_v3(target)
    problems += _board_slashes_v3(target, source)
    return problems


def practice_task_blocks(targets: Iterable[TargetV3]) -> frozenset[str]:
    """The blocks of every task the targets run that the learner attempts first (a practice
    task, a worked example the document has them try first): no example may cite them."""
    return frozenset(
        pid for t in targets for task in t.tasks if task.role == "practice" or task.try_first
        for pid in task.paragraph_ids
    )


def task_blocks_of(targets: Iterable[TargetV3]) -> frozenset[str]:
    """The blocks of every task the targets run, worked or practice: no case cites one."""
    return frozenset(pid for t in targets for pid in t.task_block_ids)


#: A slash between two words ("rose/fell", "a / an"): alternatives set apart by a slash.
_SLASHED = re.compile(r"[^\W\d_][\w'’-]*\s*/\s*[^\W\d_][\w'’-]*")


@functools.lru_cache(maxsize=8)
def _slash_forms(document: str) -> tuple[str, bool]:
    """The document's text as ``normalise_quote`` reads it, and whether the document
    itself marks pauses with a spaced slash between words."""
    spaced = re.search(r"[^\W\d_]\s+/\s+[^\W\d_]", document) is not None
    return normalise_quote(document), spaced


def slashed_alternatives(text: str, document: str) -> list[str]:
    """The alternatives ``text`` sets apart with a slash ("rose/fell", "a / an"; TCY #21:
    one per line in a list, or joined with "or"), each as written, unless the document
    (its whole text) writes those words with a slash between them itself ("and/or", a
    pause mark in a Read Aloud passage). A slash with a space each side is a pause mark,
    not an alternative, when the document marks pauses that way itself. A slash between
    figures (a fraction, a date) is none."""
    quoted, spaced_marks = _slash_forms(document)
    found = []
    for match in _SLASHED.finditer(text):
        span = match.group(0)
        if normalise_quote(span) in quoted:
            continue
        if spaced_marks and re.search(r"\s/\s", span):
            continue
        found.append(span)
    return found


def _board_slashes_v3(target: TargetV3, source: LessonSource) -> list[str]:
    """V16 for the board's words: no slash sets alternatives apart on a board line
    (``slashed_alternatives``)."""
    at = f"target {target.id}"
    document = source.text()
    return [
        f"{at} {point.id} board {item.id}: {span!r} sets alternatives apart with a slash; put "
        "each on its own line, or join them with \"or\""
        for chunk in target.chunks for point in chunk.points for item in point.board
        for text in item.texts() for span in slashed_alternatives(text, document)
    ]


def validate_v3(blueprint: BlueprintV3, source: LessonSource) -> list[str]:
    """Every rule a v3 plan must meet against its document (V1-V17 but V10, which is
    ``check_gaps``; V17 is ``stated_checks``); an empty list means it may be taught. Each is
    a structure or a
    fidelity rule: whether an example is an instance, a check is answerable, free of echo
    and worth asking, and a fact is in order are the reviewer's to judge, not code's. V5 (a
    source's role) and V8's kind are also held by the models."""
    facts = source_facts(source, blueprint.tasks())
    problems = _sections_v3(blueprint, source)
    problems += _plan_references_v3(blueprint)
    practice_tasks = practice_task_blocks(blueprint.targets)
    instances = {e.id: e for t in blueprint.targets for e in t.instances()}
    plan_media = set(blueprint.media_by_id())
    shown: set[str] = set()
    for target in blueprint.targets:
        problems += target_rules(
            target, source, facts, practice_tasks=practice_tasks, instances=instances,
            shown=frozenset(shown), plan_media=plan_media,
        )
        problems += stated_checks(target, blueprint.sections)
        shown |= {case.id for case in target.cases()}
    problems += _images_placed_v3(blueprint, source)
    problems += _sequences_v3(blueprint, source)
    return problems
