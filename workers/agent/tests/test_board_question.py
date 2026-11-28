"""A question goes on the board as a short line, and its voice asks it whole.

TCY's reviewer, after the production sessions of 6 Nov 2026: "really long questions are
written on the board". A check the tutor writes live has no compiled board form, and the
question line held the whole spoken asking, its lead-in, a case told again and its
instructions included. The tutor now writes the line itself, in its ask mark
(``[[ask: its board line]]``, ``prompts.ASK_LINE``), and code holds it to the asked
question's own words and to the board's width (``board_speech.board_question``); with no
line of its own, the line is the asking's question sentences. The check still opens on the
whole asking, which the answer is graded against, and the notes print the line as the
check's Quick check.

Each long line below is one those sessions wrote, the tutor's words only: the production
sessions ff773dfd, c63a6205 and 5fcabc3a (6 Nov, ``question_written``) and the live sessions
c1011c5e and c9c94fa7 (5 Nov), replayed on their own plans.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

import test_session_c9c94fa7 as c9c94fa7
import test_session_c1011c5e as c1011c5e
from tutor_agent.continuous_board import note_rows
from tutor_agent.lesson.board_speech import (
    FORM_NOT_ITS_WORDS,
    FORM_NOTHING_ASKED,
    FORM_TOO_WIDE,
    LINE_MODEL,
    LINE_QUESTION,
    LINE_SPOKEN,
    QUESTION_LABEL,
    BoardQuestion,
    board_asking,
    board_question,
    fits_a_board_line,
)
from tutor_agent.lesson.turns import finish_turn

#: (a question line a session wrote, the asking whole; a board line in its own words, as
#: the card asks the tutor to write one).
LONG_LINES = (
    # ff773dfd, turn 11 (t1k, the poem's check).
    (
        "In that light, tell me two things you would listen for in the poem, and say whether "
        "you think something tiny falling could be the turning point for the speaker's mood.",
        "Two things to listen for, and the turning point?",
    ),
    # c63a6205, turn 19 (t1c2k).
    (
        "Using that case, tell me the conditions of the task and what happens when the "
        "candidate pauses to plan.",
        "Conditions, and what happens on a pause to plan?",
    ),
    # 5fcabc3a, turn 7 (t2c3k), and asked three times again in other words.
    (
        "Which of the two is the stronger response on Content, and what is it about that one "
        "that makes it stronger?",
        "Which is stronger on Content, and why?",
    ),
    # 5fcabc3a, turn 13.
    (
        "Which delivery groups the words into meaningful phrases with stress on the key "
        "information, and no hesitation, repetition or false start, and what in that "
        "delivery shows it?",
        "Which delivery is phrased and stressed, and why?",
    ),
    # c1011c5e, turn 2 (t1c1k).
    (
        "So, on that case: why does reading every label and number from left to right miss "
        "what the task actually asks you to do, and what should the learner do with an "
        "academic visual instead?",
        "Why does reading every label miss the task, and what instead?",
    ),
    # c9c94fa7, turn 20 (t3k).
    (
        "From that pie chart, what would you give as the main feature, which two or three "
        "key points would you say, and why would you leave the rest out?",
        "Main feature, two or three key points, and why leave the rest out?",
    ),
)


def _rows(text: str) -> int:
    return note_rows(f"{QUESTION_LABEL} {text}")


@pytest.mark.parametrize(("asked", "line"), LONG_LINES)
def test_each_long_line_goes_up_as_the_line_the_tutor_writes_in_its_mark(
    asked: str, line: str,
) -> None:
    assert board_question(asked, line) == BoardQuestion(line, LINE_MODEL)
    assert not fits_a_board_line(asked)
    assert _rows(line) < _rows(asked)


def test_with_no_line_of_its_own_the_line_is_the_askings_question_sentences() -> None:
    # c63a6205, turn 10 (t1c1k): the case told again, then the question; the check
    # opened on the question alone, and the line wrote both.
    retold = "In that case, the candidate gives back the right meaning in different words."
    question = "Why does that not meet what Repeat Sentence asks of the candidate?"
    assert board_question(f"{retold} {question}") == BoardQuestion(question, LINE_QUESTION)
    # A lead-in before two questions: both questions, nothing of the lead-in.
    two = ("Which learner is doing what Describe Image asks for, and why? What is the other "
           "one doing wrong?")
    assert board_question(f"Look at the two of them again. {two}") == BoardQuestion(
        two, LINE_QUESTION,
    )
    # One question sentence, however long, is the question: code cuts no word of it.
    asked, _line = LONG_LINES[2]
    assert board_question(asked) == BoardQuestion(asked, LINE_SPOKEN)
    # An asking in instructions is its own question (c1011c5e, 8.1).
    assert board_question(c1011c5e.ASKED_8_1) == BoardQuestion(
        c1011c5e.ASKED_8_1, LINE_SPOKEN,
    )
    assert board_question("") == BoardQuestion("", LINE_SPOKEN)


def test_a_line_with_words_of_its_own_is_a_new_question_and_is_refused() -> None:
    asked, _line = LONG_LINES[2]
    refused = board_question(asked, "Which response sounds more fluent?")
    assert refused == BoardQuestion(asked, LINE_SPOKEN, FORM_NOT_ITS_WORDS)
    # A number the voice never said is not written either.
    asked = "How long do you get to prepare, and what do you do first?"
    assert board_question(asked, "25 seconds: what do you do first?").refused == (
        FORM_NOT_ITS_WORDS
    )
    # Another inflection or a question word of its own is the question's own words.
    assert board_question(asked, "How long to prepare, and what first?").source == LINE_MODEL
    assert board_question(
        "What tense would you describe that diagram in?", "Which tense describes it?",
    ).source == LINE_MODEL
    # A line with nothing asked after it puts nothing up.
    assert board_question("", "Which tense fits?") == BoardQuestion(
        "", LINE_SPOKEN, FORM_NOTHING_ASKED,
    )
    # A mark with no words of the question in it is no line.
    assert board_question(asked, "?").refused == FORM_NOT_ITS_WORDS


def test_a_line_wider_than_the_board_goes_up_only_when_no_longer_than_the_question() -> None:
    asked = ("Look at the chart again, and think about the time it shows in its title. "
             "Which tense fits?")
    wide = "Look at the chart again, think about the time it shows: which tense fits?"
    assert not fits_a_board_line(wide)
    assert board_question(asked, wide) == BoardQuestion(
        "Which tense fits?", LINE_QUESTION, FORM_TOO_WIDE,
    )
    asked, line = LONG_LINES[4]
    assert not fits_a_board_line(line)
    assert board_question(asked, line).text == line  # wider, but shorter than the asking


def test_a_mark_written_after_its_question_holds_its_line_to_that_question() -> None:
    # Nothing said after the mark: the line is held to the question said before it, which
    # the check opens on then (``LessonEngine._heard_question``).
    said = "Look at the chart again. Which tense fits, and why? [[ask: Which tense fits?]]"
    assert board_asking(said) == "Which tense fits, and why?"
    assert board_question(board_asking(said), "Which tense fits?").source == LINE_MODEL
    assert board_asking("Tell me which tense fits. [[ask]]") == "Tell me which tense fits."
    assert board_asking("No mark here. Which tense fits?") == ""
    # Said after it, the asking is what follows the mark.
    assert board_asking("Look again. [[ask: Which tense?]] Which tense fits?") == (
        "Which tense fits?"
    )


# -- the live session and the lab, on c1011c5e's own plan -------------------------------------

#: 8.1's board line, as the card asks the tutor to write it in its mark.
LINE_8_1 = "Top-scoring or not, and which words decide it?"
SPOKEN_8_1 = c1011c5e.SPOKEN["8.1"].replace(
    "made for practice.  Read it,", f"made for practice.  [[ask: {LINE_8_1}]] Read it,",
)
#: 10.1's: what the learner is to do with the case's own question read aloud.
LINE_10_1 = "Answer both for your own description."
SPOKEN_10_1 = c1011c5e.SPOKEN["10.1"].replace(
    "  Answer both", f"  [[ask: {LINE_10_1}]] Answer both",
)


def _recorded(target: Any) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    target._brain = lambda event, **fields: events.append({"event": event, **fields})
    return events


def test_8_1s_line_is_the_tutors_and_its_check_hears_the_whole_asking() -> None:
    assert SPOKEN_8_1 != c1011c5e.SPOKEN["8.1"]
    live, publisher = c1011c5e._live()
    beat = c1011c5e._to(live.engine, "8.1")
    events = _recorded(live)
    asyncio.run(c1011c5e._speak(live, beat, SPOKEN_8_1))
    assert c1011c5e._line(publisher) == f"Question: {LINE_8_1}"
    (written,) = [e for e in events if e["event"] == "question_written"]
    assert written["text"] == LINE_8_1 and written["source"] == LINE_MODEL
    # The voice asked it whole, and the check opens on, and grades, the whole asking.
    assert live.engine.pending_question == c1011c5e.ASKED_8_1
    asked = live.engine.checks_asked()[-1]
    assert asked["question"] == c1011c5e.ASKED_8_1 and asked["line"] == LINE_8_1
    # Asked again, the line already up is found by the question as heard.
    assert live.engine.question_line(c1011c5e.ASKED_8_1) == f"Question: {LINE_8_1}"


def test_10_1s_line_stands_under_its_case_and_keeps_the_case_in_view() -> None:
    live, publisher = c1011c5e._live()
    beat = c1011c5e._to(live.engine, "10.1")
    asyncio.run(c1011c5e._speak(live, beat, SPOKEN_10_1))
    assert c1011c5e._line(publisher) == f"Question: {LINE_10_1}"
    board = " ".join(c1011c5e._texts(publisher))
    assert board.count("Did every sentence fit this image?") == 1
    assert board.index("Did every sentence fit this image?") < board.index("Question:")
    rows = [op for op in c1011c5e._ops(publisher)
            if op.get("op") == "text" and str(op.get("text", "")).startswith("Question:")]
    assert rows and all("caseTop" in row for row in rows)
    assert live.engine.pending_question == c1011c5e.ASKED_10_1


def test_a_line_that_is_not_the_questions_words_is_refused_and_the_asking_goes_up() -> None:
    live, publisher = c1011c5e._live()
    beat = c1011c5e._to(live.engine, "8.1")
    events = _recorded(live)
    invented = "Does it score 90 on Content?"
    asyncio.run(c1011c5e._speak(live, beat, SPOKEN_8_1.replace(LINE_8_1, invented)))
    assert c1011c5e._line(publisher) == f"Question: {c1011c5e.ASKED_8_1}"
    (refused,) = [e for e in events if e["event"] == "ask_form_refused"]
    assert refused["form"] == invented and refused["reason"] == FORM_NOT_ITS_WORDS


def test_the_lab_writes_the_same_lines_and_hears_the_same_askings() -> None:
    for turn, said, line, asked in (
        ("8.1", SPOKEN_8_1, LINE_8_1, c1011c5e.ASKED_8_1),
        ("10.1", SPOKEN_10_1, LINE_10_1, c1011c5e.ASKED_10_1),
    ):
        lesson = c1011c5e.engine()
        beat = c1011c5e._to(lesson, turn)
        finished = finish_turn(lesson, beat, c1011c5e._spoken(said))
        (written,) = [item.text for item in finished.reveals if item.id.startswith("ask")]
        assert written == f"Question: {line}", turn
        assert lesson.pending_question == asked, turn
        assert lesson.checks_asked()[-1]["line"] == line, turn


def test_c9c94fa7s_case_told_again_after_the_mark_stays_off_the_line() -> None:
    # 2.1 as the session spoke it: [[ask]], the case told again in the tutor's words, then
    # the question. The line is the question; the check hears what the learner heard.
    lesson = c9c94fa7.engine()
    beat = c9c94fa7._to(lesson, "2.1")
    said = c9c94fa7.TURNS["2.1"]["text"]
    assert "[[ask]] This learner has a chart" in said
    finished = finish_turn(lesson, beat, c9c94fa7._spoken(said))
    (written,) = [item.text for item in finished.reveals if item.id.startswith("ask")]
    assert written == f"Question: {c9c94fa7.ASKED_2_1}"
    assert lesson.pending_question.startswith("This learner has a chart")
    assert lesson.pending_question.endswith(c9c94fa7.ASKED_2_1)
