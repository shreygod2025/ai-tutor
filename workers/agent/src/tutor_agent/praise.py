"""Code-enforced praise gate (ADR-015). Prompts cannot override this."""

from __future__ import annotations

import re
from typing import Literal

Correctness = Literal["correct", "partial", "incorrect"]
Relevance = Literal["on_topic", "off_topic", "unclear"]
Completeness = Literal["complete", "partial", "missing"]

PRAISE_PATTERNS = (
    r"\bthat's right\b",
    r"\bthat is right\b",
    r"\bwell done\b",
    r"\bgreat job\b",
    r"\bexcellent\b",
    r"\bcongratulations\b",
    r"\bgood job\b",
    # "Perfect" congratulates only as a verdict ("Perfect.", "Yes, perfect", "that's
    # perfect"), never as a word of the subject ("the present perfect", "a perfect score").
    r"\bthat(?:'s| is| was) perfect\b",
    r"\byes,? perfect\b",
    r"(?:^|[.!?]\s+)perfect\b",
    r"\bawesome\b",
    # "Exactly" congratulates only as a verdict ("Exactly!", "Yes, exactly", "that's
    # exactly it"), never as an adverb ("select exactly one option", "exactly where").
    r"\bexactly right\b",
    r"\bthat(?:'s| is) exactly (?:it|right)\b",
    r"\byes,? exactly\b",
    r"(?:^|[.!?]\s+)exactly\b",
    r"\bspot on\b",
    r"\byou've got it\b",
    r"\bnailed it\b",
    r"\bcrushed it\b",
    r"\bboom\b",
    r"\bbrilliant\b",
    r"\bshaabaash\b",
    r"\bshabash\b",
    r"\bwah\b",
    r"बहुत बढ़िया",
    r"शाबाश",
)

_PRAISE_RE = re.compile("|".join(PRAISE_PATTERNS), re.IGNORECASE)


def _opening_praise(closers: str) -> re.Pattern[str]:
    """A sentence that opens on a whole praise or affirmation phrase of the gate's own
    vocabulary, its "yes", and the punctuation that closes it (one of ``closers``)."""
    return re.compile(
        r"\s*(?:(?:yes|yeah)\b[\s,!]*)?(?:" + "|".join(PRAISE_PATTERNS) + r")\s*"
        r"[" + closers + r"]+\s*",
        re.IGNORECASE,
    )


#: In speech the phrase is a clause when a sentence break, a comma, a colon or a
#: semicolon closes it ("That's right, ...", "Yes, exactly: ...", "Perfect! ..."). Never a
#: dash: it joins a word ("Perfect-tense verbs") or names a term ("Perfect - continuous
#: forms use been").
_SPOKEN_PRAISE = _opening_praise(",:;!.\u0964\u0965")
#: In a board note only a sentence break or a comma closes it: a colon there makes the
#: word the note's label, as "Perfect: have + past participle" names the grammar.
_NOTE_PRAISE = _opening_praise(",!.\u0964\u0965")
#: The tutor's own board note: its words go on the board as written.
_NOTE = re.compile(r"(\[\[note:\s*)([^\]]*)(\]\])", re.IGNORECASE)
#: Where a spoken sentence ends, the Devanagari danda included.
_SENTENCE_GAP = re.compile(r"(?<=[.!?।॥])\s+")
_MARKER = re.compile(r"\[\[[^\]]*\]\]")
_WORD = re.compile(r"\w")


def compute_praise_allowed(
    correctness: Correctness,
    relevance: Relevance,
    completeness: Completeness,
) -> bool:
    """Praise is allowed only for a correct, on-topic, complete-or-partial answer."""
    return (
        correctness == "correct"
        and relevance == "on_topic"
        and completeness in ("complete", "partial")
    )


