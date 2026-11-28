"""Whose turn it is: when the learner has finished speaking.

A pause is not the end of a turn. A learner building an answer in a second language stops to
find a word, and a tutor that jumps in at every half-second pause teaches them to stop
trying. What the learner's words mean is the model's reading, never a word list (user
decision, 18 Oct 2026: in a lesson on articles the right answer is "a", "an" or "the",
and a word list held every right answer). The holds are physical:

- the recogniser still owes words it heard (``Hearing``): LiveKit ends a turn a set delay
  after its voice detector hears the learner stop, with the final transcripts that have
  arrived by then, and the final for the speech that just stopped can arrive later (live,
  4 Nov 2026, 30b8ffda: a 14.5 s segment's final came 0.99 s after the voice stopped, and the
  turn had been ended at 0.55 s with only the segment before it);
- a transcript the recogniser closed on a comma, a dash or an ellipsis is mid-sentence;
- while a question of the tutor's is open and the floor is the learner's, a pause is held
  longer before it ends their answer (``endpointing_delays``).

``LessonTurnDetector`` is LiveKit's turn-detector protocol, so ``AgentSession`` asks it after
every pause and again whenever a final transcript lands in the quiet: "finished" ends the
turn after the endpointing's ``min_delay`` (``minDelaySeconds``, or ``answerDelaySeconds``
while an answer is open), "unfinished" holds it for ``maxDelaySeconds``. A held turn whose
owed final lands is asked about again at once, so the turn ends as soon as the words are in.
It runs no model.

A task (ADR-048) listens differently, and the beat says how (``Beat.listen_mode``, one of
``LIMITS.enums.listenMode``). ``TaskListener`` holds that rule: a monologue is one attempt
however many pauses LiveKit chops it at, ended by the task's silence or its clock; a
preparation window is silence the tutor does not fill; items are taken one at a time with a
pause between; a typed response ignores the voice. It reads a clock and decides; the live
session arms the timers and feeds it what the room hears.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from tutor_agent.lesson.delivery import Delivery, Segment, measure
from tutor_agent.limits import ENUMS, LESSON, SESSION

TURNS = LESSON["turns"]
TASK_TURNS = LESSON["tasks"]["taskTurns"]
_SARVAM = SESSION["sarvam"]

LISTEN_MODES: tuple[str, ...] = tuple(ENUMS["listenMode"])


def _listen_mode(name: str) -> str:
    if name not in LISTEN_MODES:
        raise KeyError(f"{name!r} is not a member of LIMITS.enums.listenMode")
    return name


LISTEN_SHORT = _listen_mode("short")
LISTEN_MONOLOGUE = _listen_mode("monologue")
LISTEN_PREPARE = _listen_mode("prepare")
LISTEN_ITEMS = _listen_mode("items")
LISTEN_TYPED = _listen_mode("typed")
#: The modes whose listening the task owns; "short" and "" are the lesson's ordinary turns.
TASK_LISTEN_MODES = frozenset({LISTEN_MONOLOGUE, LISTEN_PREPARE, LISTEN_ITEMS, LISTEN_TYPED})

#: Why a task's listening ended.
ENDED_SILENCE = "silence"  # a monologue: the learner has been quiet for the silence threshold
ENDED_CLOCK = "clock"  # the task's respond time plus the grace, or a typed window, is up
ENDED_WINDOW = "window"  # the preparation time is up
ENDED_SPEECH = "speech"  # the learner spoke during the preparation window
ENDED_ITEM = "item"  # an item's answer, once the pause after it has passed
ENDED_TYPED = "typed"  # the typed response arrived
#: ``TaskListener.heard`` for a voice segment the attempt does not take.
VOICE_IGNORED = "ignored"
#: A timer that fires on its mark reads a hair under it in floating point; a deadline
#: this close has passed.
_TOLERANCE = 1e-6
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?", re.UNICODE)
#: Punctuation the recogniser closes a segment on when the sentence is not over.
_MID_SENTENCE = ("...", "…", ",", "-", "—")
_NOISE_SOUNDS = frozenset(word.casefold() for word in _SARVAM["noiseSounds"])
_BACKCHANNELS = frozenset(word.casefold() for word in _SARVAM["backchannels"])
_LESSON_LANGUAGES = frozenset(
    code.split("-")[0].casefold() for code in _SARVAM["ttsLanguageByLocale"].values()
)


def endpointing_delays(*, answering: bool = False) -> dict[str, float]:
    """LiveKit endpointing: a finished-sounding turn ends at ``min_delay``, an unfinished one
    is held for ``max_delay``. While a question of the tutor's is open and the floor is the
    learner's (``answering``), a pause is the middle of an answer more often than its end, so
    ``min_delay`` is ``answerDelaySeconds``. A learner who cut the tutor off gets the same
    delays as any other turn: a widened wait after a barge-in read as the tutor being slow
    to answer."""
    return {
        "min_delay": float(TURNS["answerDelaySeconds" if answering else "minDelaySeconds"]),
        "max_delay": float(TURNS["maxDelaySeconds"]),
    }


class Hearing:
    """What the recogniser still owes of speech it has heard: a segment it opened whose
    final transcript has not come. It reads the speech-to-text stream's events in order
    (``observe``, fed by ``TutorAgent.stt_node`` before any is dropped as noise) and never
    a word of what was said.

    A segment is owed from its start until its final. It stops being owed when it ends
    with no words heard on a stream that shows words as they come (``interim``: a breath,
    a cough), since no final will follow; on a stream that shows none until the final
    (VAD-gated batch recognition) it is owed until its final. A segment the recogniser
    never finalises is owed no longer than LiveKit's ``max_delay`` at a pause, and no
    longer than the next segment's start."""

    def __init__(self, *, interim: bool = True) -> None:
        self.interim = interim
        self._open = False
        self._words = False
        self._ended = False

    def observe(self, kind: str, text: str = "") -> None:
        """One speech-to-text event: ``kind`` is LiveKit's ``SpeechEventType`` value."""
        if kind == "start_of_speech":
            self._open, self._words, self._ended = True, False, False
        elif kind in ("interim_transcript", "preflight_transcript"):
            if text.strip():
                self._open, self._words = True, True
        elif kind == "end_of_speech":
            self._ended = True
            if self.interim and not self._words:
                self._open = False
        elif kind == "final_transcript":
            self._open, self._words, self._ended = False, False, False

    @property
    def owed(self) -> bool:
        """The recogniser is still writing words of speech it has heard."""
        return self._open and (self._words or not self._ended or not self.interim)


