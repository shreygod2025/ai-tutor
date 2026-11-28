"""The tutor answers the learner it has, not the plan it was given (TCY, 23 Oct 2026, C).

The model sees what is on the board, so nothing is written or explained twice (C9). A
question asked in the same words as an answer is answered first, never put off (C5). A
difficulty the learner names is met with a concrete question about it, and the target it
is about opens by saying so (C3). An answer to a personal follow-up that arrives in two
halves is one answer (C1). A jump to the practice comes back to where it left once the
practice is done, and "another one" finds the next task of the kind anywhere in the
document (C4).
"""

from __future__ import annotations

import json
from typing import Any

from support import (
    _target,
    answer,
    assessed,
    blueprint,
    judgment,
    present_speech,
    select,
    speak,
    to_check,
)
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.navigate import task_ref
from tutor_agent.lesson.pedagogy import assess_result
from tutor_agent.lesson.prompts import (
    BOARD_NOW_MARK,
    BOARD_NOW_RULE,
    NEED_RULE,
    NEED_TOKEN,
    ack_card,
)
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turns import agent_instructions, finish_turn

NOTE = "Fluency = steady pace, not speed"
AUDIO = {"id": "m-audio", "kind": "audio", "assetId": "a2", "title": "Recording 1",
         "about": "Handwriting your notes helps you remember them."}


