"""Inline speech markers: ``[[write]]``, ``((blockId[:style]))`` and ``<<visual>>``.

The model writes on the board by *saying* the words. ``MarkerScanner`` is the
incremental parser that lifts those markers out of a text stream: code strips the
brackets before TTS and acts on each marker when the caption sink sees it become
audible.

A pen mark, ``[[highlight: words]]``, ``[[circle: words]]`` or ``[[underline: words]]``,
stands where its words are said: inside a sentence of the tutor's, the words are spoken in
its place and the mark is made as they are heard. A mark that stands between two sentences
(a board line pointed at before the sentence about it) is silent and is made as the next
sentence begins: its words are the board's, not a sentence of speech (``pen_spoken``). So
is each mark of a run of marks with nothing said between them that stands there: what
follows the run decides every mark in it. So is a mark the model writes in brackets of its
own, a board line quoted beside the sentence, and every later mark of that sentence; its
brackets go with it (``pen_aside``). Every other ``[[...]]`` marker is silent on the board's
voice path.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass

from tutor_agent.limits import CANVAS

#: What a marker asks for. ``[[words]]`` is a written note; ``((id))`` marks a block,
#: underlined unless a style follows the colon; ``<<kind: title | ...>>`` is an inline
#: board visual that the continuous board draws the moment it is heard.
INK_WRITE = "write"
INK_UNDERLINE = "underline"
INK_CIRCLE = "circle"
INK_HIGHLIGHT = "highlight_block"
INK_VISUAL = "visual"

#: A marker the model forgot to close is abandoned after this many characters,
#: so a stray ``[[`` never stalls the voice.
MAX_MARKER_CHARS = int(CANVAS["maxTextLength"])
_OPENERS = ("[[", "((", "<<")
_CLOSER = {"[[": "]]", "((": "))", "<<": ">>"}
#: The tutor's pen on words already on the board (``continuous_board.MARK_TOOLS``): the
#: mark's name, then the words it marks, which are said where the mark stands.
PEN_MARKS = ("highlight", "circle", "underline")
_BRACKETED = re.compile(r"\[\[([^\]]*)\]\]")


def pen_words(inner: str | None) -> str | None:
    """The words a pen mark speaks (``highlight: one recording`` is ``one recording``);
    None for any other marker, or a pen mark with no words."""
    name, colon, value = (inner or "").strip().partition(":")
    if not colon or name.strip().casefold() not in PEN_MARKS:
        return None
    return " ".join(value.split()) or None


#: Where a sentence ends (a full stop, a question or exclamation mark, a danda), and the
#: closing quotes or brackets that may follow its mark; the quotes or brackets a sentence
#: may open on.
_SENTENCE_END = ".!?।॥"
_CLOSING = "\"'”’)]»"
_OPENING = "\"'“‘([«"
#: Board markers of other kinds, which say nothing, for what follows a pen mark.
_SILENT = re.compile(r"\(\([^)]*\)\)|<<[^>]*>>")


def _sentence_ended(said: str) -> bool:
    """Whether ``said`` is nothing or ends where a sentence does."""
    tail = said.rstrip().rstrip(_CLOSING).rstrip()
    return not tail or tail[-1] in _SENTENCE_END


def _sentence_starts(rest: str) -> bool:
    """Whether ``rest`` is nothing or opens a new sentence: a capital letter, after any
    opening quote or bracket."""
    head = rest.lstrip().lstrip(_OPENING)
    return not head or head[0].isupper()


def pen_spoken(words: str, before: str, after: str) -> bool:
    """Whether a pen mark's ``words`` are said where it stands, between what was said
    ``before`` it and what is said ``after`` it: when they are part of a sentence of the
    tutor's. They are when the sentence's words come before the mark ("Option B [[highlight:
    picks the main feature]] and..."), when the words after it carry the sentence on
    ("[[highlight: The process begins]] with raw materials."), or when they are a sentence
    themselves. A mark between two sentences ("...after it. [[highlight: If Content is 0]]
    Your friend...") points at a line of the board before the sentence about it: its words
    are the line's, and saying them there is a fragment. A mark followed by other marks with
    nothing said between them is read with the words after that whole run ("...to watch.
    [[highlight: group the words]] [[highlight: stress the key information]] You named..."
    says neither; live, 5 Nov 2026, session e09b1075, 13.1). Fidelity to what is written:
    the mark's place in the text decides it, never its words."""
    if not _sentence_ended(before) or _sentence_ended(words):
        return True
    return not _sentence_starts(after)


#: The bracket an aside opens on and the one it closes on. A square bracket after a mark
#: closes nothing a sentence says: a ``[`` in the tutor's text is a board token's.
_ASIDE_OPEN = "("
_ASIDE_CLOSE = ")"
_STRAY_CLOSE = "]"


def pen_aside(*, opened: bool, after: str, brackets: int, sentence_aside: bool,
              ) -> tuple[bool, bool]:
    """``(aside, closer)``: whether a pen mark is set aside from the sentence it stands in,
    so its words are not said, and whether the bracket ``after`` begins with is the mark's.

    The model writes a mark in brackets of its own ("One example selects ([[highlight: Hotels
    were the most popular choice]]) and..."), or with only the bracket that closes it ("...
    selects [[highlight: Hotels were the most popular choice]]) and..."; live, 5 Nov 2026,
    session e4a587d2, 4.1): the mark is then a board line quoted beside the sentence, not the
    sentence's own words, and saying its words splices the quote into the sentence. Such a
    mark says nothing and its brackets never reach the voice or the captions, and a sentence
    that set one mark aside wrote its marks as quotes beside its own words, so its later
    marks are asides too (``sentence_aside``). ``opened``: a bracket opens right before the
    mark; ``after``: what follows it, spaces skipped (nothing at the end of the text);
    ``brackets``: the brackets the sentence opened before it and has not closed, so a bracket
    after the mark that closes one of them is the sentence's. Fidelity to what is written:
    the mark's place and the sentence's own brackets decide, never its words."""
    head = after[:1]
    closer = head == _STRAY_CLOSE or (head == _ASIDE_CLOSE and (opened or not brackets))
    return closer or sentence_aside or (opened and not after), closer


class _Sentence:
    """The sentence being said: the brackets it opened and has not closed, and whether it
    set a pen mark aside (``pen_aside``). A sentence's end clears both."""

    __slots__ = ("aside", "brackets")

    def __init__(self) -> None:
        self.brackets = 0
        self.aside = False

    def said(self, text: str) -> None:
        for char in text:
            if char in _SENTENCE_END:
                self.brackets, self.aside = 0, False
            elif char == _ASIDE_OPEN:
                self.brackets += 1
            elif char == _ASIDE_CLOSE and self.brackets:
                self.brackets -= 1


#: The marks right after a mark, with nothing said between them: the rest of its run.
_RUN = re.compile(r"(?:\s|\[\[[^\]]*\]\]|\(\([^)]*\)\)|<<[^>]*>>)*")
#: What stands right after a mark of a run that is not its last: the run's next mark
#: (``pen_aside`` reads no closing bracket there).
_RUN_NEXT = "[["


def _said_after(rest: str) -> str:
    """What is said after a mark: the text that follows it and the rest of its run (the
    marks right after it, with nothing said between them), each pen mark further on by its
    words and every other marker gone, as the voice path meets it."""
    rest = rest[_RUN.match(rest).end() :]
    return _SILENT.sub(" ", _BRACKETED.sub(lambda found: pen_words(found.group(1)) or " ", rest))


def voiced(text: str) -> str:
    """``text`` as the voice says it: a pen mark's words in its place when they are part of
    a sentence (``pen_spoken``) and it is not set aside (``pen_aside``, its brackets gone
    with it), every other ``[[...]]`` marker gone. The same rules as ``MarkerScanner``."""
    out: list[str] = []
    sentence = _Sentence()

    def say(piece: str) -> None:
        out.append(piece)
        sentence.said(piece)

    last = 0
    for found in _BRACKETED.finditer(text):
        piece = text[last : found.start()]
        last = found.end()
        words = pen_words(found.group(1))
        if words is None:
            say(piece)
            out.append(" ")
            continue
        opened = piece.endswith(_ASIDE_OPEN)
        say(piece[:-1] if opened else piece)
        rest = text[found.end() :]
        head = rest.lstrip()
        aside, closer = pen_aside(
            opened=opened, after=head, brackets=sentence.brackets,
            sentence_aside=sentence.aside,
        )
        if aside:
            sentence.aside = True
            if closer:
                last = found.end() + len(rest) - len(head) + 1
            out.append(" ")
            continue
        if opened:
            say(_ASIDE_OPEN)
        if pen_spoken(words, "".join(out), _said_after(rest)):
            # Words written against the mark's end, or the next mark's, are still two
            # words, as the voice says.
            glued = words[-1:].isalnum() and (rest[:1].isalnum() or rest.startswith("[["))
            say(words + (" " if glued else ""))
        else:
            out.append(" ")
    say(text[last:])
    return "".join(out)


@dataclass(frozen=True, slots=True)
class InkMarker:
    """One writing instruction lifted out of the tutor's speech."""

    mode: str
    text: str | None = None
    block_id: str | None = None


class MarkerScanner:
    """Incremental marker parser for a text stream split at arbitrary points.

    ``feed`` returns the speakable text it can release now and every marker that
    completed inside this chunk. Text from an opener onward is held back until
    its closer arrives (markers cross chunk boundaries all the time: the TTS and
    the transcript both hand words over one at a time). A ``[[word]]`` releases
    ``word`` — the model says it aloud; only the brackets vanish. On the board's voice
    path (``speak_notes=False``) a ``[[note]]`` is silent, and a pen mark releases only
    its words (``pen_words``), and only as part of a sentence (``pen_spoken``) and not set
    aside (``pen_aside``): they are held until what follows the mark arrives, which says
    whether they carry a sentence on, and a bracket opened right before a mark is held with
    it, since it is the mark's when the mark closes it. A ``((id))`` token vanishes
    entirely, and so does a ``<<visual>>``: it is drawn, never spoken.
    """

    def __init__(self, *, speak_notes: bool = True) -> None:
        self._buffer = ""
        # The continuous board writes notes without speaking them (speak_notes=False).
        self._speak_notes = speak_notes
        #: Where what was released ends, for what stands before a pen mark: its last
        #: character that is neither space nor a closing quote, and whether a space follows.
        self._said = ""
        self._spaced = False
        #: A pen mark's words waiting for what follows it, the space after them, and a
        #: bracket opened right before it.
        self._pen: str | None = None
        self._gap = ""
        self._open = ""
        #: The marks before it in its run, with nothing said between them: each ``(words,
        #: gap, bracket)``, settled by what follows the whole run (``pen_spoken``).
        self._run: list[tuple[str, str, str]] = []
        #: The sentence being released (``pen_aside``), and whether a mark set aside left a
        #: space standing that the next words must not double.
        self._sentence = _Sentence()
        self._trim = False

    @property
    def pending(self) -> str:
        run = "".join(f"{opened}{words}{gap}" for words, gap, opened in self._run)
        held = f"{self._pen}{self._gap}" if self._pen is not None else ""
        return run + self._open + held + self._buffer

    def _emit(self, out: list[str], text: str) -> None:
        if not text:
            return
        out.append(text)
        self._sentence.said(text)
        for char in text:
            self._spaced = char.isspace()
            if not self._spaced and char not in _CLOSING:
                self._said = char

    def _settle(self, out: list[str], after: str) -> str:
        """The held pen mark, and the marks before it in its run, meet what follows the run
        (``after``, nothing at the end): each mark's words are released when they are part
        of a sentence and it is not set aside, else the mark is silent and one space at most
        stands where it was. Returns ``after`` without the last mark's own closing
        bracket."""
        run, self._run = self._run, []
        for words, gap, opened in run:
            self._settle_one(out, words, gap, opened, after, last=False)
        words, gap, opened = self._pen, self._gap, self._open
        self._pen, self._gap, self._open = None, "", ""
        if words is None:
            return after
        return self._settle_one(out, words, gap, opened, after, last=True)

    def _settle_one(
        self, out: list[str], words: str, gap: str, opened: str, after: str, *, last: bool,
    ) -> str:
        """One mark of a run settled by what is said after the run (``after``). ``last``: no
        mark of the run follows it, so what stands right after it is ``after``; else it is
        the run's next mark."""
        ahead = after if last else _RUN_NEXT
        aside, closer = pen_aside(
            opened=bool(opened), after=ahead, brackets=self._sentence.brackets,
            sentence_aside=self._sentence.aside,
        )
        if closer:
            after = after[1:]
        elif opened and ahead:
            # The bracket opens an aside the sentence goes on in: it is the sentence's.
            self._emit(out, opened)
        if aside:
            self._sentence.aside = True
            if self._spaced or not self._said:
                if last:
                    after = after.lstrip()
                    self._trim = not after
            elif ahead and not ahead[:1].isspace():
                self._emit(out, " ")
            return after
        if pen_spoken(words, self._said, after):
            glued = words[-1:].isalnum() and ahead[:1].isalnum()
            self._emit(out, words + (gap or (" " if glued or not last else "")))
        elif after and self._said and not self._spaced:
            self._emit(out, " ")
        return after

    def _release(self, out: list[str], text: str) -> None:
        """Release speakable ``text``; a pen mark held before it is settled by its words."""
        if not text:
            return
        if self._pen is not None:
            head = text.lstrip()
            if not head:
                self._gap += text
                return
            self._gap += text[: len(text) - len(head)]
            text = self._settle(out, head)
        if self._trim:
            # A mark set aside left its space standing: the words after it do not double it.
            if self._spaced or not self._said:
                text = text.lstrip()
            if not text:
                return
            self._trim = False
        self._emit(out, text)

    def _hold_open(self, out: list[str], opened: str) -> None:
        """A bracket opened right before a pen mark waits with the mark: the mark may close
        it (``pen_aside``). A mark still held is settled first, by that bracket."""
        if self._pen is not None:
            self._settle(out, opened)
        self._open = opened

    def _free_open(self, out: list[str]) -> None:
        """The bracket held before a marker that is not a pen mark is the sentence's."""
        opened, self._open = self._open, ""
        self._release(out, opened)

    def feed(self, chunk: str) -> tuple[str, list[InkMarker]]:
        self._buffer += str(chunk)
        out: list[str] = []
        markers: list[InkMarker] = []
        while True:
            buf = self._buffer
            starts = [i for i in (buf.find(opener) for opener in _OPENERS) if i >= 0]
            if not starts:
                hold = 1 if buf.endswith(("[", "(", "<")) else 0
                if buf.endswith(_ASIDE_OPEN + "["):
                    hold += 1  # a bracket that may open right before a pen mark
                # A closer with no opener pending is the tail of an abandoned marker.
                self._release(
                    out,
                    buf[: len(buf) - hold].replace("]]", "").replace("))", "").replace(">>", ""),
                )
                self._buffer = buf[len(buf) - hold :]
                break
            start = min(starts)
            opener = buf[start : start + 2]
            before = buf[:start]
            if opener == "[[" and before.endswith(_ASIDE_OPEN):
                self._release(out, before[: -len(_ASIDE_OPEN)])
                self._hold_open(out, _ASIDE_OPEN)
            else:
                self._release(out, before)
            end = buf.find(_CLOSER[opener], start + 2)
            if end < 0:
                held = buf[start:]
                if len(held) - len(opener) > MAX_MARKER_CHARS:
                    # Never closed: drop the opener and speak the words plainly.
                    # A sentence ending is valid note content, including when its
                    # closing brackets arrive in a later speech-aligned chunk.
                    self._free_open(out)
                    self._buffer = held[2:]
                    continue
                self._buffer = held
                break
            inner = buf[start + 2 : end].strip()
            rest = buf[end + 2 :]
            if opener == "[[":
                said = pen_words(inner)
                if said is None:
                    self._free_open(out)
                if inner:
                    if len(inner) <= MAX_MARKER_CHARS:
                        markers.append(InkMarker(INK_WRITE, text=inner))
                    if said is not None:
                        # The words the pen marks are said where it stands, once, when
                        # what follows shows they are part of a sentence. A mark still
                        # held, with nothing said since, is the run's: what follows the
                        # whole run settles both.
                        if self._pen is not None:
                            self._run.append((self._pen, self._gap, self._open))
                            self._pen, self._gap, self._open = None, "", ""
                        self._pen = said
                    elif self._speak_notes:
                        self._release(out, inner)
                if not self._speak_notes and said is None:
                    # A silent note vanishes from speech like a visual does.
                    released = "".join(out)
                    if rest.startswith(" ") and (not released or released.endswith(" ")):
                        rest = rest[1:]
            elif opener == "<<":
                # A board visual is drawn, never spoken: the whole token vanishes.
                if inner:
                    markers.append(InkMarker(INK_VISUAL, text=inner))
                released = "".join(out)
                if rest.startswith(" ") and (not released or released.endswith(" ")):
                    rest = rest[1:]
            else:
                block_id, _, style = inner.partition(":")
                block_id = block_id.strip()
                mode = style.strip().lower() or INK_UNDERLINE
                if mode not in (INK_UNDERLINE, INK_CIRCLE, INK_HIGHLIGHT):
                    mode = INK_UNDERLINE
                if block_id:
                    markers.append(InkMarker(mode, block_id=block_id))
                # The token is gone; do not leave a doubled space behind it.
                released = "".join(out)
                if rest.startswith(" ") and (not released or released.endswith(" ")):
                    rest = rest[1:]
            self._buffer = rest
        return "".join(out), markers

    def flush(self) -> str:
        """Whatever is still held, brackets removed: a pen mark's words when they end a
        sentence of the tutor's. Resets the scanner."""
        text, self._buffer = self._buffer, ""
        for token in ("[[", "]]", "((", "))", "<<", ">>"):
            text = text.replace(token, "")
        out: list[str] = []
        if self._pen is None:
            # A bracket held before a marker that never closed stands before its words.
            text, self._open = self._open + text, ""
        self._release(out, text)
        self._settle(out, "")
        self._said, self._spaced, self._gap, self._open = "", False, "", ""
        self._sentence, self._trim = _Sentence(), False
        return "".join(out)


def strip_markers(text: str, *, speak_notes: bool = True) -> str:
    """A whole string with its markers removed (brackets gone; notes kept if spoken)."""
    scanner = MarkerScanner(speak_notes=speak_notes)
    visible, _ = scanner.feed(text)
    return visible + scanner.flush()


async def strip_markers_stream(
    text: AsyncIterable[str], *, speak_notes: bool = True
) -> AsyncIterator[str]:
    """``tts_node`` input filter: the same stream without brackets, block ids or visuals."""
    scanner = MarkerScanner(speak_notes=speak_notes)
    async for chunk in text:
        visible, _ = scanner.feed(chunk)
        if visible:
            yield visible
    tail = scanner.flush()
    if tail:
        yield tail


__all__ = [
    "INK_CIRCLE",
    "INK_HIGHLIGHT",
    "INK_UNDERLINE",
    "INK_VISUAL",
    "INK_WRITE",
    "MAX_MARKER_CHARS",
    "PEN_MARKS",
    "InkMarker",
    "MarkerScanner",
    "pen_aside",
    "pen_spoken",
    "pen_words",
    "strip_markers",
    "strip_markers_stream",
    "voiced",
]
