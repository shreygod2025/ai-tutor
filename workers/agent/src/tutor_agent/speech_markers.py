"""Keep silent board instructions out of speech timing, scoped to one synthesis.

The TTS stream records each marker's position in the spoken text. Its timed word
objects carry that timeline to transcription_node. Only the synchronized caption
sink consumes it, so a speculative/cancelled generation cannot draw on the board.

The voice measures where each sentence sits in the turn's audio (``plugins/rumik_tts``)
and says so on the same timed objects (``Sentence``). The timeline keeps them, so a marker
knows which sentence it belongs to: when that sentence is heard and how long it runs. An
example of the tutor's own (``shows_first``) belongs to the words before it instead: it
goes up once they are heard, before the sentence about it.
"""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass

from tutor_agent.ink_markers import INK_WRITE, InkMarker, MarkerScanner
from tutor_agent.lesson.prompts import (
    ANSWER_TOKEN,
    EXAMPLE_TOKEN,
    FOLLOWUP_TOKEN,
    SUPPORT_TOKEN,
)


def shows_first(marker: InkMarker) -> bool:
    """Whether ``marker`` puts up something the tutor talks about once it is there: an
    example of its own, ``[[example: the example itself]]``. It is drawn once the words
    before it are heard, not held for the sentence after it, and written whole over
    ``canvas.showRevealMs``."""
    name, colon, value = (marker.text or "").strip().partition(":")
    return (
        marker.mode == INK_WRITE and bool(colon) and bool(value.strip())
        and name.strip().casefold() == EXAMPLE_TOKEN
    )


def aligned_word_spacing(previous: str, word: object) -> object:
    """Provider word batches can omit the space across sentence boundaries.

    Add that separator without turning a timed word into a plain string.
    Apostrophes, punctuation and hyphens remain attached to their words.
    """
    text = str(word)
    if not previous or not text or previous[-1].isspace() or not text[0].isalnum():
        return word
    from livekit.agents.types import TimedString

    if not isinstance(word, TimedString):
        return word
    return TimedString(
        " " + text, start_time=word.start_time, end_time=word.end_time,
        confidence=word.confidence, start_time_offset=word.start_time_offset,
        speaker_id=word.speaker_id,
    )


def letters(text: str) -> int:
    """The letters and digits in ``text``: what a marker's offset counts. TTS may normalize
    whitespace and punctuation; neither advances it."""
    return sum(char.isalnum() for char in text)


@dataclass
class Sentence:
    """One sentence of a synthesis as the voice measured it: where its letters sit in the
    spoken text (``letters_from``, the count before it) and where its audio sits in the
    turn's audio, in seconds from the turn's first sample, its pause included before it.

    The voice puts it on the timed text it returns: once before the sentence's audio, with
    its start, and once after, when ``end_s`` has been measured from the bytes it returned.
    Until then ``estimate_s`` is its length at the voice's measured pace, or None when the
    voice has not finished a sentence yet."""

    index: int
    letters_from: int
    letters: int
    start_s: float
    end_s: float | None = None
    estimate_s: float | None = None

    @property
    def measured(self) -> bool:
        return self.end_s is not None

    @property
    def length_s(self) -> float | None:
        if self.end_s is not None:
            return max(0.0, self.end_s - self.start_s)
        return self.estimate_s

    def holds(self, offset: int) -> bool:
        """Whether the letter at ``offset`` (the first one after a marker) is in it."""
        return self.letters_from <= offset < self.letters_from + self.letters

    def at(self, offset: int) -> tuple[float, float | None]:
        """When the letter at ``offset`` is spoken, in seconds of the turn's audio, and how
        long the sentence runs from there. A marker inside a sentence is placed by its
        share of the sentence's letters. With no length yet (neither measured nor
        estimated) the sentence's start stands for the place and the span is None."""
        share = (offset - self.letters_from) / self.letters if self.letters else 0.0
        share = min(1.0, max(0.0, share))
        length = self.length_s
        if length is None:
            return self.start_s, None
        return self.start_s + share * length, (1.0 - share) * length


#: Why a marker never fired (``SpeechMarkerTimeline.unheard``): the voice stopped before the
#: word after it, or the finished text has no word after it. A marker that fired on a word
#: released ahead of its sentence, and whose sentence the voice was stopped before, is held
#: and never drawn: ``cut before its sentence``.
UNHEARD_CUT = "cut"
UNHEARD_NO_FOLLOWING_WORD = "no following word"
UNHEARD_BEFORE_SENTENCE = "cut before its sentence"


@dataclass(frozen=True)
class _Pending:
    offset: int
    marker: InkMarker
    receipt: bool = False
    #: Shown before the words about it (``shows_first``): reached once the words before
    #: it are heard, at the very start of a turn with its first word.
    shown: bool = False


@dataclass(frozen=True)
class Unheard:
    """A marker still waiting when its synthesis was flushed, for the ``ink_unheard`` line."""

    marker: InkMarker
    offset: int
    reason: str


