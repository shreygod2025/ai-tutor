"""A teaching turn the learner spoke over is carried on from what they heard of it, never
said again from the top (TCY #10; live, 10 Nov 2026: barge-in kept the lesson's place but
the turn that answered the learner taught the move again from its start).

What they heard comes from the voice itself: the turn's end, cut where the voice was
stopped (``after_tutor(..., interrupted=True)``), or, when their words are read before
that end is settled, the captions released in time with the voice
(``TutorCaptionOutput``'s ``heard``, ``LiveLesson.audible``, ``LessonEngine.spoken_over``).
The reply meets what they said, then carries the move on from that point.
"""

from __future__ import annotations

import asyncio

from support import blueprint, live_for, speak
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.turns import finish_turn

HEARD = "Here's why speed is not the goal: the examiner listens for"
CARRY = "carry the move on from exactly that point"


def test_the_reply_carries_the_move_on_from_where_the_voice_was_cut() -> None:
    engine = LessonEngine(blueprint())
    finish_turn(engine, engine.opening(), HEARD, interrupted=True)
    reply = engine.on_learner("sorry, what does fluency mean?")
    assert reply.kind == "reply"
    assert f'They heard it up to here and no further: "...{HEARD}"' in reply.card
    assert CARRY in reply.card and "never start it from the top" in reply.card
    assert "Board items already written are not written again" in reply.card
    # The move is still the one it picks back up: s1c2 and its check.
    turn = speak(engine, reply, "INTENT: question\nIt means smooth flow. Now, the idea?")
    assert engine.pending_check == "s1c2k" and turn.next_beat is None
    # Heard to its end, the move is whole again: nothing is carried any more.
    assert engine._move_heard == ""


def test_a_reply_spoken_over_again_carries_on_from_what_was_heard_of_both() -> None:
    engine = LessonEngine(blueprint())
    finish_turn(engine, engine.opening(), HEARD, interrupted=True)
    reply = engine.on_learner("wait, what?")
    finish_turn(engine, reply, "INTENT: question\nIt means smooth flow. And the examiner",
                interrupted=True)
    again = engine.on_learner("sorry, one more thing")
    assert "It means smooth flow. And the examiner" in again.card and CARRY in again.card


def test_words_read_before_the_cut_turn_ended_carry_it_on_from_its_captions() -> None:
    """The learner's turn can be read before the cut turn's end is handled on the turn
    lane (its end then comes late and moves nothing): what the captions had released is
    what they heard."""
    live, _state = live_for(blueprint())
    beat = live.engine.opening()
    live.current = beat
    live.audible("Here's why speed is not")
    card = live.user_turn("what does fluency mean?")
    assert card is not None and '"...Here\'s why speed is not"' in card and CARRY in card


def test_a_turn_heard_to_its_end_carries_nothing_on() -> None:
    engine = LessonEngine(blueprint())
    engine.spoken_over(engine.opening(), "")
    assert engine._move_heard == ""
    first = engine.opening()
    speak(engine, first)
    assert engine._move_heard == ""


def test_the_caption_output_tells_the_lesson_what_has_been_heard() -> None:
    from support import FakeParticipant
    from tutor_agent.livekit_session import TutorCaptionOutput
    from tutor_agent.publish import EnvelopePublisher

    class _Room:
        def __init__(self) -> None:
            self.local_participant = FakeParticipant()

    publisher = EnvelopePublisher(_Room(), "s")
    queued: list = []
    heard: list[str] = []
    output = TutorCaptionOutput(publisher, queued.append, heard=heard.append)

    async def run() -> None:
        for word in ("Look ", "at ", "the ", "chart."):
            await output.capture_text(word)
            while queued:
                await queued.pop(0)

    asyncio.run(run())
    assert heard[-1] == "Look at the chart." and heard[0] == "Look "
