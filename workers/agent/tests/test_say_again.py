""""Say that again" is a replay, never a re-teach (TCY, 23 Oct 2026: "When a student asks
for something to be repeated, the tutor unnecessarily writes the request on the
whiteboard instead of simply responding to it").

The model reads the request (INTENT again, with its scope); code says the tutor's last
words once more, exactly as they were, with no model call: nothing is drawn, nothing is
graded, and the floor and the question on it stay where they were. A request to explain
again, more simply or another way, stays a teaching request that points at the board.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from support import (
    HANDS_OVER,
    _live,
    _target,
    assessed,
    blueprint,
    present_speech,
    select,
    speak,
    taught_task_plan,
    to_tasks,
)
from tutor_agent.board_ledger import BoardLedger, parse_brain_line
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.pedagogy import assess_result
from tutor_agent.lesson.prompts import (
    INTENTS,
    TUTOR_SYSTEM,
    intent_definitions,
    intent_rules,
    parse_intent,
    parse_intent_target,
)
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turns import finish_turn

SAID = "Fluency is a steady pace, not speed. [[s1b1]] Keep it even. What matters most?"
LAST = "Keep it even. What matters most?"
WHOLE = "Fluency is a steady pace, not speed. Keep it even. What matters most?"


def _events(caplog: Any, name: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if f"event={name} " in r.getMessage()]


def _again(intent: str = "again", **extra: Any) -> str:
    """The private assessor's reading of "say that again"."""
    return json.dumps({
        "verdict": "uncertain", "reason": "non_answer", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": intent, "evidence": "",
        **extra,
    })


def _to_the_check(engine: LessonEngine) -> None:
    """Teach up to the first check; the turn that asks it is said as ``SAID``, and the
    check opens on its question as heard."""
    beat = engine.opening()
    for _ in range(20):
        asks = beat.then is not None and beat.then.asks
        turn = speak(engine, beat, SAID if asks else HANDS_OVER)
        if engine.floor_open:
            break
        beat = turn.next_beat
    assert engine.stage == "ask" and engine.pending_check == "s1c2k"
    assert engine.pending_question == "What matters most?"


def _taught() -> LessonEngine:
    engine = LessonEngine(blueprint())
    _to_the_check(engine)
    return engine


def _unspent(engine: LessonEngine) -> bool:
    """The open check spent no attempt and nothing was graded."""
    record = engine.states["s1"].check("s1c2k")
    return record.attempts == 0 and not engine.learning_evidence.questions


def test_say_that_again_replays_the_last_turn_by_code_with_nothing_drawn(caplog: Any) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = _taught()
    before = engine.snapshot()
    # The header path (a turn the private assessment did not select): the turn says nothing
    # of its own and draws nothing, whatever the model wrote after its header lines.
    beat = engine.on_learner("sorry, say that again?")
    turn = speak(
        engine, beat, "INTENT: again\nVERDICT: question\nSure, once more. [[note: Steady]]",
    )
    assert turn.speech == "" and turn.result is not None and turn.result.suppressed
    assert not turn.reveals and not turn.rejected_tokens
    replay = turn.next_beat
    assert replay is not None and replay.kind == "replay" and replay.card == ""
    # The default scope is the last sentence, and the one before it when the turn ended
    # on its question: a teacher asked to repeat says the last thing again.
    assert replay.script == LAST and "[[" not in replay.script
    played = finish_turn(engine, replay, replay.script)
    assert played.speech == LAST and not played.reveals and played.next_beat is None
    after = engine.snapshot()
    for key in (
        "index", "stage", "pendingCheck", "pendingQuestion", "pendingKind", "floorOpen",
        "targets", "revealed", "adhocTexts", "questionsWritten", "learningEvidence",
    ):
        assert after[key] == before[key], key
    assert engine.floor_open and _events(caplog, "replay")
    assert "scope=last" in _events(caplog, "replay")[0]
    # The private path (an assessed floor): the assessor reads "again" and no feedback card
    # is built; the replay is the beat, and no attempt is spent.
    engine = _taught()
    beat = engine.on_learner("pardon?")
    assert assessment_request(engine, beat) is not None
    selected = accept_assessment(engine, beat, _again())
    assert selected.kind == "replay" and selected.script == LAST and selected.card == ""
    assert _unspent(engine) and engine.floor_open
    # "The whole thing again": INTENT again all says the whole last turn, on both paths.
    engine = _taught()
    beat = engine.on_learner("the whole thing again from the start please")
    assert accept_assessment(engine, beat, _again("again all")).script == WHOLE
    engine = _taught()
    beat = engine.on_learner("say it all again")
    turn = speak(engine, beat, "INTENT: again all\nVERDICT: question\n")
    assert turn.next_beat is not None and turn.next_beat.script == WHOLE
    read = assess_result(json.dumps({"intent": "again"}), allowed_intents=("again",))
    assert read.intent == "again" and read.navigation_target == "last"
    read = assess_result(
        json.dumps({"intent": "again", "navigationTarget": "s2"}), allowed_intents=("again",),
    )
    assert read.navigation_target == "last"  # a scope, never a destination


