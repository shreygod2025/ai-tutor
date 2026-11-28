"""Learner-directed navigation uses accepted assessment and the approved task cursor."""

from __future__ import annotations

import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from support import _target, assessed, blueprint, document_question, speak, to_check
from tutor_agent.lesson.blueprint import BlueprintV3, ChunkExample, DocumentQuestion
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.navigate import practice_candidates, practice_rank
from tutor_agent.lesson.prompts import agreed_line
from tutor_agent.lesson.response import (
    accept_assessment,
    assessment_request,
    task_assessment_context,
)
from tutor_agent.lesson.turns import finish_turn
from tutor_agent.limits import LESSON

NORTH = "Which landmark is north of the harbour?"
EAST = "Which landmark is east of the harbour?"
INSTRUCTION = "Listen to the recording and identify the northern landmark."


def _plan() -> BlueprintV3:
    """An introduction that asks nothing, two theory targets, and the harbour exercise: two
    chunks with no check, a task on the document's recording and diagram, then the
    document's own question, which plays a recording of its own, for later."""
    introduction = _target("s1", "Two question types in this paper", chunks=1, check=False,
                           document=False, target_check=False)
    theory = _target("s2", "Strategy", chunks=1, document=False)
    another = _target("s3", "Working carefully", chunks=1, document=False)
    exercise = _target("s4", "Harbour", chunks=2, check=False, example=False, document=False,
                       target_check=False)
    exercise["tasks"] = [{
        "id": "T1", "kind": "short_answer", "heading": "Harbour diagram",
        "instruction": INSTRUCTION, "responseMode": "spoken_short",
        "stimulus": {"kind": "recording", "media": ["harbour-audio", "harbour-diagram"]},
        "items": [{"id": "q1", "prompt": NORTH, "key": "The lighthouse",
                   "accepted": ["lighthouse"]}],
        "focus": ["Identifies the lighthouse"],
    }]
    exercise["documentQuestions"] = [{
        **document_question("s4q1", EAST, "The market", accept=["market"],
                            criteria=["Identifies the market"]),
        "media": ["future-audio"],
    }]
    return blueprint(
        targets=[introduction, theory, another, exercise],
        title="Diagram questions", goal="Label a harbour diagram",
        media=[
            {"id": "harbour-audio", "kind": "audio", "assetId": "asset-harbour-audio",
             "about": "The lighthouse is north."},
            {"id": "harbour-diagram", "kind": "image", "assetId": "asset-harbour-diagram",
             "about": "A harbour diagram."},
            {"id": "future-audio", "kind": "audio", "assetId": "future", "about": "Later."},
        ],
    )


def _accepted(engine: LessonEngine, utterance: str, intent: str, target: str = ""):
    beat = engine.on_learner(utterance)
    assert assessment_request(engine, beat) is not None
    raw = json.dumps({
        "verdict": "question", "reason": "question", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": intent,
        "navigationTarget": target, "evidence": "",
    })
    if beat.task is not None:  # a task attempt's reading also says what was good and to fix
        raw = json.dumps({
            **json.loads(assessed(utterance, intent=intent, verdict="uncertain")),
            "navigationTarget": target,
        })
    selected = accept_assessment(engine, beat, raw)
    assert selected.assessment is not None and selected.assessment.intent == intent
    assert selected.assessment.navigation_target == target
    return selected


def _read_by_reply(engine: LessonEngine, utterance: str):
    """The learner spoke while the introduction was being taught: nothing is graded, so
    no private assessment runs, and the one reply that answers them carries the intent and
    its destination."""
    beat = engine.on_learner(utterance)
    assert beat.kind == "reply" and assessment_request(engine, beat) is None
    return beat


def _at_strategy_check(engine: LessonEngine) -> None:
    """The lesson on s2's check: a request there is read by the private assessor."""
    to_check(engine, engine._emit(engine._enter(1)))
    assert engine.stage == "ask" and engine.index == 1 and engine.pending_check == "s2c1k"


