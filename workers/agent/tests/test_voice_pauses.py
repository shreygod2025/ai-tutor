"""A beat of silence before a question and at a new part (TCY, 1 October: "more natural
pauses between sections")."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from livekit.agents import APIConnectOptions

from support import Socket, _live, begin, event, make_tts, pcm
from tutor_agent.config import PROVIDERS
from tutor_agent.limits import LIMITS
from tutor_agent.voice_pauses import (
    OPENING,
    PAUSES,
    Pace,
    VoicePauses,
    description,
    pace,
    sentence_key,
)

PAUSE = PROVIDERS["speechOut"]["pause"]
SPEECH_OUT = PROVIDERS["speechOut"]


def test_a_sentence_is_known_by_its_first_plain_words_on_both_sides():
    written = "[[ask]] What matters most to you, Rakesh, in 40 seconds?"
    assert sentence_key(written) == "what matters most to"
    pauses = VoicePauses()
    pauses.before(written)
    # The voice meets it without the marker, with the number written out.
    assert not pauses.take("Speed is not the point at all.")
    assert pauses.take("What matters most to you, Rakesh, in forty seconds?")
    assert not pauses.take("What matters most to you, Rakesh, in forty seconds?")  # once
    # Too little to tell one sentence from another: no pause is asked for.
    pauses.before("[[ask]] Why?")
    assert not pauses.take("Why?")


def test_the_voice_plays_the_pause_before_the_sentence_it_was_asked_for():
    async def run(owed: bool) -> bytes:
        PAUSES.clear()
        engine = make_tts()
        audio = b"\x01\x00" * engine.sample_rate
        ws = Socket([pcm(audio), event({"type": "done"})])

        @asynccontextmanager
        async def connection(**kwargs):
            yield ws

        engine._pool.connection = connection
        if owed:
            PAUSES.before("[[ask]] What matters most to you?")
        stream = engine.synthesize(
            "What matters most to you?", conn_options=APIConnectOptions(max_retry=0)
        )
        async with stream:
            frames = [item.frame async for item in stream]
        await engine.aclose()
        return b"".join(bytes(frame.data) for frame in frames)

    PAUSES.tone = None
    plain, paused = asyncio.run(run(False)), asyncio.run(run(True))
    lead = len(paused) - len(plain)
    engine = make_tts()
    # The voice's own pause for the moment it speaks in: before any turn, the greeting's.
    assert lead == 2 * engine.sample_rate * pace(SPEECH_OUT, OPENING).pause_ms // 1000
    assert not any(paused[:lead]) and paused[lead:] == plain


def test_the_lesson_asks_for_a_pause_before_its_question_but_never_at_the_start_of_a_turn():
    async def run(text: str) -> list[str]:
        PAUSES.clear()
        live, _state, _waits = _live()
        await begin(live)

        async def chunks():
            yield text

        _ = [piece async for piece in live.stream(chunks())]
        return [key for key, _at, _ms in PAUSES._owed]

    mid = asyncio.run(run("TONE: cheerful\nSpeed is not it. [[ask]] What matters most to you?"))
    assert mid == ["what matters most to"]
    # The question is the whole turn: it already follows a silence.
    assert asyncio.run(run("TONE: cheerful\n[[ask]] What matters most to you?")) == []
    PAUSES.clear()


def test_the_lesson_asks_for_a_pause_where_a_turn_moves_into_a_new_part_once():
    async def run() -> list[str]:
        PAUSES.clear()
        live, _state, _waits = _live()
        await begin(live)
        here, there = live.engine.blueprint.targets[:2]
        assert live.current.target_id == here.id
        mine = here.chunks[0].points[0].board[0].id
        next_one = there.chunks[0].points[0].board[0].id
        text = (
            f"TONE: cheerful\nGood. [[{mine}]] Not a race at all. That is done. "
            f"[[{next_one}]] Thought groups come next for us. "
            f"[[{next_one}]] Thought groups again here. Which comes first?"
        )

        async def chunks():
            yield text

        _ = [piece async for piece in live.stream(chunks())]
        return [key for key, _at, _ms in PAUSES._owed]

    # Only the first point of the part it moved into, and only once; the hand-over
    # question owes its own.
    owed = asyncio.run(run())
    assert owed[0] == "thought groups come next" and len(owed) == 2
    assert not any(key.startswith("thought groups again") for key in owed)
    PAUSES.clear()


def test_the_greeting_owes_a_pause_before_its_question():
    # User, 14 Oct 2026: "in the intro it doesn't take a pause". The greeting hands over on
    # the opening question like any turn, so the voice is owed a beat of silence before it.
    from support import _tone_live as _live
    from tutor_agent.voice_pauses import PAUSES

    PAUSES.clear()
    live = _live([])
    greeting = live.greeting()
    assert greeting.endswith(live.opener)
    assert PAUSES.take(live.opener)
    assert not PAUSES.take(live.opener)  # taken once


# -- the turn's tone sets the voice's pace (owner, 12 Nov 2026) --------------------------------


def test_the_opening_is_brisk_and_teaching_and_questions_are_calmer():
    by_tone = SPEECH_OUT["paceByTone"]
    opening, calm = pace(SPEECH_OUT, OPENING), pace(SPEECH_OUT, "calm")
    assert opening == Pace(by_tone["opening"]["sentenceGapMs"], by_tone["opening"]["pauseMs"])
    assert opening.gap_ms < pace(SPEECH_OUT, "cheerful").gap_ms < calm.gap_ms
    assert opening.pause_ms < calm.pause_ms
    assert pace(SPEECH_OUT, "excited").gap_ms <= pace(SPEECH_OUT, "cheerful").gap_ms
    for tone in ("encourage", "empathetic"):
        assert pace(SPEECH_OUT, tone).gap_ms > pace(SPEECH_OUT, "cheerful").gap_ms
    # Every gap stays above the silence that ends a stretch of voice for the voice meter,
    # so each sentence keeps its own onset (docs/quality/verification.md).
    rest = int(LIMITS["character"]["returnToRestMs"])
    assert min(pace(SPEECH_OUT, moment).gap_ms for moment in by_tone) > rest
    # Every tone the tutor can name has a pace; one with none takes the voice's own.
    assert set(SPEECH_OUT["tones"]["presets"]) <= set(by_tone)
    assert pace(SPEECH_OUT, "unknown") == Pace(SPEECH_OUT["sentenceGapMs"], PAUSE["ms"])


def test_the_voice_takes_its_silences_from_the_tone_the_lesson_speaks_in():
    engine = make_tts()
    try:
        PAUSES.tone = None
        assert PAUSES.moment() == OPENING
        assert engine.gap_ms == pace(SPEECH_OUT, OPENING).gap_ms
        PAUSES.set_tone("calm")
        assert engine.gap_ms == pace(SPEECH_OUT, "calm").gap_ms
        PAUSES.before("[[ask]] What matters most to you?")
        assert engine._pause_ms("What matters most to you?") == pace(SPEECH_OUT, "calm").pause_ms
        # Clearing what is owed keeps the tone: it is the session's.
        PAUSES.clear()
        assert PAUSES.moment() == "calm"
    finally:
        PAUSES.tone = None
        PAUSES.clear()


def test_a_pause_is_matched_on_the_lessons_words_not_the_voices_respelling():
    # "Read Aloud" goes to the voice as "Reed Aloud"; the lesson named the sentence by its
    # own words, so the pause is still owed.
    engine = make_tts()
    PAUSES.clear()
    PAUSES.tone = None
    PAUSES.before("[[ask]] Read aloud the first line now?")
    assert engine.voice_text("Read aloud the first line now?").startswith("Reed aloud")
    assert engine._pause_ms("Read aloud the first line now?") == pace(SPEECH_OUT, OPENING).pause_ms
    PAUSES.clear()


def test_the_description_is_one_unless_the_trial_is_on():
    trial = SPEECH_OUT["descriptionsByMoment"]
    assert trial["enabled"] is False
    assert description(SPEECH_OUT, OPENING) == SPEECH_OUT["description"]
    assert description(SPEECH_OUT, "calm") == SPEECH_OUT["description"]
    engine = make_tts()
    opts = engine._opts
    assert engine.options_now(opts) is opts
    # Every description keeps the accent's words exactly.
    accent = "young female Indian English tutor"
    held = "Clear, consistent Indian English accent from the first word to the last."
    for text in (SPEECH_OUT["description"], trial["energetic"], trial["calm"]):
        assert accent in text and held in text
    on = {**SPEECH_OUT, "descriptionsByMoment": {**trial, "enabled": True}}
    assert description(on, OPENING) == trial["energetic"]
    assert description(on, "excited") == trial["energetic"]
    assert description(on, "calm") == trial["calm"]
    assert description(on, "cheerful") == trial["calm"]
    engine = make_tts(descriptionsByMoment={**trial, "enabled": True})
    try:
        PAUSES.tone = None
        assert engine.options_now(engine._opts).description == trial["energetic"]
        PAUSES.set_tone("calm")
        assert engine.options_now(engine._opts).description == trial["calm"]
        assert engine._opts.description == SPEECH_OUT["description"]  # untouched
    finally:
        PAUSES.tone = None