def test_intent_definitions_separate_again_from_question() -> None:
    definitions = intent_definitions()
    assert "again" in INTENTS
    assert (
        "a rule, or to explain again, more simply or another way, what you just taught"
        in definitions
    )
    assert (
        "again = they missed your last words and want them once more, exactly as said "
        "('say that again', 'sorry?', 'pardon', 'repeat that', 'phir se bolo'), not "
        "explained another way." in definitions
    )
    assert "'again last'" in definitions and "'again all'" in definitions
    assert "Wanting to hear what you just said again is INTENT again, not restart." in (
        definitions
    )
    assert "to say it again" not in definitions
    # Asking to be asked is quiz; "ready" in reply to a question is an answer.
    for example in ('"give me a question"', '"test me"', '"can I try one"'):
        assert example in definitions
    assert "\"Ready\" or \"let's start\" in reply to your question answers it" in definitions
    rules = intent_rules(graded=False)
    assert (
        "For again: the header lines and nothing else; code says your words once more, "
        "exactly as they were, and nothing on the board changes." in rules
    )
    assert "A request to hear your last words again is INTENT again" in TUTOR_SYSTEM
    # Over a turn that teaches: the first target only teaches, so its turn asks nothing
    # and the next is under way when they speak.
    engine = LessonEngine(blueprint(targets=[
        _target("s1", "Not a race", check=False, document=False, target_check=False),
        _target("s2", "Thought groups"),
    ]))
    # Its turn asks nothing here, as when the lesson cannot lead on to the next target's
    # asking in the same turn (``LessonEngine._lead_on``).
    engine._lead_on = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    speak(engine, engine.opening())
    beat = engine.on_learner("can you explain that again, more simply?")
    assert beat.kind == "reply"
    card = beat.card
    assert "Confused, or asked to explain again:" in card and "asked to repeat" not in card
    assert "Their request is never written." in card
    assert parse_intent("INTENT: again all\nTONE: calm\n")[0] == "again"
    assert parse_intent_target("INTENT: again all\nTONE: calm\n") == "all"


def test_a_replay_of_words_cut_before_the_question_ends_on_the_question_on_the_floor() -> None:
    # Live, 26 Oct 2026: the last words held were a turn cut before its question, and
    # "Can you repeat the question?" heard that fragment three times, never the question.
    engine = _taught()
    question = engine.listening_question
    engine.last_turn_speech = "Fluency is a steady pace, not speed."
    beat = engine.on_learner("sorry, I didn't get that")
    selected = accept_assessment(engine, beat, _again())
    assert selected.kind == "replay"
    assert selected.script == f"Fluency is a steady pace, not speed. {question}"
    assert engine.floor_open and _unspent(engine) and engine.pending_question == question
    # Words that already end on the question are said as they were, nothing added.
    engine = _taught()
    beat = engine.on_learner("pardon?")
    assert accept_assessment(engine, beat, _again()).script == LAST


