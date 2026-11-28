"""A request to go on, or to see an example, never ends the lesson (TCY, 23 Oct 2026, C10:
"When I asked for an example, the lesson was suddenly marked completed without completing
the lesson").

A move the LEARNER asked for that would reach the recap (on past the last target, a task
skipped or passed at the end) is the end offer: wrap up now, or another go at the task they
did, or the targets they went past. There a stop, or on again, wraps up; another go (quiz,
or an example to try) puts the task again or the target's own question; a goto goes there.
The plan's own end and a stop stay one step. The recap keeps where the lesson stood: a
request to go somewhere during it moves from there, and anything else is answered and,
after the lesson's own end, ends on the end offer. An example is always given in the turn."""

from __future__ import annotations

import json
import logging
from typing import Any

from support import (
    CHECK,
    HANDS_OVER,
    answer,
    assessed,
    blueprint,
    judgment,
    present_speech,
    select,
    speak,
    teach_through,
    to_check,
    to_tasks,
)
from support import task_plan as plan
from tutor_agent.lesson.engine import END_OFFER, GOODBYE, OFFER_REPLY, LessonEngine
from tutor_agent.lesson.prompts import (
    ON_AT_THE_END_PREFACE,
    STOP_PREFACE,
    agreed_line,
    example_line,
    intent_definitions,
    recap_resume_line,
)
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import agent_instructions, finish_turn, opener_line


def _on_the_last_part(engine: LessonEngine) -> None:
    """Teach the first target through its checks, then the last target's: the lesson is on
    the last target, its last question on the floor (moving on from it leaves the part;
    moving on from an earlier one skips only that question)."""
    to_check(engine)
    turn = None
    for _ in range(10):  # its checks, each answered right
        if engine.index != 0:
            break
        _beat, turn = answer(engine, "correct")
    if not engine.floor_open:
        to_check(engine, turn.next_beat)
    assert engine.target.id == "s2" and engine.floor_open and engine.stage == "ask"
    for _ in range(10):  # the last target's checks before its last question
        if engine.pending_check == "s2q1":
            break
        _beat, turn = answer(engine, "correct")
        if not engine.floor_open:
            to_check(engine, turn.next_beat)
    assert engine.pending_check == "s2q1" and engine.floor_open and engine.stage == "ask"


def _say(engine: LessonEngine, said: str, intent: str, target: str = "",
         speech: str = "Sure.") -> Any:
    """The learner says ``said``; the model reads ``intent`` (privately when a check is
    open, else on the turn's INTENT line) and the tutor says ``speech``."""
    beat = engine.on_learner(said)
    if beat.grades:
        selected = accept_assessment(engine, beat, judgment(
            engine, beat, "uncertain", intent=intent, target=target,
        ))
        return speak(engine, selected, speech)
    header = f"INTENT: {intent}" + (f" {target}" if target else "")
    return speak(engine, beat, f"{header}\nTONE: warm\n{speech}")


def _next(engine: LessonEngine, said: str = "can we move on?") -> Any:
    return _say(engine, said, "next")


def _offer_put(engine: LessonEngine, offer: Any) -> None:
    assert offer is not None and offer.kind == END_OFFER and offer.waits
    turn = speak(engine, offer, "That was the last part of today. Wrap up now, or more?")
    assert turn.next_beat is None and engine.floor_open and engine.stage == "offer"


def _at_the_offer() -> LessonEngine:
    engine = LessonEngine(blueprint())
    _on_the_last_part(engine)
    _offer_put(engine, _next(engine).next_beat)
    return engine