#: Why a transcript was dropped (``noise_reason``).
NOISE_NO_WORDS = "no_words"  # no letters: the recogniser heard nothing it could write
NOISE_SOUNDS = "sounds"  # only filler sounds and backchannels, over the tutor
NOISE_LANGUAGE = "language"  # labelled with a language the lesson does not speak, over the tutor
NOISE_UNSURE = "unsure"  # a word or two the recogniser's language ID doubts, over the tutor


def noise_reason(
    text: str,
    *,
    language: str = "",
    language_confidence: float | None = None,
    tutor_speaking: bool = True,
) -> str:
    """Why a transcript is background noise rather than the learner, or "" when it is
    the learner's.

    Speech recognition turns a fan, a door, a song or a voice in the next room into words,
    often labelled with a language the lesson does not use (a Bengali guess at 0.42 cut
    the tutor off on 2026-09-19). A transcript with no letters is nothing heard, whenever
    it arrives. Every other drop is physical and only while the tutor is speaking: noise
    must not take the floor from the tutor. Then a transcript made only of filler sounds
    and backchannels ("hmm", "I", "Okay": ``noiseSounds``, ``backchannels``), one the
    recogniser labelled with a language the lesson does not speak, or a word or two whose
    language-ID score is under ``noiseMinLanguageConfidence`` is not a barge-in. Once the
    floor is the learner's, every transcript reaches the model, which reads it (user
    decision, 18 Oct 2026: "so" and "theek hai" are answers; "I" and "Okay" answer a
    presence check). The words themselves never decide, and no lesson language does.
    """
    words = [word.casefold() for word in _WORD.findall(text)]
    if not words:
        return NOISE_NO_WORDS
    if not tutor_speaking:
        return ""
    if all(word in _NOISE_SOUNDS or word in _BACKCHANNELS for word in words):
        return NOISE_SOUNDS
    base = language.split("-")[0].casefold()
    if base and base not in ("unknown", "auto") and base not in _LESSON_LANGUAGES:
        return NOISE_LANGUAGE
    unsure = (
        len(words) <= int(_SARVAM["noiseMaxWords"])
        and language_confidence is not None
        and language_confidence < float(_SARVAM["noiseMinLanguageConfidence"])
    )
    return NOISE_UNSURE if unsure else ""


