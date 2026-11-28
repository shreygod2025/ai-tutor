"""One grading path for everything (user decision, 18 Oct 2026): a task attempt is
assessed by the same private assessment call as a lesson question. The card carries what
was asked, what the document says counts (the key, the accepted forms, the model
response, the focus, the checklist), the stimulus the tutor holds and the learner's
words; the model returns the lesson's JSON plus one line of what was good and one of what
to fix. Code keeps three jobs: the key stays off the board and out of speech until the
attempt closes, the verdict goes into the ledger under the task, and the move is picked
as for a lesson question: a right attempt advances, any other is met once with its answer,
never asked again. No per-kind grader, no regex, no threshold, no "not judged" list."""

from __future__ import annotations

import json
from typing import Any

import pytest

from support import (
    MODEL,
    TRANSCRIPT_WORDS,
    WHY,
    assessed,
    attempt,
    describe,
    essay,
    present_speech,
    select,
    speak,
    to_tasks,
    worked,
)
from support import taught_task_plan as plan
from tutor_agent.lesson import pedagogy
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import (
    accept_assessment,
    assessment_request,
    task_hidden_secrets,
)
from tutor_agent.lesson.turns import agent_instructions, finish_turn
from tutor_agent.limits import ENUMS, LESSON


def _tried(lesson):
    """``lesson`` with its worked example set by the document to be tried first: it runs
    as a task attempted before its model answer is shown."""
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    for target in lesson.targets:
        for task in target.tasks:
            if task.role == "worked":
                object.__setattr__(task, TRY_FIRST, True)
    return lesson

FOCUS = "Identify the raw materials and the final product"
CHECKLIST = "Did I group the middle stages?"
NOT_SAID = ("transcript cannot", "transcript can't", "not judged", "cannot judge",
            "could not judge", "notJudged")


def describing() -> dict[str, Any]:
    task = describe()
    task["checklist"] = [CHECKLIST]
    task["key"] = "Sand, soda ash and limestone become bottles."
    return task


def test_the_per_kind_graders_and_their_thresholds_are_gone() -> None:
    for name in (
        "grade_task", "TaskGrade", "task_assessment", "choose_task_action", "TASK_ACTION",
        "SPOKEN_ALIKE", "NOT_FROM_SPEECH", "NOT_FROM_SPOKEN_TEXT", "task_rubric",
        "task_item_answers", "TASK_GRADING",
    ):
        assert not hasattr(pedagogy, name), name
    assert "taskGrading" not in LESSON["tasks"] and "taskGradable" not in ENUMS
    assert "maxGradeMismatch" not in LESSON["gates"]["taskGates"]
    assert "feedback" not in LESSON["pedagogy"]["actions"]


# -- (a) a speak_about attempt: the card, the verdict, the withheld key -----------------


def test_a_speak_about_attempt_is_assessed_on_the_lesson_card_with_the_document_rubric():
    engine = LessonEngine(plan([describing()]))
    beat = attempt(engine, TRANSCRIPT_WORDS)
    assert beat.kind == "task_grade" and beat.grades
    card = assessment_request(engine, beat)
    assert card is not None and card.startswith("ASSESS THE CURRENT RESPONSE")
    task = beat.task
    assert task.instruction in card and FOCUS in card and CHECKLIST in card
    assert task.stimulus.hidden_text in card  # the stimulus the tutor holds
    assert "Six stages of glass bottle manufacturing" in card  # what the image shows
    assert TRANSCRIPT_WORDS in card and task.key in card  # private: the key may be seen
    assert "return good and fix" in card
    assert "never claim to hear pronunciation" in card.casefold()
    # The model's verdict is recorded and expressed: a partial attempt is met once, what
    # was good and what to fix, and the attempt closes with its key, never asked again.
    selected = accept_assessment(engine, beat, assessed(
        TRANSCRIPT_WORDS, verdict="partial", met=(FOCUS,), missing=(CHECKLIST,),
        good="you named the raw materials and the final product",
        fix="say the middle stages as two or three steps",
    ))
    assert selected.decision.action == "correct" and selected.decision.verdict == "partial"
    assert "say the middle stages as two or three steps" in selected.card
    assert not selected.allows_praise
    secrets = task_hidden_secrets(
        task, phase="grade", answered_items=engine.task_answered_items(task, 0),
        clarifying=selected.decision.action not in ("advance", "correct"),
    )
    assert task.key not in secrets
    finish_turn(engine, selected, "TONE: warm\nGood start. The middle stages were missing.")
    assert engine.task_phase != "perform"
    record = engine.learning_evidence.questions["s2:task:t-describe"]
    assert record.verdicts == ("partial",) and record.attempts == 1
    assert record.met_criteria == (FOCUS,) and record.missing_criteria == (CHECKLIST,)