def _in_the_task(engine: LessonEngine, present=None) -> None:
    """The harbour task put (asked for, unless ``present`` is the lesson's own putting of
    it) and its question open for the learner's attempt."""
    present = present if present is not None else engine._emit(engine._go_to_task(3, 0))
    turn = speak(engine, present, f"Press play, then answer. [[ask]] {NORTH}")
    while turn.next_beat is not None:  # the preparation window, a silent beat
        turn = speak(engine, turn.next_beat, "")
    assert engine.stage == "task" and engine.task.id == "T1" and engine.floor_open


def _in_the_task_the_lesson_put(engine: LessonEngine) -> None:
    """The lesson reaches the harbour target, teaches its two chunks and puts its task as
    its practice: the task is the policy's own."""
    beat = engine._emit(engine._enter(3))
    while beat.kind != "task_present":
        beat = speak(engine, beat).next_beat
    _in_the_task(engine, beat)


def test_a_request_while_teaching_goes_straight_to_the_practice_task_with_its_setup():
    engine = LessonEngine(_plan())
    engine.opening()  # the introduction is being taught
    # The model reads the request (goto, the practice target); the turn agrees in a
    # sentence and the task is the next beat of that same turn, its card opening with the
    # agreement.
    selected = _read_by_reply(engine, "Ask me the practice questions directly.")
    task = speak(
        engine, selected, "INTENT: goto s4\nTONE: warm\nSure, straight to the practice.",
    ).next_beat
    assert task is not None and task.kind == "task_present" and engine.pending_intent == "goto"
    assert engine.index == 3 and task.task.id == "T1" and agreed_line() in task.card
    # The document's recording and diagram come with the task, and nothing later does.
    assert [item.id for item in task.media] == ["harbour-audio", "harbour-diagram"]
    assert [item.id for item in engine.step_media()] == ["harbour-audio", "harbour-diagram"]
    assert any(item.text == f"Question: {INSTRUCTION}" for item in task.auto_reveal)
    assert EAST not in task.card
    # A jump to the practice keeps where it came from: the lesson comes back there.
    assert engine.return_to == {"index": 0}
    assert engine.states["s2"].status == engine.states["s3"].status == "unseen"
    turn = speak(engine, task, f"Press play, then answer. [[ask]] {NORTH}")
    while turn.next_beat is not None:
        turn = speak(engine, turn.next_beat, "")
    attempt = engine.on_learner("The lighthouse")
    context = task_assessment_context(engine, attempt)
    assert context["expected"] == "The lighthouse"
    assert context["criteria"] == ("Identifies the lighthouse",)
    assert context["attempt"] == 1 and not context["assisted"]


def test_inside_the_task_a_quiz_request_is_the_task_and_a_miss_is_met_once():
    engine = LessonEngine(_plan())
    _in_the_task(engine)
    assert engine._quiz_pending() and not engine.steers("quiz")
    before = (engine.index, engine.task_index, engine.pending_question)
    selected = _accepted(engine, "Ask me a question.", "quiz")
    repeated = speak(engine, selected, f"This is your question. [[ask]] {NORTH}")
    assert repeated.next_beat is None and engine.floor_open
    assert (engine.index, engine.task_index, engine.pending_question) == before
    assert not engine.learning_evidence.questions  # a request is no attempt
    wrong = engine.on_learner("The banana")
    assert task_assessment_context(engine, wrong)["expected"] == "The lighthouse"
    selected = accept_assessment(engine, wrong, assessed("The banana", verdict="incorrect"))
    # A miss is met once with its answer, and the attempt closes: never asked again.
    assert selected.decision.action == "correct"
    shown = finish_turn(engine, selected, "Not this time: it is the lighthouse.")
    assert not shown.result.praise_allowed
    assert engine.task_phase != "perform"
    assert (engine.index, engine.task_index) == before[:2]
    record = engine.learning_evidence.questions["s4:task:T1:item:0"]
    assert record.attempts == 1 and record.result == "shown"


