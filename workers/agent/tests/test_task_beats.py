"""A target's tasks run in beats of their own (ADR-048), each put when the policy asks it at
the target's practice: present, prepare, perform, grade, review; the task's outcome is the
target's evidence. The instruction is said as written and nothing of the stimulus is
described; the preparation window is silence; the attempt is assessed by the model on the
private card as a lesson question is, a miss is met once with the key, written as the
tutor says it once the attempt closes, and nothing is asked again; the worked example is
demonstrated, its picture up first and its model answer walked through, never tried unless
the document sets it so; the asset of every task goes up before its instruction; a request
inside a task is the model's reading of the
learner's words, never code's, and code moves the task by its intent; a request for the
practice lands on the first practice task, and one for a task by its id on that task; a
reconnect resumes inside the task; the clock never cuts an attempt."""

from __future__ import annotations

import json
import logging

from support import (
    ANSWER,
    MODEL,
    TRANSCRIPT_WORDS,
    WHY,
    _request,
    answer,
    assessed,
    blueprint,
    describe,
    essay,
    judgment,
    present_speech,
    repeat,
    select,
    speak,
    task_plan,
    to_check,
    to_tasks,
    worked,
)
from support import taught_task_plan as plan
from tutor_agent.lesson.blueprint import Task
from tutor_agent.lesson.board_speech import ASK_TOKEN
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.navigate import RANK_TASK, RANK_TITLED, practice_rank
from tutor_agent.lesson.prompts import agreed_line, task_clock_line
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import agent_instructions, finish_turn, opener_line
from tutor_agent.limits import LESSON

TEACH = LESSON["teach"]
TIMING = LESSON["tasks"]["timing"]


def steer_to(engine: LessonEngine, heard: str, header: str):
    """The learner says ``heard``; the model reads it as ``header`` (an INTENT line) and
    agrees in a sentence; the destination is the next beat of that same turn."""
    beat = engine.on_learner(heard)
    turn = speak(engine, beat, f"{header}\nVERDICT: question\nSure, let's go.")
    assert turn.speech == "Sure, let's go."
    assert turn.next_beat is not None
    return turn.next_beat


# -- the plan hands over to the tasks --------------------------------------------------


def test_the_practice_target_hands_over_to_its_first_task_after_its_teaching():
    engine = LessonEngine(task_plan())
    to_check(engine)  # s1's chunk check
    answer(engine, "correct")  # on to s1's mastery question, the document's own
    beat = engine.on_learner(ANSWER)
    assert beat.kind == "grade"
    selected = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    # The feedback goes on to s2's one chunk, which asks nothing; nothing of the task is on
    # its card (the system message's list of parts names it).
    then = selected.then
    assert then is not None and then.target.id == "s2" and then.stage == "chunks"
    assert then.chunk_id == "s2c1" and not then.asks
    assert selected.heading == "Describe the images"
    assert "Worked example" not in selected.card
    turn = speak(engine, selected, "INTENT: answer\nGood. Now the images.")
    # The worked example comes first, demonstrated (TCY #19): its picture, its instruction
    # and its model answer are up before the turn, and nothing is asked of the learner.
    demo = turn.next_beat
    assert demo is not None and demo.kind == "task_model" and demo.task_phase == "grade"
    assert engine.stage == "task" and engine.task is not None and engine.task.id == "t-worked"
    assert demo.heading == "Worked example" and not demo.waits and not demo.listen_mode
    # The task is the check the policy asked at the target's practice: its outcome is that
    # check's, answered, never graded.
    state = engine.states["s2"]
    assert state.stage == "practice" and state.check_id == "t-worked"
    turn = speak(engine, demo, f"TONE: warm\nHere is a worked example. {MODEL} [[answered]]")
    present = turn.next_beat
    assert present is not None and present.kind == "task_present"
    assert present.task.id == "t-describe" and present.task_phase == "present"
    state = engine.states["s2"]
    assert state.check("t-worked").result == "answered"
    assert [record.check_id for record in state.checks] == ["t-worked", "t-describe"]
    assert not any("t-worked" in qid for qid in engine.learning_evidence.questions)


def test_a_target_with_practice_tasks_is_the_practice():
    lesson = plan()
    assert practice_rank(lesson.targets[1]) == RANK_TITLED
    only_worked = plan([worked()])
    assert practice_rank(only_worked.targets[1]) == RANK_TASK
    assert practice_rank(lesson.targets[0]) < RANK_TASK


# -- present: the instruction as written, nothing of the stimulus -----------------------


