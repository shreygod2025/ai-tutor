"""Whatever the learner asks for is done, wherever in the lesson it is.

The model reads what the learner meant (INTENT) and names where by its id from the lesson's
list of parts (in its instructions); code checks the id against the plan and moves the
lesson there in the same turn. No number, title or kind in the learner's words is matched:
an id the plan does not have moves nothing. A question about a part the lesson has not
reached is answered by the model from the list of parts and marked ``[[taught: id]]``;
code marks nothing from the learner's words. A turn is cut to "sure" only when a move will
actually happen.
"""

from __future__ import annotations

import logging

import pytest

from support import (
    ANSWER,
    CHECK,
    HANDS_OVER,
    _target,
    answer,
    blueprint,
    judgment,
    speak,
    to_check,
)
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.navigate import (
    RANK_TITLED,
    Destination,
    locate,
    practice_rank,
)
from tutor_agent.lesson.prompts import (
    HERE_MARK,
    PARTS_RULE,
    agreed_line,
    parse_intent,
    parse_intent_target,
    title_of,
)
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import agent_instructions


def _asked(engine: LessonEngine) -> LessonEngine:
    """The lesson taught up to the first target's first check, open for the answer."""
    to_check(engine)
    assert engine.stage == "ask" and engine.floor_open and engine.pending_check == "s1c2k"
    return engine


def _asks_nothing(target: dict) -> dict:
    """``target`` with no check on any chunk, none of the document's questions and no
    target check: it teaches and asks nothing."""
    for chunk in target["chunks"]:
        chunk["check"] = None
    target["documentQuestions"], target["targetCheck"] = [], None
    return target


def _request(engine: LessonEngine, said: str, intent: str, target: str = "",
             speech: str = "Sure."):
    """The learner says ``said`` with a check open; the private assessor reads ``intent``
    (and ``target``) and the tutor speaks ``speech``. Returns the finished turn."""
    _beat, turn = answer(engine, "uncertain", said, speech, intent=intent, target=target)
    return turn


def test_the_intent_line_may_name_the_part_to_go_to():
    raw = "INTENT: goto s4\nVERDICT: question\nSure, let's jump there."
    assert parse_intent(raw)[0] == "goto"
    assert parse_intent_target(raw) == "s4"
    assert parse_intent("INTENT: goto\nTONE: cheerful\nSure.")[0] == "goto"
    assert parse_intent_target("INTENT: goto\nTONE: cheerful\nSure.") == ""
    assert parse_intent("INTENT: dont know\nTONE: calm\nNo worries.")[0] == "dont_know"
    assert parse_intent("INTENT: dont_know\nTONE: calm\nNo worries.")[0] == "dont_know"


def test_the_map_finds_only_an_id_the_plan_has():
    plan = blueprint(optional=True)  # s1 Not a race, s2 Thought groups, s3 Shadowing, s4 Your turn
    assert practice_rank(plan.targets[3]) == RANK_TITLED
    assert practice_rank(plan.targets[0]) == 0  # one document question is not practice
    assert locate(plan, "s3") == Destination(2)
    assert locate(plan, " S3 ") == Destination(2)
    # Nothing in words: a number, a title or a kind names no part.
    for words in ("part two", "3", "Thought groups", "the practice questions", "", "s9"):
        assert locate(plan, words) is None


def test_a_request_to_go_to_the_practice_moves_the_lesson_there_in_the_same_turn():
    engine = _asked(LessonEngine(blueprint(optional=True)))
    # The model reads the request, agrees in a sentence, and the destination is the NEXT
    # beat of the same turn: no turn of agreement to wait through.
    turn = _request(engine, "Can we go straight to the practice questions at the end?",
                    "goto", "s4", "Sure, straight there.")
    assert turn.speech == "Sure, straight there."
    moved = turn.next_beat
    assert moved is not None and engine.index == 3 and agreed_line() in moved.card
    assert moved.target_id == "s4" and "Your turn" in moved.card
    assert engine.states["s1"].status == "skipped"
    assert engine.states["s1"].flagged("moved_on")  # put aside, to come back to
    after = to_check(engine, moved)
    assert after.next_beat is None and engine.index == 3 and engine.floor_open
    assert engine.check_target(engine.pending_check).id == "s4"  # its check is theirs to answer


def test_a_request_for_the_questions_is_a_goto_to_the_part_the_instructions_mark_as_practice():
    engine = LessonEngine(blueprint(optional=True))
    engine.opening()  # s1's teaching is under way
    beat = engine.on_learner("skip this, just give me the questions")
    assert beat.kind == "reply" and beat.listens
    # The parts are listed once, in the lesson's instructions; the card names where they are.
    system = agent_instructions(engine.blueprint, "")
    listed = next(line for line in system.splitlines() if line.startswith("4. [s4]"))
    assert '[s4] "Your turn"' in listed and "[the practice]" in listed
    assert "else the id of the part marked [the practice]" in system
    assert f'{HERE_MARK} s1 "Not a race"' in beat.card
    turn = speak(engine, beat, "INTENT: goto s4\nVERDICT: question\nSure thing.")
    moved = turn.next_beat
    assert moved is not None and moved.target_id == "s4" and engine.index == 3
    assert agreed_line() in moved.card and engine.pending_intent == "goto"