@pytest.mark.parametrize("kind", ["audio", "image"])
def test_media_does_not_make_a_theory_target_the_practice(kind):
    plan = _plan()
    theory = plan.targets[1]
    if kind == "image":  # a picture its chunk shows
        theory.chunks[0].examples.append(ChunkExample(
            id="s2c1x2", kind="picture", media=["harbour-diagram"], cites=["P1"],
            use="Where the lighthouse stands.",
        ))
    else:  # a recording its one question of the document's plays
        theory.document_questions = [DocumentQuestion.model_validate({
            **document_question("s2q1", NORTH, "The lighthouse", accept=["lighthouse"]),
            "media": ["harbour-audio"],
        })]
    assert practice_rank(theory) == 0, kind
    assert practice_candidates(plan, 0) == [3]


def test_direct_task_setup_media_reaches_live_display_and_recovers_without_future_assets():
    plan = _plan()
    engine = LessonEngine(plan)
    _in_the_task(engine)
    restored = LessonEngine(plan)
    restored.restore(copy.deepcopy(engine.snapshot()))
    assert [item.id for item in restored.step_media()] == ["harbour-audio", "harbour-diagram"]
    drawn, published = [], []

    async def diagram(kind, **spec):
        drawn.append((kind, spec))

    async def publish_lesson_cursor(**cursor):
        published.append(cursor)

    state = SimpleNamespace(
        document=SimpleNamespace(diagram=diagram),
        publisher=SimpleNamespace(step_media=None, publish_lesson_cursor=publish_lesson_cursor),
        lifecycle=SimpleNamespace(
            current=SimpleNamespace(unit_id="s4", step_id="task", checkpoint=0),
        ),
    )
    live = LiveLesson(
        plan, state=state, learner_name="QA", session_seconds=None,
        start_reply=None, schedule=None, session_id="setup-media-test",
    )
    live.engine = restored
    asyncio.run(live._show_media())
    assert len(drawn) == 1 and drawn[0][1]["asset_id"] == "asset-harbour-diagram"
    assert [item["id"] for item in state.publisher.step_media] == ["harbour-audio"]
    assert published and published[-1]["unit_id"] == "s4"
    assert "future-audio" not in [item.id for item in restored.step_media()]


def test_frozen_named_destination_wins_over_fabricated_renderer_target():
    engine = LessonEngine(_plan())
    _at_strategy_check(engine)
    selected = _accepted(engine, "Yes, take me there.", "goto", "s4")
    turn = speak(engine, selected, "INTENT: goto s2\nVERDICT: correct\nLet's do it.")
    assert engine.index == 3 and turn.next_beat is not None
    assert turn.next_beat.kind == "task_present" and "Harbour" in turn.next_beat.card
    assert not turn.result.praise_allowed
    assert engine.return_to == {"index": 1} and engine.states["s3"].status == "unseen"
    assert not engine.states["s4"].done


def test_named_current_target_does_not_rewind_its_task():
    engine = LessonEngine(_plan())
    _in_the_task(engine)
    before = (engine.index, engine.task_index, engine.task_item, engine.pending_question)
    assert not engine.steers("goto", "s4")
    selected = _accepted(engine, "Take me to part four.", "goto", "s4")
    turn = speak(engine, selected, f"We are there. [[ask]] {NORTH}")
    assert turn.next_beat is None and engine.floor_open
    # The same task, its attempt open: nothing was put again.
    assert (engine.index, engine.task_index, engine.task_item, engine.pending_question) == (
        before
    )
    assert engine.task_phase == "perform" and not engine.learning_evidence.questions