def test_the_present_card_says_the_instruction_verbatim_and_nothing_hidden():
    engine = LessonEngine(plan())
    engine.opening()  # s1's one turn, under way
    beat = steer_to(engine, "just give me the questions", "INTENT: goto s2")
    assert beat.kind == "task_present" and beat.task is not None
    task = beat.task
    assert task.id == "t-describe" and task.role == "practice"  # never the worked one
    assert task.instruction in beat.card and agreed_line() in beat.card
    assert task_clock_line(task) in beat.card and "25 seconds to prepare" in beat.card
    # Nothing the document holds back, and nothing of what the image shows.
    assert task.stimulus.hidden_text not in beat.card
    assert "Six stages" not in beat.card and "glass bottle" not in beat.card.casefold()
    assert "say NOTHING of what the image shows" in beat.card
    assert MODEL not in beat.card and WHY not in beat.card
    assert beat.listen_mode == "prepare" and beat.waits and beat.task_phase == "present"
    # The instruction is on the board in the question's ink, by code.
    written = [item for item in beat.auto_reveal if item.id.startswith(ASK_TOKEN)]
    # The instruction is the task's question: labelled as every question on the board is.
    assert written and written[0].text == f"Question: {task.instruction}"
    assert [m.id for m in beat.media] == ["m-process"]
    assert engine.pending_question == task.instruction and engine.pending_document
    # A jump to the practice keeps where it came from: the lesson goes back there after.
    assert engine.return_to == {"index": 0}


def test_the_present_card_never_leaks_the_key_or_the_options_answer():
    engine = LessonEngine(plan([select()]))
    beat = to_tasks(engine)
    task = beat.task
    assert "Key" not in beat.card and task.stimulus.hidden_text not in beat.card
    assert "handwriting helps recall" not in beat.card  # the options stay on the board
    assert beat.listen_mode == "short"  # no preparation time for a listening choice
    options = [item for item in beat.auto_reveal if item.id == "t-selecto"]
    assert options and options[0].lines == task.stimulus.options


def test_the_clock_sentence_is_the_documents_numbers_or_the_kinds_default():
    describe_task = Task.model_validate(describe())
    line = task_clock_line(describe_task)
    defaults = TIMING["speak_about"]
    assert f"{defaults['prepareSeconds']} seconds to prepare" in line
    assert f"{defaults['respondSeconds']} seconds to speak" in line
    written = task_clock_line(Task.model_validate(essay()))
    assert "10 minutes" in written and "between 5 and 75 words" in written
    assert "Use one sentence." in written
    assert "you have " in task_clock_line(Task.model_validate(repeat()))


def test_a_default_clock_is_said_as_this_practices_own_never_as_the_exams():
    # TCY: the tutor said 60 seconds for a 40-second task. A time the document states is
    # said as it is; one filled in from the task kind's default is this practice's own,
    # never a time of the exam the document does not give (A/B ab-confirm1, 5 Nov 2026:
    # "That is the standard timing for this kind of task" was an exam claim of code's).
    stated = Task.model_validate({**describe(), "timing": {"prepareSeconds": 25,
                                                           "respondSeconds": 40}})
    assert task_clock_line(stated).startswith("You have 25 seconds to prepare")
    defaulted = task_clock_line(Task.model_validate(describe()))
    defaults = TIMING["speak_about"]
    assert defaulted == (f"For this practice, you have {defaults['prepareSeconds']} seconds to "
                         f"prepare and {defaults['respondSeconds']} seconds to speak.")
    assert "standard" not in defaulted and "exam" not in defaulted


def test_the_task_card_leaves_every_time_to_the_clock_line():
    engine = LessonEngine(plan([describe()]))
    card = to_tasks(engine).card
    assert "how the time runs" not in card
    assert "the clock below is the only time you say" in card


# -- prepare: silence the tutor does not fill ---------------------------------------------


def test_prepare_is_a_silent_beat_that_is_never_re_asked():
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    turn = speak(engine, present, present_speech(present))
    prepare = turn.next_beat
    assert prepare is not None and prepare.kind == "task_prepare"
    assert prepare.card == "" and prepare.listen_mode == "prepare" and prepare.waits
    assert prepare.task_phase == "prepare" and engine.task_phase == "prepare"
    assert turn.listen_mode == "prepare" and engine.floor_open
    # The lab finishes a silent beat with no model turn: nothing spoken, same listening.
    silent = finish_turn(engine, prepare, "")
    assert silent.speech == "" and silent.next_beat is None and silent.listen_mode == "prepare"
    # Silence through the window is not a miss and not a re-ask: their go begins.
    beat = engine.on_silence()
    assert beat is not None and beat.kind == "task_perform" and beat.listen_mode == "monologue"
    assert "time starts now" in beat.card
    assert engine.task_phase == "perform"


def test_the_prepare_window_ended_by_speech_returns_nothing_and_opens_the_go():
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    assert engine.prepare_window_ended(reason="speech") is None
    assert engine.task_phase == "perform" and engine.floor_open
    assert engine.listen_mode() == "monologue"
    # Outside a window there is nothing to end.
    assert engine.prepare_window_ended(reason="window") is None


def test_a_task_with_no_preparation_passes_the_floor_straight_after_the_instruction():
    engine = LessonEngine(plan([essay()]))
    present = to_tasks(engine)
    assert present.listen_mode == "typed"
    turn = speak(engine, present, present_speech(present))
    assert turn.next_beat is None and engine.task_phase == "perform" and engine.floor_open
    assert turn.listen_mode == "typed" and engine.listen_mode() == "typed"


# -- perform and grade: the model's assessment, code's move ------------------------------


