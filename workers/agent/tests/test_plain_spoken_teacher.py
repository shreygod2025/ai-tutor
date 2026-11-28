"""What the tutor is told about how it sounds and what it writes (TCY's feedback): plain,
literal words; a question asked plainly, never announced; feedback on what the learner said,
never a word about what a transcript cannot hold; a pen that marks only with a reason; a lesson
that takes the time it needs; and a task picture that is never pointed at when it is not there.
"""

from __future__ import annotations

from support import _target, answer, blueprint, describe, to_check
from tutor_agent.lesson.blueprint import Task
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.prompts import (
    TUTOR_SYSTEM,
    _task_shown_lines,
    time_line,
)
from tutor_agent.lesson.turns import agent_instructions
from tutor_agent.limits import LIVEKIT, SESSION


def test_the_tutor_speaks_plainly_with_no_figure_of_speech_of_its_own():
    # TCY: "too many figures of speech". The persona itself is written plainly, and the
    # chat around the content is literal too.
    assert "no metaphor, idiom or figure of speech of your own" in TUTOR_SYSTEM
    for phrase in ("remembers for life", "real fire", "warmth and slang", "Emotionally alive"):
        assert phrase not in TUTOR_SYSTEM


def test_a_question_is_asked_plainly_and_never_announced():
    # TCY: "long and full of fillers". A lead-in before every question was a rule.
    assert "A question is announced before it is asked" not in TUTOR_SYSTEM
    assert "When the card asks for a question, ask it plainly and stop" in TUTOR_SYSTEM


def test_no_spoken_card_names_what_a_transcript_cannot_hold():
    # TCY: "a transcript can't tell me about pronunciation". Naming it on every card
    # planted it; the system message says what the tutor can judge, once (TCY #12: the
    # tutor's messages about it contradicted each other), and the feedback card on a
    # performance target points to that statement and names none of it.
    from tutor_agent.lesson.prompts import WHAT_YOU_JUDGE

    assert TUTOR_SYSTEM.count(WHAT_YOU_JUDGE) == 1
    assert TUTOR_SYSTEM.lower().count("pronunciation") == 1
    assert "pronunciation" in WHAT_YOU_JUDGE.lower()
    assert ("You never judge or praise their pronunciation, accent, intonation or fluency"
            in WHAT_YOU_JUDGE)
    assert "say so plainly in a sentence" in WHAT_YOU_JUDGE
    assert "MEASURED timings" in WHAT_YOU_JUDGE
    assert "Say nothing about how anything sounded." in TUTOR_SYSTEM
    plan = blueprint(targets=[
        _target("s1", "Not a race", focus="performance"), _target("s2", "Thought groups"),
    ])
    engine = LessonEngine(plan)
    to_check(engine)
    feedback, _turn = answer(engine, "correct")
    assert feedback.decision.action == "advance"
    # What the card asks for names none of it; the board's own lines, listed as they are
    # (the plan's list of three, put up when its turn ended), are not the card's words.
    asks = [line for line in feedback.card.splitlines() if not line.startswith("ON THE BOARD")]
    assert not any("pronunciation" in line.lower() for line in asks)


def test_the_pen_marks_only_with_a_reason():
    # TCY: "circles things for no reason".
    assert "freely" not in TUTOR_SYSTEM
    assert "*word*" not in agent_instructions(blueprint(), "Asha")
    assert "A mark always comes with the sentence that says why" in TUTOR_SYSTEM


def test_no_card_mentions_the_clock_until_the_safety_stop_is_near():
    # User decision, 26 Oct 2026: the lesson takes the time it needs.
    assert time_line(40 * 60, 4) == ""
    assert "Time is short" in time_line(5 * 60, 4)


def test_a_rejoin_late_in_the_longest_lesson_still_has_a_valid_token():
    stop = float(SESSION["safetyStopMinutes"]) * float(SESSION["secondsPerMinute"])
    assert float(LIVEKIT["tokenTtlSeconds"]) > stop


def test_a_task_picture_that_is_not_there_is_never_pointed_at():
    task = Task.model_validate(
        {**describe(), "stimulus": {**describe()["stimulus"], "media": []}}
    )
    said = " ".join(_task_shown_lines(task))
    assert "not on their screen" in said and "Never ask them to look at it" in said
