"""A request to move is honoured in the turn that reads it: the model's INTENT names the
move, code makes it the moment the INTENT line is read, the turn agrees in a sentence, and
the destination is the next beat of that same turn. An agreement the learner spoke over
still moves the lesson: their words land on the new place, never back on the item they
asked to leave. A turn that agrees to a move draws nothing of the next move. Code reads
nothing of the learner's words for a request: an answer that contains the word "practise"
is an answer."""

from __future__ import annotations

import asyncio
import json
import logging

from support import (
    ANSWER,
    _describe_image_plan,
    _live,
    _target,
    answer,
    blueprint,
    feedback_runs_on,
    judgment,
    speak,
    to_check,
)
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.prompts import agreed_line
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn, opener_line


def _steer(engine: LessonEngine, heard: str, header: str):
    """The learner says ``heard`` where nothing is graded (the opening, once its answer was
    read privately; a move being taught); the model reads ``header`` (an INTENT line) and
    agrees in a sentence. Returns the destination beat code chained in the same turn."""
    beat = engine.on_learner(heard)
    if beat.kind == "place" and beat.grades:  # the opening answer, read privately first
        beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    assert not beat.grades
    turn = speak(engine, beat, f"{header}\nVERDICT: question\nSure, let's do that.")
    assert turn.speech == "Sure, let's do that."
    return turn.next_beat


def _asked_to_move(engine: LessonEngine, heard: str, intent: str, target: str = ""):
    """The learner says ``heard`` with a check open; the private assessor reads ``intent``
    (and ``target``) before anything is spoken. Returns the selected agreement beat."""
    beat = engine.on_learner(heard)
    assert beat.grades
    return accept_assessment(engine, beat, judgment(
        engine, beat, "uncertain", intent=intent, target=target,
    ))


def test_at_the_opening_a_request_for_the_questions_goes_to_the_practice_in_one_turn():
    engine = LessonEngine(blueprint(optional=True))  # s4 "Your turn" is the practice
    engine.open_with(opener_line(engine.blueprint))
    moved = _steer(engine, "Just get me to the questions please", "INTENT: goto s4")
    # No placing turn: the practice is the next beat, and its card opens with the agreement.
    assert moved is not None and moved.kind == "teach"
    assert engine.index == 3 and moved.target_id == "s4" and "Your turn" in moved.card
    assert agreed_line() in moved.card
    assert engine.pending_intent == "goto"
    assert engine.states["s1"].status == "unseen"  # nothing of it was taught or put aside


def test_at_the_opening_quiz_me_asks_the_first_targets_check_before_teaching_it():
    # The first target's one chunk has its check: asked now, before it is taught.
    engine = LessonEngine(blueprint(targets=[
        _target("s1", "Not a race", chunks=1), _target("s2", "Thought groups", chunks=3),
    ]))
    engine.open_with(opener_line(engine.blueprint))
    moved = _steer(engine, "Just ask me something", "INTENT: quiz")
    assert moved is not None and moved.kind == "quiz" and moved.target_id == "s1"
    assert moved.then.check_id == "s1c1k" and moved.then.purpose == "check_first"
    assert agreed_line() in moved.card and "CHECK s1c1k" in moved.card
    assert engine.pending_intent == "quiz"


def test_mid_lesson_a_request_for_the_questions_goes_to_the_practice_in_one_turn():
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)  # on s1, its first check open
    # "The questions" are the practice part's: the instructions mark it, the model names it.
    selected = _asked_to_move(engine, "skip this, just give me the questions", "goto", "s4")
    turn = speak(engine, selected, "Sure, let's do that.")
    moved = turn.next_beat
    assert moved is not None and moved.kind == "teach"
    assert engine.index == 3 and moved.target_id == "s4"
    assert agreed_line() in moved.card and engine.pending_intent == "goto"
    # The destination turn is spoken whole, never cut to its agreement.
    said = "Sure, straight to the practice. Here is its first idea."
    turn = speak(engine, moved, said)
    assert turn.speech == said
    to_check(engine, turn.next_beat)
    assert engine.floor_open and engine.stage == "ask" and engine.index == 3
    _beat, graded = answer(engine, "correct", ANSWER)
    assert graded.result is not None and graded.result.verdict == "correct"