def test_a_monologue_is_assessed_by_the_model_and_the_card_quotes_the_learner():
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    engine.prepare_window_ended(reason="speech")
    beat = engine.on_performance(TRANSCRIPT_WORDS)
    assert beat.kind == "task_grade" and beat.grades and beat.listens
    assert beat.task_phase == "grade" and beat.task is not None and beat.task.id == "t-describe"
    assert engine.pending_answer == TRANSCRIPT_WORDS and "raw materials" in beat.card
    assert '"learnerAnswer"' in beat.card and beat.listen_mode == "monologue"
    # Until it is assessed the beat reveals nothing and allows no praise.
    assert not beat.allows_praise and not beat.board
    # The response path assesses it privately: the verdict is the model's, the card is
    # the task feedback card, and the evidence lands under the task's own id.
    selected = accept_assessment(engine, beat, assessed(
        TRANSCRIPT_WORDS, verdict="correct", good="you named the raw materials",
        fix="group the middle stages",
    ))
    assert selected.decision is not None and selected.decision.action == "advance"
    assert selected.assessment is not None and selected.assessment.verdict == "correct"
    assert selected.assessment.good == "you named the raw materials"
    assert selected.question_id == "s2:task:t-describe" and selected.allows_praise
    assert '"good": "you named the raw materials"' in selected.card
    turn = finish_turn(engine, selected, "TONE: warm\nYou named the raw materials.")
    record = engine.learning_evidence.questions["s2:task:t-describe"]
    assert record.verdicts == ("correct",) and record.result == "independent"
    assert turn.result is not None and turn.result.verdict == "correct"
    # Then the document's review question, as written, ungraded.
    review = turn.next_beat
    assert review is not None and review.kind == "task_review"
    assert "Which stage was hardest to name?" in review.card and review.listen_mode == "short"
    assert engine.pending_kind == "check_in"
    speak(engine, review, "[[ask]] Which stage was hardest to name?")
    ack = engine.on_learner("the furnace stage")
    assert ack.kind == "task_ack" and "the furnace stage" in ack.card and not ack.grades
    done = speak(engine, ack, "INTENT: answer\nThat one trips many people up.")
    assert done.next_beat is not None and done.next_beat.kind == "recap"
    assert engine.task is None and "s2" in engine.reached()[-1].id