def sounds_like_noise(
    text: str,
    *,
    language: str = "",
    language_confidence: float | None = None,
    tutor_speaking: bool = True,
) -> bool:
    """Whether a transcript is background noise rather than the learner (``noise_reason``)."""
    return bool(
        noise_reason(
            text,
            language=language,
            language_confidence=language_confidence,
            tutor_speaking=tutor_speaking,
        )
    )


def stt_context(blueprint: Any | None) -> str:
    """The terminology hint the recogniser gets: the lesson's own titles and board words,
    so an exam term is heard as it is written ("both", not "boat"), within
    ``sttPromptMaxChars``. Empty when there is no compiled lesson. A target's board items
    are under its chunks' points."""
    if blueprint is None:
        return ""
    seen: list[str] = []
    targets = blueprint.targets
    for text in [
        blueprint.title, *(t.display_title or t.source_heading for t in targets),
    ] + [
        phrase for t in targets for chunk in t.chunks for point in chunk.points
        for item in point.board for phrase in item.texts()
    ]:
        clean = " ".join(str(text).split())
        if clean and clean.casefold() not in {t.casefold() for t in seen}:
            seen.append(clean)
    hint = ""
    limit = int(_SARVAM["sttPromptMaxChars"])
    for term in seen:
        candidate = f"{hint}, {term}" if hint else term
        if len(candidate) > limit:
            break
        hint = candidate
    return hint


def sounds_finished(text: str) -> bool:
    """Whether the recogniser closed ``text`` as a sentence: nothing heard yet, or a
    segment ending mid-sentence (``_MID_SENTENCE``), holds the turn. The words themselves
    decide nothing: a one-word answer is complete, whatever the word and whatever was
    asked."""
    if not _WORD.search(text):
        return False
    return not text.rstrip().endswith(_MID_SENTENCE)


def _last_user_text(chat_ctx: Any) -> str:
    items = getattr(chat_ctx, "items", None) or []
    for item in reversed(items):
        if getattr(item, "type", "message") != "message" or getattr(item, "role", "") != "user":
            continue
        text = getattr(item, "text_content", None)
        if callable(text):
            text = text()
        if text:
            return str(text)
        content = getattr(item, "content", None) or []
        return " ".join(part for part in content if isinstance(part, str))
    return ""


#: Why ``LessonTurnDetector`` held a turn open, or "" when it let it end.
HELD_WORDS_OWED = "words_owed"  # the recogniser has not finalised speech it heard
HELD_MID_SENTENCE = "mid_sentence"  # the last segment closed on a comma, dash or ellipsis


class LessonTurnDetector:
    """LiveKit ``_TurnDetector``: the end of the learner's turn, judged by the lesson."""

    def __init__(
        self,
        listen_mode: Callable[[], str] | None = None,
        *,
        hearing: Hearing | None = None,
    ) -> None:
        self._listen_mode = listen_mode or (lambda: "")
        self.hearing = hearing or Hearing()
        self._report: Callable[..., None] | None = None

    @property
    def model(self) -> str:
        return "lesson-turns"

    @property
    def provider(self) -> str:
        return "tutor"

    def bind(
        self, listen_mode: Callable[[], str], *, report: Callable[..., None] | None = None,
    ) -> None:
        """The lesson is built after the session; it says how a task is listening from
        then on (``listen_mode``), and ``report`` logs each decision."""
        self._listen_mode = listen_mode
        self._report = report

    async def unlikely_threshold(self, language: Any) -> float | None:  # noqa: ARG002
        return float(TURNS["threshold"])

    async def supports_language(self, language: Any) -> bool:  # noqa: ARG002
        return True

    async def predict_end_of_turn(self, chat_ctx: Any, *, timeout: float | None = None) -> float:  # noqa: ARG002
        try:
            mode = self._listen_mode()
        except Exception:  # noqa: BLE001 - turn-taking never stops the lesson
            mode = ""
        if mode in TASK_LISTEN_MODES and mode != LISTEN_ITEMS:
            # A task's own listening (``TaskListener``) decides when the attempt ends.
            # LiveKit hands each segment over at the short delay and the listener strings
            # them together, so no word is still in flight when the task's silence rule
            # ends the attempt.
            return float(TURNS["finishedProbability"])
        held = ""
        if self.hearing.owed:
            held = HELD_WORDS_OWED
        elif not sounds_finished(_last_user_text(chat_ctx)):
            held = HELD_MID_SENTENCE
        if self._report is not None:
            try:
                self._report(held=held or None)
            except Exception:  # noqa: BLE001 - a log line never stops the lesson
                pass
        return float(TURNS["unfinishedProbability" if held else "finishedProbability"])


