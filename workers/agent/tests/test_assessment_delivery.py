"""Accepted decisions and delivered teaching are separate recoverable transactions: a
decision is frozen before speech, and its go counts once its feedback has been heard."""

from __future__ import annotations

import json

import pytest

from support import assessed, judgment, select, start
from support import attempt as task_attempt
from support import past_tense_plan as plan
from support import taught_task_plan as task_plan
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turns import finish_turn


@pytest.mark.parametrize("stage", ["chunk", "mastery"])
def test_an_interrupted_correction_spends_the_current_checks_attempt_once(stage):
    # A chunk's check written live, or the document's own question at mastery.
    engine = LessonEngine(plan(steps=stage == "chunk"))
    start(engine)
    beat = engine.on_learner("The future")
    first = accept_assessment(engine, beat, judgment(engine, beat))
    assert first.decision.action == "correct"
    question_id = first.question_id
    assert question_id == ("past-guided" if stage == "chunk" else "past-check")
    # The decision is frozen before speech; the go counts once its feedback has been heard.
    assert engine.answer_open and question_id not in engine.learning_evidence.questions
    # Re-entering acceptance for the same submission is idempotent.
    again = accept_assessment(engine, beat, judgment(engine, beat))
    assert again.decision == first.decision and engine.answer_open
    finish_turn(engine, first, "", interrupted=True)
    # A correction nobody heard is not assistance, and the check's state has not moved.
    assert question_id not in engine.learning_evidence.questions
    record = engine.states["past"].check(question_id)
    assert record.attempts == 0 and record.help == ()
    second = engine.on_learner("Still the future")
    assert engine.pending_answer == "The future Still the future"
    retry = accept_assessment(engine, second, judgment(engine, second))
    assert retry.decision.action == "correct"
    finish_turn(engine, retry, "It happened yesterday, so it is went. [[answered]]")
    assert engine.learning_evidence.questions[question_id].attempts == 1
    assert engine.learning_evidence.has_assistance(question_id)
    assert engine.states["past"].check(question_id).attempts == 1
    assert engine.states["past"].check(question_id).help == ("correct",)


def test_an_interrupted_task_correction_is_recorded_once_heard_after_recovery():
    engine = LessonEngine(task_plan([select()]))
    beat = task_attempt(engine, "A")
    first = accept_assessment(engine, beat, assessed("A", verdict="incorrect"))
    assert first.decision.action == "correct"  # a task miss is met once, never re-asked
    finish_turn(engine, first, "", interrupted=True)
    saved = json.loads(json.dumps(engine.snapshot()))
    restored = LessonEngine(engine.blueprint)
    restored.restore(saved)
    resumed = restored.resume_beat()
    assert resumed.decision.action == "correct" and resumed.attempt_recorded
    assert assessment_request(restored, resumed) is None
    assert first.question_id not in restored.learning_evidence.questions
    finish_turn(restored, resumed, "Not this time: the key is C. [[answered]]")
    record = restored.learning_evidence.questions[first.question_id]
    assert record.attempts == 1 and record.result == "shown"


@pytest.mark.parametrize("task", [False, True])
def test_unheard_correction_is_unresolved_and_recovery_keeps_its_owed_action(task):
    engine = LessonEngine(task_plan([select()]) if task else plan())
    if task:
        first_beat = task_attempt(engine, "A")
        raw = assessed("A", verdict="incorrect")
    else:
        start(engine)
        first_beat = engine.on_learner("He go yesterday")
        raw = judgment(engine, first_beat)
    correction = accept_assessment(engine, first_beat, raw)
    question_id = correction.question_id
    assert correction.decision.action == "correct"
    # The go counts once the answer is heard: nothing is recorded yet.
    assert question_id not in engine.learning_evidence.questions
    finish_turn(engine, correction, "", interrupted=True)
    assert question_id not in engine.learning_evidence.questions
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    resumed = restored.resume_question()
    assert resumed.decision.action == "correct"
    assert assessment_request(restored, resumed) is None
    assert question_id not in restored.learning_evidence.questions
    finish_turn(restored, resumed, "The document's answer is now explained. [[answered]]")
    delivered = restored.learning_evidence.questions[question_id]
    assert delivered.result == "shown" and delivered.assisted and delivered.attempts == 1
    assert restored.snapshot()["acceptedResponse"] is None


def test_delivery_receipts_survive_interruption_without_spending_another_attempt():
    engine = LessonEngine(plan())
    start(engine)
    first_beat = engine.on_learner("He go yesterday")
    final = accept_assessment(engine, first_beat, judgment(engine, first_beat))
    assert final.decision.action == "correct"
    engine.feedback_delivered(final, assistance=True)
    engine.feedback_delivered(final, answer=True)
    engine.feedback_delivered(final, answer=True)
    finish_turn(engine, final, "It is went.", interrupted=True)
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    record = restored.learning_evidence.questions[final.question_id]
    assert record.result == "shown" and record.assisted and record.attempts == 1


