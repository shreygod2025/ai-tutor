"""The fidelity guard in the live stream (``LiveLesson.stream``, REDESIGN 4.1), on a v3
lesson taught by the real engine: a sentence the guard cuts is never spoken or drawn, a cut
hand-over question is followed by the ask repair, a turn cut whole has no permitted speech,
and a lesson with nothing to hold a number to (no numbers in its ``fidelity`` block, no
document) is read and has nothing cut.

The lesson is lane A's Read Aloud fixture: its document gives 30-40 seconds to prepare and
lists the scoring areas Content, Pronunciation, Oral Fluency."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from support import BRAIN, _Document, _lines, _live
from test_blueprint_v3 import fixture
from tutor_agent.expression import ExpressionProtocolError
from tutor_agent.lesson.live import LiveLesson, lesson_plan
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import guard_speech, turn_guard
from tutor_agent.ports import LessonPlan

OPENING = "I have tried it twice. Fluency is my problem."
INVENTED = "You have 35 seconds to prepare."
QUOTED = 'Which word is stressed in "The weather was lovely yesterday"?'
#: A case the document does not hold, set up for the question after it (the 4 Nov trial,
#: Read Aloud knows-early turn 6).
SETUP = "Say a candidate reads the whole passage in 20 seconds but stumbles."
#: A teaching turn heard to its end, and the turn that hands a question over.
HEARD = "That is the idea of this part."


def lesson() -> tuple[LiveLesson, list[str]]:
    plan, source = fixture("read-aloud")
    cards: list[str] = []

    async def start_reply(card: str, **_: Any) -> None:
        cards.append(card)

    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=_Document(),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )
    live = LiveLesson(
        plan, state=state, learner_name="Asha", session_seconds=None,
        start_reply=start_reply, schedule=lambda coro: coro.close(), session_id="test",
        source=source,
    )
    return live, cards


async def placed(live: LiveLesson) -> None:
    """The greeting heard and the opening answer read privately: the place turn current."""
    await live.start()
    live.user_turn(OPENING)
    live.current = accept_assessment(
        live.engine, live.current, json.dumps({"claims": [], "credits": []}),
    )


async def teaching(live: LiveLesson) -> None:
    """The lesson's first teaching turn current: the place turn, which says t1's brief
    chunks in passing and asks nothing, as when the lesson cannot lead on to the next
    target's asking in the same turn (``LessonEngine._lead_on``): t2 opens on its case in a
    turn of its own."""
    live.engine._lead_on = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    await placed(live)
    assert live.current.kind == "place" and not live.current.waits
    assert live.current.then is not None and live.current.then.briefs


async def at_handover(live: LiveLesson) -> None:
    """Taught up to the turn that hands its first check over."""
    await teaching(live)
    for _ in range(10):
        if live.current.waits:
            return
        await live.tutor_final(HEARD, interrupted=False)
    raise AssertionError("no turn ever handed a check over")


async def chunks(parts: list[str]) -> AsyncIterator[str]:
    for part in parts:
        yield part


async def say(live: LiveLesson, text: str, *, labelled: bool = False) -> str:
    return "".join([p async for p in live.stream(chunks([text]), labelled=labelled)])


def test_a_sentence_the_guard_cuts_is_never_spoken_and_is_logged(caplog) -> None:
    caplog.set_level("INFO", logger=BRAIN)

    async def run() -> str:
        live, _cards = lesson()
        await teaching(live)
        return await say(live, f"That is the idea. {INVENTED} Keep the reading steady.")

    out = asyncio.run(run())
    assert "35" not in out and "That is the idea." in out and "Keep the reading steady." in out
    (cut,) = _lines(caplog, "fidelity_cut")
    assert cut["kind"] == "number" and cut["value"] == "35" and cut["unit"] == "time"
    assert cut["sentence"] == INVENTED
    (checked,) = _lines(caplog, "fidelity_checked")
    assert checked["sentences"] == "3" and checked["cut"] == "1"


def test_an_item_put_in_a_place_the_document_does_not_give_it_is_cut(caplog) -> None:
    caplog.set_level("INFO", logger=BRAIN)

    async def run() -> str:
        live, _cards = lesson()
        await teaching(live)
        return await say(live, "Pronunciation is the third scoring area. It is about sounds.")

    out = asyncio.run(run())
    assert "third" not in out and "It is about sounds." in out
    (cut,) = _lines(caplog, "fidelity_cut")
    assert cut["kind"] == "ordinal" and cut["item"] == "pronunciation" and cut["position"] == "2"


def test_near_misses_are_spoken_as_written(caplog) -> None:
    caplog.set_level("INFO", logger=BRAIN)

    async def run() -> str:
        live, _cards = lesson()
        await teaching(live)
        return await say(
            live, "There are two things to notice. You normally have 30 to 40 seconds to "
            "prepare. Pronunciation is the second scoring area.",
        )

    out = asyncio.run(run())
    assert "two things" in out and "30 to 40 seconds" in out and "second scoring" in out
    assert _lines(caplog, "fidelity_cut") == []


def test_a_cut_hand_over_question_is_followed_by_the_ask_repair(caplog) -> None:
    caplog.set_level("INFO", logger=BRAIN)

    async def run() -> tuple[LiveLesson, str, list[str]]:
        live, cards = lesson()
        await at_handover(live)
        handing_over = live.current
        out = await say(live, f"Here is the idea. {QUOTED}")
        assert live._handover_cut is handing_over
        await live.tutor_final(out.strip(), interrupted=False)
        return live, out, cards

    live, out, cards = asyncio.run(run())
    assert "weather" not in out and "Here is the idea." in out
    (cut,) = _lines(caplog, "fidelity_cut")
    assert cut["kind"] == "quote" and cut["check"] == "yes"
    (handover,) = _lines(caplog, "handover_cut")
    (repair,) = _lines(caplog, "ask_repair")
    assert handover["beat"] == "teach" and repair["repair"] == "ask"
    # The ask repair is the lesson's next turn: the check put again on its own, its card
    # restating the check; nothing opened on the turn whose question was cut.
    assert live.current.kind == "ask" and live.current.waits and cards[-1] == live.current.card
    assert "CHECK " in live.current.card and "Here is the idea" not in live.current.card
    assert live.engine.open_check is None and _lines(caplog, "check_unheard")


def test_a_repair_whose_own_question_is_cut_opens_the_floor_on_its_check(caplog) -> None:
    caplog.set_level("INFO", logger=BRAIN)

    async def run() -> LiveLesson:
        live, _cards = lesson()
        await at_handover(live)
        heard = await say(live, f"Here is the idea. {QUOTED}")
        await live.tutor_final(heard.strip(), interrupted=False)
        assert live.current.kind == "ask"
        heard = await say(live, f"Let me ask again. {QUOTED}")
        await live.tutor_final(heard.strip(), interrupted=False)
        return live

    live = asyncio.run(run())
    repairs = _lines(caplog, "ask_repair")
    assert [r.get("repair") for r in repairs] == ["ask", None]
    assert repairs[-1]["held"] == "the repair's own question was cut"
    # Not repaired again, and nothing stalls: the floor opens on the check all the same, with
    # no question heard (code words none of its own), and the learner's next words are read
    # against that check.
    assert live.current.kind == "ask" and repairs[-1]["floor_open"] == "yes"
    check = live.engine.open_check
    assert live.engine.floor_open and check is not None and check.question == ""
    assert repairs[-1]["check"] == check.check_id == live.engine.pending_check
    reply = live.engine.on_learner("sorry, what was the question?")
    assert reply.kind == "grade" and reply.question_id == check.check_id


def test_a_question_that_is_spoken_brings_no_repair(caplog) -> None:
    caplog.set_level("INFO", logger=BRAIN)

    async def run() -> None:
        live, _cards = lesson()
        await at_handover(live)
        out = await say(live, "Here is the idea. Which word would you stress first?")
        assert live._handover_cut is None
        await live.tutor_final(out.strip(), interrupted=False)

    asyncio.run(run())
    assert _lines(caplog, "ask_repair") == [] and _lines(caplog, "handover_cut") == []


def test_a_quote_is_read_only_in_the_check_it_hands_over() -> None:
    """In a teaching sentence of the turn that hands over, a quotation is not the check's:
    it is spoken; in the question it hands over, it is cut. In a teaching turn that hands
    nothing over, it is not read at all."""

    async def run() -> tuple[str, str]:
        live, _cards = lesson()
        await teaching(live)
        teach = await say(live, f"Someone might ask: {QUOTED}")
        await at_handover_from(live)
        hand_over = await say(
            live, 'Someone might say "The weather was lovely yesterday" here. '
            "What do you notice first?",
        )
        return teach, hand_over

    async def at_handover_from(live: LiveLesson) -> None:
        for _ in range(10):
            if live.current.waits:
                return
            await live.tutor_final(HEARD, interrupted=False)

    teach, hand_over = asyncio.run(run())
    assert "weather was lovely" in teach
    assert "weather was lovely" in hand_over and "What do you notice first?" in hand_over


def test_a_turn_the_guard_cuts_whole_has_no_permitted_speech() -> None:
    """Every sentence cut: the stream raises the protocol error the expression path takes
    for a turn with nothing speakable (a repair while nothing was heard, then the turn's
    boundary), never a silent turn."""

    async def run() -> None:
        live, _cards = lesson()
        await teaching(live)
        await say(live, f"TONE: calm\n<speech>{INVENTED}</speech>", labelled=True)

    with pytest.raises(ExpressionProtocolError, match="no permitted speech"):
        asyncio.run(run())


def test_a_lesson_with_nothing_to_hold_a_number_to_is_read_and_has_nothing_cut(caplog) -> None:
    """The guard is conservative: with no number in the plan's ``fidelity`` block and no
    document, the part of it that reads numbers is off."""
    caplog.set_level("INFO", logger=BRAIN)

    async def run() -> str:
        live, _state, _waits = _live()
        assert not live.engine.blueprint.fidelity.numbers and live.engine.source is None
        await live.start()
        await live.begin(live.engine.opening())
        return await say(live, f"That is the idea. {INVENTED}")

    assert INVENTED in asyncio.run(run())
    assert _lines(caplog, "fidelity_cut") == []
    (checked,) = _lines(caplog, "fidelity_checked")
    assert checked["sentences"] == "2" and "cut" not in checked


def test_inputs_that_cannot_be_read_never_stop_the_turn(caplog) -> None:
    async def run() -> str:
        live, _cards = lesson()
        await teaching(live)

        def broken(_beat: Any) -> Any:
            raise RuntimeError("no plan")

        live.engine.fidelity_inputs = broken
        return await say(live, f"That is the idea. {INVENTED}")

    assert INVENTED in asyncio.run(run())
    assert any("fidelity inputs not read" in r.getMessage() for r in caplog.records)


def test_the_guard_reads_the_whole_document_for_a_quote() -> None:
    """A check may quote the document beyond the move's own material: the session adds the
    lesson's source to what the engine gives the guard."""

    async def run() -> str:
        live, _cards = lesson()
        await at_handover(live)
        return await say(
            live, 'Which words in "Omissions, insertions and replacements" lower the score?',
        )

    assert "Omissions, insertions and replacements" in asyncio.run(run())


