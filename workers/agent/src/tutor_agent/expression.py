"""A model-labelled expression channel, gated before speech or board markers escape.

The model puts teaching in ``<speech>...</speech>`` and congratulation in
``<praise>...</praise>``. Code reads only that syntax and the authoritative praise flag;
it never guesses the meaning of English or Hindi words. Headers are removed upstream.

The labels decide something only when praise is forbidden. Then a praise span is removed
whole, and unlabelled words are never spoken, because nothing shows they are not praise.
When praise is permitted, unlabelled words are spoken as speech. Silent markers
(``[[...]]``, ``((...))``, ``<<...>>``) are drawing and bookkeeping instructions, never
speech, so they are kept between spans as well as inside them.

Each complete span can stream at once. A strict gate raises ``ExpressionProtocolError`` on
malformed or unlabelled speech, so the caller can ask the model for a repair. The lenient
gate, used for the last permitted attempt, drops what it may not speak and keeps an
unfinished speech span instead. A tag-shaped token is never spoken by either.
"""

from __future__ import annotations

from typing import Any

from tutor_agent.ink_markers import MAX_MARKER_CHARS, MarkerScanner


def expression_praise_allowed(beat: Any, verdict: str | None) -> bool:
    """The authoritative praise flag shared by live and offline expression decoding.

    A beat carrying an accepted decision uses the decision's flag, which
    ``pedagogy.choose_action`` derives through the code-owned praise gate. A graded beat
    without one (the scripted single-call path) permits praise only for a correct verdict.
    """
    allowed = beat.allows_praise and beat.kind != "ack"
    if beat.decision is not None:
        return allowed and beat.decision.praise_allowed
    if beat.grades:
        return allowed and verdict == "correct"
    return allowed


class ExpressionProtocolError(ValueError):
    """The generation did not use the required expression channels."""


_SPEECH_OPEN = "<speech>"
_SPEECH_CLOSE = "</speech>"
_PRAISE_OPEN = "<praise>"
_PRAISE_CLOSE = "</praise>"
_OPENERS = (_SPEECH_OPEN, _PRAISE_OPEN)
#: The channel's span tags, openers first: syntax, never speech. The header reader
#: (``lesson.tone``) passes over them before a turn's first spoken word.
SPAN_TAGS = (*_OPENERS, _SPEECH_CLOSE, _PRAISE_CLOSE)
_BOARD_MARKERS = (("[[", "]]"), ("<<", ">>"), ("((", "))"))
_SYNTAX_STARTS = ("<", "[[", "((")


def _next_tag(text: str) -> tuple[int, str] | None:
    """Find expression syntax, leaving reserved tag text inside ink markers alone."""
    start = 0
    while start < len(text):
        candidates = []
        at = text.find("<", start)
        while at >= 0:
            end = text.find(">", at + 1)
            if end < 0:
                break
            tag = text[at : end + 1]
            # A literal comparison ("three < four") is content. Tag-shaped text is
            # reserved syntax, so a malformed closer cannot leak into the voice.
            inner = tag[1:-1]
            if inner[:1].isalpha() or inner.startswith("/"):
                candidates.append((at, tag))
                break
            at = text.find("<", at + 1)
        markers = [
            (at, opener, closer) for opener, closer in _BOARD_MARKERS
            if (at := text.find(opener, start)) >= 0
        ]
        first_tag = min(candidates, default=None)
        first_marker = min(markers, default=None)
        if first_marker is None or (first_tag is not None and first_tag[0] < first_marker[0]):
            return first_tag
        at, opener, closer = first_marker
        end = text.find(closer, at + len(opener))
        if end < 0:
            return None  # the board marker may still be streaming
        start = end + len(closer)
    return None


def _tag_shaped(text: str) -> bool:
    """``text`` begins a tag ("<speech>", "</b", "<other"), complete or not."""
    return len(text) > 1 and text[0] == "<" and (text[1].isalpha() or text[1] == "/")


def _marker_end(text: str) -> int | None:
    """Where the silent marker that ``text`` starts with ends: the index after its closer,
    ``-1`` while its closer may still be streaming, ``None`` when it is not a marker."""
    for opener, closer in _BOARD_MARKERS:
        if text.startswith(opener):
            end = text.find(closer, len(opener))
            if end >= 0:
                return end + len(closer)
            # Never closed: like the board's own scanner, the opener stops counting.
            return None if len(text) - len(opener) > MAX_MARKER_CHARS else -1
    return None


def _finished(content: str) -> str:
    """An unfinished span's text without a closer cut off mid-tag or an unclosed marker:
    neither is ever spoken."""
    cut = content.rfind("<")
    if cut >= 0 and _tag_shaped(content[cut:]) and ">" not in content[cut:]:
        content = content[:cut]
    for opener, closer in _BOARD_MARKERS:
        at = content.rfind(opener)
        if at >= 0 and content.find(closer, at + len(opener)) < 0:
            content = content[:at]
    return content


def _plain_run(text: str) -> int:
    """How much of ``text`` is plain words before the next possible syntax.

    The first character is always words (the caller found nothing else there). A single
    trailing bracket waits for the next chunk, which may make it a marker opener.
    """
    cut = len(text)
    for token in _SYNTAX_STARTS:
        at = text.find(token, 1)
        if 0 <= at < cut:
            cut = at
    if cut == len(text) and text.endswith(("[", "(", "<")) and len(text) > 1:
        cut -= 1
    return max(cut, 1)


