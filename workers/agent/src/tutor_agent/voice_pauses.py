"""A beat of silence before a question, where a lesson moves to a new part, and before the
words about an example the tutor has just put up.

The voice has no pause control, and sentences played back to back sound rushed (TCY, 1 Oct
2026: "more natural pauses between sections"; "rushes through"). The lesson knows where a
pause belongs: before the question it hands over on, before the first point of a new part,
and before the sentence after an example of the tutor's own, which is drawn once the words
before it are heard (``canvas.showLeadMs``). It names the sentence here as the words stream
past; the voice, which meets the same sentence a moment later, asks whether it is owed a
pause and plays silence first.

The voice's pace follows the moment the tutor speaks in (owner, 12 Nov 2026: energetic at
the start, calm during questions and deeper explanation). The lesson tells the voice the
tone of the turn it is speaking (``VoicePauses.set_tone``, from ``LiveLesson._voice``); the
voice takes the silence after each sentence and the length of these pauses from that tone's
``speechOut.paceByTone`` entry (``pace``). Before any turn has a tone, while the greeting is
said, the moment is ``OPENING``.

One process serves one session, so one list is enough. The two sides see slightly different
text (the voice's has no markers), so a sentence is known by its first few plain words, and
a sentence that cannot be matched simply gets no pause.
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Mapping
from typing import Any, NamedTuple

from tutor_agent.config import PROVIDERS

_PAUSE = PROVIDERS["speechOut"]["pause"]
_MARKER = re.compile(r"\[\[[^\]]*\]\]")
_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")
#: The moment before any turn has a tone: the greeting (``speechOut.paceByTone.opening``).
OPENING = "opening"


class Pace(NamedTuple):
    """The silences of one moment: after each sentence (``gap_ms``), and before a question
    or a new part's first point (``pause_ms``)."""

    gap_ms: int
    pause_ms: int


def pace(config: Mapping[str, Any], moment: str) -> Pace:
    """The pace of ``moment`` (a tone, or ``OPENING``) in ``config`` (``speechOut``): its
    ``paceByTone`` entry, else the voice's own ``sentenceGapMs`` and ``pause.ms``."""
    own = (config.get("paceByTone") or {}).get(moment) or {}
    return Pace(
        gap_ms=int(own.get("sentenceGapMs", config.get("sentenceGapMs", 0))),
        pause_ms=int(own.get("pauseMs", (config.get("pause") or {}).get("ms", 0))),
    )


def description(config: Mapping[str, Any], moment: str) -> str:
    """The voice's description in ``moment``: ``description``, or, when
    ``descriptionsByMoment`` is enabled, its energetic one for the greeting and the tones
    it lists and its calm one for every other turn."""
    by = config.get("descriptionsByMoment") or {}
    if not by.get("enabled"):
        return str(config["description"])
    return str(by["energetic"] if moment in by.get("energeticTones", ()) else by["calm"])


def sentence_key(text: str) -> str:
    """The first few plain words of a sentence: what both sides can agree it is."""
    words = _WORD.findall(_MARKER.sub(" ", text).casefold().replace("’", "'"))
    return " ".join(words[: int(_PAUSE["keyWords"])])


class VoicePauses:
    def __init__(self) -> None:
        #: ``(key, when it was asked for, its length in ms or None for the voice's own)``.
        self._owed: deque[tuple[str, float, int | None]] = deque(
            maxlen=int(_PAUSE["maxPending"])
        )
        #: The tone of the turn being spoken; None before any turn has one.
        self.tone: str | None = None

    def set_tone(self, tone: str) -> None:
        """The lesson speaks its turn in ``tone`` (``LiveLesson._voice``): the voice's pace
        follows it from its next sentence."""
        self.tone = tone

    def moment(self) -> str:
        """The moment the voice speaks in: the turn's tone, or ``OPENING`` before any."""
        return self.tone or OPENING

    def before(self, sentence: str, ms: int | None = None) -> None:
        """The voice should pause before it says ``sentence``: ``ms`` of silence (the lead
        before the words about something shown first), or the voice's own pause when
        None (a question, a new part)."""
        key = sentence_key(sentence)
        if len(key.split()) >= int(_PAUSE["minKeyWords"]):
            self._owed.append((key, time.monotonic(), ms))

    def take(self, spoken: str, default: int = int(_PAUSE["ms"])) -> int:
        """The silence in ms ``spoken`` (what the voice is about to say) is owed, 0 for none;
        taken once. ``default`` is the voice's own pause."""
        now = time.monotonic()
        fresh = [
            entry for entry in self._owed if now - entry[1] <= float(_PAUSE["expireSeconds"])
        ]
        said = " ".join(_WORD.findall(spoken.casefold().replace("’", "'")))
        owed = next((entry for entry in fresh if entry[0] in said), None)
        self._owed.clear()
        self._owed.extend(entry for entry in fresh if entry is not owed)
        if owed is None:
            return 0
        return owed[2] if owed[2] is not None else default

    def clear(self) -> None:
        """No pause is owed any more (the tone stays: it is the session's)."""
        self._owed.clear()


#: The session's pauses: the lesson writes, the voice reads.
PAUSES = VoicePauses()
