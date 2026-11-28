"""An open question collects every word the learner says to it, until a turn that answered
them is heard; each assessment of it reads the whole answer so far (``answer.OpenAnswer``).

Live, 4 Nov 2026 (session 30b8ffda, Describe Image): one spoken answer to "In your own words,
what is the difference between reading labels and describing main features?" reached the
lesson as three learner turns. The first two were superseded by the next piece before any
verdict and thrown away (``assess_request`` showed each piece alone, ``merged=no``); the
third, assessed alone, was read as a remark. The answer assembly of f93b4d6 covered only
words added once a decision had been taken (``answer_open``) or once its feedback had been
spoken over; nothing covered words that arrived before any verdict.
"""

from __future__ import annotations

import json
import logging

from support import BRAIN, _lines, blueprint, judgment, speak, to_check
from tutor_agent.lesson.answer import OPENING, OpenAnswer
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import WAIT, accept_assessment, assessment_request
from tutor_agent.lesson.turns import opener_line

#: The owner's answer, as the recogniser closed it into three segments.
PIECES = (
    "Um, so reading labels means like, you know, you just read whatever it is one by one.",
    "it it can be just a list of words or and there there won't be possible any correlation "
    "between what you're saying. Whereas describing main features include like you know we "
    "have to particularly select the main features.",
    "give the correlation between them and give a very like you know formatted description.",
)
WHOLE = " ".join(PIECES)


def _asked() -> LessonEngine:
    engine = LessonEngine(blueprint())
    to_check(engine)
    assert engine.stage == "ask" and engine.floor_open and engine.pending_check
    return engine


def _restored(engine: LessonEngine) -> LessonEngine:
    other = LessonEngine(engine.blueprint)
    other.restore(json.loads(json.dumps(engine.snapshot())))
    return other


def test_pieces_superseded_before_any_verdict_are_one_answer_assessed_whole(caplog) -> None:
    caplog.set_level(logging.INFO, logger=BRAIN)
    engine = _asked()
    check = engine.pending_check
    # Each piece's grade beat is superseded by the next before its assessment returns:
    # no verdict, no feedback, nothing of the tutor's heard.
    for count, piece in enumerate(PIECES, start=1):
        beat = engine.on_learner(piece)
        assert beat.kind == "grade"
        assert engine.pending_answer == " ".join(PIECES[:count])
        assessment_request(engine, beat)
    asked = [line["answer"] for line in _lines(caplog, "assess_request")]
    assert asked[-1].startswith(PIECES[0][:40])  # the last assessment covers the whole
    read = [line["merged"] for line in _lines(caplog, "learner_read")]
    assert read == ["no", "yes", "yes"]
    # One verdict on the whole answer: feedback, never a wait.
    selected = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    assert selected.kind != WAIT and selected.decision.action == "advance"
    assert selected.assessment.evidence == WHOLE
    speak(engine, selected, "<speech>You named both sides of it.</speech>")
    record = engine.learning_evidence.questions[check]
    assert record.attempts == 1 and record.evidence.startswith(PIECES[0] + " " + PIECES[1][:20])


def test_the_third_piece_read_alone_as_a_remark_cannot_happen_once_it_joins_the_answer() -> None:
    engine = _asked()
    for piece in PIECES[:2]:
        engine.on_learner(piece)
    beat = engine.on_learner(PIECES[2])
    # What the assessor is given is the whole answer, never the last piece alone.
    request = assessment_request(engine, beat)
    data = json.loads(next(
        line[len("DATA: "):] for line in request.splitlines() if line.startswith("DATA: ")
    ))
    assert data["learnerAnswer"] == WHOLE


def test_an_answer_is_new_once_a_turn_that_answered_it_was_heard() -> None:
    engine = _asked()
    beat = engine.on_learner("speed")
    selected = accept_assessment(engine, beat, judgment(engine, beat, "incorrect"))
    speak(engine, selected, "<speech>Not quite. What is it, if not speed?</speech>")
    assert not engine.answer_continues and engine.answer.text == ""
    again = engine.on_learner("a steady pace")
    assert engine.pending_answer == "a steady pace" and again.kind == "grade"


