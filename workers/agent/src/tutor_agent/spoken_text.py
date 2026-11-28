"""Deterministic policy for text that is about to be spoken.

The policy deliberately operates at the speech boundary rather than trying to
teach every upstream producer how a TTS engine pronounces compact notation.
It is idempotent, so applying it a second time to the same text changes nothing.
It changes the form of what is said (a figure as words, an emphasis mark as its
word, a symbol as its word or as nothing) and never the words: no sentence is dropped or
rewritten for its wording.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import AsyncGenerator, AsyncIterable, Callable
from dataclasses import dataclass

from tutor_agent.limits import SESSION

_ONES = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_ORDINALS = {
    1: "first",
    2: "second",
    3: "third",
    4: "fourth",
    5: "fifth",
    6: "sixth",
    7: "seventh",
    8: "eighth",
    9: "ninth",
    10: "tenth",
    11: "eleventh",
    12: "twelfth",
    13: "thirteenth",
    14: "fourteenth",
    15: "fifteenth",
    16: "sixteenth",
    17: "seventeenth",
    18: "eighteenth",
    19: "nineteenth",
    20: "twentieth",
    30: "thirtieth",
    40: "fortieth",
    50: "fiftieth",
    60: "sixtieth",
    70: "seventieth",
    80: "eightieth",
    90: "ninetieth",
}
#: Where the synthesiser may start, Devanagari danda included: a Hindi or Hinglish turn
#: ends its sentences with "।", and a boundary set that only knows "." made the whole
#: reply one unflushable buffer. A sentence end always; a clause end only once the buffer
#: has passed the voice's minimum, below which flushing buys nothing.
_SENTENCE_FLUSH = re.compile(r"[.!?।॥](?:\s+|$)")
_CLAUSE_FLUSH = re.compile(r"[,;:–—](?:\s+|$)")
_MIN_FLUSH_CHARS = int(SESSION["providers"]["speechOut"]["minFlushChars"])
#: The emphasis marks that belong inside a board note (``*word*`` rings it, ``=word=``
#: highlights it): outside one they are ink, not speech, and only the word is said.
_EMPHASIS = re.compile(r"(?<![A-Za-z0-9])[*=]([^*=\n]{1,60})[*=](?![A-Za-z0-9])")


#: The Unicode categories of a symbol: maths (``→``, ``+``, ``=``, ``|``), other (``✓``,
#: ``°``) and modifier (``^``). A currency sign is the numbers' own (``₹30``).
_SYMBOL_CATEGORIES = ("Sm", "So", "Sk")
#: An arrow typed as two characters, read as the arrow it stands for.
_TYPED_ARROW = re.compile(r"\s*(?:->|=>)\s*")
#: In English, the notation a teacher reads off a board as a word: an arrow as "to"
#: ("Complex visual → clear description"), a sum as "plus". Any other symbol, and every
#: symbol in another language, is said as nothing: the voice is never handed a sign to
#: guess a sound for (live, 5 Nov 2026: "memorised → Content 0" reached it).
_ENGLISH_SYMBOLS = {
    **dict.fromkeys("→⇒⟶⟹➔➜➝↦", "to"),
    "+": "plus",
    "=": "equals",
    "×": "times",
    "≈": "about",
    "≥": "at least",
    "≤": "at most",
    "°": "degrees",
}


def spoken_symbols(text: str, *, english: bool = True) -> str:
    """``text`` with every symbol the voice cannot say as its word (English) or as nothing:
    the spoken form of a sign, never a word of the tutor's changed."""
    text = _TYPED_ARROW.sub(" → ", text)
    out: list[str] = []
    for char in text:
        if unicodedata.category(char) not in _SYMBOL_CATEGORIES:
            out.append(char)
            continue
        word = _ENGLISH_SYMBOLS.get(char) if english else None
        out.append(f" {word} " if word else " ")
    return "".join(out)