# -- one loop for the session and the lab ---------------------------------------------------


def _said(text: str) -> str:
    """What was said, the board marks apart: the stream marks the hand-over for the board."""
    return " ".join(re.sub(r"\[\[[^\]]*\]\]", " ", text).split())


@pytest.mark.parametrize("where, text", [
    ("teaching", f"That is the idea. {INVENTED} Keep the reading steady."),
    ("teaching", f"Someone might ask: {QUOTED} That one is not ours."),
    ("hand-over", f"Here is the idea. {INVENTED} {QUOTED}"),
    ("hand-over", "Here is the idea. Is it 35 seconds? No. Which word would you stress?"),
    ("hand-over", f"Here is the idea. {SETUP} How would that recording be scored?"),
    # An instruction the turn ends on is its hand-over, with words after it or not.
    ("hand-over", f"Here is the idea. {SETUP} Read it aloud now, in one go. "),
    ("hand-over", 'Read this aloud: "The weather was lovely yesterday." Then stop.'),
])
def test_the_lab_hears_what_the_stream_lets_through(where: str, text: str) -> None:
    """``turns.guard_speech`` (the lab's turn) and ``LiveLesson.stream`` run one loop: the
    same sentences cut, the same hand-over cut, whatever the chunks the text came in."""

    async def run() -> tuple[str, bool, str, bool]:
        live, _cards = lesson()
        await (teaching(live) if where == "teaching" else at_handover(live))
        guard, error = turn_guard(live.engine, live.current)
        assert error is None
        heard = guard_speech(guard, text)
        words = text.split(" ")
        pieces = [f"{w} " for w in words[:-1]] + [words[-1]]
        streamed = "".join([p async for p in live.stream(chunks(pieces))])
        return heard, guard.handover_cut, streamed, live._handover_cut is not None

    heard, cut, streamed, live_cut = asyncio.run(run())
    assert _said(heard) == _said(streamed) and cut == live_cut
    assert "35 seconds to prepare" not in heard
    if "weather" in text:
        # A quote is read in the question a check hands over, never in teaching.
        assert ("weather" in heard) == (where == "teaching") == (not cut)


