"""Production, 9 Nov 2026, session 7185fde0 (Describe Image on 499bf65, compiler
2026-11-09.2): the board went up in batches, and the first check asked the learner to
picture a chart of their own.

The place turn's first sentence carried five notes of the part said in passing, every
token side by side right before it, as the card asked ("write their tokens together right
before that sentence, and each note goes up at once"); all five went up at one instant,
each written over the whole sentence, the pen on the last. The list "Image types" had its
seven tokens side by side before one sentence and went up the same way.

t2c1k is worked on the learner's own words; the card said "Make them use the idea on their
own words and experience", and with nothing of theirs to use the tutor asked "Picture a
graph, chart, map or photograph you know well. Tell me which one it is, name the two or
three main features you'd select, say how those features relate to each other, and why
reading every label wouldn't be the job." Its board line, "Choose an image type: main
features, how they relate, why not all labels", held words the question never says and was
refused, so the whole asking went up.
"""

from __future__ import annotations

from types import SimpleNamespace

from test_engine_v3 import owner_turns, started
from tutor_agent.lesson.prompts import ASK_LINE, TUTOR_SYSTEM, _instance_words


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_a_part_said_in_passing_has_each_notes_token_before_the_words_that_say_it() -> None:
    place, _asking = owner_turns(started())
    card = _flat(place.card)
    assert "IN PASSING FIRST, nothing asked on it" in card
    assert ("write each note's token right before the words of that sentence that say it, "
            "so the notes go up one after another as you say them, never two tokens side "
            "by side") in card
    assert "write their tokens together right before that sentence" not in card


def test_the_system_rules_put_each_token_before_its_own_words_never_side_by_side() -> None:
    rules = _flat(TUTOR_SYSTEM)
    assert "Each token sits right before the words that say what it writes" in rules
    assert 'a [[s2b1.1]] graph, a [[s2b1.2]] chart or a [[s2b1.3]] map' in rules
    assert "Two tokens never stand side by side" in rules
    assert "their tokens sit together right before" not in rules


def test_a_check_on_the_learners_own_words_never_asks_them_to_picture_one() -> None:
    learner = SimpleNamespace(check={"uses": "learner"}, last_words="", case=None,
                              instance=None, shows=False, examples=())
    words = _instance_words(learner)
    assert "about the lesson's own MATERIAL or what is on the board" in words
    assert ("never an image, chart, situation or person they would have to picture, recall "
            "or imagine") in words
    assert "experience" not in words
    answered = SimpleNamespace(**{**vars(learner), "last_words": "the big picture"})
    assert _instance_words(answered) == "what they just said"
    system = _flat(TUTOR_SYSTEM)
    assert ('Never ask them to imagine, picture or recall one ("Picture a chart you know '
            'well" is a scenario)') in system


def test_the_board_line_is_made_of_the_questions_own_words_or_not_written() -> None:
    assert ("Use only words you say in the question itself: a line with a word of its own is "
            "not written, and the whole question goes up instead.") in _flat(ASK_LINE)