class SpeechMarkerTimeline:
    def __init__(self) -> None:
        self._scanner = MarkerScanner(speak_notes=False)
        self._spoken = 0
        self._spoken_text = ""
        self._audible = 0
        self._pending: list[_Pending] = []
        self._finished = False
        #: The sentences the voice has placed, by their index in the synthesis.
        self._sentences: dict[int, Sentence] = {}
        #: Where each marker that puts something on the board sits, in the order fed.
        self._ink_offsets: list[int] = []

    def _remember(self, marker: InkMarker) -> None:
        name, colon, value = (marker.text or "").strip().partition(":")
        name = name.strip().casefold()
        receipt = marker.mode == INK_WRITE and name in (
            FOLLOWUP_TOKEN, SUPPORT_TOKEN, ANSWER_TOKEN,
        )
        if receipt:
            if not self._spoken:
                return  # a receipt before any spoken words cannot attest delivery
            if name == FOLLOWUP_TOKEN:
                if not colon or not " ".join(value.split()):
                    return  # a follow-up receipt names the question it follows
                # The model names its question in its own words: a paraphrase of what it
                # just said still pairs the learner's answer with it. Its position after
                # the spoken words is what attests that the question was heard.
            elif colon:
                return  # supported/answered are bare delivery receipts
        if not receipt:
            self._ink_offsets.append(self._spoken)
        self._pending.append(_Pending(self._spoken, marker, receipt, shows_first(marker)))

    def feed(self, text: str) -> str:
        visible: list[str] = []
        # Markers and words can share a token. Scan at character boundaries to
        # retain their exact order even if a provider batches the whole sentence.
        for char in text:
            released, markers = self._scanner.feed(char)
            # A marker sits before what its own closing releases: nothing for a note, the
            # marked words for a pen mark, which is made as its first word is heard.
            for marker in markers:
                self._remember(marker)
            visible.append(released)
            self._spoken += letters(released)
            self._spoken_text += released
        return "".join(visible)

    def finish(self) -> str:
        tail = self._scanner.flush()
        self._spoken += letters(tail)
        self._spoken_text += tail
        self._finished = True
        return tail

    async def speech(self, text: AsyncIterable[str]) -> AsyncIterator[str]:
        async for chunk in text:
            if visible := self.feed(str(chunk)):
                yield visible
        if tail := self.finish():
            yield tail

    @property
    def audible(self) -> int:
        """Letters heard so far: what a marker's offset is measured against."""
        return self._audible

    @property
    def spoken(self) -> int:
        """Letters handed to the voice so far."""
        return self._spoken

    def reached(self, text: str) -> list[tuple[InkMarker, int]]:
        """``heard``, with each marker's letter offset in the spoken text."""
        self._audible += letters(text)
        ready: list[tuple[InkMarker, int]] = []
        waiting: list[_Pending] = []
        for pending in self._pending:
            # Ink is before its next audible word. A delivery receipt is after the
            # preceding words, including at the very end of a turn; it owes no next word.
            # Something shown first is after the preceding words too: it goes up before the
            # words about it, which wait for it (``voice_pauses``).
            if pending.receipt:
                reached = 0 < pending.offset <= self._audible
            elif pending.shown:
                reached = pending.offset <= self._audible
            else:
                reached = pending.offset < self._audible
            if reached:
                ready.append((pending.marker, pending.offset))
            else:
                waiting.append(pending)
        self._pending = waiting
        return ready

    def heard(self, text: str) -> list[InkMarker]:
        return [marker for marker, _offset in self.reached(text)]

    def place(self, record: object) -> None:
        """Keep the sentence a timed record from the voice carries (``tutor_sentence``). The
        voice updates the same object when it has measured the sentence's end."""
        sentence = getattr(record, "tutor_sentence", None)
        if isinstance(sentence, Sentence):
            self._sentences.setdefault(sentence.index, sentence)

    def sentence_of(self, offset: int) -> Sentence | None:
        """The sentence a marker at ``offset`` belongs to: the one that holds the first
        letter after it. None when the voice placed no such sentence (it returned no
        timings, or the marker ends the text)."""
        return next(
            (sentence for sentence in self._sentences.values() if sentence.holds(offset)), None
        )

    def window(self, sentence: Sentence, offset: int) -> float | None:
        """How long the words that a marker at ``offset`` in ``sentence`` writes with take,
        in seconds: from its place in the sentence to the place of the sentence's next
        marker, where the board's next ink is due, or to the sentence's end when it is the
        last. Markers at one place share that next place. None while the sentence has no
        length."""
        at, rest = sentence.at(offset)
        if rest is None:
            return None
        after = next((later for later in self._ink_offsets if later > offset), None)
        if after is None or not sentence.holds(after):
            return rest
        return max(0.0, sentence.at(after)[0] - at)

    def unheard(self) -> list[Unheard]:
        """The markers still waiting, and why: ``no following word`` when the finished
        text ends at the marker, ``cut`` when the voice stopped before reaching it. Reads
        only; nothing is drawn or discarded."""
        return [
            Unheard(
                pending.marker,
                pending.offset,
                UNHEARD_NO_FOLLOWING_WORD
                if self._finished and not (pending.receipt or pending.shown)
                and pending.offset >= self._spoken
                else UNHEARD_CUT,
            )
            for pending in self._pending
        ]
