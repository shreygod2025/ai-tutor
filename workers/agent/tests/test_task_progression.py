"""Task controls, evidence and reveal follow the submitted work, item by item. A request
inside a task is the private assessor's reading of the learner's words, never code's."""

from __future__ import annotations

import json

import pytest

import support
from support import (
    assessed,
    describe,
    feedback,
    fill_blanks,
    present_speech,
    repeat,
    select,
    speak,
    to_tasks,
)
from support import taught_task_plan as plan
from tutor_agent.lesson.blueprint import Task
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import accept_assessment, assessment_request, task_hidden_secrets
from tutor_agent.lesson.turns import finish_turn


def ready(tasks):
    """The first task put and its instruction heard, over ``plan``."""
    engine = LessonEngine(plan(tasks))
    present = to_tasks(engine)
    return engine, speak(engine, present, present_speech(present))


def task_records(engine) -> list[str]:
    return [q for q in engine.learning_evidence.questions if ":task:" in q]


def read_as(engine, beat, said, intent):
    """The assessor reads ``said`` as ``intent``: a request, not an attempt."""
    assert beat.kind == "task_grade"
    verdict = "question" if intent == "question" else "uncertain"
    selected = accept_assessment(engine, beat, assessed(said, intent=intent, verdict=verdict))
    return selected, finish_turn(engine, selected, "TONE: warm\nSure.")


@pytest.mark.parametrize("said", ["help", "can you help me?", "give me a hint"])
def test_a_help_request_from_the_performance_listener_is_not_a_failed_attempt(said):
    engine, _turn = ready([describe()])
    engine.prepare_window_ended(reason="speech")
    beat = engine.on_performance(said)
    selected, turn = read_as(engine, beat, said, "question")
    assert selected.decision.action == "clarify" and "six stages" not in selected.card
    assert not task_records(engine) and not engine._task_attempted
    assert turn.next_beat is None and engine.task_phase == "perform" and engine.floor_open


def test_a_performance_listener_honours_skip_and_an_item_listener_honours_next():
    engine, _turn = ready([describe(), select()])
    _selected, turn = read_as(engine, engine.on_performance("skip this one"), "skip", "next")
    # A task left with no attempt is skipped, never asked again, and the next task is put.
    moved = turn.next_beat
    assert moved.kind == "task_present" and moved.task.id == "t-select"
    assert engine.states["s2"].check("t-describe").result == "skipped"
    assert not task_records(engine)
    engine, turn = ready([repeat()])
    speak(engine, turn.next_beat, "Press play and repeat the sentence.")
    beat = engine.on_item_answer("next question", item=0)
    _selected, turn = read_as(engine, beat, "next question", "next")
    moved = turn.next_beat
    assert moved.kind == "task_perform" and moved.task_item == 1
    stale = engine.on_item_answer("the library will be closed", item=0)
    assert stale is None and engine.task_item == 1 and not task_records(engine)


def test_help_words_inside_a_real_performance_are_still_the_attempt():
    engine, _turn = ready([describe()])
    beat = engine.on_performance("The raw materials help make the final product.")
    assert beat.kind == "task_grade"
    assert engine.pending_answer == "The raw materials help make the final product."


def test_a_sentence_to_repeat_can_itself_be_a_help_request():
    chosen = repeat()
    chosen["items"] = [{"id": "help", "key": "Please help me."}]
    engine, turn = ready([chosen])
    speak(engine, turn.next_beat, "Repeat the sentence.")
    beat = engine.on_item_answer("Please help me.", item=0)
    assert beat.kind == "task_grade" and engine.pending_answer == "Please help me."


def test_a_question_is_not_a_try_and_does_not_unlock_a_key():
    engine, _turn = ready([select()])
    said = "do I say the letter or words?"
    beat = engine.on_performance(said)
    selected = accept_assessment(engine, beat, assessed(said, intent="question"))
    finish_turn(engine, selected, "TONE: warm\nSay the option's words, please.")
    assert not engine._task_attempted and not task_records(engine)
    beat = engine.on_performance("show me the answer")
    refused, _turn = read_as(engine, beat, "show me the answer", "question")
    assert refused.decision.action == "clarify" and not refused.board
    assert "Handwriting your notes" not in refused.card and not task_records(engine)