def test_task_assessment_feedback_uses_only_observed_wording_content_and_structure():
    task = describing()
    task["checklist"] += ["Did I use the full response time?", "Was my speech fluent?"]
    engine = LessonEngine(plan([task]))
    beat = attempt(engine, TRANSCRIPT_WORDS)
    private = assessment_request(engine, beat)
    assert "No measured speaking duration or audio is supplied" in private
    assert "response time is an allowance" in private
    assert "neither met nor missing and does not lower the verdict" in private
    assert "Nothing about them belongs in good or fix" in private
    assert "If no observable strength supports good, return an empty string" in private
    assert "assumed problem with their delivery or the time they used" in private
    selected = accept_assessment(engine, beat, assessed(
        TRANSCRIPT_WORDS, verdict="correct", met=(FOCUS,),
        good="You named the raw materials and final product", fix="",
    ))
    assert selected.assessment.verdict == "correct" and selected.decision.action == "advance"
    assert "no measured duration is provided" in selected.card
    assert "does not authorize a claim beyond the observed wording and content" in selected.card
    assert "thinking under time pressure, even when the verdict is correct" in selected.card


def test_partial_task_feedback_names_what_was_good_in_speech_and_gates_congratulation():
    engine = LessonEngine(plan([describing()]))
    beat = attempt(engine, TRANSCRIPT_WORDS)
    selected = accept_assessment(engine, beat, assessed(
        TRANSCRIPT_WORDS, verdict="partial", met=(FOCUS,), missing=(CHECKLIST,),
        good="You named the materials", fix="Group the stages in the middle",
    ))
    assert selected.decision.action == "correct" and not selected.allows_praise
    # TCY item 15: what was done well comes first. It is feedback, said in speech; only
    # congratulation and calling the whole attempt right belong to the gated channel.
    assert "What was good (good) is feedback on their own words and belongs in speech" in (
        selected.card
    )
    assert "never call the attempt right, complete or mastered overall" in selected.card
    # How the two channels are labelled is the system message's, said once for the lesson.
    system = agent_instructions(engine.blueprint, "Rakesh")
    assert "<praise> holds congratulation" in system
    assert "Saying plainly what one part of their answer does is feedback" in system
    assert "inside that SAME speech span, BEFORE </speech>" in selected.card
    assert f'"missingCriteria": ["{CHECKLIST}"]' in selected.card


# -- (b) select_one: the model's quote is the choice; a doubt lets the tutor ask --------


def test_a_selection_is_the_models_reading_with_no_letter_regex():
    engine = LessonEngine(plan([select()]))
    beat = attempt(engine, "C")
    raw = json.loads(assessed("C", verdict="correct"))
    raw["evidence"] = "C"
    selected = accept_assessment(engine, beat, json.dumps(raw))
    assert selected.decision.action == "advance" and selected.allows_praise
    assert selected.assessment.evidence == "C"
    record_after = finish_turn(engine, selected, "TONE: warm\nYes. [[t-selectk]] C.")
    assert record_after.result.verdict == "correct"
    assert engine.learning_evidence.questions["s2:task:t-select"].result == "independent"
    # The model could not tell B from D: the next turn asks by the option's words and
    # the attempt is still open, nothing spent.
    doubt = LessonEngine(plan([select()]))
    beat = attempt(doubt, "B")
    selected = accept_assessment(doubt, beat, assessed("B", verdict="uncertain"))
    assert selected.decision.action == "clarify" and not selected.board
    assert "confirm it by its words" in selected.card
    assert "handwriting helps recall" not in selected.card and "Key" not in selected.card
    finish_turn(doubt, selected, "TONE: warm\nB or D? Which words?")
    assert doubt.task_phase == "perform" and doubt.floor_open
    assert not any(":task:" in q for q in doubt.learning_evidence.questions)


# -- (c) write_text: no form rule in code --------------------------------------------


