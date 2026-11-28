"""The moment a tutor turn is spoken in: a locked name, proposed by the model, kept by code.

The names, and every rule below, live in ``limits.json`` (``session.providers.speechOut.tones``).
A beat listed in ``byBeat`` takes the tone configured for it. Every other turn opens with a
``TONE: <name>`` header line from the model, because only the model can hear the moment (a big
reveal, a joke, nerves, rudeness); code keeps the proposal only when the situation allows it,
exactly as the praise gate treats "Great job". The header is never spoken. The tone sets the
voice's pace, the silence after each sentence and before a question
(``speechOut.paceByTone``, ``voice_pauses``), and goes to the log and the dev trace; the
voice's description stays one for the whole lesson, because a description that changed per
turn drifted the accent (TCY demo feedback), unless ``descriptionsByMoment`` is enabled.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from tutor_agent.expression import SPAN_TAGS
from tutor_agent.limits import SESSION

TONES = SESSION["providers"]["speechOut"]["tones"]
TONE_PREFIX = "TONE:"
#: The other header lines a turn may open with (see ``prompts``). Code reads them in any
#: order, since a model that writes TONE before INTENT must not leak INTENT into speech.
INTENT_PREFIX = "INTENT:"
VERDICT_PREFIX = "VERDICT:"
#: The protocol's header names. Each one in a turn's opening block is read and never
#: spoken, whether or not the beat asked for it: a teaching turn that opens "INTENT: teach"
#: and "VERDICT: none" says neither (live, 3 Nov 2026, Claude: "ach VERDICT: none TONE:
#: cheerful" was spoken).
HEADER_PREFIXES = (INTENT_PREFIX, VERDICT_PREFIX, TONE_PREFIX)

#: The ring (``*word*``) and highlighter (``=word=``) marks the tutor may write inside a
#: note; outside one they are markup that would otherwise be read aloud.
_STRAY_RING = re.compile(r"\*([^*\n\[\]]{1,40})\*")
_STRAY_LIT = re.compile(r"=([^=\n\[\]]{1,40})=")
_MARKER_SPAN = re.compile(r"\[\[[^\]]*\]\]")


def without_stray_marks(text: str) -> str:
    """``text`` with ring and highlighter marks outside ``[[...]]`` reduced to their words:
    the mark belongs to the board, the words to the voice."""
    out: list[str] = []
    at = 0
    for marker in _MARKER_SPAN.finditer(text):
        out.append(_STRAY_LIT.sub(r"\1", _STRAY_RING.sub(r"\1", text[at : marker.start()])))
        out.append(marker.group(0))
        at = marker.end()
    out.append(_STRAY_LIT.sub(r"\1", _STRAY_RING.sub(r"\1", text[at:])))
    return "".join(out)


#: An intent whose header names a second word: the part a goto or next goes to, what an
#: again covers ("again all"), or "dont know" written with a space.
_TARGET_INTENTS = ("goto", "next", "again", "dont")


#: Expression syntax glued to a header's value ("TONE: cheerful<speech>Hi"): the value ends
#: there and the syntax is the turn's, never part of the value.
_GLUED_SYNTAX = re.compile(r"<|\[\[")


def header_value(prefix: str, line: str) -> tuple[str, str]:
    """``(value, speech)`` of one header line. A header's value is one word (a tone, a
    verdict, an intent), or two for an intent that names a part; it is lower-cased with
    its punctuation dropped. Whatever else the model wrote on that line is speech: a turn
    that opens "TONE: calm Hello there" says "Hello there"."""
    after = line.split(":", 1)[1]
    glued = _GLUED_SYNTAX.search(after)
    words = (after[: glued.start()] if glued else after).split()
    keep = 1
    if prefix == INTENT_PREFIX and words and words[0].strip(".,;").lower() in _TARGET_INTENTS:
        keep = 2
    value = " ".join(w.strip(".,;") for w in words[:keep]).lower()
    syntax = after[glued.start() :].split() if glued else []
    return value, " ".join(words[keep:] + syntax)


def header_at(line: str) -> str | None:
    """The protocol header ``line`` opens with (``HEADER_PREFIXES``), if any."""
    upper = line.strip().upper()
    return next((p for p in HEADER_PREFIXES if upper.startswith(p)), None)


#: One piece of silent syntax a turn's opening block may hold around its header lines: a
#: complete ``[[...]]`` marker, or a span tag of the expression channel.
_SILENT = r"\[\[[^\]]*\]\]|" + "|".join(re.escape(tag) for tag in SPAN_TAGS)
#: Silent syntax (and the whitespace around it) a turn opens with.
_LEAD_MARKERS = re.compile(rf"^(?:\s*(?:{_SILENT}))+\s*")
_OPEN_TAGS = tuple(tag for tag in SPAN_TAGS if not tag.startswith("</"))


def _joined(pieces: list[str], sep: str) -> str:
    """``pieces`` joined by ``sep``, with nothing put between a span's opening tag and the
    words it holds."""
    out = ""
    for piece in pieces:
        if out and not out.endswith(_OPEN_TAGS):
            out += sep
        out += piece
    return out


def past_markers(text: str) -> tuple[str, str]:
    """``(markers, rest)``: the silent syntax ``text`` opens with, before any header line
    (``[[...]]`` markers, the expression channel's span tags), and what follows it. A
    model that writes ``[[knows: none]]`` or ``<speech>`` first still opens with its
    headers after it (live, 18 Oct 2026: "TONE: cheerful" was spoken); the markers are
    content, kept for the board, and the tags kept for the expression gate, never read as
    speech."""
    match = _LEAD_MARKERS.match(text)
    if match is None:
        return "", text.lstrip()
    return _joined(re.findall(_SILENT, match.group(0)), " "), text[match.end() :]


def syntax_streaming(text: str) -> bool:
    """Whether ``text`` opens with a marker or a span tag whose end has not streamed yet:
    the header lines may still follow it."""
    if text.startswith("[[") and "]]" not in text:
        return True
    return bool(text) and any(tag.startswith(text) and tag != text for tag in SPAN_TAGS)


def header_fragment(text: str) -> bool:
    """Whether ``text``, past the silent syntax it opens with, is nothing but the start of
    a header name ("TON", "INTENT"): a header line the stream ended inside. It is never
    speech."""
    head = past_markers(text)[1]
    return (
        bool(head) and head == head.rstrip() and "\n" not in head
        and any(p.startswith(head.upper()) for p in HEADER_PREFIXES)
    )


def _read_line(prefix: str, line: str, found: dict[str, str], spoken: list[str]) -> None:
    """Read the header ``line`` opens with into ``found``, where a name's first value
    counts. A header written after it on the same line, past any silent syntax, is read
    too; the words left on the line are speech, kept in ``spoken``."""
    while True:
        value, tail = header_value(prefix, line)
        found.setdefault(prefix, value)
        silent, after = past_markers(tail)
        following = header_at(after)
        if following is None:
            if tail:
                spoken.append(tail)
            return
        if silent:
            spoken.append(silent)
        prefix, line = following, after


def split_headers(text: str) -> tuple[dict[str, str], str]:
    """``({prefix: value}, speech)``: the header lines a turn opens with, read as
    ``opening_headers`` reads them, and the rest of the turn with no header line in it
    anywhere (``LateHeaders``): a header block written again further on is never speech,
    and its values never replace the opening block's."""
    found, speech = opening_headers(text)
    return found, without_late_headers(speech)


def opening_headers(text: str) -> tuple[dict[str, str], str]:
    """``({prefix: value}, speech)``: the header lines a turn opens with, whatever their
    order, and everything else, as written. Every header of the protocol in that opening
    block is read and none is spoken: one the beat did not ask for, one written twice (the
    first value counts), one after a marker or a span tag, two on one line, or one the
    stream ended inside. Only the opening block is read for its values; "the right tone:
    polite" inside a sentence is speech, and so are words the model put after a header's
    value on its own line. Markers and span tags around the headers stay, in their place."""
    found: dict[str, str] = {}
    spoken: list[str] = []
    lead, rest = past_markers(text)
    while rest:
        line, newline, after = rest.partition("\n")
        prefix = header_at(line)
        if prefix is None:
            break
        _read_line(prefix, line, found, spoken)
        rest = after.lstrip() if newline else ""
        silent, past = past_markers(rest)
        if silent and header_at(past) is not None:
            spoken.append(silent)
            rest = past
    if found and header_fragment(rest):
        rest = past_markers(rest)[0]
    body = _joined([piece for piece in (*spoken, rest.strip()) if piece], "\n")
    return found, _joined([piece for piece in (lead, body) if piece], " ")


#: A header name further on in a turn, in the protocol's own spelling: past the opening
#: block a capitalised "Tone:" opening a sentence is speech, the protocol's "TONE:" never.
_LATE_NAME = re.compile("|".join(re.escape(prefix) for prefix in HEADER_PREFIXES))
#: One word of a header's value: it ends at whitespace or at expression syntax.
_VALUE_WORD = re.compile(r"[ \t]*([^\s<\[]*)")
#: What may close a sentence after its full stop ('he said "stop." TONE: calm').
_CLOSERS = "\"')\u201d\u2019"
#: The shortest end of a stream read as a header name cut off ("TO" of "TONE:"): one
#: capital letter is a word ("I"), two are not.
_FRAGMENT_CHARS = 2


def _at_boundary(text: str, at: int) -> bool:
    """Whether ``text[at:]`` starts where a header line could: the start of the text, a
    line, a sentence (after its full stop, question or exclamation mark) or a span (after
    a span tag), with whitespace and complete ``[[...]]`` markers passed over."""
    end = at
    while True:
        while end > 0 and text[end - 1].isspace():
            if text[end - 1] == "\n":
                return True
            end -= 1
        before = text[:end]
        if not before or before.endswith(SPAN_TAGS):
            return True
        if before.endswith("]]") and (opened := before.rfind("[[")) >= 0:
            end = opened
            continue
        closed = before.rstrip(_CLOSERS)
        return bool(closed) and closed[-1] in ".!?"


def _value_end(text: str, name: re.Match[str], final: bool) -> tuple[int, str] | None:
    """``(end, value)`` of the header named at ``name``: its value is one word, two for an
    intent that names a part, as ``header_value`` reads it, and the spaces after it go with
    it. None while the value may still be streaming."""
    at, words, keep = name.end(), [], 1
    while len(words) < keep:
        word = _VALUE_WORD.match(text, at)
        assert word is not None  # the pattern matches the empty string
        if word.end() == len(text) and not final:
            return None
        if not word.group(1):
            break
        words.append(word.group(1))
        at = word.end()
        if (
            name.group(0) == INTENT_PREFIX and len(words) == 1
            and words[0].strip(".,;").lower() in _TARGET_INTENTS
        ):
            keep = 2
    while at < len(text) and text[at] in " \t":
        at += 1
    return at, " ".join(w.strip(".,;") for w in words).lower()


def _cut_name(text: str, start: int) -> int:
    """Where a header name the text ends inside ("...the next part. TON") begins, at a
    boundary at or after ``start``; ``len(text)`` when it ends inside none."""
    longest = max(len(prefix) for prefix in HEADER_PREFIXES)
    for size in range(min(longest, len(text) - start), 0, -1):
        at = len(text) - size
        tail = text[at:]
        if any(p.startswith(tail) and p != tail for p in HEADER_PREFIXES) and _at_boundary(
            text, at
        ):
            return at
    return len(text)


class LateHeaders:
    """The rest of a turn, after its opening header block, with no header line in it.

    A model can write a second header block partway through a generation (live, 3 Nov
    2026, Claude: a correct answer's feedback ran on into the next part as "...Let's move
    on to the next part. TONE: cheerful Fluency means keeping the sentence moving.", and
    the learner heard it). A protocol header (``HEADER_PREFIXES``, as the protocol spells
    it) that starts a line, a sentence or a span is dropped with its value, wherever the
    chunks break; the words after the value on its line are speech. The opening block's
    values stand: a later one is passed to ``on_header`` for the log and changes nothing.
    """

    def __init__(self, on_header: Callable[[str, str], None] | None = None) -> None:
        self._on_header = on_header
        #: What was released, for the boundary before what comes next.
        self._released = ""
        self._pending = ""

    def feed(self, text: str) -> str:
        self._pending += text
        return self._release(final=False)

    def flush(self) -> str:
        """The end of the generation: a value cut off is still a value, and a header name
        cut off is dropped."""
        return self._release(final=True)

    def _release(self, *, final: bool) -> str:
        text = self._released + self._pending
        at = len(self._released)
        out: list[str] = []
        hold = None
        for name in _LATE_NAME.finditer(text, at):
            if name.start() < at or not _at_boundary(text, name.start()):
                continue
            ended = _value_end(text, name, final)
            out.append(text[at : name.start()])
            if ended is None:
                hold = name.start()
                break
            at, value = ended
            if self._on_header is not None:
                self._on_header(name.group(0), value)
        if hold is None:
            cut = _cut_name(text, at)
            if final:
                out.append(text[at:cut] if len(text) - cut >= _FRAGMENT_CHARS else text[at:])
                hold = len(text)
            else:
                out.append(text[at:cut])
                hold = cut
        released = "".join(out)
        self._released += released
        self._pending = text[hold:]
        return released


def without_late_headers(text: str) -> str:
    """``text`` with no header line after its opening block (``LateHeaders``)."""
    late = LateHeaders()
    return late.feed(text) + late.flush()


def drop_header(text: str, prefix: str) -> str:
    """``text`` without the ``prefix`` line of its opening header block; words the model
    put after that header's value stay, as speech. Other header lines are untouched."""
    out: list[str] = []
    lead, rest = past_markers(text)
    if lead:
        out.append(lead)
    seen: set[str] = set()
    while rest:
        line, newline, after = rest.partition("\n")
        found = header_at(line)
        if found is None or found in seen:
            break
        seen.add(found)
        if found == prefix:
            _value, tail = header_value(found, line)
            if tail:
                out.append(tail)
        else:
            out.append(line)
        rest = after if newline else ""
    return "\n".join([*out, rest]).strip("\n")


#: The situation key in ``allowed`` for a learner-facing turn that carries no verdict.
UNGRADED = "reply"
#: Beats whose turn opens with a TONE line: every beat of a lesson, so the voice can follow
#: the moment (excited for a new part, empathetic for nerves), not only the answers.
TONE_BEATS = (
    "teach", "ack", "respond", "grade", "reply", "recap", "ask", "reask", "probe",
    "clarify", "quiz", "place", "assess", "assess_grade", "opener", "warmup",
)


def tone_names() -> tuple[str, ...]:
    return tuple(TONES["presets"])


def default_tone(situation: str = UNGRADED) -> str:
    """What code speaks in when the model proposes nothing usable."""
    allowed = TONES["allowed"].get(situation)
    return allowed[0] if allowed else TONES["default"]


def tone_guide() -> str:
    """The tone list as the tutor prompt states it."""
    return "; ".join(f"{name} = {preset['when']}" for name, preset in TONES["presets"].items())


def parse_tone(text: str) -> tuple[str | None, str]:
    """``(tone, speech)``: the header lines are removed, the TONE name read even when it is
    unknown (then None)."""
    found, speech = split_headers(text)
    name = found.get(TONE_PREFIX)
    return (name if name in TONES["presets"] else None), speech


def choose_tone(kind: str, verdict: str | None, proposed: str | None) -> str:
    """The tone that counts for a beat of ``kind``; ``verdict`` is code's, never the model's."""
    fixed = TONES["byBeat"].get(kind)
    if fixed is not None:
        return fixed
    allowed = TONES["allowed"]
    situation = verdict if verdict in allowed else kind if kind in allowed else UNGRADED
    if proposed in TONES["allowed"][situation]:
        return proposed  # type: ignore[return-value]
    return default_tone(situation)


def could_be_header(text: str, prefix: str) -> bool:
    """Whether streamed ``text`` is, or may still grow into, a ``prefix`` header line;
    markers before it are skipped, as ``split_headers`` skips them."""
    head = past_markers(text)[1].upper()
    return head.startswith(prefix) or prefix.startswith(head)
