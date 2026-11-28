"""A lesson question goes up as it is asked, labelled "Question:", in the model's own
[[ask: ...]] short form, else as spoken; no regex guesses which sentence is the question. A
check written live is known by its key until its words are heard. Once per question: asked
again, or a hint that ends on the piece still missing, writes nothing new and the pen points
at the line already up (TCY: "the same question written two or three times"). Never a
check-in."""

from __future__ import annotations

import asyncio
import re

from support import (
    ANSWER,
    CHECK,
    HANDS_OVER,
    _live,
    blueprint,
    judgment,
    speak,
    to_check,
)
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.response import accept_assessment


def _written(log: list[str]) -> list[str]:
    return [entry for entry in log if entry.startswith("note:Question:")]


def _asking(engine: LessonEngine) -> Beat:
    """The lesson taught up to the turn that ends on its first check (the first target's
    example, handing over on its chunk's check, written live), not yet spoken."""
    beat = engine.opening()
    while beat.then is None or not beat.then.asks:
        beat = speak(engine, beat).next_beat
    assert beat.then.check_id == "s1c2k" and beat.then.check_key == "check:s1c2k#1"
    return beat


async def begin(live) -> None:
    """The live lesson begun on the turn that ends on its first check."""
    await live.start()
    await live.begin(_asking(live.engine))


async def _turn(live, text: str) -> str:
    async def chunks():
        yield text

    out = "".join([piece async for piece in live.stream(chunks())])
    found = re.findall(r"\[\[([^\]]+)\]\]", out)
    tokens = [m for m in found if m.strip().lower().startswith("ask")]
    if tokens:
        await live.board_token(tokens[0])
    await live.tutor_final(out, interrupted=False)
    return out


def test_the_models_short_form_goes_up_labelled_as_the_question_is_asked():
    async def run() -> list[str]:
        live, state, _waits = _live()
        await begin(live)
        await _turn(
            live,
            "TONE: cheerful\nSteady wins. [[ask: What matters most, and why?]] "
            "So, what matters most in Not a race, number one, and why is that?",
        )
        return _written(state.document.log)

    assert asyncio.run(run()) == ["note:Question: What matters most, and why?"]


def test_a_bare_ask_writes_the_question_as_spoken_once_and_no_mark_writes_nothing():
    async def run() -> list[str]:
        live, state, _waits = _live()
        await begin(live)
        question = HANDS_OVER.split(". ")[1]
        await _turn(live, f"TONE: cheerful\nSteady wins. [[ask]] {question}")
        # The same question put again (a hint) is not written twice: the pen points at
        # the line already up.
        await _turn(live, "TONE: cheerful\nNo rush. [[ask]] What do you think?")
        # A turn with no mark writes nothing: code guesses no sentence.
        await _turn(live, "TONE: cheerful\nOne more go. Which one would you pick?")
        return state.document.log

    log = asyncio.run(run())
    assert _written(log) == ["note:Question: What do you think?"]
    assert "highlight:What do you" in log


def test_a_note_that_gives_away_the_open_questions_answer_waits():
    # TCY D3: a check question asked after its answer is already on the board. The
    # tutor's own note that is the answer of the question this turn asks is not drawn:
    # the document's own question, whose key is the document's (a check written live has
    # no written answer to give away).
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat = engine.on_learner(ANSWER)
    beat = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    assert beat.then is not None and beat.then.question == CHECK and beat.then.document
    turn = speak(
        engine,
        beat,
        "INTENT: answer\nYou named the steady pace. "
        "[[note: Hesitations and restarts break fluency]] They cost you. "
        "[[note: Speed costs marks]] Fast loses. [[ask]] " + CHECK,
    )
    texts = [i.text for i in turn.reveals]
    assert "Hesitations and restarts break fluency" not in texts and "Speed costs marks" in texts
    assert f"Question: {CHECK}" in texts


def test_the_lab_finisher_writes_the_question_the_same_way():
    engine = LessonEngine(blueprint())
    turn = speak(
        engine,
        _asking(engine),
        "Speed is not it. [[ask: Which matters most?]] So what matters most to you?",
    )
    assert [i.text for i in turn.reveals] == ["Question: Which matters most?"]
    assert all(i.id.startswith("ask") for i in turn.reveals)
    assert "[[" not in turn.speech


def test_the_hand_over_question_goes_up_as_spoken_when_the_model_forgot_the_mark():
    # Live, 18 Oct 2026: the turn ended on "In your own words, what does it mean...?" with
    # no [[ask]], and no question line was drawn. Every question the tutor asks is on the
    # board (TCY): the sentence itself goes up, as spoken.
    async def run() -> tuple[list[str], str]:
        live, state, _waits = _live()
        await begin(live)
        out = await _turn(
            live,
            "TONE: cheerful\nSteady wins. In your own words, what does it mean to cover the "
            "key elements, rather than just naming things you see?",
        )
        return _written(state.document.log), out

    written, out = asyncio.run(run())
    assert out.endswith(
        "[[ask]] In your own words, what does it mean to cover the key elements, rather "
        "than just naming things you see?"
    )
    assert written == [
        "note:Question: In your own words, what does it mean to cover the key elements, "
        "rather than just naming things you see?"
    ]

    # With the model's own short form nothing is marked twice: the short form is drawn.
    async def marked() -> tuple[list[str], str]:
        live, state, _waits = _live()
        await begin(live)
        out = await _turn(
            live, "TONE: cheerful\nSteady wins. [[ask: Key elements, in your words?]] In your "
            "own words, what does it mean to cover the key elements?",
        )
        return _written(state.document.log), out

    written, out = asyncio.run(marked())
    assert out.count("[[ask") == 1
    assert written == ["note:Question: Key elements, in your words?"]