def test_a_written_text_over_the_limit_is_correct_when_the_model_says_so():
    task = essay()
    task["timing"] = {"totalMinutes": 10, "minWords": 5, "maxWords": 10, "sentenceLimit": 1}
    engine = LessonEngine(plan([task]))
    eleven = "Honeybees share directions with a dance so the hive finds the flowers quickly."
    assert len(eleven.split()) > 10
    beat = attempt(engine, eleven)
    card = assessment_request(engine, beat)
    assert '"maxWords": 10' in card  # the document's own limit is the model's to weigh
    selected = accept_assessment(engine, beat, assessed(eleven, verdict="correct"))
    assert selected.decision.action == "advance" and selected.decision.verdict == "correct"
    # The attempt counts once its feedback has been heard.
    assert "s2:task:t-essay" not in engine.learning_evidence.questions
    finish_turn(engine, selected, "TONE: warm\nThat is the idea in one sentence.")
    record = engine.learning_evidence.questions["s2:task:t-essay"]
    assert record.attempts == 1 and record.verdicts == ("correct",)


# -- (d) the feedback turn: ack, good, fix, then the model answer shown and walked through -


def test_the_feedback_turn_acknowledges_then_good_then_fix_then_promises_the_model_answer():
    engine = LessonEngine(_tried(plan([worked(), describe()])))
    beat = attempt(engine, "the raw materials go in and bottles come out")
    selected = accept_assessment(engine, beat, assessed(
        "the raw materials go in", verdict="correct",
        good="you named the raw materials", fix="name the final product in one phrase",
    ))
    card = selected.card
    order = [card.index(mark) for mark in (
        "first meet the attempt", "what was good (good)", "what to fix next (fix)",
        "THEN, after the good and the fix, ONE short sentence of your own that you will "
        "show them a model answer now",
    )]
    assert order == sorted(order), order
    # The closing feedback carries no model text and its beat draws nothing.
    assert MODEL not in card and WHY not in card and "Board to reveal" not in card
    assert "[[answered]]" not in card and "EXACTLY as written" not in card
    assert not selected.board and not selected.auto_reveal and selected.answer_follows
    turn = finish_turn(
        engine, selected,
        "TONE: warm\nGood. You named the raw materials. Next time name the final product. "
        "Let me show you a model answer.",
    )
    assert not turn.reveals
    model = turn.next_beat
    assert model is not None and model.kind == "task_model"
    assert [item.id for item in model.auto_reveal] == ["t-workedm"]
    # A feedback turn that writes the model anyway draws nothing: it is not on its card.
    other = LessonEngine(_tried(plan([worked(), describe()])))
    beat = attempt(other, "the raw materials go in and bottles come out")
    selected = accept_assessment(other, beat, assessed("the raw materials", verdict="correct"))
    turn = finish_turn(other, selected, f"TONE: warm\nGood. [[t-workedm]] The model: {MODEL}")
    assert not turn.reveals and turn.rejected_tokens == ["t-workedm"]


# -- (e) nothing in the cards tells the learner what a transcript cannot do ------------


def test_the_assessment_and_feedback_cards_never_say_a_transcript_cannot():
    engine = LessonEngine(plan([describing()]))
    beat = attempt(engine, TRANSCRIPT_WORDS)
    private = assessment_request(engine, beat)
    for verdict, action in (("correct", "advance"), ("incorrect", "correct")):
        fresh = LessonEngine(plan([describing()]))
        beat = attempt(fresh, TRANSCRIPT_WORDS)
        selected = accept_assessment(fresh, beat, assessed(TRANSCRIPT_WORDS, verdict=verdict))
        assert selected.decision.action == action
        for phrase in NOT_SAID:
            assert phrase.casefold() not in selected.card.casefold(), (action, phrase)
            assert phrase.casefold() not in private.casefold(), phrase
        # TCY D5: naming what the voice cannot be heard for primed the tutor to say so.
        assert "Talk about what they said" in selected.card
        assert "Say nothing about how anything sounded" in selected.card
        assert "pronunciation" not in selected.card.casefold()
        assert "could not hear" not in selected.card


def test_a_domain_term_from_the_example_material_is_vocabulary_never_a_test():
    """TCY, 15 Oct 2026: "asking a student to explain annealing shifts focus from the
    language skill"; live 18 Oct: "one thing to add next time: name the annealing lehr".
    The compiler never asks for such a word, the private assessor never makes it the fix,
    the feedback turn gives it as vocabulary after the fix, and the tutor explains it in a
    sentence when it comes up. No list of terms: the rule is lesson-agnostic."""
    from tutor_agent.lesson.compiler import AUTHOR_SYSTEM
    from tutor_agent.lesson.prompts import TUTOR_SYSTEM

    author = " ".join(AUTHOR_SYSTEM.split())
    tutor = " ".join(TUTOR_SYSTEM.split())
    # In a language lesson; in a subject lesson the subject's terms are the content.
    assert (
        "In a language lesson it is the language or communication capability, not "
        "incidental subject knowledge from a chart, picture, recording or passage"
        in author
    )
    assert "are vocabulary the tutor gives, never a question" in author
    assert "In a subject lesson that is the subject itself" in author
    assert "is vocabulary, never a knowledge test" in tutor
    assert "explain it in one sentence as vocabulary and go on" in tutor
    assert "In a subject lesson, a term, a formula or a method the material sets out" in tutor
    engine = LessonEngine(plan([describing()]))
    beat = attempt(engine, TRANSCRIPT_WORDS)
    private = assessment_request(engine, beat)
    assert "a domain term from the model response they did not use" in private
    assert "is never the fix" in private
    selected = accept_assessment(engine, beat, assessed(TRANSCRIPT_WORDS, verdict="incorrect"))
    assert "is never the thing to fix" in selected.card
    assert "it may be given briefly as vocabulary" in selected.card