def test_a_remarks_reply_heard_closes_the_answer_and_a_presence_line_does_not() -> None:
    engine = _asked()
    question = engine.pending_question
    # "Go on." (a fragment) and "I'm here." (presence) are scripted: the words stay.
    beat = engine.on_learner("it keeps the")
    waited = accept_assessment(engine, beat, judgment(engine, beat, "uncertain", intent="more"))
    assert waited.kind == WAIT and engine.answer_continues
    beat = engine.on_learner("Hello? Are you there?")
    waited = accept_assessment(
        engine, beat, judgment(engine, beat, "uncertain", intent="presence"),
    )
    assert waited.kind == WAIT and engine.answer.parts == ["it keeps the", "Hello? Are you there?"]
    # A remark is the model's to answer; once its reply is heard, the answer is new.
    beat = engine.on_learner("okay")
    replied = accept_assessment(engine, beat, judgment(engine, beat, "uncertain", intent="chat"))
    assert replied.kind != WAIT
    speak(engine, replied, "INTENT: chat\n<speech>Take your time.</speech>")
    assert not engine.answer_continues and engine.pending_question == question
    engine.on_learner("the rhythm steady")
    assert engine.pending_answer == "the rhythm steady"


def test_feedback_spoken_over_keeps_the_answer_open_with_no_time_window() -> None:
    engine = _asked()
    beat = engine.on_learner("speed")
    selected = accept_assessment(engine, beat, judgment(engine, beat, "incorrect"))
    speak_over = "<speech>Not"
    from tutor_agent.lesson.turns import finish_turn

    finish_turn(engine, selected, speak_over, interrupted=True)
    assert engine.answer_continues
    more = engine.on_learner("no wait, a steady pace")
    assert engine.pending_answer == "speed no wait, a steady pace" and more.kind == "grade"


def test_a_side_question_over_the_feedback_is_its_own_turn_never_part_of_the_answer() -> None:
    engine = _asked()
    beat = engine.on_learner("not how fast")
    first = accept_assessment(engine, beat, judgment(engine, beat, "partial"))
    more = engine.on_learner("wait, what does steady mean here?")
    selected = accept_assessment(
        engine, more, judgment(engine, more, "incorrect", intent="question"),
    )
    # The decision on the answer stands, their question is answered first in the turn.
    assert selected.decision == first.decision and "Answer what they also asked" in selected.card
    assert engine.answer.text == "not how fast"
    # Spoken over again: their next words join the answer, never their question.
    from tutor_agent.lesson.turns import finish_turn

    finish_turn(engine, selected, "<speech>Steady means", interrupted=True)
    engine.on_learner("an even pace")
    assert engine.pending_answer == "not how fast an even pace"


def test_a_held_decision_stays_held_when_its_reading_is_superseded_and_is_never_lowered() -> None:
    engine = _asked()
    check = engine.pending_check
    beat = engine.on_learner("a steady pace")
    accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    engine.on_learner("and no restarts")  # its reading is superseded by the next piece
    last = engine.on_learner("um, so the listener follows")
    assert engine.pending_answer == "a steady pace and no restarts um, so the listener follows"
    lower = accept_assessment(engine, last, judgment(engine, last, "partial"))
    assert lower.assessment.verdict == "correct"  # the accepted verdict stands
    speak(engine, lower)
    assert engine.learning_evidence.questions[check].verdicts == ("correct",)


def test_pieces_over_the_greetings_question_before_its_reply_are_one_opening_answer() -> None:
    engine = LessonEngine(blueprint())
    engine.open_with(opener_line(engine.blueprint))
    first = engine.on_learner("I have tried it twice.")
    assert first.kind == "place" and first.grades
    second = engine.on_learner("Fluency is my problem.")  # the place turn never began
    assert second.kind == "place" and second.grades
    assert engine.answer.question == OPENING
    # The private reading of the opening reads the whole answer, and so does the place card
    # that meets it.
    request = assessment_request(engine, second)
    data = json.loads(request.rsplit("DATA: ", 1)[1])
    assert data["learnerAnswer"] == "I have tried it twice. Fluency is my problem."
    place = accept_assessment(engine, second, json.dumps({"claims": [], "credits": []}))
    assert place.kind == "place"
    assert 'THEY SAID: "I have tried it twice. Fluency is my problem."' in place.card


def test_the_open_answer_is_checkpointed() -> None:
    engine = _asked()
    engine.on_learner(PIECES[0])
    restored = _restored(engine)
    assert restored.answer.parts == [PIECES[0]] and restored.answer_continues
    restored.on_learner(PIECES[1])
    assert restored.pending_answer == " ".join(PIECES[:2])


def test_the_open_answer_alone() -> None:
    answer = OpenAnswer()
    assert answer.add("q1", "  one  ") == "one"
    assert answer.add("q1", "two") == "one two" and answer.so_far("q1") == "one two"
    assert answer.so_far("q2") == "" and answer.so_far("") == ""
    answer.keep_first(1)
    assert answer.text == "one"
    assert answer.add("q2", "three") == "three"  # another question starts afresh
    assert OpenAnswer.restore(answer.snapshot()) == answer
    answer.close()
    assert answer.snapshot() is None and OpenAnswer.restore(None) == OpenAnswer()
    assert OpenAnswer.restore({"question": 3}) == OpenAnswer()