def _cardinal(value: int) -> str:
    if value < 0:
        return f"minus {_cardinal(-value)}"
    if value < 20:
        return _ONES[value]
    if value < 100:
        tens, remainder = divmod(value, 10)
        return _TENS[tens] + (f"-{_ONES[remainder]}" if remainder else "")
    if value < 1_000:
        hundreds, remainder = divmod(value, 100)
        return f"{_ONES[hundreds]} hundred" + (f" {_cardinal(remainder)}" if remainder else "")
    for scale, name in ((1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand")):
        if value >= scale:
            leading, remainder = divmod(value, scale)
            suffix = f" {_cardinal(remainder)}" if remainder else ""
            return f"{_cardinal(leading)} {name}{suffix}"
    return " ".join(_ONES[int(digit)] for digit in str(value))


def _ordinal(value: int) -> str:
    if value in _ORDINALS:
        return _ORDINALS[value]
    if value < 100:
        tens, remainder = divmod(value, 10)
        return f"{_TENS[tens]}-{_ORDINALS[remainder]}"
    if value < 1_000:
        hundreds, remainder = divmod(value, 100)
        if not remainder:
            return f"{_ONES[hundreds]} hundredth"
        return f"{_ONES[hundreds]} hundred {_ordinal(remainder)}"
    for scale, name in ((1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand")):
        if value >= scale:
            leading, remainder = divmod(value, scale)
            if not remainder:
                return f"{_cardinal(leading)} {name}th"
            return f"{_cardinal(leading)} {name} {_ordinal(remainder)}"
    return f"{_cardinal(value)}th"


def _normalize_english_numbers(text: str) -> str:
    # Specific semantic forms must run before the generic integer conversion.
    text = re.sub(
        r"(?<![\w.])(\d+)\s*(?:-?s|secs?\.?|seconds?)\b",
        lambda match: f"{_cardinal(int(match.group(1)))} seconds",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<![\w.])([₹$£€])\s*(\d+)(?=$|[\s,;:!?]|\.(?:\s|$))",
        lambda match: (
            f"{_cardinal(int(match.group(2)))} "
            + {"₹": "rupees", "$": "dollars", "£": "pounds", "€": "euros"}[match.group(1)]
        ),
        text,
    )
    text = re.sub(
        r"(?<![\w.])(\d+)\s*%",
        lambda match: f"{_cardinal(int(match.group(1)))} percent",
        text,
    )
    text = re.sub(
        r"(?<![\w.])(\d+)\.(\d+)(?![\w.])",
        lambda match: (
            f"{_cardinal(int(match.group(1)))} point "
            + " ".join(_ONES[int(digit)] for digit in match.group(2))
        ),
        text,
    )
    text = re.sub(
        r"(?<![\w.])(\d+)\s*[-–—]\s*(\d+)(?=$|[\s,;:!?]|\.(?:\s|$))",
        lambda match: f"{_cardinal(int(match.group(1)))} to {_cardinal(int(match.group(2)))}",
        text,
    )
    text = re.sub(
        r"(?<![\w.])(\d+)(?:st|nd|rd|th)\b",
        lambda match: _ordinal(int(match.group(1))),
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"(?<![\w.])\d+(?!\w)(?!\.\d)",
        lambda match: _cardinal(int(match.group(0))),
        text,
    )


def plain_words(text: str) -> str:
    """``text`` with its emphasis marks reduced to their words and its whitespace single.

    Shared by the voice and the transcript ON PURPOSE. The two paths fork inside
    livekit-agents — ``tts_text_transforms`` rewrites what is spoken and leaves the
    transcript alone — so a change applied to only one of them makes a subtitle that
    differs from what the learner hears. Both call this, so both carry the same words.
    """
    return re.sub(r"\s+", " ", _EMPHASIS.sub(r"\1", text)).strip()


@dataclass(frozen=True, slots=True)
class SpokenTextPolicy:
    """Normalize one utterance for speech: marks as words, symbols as words (English) or as
    nothing, figures as words (English)."""

    locale: str = "en"

    def apply(self, text: str) -> str:
        english = self.locale.lower().startswith("en")
        filtered = spoken_symbols(plain_words(text), english=english)
        if english:
            filtered = _normalize_english_numbers(filtered)
        return re.sub(r"\s+", " ", filtered).strip()


#: A piece that ends where a sentence does: its last mark, then nothing but space.
_ENDS_SENTENCE = re.compile(r"[.!?।॥]\s*$")


def ends_sentence(text: str) -> bool:
    """Whether ``text`` ends where a sentence does: a full stop, a question or exclamation
    mark or a danda, then nothing but space. It is where the caption path cuts the voice's
    text (``_flush_boundary``), and the lesson releases a turn a whole sentence at a time
    (``LiveLesson.stream``), so a piece of the voice's text that ends so is a sentence the
    lesson released whole."""
    return _ENDS_SENTENCE.search(text) is not None


async def markdown_as_released(text: AsyncIterable[str]) -> AsyncGenerator[str, None]:
    """LiveKit's markdown filter (``filter_markdown``) over each piece of a turn whole, passed
    on the moment it arrives.

    The lesson releases a turn a whole sentence at a time (``LiveLesson.stream``) and a
    scripted line comes whole, so no markdown runs from one piece into the next. Over the
    whole stream, the filter keeps back the end of every piece until the next begins (its
    last split character, the sentence's own full stop) and, past a board marker's ``[[``,
    which it reads as a link still open, everything to the end of the turn: the voice would
    be handed a sentence only once the next was written, or the turn was over."""
    from livekit.agents.voice.transcription.filters import filter_markdown

    async def whole(piece: str) -> AsyncGenerator[str, None]:
        yield piece

    async for chunk in text:
        filtered = "".join([part async for part in filter_markdown(whole(str(chunk)))])
        if filtered:
            yield filtered


def _flush_boundary(buffer: str) -> int:
    """Where to cut ``buffer`` so the synthesiser can start, or 0 to keep waiting.

    A sentence end always flushes. A clause end flushes too, but only once the
    buffer is worth synthesising: below ``speechOut.minFlushChars`` a request to the
    voice costs a round trip and saves no time.
    Waiting for a full stop was the reason the first clause of every reply sat in
    this buffer while the learner heard nothing.
    """
    sentence = list(_SENTENCE_FLUSH.finditer(buffer))
    if sentence:
        return sentence[-1].end()
    clause = [match for match in _CLAUSE_FLUSH.finditer(buffer) if match.end() >= _MIN_FLUSH_CHARS]
    return clause[-1].end() if clause else 0


def _sentence_stream(
    text: AsyncIterable[str], transform: Callable[[str], str]
) -> AsyncGenerator[str, None]:
    """Apply ``transform`` to streamed model text at flushable boundaries.

    Buffering only the incomplete tail keeps compact notation split across model
    deltas correct without waiting for the entire tutor response.

    ``transform`` trims each piece, so the whitespace BETWEEN pieces is kept here. A
    model delta very often ends exactly on the full stop (``"."`` then ``" I"``): the
    flush happens at the end of the buffer, the space arrives with the next piece and
    is trimmed away, and the voice heard "claude.I am" as one word.
    """

    async def generate() -> AsyncGenerator[str, None]:
        buffer = ""
        yielded = False
        ended_with_space = False
        # Whitespace in the model's text since the last character we passed on.
        gap = False

        def joined(ready: str, out: str, *, last: bool) -> str:
            nonlocal yielded, ended_with_space, gap
            lead = " " if yielded and not ended_with_space and (gap or ready[:1].isspace()) else ""
            tail = " " if not last and ready[-1:].isspace() else ""
            yielded, ended_with_space, gap = True, bool(tail), False
            return lead + out + tail

        async for chunk in text:
            buffer += str(chunk)
            boundary = _flush_boundary(buffer)
            if not boundary:
                continue
            ready, buffer = buffer[:boundary], buffer[boundary:]
            out = transform(ready)
            if out:
                yield joined(ready, out, last=False)
            elif ready:
                # A piece that was only whitespace still stood between its neighbours.
                gap = True
        out = transform(buffer)
        if out:
            yield joined(buffer, out, last=True)

    return generate()


def spoken_text_stream(
    text: AsyncIterable[str], *, locale: str = "en"
) -> AsyncGenerator[str, None]:
    """What the voice says: every sentence the model wrote, numbers spoken as words."""
    return _sentence_stream(text, SpokenTextPolicy(locale=locale).apply)


def caption_stream(text: AsyncIterable[str]) -> AsyncGenerator[str, None]:
    """What the subtitle shows: the sentences the model wrote, markers intact.

    Deliberately NOT the full spoken policy. Digits belong in a subtitle — the
    learner reads "55 seconds" and hears "fifty-five seconds", and both are right.
    Only the words have to match, and ``plain_words`` is what both paths share.

    It is also the text the session hands the voice: the voice measures each sentence
    and returns it, written as here, as the timed transcript the captions are paced by,
    and says the figures as words itself (``rumik_tts.TTS.voice_text``).

    Assumes plain ``str`` chunks; ``caption_chunks`` keeps timed ones away from it.
    """
    return _sentence_stream(text, plain_words)


async def caption_chunks(text: AsyncIterable[str]) -> AsyncGenerator[str, None]:
    """The transcript of one turn as the caption path takes it. The voice's timed sentences
    (a ``str`` subclass carrying their times) pass through untouched, since rewriting them
    would drop the times; the model's own text, which arrives instead when the voice
    returned none, is captioned by ``caption_stream``."""
    chunks = aiter(text)
    first = await anext(chunks, None)
    if first is None:
        return
    if type(first) is not str:
        yield first
        async for chunk in chunks:
            yield chunk
        return

    async def model_text() -> AsyncGenerator[str, None]:
        yield first
        async for chunk in chunks:
            yield chunk

    async for chunk in caption_stream(model_text()):
        yield chunk


__all__ = [
    "SpokenTextPolicy",
    "caption_chunks",
    "caption_stream",
    "ends_sentence",
    "markdown_as_released",
    "plain_words",
    "spoken_symbols",
    "spoken_text_stream",
]