def test_an_earlier_items_try_does_not_unlock_the_next_items_key():
    engine, turn = ready([repeat()])
    speak(engine, turn.next_beat, "Press play and repeat.")
    _selected, turn = feedback(engine, "the library will be closed for repairs")
    assert turn.next_beat.task_item == 1
    speak(engine, turn.next_beat, "Now the second recording.")
    beat = engine.on_item_answer("show me the answer", item=1)
    refused, _turn = read_as(engine, beat, "show me the answer", "question")
    assert refused.decision.action == "clarify" and not refused.board
    assert "Please submit your essay" not in refused.card


def test_the_last_items_feedback_never_reveals_a_skipped_items_key():
    engine, turn = ready([repeat()])
    speak(engine, turn.next_beat, "Press play and repeat.")
    _selected, turn = read_as(engine, engine.on_item_answer("skip", item=0), "skip", "next")
    skipped = turn.next_beat
    assert skipped.task_item == 1
    speak(engine, skipped, "Now the second recording.")
    _selected, turn = feedback(engine, "please submit your essay by friday")
    speak(engine, turn.next_beat, "Now the final recording.")
    selected, turn = feedback(engine, "the lecture has moved")
    shown = [" ".join(note.texts()).casefold() for note in (*selected.board, *turn.reveals)]
    assert not any("library" in text for text in shown)


def test_a_shared_transcript_waits_for_every_item_to_be_attempted():
    chosen = repeat()
    chosen["stimulus"] = {
        "hiddenText": "The library is closed. Submit the essay. The lecture moved.",
    }
    engine, turn = ready([chosen])
    speak(engine, turn.next_beat, "Press play and repeat.")
    selected, turn = feedback(engine, "the library will be closed for repairs")
    assert not any(note.id == "t-repeath" for note in (*selected.board, *turn.reveals))
    assert chosen["stimulus"]["hiddenText"] not in selected.card


def test_shared_key_and_model_are_not_a_shortcut_to_future_item_answers():
    """The private assessment card may see the document's key and model (it is never
    spoken); the feedback card, which is, carries neither until every item is in."""
    chosen = repeat()
    chosen.update({
        "key": "The next sentence is Submit the essay by Friday.",
        "modelResponse": "Repeat the library sentence, then Submit the essay by Friday.",
        "feedbackHint": "The next sentence starts Submit the essay.",
    })
    engine, turn = ready([chosen])
    speak(engine, turn.next_beat, "Press play and repeat.")
    beat = engine.on_item_answer("the library will be closed for repairs", item=0)
    selected = accept_assessment(engine, beat, assessed("the library will be closed for repairs"))
    assert "Submit the essay" not in selected.card
    # After each item its own key may go up; the shared key and model wait for the last.
    assert [note.id for note in selected.board] == ["t-repeatk0"]
    assert "Submit the essay" not in " ".join(selected.board[0].texts())


def test_a_learner_led_retry_keeps_the_task_and_records_assisted_success_after_reconnect():
    engine, _turn = ready([describe()])
    _selected, turn = feedback(engine, "raw materials")
    speak(engine, turn.next_beat, "Which stage was hardest to name?")
    answered = engine.on_learner("let me try again")
    assert answered.kind == "task_ack"  # the model reads it: another go is INTENT quiz
    retry = speak(engine, answered, "INTENT: quiz\nTONE: warm\nSure, once more.").next_beat
    assert retry.kind == "task_present" and retry.task.id == "t-describe"
    assert retry.task_item == 0 and not retry.heading
    assert not retry.auto_reveal
    assert engine.learning_evidence.has_assistance("s2:task:t-describe")
    restored = LessonEngine(plan([describe()]))
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    speak(restored, restored.resume_beat(), present_speech(retry))
    selected, _turn = feedback(restored, (
        "The raw materials are sand and the final product is a bottle. "
        "The middle stages are melting and moulding in two steps."
    ))
    assert selected.assisted and selected.decision.result == "assisted"
    record = restored.learning_evidence.questions["s2:task:t-describe"]
    assert record.attempts == 2 and record.assisted and record.result == "assisted"