def test_a_question_after_a_cut_setup_is_cut_and_the_ask_repair_follows(caplog) -> None:
    """The case the question was about was cut, so the question would dangle: it is cut
    with it, the turn hands nothing over and the check is put again on its own."""
    caplog.set_level("INFO", logger=BRAIN)

    async def run() -> tuple[LiveLesson, str, Any]:
        live, _cards = lesson()
        await at_handover(live)
        handing_over = live.current
        out = await say(live, f"Here is the idea. {SETUP} How would that recording be scored?")
        assert live._handover_cut is handing_over
        await live.tutor_final(out.strip(), interrupted=False)
        return live, out, handing_over

    live, out, handing_over = asyncio.run(run())
    assert out.strip() == "Here is the idea."
    cuts = _lines(caplog, "fidelity_cut")
    assert [c["kind"] for c in cuts] == ["number", "setup"] and cuts[1]["after"] == "number"
    (repair,) = _lines(caplog, "ask_repair")
    assert repair["repair"] == "ask" and live.current.kind == "ask" and live.current.waits
    assert live.engine.open_check is None and handing_over is not live.current


def test_a_teaching_turn_keeps_its_sentences_after_a_cut() -> None:
    async def run() -> str:
        live, _cards = lesson()
        await teaching(live)
        return await say(live, f"That is the idea. {SETUP} Why does that matter? It does.")

    out = asyncio.run(run())
    assert "Why does that matter?" in out and "20 seconds" not in out


# -- the session's view of a v3 plan ------------------------------------------------------


def test_the_cursor_reads_a_v3_plan() -> None:
    plan, _source = fixture("describe-image")
    base = LessonPlan(lesson_plan_id="plan", title="DI", locale="en", units=())
    units = lesson_plan(plan, base).units
    assert [unit.unit_id for unit in units] == [f"plan-{t.id}" for t in plan.targets]
    t1 = units[0]
    assert t1.steps[0].kind == "explain"
    # A live check has no written question: the cursor's check step shows its intent.
    assert t1.steps[1].prompt == plan.targets[0].target_check.intent