def test_praise_follows_the_accepted_verdict_only():
    engine = LessonEngine(plan([select()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    assert engine.task_phase == "perform"
    wrong = engine.on_learner("A, the speaker warns against relying on memory")
    assert wrong.kind == "task_grade" and not wrong.allows_praise
    chosen = accept_assessment(engine, wrong, assessed("A", verdict="incorrect"))
    assert not chosen.allows_praise and chosen.decision.verdict == "incorrect"
    turn = finish_turn(engine, chosen, "TONE: warm\nGreat job! Not quite, try once more.")
    assert "Great job" not in turn.speech and turn.result.praise_allowed is False
    again = LessonEngine(plan([select()]))
    present = to_tasks(again)
    speak(again, present, present_speech(present))
    right = again.on_learner("C, handwriting helps recall")
    selected = accept_assessment(again, right, assessed("C", verdict="correct"))
    assert selected.decision.action == "advance" and selected.allows_praise


def test_the_key_is_shown_only_when_the_attempt_closes():
    """A miss is met once, as on any lesson question (TCY #7): what was good and what to
    fix, and the answer shown, written by the tutor as it says it; nothing is asked again.
    Before the attempt, nothing of the key is said."""
    engine = LessonEngine(plan([select()]))
    present = to_tasks(engine)
    task = present.task
    # Before the attempt, asking for the answer is the assessor's reading (a question):
    # it is met with nothing of the key, nothing graded, and the attempt still theirs.
    speak(engine, present, present_speech(present))
    asked = engine.on_learner("show me the answer")
    assert asked.kind == "task_grade"
    refused = accept_assessment(engine, asked, assessed(
        "show me the answer", intent="question", verdict="question",
    ))
    assert refused.decision.action == "clarify" and not refused.board
    assert "Key" not in refused.card and task.stimulus.hidden_text not in refused.card
    finish_turn(engine, refused, "TONE: warm\nAfter your try. Choose the summary.")
    assert engine.task_phase == "perform" and engine.floor_open
    assert not any(":task:" in qid for qid in engine.learning_evidence.questions)
    beat = engine.on_learner("B, the note-taking apps one")
    first = accept_assessment(engine, beat, assessed(
        "B", verdict="incorrect", good="you chose by the option's words",
        fix="listen for what the speaker says helps",
    ))
    assert first.decision.action == "correct" and "the key as printed: C" in first.card
    assert [item.id for item in first.board] == ["t-selectk", "t-selecth"]
    turn = finish_turn(
        engine, first,
        f"TONE: warm\nNot this time. [[t-selectk]] The key is C. [[t-selecth]] "
        f"The speaker said: {task.stimulus.hidden_text}",
    )
    # Written by the tutor as it said it: nothing drawn by code when the turn ends.
    assert [item.id for item in turn.reveals] == ["t-selectk", "t-selecth"]
    assert turn.reveals[0].text.startswith("Key: C")
    assert "t-selectk" in engine.revealed and "t-select:0" in engine._task_attempted
    record = engine.learning_evidence.questions["s2:task:t-select"]
    assert record.attempts == 1 and record.result == "shown"


def test_a_question_in_place_of_the_attempt_keeps_the_attempt_open_and_shows_nothing():
    engine = LessonEngine(plan([select()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    beat = engine.on_learner("wait, do I have to say the letter or the words?")
    selected = accept_assessment(
        engine, beat, assessed("do I have to say the letter", intent="question")
    )
    assert selected.decision is not None and selected.decision.action == "clarify"
    turn = finish_turn(engine, selected, "TONE: warm\nEither is fine. [[ask]] Choose the summary.")
    assert turn.next_beat is None and engine.task_phase == "perform" and engine.floor_open
    assert not any(item.id.startswith("t-selectk") for item in turn.reveals)
    assert "t-selectk" not in engine.revealed


def test_a_trailing_segment_after_the_attempt_closed_joins_the_attempt():
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    engine.prepare_window_ended(reason="speech")
    first = engine.on_performance("it shows the raw materials")
    assert first.task_phase == "grade"
    joined = engine.on_learner("and the final product")
    assert joined.kind == "task_grade"
    assert engine.pending_answer == "it shows the raw materials and the final product"


def test_nothing_heard_when_the_clock_ran_out_is_the_models_reading():
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    beat = engine.on_performance("")
    assert beat.kind == "task_grade"
    # The model reads an empty attempt as a non-answer: met once, as on a question.
    selected = accept_assessment(engine, beat, assessed("", verdict="incorrect",
                                                        reason="non_answer"))
    assert selected.decision is not None and selected.decision.action == "correct"
    unread = LessonEngine(plan([describe()]))
    present = to_tasks(unread)
    speak(unread, present, present_speech(present))
    beat = unread.on_performance("")
    selected = accept_assessment(unread, beat, assessed("", verdict="uncertain"))
    assert selected.decision is not None and selected.decision.action == "clarify"


# -- a worked example is demonstrated, never tried -----------------------------------------


def to_tasks_or_demo(engine: LessonEngine):
    """Teach through to the practice target's first task beat: a task put, or the worked
    example shown."""
    turn = speak(engine, engine.opening())
    for _ in range(30):
        if turn.next_beat is not None:
            if turn.next_beat.kind in ("task_present", "task_model"):
                return turn.next_beat
            turn = speak(engine, turn.next_beat)
            continue
        beat, turn = answer(engine, "correct")
        if beat.kind in ("task_present", "task_model"):
            return beat
    raise AssertionError("the tasks were never reached")


def test_a_worked_example_is_demonstrated_its_picture_first_and_never_attempted():
    """TCY #19 (owner, 12 Nov 2026): the worked example is shown, not tried. Its picture
    goes up first, then its instruction and its model answer, and the tutor walks through
    the model answer with why it works; the learner is asked nothing, nothing is graded,
    and the practice follows."""
    engine = LessonEngine(plan([worked(), describe()]))
    demo = to_tasks_or_demo(engine)
    task = demo.task
    assert demo.kind == "task_model" and task.role == "worked"
    assert "WORKED EXAMPLE, SHOWN" in demo.card and "they watch" in demo.card
    assert task.instruction in demo.card
    assert MODEL in demo.card and WHY in demo.card and not demo.allows_praise
    assert "No question, no 'your turn'" in demo.card
    # Up before the turn: its instruction's line, then its model answer, whole.
    assert [item.id for item in demo.auto_reveal][-1] == "t-workedm" and demo.show_first
    assert demo.auto_reveal[-1].text == MODEL
    assert [m.id for m in demo.media] == ["m-graph"]
    assert not demo.waits and not demo.listen_mode and engine.pending_question == ""
    turn = finish_turn(
        engine, demo,
        f"TONE: warm\nHere is how it is done. [[highlight: The process begins]] {MODEL} "
        "It names the start and the end.",
    )
    # Then the practice task, by itself.
    nxt = turn.next_beat
    assert nxt is not None and nxt.kind == "task_present" and nxt.task.id == "t-describe"
    assert nxt.heading == "Practice Task 1"
    assert "t-worked" not in engine._task_attempted
    assert not any("t-worked" in qid for qid in engine.learning_evidence.questions)


def test_the_demonstration_s_model_answer_is_never_withheld_live():
    """The model answer is the demonstration: the live guard lets it onto the board and
    into speech, though nothing was attempted."""
    from support import live_for

    live, _state = live_for(plan([worked(), describe()]))
    demo = to_tasks_or_demo(live.engine)
    live.current = demo
    assert live.engine.task_answered_items(demo.task, 0) == {0}
    assert live._withheld_reason(MODEL) == "" and live._withheld_reason(WHY) == ""


def test_words_over_the_demonstration_are_met_and_it_goes_on():
    engine = LessonEngine(plan([worked(), describe()]))
    demo = to_tasks_or_demo(engine)
    finish_turn(engine, demo, "TONE: warm\nHere is how it is", interrupted=True)
    again = engine.on_learner("why does it start with the raw materials?")
    assert again.kind == "task_model" and "They spoke while you were showing it" in again.card
    assert "do not start again" in again.card and not again.auto_reveal
    turn = finish_turn(engine, again, "INTENT: question\nTONE: warm\nBecause the process "
                                      "begins there. Back to the model.")
    assert turn.next_beat is not None and turn.next_beat.task.id == "t-describe"


def test_a_worked_example_the_document_sets_to_be_tried_first_is_attempted_first():
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    lesson = plan([worked(), describe()])
    object.__setattr__(lesson.targets[1].tasks[0], TRY_FIRST, True)
    engine = LessonEngine(lesson)
    present = to_tasks(engine)
    assert present.kind == "task_present" and present.task.id == "t-worked"
    assert "The document sets this worked example to be tried first" in present.card
    assert MODEL not in present.card and WHY not in present.card


def test_take_me_to_the_worked_example_shows_the_worked_task():
    engine = LessonEngine(plan())
    engine.opening()  # s1's one turn, under way
    beat = steer_to(engine, "can you take me to the worked example?", "INTENT: goto s2:t-worked")
    assert beat.kind == "task_model" and beat.task.id == "t-worked"
    assert agreed_line() in beat.card and engine.index == 1
    # Named by its part's id alone, the part's first practice task, whatever their words.
    other = LessonEngine(plan())
    other.opening()
    beat = steer_to(other, "can you take me to the worked example?", "INTENT: goto s2")
    assert beat.task.id == "t-describe"


def test_every_task_puts_its_asset_up_before_its_instruction():
    """TCY #19 (owner, 12 Nov 2026): the asset first (the picture drawn, the recording's
    play button offered), then the instruction and the question under it, then the tutor
    speaks."""
    import asyncio

    from support import live_for

    live, state = live_for(plan([describe()]))
    present = to_tasks(live.engine)
    live.current = None
    asyncio.run(live.begin(present))
    log = state.document.log
    picture = log.index("diagram:Process diagram")
    instruction = next(n for n, line in enumerate(log) if line.startswith("note:Question:"))
    assert picture < instruction


def test_each_task_is_listed_by_the_id_a_goto_names_and_a_card_on_its_part_says_it_was_tried():
    """The lesson's parts, each task by the id a goto names, are in the system message; a
    listening card names the part it is on, and the tasks of it already tried."""
    engine = LessonEngine(plan())
    system = agent_instructions(engine.blueprint, "Rakesh")
    assert '[worked example s2:t-worked "Worked example"]' in system
    assert '[practice s2:t-describe "Practice Task 1"]' in system
    assert '[practice s2:t-select "Practice Task 2"]' in system
    engine.opening()  # s1's one turn, under way
    beat = engine.on_learner("what comes later?")
    assert 'YOU ARE ON: s1 "Not a race".' in beat.card and "t-worked" not in beat.card
    engine._task_attempted.add("t-worked")
    present = steer_to(engine, "take me to the second task", "INTENT: goto s2:t-describe")
    speak(engine, present, present_speech(present))
    later, _turn = _request(engine, "which ones have I done?", "question")
    assert (
        'YOU ARE ON: s2 "Describe the images". Tasks already tried: s2:t-worked.' in later.card
    )


# -- items iterate -------------------------------------------------------------------------


def test_items_are_put_one_at_a_time_and_each_is_graded():
    engine = LessonEngine(plan([repeat()]))
    present = to_tasks(engine)
    assert present.listen_mode == "items" and not present.waits
    turn = speak(engine, present, present_speech(present))
    first = turn.next_beat
    assert first.kind == "task_perform" and first.task_item == 0 and first.listen_mode == "items"
    assert "press play" in first.card and [m.id for m in first.media] == ["m-s1"]
    assert "library" not in first.card  # the recording's words are never on the card
    speak(engine, first, "Press play on the first recording and repeat it.")
    assert engine.floor_open and engine.listen_mode() == "items"
    beat = engine.on_item_answer("the library will be closed for repairs", item=0)
    assert beat.kind == "task_grade" and beat.task_item == 0
    selected = accept_assessment(engine, beat, assessed("the library will be closed"))
    assert selected.decision.action == "advance"
    turn = finish_turn(engine, selected, "TONE: warm\nEvery word, in order.")
    second = turn.next_beat
    assert second.kind == "task_perform" and second.task_item == 1
    assert [m.id for m in second.media] == ["m-s2"] and engine.step_media()[0].id == "m-s2"
    speak(engine, second, "Now the second one: press play.")
    beat = engine.on_item_answer("please submit your essay by friday", item=1)
    turn = finish_turn(
        engine, accept_assessment(engine, beat, assessed("please submit")), "TONE: warm\nYes."
    )
    third = turn.next_beat
    assert third.task_item == 2
    speak(engine, third, "And the last: press play.")
    beat = engine.on_item_answer("the lecture has moved", item=2)
    turn = finish_turn(
        engine, accept_assessment(engine, beat, assessed("the lecture has moved")),
        "TONE: warm\nClose. Another set like this, or shall we go on?",
    )
    # The last item of a practice task ends on the choice: the floor is theirs.
    assert turn.next_beat is None and engine.task_phase == "choice" and engine.floor_open
    recorded = sorted(q for q in engine.learning_evidence.questions if ":task:" in q)
    assert recorded == [f"s2:task:t-repeat:item:{n}" for n in range(3)]
    beat = engine.on_learner("let's go on")
    assert beat.kind == "task_choice"


def test_on_after_the_last_targets_last_task_asks_whether_to_wrap_up():
    engine = LessonEngine(plan([select()]))
    beat = to_tasks(engine)
    speak(engine, beat, present_speech(beat))
    first = engine.on_learner("C")
    finish_turn(
        engine, accept_assessment(engine, first, assessed("C", verdict="correct")),
        "TONE: warm\n[[t-selectk]] C. Another, or on?",
    )
    assert engine.task_phase == "choice"
    beat = engine.on_learner("let's go on")
    turn = speak(engine, beat, "INTENT: next\nTONE: warm\nOn we go.")
    # That was the last target: on asks whether to wrap up first; a second on wraps up.
    assert turn.next_beat is not None and turn.next_beat.kind == "end_offer"
    speak(engine, turn.next_beat, "That was the last part. Wrap up now, or another go?")
    beat = engine.on_learner("let's go on")
    turn = speak(engine, beat, "INTENT: next\nTONE: warm\nSure.")
    assert turn.next_beat is not None and turn.next_beat.kind == "recap"


def test_inside_a_task_the_models_reading_moves_it_and_no_word_of_theirs_does():
    """Next skips the item (none graded, no key shown), the task again is the clarify
    card putting the instruction as written, the end steers, and words code once matched
    ("next question", "skip this one") are the attempt until the model reads them. A task
    left with no attempt is skipped, never asked again, and the next task follows."""
    from tutor_agent.lesson import engine as engine_module
    from tutor_agent.lesson import navigate

    assert not hasattr(navigate, "task_request") and not hasattr(engine_module, "task_request")
    engine = LessonEngine(plan([repeat(), select()]))
    present = to_tasks(engine)
    turn = speak(engine, present, present_speech(present))
    speak(engine, turn.next_beat, "Press play on the first recording.")
    selected, done = _request(engine, "next question", "next")
    assert "code has moved the lesson" in selected.card
    assert not selected.board and done.speech == "Sure."
    moved = done.next_beat
    assert moved.kind == "task_perform" and moved.task_item == 1
    speak(engine, moved, "Press play on the second.")
    again, done = _request(engine, "say it again please", "question")
    assert again.decision.action == "clarify" and done.next_beat is None
    assert "put the instruction again exactly as written" in again.card
    assert engine.task_phase == "perform" and engine.task_item == 1
    selected, done = _request(engine, "skip this one", "next")
    assert done.next_beat.kind == "task_perform" and done.next_beat.task_item == 2
    speak(engine, done.next_beat, "Press play on the third.")
    selected, done = _request(engine, "skip", "next")
    # Every item skipped: the task is skipped and never comes back; the next task is put.
    assert done.next_beat.kind == "task_present" and done.next_beat.task.id == "t-select"
    assert engine.states["s2"].check("t-repeat").result == "skipped"
    # Skipped items are never assessed or recorded.
    assert not any(":task:" in q for q in engine.learning_evidence.questions)
    # The end steers out of the task.
    stopped = LessonEngine(plan([select()]))
    present = to_tasks(stopped)
    speak(stopped, present, present_speech(present))
    _selected, done = _request(stopped, "I have to go now, bye", "stop")
    assert done.next_beat.kind == "recap" and stopped.stage == "recap"


def test_a_place_they_name_inside_a_task_steers_out_of_it():
    engine = LessonEngine(plan([select()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    beat = engine.on_learner("take me back to the first part")
    selected = accept_assessment(engine, beat, json.dumps({
        "verdict": "uncertain", "reason": "non_answer", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": "goto",
        "navigationTarget": "s1", "evidence": "",
    }))
    done = finish_turn(engine, selected, "TONE: warm\nSure.")
    assert done.next_beat.target_id == "s1" and engine.index == 0 and engine.task is None


def test_another_one_at_the_choice_is_another_go_never_the_recap():
    engine = LessonEngine(plan([select()]))
    beat = to_tasks(engine)
    speak(engine, beat, present_speech(beat))
    first = engine.on_learner("C")
    finish_turn(
        engine, accept_assessment(engine, first, assessed("C", verdict="correct")),
        "TONE: warm\n[[t-selectk]] C. Another, or on?",
    )
    assert engine.task_phase == "choice"
    choice = engine.on_learner("Okay, another one.")
    assert choice.kind == "task_choice"
    turn = speak(engine, choice, "INTENT: quiz\nTONE: warm\nSure, another go.")
    assert turn.speech == "Sure, another go."
    assert turn.next_beat.kind == "task_present" and turn.next_beat.task.id == "t-select"
    assert engine.stage == "task" and not engine.finished


# -- navigation into and out of tasks ----------------------------------------------------


def test_a_request_for_the_practice_lands_on_the_first_practice_task_in_one_turn():
    engine = LessonEngine(plan())
    engine.open_with(opener_line(engine.blueprint))
    beat = steer_to(engine, "Just get me to the questions please", "INTENT: goto s2")
    assert beat.kind == "task_present" and beat.task.id == "t-describe"
    assert engine.index == 1 and engine.stage == "task"
    # The first target is left untaught, kept to come back to once the practice is done.
    assert engine.states["s1"].status == "unseen" and engine.return_to == {"index": 0}
    assert engine.pending_intent == "goto" and not hasattr(engine, "practice_forced")
    assert beat.heading == "Practice Task 1"


def test_inside_a_task_a_request_for_the_practice_moves_nothing():
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    assert not engine.steers("quiz") and engine._quiz_pending()
    # Their monologue mentions the practice: it is the attempt, not a request.
    beat = engine.on_performance("I want to practise describing the raw materials more")
    assert beat.kind == "task_grade" and engine.task is not None


def test_moving_on_from_the_last_task_leaves_the_part_and_a_steer_out_leaves_the_task():
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    _selected, done = _request(engine, "let's move on", "next")
    beat = done.next_beat
    # The last target's last task: moving on asks whether to wrap up, never ends the lesson.
    assert beat.kind == "end_offer" and engine.task is None and "t-describe" in engine._tasks_done
    assert engine.stage == "offer" and not engine.finished
    other = LessonEngine(plan([describe()]))
    present = to_tasks(other)
    speak(other, present, present_speech(present))
    reply = other.on_learner("can we stop here?")
    turn = speak(other, reply, "INTENT: stop\nSure, let's stop.")
    assert turn.next_beat is not None and turn.next_beat.kind == "recap"


def test_a_question_before_the_attempt_is_the_assessors_reading_and_the_task_is_put_again():
    """Code reads no question shape in the learner's words (18 Oct 2026): what they say
    in the preparation window is their attempt until the private assessor reads it as a
    question; then the turn meets it, nothing is graded, nothing of the stimulus is said,
    and the task is put again."""
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    assert engine.task_phase == "prepare"
    attempt = engine.on_learner("can I see the picture bigger?")
    assert attempt.kind == "task_grade" and attempt.grades and attempt.listens
    selected = accept_assessment(engine, attempt, assessed("can I see the picture bigger?",
                                                           intent="question"))
    assert selected.decision is not None and selected.decision.action == "clarify"
    assert "Their words could not be read as the attempt, or they asked" in selected.card
    assert "Six stages" not in selected.card and MODEL not in selected.card
    turn = finish_turn(engine, selected, "TONE: warm\nTap it to enlarge it. Then your go.")
    assert not hasattr(engine, "_learner_question") and not turn.reveals
    assert engine.floor_open and engine.task_phase == "perform" and turn.next_beat is None
    # Nothing of the task was graded or recorded: the attempt is still theirs to give.
    assert not any(":task:" in qid for qid in engine.learning_evidence.questions)


# -- a selection heard twice at most ------------------------------------------------------


def test_a_selection_the_model_could_not_read_is_asked_to_confirm_then_taken_as_it_reads():
    """Lab, 12 Oct 2026: fourteen "give me the letter once more" turns on a lone B.
    Whether a lone letter could be heard is the model's reading (uncertain: the tutor
    asks once, by the option's words, and no attempt is spent); the next hearing is
    whatever the model reads it as. No letter list, no settled flag in code."""
    engine = LessonEngine(plan([select()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    assert engine.task_phase == "perform"
    beat = engine.on_learner("B")
    assert beat.kind == "task_grade"
    selected = accept_assessment(engine, beat, assessed("B", verdict="uncertain"))
    assert selected.decision is not None and selected.decision.action == "clarify"
    assert "confirm it by its words" in selected.card
    turn = finish_turn(engine, selected, "TONE: warm\nB or D? Say the option's words.")
    assert turn.next_beat is None and engine.task_phase == "perform"
    assert not any(":task:" in q for q in engine.learning_evidence.questions)
    again = engine.on_learner("B, the note-taking apps one")
    selected = accept_assessment(engine, again, assessed("B", verdict="incorrect"))
    assert selected.decision is not None and selected.decision.action == "correct"
    assert engine.snapshot().get("taskClarified") is None
    # A reconnect in the middle keeps the attempt open and the key withheld.
    saved = engine.snapshot()
    assert saved["stage"] == "task" and saved["taskPhase"] == "grade"
    resumed = LessonEngine(plan([select()]))
    resumed.restore(saved)
    beat = resumed.resume_beat()
    assert beat.kind == "task_grade" and "t-select:0" not in resumed._task_attempted


# -- the clock, the snapshot, the brain log ----------------------------------------------


def test_the_clock_lets_the_tasks_run_and_leaves_the_recap_its_time():
    """With time left the tasks run after the teaching before them; with only the recap's
    time left, the recap comes instead, and the practice is carried over."""
    now = {"t": 0.0}
    engine = LessonEngine(task_plan([describe(), select()]), session_seconds=480,
                          clock=lambda: now["t"])
    reserve = float(LESSON["pace"]["recapReserveSeconds"])
    to_check(engine)
    answer(engine, "correct")  # the chunk's check: on to the mastery question
    beat = engine.on_learner(ANSWER)
    selected = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    assert selected.then is not None and selected.then.target.id == "s2"
    now["t"] = 480 - reserve - 60  # a minute of teaching left before the recap
    present = speak(engine, selected, "INTENT: answer\nGood.").next_beat
    assert present.kind == "task_present" and present.task.id == "t-describe"
    assert "TIME: about 3 minutes" in present.card
    speak(engine, present, present_speech(present))
    engine.prepare_window_ended(reason="speech")
    beat = engine.on_performance(TRANSCRIPT_WORDS)
    selected = accept_assessment(engine, beat, assessed(TRANSCRIPT_WORDS))
    now["t"] = 480 - reserve + 1  # only the recap's time is left
    recap = finish_turn(engine, selected, "TONE: warm\nGood.").next_beat
    assert recap is not None and recap.kind == "recap" and "Time is nearly up" in recap.card
    assert engine.states["s2"].flagged("carried_over")


def test_a_reconnect_resumes_inside_the_task():
    engine = LessonEngine(plan([describe(), select()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    assert engine.task_phase == "prepare"
    saved = json.loads(json.dumps(engine.snapshot()))
    assert saved["taskIndex"] == 0 and saved["taskPhase"] == "prepare" and saved["stage"] == "task"
    other = LessonEngine(plan([describe(), select()]))
    other.restore(saved)
    assert other.stage == "task" and other.task.id == "t-describe" and other.task_phase == "prepare"
    beat = other.resume_beat()
    assert beat.kind == "task_present" and beat.task.id == "t-describe"
    # Mid-performance with the floor open: the caller welcomes them back and listens.
    engine.prepare_window_ended(reason="speech")
    perform = LessonEngine(plan([describe(), select()]))
    perform.restore(json.loads(json.dumps(engine.snapshot())))
    assert perform.resume_beat() is None and perform.listen_mode() == "monologue"
    # Mid-feedback: the attempt was in, so the grade is spoken again.
    engine.on_performance(TRANSCRIPT_WORDS)
    graded = LessonEngine(plan([describe(), select()]))
    graded.restore(json.loads(json.dumps(engine.snapshot())))
    beat = graded.resume_beat()
    assert beat.kind == "task_grade" and graded.pending_answer == TRANSCRIPT_WORDS
    assert beat.grades and graded.task_attempt == TRANSCRIPT_WORDS


def test_the_brain_logs_every_task_phase_with_its_grade(caplog):
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = LessonEngine(plan([describe()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    engine.on_silence()  # the window runs out
    beat = engine.on_performance(TRANSCRIPT_WORDS)
    turn = finish_turn(
        engine, accept_assessment(engine, beat, assessed(TRANSCRIPT_WORDS)), "TONE: warm\nGood."
    )
    speak(engine, turn.next_beat, "[[ask]] Which stage was hardest to name?")
    lines = [r.getMessage() for r in caplog.records if r.name == "tutor-agent.brain"]
    events = {line.split()[1] for line in lines}
    for event in (
        "event=task_present", "event=task_prepare", "event=task_perform", "event=task_grade",
        "event=task_reveal", "event=task_review",
    ):
        assert event in events, event
    graded = next(line for line in lines if "event=task_grade" in line)
    assert "task=t-describe" in graded and "kind=speak_about" in graded and "item=0" in graded
    assert "phase=grade" in graded and "attempt=1" in graded and "listen_mode=monologue" in graded
    assessed_line = next(
        line for line in lines if "event=assess " in line and "beat=task_grade" in line
    )
    assert "verdict=correct" in assessed_line and "task=t-describe" in assessed_line
    prepared = next(line for line in lines if "event=task_prepare" in line)
    assert "listen_mode=prepare" in prepared and "seconds=" in prepared


def test_a_plan_without_tasks_quizzes_on_its_checks():
    engine = LessonEngine(blueprint(optional=True))  # no target has a task
    engine.opening()  # s1's first turn, under way: s1c1 in passing, s1c2 taught
    beat = steer_to(engine, "skip this, just give me the questions", "INTENT: quiz")
    # The check of the part's chunk ahead, asked now, before its teaching: no task is run.
    assert beat.kind == "quiz" and beat.target_id == "s1" and beat.task is None
    assert beat.then is not None and beat.then.check_id == "s1c2k"
    assert beat.then.purpose == "check_first"
    assert engine.listen_mode() == ""


def test_a_check_the_learner_asked_for_is_open_for_their_answer():
    engine = LessonEngine(blueprint(optional=True))
    engine.opening()
    beat = steer_to(engine, "skip this, just give me the questions", "INTENT: quiz")
    speak(engine, beat)
    assert engine.stage == "ask" and engine.pending_check == "s1c2k"
    assert engine.on_learner(ANSWER).grades