def test_gaps_are_answered_one_at_a_time_and_the_keys_wait_for_the_last():
    gaps = fill_blanks()
    engine, _turn = ready([gaps])
    selected, turn = feedback(engine, "conscious")
    assert "NOT revealed" not in selected.card and not selected.board  # after_answers
    assert "strengthen" not in selected.card and turn.next_beat.task_item == 1
    speak(engine, turn.next_beat, "Give the word for gap two.")
    _selected, turn = feedback(engine, "strengthen")
    speak(engine, turn.next_beat, "And gap three.")
    selected, turn = feedback(engine, "mixed")
    assert [note.id for note in selected.board] == ["t1k"]
    assert selected.board[0].text == "Key: 1. conscious | 2. strengthen | 3. mixed"
    for item in range(len(gaps["items"])):
        record = engine.learning_evidence.questions[f"s2:task:t1:item:{item}"]
        assert record.attempts == 1 and record.verdicts == ("correct",)
    # The last gap's feedback ends on the choice (another go or on), read by the model;
    # what "on" leads to after the last task is test_task_beats.py's.
    assert turn.next_beat is None and engine.task_phase == "choice"
    beat = engine.on_learner("no, let's carry on with the lesson")
    assert beat.kind == "task_choice"


def test_skipping_a_gap_does_not_unlock_all_answers_at_the_last_gap():
    gaps = fill_blanks()
    gaps["feedbackHint"] = "The first answer is conscious."
    engine, _turn = ready([gaps])
    _selected, turn = read_as(engine, engine.on_performance("skip this one"), "skip", "next")
    skipped = turn.next_beat
    assert skipped.task_item == 1
    speak(engine, skipped, "Now gap two.")
    _selected, turn = feedback(engine, "strengthen")
    speak(engine, turn.next_beat, "Now gap three.")
    selected = engine.on_performance("weaken")
    private = assessment_request(engine, selected)
    selected = accept_assessment(engine, selected, assessed("weaken", verdict="incorrect"))
    # The miss is met once: this gap's answer only, never the skipped gap's (an
    # after-answers reveal waits for every gap's answer, and gap one has none).
    assert selected.decision.action == "correct"
    assert "conscious" not in selected.card and not selected.board
    # The private card holds this gap's key and the public word box, never the hint
    # that gives a skipped gap away.
    assert '"key": "mixed"' in private and "The first answer is conscious" not in private
    turn = finish_turn(engine, selected, "TONE: warm\nGap three needs another word.")
    assert not turn.reveals and "t1k" not in engine.revealed


def test_a_task_whose_answer_is_never_shown_keeps_it_off_the_feedback_card():
    chosen = select()
    chosen["reveal"] = "never"
    engine, _turn = ready([chosen])
    beat = engine.on_performance("A")
    private = assessment_request(engine, beat)
    assert '"key": "C"' in private  # the private assessor judges against it
    selected = accept_assessment(engine, beat, assessed("A", verdict="incorrect"))
    assert selected.decision.action == "correct" and not selected.board
    assert "answer is not shown" in selected.card and "C." not in selected.card


def test_a_checkpoint_retains_the_attempt_and_its_shown_answer():
    engine, _turn = ready([select()])
    beat = engine.on_performance("A")
    finish_turn(engine, accept_assessment(engine, beat, assessed("A", verdict="incorrect")),
                "TONE: warm\nNot this time: it is C. [[answered]]")
    saved = engine.snapshot()
    resumed = LessonEngine(plan([select()]))
    resumed.restore(json.loads(json.dumps(saved)))
    record = resumed.learning_evidence.questions["s2:task:t-select"]
    assert record.attempts == 1 and record.result == "shown"


@pytest.mark.parametrize("phase", ["present", "prepare", "perform"])
def test_the_live_secret_policy_hides_answers_throughout_the_attempt(phase):
    task = Task.model_validate(fill_blanks())
    task = task.model_copy(update={"stimulus": task.stimulus.model_copy(update={"word_box": []})})
    secrets = task_hidden_secrets(task, phase=phase)
    assert set(entry.key for entry in task.items) <= set(secrets)
    assert task.instruction not in secrets and task.stimulus.text not in secrets


