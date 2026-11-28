"""The turn that meets the opening answer starts the lesson, whatever the learner shared.

Live, 9 Nov 2026, local session 75ed9899 (Describe Image, rd/integration 543a9eb, a spoken
answer in three pieces): the welcome asked whether they mention every detail of a busy
chart; they said they try to say everything and run out of time. The place turn met it,
then asked "Tell me a little more about that. When you run out of time on a chart, is it
the speaking that's hard going, or is it choosing what to leave out?" and stopped: no
today, no first step. The standing rules for a feeling ("ask them ONE question about it,
and STOP") and for a need named in general terms ("ONE personal question") outweighed
the WHERE TO BEGIN card, and the check the turn was to hand over, t1c1k, opened on
"Tell me a little more about that.", so their answer to the personal question was graded
against a check they never heard.

The same session's t1k, a target check worked on the learner's own words, asked them to
"explain, in their own words, what Describe Image asks them to do and the at-a-glance
facts": recall, which the author and the review let through as the learner's own material.
"""

from __future__ import annotations

import test_session_c1011c5e as c1011c5e
from tutor_agent.lesson.compiler import AUTHOR_SYSTEM, REVIEW_SYSTEM
from tutor_agent.lesson.prompts import NEED_RULE, standing_rules


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_the_place_card_goes_on_through_every_step_whatever_they_shared() -> None:
    beat = c1011c5e._to(c1011c5e.engine(), "2.1")
    card = _flat(beat.card)
    assert beat.kind == "place"
    assert "Their reply answers your question, however personal it is" in card
    assert "this turn goes on through every step below" in card
    assert "It asks no question of its own about what they shared" in card
    assert card.index("goes on through every step below") < card.index("THE FIRST STEP")


def test_the_standing_rules_for_a_feeling_and_a_need_give_way_to_where_to_begin() -> None:
    rules = _flat(standing_rules())
    assert "For feeling (except on WHERE TO BEGIN, which starts the lesson whatever they" in rules
    need = _flat(NEED_RULE)
    assert ("on the turn that starts the lesson (WHERE TO BEGIN), say in one sentence which "
            "part of today's lesson is for it and go on, never with a question") in need
    assert need.index("WHERE TO BEGIN") < need.index("ONE personal question")


def test_a_check_on_the_learners_own_words_never_asks_them_to_say_back_what_was_taught() -> None:
    author, review = _flat(AUTHOR_SYSTEM), _flat(REVIEW_SYSTEM)
    assert ('"explain in your own words what the task asks" is recall' in author)
    assert ("using the capability on something of theirs, never saying back what was "
            "taught") in author
    assert ("A check worked on the learner's own words or experience is echo when what it asks "
            "of them is to say back what was taught") in review