def test_explicit_vocabulary_targets_keep_the_documents_rubric_through_feedback():
    task = describing()
    task["instruction"] = "Explain the word annealing as it is used in this passage."
    task["focus"] = ["Explain the target vocabulary in context"]
    task["checklist"] = ["Did I give the word's meaning in this passage?"]
    task["key"] = "Cooling glass slowly to make it less brittle."
    engine = LessonEngine(plan([task]))
    beat = attempt(engine, "It means cooling the glass.")
    private = assessment_request(engine, beat)
    assert task["instruction"] in private and task["key"] in private
    assert task["focus"][0] in private and task["checklist"][0] in private
    assert "explicitly teaches that word as the task's vocabulary target" in private
    selected = accept_assessment(engine, beat, assessed(
        "It means cooling the glass.", verdict="partial",
        met=(task["focus"][0],), missing=(task["checklist"][0],),
        fix="Make the meaning in this passage more precise",
    ))
    assert selected.decision.verdict == "partial"  # the private model owns the verdict
    assert selected.decision.action == "correct"  # met once, its answer shown
    assert "task's vocabulary target, follow the approved language rubric" in selected.card


# -- (f) the hand-over is explained once ---------------------------------------------


def _second() -> dict:
    return {**describe(), "id": "t-describe-2", "heading": "Practice Task 2"}


def test_the_second_task_is_put_without_the_stay_quiet_sentence():
    engine = LessonEngine(plan([describe(), _second()]))
    first = to_tasks(engine)
    assert "quiet" in first.card
    speak(engine, first, present_speech(first))
    engine.prepare_window_ended(reason="speech")
    beat = engine.on_performance(TRANSCRIPT_WORDS)
    selected = accept_assessment(engine, beat, assessed(TRANSCRIPT_WORDS))
    turn = finish_turn(engine, selected, "TONE: warm\nGood.")
    review = turn.next_beat
    speak(engine, review, "[[ask]] Which stage was hardest to name?")
    done = speak(engine, engine.on_learner("the furnace"), "INTENT: answer\nFair enough.")
    second = done.next_beat
    assert second is not None and second.kind == "task_present"
    assert second.task.id == "t-describe-2"
    assert "quiet" not in second.card and "know the routine" in second.card
    assert "stay quiet" not in second.card
    # A reconnect remembers that the routine was explained.
    resumed = LessonEngine(plan([describe(), _second()]))
    resumed.restore(json.loads(json.dumps(engine.snapshot())))
    assert "quiet" not in resumed.resume_beat().card


# -- one attempt, met once, as on a lesson question ----------------------------------


@pytest.mark.parametrize("verdict,action,expected", [
    ("incorrect", "correct", "shown"),
    ("partial", "correct", "shown"),
    ("correct", "advance", "independent"),
])
def test_one_attempt_met_once_as_on_any_question(verdict, action, expected):
    """TCY #7: no re-ask loop. The attempt is met once and closes: right, it advances;
    any other, what was good, what to fix and the key; never one more try."""
    engine = LessonEngine(plan([select()]))
    beat = attempt(engine, "A")
    one = accept_assessment(engine, beat, assessed("A", verdict=verdict))
    assert one.decision.action == action
    assert one.board and one.board[0].id == "t-selectk"
    finish_turn(engine, one, "TONE: warm\n[[t-selectk]] The key is C.")
    record = engine.learning_evidence.questions["s2:task:t-select"]
    assert record.attempts == 1 and record.result == expected
    assert "t-select:0" in engine._task_attempted and engine.task_phase != "perform"


# -- (h) after a practice attempt: another go at this kind, or on ----------------------


