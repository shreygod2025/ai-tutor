"""When the learner's turn ends: a task's listening by its listen mode, against a fake
clock (ADR-048), and what heard over the tutor is noise rather than the learner.

The numbers are ``LIMITS.lesson.tasks.taskTurns`` and ``LIMITS.session.sarvam``; nothing
here sleeps.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from tutor_agent.lesson.turn_taking import (
    ENDED_CLOCK,
    ENDED_ITEM,
    ENDED_SILENCE,
    ENDED_SPEECH,
    ENDED_TYPED,
    ENDED_WINDOW,
    LISTEN_ITEMS,
    LISTEN_MONOLOGUE,
    LISTEN_PREPARE,
    LISTEN_TYPED,
    TASK_TURNS,
    VOICE_IGNORED,
    LessonTurnDetector,
    TaskListener,
    endpointing_delays,
    sounds_finished,
    sounds_like_noise,
)
from tutor_agent.limits import ENUMS, LESSON, SESSION

SILENCE = float(TASK_TURNS["monologueSilenceSeconds"])
GRACE = float(TASK_TURNS["monologueGraceSeconds"])
PREPARE_MIN = float(TASK_TURNS["prepareMinSeconds"])
ITEM_PAUSE = float(TASK_TURNS["itemPauseSeconds"])
TURNS = LESSON["turns"]


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float) -> None:
        self.now += seconds


def _listener() -> tuple[TaskListener, Clock]:
    clock = Clock()
    return TaskListener(clock), clock


def test_the_listen_modes_are_the_contracts() -> None:
    assert {LISTEN_MONOLOGUE, LISTEN_PREPARE, LISTEN_ITEMS, LISTEN_TYPED} <= set(
        ENUMS["listenMode"]
    )
    listener, _clock = _listener()
    assert not listener.armed and listener.due() is None and listener.wait_seconds() is None
    with pytest.raises(ValueError):
        listener.arm("short")


# -- monologue ----------------------------------------------------------------------


def test_a_monologue_with_pauses_under_the_silence_threshold_continues() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    listener.speaking()
    clock.tick(3)
    listener.quiet()
    listener.heard("Astronomy is a multifaceted")
    clock.tick(SILENCE - 0.5)
    assert listener.due() is None
    listener.speaking()  # they found the word
    clock.tick(SILENCE * 3)  # a long stretch of speech is never silence
    assert listener.due() is None
    listener.quiet()
    listener.heard("scientific discipline")
    assert listener.text == "Astronomy is a multifaceted scientific discipline"
    assert listener.segments == 2
    clock.tick(SILENCE - 0.1)
    assert listener.due() is None
    assert listener.wait_seconds() == pytest.approx(0.1)


def test_a_monologue_ends_at_the_silence_threshold() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    listener.speaking()
    clock.tick(2)
    listener.quiet()
    listener.heard("Astronomy is a multifaceted scientific discipline.")
    clock.tick(SILENCE)
    assert listener.due() == ENDED_SILENCE
    assert listener.disarm() == "Astronomy is a multifaceted scientific discipline."
    assert not listener.armed and listener.text == ""


def test_silence_before_the_first_word_is_not_the_end() -> None:
    """A learner takes a breath before a monologue: only the clock ends an empty one."""
    listener, clock = _listener()
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=10)
    clock.tick(SILENCE * 2)
    assert listener.due() is None
    assert listener.wait_seconds() == pytest.approx(10 + GRACE - SILENCE * 2)
    clock.tick(10 + GRACE)
    assert listener.due() == ENDED_CLOCK
    assert listener.text == ""


def test_a_monologue_ends_at_the_respond_time_plus_the_grace() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    assert listener.window_seconds() == 40 + GRACE
    listener.speaking()
    clock.tick(40 + GRACE - 1)
    assert listener.due() is None  # still talking, still inside the grace
    clock.tick(1)
    assert listener.due() == ENDED_CLOCK  # the grace is the slack; the clock wins mid-word


def test_a_monologue_without_a_clock_ends_only_on_silence() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=0)
    assert listener.window_seconds() == 0 and listener.wait_seconds() is None
    clock.tick(1000)
    assert listener.due() is None
    listener.heard("one sentence")
    clock.tick(SILENCE)
    assert listener.due() == ENDED_SILENCE


def test_a_pause_stops_the_clock_and_the_silence_count() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=10)
    listener.heard("first half")
    clock.tick(SILENCE / 2)
    listener.pause()
    clock.tick(60)  # the pause button, or a recording playing
    assert listener.due() is None and listener.wait_seconds() is None
    assert listener.elapsed() == pytest.approx(SILENCE / 2)
    assert listener.heard("words during the pause are nobody's") is None
    assert listener.text == "first half"
    listener.resume()
    assert listener.due() is None  # neither the silence nor the clock counted the pause
    clock.tick(SILENCE / 2)
    assert listener.due() == ENDED_SILENCE
    assert listener.elapsed() == pytest.approx(SILENCE)


# -- prepare ------------------------------------------------------------------------


def test_a_prepare_window_runs_the_tasks_time_never_under_the_minimum() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_PREPARE, prepare_seconds=PREPARE_MIN / 2)
    assert listener.window_seconds() == PREPARE_MIN
    clock.tick(PREPARE_MIN - 0.5)
    assert listener.due() is None and listener.wait_seconds() == pytest.approx(0.5)
    clock.tick(0.5)
    assert listener.due() == ENDED_WINDOW
    long, _clock = _listener()
    long.arm(LISTEN_PREPARE, prepare_seconds=25)
    assert long.window_seconds() == 25


def test_a_prepare_window_ends_when_the_learner_speaks() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_PREPARE, prepare_seconds=25)
    clock.tick(3)
    assert listener.heard("   ") is None  # nothing said: the window goes on
    assert listener.heard("Okay, this picture shows") == ENDED_SPEECH
    assert listener.text == "Okay, this picture shows"  # the words open the attempt


# -- items --------------------------------------------------------------------------


def test_items_pause_between_answers() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_ITEMS, item=2)
    assert listener.item == 2 and listener.collects
    clock.tick(30)
    assert listener.due() is None and listener.wait_seconds() is None  # no answer yet
    listener.heard("Paris")
    assert listener.wait_seconds() == pytest.approx(ITEM_PAUSE)
    clock.tick(ITEM_PAUSE / 2)
    assert listener.due() is None
    clock.tick(ITEM_PAUSE / 2)
    assert listener.due() == ENDED_ITEM
    assert listener.disarm() == "Paris"


# -- typed --------------------------------------------------------------------------


def test_a_typed_task_ignores_the_voice_and_takes_the_chat_line() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_TYPED, respond_seconds=600)
    assert listener.heard("I would say that") == VOICE_IGNORED
    assert listener.text == "" and not listener.collects
    clock.tick(5)
    assert listener.due() is None
    assert listener.typed("  The passage argues for steady reading.  ") == ENDED_TYPED
    assert listener.text == "The passage argues for steady reading."


def test_a_typed_window_that_runs_out_ends_empty() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_TYPED, respond_seconds=600)
    clock.tick(600 + GRACE)
    assert listener.due() == ENDED_CLOCK and listener.text == ""
    other, _clock = _listener()
    other.arm(LISTEN_MONOLOGUE)
    assert other.typed("a typed line while a monologue is listened for") is None


# -- the checkpoint -------------------------------------------------------------------


def test_a_checkpoint_carries_the_clock_and_the_words_into_the_same_mode() -> None:
    listener, clock = _listener()
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    listener.heard("the first half")
    clock.tick(12)
    saved = listener.snapshot()
    assert saved == {"mode": LISTEN_MONOLOGUE, "item": 0, "elapsed": 12.0, "text": "the first half"}

    fresh = TaskListener(clock)
    fresh.restore(saved)
    fresh.arm(LISTEN_PREPARE, prepare_seconds=25)  # another mode: nothing carried
    assert fresh.elapsed() == 0 and fresh.text == ""
    again = TaskListener(clock)
    again.restore(saved)
    again.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    assert again.elapsed() == pytest.approx(12) and again.text == "the first half"
    again.heard("and the second")
    assert again.text == "the first half and the second"
    assert TaskListener(clock).snapshot() is None


# -- LiveKit's detector during a task ---------------------------------------------------


def _ctx(text: str) -> Any:
    return SimpleNamespace(items=[SimpleNamespace(type="message", role="user", content=[text])])


def test_the_detector_hands_task_segments_over_at_the_short_delay() -> None:
    asked = {"mode": ""}
    detector = LessonTurnDetector(lambda: asked["mode"])
    trailing = _ctx("the picture shows a bar chart and,")  # closed mid-sentence

    async def run() -> None:
        assert await detector.predict_end_of_turn(trailing) == TURNS["unfinishedProbability"]
        for task_mode in (LISTEN_MONOLOGUE, LISTEN_PREPARE, LISTEN_TYPED):
            asked["mode"] = task_mode
            assert await detector.predict_end_of_turn(trailing) == TURNS["finishedProbability"]
        asked["mode"] = LISTEN_ITEMS  # an item's answer keeps the lesson's own rule
        assert await detector.predict_end_of_turn(trailing) == TURNS["unfinishedProbability"]
        # One word is a finished answer to any question: the words decide nothing.
        assert await detector.predict_end_of_turn(_ctx("Paris.")) == TURNS["finishedProbability"]
        assert await detector.predict_end_of_turn(_ctx("the")) == TURNS["finishedProbability"]

    asyncio.run(run())


# -- the lesson's own turns: punctuation, noise and the delays ----------------------------


def test_only_the_recognisers_punctuation_holds_a_turn() -> None:
    # The recogniser closed the segment mid-sentence: the learner is still talking.
    for unfinished in ("I think it is because,", "it helps with rhythm and...", "the pace is -",
                       "..."):
        assert not sounds_finished(unfinished), unfinished
    # The words themselves decide nothing: a trailing connector, a filler or a few words
    # to an open question are finished turns. The model reads them (INTENT more).
    for finished in ("I think it is because", "matlab jaise", "fluency", "I don't know",
                     "because hesitations break the flow", "what is a trend?"):
        assert sounds_finished(finished), finished


def test_noise_over_the_tutor_is_not_the_learner() -> None:
    sarvam = SESSION["sarvam"]
    low = float(sarvam["noiseMinLanguageConfidence"]) / 2
    short = " ".join(["hmm"] * int(sarvam["noiseMaxWords"]))
    assert sounds_like_noise("...", language="en-IN")
    assert sounds_like_noise("আমি", language="bn-IN", language_confidence=1.0)
    assert sounds_like_noise(short, language="en-IN", language_confidence=low)
    # A real barge-in: enough words, or a confident short one, in a lesson language.
    assert not sounds_like_noise(
        "wait what does that mean", language="en-IN", language_confidence=low
    )
    assert not sounds_like_noise("ruko", language="hi-IN", language_confidence=1.0)
    assert not sounds_like_noise("stop", language="unknown", language_confidence=None)
    # Over the tutor an "hmm" is a sound, however sure the recogniser is. Once the floor
    # is the learner's it reaches the model, which reads it.
    for sound in ("Hmm.", "um, uh", "Mm-hmm"):
        assert sounds_like_noise(sound, language="en-IN", language_confidence=1.0)
        assert not sounds_like_noise(
            sound, language="en-IN", language_confidence=1.0, tutor_speaking=False
        )
    assert not sounds_like_noise("um, yes", language="en-IN", tutor_speaking=False)
    # A transcript with no letters is nothing heard, whoever has the floor.
    assert sounds_like_noise("...", language="en-IN", tutor_speaking=False)
    # A line in another language is the learner's once the floor is free, whatever its
    # score; over the tutor, a song in the next room cannot take the floor.
    free = {"language": "hi-IN", "tutor_speaking": False}
    assert not sounds_like_noise("awaaz dhaara", language_confidence=low, **free)
    assert not sounds_like_noise("haan ji", language_confidence=1.0, **free)
    assert sounds_like_noise("ਇਹ ਮੈਂ ਪੜ੍ਹਦਾ", language="pa-IN", tutor_speaking=True)
    assert not sounds_like_noise("ਇਹ ਮੈਂ ਪੜ੍ਹਦਾ", language="pa-IN", tutor_speaking=False)
    assert not sounds_like_noise(
        "yes", language="en-IN", language_confidence=low, tutor_speaking=False
    )
    assert sounds_like_noise("yes", language="en-IN", language_confidence=0.2,
                             tutor_speaking=True)
    # An interruption is the learner speaking to the tutor: two clear words. A sound, a
    # backchannel, or a guess of up to noiseMaxWords words the recogniser is unsure of is
    # dropped before it is counted, so the words that take the floor are words it is sure
    # of; a background voice's stray word does not.
    words = int(sarvam["interruptionMinWords"])
    assert words >= 2 and int(sarvam["noiseMaxWords"]) >= words
    assert sounds_like_noise(" ".join(["wait"] * words), language="en-IN",
                             language_confidence=low)
    assert sounds_like_noise("okay so", language="en-IN", language_confidence=1.0)
    assert not sounds_like_noise("wait what", language="en-IN", language_confidence=0.9)


def test_a_learner_who_interrupts_is_answered_at_the_usual_pace() -> None:
    # TCY demo feedback: after a barge-in the tutor felt slow to answer. One set of delays.
    assert endpointing_delays() == {
        "min_delay": TURNS["minDelaySeconds"], "max_delay": TURNS["maxDelaySeconds"],
    }
    assert "interruptedMinDelaySeconds" not in TURNS
    assert float(TURNS["maxDelaySeconds"]) > float(TURNS["minDelaySeconds"])


# -- the end of an answer: words still owed, and the pause in an open answer -------------


def test_a_turn_is_held_while_the_recogniser_owes_words_it_heard() -> None:
    """Live, 4 Nov 2026 (30b8ffda): LiveKit ended the turn 0.55 s after the voice detector
    heard the voice stop, with the final transcripts that had landed; the final for the
    14.5 s piece the learner had just said landed 0.99 s after, and became the next turn.
    While a segment the recogniser opened has not been finalised, the turn is held."""
    from tutor_agent.lesson.turn_taking import HELD_WORDS_OWED, Hearing

    reports: list[dict[str, Any]] = []
    detector = LessonTurnDetector()
    detector.bind(lambda: "", report=lambda **fields: reports.append(fields))
    first = _ctx("Um, so reading labels means like, you know, you just read it one by one.")
    hearing = detector.hearing

    async def run() -> None:
        assert await detector.predict_end_of_turn(first) == TURNS["finishedProbability"]
        hearing.observe("start_of_speech")
        hearing.observe("interim_transcript", "it can be just a list of words")
        assert hearing.owed
        assert await detector.predict_end_of_turn(first) == TURNS["unfinishedProbability"]
        hearing.observe("end_of_speech")  # the recogniser closed it; its final is to come
        assert await detector.predict_end_of_turn(first) == TURNS["unfinishedProbability"]
        hearing.observe("final_transcript", "it can be just a list of words")
        # The final has landed: LiveKit asks again and the turn ends at once.
        assert await detector.predict_end_of_turn(first) == TURNS["finishedProbability"]

    asyncio.run(run())
    assert [report["held"] for report in reports] == [None, HELD_WORDS_OWED, HELD_WORDS_OWED,
                                                      None]
    # A segment the recogniser ended with no words (a breath, a cough) owes nothing on a
    # stream that shows words as they come; on one that shows none until the final (VAD-gated
    # batch recognition) it is owed until its final.
    breath = Hearing()
    breath.observe("start_of_speech")
    breath.observe("end_of_speech")
    assert not breath.owed
    gated = Hearing(interim=False)
    gated.observe("start_of_speech")
    gated.observe("end_of_speech")
    assert gated.owed
    gated.observe("final_transcript", "yes")
    assert not gated.owed


def test_a_pause_in_an_open_answer_is_held_for_the_answer_delay() -> None:
    """A pause in the middle of an answer to an open question is not its end: while the floor
    is the learner's on a question, the endpointing's short delay is ``answerDelaySeconds``.
    The long hold (mid-sentence, words owed) is the same either way."""
    answer = float(TURNS["answerDelaySeconds"])
    assert float(TURNS["minDelaySeconds"]) < answer < float(TURNS["maxDelaySeconds"])
    assert endpointing_delays(answering=True) == {
        "min_delay": answer, "max_delay": float(TURNS["maxDelaySeconds"]),
    }
    assert endpointing_delays(answering=False) == endpointing_delays()