class ExpressionGate:
    """Incrementally decode model-labelled spans without classifying wording.

    Board markers keep their exact spelling, inside a speech span or between spans. A
    blocked praise span is removed in full, including anything incorrectly placed inside
    it. This is a structural gate: semantic mislabelling inside ``speech`` remains a model
    error and must be assessed as such, rather than hidden by a phrase list.
    """

    def __init__(self, *, praise_allowed: bool, lenient: bool = False) -> None:
        self.praise_allowed = praise_allowed
        #: Malformed or unlabelled output is an error only where the labels protect
        #: something: praise is forbidden and another attempt is still permitted.
        self.strict = not praise_allowed and not lenient
        self._pending = ""
        self._channel = ""
        self._seen_span = False
        self._emitted = False
        self._audible = False
        self._ends_with_space = False
        #: The last output was unlabelled words that may continue mid-word.
        self._plain = False
        self._closed = False

    @property
    def has_content(self) -> bool:
        """Whether a complete audible span survived the gate."""
        return self._audible

    @property
    def mid_words(self) -> bool:
        """Whether the last text released was unlabelled words the next chunk may carry
        on, mid-word: nothing may be put after them."""
        return self._plain

    def feed(self, text: str) -> str:
        if self._closed:
            raise ExpressionProtocolError("expression stream was already flushed")
        self._pending += text
        out: list[str] = []
        while self._pending:
            progressed = self._in_span(out) if self._channel else self._between_spans(out)
            if not progressed:
                break
        return "".join(out)

    def flush(self) -> str:
        """Finish the generation. A strict gate rejects incomplete syntax instead of
        speaking it; a lenient one keeps an unfinished span its channel permits."""
        out: list[str] = []
        if self._channel:
            if self.strict:
                raise ExpressionProtocolError("unclosed expression span")
            self._span(_finished(self._pending), out)
            self._channel = ""
        elif self._pending.strip():
            if self.strict:
                raise ExpressionProtocolError("unclosed expression span")
            rest = _finished(self._pending if self._plain else self._pending.lstrip())
            if self.praise_allowed and not _tag_shaped(rest):
                self._words(rest.rstrip("[(<"), out)
        self._pending = ""
        if self.strict and not self._seen_span:
            raise ExpressionProtocolError("expression has no labelled spans")
        self._closed = True
        return "".join(out)

    # -- the parser ----------------------------------------------------------

    def _between_spans(self, out: list[str]) -> bool:
        if not self._plain:
            self._pending = self._pending.lstrip()
        pending = self._pending
        if not pending:
            return False
        for opener in _OPENERS:
            if pending.startswith(opener):
                self._channel, self._pending = opener, pending[len(opener) :]
                self._seen_span, self._plain = True, False
                return True
        end = _marker_end(pending)
        if end is not None:
            if end < 0:
                return False  # the marker's closer has not streamed yet
            self._emit(pending[:end], out, plain=False)
            self._pending = pending[end:]
            return True
        if any(token.startswith(pending) for token in (*_OPENERS, "[[", "((", "<<")):
            return False  # possibly the start of a span or a marker
        if _tag_shaped(pending):
            close = pending.find(">")
            if close < 0:
                return False  # a tag still streaming
            if self.strict:
                raise ExpressionProtocolError("unlabelled text or invalid expression opener")
            self._pending = pending[close + 1 :]  # a stray tag is never spoken
            return True
        if self.strict:
            raise ExpressionProtocolError("unlabelled text or invalid expression opener")
        run = _plain_run(pending)
        words, self._pending = pending[:run], pending[run:]
        if self.praise_allowed:
            self._words(words, out)
        return True

    def _in_span(self, out: list[str]) -> bool:
        following = _next_tag(self._pending)
        if following is None:
            return False
        at, tag = following
        expected = _SPEECH_CLOSE if self._channel == _SPEECH_OPEN else _PRAISE_CLOSE
        if tag != expected and self.strict:
            raise ExpressionProtocolError("nested or mismatched expression tag")
        content = self._pending[:at]
        # A mismatched tag ends the span where it stands and is then read between spans,
        # so a nested <praise> is still gated as praise.
        self._pending = self._pending[at + len(tag) :] if tag == expected else self._pending[at:]
        self._span(content, out)
        self._channel = ""
        return True

    # -- output --------------------------------------------------------------

    def _span(self, content: str, out: list[str]) -> None:
        keep = self._channel == _SPEECH_OPEN or self.praise_allowed
        self._plain = False
        if keep and content.strip():
            self._emit(content, out, plain=False)

    def _words(self, words: str, out: list[str]) -> None:
        if words:
            self._emit(words, out, plain=True)

    def _emit(self, content: str, out: list[str], *, plain: bool) -> None:
        continues = plain and self._plain
        if (
            self._emitted and not continues and not self._ends_with_space
            and not content[:1].isspace()
        ):
            out.append(" ")
        out.append(content)
        self._emitted = True
        self._plain = plain
        self._ends_with_space = content[-1:].isspace()
        scanner = MarkerScanner(speak_notes=False)
        visible, _markers = scanner.feed(content)
        self._audible = self._audible or bool((visible + scanner.flush()).strip())


def expression_text(text: str, *, praise_allowed: bool, lenient: bool = False) -> str:
    """Decode a whole expression through the same gate used by the live stream."""
    gate = ExpressionGate(praise_allowed=praise_allowed, lenient=lenient)
    return gate.feed(text) + gate.flush()


__all__ = [
    "SPAN_TAGS", "ExpressionGate", "ExpressionProtocolError", "expression_praise_allowed",
    "expression_text",
]
