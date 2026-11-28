"""The engine asks a target's practice, the document's own questions, one at a time, each
judged on its own key; a personal question is spoken, never written (TCY feedback, 30
September)."""

from __future__ import annotations

import asyncio
import copy

from support import (
    CHECK,
    _live,
    _target,
    answer,
    blueprint,
    document_question,
    judgment,
    speak,
    to_check,
)
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import accept_assessment

#: The document's two practice questions, asked after the chunks' check and before its
#: mastery question.
QUIZ = [
    document_question(
        "s1q1", "What are the three things a strong response combines?",
        "Content, pronunciation and fluency.", stage="practice",
        accept=["content", "fluency"], criteria=["names content, pronunciation and fluency"],
    ),
    document_question(
        "s1q2", "Why does a restart cost more than a pause?", "A restart breaks the rhythm.",
        stage="practice", accept=["rhythm"], criteria=["says a restart breaks the rhythm"],
    ),
]
#: The document's mastery question, which closes the target after its practice.
MASTERY = document_question(
    "s1q3", CHECK, "Because hesitations and restarts break fluency.",
    accept=["hesitations", "fluency"], criteria=["says hesitations or restarts break fluency"],
)
#: A right answer to the mastery question, in the learner's own words.
ANSWER_TO_MASTERY = "because stopping and starting again breaks the flow"


def _with_quiz():
    first = _target("s1", "Not a race")
    first["documentQuestions"] = [*copy.deepcopy(QUIZ), copy.deepcopy(MASTERY)]
    return blueprint(targets=[first, _target("s2", "Thought groups", chunks=3)])


def _at_quiz(engine: LessonEngine) -> None:
    """The target taught and its chunk's check answered: the first practice question open."""
    to_check(engine)
    answer(engine)
    assert engine.stage == "ask" and engine.pending_check == "s1q1"


def test_a_target_asks_its_practice_one_question_at_a_time_then_goes_on():
    engine = LessonEngine(_with_quiz())
    _at_quiz(engine)
    assert engine.pending_question == QUIZ[0]["prompt"]
    # A right answer brings the next question, with nothing taught in between.
    beat, turn = answer(engine, "correct", "content pronunciation and fluency together")
    assert beat.kind == "grade" and beat.decision.action == "advance"
    assert "No new teaching here" in beat.card and "TEACH" not in beat.card
    assert "MET: names content, pronunciation and fluency" in beat.card  # its own key
    assert beat.then.check_id == "s1q2" and QUIZ[1]["prompt"] in beat.card
    assert engine.index == 0 and engine.pending_check == "s1q2" and turn.next_beat is None
    # A miss is met once on THIS question, its answer shown from the material, and the
    # practice goes on: the question is never asked again.
    beat, _turn = answer(engine, "incorrect", "because pauses are bad and they break the rhythm")
    assert beat.decision.action == "correct" and QUIZ[1]["key"]["expected"] in beat.card
    assert "MATERIAL (nothing beyond it)" in beat.card  # the help is built from the material
    assert engine.states["s1"].check("s1q2").attempts == 1
    assert engine.states["s1"].check("s1q2").result == "shown"
    # Then the target's mastery question, and only after it the next target.
    assert beat.then.check_id == "s1q3" and engine.pending_check == "s1q3"
    beat, turn = answer(engine, "correct", ANSWER_TO_MASTERY)
    # s2 opens on a chunk to teach: a turn of its own after this one.
    assert beat.then is None and turn.next_beat is not None
    assert turn.next_beat.target_id == "s2" and "Thought groups" in turn.next_beat.card
    assert engine.index == 1
    assert engine.states["s1"].status in ("mastered", "assisted")


def test_an_answer_in_the_learners_own_words_is_judged_at_once():
    engine = LessonEngine(_with_quiz())
    _at_quiz(engine)
    # "correct" from the assessor for an answer in the learner's own words: it heard the
    # meaning, and its judgement stands at once. Code never matches words.
    beat, _turn = answer(engine, "correct", "you need all of the parts working as one")
    assert beat.decision.action == "advance" and engine.pending_check == "s1q2"


def test_the_answer_shown_after_a_miss_keeps_the_remaining_practice():
    engine = LessonEngine(_with_quiz())
    _at_quiz(engine)
    beat, turn = answer(
        engine, "incorrect", "because the examiner likes speed",
        "Okay. Content, pronunciation and fluency. Why does a restart cost more?",
    )
    # The answer is shown, kindly, and the target's practice goes on with its next question.
    assert beat.decision.action == "correct" and not beat.decision.praise_allowed
    assert QUIZ[0]["key"]["expected"] in beat.card and QUIZ[1]["prompt"] in beat.card
    assert not turn.result.praise_allowed and turn.next_beat is None
    assert engine.pending_check == "s1q2" and engine.pending_question == QUIZ[1]["prompt"]
    assert engine.stage == "ask" and engine.index == 0


def test_i_dont_know_is_helped_on_the_same_question_until_its_answer_is_shown():
    engine = LessonEngine(_with_quiz())
    _at_quiz(engine)
    for _ in range(5):
        beat, turn = answer(engine, "incorrect", "I don't know", "Okay.", intent="dont_know")
        assert not turn.result.praise_allowed and turn.next_beat is None
        if beat.decision.action == "correct":
            break
        # Help, and the same question stays open for their answer.
        assert engine.pending_check == "s1q1" and engine.floor_open
    assert beat.decision.action == "correct" and QUIZ[0]["key"]["expected"] in beat.card
    # The answer was shown; the target's practice goes on with a question of its own.
    assert engine.index == 0 and engine.stage == "ask" and engine.pending_check != "s1q1"
    assert engine.check_target(engine.pending_check).id == "s1"


def test_a_restarted_worker_comes_back_on_the_same_question():
    engine = LessonEngine(_with_quiz())
    _at_quiz(engine)
    # An answer off the point: the question put once in fresh words, still open.
    beat = engine.on_learner("my favourite colour is blue")
    beat = accept_assessment(engine, beat, judgment(engine, beat, "incorrect",
                                                    reason="off_topic"))
    assert beat.decision.action == "rephrase"
    speak(engine, beat, f"Let me put it another way. [[ask]] {QUIZ[0]['prompt']}")
    other = LessonEngine(_with_quiz())
    other.restore(copy.deepcopy(engine.snapshot()))
    assert other.pending_check == "s1q1" and other.pending_question == QUIZ[0]["prompt"]
    assert other.states["s1"].check("s1q1").attempts == 1 and other.floor_open


def test_a_personal_question_is_spoken_and_never_written():
    async def run() -> tuple[str, list[str]]:
        live, state, _waits = _live()
        live.engine = LessonEngine(blueprint(), learner_name="Rakesh")
        await live.start()
        live.user_turn("I have read aloud before, but I rush.")
        question = "What makes you rush when you read aloud?"

        async def chunks():
            yield (
                "INTENT: answer\nTONE: cheerful\nRushing is common. "
                f"[[ask]] {question} [[followup: {question}]]"
            )

        out = "".join([piece async for piece in live.stream(chunks())])
        await live.board_token("ask")
        await live.tutor_final(out, interrupted=False)
        return out, state.document.log

    out, log = asyncio.run(run())
    assert "What makes you rush" in out  # still asked
    assert not any("What makes you rush" in entry for entry in log)  # never written