def test_the_questions_asked_for_at_the_opening_land_on_the_titled_practice():
    # Target 5 merely asks one of the document's questions; target 9 is the practice.
    engine = LessonEngine(_describe_image_plan())
    engine.open_with(opener_line(engine.blueprint))
    moved = _steer(engine, "Just get me to the questions, the worked examples",
                   "INTENT: goto s9")
    assert moved is not None and engine.index == 8 and moved.target_id == "s9"
    assert moved.kind == "task_present" and moved.task.id == "T1"
    assert agreed_line() in moved.card and engine.pending_intent == "goto"


def test_quiz_with_nothing_to_ask_here_lands_on_the_titled_practice_not_on_theory():
    plan = _describe_image_plan()
    first = plan.targets[0]  # the first target asks nothing
    for chunk in first.chunks:
        chunk.check = None
    first.target_check = None
    engine = LessonEngine(plan)
    engine.open_with(opener_line(engine.blueprint))
    moved = _steer(engine, "Just ask me the questions", "INTENT: quiz")
    assert moved is not None and engine.index == 8 and moved.target_id == "s9"
    assert moved.kind == "task_present" and agreed_line() in moved.card
    assert engine.return_to == {"index": 0}  # the lesson comes back once it is done


def test_an_answer_that_merely_contains_the_word_is_answered_as_an_answer():
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)
    beat, turn = answer(engine, "correct", "I practise every morning", intent="answer")
    assert beat.kind == "grade" and beat.listens and beat.grades
    assert beat.decision.action == "advance"
    assert engine.index == 0 and turn.result is not None
    assert engine.pending_intent == "answer"


def test_a_request_the_model_read_as_an_answer_moves_nothing():
    """The model's INTENT owns the move: words code once matched as a request for the
    practice move nothing when the model read them as an answer."""
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)
    pending = engine.pending_question
    _beat, turn = answer(engine, "uncertain", "can you explain the questions?",
                         "The questions check the idea. " + pending, intent="answer")
    assert turn.next_beat is None and engine.index == 0 and engine.floor_open
    assert engine.pending_check == "s1c2k"


def test_an_agreement_to_stop_spoken_over_still_ends_the_lesson():
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)
    selected = _asked_to_move(engine, "can we stop here?", "stop")
    turn = finish_turn(engine, selected, "Sure, we", interrupted=True)
    # The move was made when the request was read; spoken over, it waits for their
    # words, which take it: the wrap-up, never the check they asked to leave.
    assert turn.next_beat is None and engine.move_held
    assert engine.stage == "recap" and not engine.floor_open
    recap = engine.on_learner("wait, which part did I get right?")
    assert recap.kind == "recap" and engine.moved_unspoken is recap and not engine.move_held
    speak(engine, recap, "Today you learned to keep a steady pace.")
    assert engine.finished


def test_an_agreement_to_move_on_spoken_over_still_moves_on():
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)
    # "This part": the model names the part it goes on to, as THE LESSON'S PARTS has it.
    selected = _asked_to_move(engine, "can we skip this part?", "next", "s2")
    turn = finish_turn(engine, selected, "Okay, mov", interrupted=True)
    assert turn.next_beat is None and engine.move_held
    assert engine.index == 1 and engine.stage == "teach" and not engine.floor_open
    assert engine.states["s1"].status == "skipped"
    # Their next words take the move: the new target's own first move, its idea taught.
    moved = engine.on_learner("okay so what is this one about?")
    assert moved.kind == "teach" and moved.target_id == "s2" and moved.policy.ref == "s2c1"
    assert moved.then is not None and moved.then.first
    assert [part.chunk_id for part in moved.then.briefs] == ["s2c1", "s2c2"]
    assert agreed_line() in moved.card
    to_check(engine, moved)
    assert engine.floor_open and engine.index == 1 and engine.stage == "ask"