# -- a turn with no verdict heard in part (live, 6 Nov 2026: c63a6205, 5fcabc3a, ff773dfd) --


def _placed(said: str = "I have tried it twice.") -> tuple[LessonEngine, object]:
    from support import answer_opening

    engine = LessonEngine(blueprint())
    engine.open_with(opener_line(engine.blueprint), greeting="Hello.")
    return engine, answer_opening(engine, said)


def test_a_place_turn_spoken_over_after_some_was_heard_ends_the_opening_and_is_carried_on():
    """c63a6205: the place turn spoken over 21 s in closed nothing, the remark joined the
    opening answer, and the opening was read and made again, meeting all of it. Heard in
    part, the opening answer was met: the opening ends, and the remark is answered by a
    reply that carries the opening on from what they heard, the gist with it."""
    from tutor_agent.lesson.turns import finish_turn

    engine, place = _placed()
    plan = engine._plan
    # As the session hands a turn spoken over to the engine: its headers and the transcript
    # of what the voice had played.
    finish_turn(engine, place, "INTENT: answer\nTONE: warm\nTwice is a good start. "
                               "Today is about", interrupted=True)
    assert engine.stage == "teach" and not engine.pending_question and not engine.floor_open
    assert not engine.answer_continues and engine._plan is plan
    assert engine.learner_told == ["I have tried it twice."]
    reply = engine.on_learner("Wait, the sound dropped.")
    assert reply.kind == "reply" and reply.then is place.then
    assert "You were opening the lesson when they spoke" in reply.card
    assert '"...Twice is a good start. Today is about"' in reply.card
    assert engine.blueprint.gist in reply.card
    assert "WHERE TO BEGIN" not in reply.card  # the opening answer is met once, by the place turn
    # Cut before any of it was heard, the reply answered nothing: their next words join.
    again = engine.on_learner("Can you go on?")
    assert 'The learner just said: "Wait, the sound dropped. Can you go on?"' in again.card
    # The opening is carried on until the turn that carries its first move is heard.
    restored = _restored(engine)
    assert restored._opening_heard == engine._opening_heard != ""  # checkpointed
    speak(engine, again, "INTENT: chat\nTONE: warm\nIt is back. Today is about a steady pace."
                         " What matters most?")
    assert engine._opening_heard == "" and engine.stage == "ask"
    assert "You were opening the lesson" not in engine.on_learner("Pace.").card


def test_a_place_turn_cut_before_any_of_it_was_heard_leaves_the_opening_answer_open() -> None:
    from tutor_agent.lesson.turns import finish_turn

    engine, place = _placed()
    finish_turn(engine, place, "", interrupted=True)
    assert engine.stage == "opening" and engine.answer_continues
    assert engine.on_learner("Fluency is my problem.").kind == "place"
    assert engine.answer.text == "I have tried it twice. Fluency is my problem."


def test_an_ack_heard_in_part_closes_the_answer_and_feedback_on_a_verdict_does_not() -> None:
    """ff773dfd: two ACKs answered every question asked since the last one heard to its end.
    An ACK heard in part met what they had said; feedback on a verdict spoken over still
    keeps the answer open, its decision held (``test_feedback_spoken_over_keeps_...``)."""
    from tutor_agent.lesson.engine import Beat
    from tutor_agent.lesson.turns import finish_turn

    engine = _asked()
    engine.answer.add(engine._answer_key(), "Is the passage not with you?")
    assert engine.answer_continues
    ack = Beat("ack", "TURN CARD — ACK", engine.target.id, listens=True, waits=True)
    engine.last_beat = ack
    finish_turn(engine, ack, "INTENT: question\nTONE: warm\nIt is not up yet, so", interrupted=True)
    assert not engine.answer_continues


def test_words_said_over_teaching_before_any_reply_was_heard_are_one_turn() -> None:
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    assert engine.stage == "teach" and beat.kind == "teach"
    first = engine.on_learner("Wait, one thing.")
    assert first.kind == "reply"
    second = engine.on_learner("Something sounded odd there.")
    assert 'The learner just said: "Wait, one thing. Something sounded odd there."' in (
        second.card
    )
    speak(engine, second, "TONE: warm\nThanks for saying so. " + "Back to the pace.")
    assert not engine.answer_continues