def _practice(sid: str, title: str, tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """A practice target: one chunk with no check, then the document's tasks, which its
    practice runs."""
    return _target(
        sid, title, chunks=1, check=False, example=False, document=False,
        target_check=False, tasks=tasks,
    )


def _with_audio(targets: list[dict[str, Any]]) -> BlueprintV3:
    return blueprint(targets=targets, media=[AUDIO])


# -- C9: the model sees its board -------------------------------------------------------


def test_every_card_that_answers_the_learner_shows_what_is_on_the_board():
    engine = LessonEngine(blueprint())
    turn = speak(engine, engine.opening(), f"[[s1b1]] {NOTE}, and that is what scores.")
    to_check(engine, turn.next_beat)
    beat = engine.on_learner("I think it keeps the rhythm steady")
    beat = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    assert BOARD_NOW_MARK in beat.card and f'"{NOTE}"' in beat.card
    # What the list asks is a standing rule, said once in the system message.
    assert "write none of it again" in BOARD_NOW_RULE and BOARD_NOW_RULE not in beat.card
    assert BOARD_NOW_RULE in agent_instructions(engine.blueprint, "Rakesh")
    # The same line in other case and punctuation is that line again: refused, never drawn.
    assert engine.reveal(beat, "note: fluency = steady pace, NOT speed!") is None
    # It survives a worker restart, and a restart of the lesson clears it with the board.
    restored = LessonEngine(engine.blueprint)
    restored.restore(engine.snapshot())
    assert NOTE in restored.board_lines()
    engine._restart()
    assert engine.board_lines() == []


def test_the_questions_written_are_on_the_board_list_too():
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    while beat.then is None or not beat.then.asks:
        beat = speak(engine, beat).next_beat
    speak(engine, beat, "Here is the idea. [[ask: Why steady?]] Why is steady better?")
    assert "Question: Why steady?" in engine.board_lines()
    restored = LessonEngine(engine.blueprint)
    restored.restore(engine.snapshot())
    assert restored.board_lines() == engine.board_lines()


def test_the_board_rules_write_lesson_content_only():
    """The board's rules are the system message's, said once: lesson content only. No card
    carries a board habit of its own."""
    engine = LessonEngine(blueprint())
    system = agent_instructions(engine.blueprint, "Rakesh")
    assert "Only lesson content goes up: never a plan, a promise, something put off" in system
    assert "write a lot" not in system and "a turn gone wrong" not in system
    card = engine.opening().card
    assert "Lesson content only" not in card and "Board: write as you teach" not in card


# -- C5: a question asked with the answer is answered first ------------------------------


def test_the_assessor_reports_a_question_asked_with_the_answer():
    raw = json.dumps({
        "verdict": "correct", "reason": "demonstrated", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": "answer",
        "evidence": "restarts break the flow", "learnerQuestion": "what is chunking?",
    })
    assessment = assess_result(raw, graded=True, key_present=True, answer="x")
    assert assessment.learner_question == "what is chunking?"
    bare = json.loads(raw)
    bare.pop("learnerQuestion")
    assert assess_result(json.dumps(bare), graded=True, key_present=True).learner_question == ""


def test_the_feedback_card_answers_their_question_first_and_never_puts_it_off():
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat = engine.on_learner("Restarts break the flow. And what is chunking exactly?")
    assert assessment_request(engine, beat) is not None
    assert "learnerQuestion" in assessment_request(engine, beat)
    selected = accept_assessment(engine, beat, json.dumps({
        "verdict": "correct", "reason": "demonstrated", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": "answer",
        "evidence": "Restarts break the flow", "learnerQuestion": "what is chunking exactly?",
    }))
    assert 'THEY ALSO ASKED: "what is chunking exactly?"' in selected.card
    assert "Answer it now: never say you will come back to it" in selected.card
    assert "Their question comes first" in selected.card
    assert "Then the selected action below." in selected.card
    assert "LENGTH: Answer what they also asked" in selected.card


def test_an_ungraded_answer_with_a_question_answers_the_question_first():
    target = blueprint().targets[0]
    card = ack_card(target, asked="Ready?", answer="Yes, but what is a thought group?", then=None)
    assert "When they answered AND asked you something in the same words" in card
    assert "never put off for later" in card


# -- C3: a named difficulty --------------------------------------------------------------


def _first_move_of(engine: LessonEngine, target_id: str, turn: Any) -> Any:
    """Teach on, every check answered right, to the turn whose next move is the first of
    ``target_id``; that move."""
    for _ in range(30):
        beat = turn.next_beat
        if beat is None:
            beat, turn = answer(engine, "correct")
        else:
            turn = speak(engine, beat)
        if beat.then is not None and beat.then.target.id == target_id:
            return beat
    raise AssertionError(f"{target_id} was never reached")


def test_a_named_difficulty_is_kept_for_the_target_that_is_for_it():
    said = "Honestly, I never know where to pause in a long sentence"
    engine = LessonEngine(blueprint())
    engine.open_with("What feels hard when you read aloud?")
    beat = engine.on_learner(said)
    assert beat.kind == "place" and beat.grades  # read privately before the place turn
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    # How a named difficulty is met is a standing rule, in the system message.
    assert "never answer a difficulty with a question that tests" in NEED_RULE
    assert NEED_RULE in agent_instructions(engine.blueprint, "Rakesh")
    turn = speak(
        engine, beat,
        f"INTENT: answer\nTONE: warm\n[[{NEED_TOKEN}: s2]] Pausing is exactly what part two "
        "is about. Here is the first idea.",
    )
    assert "need" not in " ".join(item.text for item in turn.reveals)
    assert engine.needs == {"s2": said}
    restored = LessonEngine(engine.blueprint)
    restored.restore(engine.snapshot())
    assert restored.needs == engine.needs
    # The target opens by saying it is for what they told the tutor.
    opens = _first_move_of(engine, "s2", turn)
    assert opens.then.need == said and "never know where to pause" in opens.card
    # A target the plan does not have is no target.
    engine.note_need("s99")
    assert "s99" not in engine.needs


# -- C1: an answer to a follow-up in two halves --------------------------------------------


def test_an_answer_to_a_follow_up_in_two_halves_is_one_answer():
    now = {"t": 0.0}
    engine = LessonEngine(blueprint(), clock=lambda: now["t"])
    to_check(engine)
    beat = engine.on_learner("Not really, it scares me a bit")
    beat = accept_assessment(engine, beat, judgment(engine, beat, "uncertain", intent="feeling"))
    speak(
        engine, beat,
        "INTENT: feeling\nTONE: warm\nThat is normal. What part of it scares you? "
        "[[followup: What part of it scares you?]]",
    )
    assert engine.aside and engine.aside_question == "What part of it scares you?"
    reply = engine.on_learner("I get nervous")
    assert reply.kind == "reask" and "I get nervous" in reply.card
    # They carried on while the tutor began to answer the first half.
    engine.after_tutor(reply, "That makes", interrupted=True)
    now["t"] += 2
    joined = engine.on_learner("when the timer starts")
    assert joined.kind == "reask" and "I get nervous when the timer starts" in joined.card
    assert "What part of it scares you?" in joined.card


# -- C4: practice the learner jumped to comes back -----------------------------------------


def _choice_after(engine: LessonEngine, present: Beat) -> None:
    """The task is put, answered right, and its feedback ends on the choice of another go
    or moving on."""
    speak(engine, present, present_speech(present))
    selected = accept_assessment(engine, engine.on_learner("C"), assessed("C"))
    turn = finish_turn(engine, selected, "TONE: warm\nRight, C. Another one like this, or on?")
    assert turn.next_beat is None and engine.task_phase == "choice"


def test_practice_reached_by_a_jump_comes_back_to_where_it_left():
    engine = LessonEngine(_with_audio([
        _target("s1", "Not a race"),
        _target("s2", "Thought groups", chunks=3),
        _practice("s3", "Practice", [select()]),
    ]))
    to_check(engine)
    practice = engine.targets[2]
    ref = task_ref(practice, practice.tasks[0])
    _beat, turn = answer(
        engine, "question", "Can I practise one now?", "Sure.", intent="goto", target=ref,
    )
    present = turn.next_beat
    assert present is not None and present.kind == "task_present"
    assert engine.return_to == {"index": 0}
    _choice_after(engine, present)
    choice = engine.on_learner("Let's go on")
    back = speak(engine, choice, "INTENT: next\nTONE: warm\nSure.").next_beat
    # Back to the target they left, never on past the targets they skipped to the end.
    assert back is not None and back.target_id == "s1"
    assert "The practice they asked for is done" in back.card
    assert engine.return_to is None


def test_another_one_finds_the_next_task_of_the_kind_in_a_later_target():
    engine = LessonEngine(_with_audio([
        _target("s1", "Not a race"),
        _practice("s2", "Practice one", [select()]),
        _practice("s3", "More practice",
                  [{**select(), "id": "t-select-2", "heading": "Practice Task 3"}]),
    ]))
    turn = speak(engine, engine.opening())
    for _ in range(20):
        if turn.next_beat is not None and turn.next_beat.kind == "task_present":
            break
        if turn.next_beat is not None:
            turn = speak(engine, turn.next_beat)
            continue
        _beat, turn = answer(engine, "correct")
    present = turn.next_beat
    assert present.task.id == "t-select"
    _choice_after(engine, present)
    choice = engine.on_learner("Another one please")
    another = speak(engine, choice, "INTENT: quiz\nTONE: warm\nSure.").next_beat
    assert another is not None and another.task is not None
    assert another.task.id == "t-select-2" and another.target_id == "s3"
    # The next target's own task: nothing was passed, so there is nowhere to come back to.
    assert engine.return_to is None


#: Read Aloud's own paragraph (TCY's PDF, page 1), word for word.
PASSAGE = (
    "A short text appears on screen. You normally have 30-40 seconds to prepare, followed "
    "by a timed recording period that depends on the length of the text. The prompt can be "
    "up to about 60 words. When the microphone opens after the tone, begin promptly and "
    "read the text aloud as naturally and clearly as possible. You can record the response "
    "only once."
)


def test_a_side_question_the_document_answers_is_answered_from_the_document():
    # Live, 3 Nov 2026 (run15): "Sorry to interrupt, how long is the passage usually?"
    # was answered "the notes don't give me a set length, so I'll tell you what I know
    # from outside the material", though the PDF says "The prompt can be up to about 60
    # words". No card that answered the learner carried the document's own words.
    from tutor_agent.lesson.prompts import DOCUMENT_MARK
    from tutor_agent.lesson.source import from_sources

    source = from_sources([{"id": "page-1", "text": PASSAGE}], title="Read Aloud",
                          locale="en")
    assert [p.text for p in source.paragraphs] == [PASSAGE]
    engine = LessonEngine(blueprint(), source=source)
    to_check(engine)
    asked = "Sorry to interrupt, how long is the passage usually?"
    beat = engine.on_learner(f"It counts for both. {asked}")
    selected = accept_assessment(engine, beat, json.dumps({
        "verdict": "correct", "reason": "demonstrated", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": "answer",
        "evidence": "It counts for both", "learnerQuestion": asked,
    }))
    assert f'THEY ALSO ASKED: "{asked}"' in selected.card
    assert "else from THE DOCUMENT SAYS when it answers it" in selected.card
    # The document is fixed for the lesson: its system message holds it, once, with the
    # rule that answers from it, and no card repeats it.
    system = agent_instructions(engine.blueprint, "Rakesh", document=engine.document_blocks())
    assert system.count(DOCUMENT_MARK) == 1 and "[P1] " + PASSAGE in system
    assert "The prompt can be up to about 60 words." in system
    assert "never say the material does not cover something it says" in system
    assert DOCUMENT_MARK not in selected.card
    # Asked over the tutor's teaching, the reply's card answers from it too: it allows the
    # exam fact the document gives, never only the card's.
    teaching = LessonEngine(blueprint(), source=source)
    assert DOCUMENT_MARK not in teaching.opening().card
    reply = teaching.on_learner(asked)
    assert reply.kind == "reply" and DOCUMENT_MARK not in reply.card
    assert "that this card does not give" not in reply.card
    assert "No exam fact (a time, a score, a count, a rule, what the exam does), and no " \
        "reason for one, that neither this card nor THE DOCUMENT SAYS gives" in reply.card