def test_quiz_me_on_this_asks_this_parts_own_check_now():
    engine = LessonEngine(blueprint(optional=True))
    engine.opening()  # s1 being taught: s1c1 in passing, then s1c2, not yet heard
    beat = engine.on_learner("just test me on this bit")
    turn = speak(engine, beat, "INTENT: quiz\nVERDICT: question\nOkay, here is one.")
    moved = turn.next_beat
    assert moved is not None and moved.kind == "quiz" and engine.index == 0
    # The check of the chunk the target is at, asked now, before that chunk is taught.
    assert moved.then is not None and moved.then.check_id == "s1c2k"
    assert moved.then.check["id"] == "s1c2k" and moved.then.purpose == "check_first"
    assert "CHECK s1c2k" in moved.card and agreed_line() in moved.card


def test_the_check_a_quiz_puts_is_open_as_heard_and_its_answer_graded():
    engine = LessonEngine(blueprint(optional=True))
    engine.opening()
    turn = speak(engine, engine.on_learner("just test me on this bit"),
                 "INTENT: quiz\nVERDICT: question\nOkay, here is one.")
    quiz = turn.next_beat
    speak(engine, quiz, "Here it is. Which pace keeps the listener with you?")
    assert engine.stage == "ask" and engine.floor_open and engine.pending_check == "s1c2k"
    assert engine.open_check.question == "Which pace keeps the listener with you?"
    graded = engine.on_learner(ANSWER)
    assert graded.kind == "grade" and graded.grades


def test_a_named_part_is_gone_to_by_its_id():
    engine = _asked(LessonEngine(blueprint(optional=True)))
    turn = _request(engine, "Let's do the shadowing part now.", "goto", "s3",
                    "Okay, shadowing it is.")
    assert engine.index == 2 and turn.next_beat is not None
    assert "Shadowing" in turn.next_beat.card


def test_ask_me_the_questions_finds_a_question_when_this_part_has_none():
    targets = [
        _asks_nothing(_target("s1", "Not a race")), _target("s2", "Thought groups", chunks=3),
        _target("s3", "Shadowing", priority="optional"), _target("s4", "Your turn"),
    ]
    plan = blueprint(targets=targets)
    engine = LessonEngine(plan)
    engine.opening()
    beat = engine.on_learner("Just ask me the questions, I know this.")
    turn = speak(engine, beat, "INTENT: quiz\nVERDICT: question\nSure.")
    moved = turn.next_beat
    # s1 has nothing to ask: the practice destination takes precedence over the theory
    # parts in between that close on a question; its question is the document's own.
    assert moved is not None and moved.kind == "quiz"
    assert engine.index == 3 and moved.target_id == "s4"
    assert moved.then.question == CHECK and CHECK in moved.card and agreed_line() in moved.card
    after = speak(engine, moved, "Sure thing. " + moved.then.question)
    assert after.next_beat is None and engine.floor_open


def test_a_request_that_cannot_move_is_not_cut_to_a_bare_sure():
    targets = [_asks_nothing(_target("s1", "Not a race")),
               _asks_nothing(_target("s2", "Thought groups", chunks=3))]  # nothing to ask
    engine = LessonEngine(blueprint(targets=targets))
    engine.opening()  # s1's one turn, under way
    assert not engine.steers("quiz")
    beat = engine.on_learner("Ask me a question please.")
    spoken = "There is no quiz in this one, but tell me this. " + HANDS_OVER
    turn = speak(engine, beat, f"INTENT: quiz\nVERDICT: question\n{spoken}")
    # Nothing moved, so the model's whole turn is spoken: it said s1 with the reply, and
    # the lesson goes on with s2.
    assert turn.speech == spoken and not engine.states["s1"].flagged("moved_on")
    assert turn.next_beat is not None and turn.next_beat.kind == "teach"
    assert turn.next_beat.target_id == "s2"


def test_going_to_the_part_you_are_on_is_not_a_move():
    engine = _asked(LessonEngine(blueprint(optional=True)))
    engine.on_learner("Can we do part one?")
    assert not engine.steers("goto", "s1")


def test_move_on_with_a_part_named_goes_to_that_part_whatever_the_model_called_it():
    engine = _asked(LessonEngine(blueprint(optional=True)))
    turn = _request(engine, "Can we skip ahead to part four? I want that bit.", "next", "s4",
                    "Got it, moving on.")
    assert engine.index == 3 and turn.next_beat is not None
    assert "Your turn" in turn.next_beat.card


def test_move_on_with_no_part_named_skips_the_question_whatever_their_words_named():
    # With a question open and no part named, the question on the floor is skipped (never
    # asked again) and the part goes on to its next question.
    engine = _asked(LessonEngine(blueprint(optional=True)))
    open_check = engine.pending_check
    turn = _request(engine, "Can we skip ahead to part four? I want that bit.", "next", "",
                    "Got it, moving on.")
    assert engine.index == 0 and turn.next_beat is not None and turn.next_beat.target_id == "s1"
    assert engine.states["s1"].check(open_check).result == "skipped"