class TaskListener:
    """How the live session listens during a task (``LIMITS.lesson.tasks.taskTurns``).

    * ``monologue``: every voice segment is part of one attempt. It ends after
      ``monologueSilenceSeconds`` of silence once something has been said, or at the task's
      respond time plus ``monologueGraceSeconds``; nothing else ends it.
    * ``prepare``: a silent window of the task's preparation time, at least
      ``prepareMinSeconds``, ended by the learner speaking or by the time running out.
    * ``items``: one answer at a time; the engine is told ``itemPauseSeconds`` after it lands.
    * ``typed``: the response comes from the chat input; a voice segment is ignored; a
      window (the task's respond time, or its written time) plus the grace ends an empty one.

    A pause stops the clock and the silence count; media playback does the same. The
    session arms a timer for ``wait_seconds`` and asks ``due`` when it fires; nothing here
    sleeps. ``clock`` is injectable so the rules are tested against a fake one.

    The same voice events time the attempt (``delivery``): each voice segment's start and
    end and when each transcript landed, in the window's own seconds (``elapsed``).
    """

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.monotonic
        self.mode = ""
        self.respond_seconds = 0.0
        self.prepare_seconds = 0.0
        self.item = 0
        self._started = 0.0
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._last_voice: float | None = None
        self._speaking = False
        self._segments: list[str] = []
        self._item_at: float | None = None
        self._typed = ""
        #: A checkpoint's listening, applied to the next arming of the same mode.
        self._carried: dict[str, Any] | None = None
        #: The window's voice timeline (``delivery``): closed voice segments, the start of
        #: the one still open, each transcript with when it landed, and whether the words
        #: so far came from a checkpoint, whose timing is not known.
        self._voice: list[Segment] = []
        self._voice_from: float | None = None
        self._landed: list[tuple[float, str]] = []
        self._untimed = False
        #: The last window's voice as it was disarmed (``carry_voice``): its segments, the
        #: open one's start, its elapsed seconds and the clock then.
        self._previous: tuple[list[Segment], float | None, float, float] | None = None

    # -- state ---------------------------------------------------------------

    @property
    def armed(self) -> bool:
        return bool(self.mode)

    @property
    def paused(self) -> bool:
        return self._paused_at is not None

    @property
    def collects(self) -> bool:
        """Voice segments belong to the attempt (a monologue, or an item's answer)."""
        return self.mode in (LISTEN_MONOLOGUE, LISTEN_ITEMS)

    @property
    def text(self) -> str:
        if self.mode == LISTEN_TYPED:
            return self._typed
        return " ".join(part for part in self._segments if part).strip()

    @property
    def segments(self) -> int:
        return len(self._segments)

    def elapsed(self) -> float:
        """Seconds since arming, the pauses taken out."""
        if not self.armed:
            return 0.0
        now = self._paused_at if self._paused_at is not None else self._clock()
        return max(0.0, now - self._started - self._paused_total)

    def window_seconds(self) -> float:
        """How long the learner has: the preparation time (never under the minimum) or
        the respond time with its grace. 0 when only silence ends the attempt."""
        if self.mode == LISTEN_PREPARE:
            return max(self.prepare_seconds, float(TASK_TURNS["prepareMinSeconds"]))
        if self.mode in (LISTEN_MONOLOGUE, LISTEN_TYPED) and self.respond_seconds > 0:
            return self.respond_seconds + float(TASK_TURNS["monologueGraceSeconds"])
        return 0.0

    # -- arming ----------------------------------------------------------------

    def arm(
        self,
        mode: str,
        *,
        respond_seconds: float = 0.0,
        prepare_seconds: float = 0.0,
        item: int = 0,
    ) -> None:
        if mode not in TASK_LISTEN_MODES:
            raise ValueError(f"{mode!r} is not a task listen mode")
        self.mode = mode
        self.respond_seconds = float(respond_seconds)
        self.prepare_seconds = float(prepare_seconds)
        self.item = int(item)
        self._started = self._clock()
        self._paused_at = None
        self._paused_total = 0.0
        self._last_voice = None
        self._speaking = False
        self._segments = []
        self._item_at = None
        self._typed = ""
        self._voice, self._voice_from, self._landed, self._untimed = [], None, [], False
        carried, self._carried = self._carried, None
        if carried and carried.get("mode") == mode and carried.get("item", 0) == self.item:
            # The worker restarted mid-task: the clock and the words so far carry on.
            self._started -= float(carried.get("elapsed", 0.0))
            if carried.get("text"):
                self._segments = [str(carried["text"])]
                self._last_voice = self._clock()
                self._untimed = True

    def disarm(self) -> str:
        """Stop listening; what was gathered is returned."""
        text = self.text
        if self.armed:
            self._previous = (
                list(self._voice), self._voice_from, self.elapsed(), self._clock(),
            )
        self.mode = ""
        self._segments = []
        self._typed = ""
        self._item_at = None
        self._last_voice = None
        self._speaking = False
        self._paused_at = None
        self._voice, self._voice_from, self._landed = [], None, []
        return text

    def carry_voice(self) -> None:
        """The learner ended the last window by speaking (a preparation window): its voice
        opens this attempt, timed before this window began, and a voice still going goes
        on being heard."""
        previous, self._previous = self._previous, None
        if previous is None or not self.armed:
            return
        segments, open_from, elapsed, at = previous
        # A moment of the last window, in this window's seconds: before it opened.
        shift = self.elapsed() - elapsed - max(0.0, self._clock() - at)
        self._voice = [(start + shift, end + shift) for start, end in segments] + self._voice
        if open_from is not None and self._voice_from is None:
            self._voice_from = open_from + shift
            self._speaking = True

    # -- what the room hears -----------------------------------------------------

    def speaking(self) -> None:
        """The learner's voice started (VAD): silence is not counted while it lasts."""
        if self.armed:
            self._speaking = True
            if self._voice_from is None:
                self._voice_from = self.elapsed()

    def quiet(self) -> None:
        """The learner's voice stopped (VAD): the silence count starts here. A voice that
        stops with no start heard ran from before the window opened (they began over
        the tutor's last words)."""
        if self.armed:
            self._speaking = False
            self._last_voice = self._clock()
            start = self._voice_from
            if start is None and not self._voice:
                start = 0.0
            if start is not None:
                self._voice.append((start, self.elapsed()))
            self._voice_from = None

    def heard(self, text: str) -> str | None:
        """A final transcript landed. Returns what it ends (``ENDED_SPEECH`` for a
        preparation window), ``VOICE_IGNORED`` for a typed response, else None: the words
        were added to the attempt (monologue, items) or are the lesson's ("short", "")."""
        if not self.armed or self.paused:
            return None
        words = " ".join(text.split())
        if self.mode == LISTEN_PREPARE:
            if words:
                self._segments = [words]
                return ENDED_SPEECH
            return None
        if self.mode == LISTEN_TYPED:
            return VOICE_IGNORED
        if words and self.collects:
            self._landed.append((self.elapsed(), words))
        if self.mode == LISTEN_MONOLOGUE:
            if words:
                self._segments.append(words)
            self._last_voice = self._clock()
            return None
        if self.mode == LISTEN_ITEMS:
            if words:
                self._segments.append(words)
                self._item_at = self._clock()
            return None
        return None

    def typed(self, text: str) -> str | None:
        """A line from the chat input. ``ENDED_TYPED`` when it is the task's response."""
        if self.mode != LISTEN_TYPED or self.paused:
            return None
        self._typed = text.strip()
        return ENDED_TYPED

    def delivery(self, ended: str) -> Delivery | None:
        """What the voice detector measured of a monologue that is ending for ``ended``
        (``delivery.measure``), its respond time the time allowed. None for any other
        listen mode, and when the words so far came from a checkpoint."""
        if self.mode != LISTEN_MONOLOGUE or self._untimed:
            return None
        voice = list(self._voice)
        if self._voice_from is not None:
            voice.append((self._voice_from, self.elapsed()))
        return measure(
            voice, self._landed, allowed=self.respond_seconds,
            time_ran_out=ended == ENDED_CLOCK,
        )

    # -- the decision ---------------------------------------------------------------

    def due(self) -> str | None:
        """Why the listening should end now, or None to keep listening."""
        if not self.armed or self.paused:
            return None
        now = self._clock()
        window = self.window_seconds()
        elapsed = self.elapsed() + _TOLERANCE
        if self.mode == LISTEN_PREPARE:
            return ENDED_WINDOW if elapsed >= window else None
        if self.mode == LISTEN_MONOLOGUE:
            if (
                self._segments
                and not self._speaking
                and self._last_voice is not None
                and now - self._last_voice + _TOLERANCE
                >= float(TASK_TURNS["monologueSilenceSeconds"])
            ):
                return ENDED_SILENCE
            if window and elapsed >= window:
                return ENDED_CLOCK
            return None
        if self.mode == LISTEN_ITEMS:
            if (
                self._item_at is not None
                and now - self._item_at + _TOLERANCE >= float(TASK_TURNS["itemPauseSeconds"])
            ):
                return ENDED_ITEM
            return None
        if self.mode == LISTEN_TYPED:
            return ENDED_CLOCK if window and elapsed >= window else None
        return None

    def wait_seconds(self) -> float | None:
        """Seconds until the earliest moment ``due`` could say yes; None when no timer is
        owed (nothing armed, paused, or an item not yet answered)."""
        if not self.armed or self.paused:
            return None
        now = self._clock()
        waits: list[float] = []
        window = self.window_seconds()
        if window and self.mode in (LISTEN_PREPARE, LISTEN_MONOLOGUE, LISTEN_TYPED):
            waits.append(window - self.elapsed())
        if (
            self.mode == LISTEN_MONOLOGUE
            and self._segments
            and not self._speaking
            and self._last_voice is not None
        ):
            waits.append(float(TASK_TURNS["monologueSilenceSeconds"]) - (now - self._last_voice))
        if self.mode == LISTEN_ITEMS and self._item_at is not None:
            waits.append(float(TASK_TURNS["itemPauseSeconds"]) - (now - self._item_at))
        if not waits:
            return None
        return max(0.0, min(waits))

    # -- the pause and the checkpoint ----------------------------------------------

    def pause(self) -> None:
        """The clock stops: a pause button, or a recording playing over the attempt."""
        if self.armed and self._paused_at is None:
            self._paused_at = self._clock()

    def resume(self) -> None:
        if not self.armed or self._paused_at is None:
            return
        span = self._clock() - self._paused_at
        self._paused_total += span
        self._paused_at = None
        if self._last_voice is not None:
            self._last_voice += span
        if self._item_at is not None:
            self._item_at += span

    def snapshot(self) -> dict[str, Any] | None:
        if not self.armed:
            return None
        return {
            "mode": self.mode,
            "item": self.item,
            "elapsed": round(self.elapsed(), 2),
            "text": self.text,
        }

    def restore(self, saved: dict[str, Any] | None) -> None:
        """Carry a checkpoint's listening into the next arming of the same mode."""
        self._carried = dict(saved) if isinstance(saved, dict) and saved.get("mode") else None


__all__ = [
    "ENDED_CLOCK",
    "ENDED_ITEM",
    "ENDED_SILENCE",
    "ENDED_SPEECH",
    "ENDED_TYPED",
    "ENDED_WINDOW",
    "HELD_MID_SENTENCE",
    "HELD_WORDS_OWED",
    "LISTEN_ITEMS",
    "LISTEN_MODES",
    "LISTEN_MONOLOGUE",
    "LISTEN_PREPARE",
    "LISTEN_SHORT",
    "LISTEN_TYPED",
    "TASK_LISTEN_MODES",
    "TASK_TURNS",
    "VOICE_IGNORED",
    "Hearing",
    "LessonTurnDetector",
    "TaskListener",
    "endpointing_delays",
    "noise_reason",
    "sounds_finished",
    "sounds_like_noise",
]