def test_asking_for_the_question_puts_the_question_again(caplog: Any) -> None:
    # "What was the question?" is INTENT again question: the model's short turn says a few
    # words back and puts the question again. A check that the tutor is there is INTENT
    # presence, answered by the live session's scripted line (test_session_lanes).
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = _taught()
    question = engine.listening_question
    beat = engine.on_learner("what was the question again?")
    selected = accept_assessment(engine, beat, _again(navigationTarget="question"))
    assert selected.kind == "ask" and not selected.script
    assert "They asked for your question again" in selected.card and question in selected.card
    assert engine.floor_open and _unspent(engine) and engine.pending_question == question
    assert _events(caplog, "again_question")
    # The header path reads the same scope.
    engine = _taught()
    beat = engine.on_learner("what was the question?")
    turn = speak(engine, beat, "INTENT: again question\nTONE: calm\n")
    assert turn.next_beat is not None and turn.next_beat.kind == "ask"
    assert "SAY IT AGAIN" in turn.next_beat.card and question in turn.next_beat.card
    definitions = intent_definitions()
    assert "'again question'" in definitions
    assert "It is never an answer, never again, never feeling" in definitions


def test_again_with_nothing_to_replay_never_crashes() -> None:
    # A restored session that kept none of the tutor's words: a short turn of the model's
    # own puts the question on the floor again; nothing graded, nothing drawn.
    engine = _taught()
    saved = engine.snapshot()
    saved.pop("lastTurnSpeech")
    restored = LessonEngine(blueprint())
    restored.restore(json.loads(json.dumps(saved)))
    question = restored.pending_question
    beat = restored.on_learner("sorry?")
    selected = accept_assessment(restored, beat, _again())
    assert selected.kind == "ask" and not selected.script
    assert "SAY IT AGAIN" in selected.card and question in selected.card
    turn = finish_turn(restored, selected, f"{question}")
    assert turn.next_beat is None and not turn.reveals
    assert restored.floor_open and _unspent(restored) and restored.pending_question == question
    # At the opening, the greeting is the tutor's last turn: its question once more.
    engine = LessonEngine(blueprint())
    engine.open_with(
        "What do you find hardest about reading aloud?",
        greeting="Hi, I am your tutor. Today we practise reading aloud.",
    )
    beat = engine.on_learner("sorry, what?")
    turn = speak(engine, beat, "INTENT: again\nTONE: calm\n")
    assert turn.next_beat is not None and turn.next_beat.kind == "replay"
    assert turn.next_beat.script == (
        "Today we practise reading aloud. What do you find hardest about reading aloud?"
    )
    assert engine.stage == "opening" and engine.floor_open
    # After the wrap-up the lesson is over: their last words once more, nothing moves.
    engine = _taught()
    engine._recap_beat()
    engine.stage = "done"
    beat = engine.on_learner("say that again?")
    turn = speak(engine, beat, "INTENT: again\nTONE: calm\n")
    assert turn.next_beat is not None and turn.next_beat.script == LAST
    assert engine.stage == "done"


def test_again_inside_a_task_says_the_task_once_more_and_the_attempt_stays_open() -> None:
    engine = LessonEngine(taught_task_plan([select()]))
    present = to_tasks(engine)
    spoken = present_speech(present)
    speak(engine, present, spoken)
    beat = engine.on_learner("sorry, can you say that again?")
    assert beat.kind == "task_grade"  # their words were the attempt until the model read them
    selected = accept_assessment(
        engine, beat, assessed("sorry can you say that again", intent="again", verdict="uncertain"),
    )
    # Inside a task their last words were the task as put: said whole, as they were.
    whole = " ".join(spoken.replace("[[ask]]", " ").split())
    assert selected.kind == "replay" and selected.script == whole
    assert selected.task is not None and selected.task.id == "t-select"
    assert selected.listen_mode == "short" and selected.task_phase == "perform"
    assert engine.task_phase == "perform" and engine.floor_open and not engine.task_attempt
    assert not any(":task:" in question for question in engine.learning_evidence.questions)
    finish_turn(engine, selected, selected.script)
    # Their next words are the attempt, graded as ever.
    attempt = engine.on_learner("C")
    assert attempt.kind == "task_grade" and engine.task_attempt == "C"