def test_a_quiz_request_on_a_chunk_the_documents_question_checks_asks_that_question():
    """"Quiz me" asks what checks the chunk the target is at: the document's own question,
    word for word, when it checks the chunk (``checkedBy``); else the chunk's own check,
    written live."""
    pace = "Which pace keeps the listener clear?"
    targets = [_target("s1", "Not a race"), _target("s2", "Thought groups", chunks=3)]
    second = targets[0]["chunks"][1]
    second["check"], second["checkedBy"] = None, "s1q2"
    targets[0]["documentQuestions"].insert(0, document_question(
        "s1q2", pace, "Steady pace", stage="chunk", chunk="s1c2", criteria=["Names steady pace"],
    ))
    engine = LessonEngine(blueprint(targets=targets))
    engine.opening()  # s1c1 said in passing and s1c2 taught: the turn under way
    selected = _read_by_reply(engine, "Quiz me now.")
    turn = speak(engine, selected, "INTENT: quiz\nTONE: warm\nSure.")
    assert turn.next_beat is not None and turn.next_beat.kind == "quiz"
    assert turn.next_beat.then.check_id == "s1q2" and turn.next_beat.then.question == pace
    assert pace in turn.next_beat.card
    # With no question of the document's on it, the chunk's own check, written live.
    engine = LessonEngine(blueprint())
    engine.opening()
    turn = speak(engine, _read_by_reply(engine, "Quiz me now."), "INTENT: quiz\nTONE: warm\nOk.")
    assert turn.next_beat.then.check_id == "s1c2k" and turn.next_beat.then.check["id"] == "s1c2k"


def test_the_targets_own_question_follows_its_task_in_the_next_turn():
    engine = LessonEngine(_plan())
    _in_the_task_the_lesson_put(engine)
    attempt = engine.on_learner("The lighthouse")
    selected = accept_assessment(engine, attempt, assessed("The lighthouse"))
    finish_turn(engine, selected, "TONE: warm\nYes, the lighthouse. Another like this, or on?")
    assert engine.task_phase == "choice"
    turn = speak(engine, engine.on_learner("on please"), "INTENT: next\nTONE: warm\nSure.")
    following = turn.next_beat
    assert following is not None and following.target_id == "s4"
    assert following.then is not None and following.then.question == EAST
    assert following.waits


def test_an_interrupted_agreement_still_moves_and_keeps_where_it_came_from():
    engine = LessonEngine(_plan())
    engine.opening()
    selected = _read_by_reply(engine, "Yes, take me there.")
    finished = finish_turn(engine, selected, "INTENT: goto s4\nSure.", interrupted=True)
    # Spoken over, the agreement still stands: the move was made when its INTENT line was
    # read, and it waits for the learner's next words, which land on the new position.
    assert finished.next_beat is None and engine.move_held
    assert engine.index == 3 and engine.stage == "task" and not engine.floor_open
    assert not finished.result.praise_allowed
    assert engine.return_to == {"index": 0}
    moved = engine.on_learner("okay")
    assert moved.kind == "task_present" and moved.target_id == "s4" and not engine.move_held


def test_offered_section_context_is_bounded_and_recovered_for_private_assessment():
    engine = LessonEngine(_plan())
    _at_strategy_check(engine)
    speak(
        engine, engine.resume_question(),
        "The harbour exercise comes in part four. Want to go there?",
    )
    restored = LessonEngine(engine.blueprint)
    restored.restore(copy.deepcopy(engine.snapshot()))
    selected = restored.on_learner("Yes, take me there.")
    card = assessment_request(restored, selected)
    assert "harbour exercise comes in part four" in card
    # An ungraded turn's answer is read by the reply itself, which reads the offer as the
    # last turn of its conversation (memory.assemble); its card does not quote it again.
    taught = LessonEngine(engine.blueprint)
    # The introduction asks nothing here, as when the lesson cannot lead on to the next
    # part's asking in the same turn (``LessonEngine._lead_on``).
    taught._lead_on = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    speak(taught, taught.opening(), "The harbour exercise is in part four. Go there?")
    assert "harbour exercise is in part four" not in _read_by_reply(taught, "Yes please").card
    assert restored._last_said == engine._last_said
    malformed = copy.deepcopy(engine.snapshot())
    malformed["lastSaid"] = [None, "word " * (int(LESSON["memory"]["maxLineWords"]) + 1)]
    restored.restore(malformed)
    assert len(restored._last_said) == 1
    assert len(restored._last_said[0].split()) == int(LESSON["memory"]["maxLineWords"])