@pytest.mark.parametrize("named", ["", "s9", "part four"])
def test_a_goto_with_no_id_the_plan_has_moves_nothing_and_is_logged(named, caplog):
    engine = _asked(LessonEngine(blueprint(optional=True)))
    pending = engine.pending_question
    with caplog.at_level(logging.INFO, logger="tutor-agent.brain"):
        turn = _request(engine, "Let's go somewhere else, this is boring.", "goto", named,
                        f"Where would you like to go? Or tell me: {pending}")
    assert "steer_unresolved" in caplog.text
    assert turn.next_beat is None and engine.index == 0 and engine.floor_open
    assert engine.pending_check == "s1c2k"
    assert "Where would you like to go?" in turn.speech  # nothing moved: the turn is whole


def test_the_lessons_instructions_list_the_parts_and_the_taught_rule_and_each_card_its_part():
    engine = LessonEngine(blueprint(optional=True))
    engine.opening()  # on s1, its turn under way; "Thought groups" is s2
    beat = engine.on_learner("Wait, what are thought groups and how do they work?")
    # The parts, and what to do about one still ahead, are said once: in the instructions.
    system = agent_instructions(engine.blueprint, "")
    for target in engine.targets:
        assert f'[{target.id}] "{title_of(target)}"' in system
    assert PARTS_RULE in system and "answer it now from that part's idea" in system
    assert "[[taught: its id]]" in system
    assert "never answer with only 'the lesson does not cover it'" in system
    # The card that answers them names the part they are on and lists no parts itself.
    assert beat.kind == "reply" and f'{HERE_MARK} s1 "Not a race"' in beat.card
    assert "THE LESSON'S PARTS:" not in beat.card
    # With a check open, the assessed question's own card carries the same rule.
    engine = _asked(LessonEngine(blueprint(optional=True)))
    asked = engine.on_learner("Wait, what are thought groups and how do they work?")
    selected = accept_assessment(engine, asked, judgment(engine, asked, intent="question"))
    assert selected.decision.action == "clarify"
    assert f'{HERE_MARK} s1 "Not a race"' in selected.card
    assert "[[taught: its id]]" in selected.card
    assert "'the lesson does not cover it' is never said on its own" in selected.card
    # Code reads nothing of what their words are about: no part is marked ahead of time.
    assert not engine.taught_ahead


def test_the_model_marks_a_part_taught_ahead_and_the_lesson_says_so_when_it_gets_there():
    engine = _asked(LessonEngine(blueprint(optional=True)))
    pending = engine.pending_question
    spoken = (
        "[[taught: s2]]\nThought groups are the chunks you breathe between. "
        f"[[ask]] {pending}"
    )
    turn = _request(engine, "What are thought groups?", "question", speech=spoken)
    assert turn.next_beat is None and engine.floor_open and engine.index == 0
    assert engine.taught_ahead == {"s2"} and engine.last_turn_explained == "taught_ahead"
    answer(engine, "correct", ANSWER)
    assert engine.index == 0 and engine.stage == "ask" and engine.pending_check == "s1q1"
    closing, turn = answer(engine, "correct", ANSWER)
    # The turn after the one that closes s1 makes s2's first move, which goes through it
    # quickly and never brings their earlier question back (live, 3 Nov 2026: runs 7, 11,
    # 13). A response teaches no chunk whole, so that move is a turn of its own.
    assert closing.then is None
    first = turn.next_beat
    assert first is not None and first.target_id == "s2" and first.then.taught_ahead
    assert "You already taught this idea earlier" in first.card
    assert "go through it quickly, without mentioning their question" in first.card


def test_the_lesson_still_answers_and_moves_on_after_a_question_about_a_later_part():
    engine = _asked(LessonEngine(blueprint(optional=True)))
    pending = engine.pending_question
    spoken = f"Thought groups are the chunks you breathe between. [[ask]] {pending}"
    turn = _request(engine, "What are thought groups?", "question", speech=spoken)
    assert turn.next_beat is None and engine.floor_open and engine.index == 0
    assert not engine.taught_ahead  # the model wrote no marker, so nothing is marked
    answer(engine, "correct", ANSWER)
    assert engine.index == 0 and engine.stage == "ask" and engine.pending_check == "s1q1"


def test_a_part_taught_early_is_kept_when_live_speech_reaches_the_engine_without_markers():
    # Live, the turn's spoken text carries no markers: the caption timeline hands
    # [[taught: s2]] over as it is heard, and the turn's end commits it.
    engine = _asked(LessonEngine(blueprint(optional=True)))
    pending = engine.pending_question
    beat = engine.on_learner("What are thought groups?")
    selected = accept_assessment(engine, beat, judgment(engine, beat, intent="question"))
    engine.taught_delivered("s2")
    turn = engine.after_tutor(
        selected,
        f"Thought groups are the chunks you breathe between. {pending}",
    )
    assert turn[1] is None and engine.taught_ahead == {"s2"}
    assert engine.last_turn_explained == "taught_ahead"
