"""A learner who asks to end the lesson gets a short wrap-up and the goodbye, and nothing
more is asked of them (TCY, 23 Oct 2026, C7: "When I ask the tutor to end the session, it
sometimes continues asking additional questions rather than concluding the lesson").

The stop is made the moment its INTENT line is read and it holds: an agreement spoken
over, or one that could not be said at all, still ends in the wrap-up. A stop during the
wrap-up is the goodbye, never the wrap-up again. A stop inside a task is agreed to and
records no attempt. The wrap-up card asks nothing. Whether the tutor asked anyway is
measured (``asked_after_stop``), never acted on."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from support import (
    _Document,
    _request,
    blueprint,
    describe,
    present_speech,
    run_virtual,
    speak,
    teach_through,
    to_tasks,
)
from support import task_plan as plan
from tutor_agent.lesson.engine import GOODBYE, LessonEngine
from tutor_agent.lesson.live import PRESENCE_QUIET_S, LiveLesson
from tutor_agent.lesson.prompts import STOP_PREFACE, recap_card
from tutor_agent.lesson.turns import finish_turn


def _live() -> tuple[LiveLesson, list[str], list[int], list[Any]]:
    """A live lesson whose model turns are recorded by card, whose completions are
    counted, and whose scheduled work is kept to run."""
    cards: list[str] = []
    done: list[int] = []
    scheduled: list[Any] = []
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=_Document(),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )

    async def start_reply(card: str, **_: Any) -> None:
        cards.append(card)

    async def complete() -> None:
        done.append(1)

    live = LiveLesson(
        blueprint(), state=state, learner_name="Rakesh", session_seconds=None,
        start_reply=start_reply, schedule=scheduled.append, session_id="test",
        on_complete=complete,
    )
    return live, cards, done, scheduled


async def _drain(scheduled: list[Any]) -> None:
    while scheduled:
        await scheduled.pop(0)


def _stopped_mid_recap(engine: LessonEngine, *, via_stop: bool) -> Any:
    """The lesson reaches the wrap-up (the learner's stop, or its own end) and the learner
    speaks over it after its first sentence."""
    if via_stop:
        speak(engine, engine.opening())
        beat = engine.on_learner("let's stop here for today")
        recap = speak(engine, beat, "INTENT: stop\nVERDICT: question\nSure.").next_beat
    else:
        recap = teach_through(engine)
    assert recap is not None and recap.kind == "recap"
    finish_turn(engine, recap, "Today you learned to keep a steady pace.", interrupted=True)
    assert engine.stage == "recap" and not engine.finished
    return recap


def test_a_stop_read_in_the_headers_holds_when_its_agreement_is_spoken_over():
    engine = LessonEngine(blueprint())
    speak(engine, engine.opening())
    beat = engine.on_learner("end the session please")
    assert engine.steers("stop")  # made when the INTENT line is read, before any speech
    assert engine.stage == "recap" and engine.move_held
    finish_turn(engine, beat, "INTENT: stop\nVERDICT: question\nSure, we", interrupted=True)
    assert engine.move_held and engine.stage == "recap"
    taken = engine.on_learner("thanks")
    assert taken.kind == "recap" and STOP_PREFACE in taken.card
    speak(engine, taken, "Today you learned to keep a steady pace.")
    assert engine.finished


def test_a_stop_whose_agreement_could_not_be_said_gives_the_wrap_up_not_say_it_again():
    """No permitted speech came for the agreement (the expression failed): the session
    does not ask them to say it again; the wrap-up the stop made is given."""
    async def run() -> None:
        live, cards, done, scheduled = _live()
        engine = live.engine
        speak(engine, engine.opening())
        live.user_turn("can we end the session now?")
        agreement = live.current

        async def chunks():
            for part in ["INTENT: stop\nVERDICT: question\nTONE: warm\n", "Sure"]:
                yield part

        [piece async for piece in live.stream(chunks())]
        assert engine.stage == "recap" and engine.move_held
        live.expression_failed, live.expression_failed_beat = True, agreement
        await live.expression_exhausted()
        assert engine.move_held  # the turn was settled unheard; the stop still holds
        assert await live.end_owed(agreement)
        assert live.current.kind == "recap" and STOP_PREFACE in cards[-1]
        await live.tutor_final("Today you learned to keep a steady pace.", interrupted=False)
        await _drain(scheduled)
        assert engine.finished and done == [1]

    asyncio.run(run())


def test_when_the_wrap_up_itself_cannot_be_said_the_goodbye_comes_never_a_loop():
    engine = LessonEngine(blueprint())
    recap = teach_through(engine)
    finish_turn(engine, recap, "", interrupted=True)  # the wrap-up's expression failed
    owed = engine.owed_ending(recap)
    assert owed is not None and owed.kind == GOODBYE and engine.finished
    # Away from the end, nothing is owed: the session asks them to say it again.
    other = LessonEngine(blueprint())
    speak(other, other.opening())
    assert other.owed_ending(other.last_beat) is None


def test_a_stop_during_the_recap_is_the_goodbye_with_no_second_recap():
    for via_stop in (True, False):
        engine = LessonEngine(blueprint())
        _stopped_mid_recap(engine, via_stop=via_stop)
        reply = engine.on_learner("no, that's enough, I have to go")
        assert reply.kind == "reply" and reply.listens
        turn = speak(engine, reply, "INTENT: stop\nTONE: warm\nOf course, take care.")
        assert turn.speech == "Of course, take care."
        assert turn.next_beat is not None and turn.next_beat.kind == GOODBYE
        assert not turn.next_beat.card and engine.finished


def test_a_stop_during_the_recap_ends_the_live_lesson_once_with_no_more_cards():
    async def run() -> None:
        live, cards, done, scheduled = _live()
        engine = live.engine
        live.current = teach_through(engine)
        await live.tutor_final("Today you learned", interrupted=True)
        live.user_turn("okay stop, bye")

        async def chunks():
            for part in ["INTENT: stop\nTONE: warm\n", "Bye for now."]:
                yield part

        heard = "".join([piece async for piece in live.stream(chunks())])
        before = len(cards)
        await live.tutor_final(heard, interrupted=False)
        await _drain(scheduled)
        assert engine.finished and done == [1] and len(cards) == before

    asyncio.run(run())


def test_a_stop_during_the_recap_spoken_over_still_ends_with_a_last_word_back():
    engine = LessonEngine(blueprint())
    _stopped_mid_recap(engine, via_stop=False)
    reply = engine.on_learner("stop, I'm done")
    assert engine.steers("stop") and engine.finished and engine.move_held
    finish_turn(engine, reply, "INTENT: stop\nTONE: warm\nSure, b", interrupted=True)
    last = engine.on_learner("thank you")
    assert last.kind == "reply" and "download" in last.card and engine.moved_unspoken is last
    assert speak(engine, last, "You're welcome.").next_beat is None and engine.finished


def test_a_stop_inside_a_task_is_agreed_to_and_wrapped_up_with_no_attempt_recorded():
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    selected, done = _request(engine, "let's stop here, I have to go", "stop")
    assert "code has moved the lesson" in selected.card and not selected.board
    assert not selected.attempt_recorded and not selected.allows_praise
    assert done.speech == "Sure."
    assert done.next_beat is not None and done.next_beat.kind == "recap"
    assert STOP_PREFACE in done.next_beat.card
    assert not any(":task:" in qid for qid in engine.learning_evidence.questions)
    speak(engine, done.next_beat, "Today you described the process.")
    assert engine.finished


def test_the_recap_card_ends_the_lesson_and_asks_nothing():
    engine = LessonEngine(blueprint())
    card = recap_card(engine.blueprint, [engine.recap_board()], "Rakesh", unreached=["Pace"])
    for words in (
        "no question of any kind", "no check-in", "'any questions?'", "no offer of more",
        "The goodbye is said for you",
    ):
        assert words in card
    # Parts left behind are what to pick up, never a promise that a session carries on.
    assert "They went past these" in card and "never as a promise" in card
    stopped = recap_card(
        engine.blueprint, [engine.recap_board()], "", unreached=["Pace"], stopped=True,
    )
    assert "They chose to stop before these" in stopped


def test_parts_not_reached_are_named_as_names_never_joined_into_a_claim():
    # 3 Nov 2026 lab (Read Aloud, weak learner): the recap listed "The three scoring
    # areas; Fluency: ...; Thought groups ..." and the tutor said "the three scoring areas,
    # fluency, thought groups and clear pronunciation", which the document never says.
    engine = LessonEngine(blueprint())
    card = recap_card(
        engine.blueprint, [engine.recap_board()], "Rakesh",
        unreached=["The three scoring areas", "Thought groups, not word-by-word reading"],
    )
    assert '"The three scoring areas"; "Thought groups, not word-by-word reading"' in card
    assert "never what the part holds, and never join names into a claim" in card


def test_after_a_stop_the_wrap_up_card_names_what_was_left_as_their_choice():
    engine = LessonEngine(blueprint())
    speak(engine, engine.opening())
    beat = engine.on_learner("I need to stop now")
    recap = speak(engine, beat, "INTENT: stop\nVERDICT: question\nSure.").next_beat
    assert recap is not None and STOP_PREFACE in recap.card
    assert "They chose to stop before these" in recap.card
    assert "Thought groups" in recap.card.split("They chose to stop before these", 1)[1]


def test_a_question_reached_while_the_lesson_ends_is_logged_and_changes_nothing(caplog):
    async def run() -> None:
        live, _cards, _done, _scheduled = _live()
        engine = live.engine
        # A wrap-up after a stop asks nothing (one at the lesson's own end asks what they
        # will practise).
        speak(engine, engine.opening())
        beat = engine.on_learner("I need to stop now")
        live.current = speak(engine, beat, "INTENT: stop\nVERDICT: question\nSure.").next_beat
        assert live.current.kind == "recap" and not live.current.waits
        where = (engine.stage, engine.floor_open, engine.pending_question)
        with caplog.at_level(logging.INFO, logger="tutor-agent.brain"):
            await live.board_token("ask")
            await live.board_token("followup: Any questions?")
        assert (engine.stage, engine.floor_open, engine.pending_question) == where

    asyncio.run(run())
    lines = [r.getMessage() for r in caplog.records if "asked_after_stop" in r.getMessage()]
    assert len(lines) == 2 and "beat=recap" in lines[0] and "stage=recap" in lines[0]


def test_the_end_offer_question_is_not_counted_as_asked_after_a_stop(caplog):
    async def run() -> None:
        live, _cards, _done, _scheduled = _live()
        engine = live.engine
        recap = teach_through(engine)
        finish_turn(engine, recap, "Today you learned", interrupted=True)
        live.user_turn("can you give me one more example?")
        assert live.current.waits  # this turn ends on the end offer
        with caplog.at_level(logging.INFO, logger="tutor-agent.brain"):
            await live.board_token("ask")

    asyncio.run(run())
    assert "asked_after_stop" not in caplog.text


@pytest.mark.parametrize("answers", [True, False])
def test_a_recap_at_the_lessons_end_waits_for_what_they_will_practise_then_the_goodbye(
    answers: bool,
) -> None:
    """The recap at the lesson's own end asks what they will practise: their answer is met
    in a line and then the goodbye; a room that stays quiet for presenceQuietSeconds hears
    the goodbye anyway, never left waiting for the session clock."""

    async def run() -> tuple[list[int], list[str]]:
        live, cards, done, scheduled = _live()
        engine = live.engine
        live.started = True
        recap = teach_through(engine)
        assert recap.kind == "recap" and recap.waits
        live.current = recap
        await live.tutor_final("That's today. What will you practise first?", interrupted=False)
        await _drain(scheduled)
        assert engine.closing_open and done == []
        if answers:
            card = live.user_turn("The pauses at commas.")
            assert "wish them well with that practice" in card and done == []
            await live.tutor_final("Good luck with it.", interrupted=False)
        else:
            await asyncio.sleep(PRESENCE_QUIET_S + 1)
        await _drain(scheduled)
        return done, cards

    done, _cards = run_virtual(run())
    assert done == [1]