def praise_only(sentence: str, *, name: str = "") -> bool:
    """Whether ``sentence`` is nothing but praise: "Well done!", "Excellent.", "Great job,
    Priya!" (the learner's ``name`` is not a content word). A sentence that says anything
    else ("the present perfect is the tense here", "exactly forty seconds") is not."""
    plain = _MARKER.sub(" ", sentence)
    if _PRAISE_RE.search(plain) is None:
        return False
    rest = _PRAISE_RE.sub(" ", plain)
    if name:
        rest = re.sub(r"\b" + re.escape(name) + r"\b", " ", rest, flags=re.IGNORECASE)
    return _WORD.search(rest) is None


def without_opening_praise(sentence: str, *, name: str = "", note: bool = False) -> str:
    """``sentence`` without the praise or affirmation clause it opens on ("That's right, a
    slash is only a small pause" is "A slash is only a small pause"); its board markers
    before the clause stay. A sentence that does not open on one is returned as it is.
    ``note``: the sentence is a board note's, where a colon closes a label, not praise."""
    lead = re.match(r"\s*((?:\[\[[^\]]*\]\]\s*)*)", sentence)
    markers = lead.group(1) if lead else ""
    body = sentence[len(lead.group(0)) if lead else 0:]
    found = (_NOTE_PRAISE if note else _SPOKEN_PRAISE).match(body)
    if found is None:
        return sentence
    rest = body[found.end():]
    if name:
        rest = re.sub(r"^" + re.escape(name) + r"\b[\s,]*", "", rest, flags=re.IGNORECASE)
    if _WORD.search(rest) is None:
        return sentence
    return f"{markers}{rest[:1].upper()}{rest[1:]}"


def _sentences(text: str) -> list[str]:
    """``text`` split where a sentence ends, never inside a board marker: a note's own
    sentences are its own."""
    markers = [found.span() for found in _MARKER.finditer(text)]
    pieces: list[str] = []
    start = 0
    for gap in _SENTENCE_GAP.finditer(text):
        if any(begin <= gap.start() < end for begin, end in markers):
            continue
        pieces.append(text[start:gap.start()])
        start = gap.end()
    pieces.append(text[start:])
    return pieces


def _cleaned(text: str, name: str, *, note: bool) -> str:
    """``text`` sentence by sentence: one that is nothing but praise goes (its board
    markers stay), one that opens on a praise clause keeps its words after it."""
    kept: list[str] = []
    for sentence in _sentences(text.strip()):
        if not sentence.strip():
            continue
        if praise_only(sentence, name=name):
            markers = " ".join(_MARKER.findall(sentence))
            if markers:
                kept.append(markers)
            continue
        kept.append(without_opening_praise(sentence.strip(), name=name, note=note))
    return " ".join(kept)


def _clean_note(found: re.Match[str], name: str) -> str:
    words = _cleaned(found.group(2), name, note=True)
    if _WORD.search(words) is None:
        return ""
    return f"{found.group(1)}{words}{found.group(3)}"


def strip_praise(speech: str, *, name: str = "") -> str:
    """``speech`` for a turn that may not praise (CLAUDE.md: never congratulate when
    ``praiseAllowed`` is false), in what is said and what is written alike: a sentence
    that is nothing but praise is not spoken (its other board markers stay); a sentence
    that opens on a praise or affirmation clause keeps its words after the clause; a board
    note of the tutor's own is cleaned the same way, sentence by sentence, before the
    speech is split, so a note is never cut at its own full stop. Every other word stays:
    the vocabulary is ``PRAISE_PATTERNS``, the gate's own."""
    speech = _NOTE.sub(lambda found: _clean_note(found, name), speech)
    return _cleaned(speech, name, note=False)


def score_to_label(value: float) -> tuple[Correctness, Relevance, Completeness]:
    """Map 0–1 envelope scores onto BP12 labels (for tests / dual schema)."""
    correctness: Correctness = (
        "correct" if value >= 0.8 else "partial" if value >= 0.4 else "incorrect"
    )
    return correctness, "on_topic", "complete"