def test_a_steer_is_committed_when_its_intent_line_is_read(caplog):
    """The move is made when the INTENT line is read, before the agreement is spoken: a
    learner turn that lands over the agreement takes it and never re-enters the check they
    asked to leave; the agreement's own end, arriving after, moves nothing more."""
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)  # s1, its first check open
    beat = engine.on_learner("can we skip this part?")
    with caplog.at_level(logging.INFO, logger="tutor-agent.brain"):
        # What the live stream does when it reads the header lines, before any speech.
        assert engine.steers("next", "s2")
    assert engine.index == 1 and engine.stage == "teach" and engine.move_held
    assert "steer_committed" in caplog.text and "intent=next" in caplog.text
    assert engine.steers("next", "s2")  # read again for the same turn: the move already made
    assert engine.index == 1
    # Their words land while the agreement is still being spoken.
    moved = engine.on_learner("yes please, the next one")
    assert moved.kind == "teach" and moved.target_id == "s2"
    assert engine.moved_unspoken is moved and not engine.move_held
    assert engine.index == 1 and engine.states["s1"].status == "skipped"
    # The cut agreement's end arrives late: it closes that turn and moves nothing.
    _result, following = engine.after_tutor(beat, "Sure, mov", interrupted=True)
    assert following is None and engine.index == 1 and engine.stage == "teach"
    to_check(engine, moved)
    assert engine.floor_open and engine.index == 1


def test_a_learner_turn_over_the_agreement_lands_on_the_destination_live():
    """Live, their words arrive while the agreement is still playing: the destination's
    heading goes up for the turn that answers them, and the agreement's end, when it
    arrives, closes the cut turn only."""
    async def run() -> None:
        scheduled: list = []
        live, state, _waits = _live(scheduled=scheduled)
        engine = live.engine
        speak(engine, engine.opening())  # s1 being taught
        live.user_turn("can we skip this part?")
        agreement = live.current

        async def chunks():
            for part in ["INTENT: next s2\nVERDICT: question\nTONE: warm\n", "Sure, mov"]:
                yield part

        heard = "".join([piece async for piece in live.stream(chunks())])
        assert engine.index == 1  # moved at read time
        card = live.user_turn("yes, the next one please")
        destination = live.current
        assert destination is not agreement and destination.kind == "teach"
        assert destination.target_id == "s2" and agreed_line() in card
        for task in scheduled:
            await task
        assert "heading:Thought groups" in state.document.log
        await live.tutor_final(heard, interrupted=True)  # the cut agreement's late end
        assert live.current is destination and engine.index == 1 and engine.stage == "teach"
        await live.tutor_final("Thought groups. Idea one.", interrupted=False)
        assert engine.index == 1 and live.current.target_id == "s2"

    asyncio.run(run())


def test_the_agreement_to_a_move_read_on_an_ungraded_turn_is_spoken_live():
    async def run() -> str:
        live, _state, _waits = _live(scheduled=[])
        speak(live.engine, live.engine.opening())
        live.user_turn("can we skip this part?")

        async def chunks():
            for part in ["INTENT: next\nTONE: warm\n", "Sure, moving on."]:
                yield part

        return "".join([piece async for piece in live.stream(chunks())])

    assert asyncio.run(run()).strip() == "Sure, moving on."


def test_a_turn_that_agrees_to_a_move_draws_nothing_of_the_next_move():
    """The move a turn would go on to teach (its notes, its passage, its pictures) goes up
    with the turn's selected feedback, and never under a turn that agrees to a move."""
    # s2's case check is the document's try-first question, so s2 opens on its case: its
    # brief first chunk, whose point writes a note and a list, is said in passing in the
    # turn that closes s1.
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    plan = feedback_runs_on().model_copy(deep=True)
    for chunk in plan.targets[1].chunks:
        if chunk.check is not None and chunk.check.case is not None:
            object.__setattr__(chunk.check, TRY_FIRST, True)

    def closing(intent: str):
        engine = LessonEngine(plan)
        to_check(engine)
        answer(engine, "correct")  # s1's own question is open: answering it closes s1
        assert engine.pending_check == "s1q1"
        beat = engine.on_learner(ANSWER)
        verdict = "correct" if intent == "answer" else "uncertain"
        return accept_assessment(engine, beat, judgment(engine, beat, verdict, intent=intent))

    answered = closing("answer")
    assert answered.then is not None and answered.then.target.id == "s2"
    assert [item.id for item in answered.board] == ["s2b1", "s2b2"]
    steered = closing("next")
    assert steered.auto_reveal == () and steered.board == () and steered.media == ()
    assert steered.then is None


def test_an_agreement_that_was_heard_whole_moves_as_before():
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)
    selected = _asked_to_move(engine, "can we skip this part?", "next", "s2")
    turn = finish_turn(engine, selected, "Okay, moving on.")
    assert turn.speech == "Okay, moving on."
    assert turn.next_beat is not None and turn.next_beat.kind == "teach"
    assert engine.index == 1 and agreed_line() in turn.next_beat.card


