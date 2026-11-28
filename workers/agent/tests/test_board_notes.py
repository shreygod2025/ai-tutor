"""A teacher's board never ends an explanation blank.

A question about another part of the lesson carries that part's notes on the card, and
whatever the tutor did not reveal, code draws when the part is covered. A question
answered with nothing written gets its note from code, and the learner's own question goes
up only where the tutor writes it. The lab counts explaining turns that left the board blank.
"""

from __future__ import annotations

import asyncio

from support import (
    HANDS_OVER,
    _live,
    answer,
    begin,
    blueprint,
    judgment,
    speak,
    to_check,
)
from tutor_agent.lesson.board_speech import ASK_TOKEN
from tutor_agent.lesson.engine import ADHOC_ID, LessonEngine, board_identity
from tutor_agent.lesson.prompts import ASKED_TOKEN
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import agent_instructions
from tutor_agent.limits import LESSON

#: The first check of ``blueprint()`` as the board knows it until its words are heard.
CHECK_KEY = "check:s1c2k#1"

#: The compiler writes its board lines in key words, at most this many; the live tutor's
#: own notes are drawn as written.
KEY_WORDS = int(LESSON["compile"]["maxBoardLineWords"])


def test_the_compilers_key_word_limit_never_caps_the_tutors_own_note():
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    long = " ".join(f"word{n}" for n in range(KEY_WORDS + 4))
    item = engine.reveal(beat, f"note: {long}")
    assert item is not None and item.text == long


def test_the_learners_question_is_never_written_only_the_answers_note():
    # TCY C5/C9: the learner's request and a deferral were drawn as notes. Their question
    # never goes on the board: the card does not ask for it (the standing rule says so
    # once, in the system message), and a stray [[asked: ...]] draws nothing. The
    # answer's own note is what goes up.
    heard = "Um, so can you tell me what does fluent mean, like what is the exact meaning of it?"
    engine = LessonEngine(blueprint())
    engine.opening()  # the turn that teaches s1, under way: their question is over it
    pending = "What would you keep steady when you read?"
    beat = engine.on_learner(heard)
    assert f"[[{ASKED_TOKEN}:" not in beat.card
    assert "Their request is never written." in beat.card
    assert "Their question itself is never written on the board" in agent_instructions(
        engine.blueprint, "Rakesh",
    )
    spoken = (
        f"[[{ASKED_TOKEN}: What does fluent mean?]] [[note: fluent = smooth, no long stops]] "
        f"Fluent means you speak smoothly without long stops. [[ask]] {pending}"
    )
    turn = speak(engine, beat, f"INTENT: question\nVERDICT: question\n{spoken}")
    assert [item.text for item in turn.reveals[:1]] == ["fluent = smooth, no long stops"]
    assert not any("fluent mean" in item.text.casefold() for item in turn.reveals)
    assert ASKED_TOKEN not in turn.speech and "What does fluent mean?" not in turn.speech
    assert not hasattr(turn, "owed")
    assert not hasattr(engine, "_learner_question") and not hasattr(engine, "take_owed")
    # No mark from the model: nothing of the learner's words goes on the board.
    other = LessonEngine(blueprint())
    other.opening()
    beat = other.on_learner(heard)
    spoken = (
        "[[note: fluent = smooth, no long stops]] Fluent means you speak smoothly without "
        f"long stops. [[ask]] {pending}"
    )
    turn = speak(other, beat, f"INTENT: question\nVERDICT: question\n{spoken}")
    drawn = [item.text for item in turn.reveals]
    assert drawn[0] == "fluent = smooth, no long stops"
    assert not any("fluent mean" in text.casefold() for text in drawn)


def test_live_a_stray_mark_for_the_learners_question_draws_nothing():
    async def run() -> tuple[list[str], list[tuple[str, str, object]]]:
        live, state, _waits = _live()
        await begin(live)
        await live.tutor_final(HANDS_OVER, interrupted=False)
        live.user_turn("what does fluent mean?")
        await live.board_token(f"{ASKED_TOKEN}: What does fluent mean?")
        await live.board_token(f"{ASKED_TOKEN}: What does fluent mean?")
        return state.document.log, state.document.inks

    log, _inks = asyncio.run(run())
    assert "note:What does fluent mean?" not in log


def test_a_note_is_the_same_line_whatever_its_case_spacing_or_punctuation():
    assert board_identity("Fluent = smooth,  no long stops!") == board_identity(
        "fluent smooth no long stops"
    )
    assert board_identity("Pause at commas") != board_identity("Pause at full stops")