def _at_the_task_choice(reflection: str = "") -> LessonEngine:
    """The practice target's one task, answered right: its feedback ended on the choice
    (another go, or on). With ``reflection`` the task ends on its review question instead."""
    task = {**select(), "reflection": reflection} if reflection else select()
    engine = LessonEngine(plan([task]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    beat = engine.on_learner("C")
    selected = accept_assessment(engine, beat, assessed("C"))
    turn = finish_turn(engine, selected, "TONE: warm\nRight, C. Another one like this, or on?")
    if turn.next_beat is not None:  # the review question, asked as written
        speak(engine, turn.next_beat, f"[[ask]] {reflection}")
    return engine


def test_on_from_the_last_part_is_the_end_offer_and_a_stop_then_wraps_up(caplog):
    engine = LessonEngine(blueprint())
    _on_the_last_part(engine)
    with caplog.at_level(logging.INFO, logger="tutor-agent.brain"):
        offer = _next(engine).next_beat
    assert offer.kind == END_OFFER and "That was the last part" in offer.card
    assert not engine.finished and engine.stage == "offer"
    # They went past the last target's check: the offer names it to go back to.
    assert "go back to: Thought groups" in offer.card
    assert "event=end_offer" in caplog.text and "left=s2" in caplog.text
    assert "skipped=s2" in caplog.text and "via=next" in caplog.text
    _offer_put(engine, offer)
    reply = engine.on_learner("yes, let's wrap up")
    assert reply.kind == OFFER_REPLY and reply.listens and "INTENT stop" in reply.card
    with caplog.at_level(logging.INFO, logger="tutor-agent.brain"):
        turn = speak(engine, reply, "INTENT: stop\nTONE: warm\nSure, let's wrap up.")
    assert turn.next_beat.kind == "recap" and STOP_PREFACE in turn.next_beat.card
    assert "event=recap_reason" in caplog.text and "via=offer" in caplog.text
    speak(engine, turn.next_beat, "Today you learned to keep a steady pace.")
    assert engine.finished


def test_moving_on_from_the_last_target_is_the_end_offer_too():
    engine = LessonEngine(blueprint())
    _on_the_last_part(engine)
    offer = _say(engine, "let's leave this one for now", "move_on").next_beat
    assert offer is not None and offer.kind == END_OFFER and engine.stage == "offer"
    assert engine.states["s2"].flagged("moved_on") and not engine.finished


def test_a_second_on_at_the_end_offer_wraps_up():
    engine = _at_the_offer()
    recap = _next(engine, "next").next_beat
    assert recap is not None and recap.kind == "recap"
    assert ON_AT_THE_END_PREFACE in recap.card


def test_okay_another_one_read_as_on_at_the_last_tasks_choice_is_offered_another_go():
    """TCY's own words: "Okay. another one." at the end of the practice. Read as on, it
    reaches the end offer, not the recap; yes to another go (quiz, or an example) puts the
    same task again, its retry marked assisted."""
    for intent in ("quiz", "example"):
        engine = _at_the_task_choice()
        assert engine.task_phase == "choice" and engine.floor_open
        beat = engine.on_learner("Okay. another one.")
        assert beat.kind == "task_choice"
        offer = speak(engine, beat, "INTENT: next\nTONE: warm\nSure.").next_beat
        assert offer.kind == END_OFFER and "have another go at this task" in offer.card
        assert engine.task is None and not engine.finished
        saved = engine.snapshot()
        assert saved["stage"] == "offer" and saved["offerTask"] == [1, 0, 0]
        _offer_put(engine, offer)
        reply = engine.on_learner("another one please")
        assert engine.steers(intent)
        again = speak(engine, reply, f"INTENT: {intent}\nTONE: warm\nSure.").next_beat
        assert again is not None and again.kind == "task_present"
        assert again.task.id == "t-select" and engine.stage == "task"
        assert "another go" in again.card
        assert engine.learning_evidence.has_assistance("s2:task:t-select")


def test_another_go_at_the_end_offer_with_no_task_is_the_targets_own_question():
    # The last part put aside while it was being taught, nothing of it asked: its own
    # question is what another go puts. A question they skipped never comes back.
    engine = LessonEngine(blueprint())
    to_check(engine)
    turn = None
    for _ in range(10):
        if engine.index != 0:
            break
        _beat, turn = answer(engine, "correct")
    assert engine.index == 1 and engine.stage == "teach" and not engine.floor_open
    _offer_put(engine, _next(engine, "let's skip this part").next_beat)
    reply = engine.on_learner("can I try one more question?")
    quiz = speak(engine, reply, "INTENT: quiz\nTONE: warm\nSure.").next_beat
    assert quiz is not None and quiz.kind == "quiz" and quiz.target_id == "s2"
    # Nothing of the part was asked: the document's own question is next.
    assert quiz.then.check_id == "s2q1" and quiz.then.question == CHECK and CHECK in quiz.card
    assert not engine.finished
    # Moved on from that last question, there is nothing more of the part to ask.
    skipped = _at_the_offer()
    assert skipped.states["s2"].check("s2q1").result == "skipped"
    assert skipped._asking_on_request(1) is None


def test_a_goto_at_the_end_offer_goes_back_to_the_target_named():
    engine = _at_the_offer()
    reply = engine.on_learner("take me back to the part I skipped")
    moved = speak(engine, reply, "INTENT: goto s2\nTONE: warm\nSure.").next_beat
    assert moved is not None and moved.target_id == "s2"
    assert agreed_line() in moved.card and engine.stage != "recap" and engine.index == 1


def test_say_that_again_at_the_end_offer_is_the_offer_once_more_by_code():
    engine = _at_the_offer()
    reply = engine.on_learner("sorry, what?")
    replay = speak(engine, reply, "INTENT: again\nTONE: warm\n").next_beat
    assert replay is not None and replay.kind == "replay"
    assert replay.script == "That was the last part of today. Wrap up now, or more?"
    assert engine.stage == "offer" and engine.floor_open and not engine.finished


def test_a_question_at_the_end_offer_is_answered_and_the_offer_stands():
    engine = _at_the_offer()
    reply = engine.on_learner("what is a thought group again?")
    turn = speak(
        engine, reply,
        "INTENT: question\nTONE: warm\nA group of words said in one breath. Wrap up, or more?",
    )
    assert turn.next_beat is None and engine.stage == "offer" and engine.floor_open
    assert engine.pending_question.startswith("whether they want to wrap up now")


def test_an_example_never_ends_the_lesson_at_the_opening_the_last_part_or_the_choice():
    # At the opening: TCY's own first words, then a request to explain the example.
    engine = LessonEngine(blueprint())
    engine.open_with(opener_line(engine.blueprint))
    place = engine.on_learner("Uh, yes, I have some question regarding the what is chunking?")
    assert place.kind == "place" and place.grades  # their answer is read privately first
    place = accept_assessment(engine, place, json.dumps({"claims": [], "credits": []}))
    turn = finish_turn(
        engine, place,
        "INTENT: question\nTONE: warm\nChunking is grouping words. Reading aloud is not a race.",
    )
    # The place turn taught s1 and handed its check over.
    assert turn.next_beat is None and engine.floor_open and engine.pending_check == "s1c2k"
    assert engine.index == 0 and not engine.finished
    first = engine.pending_question
    for said in (
        "Could you please explain the example of the repeat sentence on the whiteboard?",
        "Okay. another one.",
    ):
        beat = engine.on_learner(said)
        assert not engine.steers("example")
        selected = accept_assessment(engine, beat, judgment(engine, beat, intent="example"))
        turn = speak(engine, selected, f"Here is one. {first}")
        assert turn.next_beat is None and engine.index == 0 and not engine.finished
        assert engine.stage == "ask" and engine.floor_open and engine.pending_check == "s1c2k"
    # On the last target.
    engine = LessonEngine(blueprint())
    _on_the_last_part(engine)
    where = (engine.index, engine.pending_check, engine.stage)
    turn = _say(engine, "can you show me an example?", "example", speech=f"Like this. {HANDS_OVER}")
    assert turn.next_beat is None and (engine.index, engine.pending_check, engine.stage) == where
    # At the last task's choice: answered, and the choice is put again.
    engine = _at_the_task_choice()
    beat = engine.on_learner("can you give me an example of a good summary?")
    turn = speak(engine, beat, "INTENT: example\nTONE: warm\nLike this one. Another, or on?")
    assert turn.next_beat is None and engine.task_phase == "choice" and engine.floor_open
    assert not engine.finished


def test_the_plans_own_end_wraps_up_in_one_step():
    engine = LessonEngine(blueprint())
    recap = teach_through(engine)  # the last check answered: the recap is the next beat
    assert recap.kind == "recap" and "That was the last part" not in recap.card
    # After the last task's review question too: the recap, with no offer before it.
    engine = _at_the_task_choice(reflection="Which word told you the answer?")
    assert engine.task_phase == "review"
    reply = engine.on_learner("the word handwriting")
    turn = speak(engine, reply, "INTENT: answer\nTONE: warm\nThat word carried it.")
    assert turn.next_beat is not None and turn.next_beat.kind == "recap"


def _recap_spoken_over(engine: LessonEngine, said: str) -> Any:
    recap = teach_through(engine)
    finish_turn(engine, recap, "Today you learned to keep a steady pace.", interrupted=True)
    assert engine.stage == "recap"
    return engine.on_learner(said)


def test_a_goto_during_the_recap_puts_the_lesson_back_and_moves_from_there(caplog):
    engine = LessonEngine(blueprint())
    reply = _recap_spoken_over(engine, "wait, can we go back to the first part?")
    with caplog.at_level(logging.INFO, logger="tutor-agent.brain"):
        moved = speak(engine, reply, "INTENT: goto s1\nTONE: warm\nSure.").next_beat
    assert "event=recap_undone" in caplog.text and "intent=goto" in caplog.text
    assert moved is not None and moved.target_id == "s1"
    assert engine.stage != "recap" and engine.index == 0 and not engine.finished


def test_an_example_during_the_recap_is_answered_and_the_lesson_is_back_at_the_end_offer():
    engine = LessonEngine(blueprint())
    reply = _recap_spoken_over(engine, "can you give me one more example?")
    assert reply.waits and "wrap up now or ask you anything first" in reply.card
    turn = speak(
        engine, reply,
        "INTENT: example\nTONE: warm\nSure: 'In the morning, I walk.' Wrap up, or more?",
    )
    assert turn.next_beat is None and engine.stage == "offer" and engine.floor_open
    assert engine.index == 1 and not engine.finished
    # "On" during the recap names nowhere: it moves nothing, and it ends on the offer too.
    engine = LessonEngine(blueprint())
    reply = _recap_spoken_over(engine, "okay, next")
    assert not engine.steers("next")
    turn = speak(engine, reply, "INTENT: next\nTONE: warm\nShall we wrap up, or more?")
    assert turn.next_beat is None and engine.stage == "offer"
    # And a stop keeps the lesson ended: the goodbye, no second recap.
    engine = LessonEngine(blueprint())
    reply = _recap_spoken_over(engine, "no, let's stop")
    turn = speak(engine, reply, "INTENT: stop\nTONE: warm\nOkay.")
    assert turn.next_beat.kind == GOODBYE and engine.finished


def test_after_a_stop_a_question_over_the_wrap_up_is_answered_and_the_wrap_up_carries_on():
    engine = LessonEngine(blueprint())
    to_check(engine)
    recap = _say(engine, "let's stop", "stop").next_beat
    assert recap is not None and recap.kind == "recap"
    finish_turn(engine, recap, "Today you learned to keep a steady pace.", interrupted=True)
    reply = engine.on_learner("wait, what is a thought group?")
    assert not reply.waits and "lead back into the wrap-up" in reply.card
    turn = speak(engine, reply, "INTENT: question\nTONE: warm\nA group said in one breath.")
    owed = turn.next_beat
    assert owed is not None and owed.kind == "recap" and STOP_PREFACE in owed.card
    assert recap_resume_line("Today you learned to keep a steady pace.") in owed.card


def test_the_recap_position_and_the_end_offer_survive_a_checkpoint():
    engine = LessonEngine(blueprint())
    _recap_spoken_over(engine, "hold on")
    saved = engine.snapshot()
    assert saved["recapFrom"]["stage"] == "offer" and saved["recapFrom"]["via"] == "plan_end"
    restored = LessonEngine(blueprint())
    restored.restore(saved)
    assert restored.stage == "recap" and restored._recap_from == engine._recap_from
    # Their words over the restored recap are answered, and the lesson is at the end offer.
    reply = restored.on_learner("one more thing first")
    turn = speak(restored, reply, "INTENT: question\nTONE: warm\nSure. Wrap up, or more?")
    assert turn.next_beat is None and restored.stage == "offer" and restored.floor_open
    # A worker restarted at the end offer puts it again, or waits on it when it was put.
    engine = LessonEngine(blueprint())
    _on_the_last_part(engine)
    offer = _next(engine).next_beat
    saved = engine.snapshot()
    assert saved["stage"] == "offer"
    restored = LessonEngine(blueprint())
    restored.restore(saved)
    again = restored.resume_beat()
    assert again is not None and again.kind == END_OFFER
    assert "go back to: Thought groups" in again.card and "go back to" in offer.card
    _offer_put(engine, offer)
    restored = LessonEngine(blueprint())
    restored.restore(engine.snapshot())
    assert restored.resume_beat() is None and restored.floor_open
    # A saved position that is not this lesson's is dropped, never trusted.
    broken = {**saved, "recapFrom": {"index": 9, "stage": "teach", "via": "plan_end"}}
    restored = LessonEngine(blueprint())
    restored.restore(broken)
    assert restored._recap_from is None


def test_the_instructions_read_another_after_an_example_as_another_example_never_on():
    # Said once, in the lesson's instructions: no card repeats them.
    system = agent_instructions(blueprint(), "")
    definitions = intent_definitions()
    assert definitions in system
    assert "\"okay, another one\" is example too" in definitions
    assert "\"another one\" or \"one more\" is never next" in definitions
    assert "never when they want to see or have explained an example" in definitions
    line = example_line()
    assert line in system
    assert "\"okay, another one\" is another example of the same idea" in line
    assert "even one on the board" in line