def test_the_live_secret_policy_distinguishes_item_feedback_future_keys_and_shared_material():
    from tutor_agent.lesson.blueprint import Task

    fields = repeat()
    fields["stimulus"] = {"hiddenText": "A shared transcript that covers every recording."}
    task = Task.model_validate(fields)
    secrets = task_hidden_secrets(task, phase="grade", answered_items={0})
    assert task.items[0].key not in secrets
    assert task.items[1].key in secrets and task.stimulus.hidden_text in secrets
    secrets = task_hidden_secrets(task, phase="grade", answered_items={0}, clarifying=True)
    assert task.items[0].key in secrets
    secrets = task_hidden_secrets(task, phase="review", answered_items={0, 2})
    assert task.items[1].key in secrets and task.stimulus.hidden_text in secrets
    assert not task_hidden_secrets(task, phase="grade", answered_items={0, 1, 2})


def test_the_live_secret_policy_obeys_after_answers_and_never():
    task = Task.model_validate(fill_blanks())
    task = task.model_copy(update={"stimulus": task.stimulus.model_copy(update={"word_box": []})})
    assert task.items[0].key in task_hidden_secrets(task, phase="grade", answered_items={0, 2})
    assert not task_hidden_secrets(task, phase="grade", answered_items={0, 1, 2})
    task = task.model_copy(update={"reveal": "never"})
    assert task.items[0].key in task_hidden_secrets(task, phase="grade", answered_items={0, 1, 2})


@pytest.mark.parametrize("public_field", ["text", "options", "wordBox"])
def test_exact_public_stimulus_content_is_never_a_secret(public_field):
    from tutor_agent.lesson.blueprint import Task

    public = "The library will close for repairs tomorrow."
    private = public + " The next sentence stays hidden."
    stimulus = {public_field: public if public_field == "text" else [public]}
    task = Task.model_validate({
        "id": "public-key", "kind": "reproduce", "instruction": "Repeat the sentence.",
        "responseMode": "spoken_items", "stimulus": stimulus,
        "items": [{"id": "shown", "key": public}, {"id": "private", "key": private}],
    })
    secrets = task_hidden_secrets(task, phase="present")
    assert public not in secrets and private in secrets


def test_an_exact_public_instruction_is_never_a_secret():
    from tutor_agent.lesson.blueprint import Task

    instruction = "Repeat this sentence exactly as you hear it."
    task = Task.model_validate({
        "id": "instruction", "kind": "reproduce", "instruction": instruction,
        "responseMode": "spoken_items", "items": [{"id": "shown", "key": instruction}],
    })
    assert instruction not in task_hidden_secrets(task, phase="present")


def test_a_tasks_outcome_is_its_targets_evidence_after_an_earlier_target_was_mastered():
    engine, _turn = support.ready([describe()])
    assert engine.states["s1"].status == "mastered"
    # The task is the check the policy asked at the practice target's practice.
    assert engine.states["s2"].status == "in_progress"
    assert engine.states["s2"].check_id == "t-describe"
    selected, turn = feedback(engine, "raw materials", verdict="incorrect")
    assert selected.decision.action == "correct"  # met once, its answer shown
    task = engine.learning_evidence.questions["s2:task:t-describe"]
    assert task.result == "shown" and task.assisted  # its shown answer
    assert engine.learning_evidence.target_result("s2") == "shown"
    # Once the task is over its outcome is its check's (``Evidence.task``): the task's hint
    # and its shown answer were its help, so nothing is remediated again.
    speak(engine, turn.next_beat, "[[ask]] Which stage was hardest to name?")
    done = speak(engine, engine.on_learner("the furnace"), "INTENT: answer\nFair enough.")
    record = engine.states["s2"].check("t-describe")
    assert record is not None and record.attempts == 1
    assert record.result == "shown" and not record.help and not record.misses
    assert engine.states["s2"].status == "shown" and engine.states["s2"].decided_by == "t-describe"
    assert done.next_beat is not None and done.next_beat.kind == "recap"