def test_moving_on_from_the_question_on_the_floor_skips_it_and_the_part_goes_on():
    """A bare move on with a check open (owner, 12 Nov 2026; TCY #8): that question is
    skipped and never asked again, and the part goes on from there; their words over the
    agreement land on what follows, never back on the question they left."""
    engine = LessonEngine(blueprint(optional=True))
    to_check(engine)
    assert engine.pending_check == "s1c2k"
    selected = _asked_to_move(engine, "skip this question", "next")
    turn = finish_turn(engine, selected, "Okay, mov", interrupted=True)
    assert turn.next_beat is None and engine.move_held
    s1 = engine.states["s1"]
    assert engine.index == 0 and s1.check("s1c2k").result == "skipped"
    assert s1.chunk("s1c2").status == "skipped"
    moved = engine.on_learner("okay, what next?")
    assert moved.target_id == "s1" and moved.then is not None
    assert moved.then.check_id == "s1q1"
    to_check(engine, moved)
    assert engine.pending_check == "s1q1" and engine.floor_open


def test_a_practice_target_that_shows_its_task_is_the_destination():
    """The Describe Image plan: "the questions" go to the practice target, whose task
    puts the bar chart up with its instruction, not to the theory target that merely asks
    one of the document's questions."""
    plan = _describe_image_plan()
    engine = LessonEngine(plan)
    engine.open_with("What is your experience with Describe Image so far?")
    moved = _steer(
        engine, "I want to skip to the questions please, the examples to work on.",
        "INTENT: goto s9",
    )
    assert moved is not None and engine.index == 8 and moved.kind == "task_present"
    assert moved.target_id == "s9"
    assert [item.id for item in moved.media] == plan.targets[8].tasks[0].stimulus.media
    assert agreed_line() in moved.card


def test_a_second_request_for_the_practice_while_on_it_never_goes_back_to_theory():
    """On the practice, a second request for the questions stays on the practice: its own
    task, never target 5, which only asks one of the document's questions."""
    plan = _describe_image_plan()
    engine = LessonEngine(plan)
    engine.open_with("What is your experience with Describe Image so far?")
    first = _steer(engine, "Yes, I have. Can you please skip to the practice questions?",
                   "INTENT: goto s9")
    assert first is not None and engine.index == 8 and first.target_id == "s9"
    speak(engine, first, "Here is the first image. " + (engine.pending_question or "Go."))
    assert engine.stage == "task"
    again = engine.on_learner("I want to see the worked examples and work around it.")
    assert engine.index == 8 and again.target_id == "s9"
    assert not engine.steers("quiz")  # the task on the floor is theirs: nothing moves
    assert not engine.steers("goto", "s9")
    assert engine.index == 8 and engine.stage == "task"


def test_from_a_teaching_target_a_named_practice_is_one_turn_away():
    """On a teaching target with the document's own question on the floor, "take me to
    the practice" read as goto with the practice target's id moves there at once; read as
    quiz, the question already on the floor is theirs to answer and nothing moves."""
    plan = _describe_image_plan()
    engine = LessonEngine(plan)
    _at_document_question(engine)
    assert engine.index == 4 and engine.floor_open and engine.pending_check == "s5q1"
    assert not engine.steers("quiz")
    stay = _asked_to_move(engine, "Alright, give me the question now.", "quiz")
    turn = speak(engine, stay, "It is on the board. " + engine.pending_question)
    assert turn.next_beat is None and engine.index == 4 and engine.pending_check == "s5q1"
    moved = _asked_to_move(engine, "Take me to the practice part.", "goto", "s9")
    turn = speak(engine, moved, "Sure, let's do that.")
    assert turn.next_beat is not None and engine.index == 8
    assert turn.next_beat.target_id == "s9" and agreed_line() in turn.next_beat.card


def _at_document_question(engine: LessonEngine) -> None:
    """The lesson taught, every check answered, up to target 5's own document question."""
    turn = speak(engine, engine.opening())
    for _ in range(80):
        if turn.next_beat is not None:
            turn = speak(engine, turn.next_beat)
            continue
        if engine.pending_check == "s5q1":
            return
        _beat, turn = answer(engine, "correct")
    raise AssertionError("target 5's question was never reached")