def test_a_retry_without_delivered_help_does_not_become_assisted_after_recovery():
    engine = LessonEngine(plan())
    start(engine)
    beat = engine.on_learner("He go yesterday")
    first = accept_assessment(engine, beat, judgment(engine, beat))
    finish_turn(engine, first, "", interrupted=True)
    beat = engine.on_learner("He went yesterday")
    assert engine.pending_answer == "He go yesterday He went yesterday"
    correct = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    assert correct.decision.result == "independent"
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    assert first.question_id not in restored.learning_evidence.questions
    resumed = restored.resume_beat()
    finish_turn(restored, resumed, "That is the past form.")
    record = restored.learning_evidence.questions[first.question_id]
    assert record.result == "independent" and record.attempts == 1 and not record.assisted


@pytest.mark.parametrize("task", [False, True])
def test_words_over_feedback_nobody_heard_join_the_answer_and_are_assessed_whole(task):
    engine = LessonEngine(task_plan([select()]) if task else plan())
    old, new = ("A", "C") if task else ("He go yesterday.", "He went yesterday.")
    if task:
        beat = task_attempt(engine, old)
        raw = assessed(old, verdict="incorrect")
    else:
        start(engine)
        beat = engine.on_learner(old)
        raw = judgment(engine, beat)
    selected = accept_assessment(engine, beat, raw)
    question_id = selected.question_id
    finish_turn(engine, selected, "Almost.", interrupted=True)
    retry = engine.on_learner(new)
    whole = f"{old} {new}"
    assert engine.pending_answer == whole
    raw = assessed(whole, verdict="correct") if task else judgment(engine, retry, "correct")
    accepted = accept_assessment(engine, retry, raw)
    assert accepted.assessment.evidence == whole
    finish_turn(engine, accepted, "Yes, that is it.")
    record = engine.learning_evidence.questions[question_id]
    assert record.attempts == 1 and record.verdicts == ("correct",)


@pytest.mark.parametrize("task", [False, True])
def test_words_after_feedback_was_heard_are_a_new_answer(task):
    engine = LessonEngine(task_plan([select()]) if task else plan())
    old, new = ("A", "C") if task else ("I like pizza.", "He went yesterday.")
    if task:
        beat = task_attempt(engine, old)
        raw = assessed(old, verdict="incorrect")
    else:
        start(engine)
        beat = engine.on_learner(old)
        # Off the point: the one response that keeps the check open, put in fresh words.
        raw = judgment(engine, beat, reason="off_topic")
    selected = accept_assessment(engine, beat, raw)
    question_id = selected.question_id
    finish_turn(engine, selected, "Let me put it another way. Which verb is past?")
    retry = engine.on_learner(new)
    assert engine.pending_answer == new
    assert engine.learning_evidence.questions[question_id].evidence == old
    if task:
        # The task's attempt closed with its answer: their words now answer the choice of
        # another go, never the attempt again.
        assert retry.kind == "task_choice"
        assert engine.learning_evidence.questions[question_id].attempts == 1
        return
    raw = judgment(engine, retry, "correct")
    accepted = accept_assessment(engine, retry, raw)
    assert accepted.assessment.evidence == new
    finish_turn(engine, accepted, "Yes, that is it.")
    record = engine.learning_evidence.questions[question_id]
    assert record.attempts == 2 and record.verdicts == ("incorrect", "correct")


def test_an_explicit_model_more_fragment_still_joins_the_next_transcript():
    engine = LessonEngine(plan())
    start(engine)
    beat = engine.on_learner("He")
    waited = accept_assessment(engine, beat, json.dumps({
        "verdict": "uncertain", "reason": "non_answer", "intent": "more", "evidence": "",
        "metCriteria": [], "missingCriteria": [], "misconception": "",
    }))
    assert not waited.attempt_recorded
    engine.on_learner("went yesterday.")
    assert engine.pending_answer == "He went yesterday."
    assert not engine.learning_evidence.questions


def test_repeated_late_support_receipts_update_only_assistance_and_never_attempts():
    engine = LessonEngine(plan())
    start(engine)
    beat = engine.on_learner("He go yesterday.")
    first = accept_assessment(engine, beat, judgment(engine, beat))
    finish_turn(engine, first, "", interrupted=True)
    beat = engine.on_learner("He went yesterday.")
    second = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    # A caption receipt queued for the earlier hint can finish after the new assessment:
    # the help reached them, and the decision it belonged to was set aside uncounted.
    engine.feedback_delivered(first, assistance=True)
    engine.feedback_delivered(first, assistance=True)
    assert first.question_id not in engine.learning_evidence.questions
    finish_turn(engine, second, "That is the past form.")
    record = engine.learning_evidence.questions[first.question_id]
    assert record.result == "assisted" and record.assisted
    assert record.attempts == 1 and record.verdicts == ("correct",)
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    assert restored.learning_evidence.questions[first.question_id] == record


def test_criteria_met_across_attempts_at_one_question_accumulate():
    from tutor_agent.lesson.pedagogy import Assessment, LearningEvidence, TeachingDecision

    evidence = LearningEvidence()
    miss = TeachingDecision("rephrase", "partial", False, True, "unassessed")
    evidence.record("q", "s1", "Why?", Assessment(
        "partial", "missing", met_criteria=("names the reader",),
        missing_criteria=("names the pace",),
    ), miss)
    record = evidence.record("q", "s1", "Why?", Assessment(
        "partial", "missing", met_criteria=("names the pace",),
        missing_criteria=("names the reader",),
    ), miss)
    # What they showed in either go stays shown; nothing they showed is missing.
    assert record.met_criteria == ("names the reader", "names the pace")
    assert record.missing_criteria == () and record.attempts == 2