def test_live_say_again_is_spoken_on_the_scripted_path_with_nothing_drawn(caplog: Any) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")

    async def run() -> None:
        scheduled: list[Any] = []
        live, state, _waits = _live(scheduled=scheduled)
        said: list[str] = []

        async def say_scripted(text: str, *, done: Any = None) -> None:
            said.append(text)
            if done is not None:
                done(False)

        live._say_scripted = say_scripted
        engine = live.engine
        _to_the_check(engine)
        drawn = list(state.document.log)
        live.user_turn("sorry, say that again?")

        async def chunks():
            for part in ["INTENT: again\nVERDICT: question\nTONE: calm\n", "Sure. [[s1b2]]"]:
                yield part

        out = "".join([piece async for piece in live.stream(chunks())])
        assert out.strip() == ""
        for task in scheduled:
            await task
        assert said == [LAST]
        assert state.document.log == drawn  # nothing drawn
        assert engine.floor_open and _unspent(engine)

    asyncio.run(run())
    scripted = _events(caplog, "scripted")
    assert scripted and "kind=replay" in scripted[0]
    assert "scope=last" in _events(caplog, "replay")[0]


def test_every_board_ledger_row_carries_the_turns_accepted_intent() -> None:
    lines = [
        "brain event=learner_turn session=s spoken=True chars=20",
        "brain event=turn_shape session=s turn=4 beat=respond intent=question",
        "brain event=board_tool session=s turn=4 t=1.0 op=write step=s1 role=own "
        'text="Fluency: a steady pace" written=yes col=1 y=100',
        "brain event=begin session=s turn=5 kind=teach target=s2",
        "brain event=board_tool session=s turn=5 t=2.0 op=heading step=s2 "
        'title="Thought groups" written=yes y=160',
        "brain event=learner_turn session=s spoken=True chars=12",
        "brain event=assess session=s turn=6 beat=grade intent=again",
        "brain event=replay session=s turn=6 scope=last chars=31",
    ]
    ledger = BoardLedger("s")
    for line in lines:
        fields = parse_brain_line(line)
        assert fields is not None
        ledger.feed(fields)
    own, heading = ledger.entries
    assert own.intent == "question" and "intent=question" in own.render()
    assert heading.intent == "" and "intent=" not in heading.render()
    # A repeat turn draws nothing; had it, its rows would say intent=again.
    assert ledger._intent == "again"


def test_live_private_path_says_the_last_words_with_no_speaking_generation() -> None:
    from support import Context, Item
    from tutor_agent.livekit_session import _assessed_lesson_response

    async def run() -> None:
        scheduled: list[Any] = []
        live, state, _waits = _live(scheduled=scheduled)
        said: list[str] = []

        async def say_scripted(text: str, *, done: Any = None) -> None:
            said.append(text)

        live._say_scripted = say_scripted
        _to_the_check(live.engine)
        live.user_turn("pardon?")
        context = Context([
            Item("user", ["pardon?"], "answer"), Item("system", [live.current.card], "turn"),
        ])
        calls: list[Any] = []

        async def generate(ctx: Any, tools: Any):
            calls.append(ctx)
            yield _again()

        chunks = [
            chunk async for chunk in _assessed_lesson_response(
                live, context, None, generate=generate, halted=lambda: False,
                selected=lambda beat: None,
            )
        ]
        # The private assessment is the only model call: no speaking generation runs.
        assert chunks == [] and len(calls) == 1
        assert live.current.kind == "replay"
        for task in scheduled:
            await task
        assert said == [LAST] and not state.document.log

    asyncio.run(run())