def test_a_question_about_a_later_part_never_creates_a_reteaching_backlog():
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)  # s1's check is open; "Thought groups" is s2
    pending = engine.pending_question
    said = "Wait, what are thought groups and how do they work?"
    beat = engine.on_learner(said)
    beat = accept_assessment(
        engine, beat, judgment(engine, beat, "question", intent="question"),
    )
    # The lesson's parts are in the system message and the card names the part it is on,
    # never s2's notes: what the tutor explains of s2 goes up as its own [[note: ...]],
    # and the model marks the part taught.
    assert "s2b1" not in [item.id for item in beat.board] and "[[s2b1]]" not in beat.card
    assert '[s2] "Thought groups"' in agent_instructions(engine.blueprint, "Rakesh")
    assert 'YOU ARE ON: s1 "Not a race"' in beat.card
    spoken = (
        "[[taught: s2]]\n[[note: thought groups = chunks you breathe between]] Thought "
        f"groups are the chunks you breathe between. [[ask]] {pending}"
    )
    turn = speak(engine, beat, f"INTENT: question\n{spoken}")
    assert engine.taught_ahead == {"s2"} and engine.last_turn_explained == "taught_ahead"
    assert "adhoc1" in [item.id for item in turn.reveals]
    assert not any(item.id.startswith("s2") for item in turn.reveals)
    # No lesson ink is owed, and missing lesson ink must not interrupt the next idea.
    assert "s2b1" not in engine.revealed
    following, _turn = answer(engine)
    assert not any(item.id.startswith("s2") for item in following.board)


def test_a_question_nothing_in_the_plan_covers_leaves_the_board_to_the_tutor():
    engine = LessonEngine(blueprint())
    to_check(engine)
    pending = engine.pending_question
    spoken = f"Fluent means you speak smoothly without long stops. [[ask]] {pending}"
    _beat, turn = answer(engine, "question", "what does fluent mean?", spoken, intent="question")
    # Code has no plan content to write for it, so it writes nothing: not a note of its
    # own, and not the learner's question either. Only the lesson's question is up, put
    # there as it was first asked (code marks a hand-over question, ``handover_marked``).
    # Nor is the turn counted as an explanation code owed a note for.
    assert engine.last_turn_explained == ""
    assert all(item.id.startswith(ASK_TOKEN) for item in turn.reveals)
    # One question, known by its key until it was heard and by its words since.
    assert engine.questions_written == {CHECK_KEY, pending}
    assert [line for line in engine.board_lines() if line.startswith("Question:")] == [
        f"Question: {pending}"]


def test_a_note_the_tutor_wrote_itself_is_not_doubled_by_code():
    engine = LessonEngine(blueprint())
    to_check(engine)
    pending = engine.pending_question
    spoken = (
        "[[note: Fluent = smooth, no long stops]] Fluent means you speak smoothly. "
        f"[[ask]] {pending}"
    )
    _beat, turn = answer(engine, "question", "what does fluent mean?", spoken, intent="question")
    # The tutor's own note; the lesson's question is already up from its hand-over, so
    # [[ask]] points at it. Code adds nothing: not a second note for the answer, not the
    # learner's question.
    assert turn.reveals[0].text == "Fluent = smooth, no long stops"
    assert [item.id for item in turn.reveals] == [f"{ADHOC_ID}1"]
    assert engine.questions_written == {CHECK_KEY, pending}
    assert [line for line in engine.board_lines() if line.startswith("Question:")] == [
        f"Question: {pending}"]


def test_the_same_note_is_written_once():
    engine = LessonEngine(blueprint())
    to_check(engine)
    pending = engine.pending_question
    texts: list[str] = []
    for _ in range(2):
        _beat, turn = answer(
            engine, "question", "what does fluent mean?",
            f"[[note: Fluent: smooth, no long stops]] Smooth speech. [[ask]] {pending}",
            intent="question",
        )
        texts.extend(item.text for item in turn.reveals)
    # Written once: the second time it is the same line, whatever its case or punctuation.
    assert texts.count("Fluent: smooth, no long stops") == 1


def test_an_answer_shown_after_a_miss_is_the_tutors_note_never_codes():
    engine = LessonEngine(blueprint())
    to_check(engine)
    answer(engine)  # the chunk's check: on to the document's mastery question
    assert engine.stage == "ask" and engine.pending_check == "s1q1"
    wrong = "I think reading as fast as you can is what scores best in this part"
    # A miss is met once: the answer shown, and the lesson goes on.
    shown, turn = answer(
        engine, "incorrect", wrong, "Not quite. Restarts break the flow. Next."
    )
    assert shown.decision.action == "correct" and engine.states["s1"].status == "shown"
    assert engine.last_turn_explained == "shown"
    # Code writes no note of its own for the answer (nothing goes on the board unspoken;
    # the card asks the tutor for [[note: ...]]).
    assert turn.reveals == []
    assert "s2b1" not in engine.revealed


def test_a_note_of_the_tutors_own_that_shares_terms_with_a_lesson_note_is_drawn():
    """What a note says is the tutor's judgement, never a term count (18 Oct 2026): a note
    that shares its words with a lesson note goes up; only a note word for word identical
    to one already up is refused."""
    engine = LessonEngine(blueprint())
    beat = engine.opening()  # the first chunk, whose card lists "Three things"
    assert any(item.kind == "key_points" and item.title == "Three things" for item in beat.board)
    shared = "note: the three things are Content, Pronunciation, Fluency"
    assert engine.reveal(beat, shared) is not None
    assert engine.reveal(beat, "note: pauses go where the meaning breaks") is not None
    assert engine.reveal(beat, shared) is None
    assert engine.reveal(beat, shared.upper()) is None
    # A lesson note already up is not written again as the tutor's own, word for word.
    lesson_note = engine.blueprint.targets[0].chunks[0].points[0].board[0]
    assert engine.reveal(beat, lesson_note.id) is not None
    assert engine.reveal(beat, f"note: {lesson_note.text}") is None