def test_a_practice_tasks_feedback_ends_on_the_choice_and_another_go_is_the_next_task():
    """TCY, 15 Oct 2026: "when the student asked for more practice examples, the tutor
    gave one and returned to the lecture". The feedback that closes a practice task ends
    by asking whether they want another go at this kind or to move on; code reads their
    answer by the intent the model writes: another go is the part's next task, else the
    same task again; on is on. A worked example's feedback moves on by itself."""
    choice = "another go at this kind of task, or on to what comes next"
    # The worked example tried first: no choice; its model answer follows, then on.
    engine = LessonEngine(_tried(plan([worked(), select()])))
    beat = attempt(engine, "the raw materials go in and bottles come out")
    selected = accept_assessment(engine, beat, assessed("the raw materials", verdict="correct"))
    assert choice not in selected.card and selected.answer_follows
    model = finish_turn(engine, selected, "TONE: warm\nGood. Here is a model answer.").next_beat
    assert model.kind == "task_model" and choice not in model.card
    assert "code moves on" in model.card
    # A practice task with another of its kind after it: the choice, and "another" goes there.
    another = {**select(), "id": "t-select-again"}
    engine = LessonEngine(plan([select(), another]))
    beat = attempt(engine, "C")
    selected = accept_assessment(engine, beat, assessed("C", verdict="correct"))
    closing = selected.card.index(f"{choice}. No other question of your own, no second task.")
    assert closing > selected.card.index("THEN, after the good and the fix")
    assert "code moves on" not in selected.card
    turn = finish_turn(engine, selected, "TONE: warm\n[[t-selectk]] C. Another, or on?")
    assert turn.next_beat is None and engine.task_phase == "choice" and engine.floor_open
    # Read by the model, never by code.
    beat = engine.on_learner("yes please, more practice like this")
    assert beat.kind == "task_choice" and "INTENT quiz" in beat.card
    turn = speak(engine, beat, "INTENT: quiz\nTONE: warm\nSure, here is another.")
    assert turn.speech == "Sure, here is another."
    assert turn.next_beat.kind == "task_present" and engine.task.id == "t-select-again"
    # The only practice task of its part: "another" is the same task again, a fresh go.
    engine = LessonEngine(plan([select()]))
    beat = attempt(engine, "C")
    finish_turn(
        engine, accept_assessment(engine, beat, assessed("C", verdict="correct")),
        "TONE: warm\n[[t-selectk]] C. Another, or on?",
    )
    beat = engine.on_learner("yes, I want to practise this more")
    assert beat.kind == "task_choice"
    turn = speak(engine, beat, "INTENT: quiz\nTONE: warm\nSure.")
    assert turn.next_beat.kind == "task_present" and engine.task.id == "t-select"
    assert "fresh preparation and response window" in turn.next_beat.card
    assert "another attempt at the SAME approved material" in turn.next_beat.card
    assert "stimulus and questions are unchanged" in turn.next_beat.card
    assert "Only the attempt window is fresh" in turn.next_beat.card
    assert "do not claim a fresh passage" in turn.next_beat.card


@pytest.mark.parametrize("intent,expected", [("quiz", "t-select"), ("next", "t-essay")])
def test_more_of_the_same_keeps_the_skill_and_explicit_next_can_change_it(intent, expected):
    engine = LessonEngine(plan([select(), essay()]))
    beat = attempt(engine, "C")
    finish_turn(
        engine, accept_assessment(engine, beat, assessed("C", verdict="correct")),
        "TONE: warm\n[[t-selectk]] C. Another, or on?",
    )
    beat = engine.on_learner(
        "more of this please" if intent == "quiz"
        else "I would prefer to continue to whatever comes after this one"
    )
    turn = speak(engine, beat, f"INTENT: {intent}\nTONE: warm\nOf course.")
    assert turn.next_beat.kind == "task_present" and engine.task.id == expected
    if intent == "quiz":
        assert engine.learning_evidence.questions["s2:task:t-select"].assisted


@pytest.mark.parametrize("different", ["responseMode", "stimulus"])
def test_another_task_must_keep_the_response_mode_and_stimulus_kind(different):
    another = {**select(), "id": "different"}
    another[different] = "typed_text" if different == "responseMode" else {"kind": "passage"}
    engine = LessonEngine(plan([select(), another]))
    beat = attempt(engine, "C")
    finish_turn(
        engine, accept_assessment(engine, beat, assessed("C", verdict="correct")),
        "TONE: warm\n[[t-selectk]] C. Another, or on?",
    )
    beat = engine.on_learner("more practice like this")
    turn = speak(engine, beat, "INTENT: quiz\nTONE: warm\nOf course.")
    assert turn.next_beat.task.id == "t-select"
