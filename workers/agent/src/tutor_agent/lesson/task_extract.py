"""The document's tasks, read by their shape before the plan is outlined (ADR-048).

A lesson PDF teaches, then sets tasks: a worked example and the practice tasks. Each is a
block the document frames the same way every time: a heading ("Worked example",
"Practice Task 1", "Exercise 2"), the instruction sentence, a stimulus (a passage, an
image, a "Play Audio N" cue, options A to F, numbered gaps, a word box, a situation), and
what follows (a key, a model response, "Student Focus", a self-check, "Review:", a
"Tutor:" staging paragraph, an "Answer guide for the tutor").
``docs/reference/task-catalogue.md`` is the survey this reader was first drawn from;
``docs/reference/tasks.md`` is the contract.

The words a document opens a task with and labels its parts with are a published
vocabulary (``LIMITS.lesson.tasks.labels``), never a pattern for one publisher's wording.
The reader works on the paragraphs ``lesson/source.py`` gives it, typed by what the page
is (a heading and its level, a list item, a table row and its cells) and, when the web
reader understood the page, by what each block does (a script, an answer, an instruction).

Everything here is deterministic and model-free: code decides what is a task, what is
shown, what is held back until the task's reveal moment, and what the attempt is graded
against, so no model ever turns an instruction, a key or a model answer into a teaching
step. A block ends at the next task heading, at a heading that ranks with the block's own
or above it, or at the end of the document, never at a page break. A task block with no
instruction sentence of its own takes its section's ("Treat each item like the real
task...") or, framed exactly like the task before it, that task's; failing both it is left
out and reported, and the rest of the lesson is prepared. Only a script, an answer guide
or a reveal gate that no task holds stops the lesson: the plan would show it.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tutor_agent.lesson.blueprint import (
    TASKS,
    Task,
    TaskItem,
    TaskStimulus,
    TaskTiming,
    block_role,
)
from tutor_agent.lesson.source import (
    LABELS,
    SHAPE_HEADING_LEVEL,
    LessonSource,
    Paragraph,
    is_practice_heading,
    unmarked,
)
from tutor_agent.limits import ENUMS

BLOCKING, WARNING = ENUMS["publicationProblemSeverity"]
EXTRACT = TASKS["extract"]
FIELDS: Mapping[str, list[str]] = LABELS["fields"]

#: Dashes as the documents draw them, including the soft hyphen some extractions emit.
_DASH = r"[-–—­]"


# -- the vocabulary as patterns ----------------------------------------------------------


def _phrase(phrase: str, *, upper: bool = False, title: bool = False) -> str:
    """A vocabulary phrase as a pattern: its first letter a capital and the rest in any
    case (``upper``: every letter a capital; ``title``: every word's first letter), any run
    of space between its words, a slash however spaced, either dash and either apostrophe."""
    phrase = re.sub(r"\s*/\s*", "/", phrase.strip())
    out = []
    for at, char in enumerate(phrase):
        starts_word = at == 0 or not phrase[at - 1].isalpha()
        if char.isspace():
            out.append(r"\s+")
        elif char == "/":
            out.append(r"\s*/\s*")
        elif char in "-–":
            out.append("[-–]")
        elif char in "'’":
            out.append("['’]")
        elif char.isalpha() and (at == 0 or upper or (title and starts_word)):
            out.append(re.escape(char.upper()))
        elif char.isalpha():
            out.append(f"[{re.escape(char.lower())}{re.escape(char.upper())}]")
        else:
            out.append(re.escape(char))
    return "".join(out)


def _either(phrases: Iterable[str], *, upper: bool = False) -> str:
    """The phrases as one alternation, longest first so a phrase never stops inside a
    longer one ("Answer" inside "Answer guide for the tutor")."""
    ordered = sorted(set(phrases), key=lambda p: (-len(p), p))
    return "(?:" + "|".join(_phrase(p, upper=upper) for p in ordered) + ")"


_WORKED = list(LABELS["worked"])
#: The phrases with which a worked example has the learner try it before its model.
_TRY_FIRST = tuple(" ".join(p.casefold().split()) for p in LABELS["tryFirst"])
_PRACTICE = list(LABELS["practice"])
#: A task word of one word opens a task with its number, or alone as a heading ("8.
#: Exercise"); a longer phrase also alone at the start of a paragraph.
_PRACTICE_MULTI = [p for p in _PRACTICE if len(p.split()) > 1]
_PRACTICE_SINGLE = [p for p in _PRACTICE if len(p.split()) == 1]
#: What opens a task heading's subtitle: a colon, or a dash with a space each side
#: ("Worked Example 1 - Bar Chart", "Practice 2 – Map").
_SUBTITLE = re.compile(r":\s*|\s+" + _DASH + r"\s+")

_HEADING = re.compile(
    r"(?<![\w])(?P<num>\d+\.\s+)?(?:"
    rf"(?P<worked>{_either(_WORKED)})(?:\s+(?P<wn>\d+))?|"
    rf"(?P<multi>{_either(_PRACTICE_MULTI)})(?:\s+(?P<mn>\d+))?|"
    rf"(?P<single>{_either(_PRACTICE_SINGLE)})\s+(?P<sn>\d+)|"
    rf"(?P<bare>{_either(_PRACTICE_SINGLE)})(?=\s*$|:|\s+{_DASH}\s)"
    r")(?![\w])"
)
#: A feedback key printed once for several tasks ("Practice 1: Windshield. Practice 2: ...").
_PRACTICE_KEY = re.compile(rf"{_either(_PRACTICE)}\s+(\d+):\s*([^.]+)\.")

#: Fields the learner may see: the instruction and the stimulus live in them.
_HEAD_LABELS = frozenset({"lead", "procedure", "stimulus", "instruction", "audio", "shown"})
#: Fields holding the recording's words: the worker's until the reveal moment.
_HIDDEN_LABELS = frozenset({"gate", "script"})
#: Fields that close the stimulus: nothing after them is shown before the attempt.
_AFTER_LABELS = frozenset(
    {
        "walk", "model", "why", "focus", "check", "review", "key", "guide", "feedback",
        "notes", "spares", "feedback_key", "aside", "reasons",
    }
)
#: Labels that open a task block as a task even when its heading is a worked example.
_TASK_LABELS = frozenset({"stimulus", "procedure", "instruction", "audio"})
#: Labels that only the tutor may read before the reveal: outside every task they would
#: be shown.
_PRIVATE_LABELS = frozenset({"gate", "script", "guide", "feedback_key"})
_KEY_LABELS = frozenset({"key", "guide", "feedback_key"})


def _label_pattern() -> tuple[re.Pattern[str], dict[str, str]]:
    """One pattern for every label of the vocabulary, and which field each group names.

    A recording cue is its phrase and a number ("Play Audio 2", "[Play Audio 3]"). A
    reveal gate is a few words, a dash and a gate phrase ("AI TUTOR ONLY — DO NOT DISPLAY
    THE TRANSCRIPT BEFORE THE AUDIO ENDS", "Tutor audio script — do not display before the
    attempt:"). A field phrase, with an optional number ("Steps 2–3") and parenthesis
    ("Key (5)", "TRANSCRIPT (heard once in the test)"), is a label when a colon, a spaced
    dash, a parenthesis or the end of its text follows it, or when it is written in
    capitals before ordinary text ("ON SCREEN Play Audio 1 Before...")."""
    groups: dict[str, str] = {}
    gates = list(LABELS["gates"])
    # A gate phrase inside a line starts with a capital or not ("— do not display").
    any_case = "(?:" + "|".join(
        f"[{g[0].lower()}{g[0].upper()}]{_phrase(g)[1:]}"
        for g in sorted(gates, key=len, reverse=True)
    ) + ")"
    number = r"(?:\s+\d+(?:\s*" + _DASH + r"\s*\d+)?)?"
    cue = _either(FIELDS["audio"])
    parts = [
        # A cue stands apart: in brackets, or ending its line ("Play audio 2. Then..." in
        # a procedure is prose).
        rf"\[(?P<audio>{cue})\s+(?P<audio_n>\d+)\]|(?P<cue>{cue})\s+(?P<cue_n>\d+)"
        r"(?=\s*$|\s*:|\s+[A-Z][a-z])",
        r"(?P<gate_upper>[A-Z]+(?:[ \t]+[A-Z]+){0,4}\s*" + _DASH + r"+\s*"
        rf"{_either(gates, upper=True)}(?P<gate_upper_moment>(?:[ \t]+[A-Z][A-Z'’]*)*))",
        # The moment runs to a colon, the end of the line, or the capital that starts the
        # text it holds ("...reveal only after each attempt Practice 1: Windshield").
        r"(?P<gate>[A-Z][A-Za-z]*(?:[ \t]+[A-Za-z]+){0,4}\s*" + _DASH + rf"+\s*{any_case}"
        r"(?P<gate_moment>[^:\n]{0,120}?)(?:\s*:|(?=\s*$)|(?=\s+[A-Z])))",
    ]
    entries = sorted(
        (
            (name, phrase)
            for name, phrases in FIELDS.items()
            if name != "audio"
            for phrase in phrases
        ),
        key=lambda entry: (-len(entry[1]), entry[1]),
    )
    for index, (name, phrase) in enumerate(entries):
        group = f"L{index}"
        # Only a one-word label is numbered ("Step 4", "Steps 2–3"): a number after a
        # longer one belongs to what follows ("Answer guide for the tutor 1: ...").
        single = len(phrase.split()) == 1
        counted = number if single else ""
        ends = (
            r"(?:\s*\((?P<" + group + r"p>[^()\n]{0,120})\)(?=\s*(?::|$)|\s+[A-Z])(?:\s*:)?"
            r"|\s*:|\s+" + _DASH + r"+(?=\s)"
            + (r"|(?<=\d)(?=\s+[A-Z])" if single else "")
            + ")"
        )
        groups[group] = name
        parts.append(rf"(?P<{group}>{_phrase(phrase)}{counted}{ends})")
        # A label alone, or ending its text after a sentence ("...the passage. Model
        # response"); never the last word of a title ("How Honeybees Share Directions").
        groups[f"{group}a"] = name
        parts.append(rf"(?P<{group}a>(?:^|(?<=[.!?] )){_phrase(phrase)}{counted}(?=\s*$))")
        groups[f"{group}u"] = name
        parts.append(
            rf"(?P<{group}u>{_phrase(phrase, upper=True)}{counted}(?=\s+(?![A-Z]{{2,}}\b)\S))"
        )
        if not single:
            # A heading line the page did not set apart, glued to the text before or under
            # it: "Prepare the reading The passage explains...", "...spelled word. Answer
            # guide for the tutor 1 (11 words): ...".
            groups[f"{group}s"] = name
            parts.append(
                rf"(?P<{group}s>(?:^|(?<=[.!?] )){_phrase(phrase)}(?=\s+[^\sa-z]))"
            )
            # Anywhere, when set in Title Case: "...essential drivers Why It Works The plan".
            groups[f"{group}t"] = name
            parts.append(rf"(?P<{group}t>{_phrase(phrase, title=True)}(?=\s+[A-Z]))")
    return re.compile(r"(?<![\w\[])(?:" + "|".join(parts) + ")"), groups


_LABEL, _LABEL_GROUPS = _label_pattern()
_KEY_WORDS = tuple(p.casefold() for p in FIELDS["key"])
#: Where a label may start: a bracket, or a capitalised word. Only a word that opens a
#: phrase of the vocabulary, or any word on a line that carries a gate phrase, is tried.
_CANDIDATE = re.compile(r"(?<![\w\[])(?:\[|[A-Z][A-Za-z'’-]*)")
_FIRST_WORDS = frozenset(
    phrase.split()[0].casefold() for phrases in FIELDS.values() for phrase in phrases
)
_GATE_WORDS = tuple(g.casefold() for g in LABELS["gates"])


@dataclass(frozen=True, slots=True)
class _Label:
    field: str
    start: int
    end: int
    opened_by: str
    moment: str = ""
    audio: int = 0


def _matches(text: str) -> Iterable[re.Match[str]]:
    """``_LABEL``'s matches, left to right and apart, tried only where a label may start
    (the full pattern at every position is too slow for a document's every paragraph)."""
    gated = any(gate in text.casefold() for gate in _GATE_WORDS)
    end = 0
    for word in _CANDIDATE.finditer(text):
        if word.start() < end:
            continue
        token = word.group(0)
        if token != "[" and not gated and token.casefold().strip("'’-") not in _FIRST_WORDS:
            continue
        match = _LABEL.match(text, word.start())
        if match is not None and match.end() > match.start():
            end = match.end()
            yield match


def _labels(text: str) -> list[_Label]:
    found = []
    for match in _matches(text):
        opened_by = match.group(0)
        if match.group("audio") is not None or match.group("cue") is not None:
            found.append(
                _Label("audio", match.start(), match.end(), opened_by,
                       audio=int(match.group("audio_n") or match.group("cue_n")))
            )
            continue
        gate = match.group("gate_upper") or match.group("gate")
        if gate is not None:
            moment = match.group("gate_upper_moment") or match.group("gate_moment") or ""
            # A gate over a key ("Tutor feedback key — reveal only after each attempt")
            # holds the key; any other gate holds what the recording says.
            words = f" {' '.join(re.findall(r'[a-z]+', gate.casefold()))} "
            holds_key = any(f" {w} " in words for w in _KEY_WORDS)
            found.append(
                _Label("feedback_key" if holds_key else "gate", match.start(), match.end(),
                       opened_by, moment=moment.strip())
            )
            continue
        name = next(g for g, v in match.groupdict().items() if v is not None and g in _LABEL_GROUPS)
        paren = match.groupdict().get(f"{name}p") or ""
        found.append(
            _Label(_LABEL_GROUPS[name], match.start(), match.end(), opened_by, moment=paren)
        )
    return found


def _label_at_start(text: str) -> _Label | None:
    found = _labels(text)
    return found[0] if found and found[0].start == 0 else None


_HEADING_FOLLOWED = frozenset({"stimulus", "procedure", "instruction", "audio"})


#: Where the reasons per gap or per option start, after a key or a transcript.
_REASONS_START = re.compile(r"^\(1\)\s|^[A-F]\s+[A-Z]")

#: Where an exam instruction starts, in the catalogue's wordings.
_OPENER = re.compile(
    r"(?:(?<=^)|(?<=[.!?:]\s)|(?<=\]\s))(?:You will hear\b|You will have\b|Look at the (?:graph|"
    r"image|text|picture)\b|Listen to and read\b|Listen to the recording\b|Listen once\b|"
    r"Read the (?:text|passage)\b|In the text below some words are missing|"
    r"Below is a text with blanks|The text boxes in the left panel|Prepare for \d+ seconds)"
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'“])")
_IMPERATIVE = re.compile(
    r"^(?:Look|Read|Listen|Type|Click|Select|Drag|Restore|Write|Please|Prepare|Give|Allow|"
    r"Then|Describe|Repeat|Summari[sz]e|Choose|Answer|Use|Apply|Ask|Show|Play|Present|Now|"
    r"Let|Correct|Share|Tell|Once|Treat)\b"
)
_ADDRESSED = re.compile(
    r"\b(?:you|your|the student|the learner|response|responses|answer|words?|seconds?|"
    r"minutes?|timings?|microphone|beep|enough)\b",
    re.IGNORECASE,
)
#: A glued stimulus is long; the tail of an instruction is not.
_GLUED_STIMULUS_WORDS = int(EXTRACT["gluedStimulusWords"])
#: A further paragraph joins a label-less instruction only while it is short.
_INSTRUCTION_PIECE_WORDS = int(EXTRACT["instructionPieceWords"])
_ENUMERATED = re.compile(r"^\(?\d{1,2}[.)]\s")
#: An option lettered with its own mark ("A. Pause...", "(B) Begin..."): never instruction.
_LETTERED = re.compile(r"^\(?[A-F][.)]\s")
_OPTION = re.compile(r"(?:(?<=^)|(?<=\s))([A-F])[.)]?(?=\s+\S)")
_GAP = re.compile(r"\((\d+)\)\s*_{3,}")
_OPTION_ROW = re.compile(r"^\((\d+)\)\s+(?!_)(.+)$")
_WORD = re.compile(r"^[A-Za-z][A-Za-z'-]*$")
_LETTERS_KEY = re.compile(r"\b([A-F](?:,\s*[A-F])*(?:\s*(?:and|&)\s*[A-F])?)\b")
_TICK_KEY = re.compile(r"(?:Tick|Select)\s+([A-F](?:,\s*[A-F])*(?:\s*and\s*[A-F])?)\.")
_ANSWER_LETTER = re.compile(r"(?:Answer|Key):\s*([A-F])\b(?:\s*\(([^)]*)\))?")
_ORDER_KEY = re.compile(r"\b((?:[A-F]\s+){3,5}[A-F])\b")
_ORDER_IN_PROSE = re.compile(r"\b((?:[A-F]\s+){3,5}[A-F])\.")
_GAP_KEY = re.compile(r"\((\d+)\)\s*([A-Za-z][A-Za-z'-]*)")
_SAID_PAIR = re.compile(r"([A-Za-z'-]+)\s*\(said:\s*([A-Za-z'-]+)\)")
_NUMBERED_KEY = re.compile(r"(?:(?<=^)|(?<=\s))(\d{1,2})(?: \((?:sample|\d+ words)\))?:\s")
_SPARE = re.compile(r"([a-z'-]+)(?:\s*\([^)]*\))?(?:,|\.|$)")
_SCORE = re.compile(r"Score: [^.]+\.")
_NEGATIVE_MARKING = re.compile(r"[^.]*\+1[^.]*\.")
_ONE_SENTENCE = re.compile(r"\busing one sentence\b|\bone sentence summary\b", re.IGNORECASE)
_WORD_RANGE = re.compile(r"(\d+)\s*" + _DASH + r"\s*(\d+) words")
_PUNCT = re.compile(r"[^\w'-]")
#: List marks written inside a line ("one • two • three").
_INLINE_MARKS = re.compile(r"\s*[•◦▪·]\s*")
_NUMBER_WORDS = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve".split()
    )
} | {"fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "sixty": 60, "ninety": 90}
_NUM = r"(\d+|[a-z]+(?: or [a-z]+)?)"
_PREPARE = (
    # "In 25 seconds, please speak", "In 40 seconds, you must read": the wait before the
    # response is the preparation.
    re.compile(r"\bIn (\d+) seconds, (?:please|you must|you will)\b", re.IGNORECASE),
    re.compile(r"\b(\d+) seconds to (?:think|prepare|plan|study|decide|organise)"),
    re.compile(r"\bPrepare for (\d+) seconds"),
)
_RESPOND = (
    re.compile(r"\b(\d+) seconds to (?:give|answer|read|speak|respond|reconstruct)"),
    re.compile(r"\b(?:allowing|up to) (\d+) seconds (?:for|to)"),
    re.compile(r"\bwithin about (\d+) seconds"),
)
_RESPOND_MINUTES = re.compile(r"\b(\d+) minutes? to give your response")
_TOTAL = (
    re.compile(r"\b(\d+) minutes to finish"),
    re.compile(r"\b(\d+) minutes to plan, write"),
    re.compile(r"\bin about " + _NUM + r" minutes"),
    re.compile(r"\bwithin about " + _NUM + r" minutes"),
    re.compile(r"\baround " + _NUM + r" minutes to complete"),
    re.compile(r"\b" + _NUM + r" minutes to (?:plan|go through)\b"),
)
_MINUTE_PARTS = re.compile(r"\b(\d+) minutes? to (?:plan|write|review)\b")
_PREVIEW = (
    re.compile(r"\b(\d+)" + _DASH + r"second skim"),
    re.compile(r"(?<!Prepare )\bfor (\d+) seconds(?! to)"),
    re.compile(r"\b(\d+) seconds with the options"),
    re.compile(r"\b(\d+) seconds to go through"),
)

_KIND_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("reorder", re.compile(r"random order|Restore the original order|text boxes", re.I)),
    ("reproduce", re.compile(r"\brepeat\b(?! after)|Type the sentence", re.I)),
    (
        "fill_blanks",
        re.compile(r"missing words|words are missing|text with blanks|Drag words", re.I),
    ),
    ("select_many", re.compile(r"all the correct responses|more than one response", re.I)),
    (
        "select_one",
        re.compile(
            r"selecting the correct response|Only one response is correct|"
            r"paragraph that best|Select the correct option",
            re.I,
        ),
    ),
    (
        "find_in_text",
        re.compile(
            r"words that are different|differ from what the speaker|contains \w+ errors", re.I
        ),
    ),
    ("short_answer", re.compile(r"short answer|one line per prompt", re.I)),
    ("read_aloud", re.compile(r"read (?:the passage|this text|it) aloud|read aloud", re.I)),
    (
        "write_text",
        re.compile(r"\b(?:write|type|typed|rephrase|rephrases|rewrite|improved version)\b", re.I),
    ),
    (
        "speak_about",
        re.compile(
            r"describe in detail|re-?tell\b|summari[sz]e the whole discussion|What would you say|"
            r"speak into the microphone|ask the student to speak|description of a situation",
            re.I,
        ),
    ),
)
_TYPED = re.compile(r"\b(?:type|types|typed|write|writes|typing)\b", re.I)
_IMAGE_WORDS = re.compile(r"\b(?:image|graph|chart|picture|map|diagram)\b", re.I)
_RECORDING_WORDS = re.compile(r"\bYou will hear\b|\brecording\b|\baudio\b", re.I)
_AFTER_EACH = re.compile(r"after each (?:audio|sentence|item)", re.I)

#: Kinds graded against a printed key; the others are graded on content and length.
NEEDS_KEY = frozenset(
    {
        "reproduce", "short_answer", "select_one", "select_many", "reorder", "fill_blanks",
        "find_in_text",
    }
)
#: A task opened inside a paragraph ranks under every heading.
_INLINE = SHAPE_HEADING_LEVEL + 1


@dataclass(frozen=True, slots=True)
class TaskProblem:
    """What the reader could not do with a block. ``blocking`` stops the lesson (the plan
    would show an answer); a ``warning`` leaves the task out and is reported."""

    problem: str
    severity: str = WARNING
    paragraph_id: str = ""

    @property
    def blocking(self) -> bool:
        return self.severity == BLOCKING

    def __str__(self) -> str:
        return self.problem


@dataclass(frozen=True, slots=True)
class ExtractedTask:
    """One task block of the document. ``task`` is None when the block is a task by its
    shape but cannot be prepared; ``problems`` says why."""

    heading: str
    paragraph_ids: tuple[str, ...]
    task: Task | None
    problems: tuple[TaskProblem, ...] = ()


@dataclass(frozen=True, slots=True)
class CheckingQuestion:
    """A "Checking Questions" line: the document's own question, with the answer that
    sits after the dash on the same line masked into the key."""

    paragraph_id: str
    question: str
    answer: str


@dataclass(eq=False)
class _Field:
    label: str
    opened_by: str = ""
    moment: str = ""
    audio: int = 0
    #: Opened by the paragraph's role, not by a label: a change of role closes it.
    implicit: bool = False
    pieces: list[tuple[str, str]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(text for _pid, text in self.pieces).strip()

    @property
    def paragraph_texts(self) -> list[str]:
        return [text for _pid, text in self.pieces]

    def add(self, pid: str, text: str) -> None:
        if text.strip():
            self.pieces.append((pid, text.strip()))


@dataclass(eq=False)
class _Block:
    heading: str
    worked: bool
    number: int
    #: The level of the heading that opened the block (``_INLINE`` inside a paragraph).
    rank: int
    #: The instruction the block's section sets for every item in it.
    section: str = ""
    pids: list[str] = field(default_factory=list)
    fields: list[_Field] = field(default_factory=list)
    labelled: bool = False

    def texts(self, *labels: str) -> list[str]:
        return [f.text for f in self.fields if f.label in labels and f.text]

    def text(self, *labels: str) -> str:
        return " ".join(self.texts(*labels))

    def first(self, label: str) -> _Field | None:
        return next((f for f in self.fields if f.label == label and f.text), None)

    def closed(self) -> bool:
        """Something after the stimulus has opened: a key, a model, a focus."""
        return any(f.label in _AFTER_LABELS for f in self.fields)

    def answered(self) -> bool:
        """The block has printed its answer: a key or an answer guide with its text."""
        return any(f.label in _KEY_LABELS and f.text for f in self.fields)

    def head_fields(self) -> int:
        """How many leading fields are the head: everything before the first field
        that closes the stimulus."""
        for index, item in enumerate(self.fields):
            if item.label in _AFTER_LABELS:
                return index
        return len(self.fields)

    def shape(self) -> tuple[str, ...]:
        """The labels the head is framed with, in order: two tasks framed alike are the
        same kind of item."""
        return tuple(
            f.label for f in self.fields[: self.head_fields()] if f.label not in ("lead",)
        )

    def leads_after_hidden(self) -> set[int]:
        """The unlabelled fields that follow the recording's words: the walkthrough that
        a worked example prints after its transcript, never part of the stimulus."""
        hidden_at = next(
            (i for i, f in enumerate(self.fields) if f.label in _HIDDEN_LABELS and f.text), None
        )
        if hidden_at is None:
            return set()
        return {i for i, f in enumerate(self.fields) if i > hidden_at and f.label == "lead"}

    def head_paragraphs(self) -> list[str]:
        """The paragraphs of the head and of the recording's words: the media on them
        belong to the stimulus."""
        stop = self.head_fields()
        pids: list[str] = []
        for index, item in enumerate(self.fields):
            if index < stop or item.label in _HIDDEN_LABELS:
                pids += [pid for pid, _text in item.pieces]
        last = max((self.pids.index(p) for p in pids if p in self.pids), default=-1)
        return self.pids[: last + 1]


def reading_text(paragraph: Paragraph) -> str:
    """A paragraph's words as the reader reads them: a table row's cells one after
    another, without the separators or the marks drawn before an option."""
    if paragraph.cells:
        return " ".join(cell for cell in paragraph.cells if cell)
    return paragraph.text.strip()


def _words(text: str) -> int:
    return len(text.split())


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text.strip()) if s.strip()]


def _number(token: str) -> int:
    parts = token.casefold().split(" or ")
    values = [int(p) if p.isdigit() else _NUMBER_WORDS.get(p, 0) for p in parts]
    return max(values) if values else 0


def _title_run(text: str) -> str:
    """A Title Case subtitle after the heading's colon: it ends before the first
    capitalised word whose run to the next capital holds a plain lowercase word
    ("Identify the Essay Type | The student reads...")."""
    tokens = text.split()
    small = {"a", "an", "the", "of", "to", "and", "or", "for", "in", "on", "at", "from"}
    end = len(tokens)
    for index, token in enumerate(tokens):
        if not token[:1].isupper():
            continue
        run = []
        for later in tokens[index + 1 :]:
            if later[:1].isupper():
                break
            run.append(later)
        if any(word.casefold() not in small for word in run):
            end = index
            break
    return " ".join(tokens[:end]).rstrip(".:")


# -- blocks ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Opener:
    start: int
    end: int
    heading: str
    worked: bool
    number: int


def _headings_in(paragraph: Paragraph, text: str, last_practice: int) -> list[_Opener]:
    """Every task heading in a paragraph: at its start, or glued mid-paragraph when a
    task label follows it. A later mention of an earlier task ("prompt 1 from Practice
    Task 1") is prose, and so is a key line ("Practice 1: ..."). The heading is kept as
    the document writes it: its number ("Worked Example 1") and a Title Case subtitle
    after a colon or a spaced dash ("Worked Example 2 - Process Diagram")."""
    found = []
    for match in _HEADING.finditer(text):
        worked = match.group("worked") is not None
        written = match.group("wn") or match.group("mn") or match.group("sn")
        number = int(written or 0)
        at_start = match.start() == 0
        if match.group("bare") is not None and not (at_start and paragraph.kind == "heading"):
            continue  # a lone common word is a task only as a heading of its own
        if not at_start:
            if paragraph.kind == "heading":
                continue
            following = _label_at_start(text[match.end() :].lstrip())
            if following is None or following.field not in _HEADING_FOLLOWED:
                continue
            before = text[: match.start()].rstrip()
            if before and before[-1] not in ".?!'\"’" and not before[-1].islower():
                continue
        end = match.end()
        opener = _SUBTITLE.match(text, end)
        if opener is not None:
            after = text[opener.end() :]
            subtitle = _title_run(after) if after[:1].isupper() else ""
            if subtitle:
                words = list(re.finditer(r"\S+", after))[: len(subtitle.split())]
                end = opener.end() + len(after[: words[-1].end()].rstrip(".:"))
        if not worked and not written and paragraph.kind != "heading":
            # A task phrase with no number opens a task inside text only when a task's
            # label follows it ("Quick check: is every..." is prose).
            rest = _label_at_start(text[end:].lstrip(" :"))
            if text[end:].strip(" :") and (rest is None or rest.field not in _HEADING_FOLLOWED):
                continue
        if not worked and written:
            if number <= last_practice:
                continue
            last_practice = number
        heading = " ".join(text[match.start() : end].split())
        found.append(_Opener(match.start(), end, heading, worked, number))
    return found


def _ends(block: _Block, paragraph: Paragraph, text: str) -> bool:
    """A heading that is none of the task's labels ends the block when it ranks with the
    block's own heading or above it: a new section of the document, never a sub-heading
    of the task ("The five swaps" under a worked example). A heading guessed from the
    text's shape at the block's own rank ends it only once the stimulus is closed: before
    that it is the stimulus's own title."""
    if paragraph.kind != "heading" or paragraph.block_type == "label":
        return False
    level = paragraph.level or SHAPE_HEADING_LEVEL
    if _label_at_start(text) is not None:
        # A label is the task's own part, unless the page sets it above the task's own
        # heading ("## Final self-check" after a "Quick Check" set in smaller type), or
        # sets it as a section of the task's rank once the task has printed its answer.
        return level < block.rank or (
            level == block.rank and paragraph.document_heading and block.answered()
        )
    if level < block.rank:
        return True
    return level == block.rank and (paragraph.document_heading or block.closed())


def _instruction_like(sentence: str) -> bool:
    return _IMPERATIVE.match(sentence) is not None or _ADDRESSED.search(sentence) is not None


def _has_instruction(text: str) -> bool:
    return any(_instruction_like(s) for s in _sentences(text))


def _split_blocks(source: LessonSource) -> list[_Block]:
    blocks: list[_Block] = []
    current: _Block | None = None
    last_practice = 0
    # The section a block sits in and the instruction it sets for its items, read from
    # what stands under the section's heading before its first task.
    section_practice = False
    section_instruction = ""
    section_open = True
    for paragraph in source.paragraphs:
        text = reading_text(paragraph)
        if paragraph.has_role("furniture") and _label_at_start(text) is None:
            continue  # page decoration; a play button the reader set apart is the task's cue
        if not text:
            if current is not None:
                current.pids.append(paragraph.id)
            continue
        openers = _headings_in(paragraph, text, last_practice)
        if not openers:
            if current is not None and _ends(current, paragraph, text):
                current = None
            if current is None:
                if paragraph.kind == "heading" and _label_at_start(text) is None:
                    section_practice = is_practice_heading(text)
                    section_instruction, section_open = "", True
                elif section_open and not section_instruction and (
                    paragraph.has_role("instruction")
                    or (section_practice and paragraph.kind != "heading" and _has_instruction(text))
                ):
                    section_instruction = text
                continue
            _feed(current, paragraph, text)
            continue
        position = 0
        for opener in openers:
            if current is not None and opener.start > position:
                _feed(current, paragraph, text[position : opener.start])
            # A task under a heading of its own is a section of its own; an item opened
            # inside the section's text ("Practice 1 A lot of students...") is asked with
            # the section's instruction when it prints none.
            rank = (paragraph.level or SHAPE_HEADING_LEVEL) if (
                paragraph.kind == "heading"
                and paragraph.block_type != "label"
                and opener.start == 0
            ) else _INLINE
            current = _Block(
                heading=opener.heading, worked=opener.worked, number=opener.number, rank=rank,
                section=section_instruction if rank == _INLINE else "",
            )
            section_open = False
            blocks.append(current)
            if not opener.worked and opener.number:
                last_practice = max(last_practice, opener.number)
            position = opener.end
        _feed(current, paragraph, text[position:], opening=True)
    return blocks


def _feed(block: _Block, paragraph: Paragraph, text: str, *, opening: bool = False) -> None:
    """Cut a paragraph's text at its labels and append each piece to the field it belongs
    to; a label opens a new field that runs until the next one, a heading or a table."""
    if paragraph.id not in block.pids:
        block.pids.append(paragraph.id)
    text = text.strip()
    if opening or not block.fields:
        block.fields.append(_Field("lead"))
    current = block.fields[-1]
    labels = _labels(text)
    starts_labelled = bool(labels) and labels[0].start == 0
    if not opening and current.text and not starts_labelled:
        role_closes = current.implicit and not paragraph.has_role(
            "script" if current.label in _HIDDEN_LABELS else "answer"
        )
        if paragraph.kind == "heading" and current.label not in _HEAD_LABELS:
            # A heading closes a transcript, a model or a key that already has its text.
            current = _Field("lead")
            block.fields.append(current)
        elif current.label in _HIDDEN_LABELS and (paragraph.cells or role_closes):
            # A table or a block the reader read as something else is never the
            # recording's words.
            current = _Field("lead")
            block.fields.append(current)
        elif current.implicit and role_closes:
            current = _Field("lead")
            block.fields.append(current)
        elif (
            current.label in _HIDDEN_LABELS | {"key", "model", "guide"}
            and _REASONS_START.match(text) is not None
        ):
            # The reasons per gap or per option follow a key or a transcript as a list.
            current = _Field("reasons")
            block.fields.append(current)
    if not starts_labelled and current.label in _HEAD_LABELS:
        # What the reader knows the block to be, where the document prints no label: the
        # recording's words, or the answer.
        if paragraph.has_role("script"):
            current = _Field("script", implicit=True)
            block.fields.append(current)
        elif paragraph.has_role("answer"):
            current = _Field("key", implicit=True)
            block.fields.append(current)
    position = 0
    for label in labels:
        current.add(paragraph.id, text[position : label.start])
        if label.field in _TASK_LABELS:
            block.labelled = True
        current = _Field(label.field, opened_by=label.opened_by, moment=label.moment,
                         audio=label.audio)
        block.fields.append(current)
        position = label.end
    current.add(paragraph.id, text[position:])


# -- instruction and procedure -----------------------------------------------------------


def _instruction_run(text: str) -> tuple[str, str]:
    """The instruction sentences from the start of ``text`` and the stimulus glued after
    them: the run stops at the first sentence not addressed to the learner when what
    follows is long enough to be a passage. A sentence that sets the task up before the
    first addressed one ("This paragraph comes from a timed essay...") belongs to it."""
    sentences = _sentences(text)
    seen = False
    for index, sentence in enumerate(sentences):
        if _instruction_like(sentence) or (index == 0 and _OPENER.match(sentence) is not None):
            seen = True
            continue
        if not seen:
            continue
        # One plain sentence inside the instruction ("Below is a transcription of the
        # recording.") is still the instruction when the next one addresses the learner.
        if any(_instruction_like(s) for s in sentences[index + 1 : index + 2]):
            continue
        rest = " ".join(sentences[index:])
        if _words(rest) >= _GLUED_STIMULUS_WORDS:
            return " ".join(sentences[:index]), rest
    # Options lettered after the question ("...which response is more useful? A. Pause...
    # B. Begin...") are what the learner chooses from, never the instruction.
    asked, options = _options(text)
    if options and "?" in asked:
        return asked, "\n".join(options)
    return text, ""


@dataclass
class _Head:
    procedure: list[str] = field(default_factory=list)
    instruction: str = ""
    leading: list[str] = field(default_factory=list)
    stimulus: list[tuple[str, str]] = field(default_factory=list)
    audio: list[int] = field(default_factory=list)


def _read_head(block: _Block, by_id: Mapping[str, Paragraph]) -> _Head:
    """The procedure, the instruction, the stimulus pieces and the recording cues from
    the block's head: the fields before anything that closes the stimulus. A block the
    reader marked as the instruction is the instruction; else the exam's own words are
    found by their opener; without one, the first text under the heading that addresses
    the learner is the instruction, and it takes the short addressed paragraphs after it.
    A staging paragraph before the exam's words joins the procedure, whether or not it
    carries its "Tutor:" label."""
    head = _Head()
    walkthrough = block.leads_after_hidden()
    for index, item in enumerate(block.fields[: block.head_fields()]):
        if item.label in _HIDDEN_LABELS or index in walkthrough:
            continue
        if item.label == "audio" and item.audio:
            head.audio.append(item.audio)
        for number, (pid, text) in enumerate(item.pieces):
            paragraph = by_id.get(pid)
            opener = _OPENER.search(text)
            if item.label == "procedure" and opener is None and (
                number == 0 or _has_instruction(text)
            ):
                head.procedure.append(text)
                continue
            if head.instruction:
                head.stimulus.append((pid, text))
                continue
            if paragraph is not None and paragraph.has_role("instruction"):
                head.instruction = text
                continue
            if opener is not None:
                before = text[: opener.start()].strip()
                if before:
                    (head.procedure if item.label == "procedure" else head.leading).append(before)
                head.instruction, rest = _instruction_run(text[opener.start() :])
                if rest:
                    head.stimulus.append((pid, rest))
                continue
            option = _LETTERED.match(text) is not None or (
                paragraph is not None and bool(paragraph.cells)
            )
            if not option and (
                item.label in ("stimulus", "instruction")
                or (item.label == "lead" and not head.leading)
            ):
                # Under an instruction label or first under the heading, the words that
                # address the learner; a passage set there is the stimulus.
                run, rest = _instruction_run(text)
                if _has_instruction(run):
                    head.leading.append(run)
                    if rest:
                        head.stimulus.append((pid, rest))
                    continue
            if (
                item.label == "lead"
                and head.leading
                and _ENUMERATED.match(text) is None
                and _LETTERED.match(text) is None
                and not (paragraph is not None and paragraph.cells)
                and _words(text) < _INSTRUCTION_PIECE_WORDS
                and _has_instruction(text)
            ):
                head.leading.append(text)
                continue
            head.stimulus.append((pid, text))
    if not head.instruction and head.leading:
        head.instruction = " ".join(head.leading)
    elif head.instruction and head.leading:
        head.procedure = head.leading + head.procedure
    return head


# -- stimulus ----------------------------------------------------------------------------


def _options(text: str) -> tuple[str, list[str]]:
    """``(text before the options, options A..)`` from a shown text: the options follow
    the last question sentence when there is one, else they open the text. The letters
    are taken in sequence, so an article "A" inside an option is never a label."""
    region_start = max((m.end() for m in re.finditer(r"\?", text)), default=0)
    if _OPTION.search(text, region_start) is None:
        return text.strip(), []
    letters = "ABCDEF"
    wanted = 0
    positions: list[tuple[int, int, str]] = []
    for match in _OPTION.finditer(text, region_start):
        if wanted < len(letters) and match.group(1) == letters[wanted]:
            positions.append((match.start(), match.end(), match.group(1)))
            wanted += 1
    if len(positions) < 2:
        return text.strip(), []
    options = []
    for index, (_start, end, letter) in enumerate(positions):
        stop = positions[index + 1][0] if index + 1 < len(positions) else len(text)
        options.append(f"{letter} {' '.join(text[end:stop].split())}".strip())
    return text[: positions[0][0]].strip(), options


def _word_box(text: str) -> tuple[str, list[str]]:
    """A drag-and-drop word box printed after the gapped text: the trailing run of
    single words after the last sentence end."""
    last_end = max((m.end() for m in re.finditer(r"[.!?]", text)), default=0)
    head, tail = text[:last_end], text[last_end:]
    words = tail.split()
    if len(words) >= 3 and all(_WORD.match(w) and w.islower() for w in words):
        return head.strip(), words
    return text.strip(), []


def _gap_sentences(text: str) -> dict[int, str]:
    found: dict[int, str] = {}
    for sentence in _sentences(text):
        for match in _GAP.finditer(sentence):
            found.setdefault(int(match.group(1)), sentence)
    return found


def _dropdown_options(rows: list[str], gaps: int, keys: dict[int, str]) -> dict[int, list[str]]:
    """Dropdown options grouped per gap. A row of the page is ``(n) w w w w`` when the
    extraction kept rows whole; when it interleaved the grid, the pool is dealt out in
    equal shares in its order and each gap's key word is moved into its own share."""
    parsed: dict[int, list[str]] = {}
    pool: list[str] = []
    for row in rows:
        match = _OPTION_ROW.match(row)
        if match is None:
            continue
        words = [w for w in match.group(2).split() if _WORD.match(w)]
        parsed[int(match.group(1))] = words
        pool.extend(words)
    sizes = {len(parsed.get(n, [])) for n in range(1, gaps + 1)}
    if gaps and len(parsed) == gaps and len(sizes) == 1 and sizes != {0}:
        return parsed
    if not pool or not gaps or len(pool) % gaps:
        return parsed
    share = len(pool) // gaps
    groups = {n + 1: pool[n * share : (n + 1) * share] for n in range(gaps)}
    for number, key in keys.items():
        if number not in groups or key in groups[number]:
            continue
        holder = next((n for n, words in groups.items() if key in words), None)
        if holder is None:
            groups[number][-1] = key
            continue
        swap = next((w for w in groups[number] if w != keys.get(number)), groups[number][-1])
        groups[holder][groups[holder].index(key)] = swap
        groups[number][groups[number].index(swap)] = key
    return groups


def _gap_keys(gapped: str, filled: str, gaps: int, *, marked: bool) -> dict[int, str]:
    """Each gap's word read off a filled text: a transcript that keeps the gap numbers
    beside the words (``marked``), or a text where the word stands between the gap's
    neighbours."""
    keys: dict[int, str] = {}
    if not gapped or not filled or not gaps:
        return keys
    if marked:
        numbered = {int(n): w for n, w in _GAP_KEY.findall(filled)}
        if len(numbered) >= gaps:
            return {n: numbered[n] for n in sorted(numbered) if n <= gaps}
    gapped_tokens = _GAP.sub(r" GAP\1 ", gapped).split()
    clean = [_PUNCT.sub("", t) for t in re.sub(r"\(\d+\)\s*", "", filled).split()]
    for number in range(1, gaps + 1):
        at = next((i for i, t in enumerate(gapped_tokens) if t == f"GAP{number}"), None)
        if at is None:
            continue
        before = [_PUNCT.sub("", t) for t in gapped_tokens[max(0, at - 2) : at]]
        after = [_PUNCT.sub("", t) for t in gapped_tokens[at + 1 : at + 3]]
        for nb, na in ((2, 2), (1, 2), (2, 1), (1, 1)):
            b, a = before[len(before) - nb :], after[:na]
            if not b:
                continue
            for i, token in enumerate(clean):
                if clean[max(0, i - len(b)) : i] == b and clean[i + 1 : i + 1 + len(a)] == a:
                    keys[number] = token
                    break
            if number in keys:
                break
    return keys


def _diff_pairs(shown: str, said: str) -> list[tuple[str, str]]:
    """``(as shown, as said)`` for every run of words that differs between two texts; a
    word that changed only its capital counts too (``london`` for ``London``)."""
    left = [_PUNCT.sub("", t) for t in shown.split()]
    right = [_PUNCT.sub("", t) for t in said.split()]
    pairs: list[tuple[str, str]] = []
    matcher = difflib.SequenceMatcher(
        None, [t.casefold() for t in left], [t.casefold() for t in right], autojunk=False
    )
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op != "equal":
            pairs.append((" ".join(left[i1:i2]), " ".join(right[j1:j2])))
            continue
        pairs += [
            (a, b) for a, b in zip(left[i1:i2], right[j1:j2], strict=True) if a != b
        ]
    return pairs


def _table_rows(
    pieces: list[tuple[str, str]], by_id: Mapping[str, Paragraph]
) -> list[tuple[str, tuple[str, ...]]]:
    """The table rows among a field's pieces, each with its cells, in order."""
    rows = []
    for pid, text in pieces:
        paragraph = by_id.get(pid)
        if paragraph is not None and paragraph.cells and not paragraph.header:
            rows.append((text, paragraph.cells))
    return rows


# -- timing, kind, mode ------------------------------------------------------------------


def _first(patterns: tuple[re.Pattern[str], ...], text: str) -> int:
    for pattern in patterns:
        match = pattern.search(text)
        if match is not None:
            return _number(match.group(1))
    return 0


def _timing(instruction: str, procedure: str) -> TaskTiming:
    """The clock as the instruction states it, then as the procedure restates it: the
    procedure's figures replace the exam's where it gives them."""
    timing: dict[str, int] = {}
    for text in (instruction, procedure):
        if not text:
            continue
        found = {
            "prepareSeconds": _first(_PREPARE, text),
            "respondSeconds": _first(_RESPOND, text),
            "previewSeconds": _first(_PREVIEW, text),
        }
        minutes = _RESPOND_MINUTES.search(text)
        if minutes is not None:
            found["respondSeconds"] = int(minutes.group(1)) * 60
        parts = [int(n) for n in _MINUTE_PARTS.findall(text)]
        found["totalMinutes"] = sum(parts) if len(parts) > 1 else _first(_TOTAL, text)
        words = _WORD_RANGE.search(text)
        if words is not None:
            found["minWords"], found["maxWords"] = int(words.group(1)), int(words.group(2))
        if _ONE_SENTENCE.search(text) is not None:
            found["sentenceLimit"] = 1
        timing.update({k: v for k, v in found.items() if v})
    return TaskTiming.model_validate(timing)


def _kind(instruction: str, procedure: str) -> str:
    """The kind the instruction names, then the instruction with the procedure; "" when
    neither names one."""
    for text in (instruction, f"{instruction} {procedure}"):
        for kind, pattern in _KIND_RULES:
            if pattern.search(text) is not None:
                return kind
    return ""


def _kind_by_shape(shown: str, key: str) -> str:
    """The kind the stimulus itself shows when no words name one: lettered options to
    choose from, numbered gaps to fill, else something to speak about."""
    _pre, options = _options(shown)
    if len(options) >= 2:
        many = _LETTERS_KEY.search(key)
        return "select_many" if many and len(re.findall(r"[A-F]", many.group(1))) > 1 else (
            "select_one"
        )
    if _GAP.search(shown) is not None:
        return "fill_blanks"
    return "speak_about"


def _response_mode(kind: str, instruction: str, items: int) -> str:
    typed = _TYPED.search(instruction) is not None
    if kind in ("read_aloud", "speak_about"):
        return "spoken_monologue"
    if kind in ("select_one", "select_many"):
        return "selection"
    if kind == "reorder":
        return "ordering"
    if kind == "fill_blanks":
        return "blanks"
    if kind == "write_text" or typed:
        return "typed_text"
    return "spoken_items" if items > 1 else "spoken_short"


def _reveal(block: _Block, kind: str, procedure: str, items: int) -> str:
    moments = " ".join(f.moment for f in block.fields if f.moment).casefold()
    if "answers are provided" in moments:
        return "after_answers"
    if items > 1 and _AFTER_EACH.search(procedure) is not None:
        return "after_each_item"
    if moments or block.texts("feedback_key") or re.search(r"after the response", procedure):
        return "after_attempt"
    if kind in ("fill_blanks", "select_one", "select_many", "reorder"):
        return "after_answers"
    return "after_attempt"


def _lines(text: str, paragraphs: list[str]) -> list[str]:
    """Rubric lines from a focus or a check field: its list marks, its semicolon parts,
    its questions, else its paragraphs."""
    if _INLINE_MARKS.search(text) and len(_INLINE_MARKS.split(text)) > 1:
        parts = [p.strip(" .") for p in _INLINE_MARKS.split(text)]
    elif ";" in text and "?" not in text:
        parts = [p.strip(" ;.") for p in text.split(";")]
    elif text.count("?") >= 2:
        parts = [p.strip() + "?" for p in text.split("?") if p.strip()]
    else:
        parts = [unmarked(p).strip(" .") for p in paragraphs]
    return [p for p in parts if p]


# -- the task ----------------------------------------------------------------------------


def _numbered_keys(text: str) -> dict[int, str]:
    """``{n: text}`` from an answer guide that keys its items ``1: ...``,
    ``1 (sample): ...`` or ``1 (11 words): ...``."""
    found: dict[int, str] = {}
    matches = list(_NUMBERED_KEY.finditer(text))
    for index, match in enumerate(matches):
        stop = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = text[match.end() : stop].strip()
        number = int(match.group(1))
        if number not in found and value:
            found[number] = value
    return found


def _numbered_rows(rows: list[tuple[str, tuple[str, ...]]]) -> dict[int, str]:
    """The rows of a table numbered in its first column ("1 | th lib wl b clsd ..."),
    by number: the rest of the row's words."""
    found: dict[int, str] = {}
    for _text, cells in rows:
        if cells and cells[0].strip().isdigit():
            found.setdefault(int(cells[0]), " ".join(c for c in cells[1:] if c))
    return found


def _stimulus_kind(
    kind: str, instruction: str, shown: str, options: list[str], word_box: list[str],
    images: list[str], audios: list[str], cues: list[int], hidden: str,
) -> str:
    heard = bool(audios or cues or _RECORDING_WORDS.search(instruction))
    if images and (_IMAGE_WORDS.search(instruction) is not None or not heard):
        return "image"
    if not images and kind == "speak_about" and _IMAGE_WORDS.search(instruction) is not None:
        return "image"
    if kind == "speak_about" and shown and "situation" in instruction.casefold():
        return "situation"  # "Listen to and read": the tutor voices it; no recording
    if heard and kind != "read_aloud":
        return "recording"
    if word_box:
        return "word_box"
    if kind == "reorder" or (options and not shown):
        return "options"
    if shown:
        return "sentence" if kind == "write_text" and len(_sentences(shown)) == 1 else "passage"
    if hidden:
        return "recording"
    return "none"


@dataclass
class _Read:
    """What a kind-specific reader settles for the task."""

    shown: str
    hidden: str
    key: str = ""
    items: list[TaskItem] = field(default_factory=list)
    options: list[str] = field(default_factory=list)
    word_box: list[str] = field(default_factory=list)
    spares: list[str] = field(default_factory=list)
    key_rest: str = ""


def _read_selection(block: _Block, kind: str, shown: str, hidden: str, after: str) -> _Read:
    """Options A.. and the key letters for a single-answer, multiple-answer or reorder
    task: from the key field ("Key: B.", "Answer: C", "Solution: D (mind)"), else from
    the walkthrough ("Tick A and C.", "E C B A D.")."""
    pre, options = _options(shown)
    read = _Read(pre, hidden, options=options)
    key_field = block.first("key")
    letters = ""
    if key_field is not None:
        if kind == "reorder":
            order = _ORDER_KEY.search(key_field.text)
            letters = order.group(1) if order else ""
        elif kind == "select_many":
            many = _LETTERS_KEY.search(key_field.text)
            letters = many.group(1) if many else ""
        else:
            answer = _ANSWER_LETTER.search(f"Key: {key_field.text}")
            if answer is not None:
                letters = answer.group(1) + (f" ({answer.group(2)})" if answer.group(2) else "")
        read.key_rest = " ".join(_sentences(key_field.text)[1:])
    if not letters:
        if kind == "reorder":
            order = _ORDER_IN_PROSE.search(after)
            letters = order.group(1) if order else ""
        elif kind == "select_many":
            tick = _TICK_KEY.search(after)
            letters = tick.group(1) if tick else ""
        else:
            answer = _ANSWER_LETTER.search(after)
            letters = answer.group(1) if answer else ""
    read.key = letters
    return read


def _read_blanks(
    block: _Block, instruction: str, pieces: list[tuple[str, str]], hidden: str, after: str,
    index: int, by_id: Mapping[str, Paragraph],
) -> _Read:
    """The gapped text, its word box or per-gap options, and each gap's key: from the
    key field, the filled transcript, the walkthrough's filled reading, or the
    walkthrough's list of the words in order. A word box is the table of single words
    after the text, or the trailing run of single words when the page kept no table."""
    rows = [t for _pid, t in pieces if _OPTION_ROW.match(t) and _GAP.search(t) is None]
    table = _table_rows(pieces, by_id)
    boxed = [
        text for text, cells in table
        if all(_WORD.match(c) for c in cells if c) and _GAP.search(text) is None
        and _OPTION_ROW.match(text) is None
    ]
    gapped = "\n".join(t for _pid, t in pieces if t not in rows and t not in boxed)
    word_box: list[str] = []
    if boxed:
        word_box = [w for text in boxed for w in text.split()]
    elif re.search(r"\bdrag\b", instruction, re.I) is not None:
        gapped, word_box = _word_box(gapped)
    sentences = _gap_sentences(gapped)
    gaps = max(sentences, default=0)
    keys: dict[int, str] = {}
    key_field = block.first("key")
    if key_field is not None:
        # The key line comes first; the reasons per gap that follow repeat its numbers.
        for n, w in _GAP_KEY.findall(key_field.text):
            if int(n) <= gaps:
                keys.setdefault(int(n), w)
    if len(keys) < gaps:
        keys = _gap_keys(gapped, hidden, gaps, marked=True) or keys
    if len(keys) < gaps:
        keys = _gap_keys(gapped, after, gaps, marked=False) or keys
    if len(keys) < gaps and gaps > 1:
        listed = re.search(rf"((?:[a-z'-]+,\s+){{{gaps - 1}}}[a-z'-]+)\.", after)
        if listed is not None:
            keys = {n + 1: w.strip() for n, w in enumerate(listed.group(1).split(","))}
    per_gap = _dropdown_options(rows, gaps, keys) if rows else {}
    spares = [m.group(1) for m in _SPARE.finditer(block.text("spares"))]
    items = [
        TaskItem(
            id=f"T{index}i{n}", prompt=sentences.get(n, ""), options=per_gap.get(n, []),
            key=keys.get(n, ""),
        )
        for n in range(1, gaps + 1)
    ]
    key = " ".join(f"({n}) {keys[n]}" for n in sorted(keys))
    return _Read(gapped, hidden, key=key, items=items, word_box=word_box, spares=spares)


def _read_find(block: _Block, shown: str, hidden: str, guide: str, index: int) -> _Read:
    """The pairs to find: the "Key (n): word (said: word)" line, else the words that
    differ between the shown text and what is said or corrected."""
    key_field = block.first("key")
    said = hidden or block.text("model")
    pairs: list[tuple[str, str]] = []
    if key_field is not None and _SAID_PAIR.search(key_field.text) is not None:
        pairs = _SAID_PAIR.findall(key_field.text)
    elif shown and said:
        pairs = _diff_pairs(shown, said)
    items = [
        TaskItem(id=f"T{index}i{n + 1}", prompt=a, key=b)
        for n, (a, b) in enumerate(pairs[: int(TASKS["maxItemsPerTask"])])
    ]
    key = key_field.text if key_field is not None else guide
    if not key and pairs:
        key = "; ".join(f"{a} ({b})" for a, b in pairs)
    return _Read(shown, hidden, key=key, items=items)


def _read_reproduce(
    pieces: list[tuple[str, str]], shown: str, hidden: str, guide: str, index: int,
    by_id: Mapping[str, Paragraph],
) -> _Read:
    """The sentence(s) to reproduce, never shown: one script, or the numbered sentences
    of an answer guide with the notes a numbered table hands out after a miss."""
    numbered = _numbered_keys(guide)
    if numbered:
        notes = _numbered_rows(_table_rows(pieces, by_id))
        items = [
            TaskItem(id=f"T{index}i{n}", prompt=notes.get(n, ""), key=sentence)
            for n, sentence in sorted(numbered.items())
        ]
        return _Read("", "", key=" ".join(numbered[n] for n in sorted(numbered)), items=items)
    script = hidden or shown
    return _Read("", script, key=script)


def _read_prompts(
    block: _Block, pieces: list[tuple[str, str]], shown: str, hidden: str, guide: str,
    index: int,
) -> _Read:
    """Numbered prompts or sentences, one item each, keyed by the answer guide's
    numbered lines; a single-answer task keeps its key on the task."""
    prompts = [t for _pid, t in pieces if _ENUMERATED.match(t) is not None]
    key_field = block.first("key")
    if not prompts:
        key = key_field.text if key_field is not None else block.text("feedback_key")
        if key_field is not None and len(key_field.opened_by.split()) > 2:
            # A label that says what the key is ("Key points to check:") stays with it.
            key = f"{key_field.opened_by.strip()} {key}"
        # "Compress:" and "Drop:" notes grade the summary with the key points; they keep
        # their labels so the grader knows which is which.
        notes = " ".join(
            f"{f.opened_by.strip()} {f.text}" for f in block.fields if f.label == "notes" and f.text
        )
        return _Read(shown, hidden, key=f"{key} {notes}".strip())
    numbered = _numbered_keys(guide)
    items = [
        TaskItem(
            id=f"T{index}i{n + 1}", prompt=_ENUMERATED.sub("", p).strip(),
            key=numbered.get(n + 1, ""),
        )
        for n, p in enumerate(prompts)
    ]
    key = " ".join(f"{n}: {numbered[n]}" for n in sorted(numbered))
    return _Read("\n".join(prompts), hidden, key=key, items=items)


@dataclass(frozen=True, slots=True)
class _Earlier:
    """A task already read: how its head is framed and the instruction it asks."""

    shape: tuple[str, ...]
    instruction: str
    worked: bool


def _inherited(block: _Block, head: _Head, earlier: list[_Earlier]) -> str:
    """The instruction a block without one of its own is asked with. Its section's
    instruction, set above its items ("Treat each item like the real task..."); else the
    instruction of the nearest task before it framed with the same labels in the same
    order (the document prints the exam's words once for its items); else, for a
    practice block that only stages the item ("Tutor: Play each sentence audio once..."),
    the worked example's: the exam's own words for this item type."""
    if block.section:
        return block.section
    shape = block.shape()
    if shape:
        for task in reversed(earlier):
            if task.shape == shape:
                return task.instruction
    if not block.worked and head.procedure:
        return next((t.instruction for t in reversed(earlier) if t.worked), "")
    return ""


def _tried_first(block: _Block, instruction: str, procedure: str) -> bool:
    """A worked example the document has the learner try before its model is shown: its
    heading, its lead, its instruction or its tutor note says so (``labels.tryFirst``).
    Its stimulus, script and model are never read for it: a passage's words are not the
    document's direction."""
    if not block.worked:
        return False
    said = " ".join([block.heading, instruction, procedure, block.text("lead")]).casefold()
    said = " ".join(re.sub(r"[^\w\s']", " ", said).split())
    return any(phrase in said for phrase in _TRY_FIRST)


def _task_from_block(
    block: _Block, source: LessonSource, index: int, earlier: list[_Earlier]
) -> ExtractedTask:
    """The block as a ``Task``, or why it cannot be one."""
    by_id = source.by_id()
    head = _read_head(block, by_id)
    pids = tuple(block.pids)
    first = pids[0] if pids else ""
    instruction = head.instruction.strip() or _inherited(block, head, earlier).strip()
    if not instruction:
        if block.worked and not block.labelled:
            return ExtractedTask(block.heading, pids, None, ())
        return ExtractedTask(
            block.heading, pids, None,
            (TaskProblem(f"{block.heading}: has a stimulus but no instruction sentence to ask",
                         WARNING, first),),
        )
    procedure = " ".join(head.procedure).strip()
    hidden = block.text(*_HIDDEN_LABELS)
    shown = "\n".join(text for _pid, text in head.stimulus)
    guide = block.text("guide", "feedback_key")
    kind = _kind(instruction, procedure)
    if not kind:
        kind = _kind_by_shape(shown, block.text("key"))
    stop = block.head_fields()
    walkthrough = block.leads_after_hidden()
    after = " ".join(
        f.text
        for i, f in enumerate(block.fields)
        if f.text and (i in walkthrough or (i >= stop and f.label in ("walk", "lead", "reasons")))
    )
    if kind in ("select_one", "select_many", "reorder"):
        read = _read_selection(block, kind, shown, hidden, after)
    elif kind == "fill_blanks":
        read = _read_blanks(block, instruction, head.stimulus, hidden, after, index, by_id)
    elif kind == "find_in_text":
        read = _read_find(block, shown, hidden, guide, index)
    elif kind == "reproduce":
        read = _read_reproduce(head.stimulus, shown, hidden, guide, index, by_id)
    elif kind in ("short_answer", "write_text"):
        read = _read_prompts(block, head.stimulus, shown, hidden, guide, index)
    elif kind == "read_aloud":
        read = _Read(shown, hidden, key=shown)
    else:
        read = _Read(shown, hidden)
    known = source.media_by_id()
    media = [
        m for pid in block.head_paragraphs() if pid in by_id
        for m in by_id[pid].media if m in known
    ]
    images = [m for m in media if known[m].kind == "image"]
    audios = [m for m in media if known[m].kind == "audio"]
    if head.audio:
        by_title = {item.title.casefold(): item.id for item in source.media if item.kind == "audio"}
        cue = FIELDS["audio"][0].casefold()
        named = [by_title.get(f"{cue} {n}") for n in head.audio]
        audios = [m for m in named if m] or audios
    why_parts: list[str] = []
    for position, item in enumerate(block.fields):
        if not item.text:
            continue
        if item.label in ("why", "walk", "reasons") or (
            block.worked
            and item.label == "lead"
            and position
            and (position >= stop or position in walkthrough)
        ):
            why_parts.append(item.text)
    if read.key_rest:
        why_parts.append(read.key_rest)
    focus = [
        line
        for item in block.fields
        if item.label == "focus" and item.text
        for line in _lines(item.text, item.paragraph_texts)
    ]
    checklist = [
        line
        for item in block.fields
        if item.label == "check" and item.text
        for line in _lines(item.text, item.paragraph_texts)
    ]
    scoring = []
    score = _SCORE.search(" ".join(f.text for f in block.fields))
    if score is not None:
        scoring.append(score.group(0))
    marking = _NEGATIVE_MARKING.search(procedure)
    if marking is not None:
        scoring.append(marking.group(0).strip())
    mode = _response_mode(kind, instruction, len(read.items))
    stimulus_kind = _stimulus_kind(
        kind, instruction, read.shown, read.options, read.word_box, images, audios, head.audio,
        read.hidden,
    )
    limit = int(TASKS["maxStimulusChars"])
    try:
        task = Task(
            id=f"T{index}",
            kind=kind,
            role="worked" if block.worked else "practice",
            tryFirst=_tried_first(block, instruction, procedure),
            heading=block.heading,
            instruction=instruction,
            procedure=procedure,
            stimulus=TaskStimulus(
                kind=stimulus_kind,
                media=[*images, *audios],
                text=read.shown[:limit],
                hiddenText=read.hidden[:limit],
                options=read.options,
                wordBox=read.word_box,
                spares=read.spares,
            ),
            items=read.items,
            timing=_timing(instruction, procedure),
            responseMode=mode,
            reveal=_reveal(block, kind, procedure, len(read.items)),
            key=read.key,
            modelResponse="\n".join(block.texts("model")),
            whyItWorks="\n".join(dict.fromkeys(why_parts)),
            focus=focus,
            checklist=checklist,
            reflection=block.text("review"),
            feedbackHint=block.text("feedback"),
            scoring=" ".join(scoring),
            paragraphIds=list(pids),
        )
    except ValueError as error:
        return ExtractedTask(
            block.heading, pids, None,
            (TaskProblem(f"{block.heading}: {error}", WARNING, first),),
        )
    return ExtractedTask(block.heading, pids, task, ())


def _assign_feedback_keys(found: list[ExtractedTask]) -> list[ExtractedTask]:
    """A feedback key printed once for several practice tasks ("Practice 1: ...
    Practice 2: ...") goes to each task it names; the note after them to all."""
    out = list(found)
    for holder in found:
        if holder.task is None:
            continue
        pairs = _PRACTICE_KEY.findall(holder.task.key)
        if not pairs:
            continue
        note = _PRACTICE_KEY.sub("", holder.task.key).strip()
        for number, answer in pairs:
            for position, other in enumerate(out):
                if other.task is None or other.task.role != "practice":
                    continue
                if re.search(rf"\b{number}\b", other.heading) is None:
                    continue
                hint = " ".join(p for p in (other.task.feedback_hint, note) if p)
                task = other.task.model_copy(
                    update={
                        "key": answer.strip(), "feedback_hint": hint, "reveal": holder.task.reveal,
                    }
                )
                out[position] = ExtractedTask(
                    other.heading, other.paragraph_ids, task, other.problems
                )
    return out


#: The instruction sentence of a practice section that is one task: the learner reads the
#: passage set above it ("Now read it once.").
_READ_IT = re.compile(r"^(?:Now\s+|Then\s+)?[Rr]ead\b")


def _section_bodies(
    source: LessonSource, taken: set[str],
) -> list[tuple[Paragraph, list[Paragraph]]]:
    """Each practice section (``is_practice_heading``: "Quick Practice", "Your Turn") that
    opens no task heading and holds no block of a task: its heading and the blocks under
    it, to the next heading that ranks with it or above, page decoration left out."""
    paragraphs = list(source.paragraphs)
    found = []
    for at, heading in enumerate(paragraphs):
        text = reading_text(heading)
        if (
            heading.kind != "heading" or heading.block_type == "label" or heading.id in taken
            or _label_at_start(text) is not None or not is_practice_heading(text)
            or _headings_in(heading, text, 0)
        ):
            continue
        rank = heading.level or SHAPE_HEADING_LEVEL
        body = []
        for later in paragraphs[at + 1:]:
            said = reading_text(later)
            if (
                later.kind == "heading" and later.block_type != "label"
                and _label_at_start(said) is None
                and (later.level or SHAPE_HEADING_LEVEL) <= rank
            ):
                break
            if said and not later.has_role("furniture"):
                body.append(later)
        if body and not any(p.id in taken for p in body):
            found.append((heading, body))
    return found


def _section_task(
    heading: Paragraph, body: list[Paragraph], source: LessonSource, index: int,
) -> ExtractedTask | None:
    """A practice section that is one read-aloud task with no task heading of its own:
    the passage set first, the questions that prepare the reading, one block telling the
    learner to read it, and the questions they check their reading against; what the
    section says after them teaches again and is not the task's. The section's heading is
    the task's. Read from the blocks' roles (``block_role``) and the instruction's words,
    never from a heading of the publisher's; any other shape (a sub-heading in the task, no
    passage before the instruction, an instruction that names another task or none) is no
    task, and the section is taught as it is."""
    questions = {p.id for p in body if block_role(p) == "question"}
    told = next((p for p in body
                 if p.id not in questions and _has_instruction(reading_text(p))), None)
    if told is None:
        return None
    at = body.index(told)
    shown = [p for p in body[:at] if p.id not in questions]
    instruction = reading_text(told)
    kind = _kind(instruction, "") or (
        "read_aloud" if any(_READ_IT.match(s) for s in _sentences(instruction)) else ""
    )
    if not shown or kind != "read_aloud":
        return None
    after = []
    for later in body[at + 1:]:
        if later.id not in questions:
            break  # what the section says after its self-check teaches again
        after.append(later)
    if any(p.kind == "heading" for p in body[: at + 1 + len(after)]):
        return None
    passage = "\n".join(reading_text(p) for p in shown)
    known = source.media_by_id()
    images = [m for p in shown for m in p.media if m in known and known[m].kind == "image"]
    pids = [heading.id, *(p.id for p in body[: at + 1 + len(after)])]
    try:
        task = Task(
            id=f"T{index}", kind=kind, role="practice", heading=reading_text(heading),
            instruction=instruction, procedure="",
            stimulus=TaskStimulus(
                kind=_stimulus_kind(kind, instruction, passage, [], [], images, [], [], ""),
                media=images, text=passage[: int(TASKS["maxStimulusChars"])],
            ),
            items=[], timing=_timing(instruction, ""),
            responseMode=_response_mode(kind, instruction, 0),
            reveal="after_attempt", key=passage,
            focus=[reading_text(p) for p in body[:at] if p.id in questions],
            checklist=[reading_text(p) for p in after],
            paragraphIds=pids,
        )
    except ValueError as error:
        return ExtractedTask(
            reading_text(heading), tuple(pids), None,
            (TaskProblem(f"{reading_text(heading)}: {error}", WARNING, pids[0]),),
        )
    return ExtractedTask(task.heading, tuple(pids), task, ())


def extract_tasks(source: LessonSource) -> list[ExtractedTask]:
    """Every task block of the document, in its order, as a ``Task`` each; a block that
    is a task by its shape but cannot be prepared carries its problem instead. A practice
    section that sets one read-aloud task under no task heading of its own is that task
    (``_section_task``)."""
    found: list[ExtractedTask] = []
    earlier: list[_Earlier] = []
    blocks = _split_blocks(source)
    taken = {pid for block in blocks for pid in block.pids}
    order = {p.id: n for n, p in enumerate(source.paragraphs)}
    units: list[tuple[int, _Block | tuple[Paragraph, list[Paragraph]]]] = [
        (order.get(block.pids[0], 0) if block.pids else 0, block) for block in blocks
    ]
    units += [(order[heading.id], (heading, body))
              for heading, body in _section_bodies(source, taken)]
    for _at, unit in sorted(units, key=lambda pair: pair[0]):
        if isinstance(unit, tuple):
            section = _section_task(*unit, source, len(found) + 1)
            if section is not None:
                found.append(section)
            continue
        extracted = _task_from_block(unit, source, len(found) + 1, earlier)
        if extracted.task is None and not extracted.problems:
            continue  # a heading alone, with nothing set under it
        if extracted.task is not None:
            earlier.append(_Earlier(unit.shape(), extracted.task.instruction, unit.worked))
        found.append(extracted)
    # A task the document prints no key for is still a task: the attempt is judged
    # against the document's focus and checklist, and nothing is invented for it.
    return _assign_feedback_keys(found)


def task_paragraph_ids(extracted: list[ExtractedTask]) -> frozenset[str]:
    return frozenset(pid for item in extracted for pid in item.paragraph_ids)


def reading_problems(
    source: LessonSource, extracted: list[ExtractedTask]
) -> list[TaskProblem]:
    """Every problem of the reading: each task's, and a reveal gate, a script or an
    answer guide that no task holds. The plan shows what no task holds, so such a label
    is ``blocking``: the lesson would give the answer away. A task left out is a
    ``warning``: the rest of the lesson is taught."""
    problems = [problem for item in extracted for problem in item.problems]
    owned = task_paragraph_ids(extracted)
    for paragraph in source.paragraphs:
        if paragraph.id in owned or paragraph.has_role("furniture"):
            continue
        text = reading_text(paragraph)
        private = next((lb for lb in _labels(text) if lb.field in _PRIVATE_LABELS), None)
        if private is None and not paragraph.has_role("script"):
            continue
        quote = " ".join(text.split()[: int(EXTRACT["excerptWords"])])
        problems.append(
            TaskProblem(
                f"{paragraph.id} (page {paragraph.page}) “{quote}…”: what the document holds "
                "back for the tutor sits outside every task the reader found, and the plan "
                "would show it",
                BLOCKING,
                paragraph.id,
            )
        )
    return problems


def task_report(
    source: LessonSource, extracted: list[ExtractedTask]
) -> dict[str, list[dict[str, Any]]]:
    """The reading as the publication report states it (``PublicationReport.tasks`` and
    ``problems``): each task with its kind, instruction, items, whether a key was found
    and whether its script is held back; each problem with its page, the words it is
    about and its severity."""
    by_id = source.by_id()
    tasks = []
    for item in extracted:
        task = item.task
        tasks.append(
            {
                "id": task.id if task else "",
                "heading": item.heading,
                "kind": task.kind if task else "",
                "instruction": task.instruction if task else "",
                "items": len(task.items) if task else 0,
                "keyFound": bool(
                    task and (task.key or any(i.key for i in task.items) or task.model_response)
                ),
                "scriptHidden": bool(task and task.stimulus.hidden_text),
                "problems": [p.problem for p in item.problems],
            }
        )
    problems = []
    for problem in reading_problems(source, extracted):
        paragraph = by_id.get(problem.paragraph_id)
        problems.append(
            {
                "page": paragraph.page if paragraph else 0,
                "quote": " ".join(reading_text(paragraph).split()[: int(EXTRACT["excerptWords"])])
                if paragraph else "",
                "problem": problem.problem,
                "severity": problem.severity,
            }
        )
    return {"tasks": tasks, "problems": problems}


_CHECKING_HEADING = re.compile(r"^(?:\d+\.\s+)?Checking Questions\b")
_CHECKING_LINE = re.compile(r"^(?P<q>.*?\?)\s*" + _DASH + r"\s*(?P<a>.+)$")


def checking_questions(source: LessonSource) -> list[CheckingQuestion]:
    """The "Checking Questions" of a chapter: each line's question, and the answer after
    the dash on the same line, masked into the key. The list ends at the next section."""
    found: list[CheckingQuestion] = []
    inside = False
    for paragraph in source.paragraphs:
        text = unmarked(reading_text(paragraph))
        if _CHECKING_HEADING.match(text) is not None:
            inside = True
            text = unmarked(_CHECKING_HEADING.sub("", text))
            if not text:
                continue
        if not inside:
            continue
        match = _CHECKING_LINE.match(text)
        if match is None:
            if paragraph.kind == "heading" or _ENUMERATED.match(text) or _HEADING.match(text):
                inside = False
            continue
        found.append(
            CheckingQuestion(paragraph.id, match.group("q").strip(), match.group("a").strip())
        )
    return found


__all__ = [
    "NEEDS_KEY",
    "CheckingQuestion",
    "ExtractedTask",
    "TaskProblem",
    "checking_questions",
    "extract_tasks",
    "reading_problems",
    "reading_text",
    "task_paragraph_ids",
    "task_report",
]
