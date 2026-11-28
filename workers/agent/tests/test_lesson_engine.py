"""The Lesson Engine teaches a Blueprint v3 lesson through the Pedagogical Engine.

A target runs entry, chunks, practice and mastery: each chunk taught one move a turn,
each asking nothing until it is heard, then its instance shown and its check (written live
by the tutor from its intent) asked at the end of that same turn. A miss meets the hint
ladder on the same check: its class's first move, then the answer shown with a fresh
check, then the answer shown and the lesson on; past the target's budget the target ends
shown. Delivery, evidence and mastery are kept apart, and an accepted answer is frozen
before speech: the target moves, and the ledger counts the go, only once its feedback is
heard. Every answer here is graded as the live session grades it, through the private
assessment (``response.accept_assessment``) read by the real policy.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from support import (
    ANSWER,
    CHECK,
    EXAMPLE,
    HANDS_OVER,
    _target,
    _three,
    answer,
    articles_plan,
    articles_source,
    blueprint,
    check_intent,
    document_question,
    judgment,
    past_tense_plan,
    plan_of,
    speak,
    teach_through,
    to_check,
)
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.board_speech import ASK_TOKEN
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.pedagogy import CheckRecord, TargetState, TeachingPolicy
from tutor_agent.lesson.pedagogy.config import DEFAULT
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turn_taking import stt_context
from tutor_agent.lesson.turns import closing_line, opening_line
from tutor_agent.limits import LESSON, SESSION

PEDAGOGY = LESSON["pedagogy"]
RESERVE = float(LESSON["pace"]["recapReserveSeconds"])
#: The entry check asked whenever a target has a target check: how the check itself works.
ENTRY = TeachingPolicy(replace(DEFAULT, entry_check="when_item"))
#: The responses that close a check after a miss and go on: never the question again.
MET_ONCE = ("complete", "correct")
#: The private reading of an opening answer that claims and shows nothing.
NOTHING_CLAIMED = json.dumps({"claims": [], "credits": []})


# -- helpers ------------------------------------------------------------------------------


def graded(
    engine: LessonEngine, verdict: str = "correct", said: str = ANSWER, *,
    intent: str = "answer", reason: str = "", misconception: str = "",
    speech: str = HANDS_OVER,
) -> tuple[Any, Any]:
    """The learner answers the open check: assessed privately as ``verdict``, the selected
    feedback spoken in full. Returns the selected beat and its finished turn."""
    beat = engine.on_learner(said)
    assert beat.grades, beat.kind
    selected = accept_assessment(engine, beat, judgment(
        engine, beat, verdict, intent=intent, reason=reason, misconception=misconception,
    ))
    return selected, speak(engine, selected, speech)


def until_check(engine: LessonEngine, turn: Any) -> Any:
    """Speak the turns that follow ``turn`` until a check is open."""
    for _ in range(20):
        if engine.floor_open or turn.next_beat is None:
            return turn
        turn = speak(engine, turn.next_beat)
    raise AssertionError("no check was ever asked")


def articles(*, policy: TeachingPolicy | None = None, **changes: Any) -> LessonEngine:
    """The articles lesson with its source held."""
    return LessonEngine(
        BlueprintV3.model_validate(articles_plan(**changes)), policy=policy,
        source=articles_source(),
    )


def _teaching(sid: str, title: str, **fields: Any) -> dict[str, Any]:
    """A target that only teaches: its chunks and the example, nothing asked."""
    return _target(sid, title, check=False, document=False, target_check=False, **fields)


def _staged() -> BlueprintV3:
    """One target with a check at every stage: its second chunk's check (written live), the
    document's practice question (``s1q2``), its mastery question (``s1q1``) and the target
    check (``s1k``), which decides it."""
    target = _target("s1", "Not a race", target_check=True)
    target["documentQuestions"].insert(0, document_question(
        "s1q2", "Read this line at a steady pace: what do you keep the same?", "The pace.",
        stage="practice", accept=["pace"], criteria=["names the pace"],
    ))
    return plan_of([target, _target("s2", "Thought groups")])


# -- one target, in order -----------------------------------------------------------------


def test_a_target_opens_by_explaining_not_on_a_guess():
    # Live, 3 Nov 2026 (run15): a target opened on its entry question before anything
    # was taught. The learner has shown nothing yet, so the target is taught first, though
    # it has a target check it could ask.
    engine = LessonEngine(_three())
    beat = engine.opening()
    assert beat.kind == "teach" and beat.policy.action == "explain"
    # It opens by teaching: its brief chunk said in passing, its second chunk taught and
    # checked in the same turn; never on the target check.
    assert beat.then.check_id == "s1c2k" and "CHECK s1k" not in beat.card
    assert engine.states["s1"].check("s1k") is None


def test_a_target_with_an_entry_check_asks_it_before_anything_is_taught():
    engine = LessonEngine(_three(), policy=ENTRY)
    beat = engine.opening()
    assert beat.kind == "check" and beat.waits and "CHECK s1k (explain)" in beat.card
    assert beat.then.check_id == "s1k" and beat.then.purpose == "entry"
    # Written live from its intent: the card holds no question to read out.
    assert beat.then.question == "" and "explain nothing of the idea first" in beat.card
    # The true reason it comes first: every target opens on its check; they claimed nothing.
    assert "Every part of this lesson opens on its check, before any teaching" in beat.card
    assert "They told you" not in beat.card
    assert beat.heading == "Not a race"
    assert engine.state.delivered == () and engine.state.stage == "entry"
    turn = speak(engine, beat)
    assert turn.next_beat is None and engine.floor_open
    assert (engine.stage, engine.pending_check) == ("ask", "s1k")
    assert engine.open_check.question == "What do you think?"


def test_right_at_entry_with_no_help_skips_the_chunks_to_the_documents_questions():
    engine = LessonEngine(_staged(), policy=ENTRY)
    to_check(engine)
    assert engine.pending_check == "s1k"
    selected, turn = graded(engine, "correct", "a steady pace, with no restarts")
    assert selected.decision.action == "advance" and selected.decision.praise_allowed
    assert "they already have it" in selected.card and "it is not taught to them" in selected.card
    # The chunks are passed over (expertise reversal): the document's practice question.
    assert selected.then.check_id == "s1q2" and selected.then.check_stage == "practice"
    assert turn.next_beat is None and engine.pending_check == "s1q2"
    state = engine.states["s1"]
    assert state.flagged("expert") and state.delivered == () and not state.chunks
    assert state.check("s1k").result == "independent" and state.check("s1c2k") is None
    selected, _turn = graded(engine, "correct", "the pace")
    assert selected.then.check_id == "s1q1" and selected.then.check_stage == "mastery"


def test_a_wrong_entry_answer_is_acknowledged_without_correction_and_the_target_is_taught():
    engine = LessonEngine(_three(), policy=ENTRY)
    to_check(engine)
    selected, turn = graded(engine, "incorrect", "speed")
    decision = selected.decision
    assert decision.action == "acknowledge" and not decision.praise_allowed
    assert "no correction, no answer, nothing called wrong" in selected.card
    # The entry check decides where teaching starts: it spends no remediation.
    assert engine.states["s1"].remediation == ()
    # A response teaches no chunk whole: the chunks follow in a turn of their own.
    assert selected.then is None
    assert "what comes next follows in a turn of its own" in selected.card
    assert engine.states["s1"].delivered == () and not engine.state.flagged("expert")
    teach = turn.next_beat
    assert teach.kind == "teach" and teach.policy.ref == "s1c1" and teach.waits
    assert [part.chunk_id for part in teach.then.briefs] == ["s1c1"]
    assert teach.then.chunk_id == "s1c2" and teach.then.check_id == "s1c2k"


def test_a_target_runs_its_chunks_then_practice_then_mastery_in_order():
    engine = LessonEngine(_staged())
    beat = engine.opening()
    taught = [beat.policy.action]
    turn = speak(engine, beat)
    while not engine.floor_open:
        taught.append(turn.next_beat.policy.action)
        turn = speak(engine, turn.next_beat)
    # One turn: s1c1 said in passing, s1c2 taught with its example and checked.
    assert taught == ["explain"]
    assert [part.chunk_id for part in beat.then.briefs] == ["s1c1"]
    assert beat.then.chunk_id == "s1c2" and [e.id for e in beat.then.examples] == ["s1x1"]
    asked = [engine.state.stage]
    for _ in range(3):
        selected, _turn = graded(engine, "correct")
        asked.append(selected.then.check_stage)
    assert asked == ["chunks", "practice", "mastery", "mastery"]
    assert [record.check_id for record in engine.states["s1"].checks] == [
        "s1c2k", "s1q2", "s1q1", "s1k",
    ]
    closing, _turn = graded(engine, "correct")
    assert closing.policy.closes and closing.policy.state.status == "mastered"
    assert closing.policy.state.decided_by == "s1k"


def test_a_live_lesson_teaches_with_the_policy_it_is_given_else_limits_json_s():
    from types import SimpleNamespace

    from tutor_agent.lesson.live import LiveLesson
    from tutor_agent.lesson.pedagogy.config import PolicyConfig

    def live(**policy: Any) -> LiveLesson:
        state = SimpleNamespace(speak_in=lambda locale: None, paused=False)
        return LiveLesson(
            blueprint(), state=state, learner_name="Rakesh", session_seconds=None,
            start_reply=lambda card: None, schedule=lambda coro: coro.close(),
            session_id="test", **policy,
        )

    given = TeachingPolicy(replace(DEFAULT, lookahead_targets=0))
    assert live(policy=given).engine.policy is given
    # With none given, the policy limits.json sets, whatever lane the lesson came from:
    # there is no compiled drill to withhold, so no rule depends on where it came from.
    assert live().engine.policy.config == PolicyConfig.from_limits() == DEFAULT


def test_each_chunk_is_taught_and_then_checked_before_the_next_chunk():
    # Viji's loop per idea (decision 3 Nov; REDESIGN 3.2): a chunk is taught, its instance
    # shown, its check asked, then the next chunk; the target's mastery question comes at
    # the end, for the whole target.
    target = _target("s1", "Not a race", chunks=3)
    for n in (1, 2):
        target["chunks"][n - 1]["check"] = check_intent(
            f"s1c{n}k", f"They use idea {n} on the line shown.", f"uses idea {n}",
        )
    engine = LessonEngine(plan_of([target, _target("s2", "Thought groups")]))
    turn = speak(engine, engine.opening())
    trail = []
    for _ in range(8):
        while not engine.floor_open:
            turn = speak(engine, turn.next_beat)
        trail.append((engine.states["s1"].delivered[-1], engine.pending_check))
        if engine.pending_check == "s1q1":
            break
        _selected, turn = graded(engine, "correct")
    assert trail == [
        ("s1c1", "s1c1k"), ("s1c2", "s1c2k"), ("s1x1", "s1c3k"), ("s1x1", "s1q1"),
    ]


def test_a_target_said_in_passing_leads_into_the_next_targets_first_asking():
    """A target the plan only states asks nothing: its chunks are said in passing, together,
    and the turn goes on to the next target's first asking (the floor-less turn of brief
    chunks alone made the longest floors, A/B ab-confirm2, 5 Nov 2026)."""
    engine = LessonEngine(plan_of([_teaching("s1", "Not a race"),
                                   _target("s2", "Thought groups")]))
    beat = engine.opening()
    assert beat.kind == "teach" and beat.waits and beat.target_id == "s1"
    assert [(part.chunk_id, part.of) for part in beat.then.briefs[:2]] == [
        ("s1c1", "Not a race"), ("s1c2", "Not a race")]
    assert 'IN PASSING FIRST, from "Not a race", nothing asked on it' in beat.card
    assert beat.then.target.id == "s2" and beat.then.check_id == "s2c2k"
    assert beat.card.index("IN PASSING FIRST") < beat.card.index("FOR THIS TARGET")
    # Delivery is not evidence until it is heard.
    assert engine.state.pending == "s1c1" and engine.states["s1"].delivered == ()
    speak(engine, beat)
    assert engine.states["s1"].delivered[:2] == ("s1c1", "s1c2")
    assert engine.states["s1"].done and engine.states["s1"].status == "taught"
    assert engine.floor_open and engine.pending_check == "s2c2k" and engine.index == 1


def test_a_turn_with_nothing_to_ask_asks_nothing_and_the_next_move_follows_once_heard():
    # With no next asking to lead into (here the lesson's last target), a target said in
    # passing is a turn that asks nothing, and the recap follows once it is heard.
    engine = LessonEngine(plan_of([_target("s0", "Warm up"), _teaching("s1", "Not a race")]))
    turn = to_check(engine)
    for _ in range(10):
        if engine.floor_open:
            _selected, turn = graded(engine, "correct")
        elif turn.next_beat is not None and turn.next_beat.target_id == "s0":
            turn = speak(engine, turn.next_beat)
        else:
            break
    beat = turn.next_beat
    assert beat is not None and beat.kind == "teach" and beat.target_id == "s1"
    assert not beat.waits and beat.then.question == "" and beat.then.check_id == ""
    assert "Ask nothing" in beat.card
    turn = speak(engine, beat)
    assert engine.states["s1"].delivered[:2] == ("s1c1", "s1c2") and not engine.floor_open
    assert turn.next_beat.kind == "recap"


def test_the_check_after_a_teaching_move_is_asked_at_the_end_of_that_turn():
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    assert beat.policy.action == "explain" and beat.waits
    assert beat.card.startswith("TURN CARD — TEACH")
    check = engine.blueprint.targets[0].chunks[1].check
    assert f"CHECK s1c2k (apply): {check.intent}" in beat.card
    # The check is written live: the card carries its intent and criteria, no question.
    assert beat.then.check_id == "s1c2k" and beat.then.question == ""
    assert "(1) names a steady pace" in beat.card
    # The chunk's example is offered for its token, put up as the tutor points to it, and
    # talked through.
    assert [item.text for item in beat.examples] == [EXAMPLE] and not beat.auto_reveal
    assert [example.id for example in beat.then.examples] == ["s1x1"]
    turn = speak(engine, beat)
    assert turn.next_beat is None and engine.floor_open
    assert (engine.stage, engine.pending_check) == ("ask", "s1c2k")
    assert engine.states["s1"].delivered == ("s1c1", "s1c2", "s1x1")
    assert engine.open_check.question == "What do you think?"


# -- a miss, by its class -----------------------------------------------------------------


def test_a_partial_answer_is_completed_and_the_lesson_goes_on():
    """TCY #7 (owner, 12 Nov 2026): right direction, short of it: what they got is
    confirmed, the rest completed ("yes, and also"), and the lesson goes on in the same
    turn; the check is never asked again."""
    engine = LessonEngine(blueprint())
    to_check(engine)
    selected, turn = graded(engine, "partial", "not how fast")
    assert selected.decision.action == "complete" and not selected.decision.praise_allowed
    assert "and also" in selected.card and "never put the question again" in selected.card
    assert "MISSING: names a steady pace" in selected.card
    # The lesson goes on: the document's mastery question, in the same turn.
    assert selected.then is not None and selected.then.check_id == "s1q1"
    assert engine.pending_check == "s1q1" and engine.floor_open
    state = engine.states["s1"]
    assert state.check("s1c2k").help == ("complete",) and state.check("s1c2k").asked == 1
    assert state.check("s1c2k").result == "assisted"
    assert state.chunk("s1c2").status == "assisted"
    assert engine.learning_evidence.questions["s1c2k"].assisted


def test_a_named_misconception_is_set_right_with_its_theory_and_the_lesson_goes_on():
    engine = articles()
    to_check(engine)
    assert engine.pending_check == "t1c1k"
    selected, _turn = graded(engine, "incorrect", "a hour, because of the letter h",
                             misconception="t1m1")
    assert selected.decision.action == "correct" and not selected.decision.praise_allowed
    assert "THE WRONG IDEA their answer shows: The letter decides the article" in selected.card
    assert "line of MATERIAL that settles it" in selected.card
    assert "THE IDEA (what the check is on):" in selected.card
    assert "Use a before a consonant sound and an before a vowel sound." in selected.card
    assert "never put the question again" in selected.card
    assert engine.pending_check != "t1c1k"
    assert engine.states["t1"].check("t1c1k").result == "shown"


def test_a_form_slip_on_a_form_target_is_said_right_once_and_the_lesson_goes_on():
    engine = LessonEngine(past_tense_plan())
    to_check(engine)
    selected, _turn = graded(engine, "incorrect", "He go yesterday", reason="form")
    assert selected.decision.action == "correct"
    assert "Never ask them to say it again" in selected.card
    assert engine.pending_check != "past-check"
    assert engine.states["past"].check("past-check").result == "shown"


def test_i_dont_know_is_taught_never_corrected_and_the_lesson_goes_on():
    engine = LessonEngine(blueprint())
    to_check(engine)
    selected, _turn = graded(engine, "incorrect", "I don't know", intent="dont_know")
    assert selected.decision.action == "correct"
    assert "They did not know it, which is fine" in selected.card
    assert "WRONG" not in selected.card.split("DO:", 1)[1].split("\n", 1)[0]
    assert engine.pending_check == "s1q1"


def test_an_off_topic_answer_gets_the_question_again_in_fresh_words_which_is_no_help():
    engine = LessonEngine(past_tense_plan())
    to_check(engine)
    selected, _turn = graded(engine, "incorrect", "I like pizza", reason="off_topic")
    # The document's own question is put again as written, never in fresh words.
    assert selected.decision.action == "rephrase" and "EXACTLY as written" in selected.card
    assert "in fresh words" not in selected.card
    record = engine.states["past"].check("past-check")
    assert engine.pending_check == "past-check" and record.help == ()
    assert record.misses == ("off_topic",)
    assert engine.states["past"].remediation == ()
    # A second answer off the point is taught, and the lesson goes on.
    again, _turn = graded(engine, "incorrect", "pizza again", reason="off_topic")
    assert again.decision.action == "correct" and engine.pending_check != "past-check"


def test_no_question_is_asked_twice_whatever_the_learner_answers():
    engine = LessonEngine(blueprint())
    to_check(engine)
    asked: list[str] = []
    for miss in ({"intent": "dont_know"}, {"verdict": "partial"}, {}, {}, {}, {}):
        if not engine.floor_open or not engine.pending_check:
            break
        asked.append(engine.pending_check)
        miss = dict(miss)
        selected, turn = graded(engine, miss.pop("verdict", "incorrect"), "speed", **miss)
        assert selected.decision.action in MET_ONCE
        until_check(engine, turn)
    assert len(asked) == len(set(asked)) and asked[:2] == ["s1c2k", "s1q1"]


# -- mastery ------------------------------------------------------------------------------


@pytest.mark.parametrize(("verdict", "status"), [
    ("correct", "mastered"),
    ("partial", "assisted"),
    ("incorrect", "shown"),
])
def test_mastery_comes_only_from_an_unaided_correct_answer_at_a_mastery_stage(verdict, status):
    engine = LessonEngine(past_tense_plan())
    to_check(engine)
    selected, _turn = graded(engine, verdict, "He went yesterday")
    closed = selected.policy.state
    assert closed.done and closed.status == status
    # An assisted or shown target comes back later; mastery is never claimed for it.
    assert closed.flagged("retrieve") == (status != "mastered")


def test_a_target_checked_by_its_chunks_alone_is_never_mastered():
    target = _target("s1", "Not a race", document=False, target_check=False)
    engine = LessonEngine(plan_of([target, _target("s2", "Thought groups")]))
    to_check(engine)
    selected, _turn = graded(engine, "correct")
    # Right first time is unaided, whatever the stage; but a chunk's check never decides
    # the target, and with nothing to decide it the target ends taught (REDESIGN 3.7).
    assert selected.decision.result == "independent"
    assert engine.states["s1"].chunk("s1c2").status == "passed"
    assert selected.policy.closes and selected.policy.state.status == "taught"
    assert not selected.policy.state.flagged("retrieve")


@pytest.mark.parametrize("miss", [
    {"intent": "dont_know"}, {"verdict": "partial"}, {}, {"reason": "form"},
    {"reason": "off_topic"},
])
def test_every_miss_is_met_by_a_response_that_teaches_before_the_target_ends(miss):
    engine = LessonEngine(past_tense_plan())
    to_check(engine)
    miss = dict(miss)
    selected, _turn = graded(engine, miss.pop("verdict", "incorrect"), "He go yesterday", **miss)
    if miss.get("reason") == "off_topic":
        assert selected.decision.action == "rephrase" and not selected.policy.closes
        return
    assert selected.decision.action in MET_ONCE and "[[answered]]" in selected.card
    assert engine.states["past"].status in ("assisted", "shown")


@pytest.mark.parametrize("verdicts", [["correct"], ["incorrect"]],
                         ids=["mastered", "shown"])
def test_a_target_closed_by_its_answer_stays_closed_and_the_lesson_goes_on(verdicts):
    engine = LessonEngine(blueprint())
    to_check(engine)
    graded(engine, "correct")  # the chunk's check: on to the document's mastery question
    for verdict in verdicts:
        selected, turn = graded(engine, verdict, "steady")
    # s2 opens on a chunk to teach, which a response never teaches: its own turn follows.
    assert selected.policy.closes and selected.then is None
    assert turn.next_beat is not None and turn.next_beat.target_id == "s2"
    assert engine.states["s1"].done and engine.index == 1
    assert engine.states["s2"].status == "in_progress" and engine.pending_check != "s1q1"


# -- across targets -----------------------------------------------------------------------


def test_moving_on_skips_that_target_and_never_blocks_the_one_that_needs_it():
    engine = LessonEngine(blueprint(targets=[
        _target("s1", "Not a race", document=False, target_check=False),
        _target("s2", "Thought groups", needs=["s1"]),
        _target("s3", "Stress the key words"),
    ]))
    to_check(engine)
    selected, turn = graded(engine, "uncertain", "let's move on", intent="move_on",
                            speech="INTENT: move_on\nSure.")
    assert selected.decision.action == "clarify"
    # The question on the floor was the last asking of s1: skipped, s1 ends skipped.
    s1 = engine.states["s1"]
    assert s1.status == "taught" and s1.chunk("s1c2").status == "skipped"
    assert s1.check("s1c2k").result == "skipped"
    assert turn.next_beat.target_id == "s2" and engine.states["s2"].status == "in_progress"


def test_a_weak_learner_reaches_every_target_on_a_linear_chain_of_needs():
    # Live, 3 Nov 2026 (the lab's weak learner): one target's help ran out, it was
    # skipped, and every target after it on the chain was blocked: the lesson ended after
    # two targets. Help running out now ends the target shown, and nothing blocks.
    engine = LessonEngine(blueprint(targets=[
        _target("s1", "Not a race"),
        _target("s2", "Thought groups", needs=["s1"]),
        _target("s3", "Stress the key words", needs=["s2"]),
        _target("s4", "Your turn", needs=["s3"]),
    ]))
    teach_through(engine, {target: "incorrect" for target in ("s1", "s2", "s3", "s4")})
    states = engine.states
    assert [states[t].status for t in ("s1", "s2", "s3", "s4")] == ["shown"] * 4
    assert [t.id for t in engine.reached()] == ["s1", "s2", "s3", "s4"]
    assert not any(states[t].status == "skipped" for t in states)


def test_an_earlier_target_is_asked_its_target_check_again_once_the_spacing_has_passed():
    spacing = int(PEDAGOGY["retrieval"]["spacingTargets"])
    assert spacing == 2
    engine = LessonEngine(blueprint(targets=[
        _target("s1", "Not a race", document=False),
        _teaching("s2", "Thought groups"),
        _teaching("s3", "Stress the key words"),
    ]), clock=lambda: 0.0)
    # s1 ended with help on its target check: due again once two later targets have ended.
    engine.states["s1"] = TargetState(
        "s1", status="assisted", stage="done",
        checks=(CheckRecord("s1k", attempts=1, help=("elicit",), result="assisted"),),
        flags=("retrieve",), started_at=0.0, closed_at=0.0, decided_by="s1k",
    )
    beat = engine.opening()
    seen = [beat.target_id]
    turn = speak(engine, beat)
    while turn.next_beat is not None and turn.next_beat.kind == "teach":
        seen.append(turn.next_beat.target_id)
        turn = speak(engine, turn.next_beat)
    # Each target that only teaches is one turn: its chunks said in passing together.
    assert seen == ["s2", "s3"] and engine.target.id == "s1"
    retrieval = turn.next_beat if turn.next_beat is not None else engine.last_beat
    assert retrieval.kind == "check" and "CHECK s1k (explain)" in retrieval.card
    assert 'This comes back to "Not a race" from earlier' in retrieval.card
    assert retrieval.then.check_id == "s1k" and retrieval.then.retrieval_of == "Not a race"
    assert retrieval.then.purpose == "retrieval"
    speak(engine, retrieval)
    selected, turn = graded(engine, "correct")
    assert selected.policy.state.status == "mastered"
    assert selected.policy.state.retrievals == ("independent",)
    assert turn.next_beat.kind == "recap" and engine.states["s1"].status == "mastered"


def test_a_short_clock_carries_targets_over_and_the_recap_names_them():
    now = {"t": 0.0}
    seconds = PEDAGOGY["moveSeconds"]
    per_target = 2 * float(seconds["explain"]) + float(seconds["example"])
    # Room for two targets taught fully before the recap's reserve, not three.
    engine = LessonEngine(blueprint(targets=[
        _teaching("s1", "Not a race"), _teaching("s2", "Thought groups"),
        _teaching("s3", "Stress the key words"),
    ]), session_seconds=RESERVE + 2.5 * per_target, clock=lambda: now["t"])
    beat = engine.opening()
    for _ in range(10):
        # Each target here only teaches, so its moves are one turn: heard, they take
        # their time together.
        now["t"] += per_target
        turn = speak(engine, beat)
        if turn.next_beat is None or turn.next_beat.kind == "recap":
            break
        beat = turn.next_beat
    recap = turn.next_beat
    assert recap is not None and recap.kind == "recap"
    s3 = engine.states["s3"]
    assert s3.flagged("carried_over") and s3.status == "unseen"
    assert not any(engine.states[t].flagged("carried_over") for t in ("s1", "s2"))
    line = next(line for line in recap.card.splitlines() if "pick up next time" in line)
    assert "Stress the key words" in line and "Thought groups" not in line
    assert recap.board[0].lines == ["Not a race", "Thought groups"]


# -- the learner's choices for the target on the floor ------------------------------------


def test_teach_first_sets_the_entry_check_aside_and_teaches_the_target():
    engine = LessonEngine(_three(), policy=ENTRY)
    to_check(engine)
    assert engine.pending_check == "s1k"
    selected, turn = graded(engine, "uncertain", "can you teach me first",
                            intent="teach_first", speech="INTENT: teach_first\nSure.")
    assert selected.decision.action == "clarify" and engine.teach_first
    nxt = turn.next_beat
    assert nxt.kind == "teach" and nxt.policy.action == "explain" and nxt.policy.ref == "s1c1"
    state = engine.states["s1"]
    assert state.flagged("teach_first") and state.check("s1k").attempts == 0
    # Nothing is checked before it is taught: the chunk's check comes after its teaching,
    # and the target check set aside is asked at mastery, once the target is taught.
    until_check(engine, speak(engine, nxt))
    assert engine.pending_check == "s1c2k"
    assert engine.states["s1"].delivered == ("s1c1", "s1c2", "s1x1")
    selected, _turn = graded(engine, "correct")
    assert selected.then.check_id == "s1k" and selected.then.purpose == "mastery"


def test_move_on_skips_the_question_on_the_floor_and_it_never_comes_back():
    """TCY #8 (owner, 12 Nov 2026): "skip this" with a question open skips that question,
    never asked again, and the part goes on; with nothing open the part is put aside, and
    at the last one the end offer comes."""
    engine = LessonEngine(blueprint())
    to_check(engine)
    _selected, turn = graded(engine, "uncertain", "skip this", intent="move_on",
                             speech="INTENT: move_on\nSure.")
    s1 = engine.states["s1"]
    assert s1.check("s1c2k").result == "skipped" and s1.chunk("s1c2").status == "skipped"
    # The part goes on: its next asking, the document's mastery question.
    assert turn.next_beat.target_id == "s1" and engine.index == 0
    until_check(engine, speak(engine, turn.next_beat))
    assert engine.pending_check == "s1q1"
    # Moving on from the deciding question too: s1 ends skipped, never asked again.
    _selected, turn = graded(engine, "uncertain", "skip this one too", intent="move_on",
                             speech="INTENT: move_on\nSure.")
    s1 = engine.states["s1"]
    assert s1.status == "skipped" and s1.flagged("moved_on") and not s1.flagged("retrieve")
    assert turn.next_beat.target_id == "s2" and engine.index == 1
    asked = [record.check_id for record in s1.checks]
    assert sorted(asked) == ["s1c2k", "s1q1"]
    # At the last part, with a teaching turn on the floor and nothing open: the end offer.
    engine.stage = "teach"
    engine.floor_open = False
    engine.states["s2"] = replace(engine.states["s2"], check_id="")
    moved = engine._put_aside()
    assert moved.kind == "end_offer" and engine.stage == "offer"


def test_show_source_puts_the_cited_words_up_and_nothing_moves():
    engine = articles()
    to_check(engine)
    check = engine.pending_check
    before = {key: state.to_json() for key, state in engine.states.items()}
    selected, turn = graded(engine, "uncertain", "show me where it says that",
                            intent="show_source", speech="INTENT: show_source\nSure.")
    shown = turn.next_beat
    assert shown.kind == "show_source" and shown.waits
    # The blocks the open check's chunk is built from, in the document's own words.
    assert [item.id for item in shown.auto_reveal] == ["src-P2", "src-P3"]
    assert shown.auto_reveal[0].text.startswith("Use a before a consonant sound")
    speak(engine, shown, "It is up there. A or an: egg?")
    assert {key: state.to_json() for key, state in engine.states.items()} == before
    assert engine.floor_open and engine.pending_check == check
    # With no source held, there is nothing to show: the request moves nothing.
    plain = LessonEngine(BlueprintV3.model_validate(articles_plan()))
    to_check(plain)
    assert not plain.steers("show_source")


# -- what the cards carry -----------------------------------------------------------------


def test_the_gist_is_said_once_on_the_card_that_leaves_the_opening():
    engine = LessonEngine(blueprint())
    engine.open_with("Have you tried reading aloud before?")
    reading = engine.on_learner("A little, I read too fast.")
    assert reading.kind == "place" and reading.grades  # read privately first
    place = accept_assessment(engine, reading, NOTHING_CLAIMED)
    assert place.kind == "place" and "THE GIST" in place.card
    assert engine.blueprint.gist in place.card
    speak(engine, place, "INTENT: answer\nTONE: warm\nGot it. " + HANDS_OVER)
    assert engine.gist_said
    again = LessonEngine(blueprint())
    again.gist_said = True
    again.open_with("Have you tried reading aloud before?")
    reading = again.on_learner("Yes, once.")
    assert "THE GIST" not in accept_assessment(again, reading, NOTHING_CLAIMED).card


def test_a_targets_bridge_opens_its_first_move_only():
    engine = LessonEngine(blueprint())
    first = engine.opening()
    bridge = engine.blueprint.targets[0].bridge
    assert f"BRIDGE, from what they told you, in your own words: {bridge}" in first.card
    speak(engine, first)
    second, _turn = graded(engine, "correct")
    assert second.then is not None and second.then.check_id == "s1q1"
    assert bridge not in second.card and "BRIDGE" not in second.card


# -- checkpoint -------------------------------------------------------------------------


def _restored(engine: LessonEngine) -> LessonEngine:
    saved = json.loads(json.dumps(engine.snapshot()))
    other = LessonEngine(engine.blueprint)
    other.restore(saved)
    return other


def test_a_checkpoint_mid_target_restores_the_states_and_the_open_check():
    engine = LessonEngine(blueprint())
    to_check(engine)
    graded(engine, "incorrect", "I like pizza", reason="off_topic")  # rephrased: still open
    restored = _restored(engine)
    assert {k: s.to_json() for k, s in restored.states.items()} == {
        k: s.to_json() for k, s in engine.states.items()
    }
    assert (restored.index, restored.stage, restored.pending_check, restored.floor_open) == (
        engine.index, engine.stage, "s1c2k", True
    )
    assert restored.pending_question == engine.pending_question
    assert restored.open_check == engine.open_check
    assert restored.resume_beat() is None  # the floor is the learner's
    selected, _turn = graded(restored, "correct")
    assert selected.decision.result == "independent" and selected.then.check_id == "s1q1"


def test_a_checkpoint_keeps_the_plan_of_a_turn_not_yet_heard():
    engine = LessonEngine(blueprint())
    opening = engine.opening()  # emitted, not yet heard: it ends on the chunk's check
    restored = _restored(engine)
    assert restored.states["s1"].delivered == ()
    speak(restored, opening)
    speak(engine, opening)
    assert restored.pending_check == engine.pending_check == "s1c2k" and restored.floor_open
    assert restored.states["s1"].to_json() == engine.states["s1"].to_json()


def test_a_checkpoint_of_another_plan_shape_is_refused():
    engine = LessonEngine(blueprint())
    v1 = {**engine.snapshot(), "schemaVersion": 1, "part": 0, "outcomes": {}}
    with pytest.raises(ValueError, match="another plan shape"):
        LessonEngine(blueprint()).restore(v1)
    without = {key: value for key, value in engine.snapshot().items() if key != "schemaVersion"}
    with pytest.raises(ValueError):
        LessonEngine(blueprint()).restore(without)


# -- an accepted answer moves the target once its feedback is heard -----------------------


def test_an_accepted_answer_moves_the_target_only_once_its_feedback_is_heard():
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat = engine.on_learner("not how fast")
    selected = accept_assessment(engine, beat, judgment(engine, beat, "partial"))
    assert selected.attempt_recorded and engine.answer_open
    assert engine.states["s1"].remediation == ()
    assert engine.states["s1"].check("s1c2k").attempts == 0
    assert "s1c2k" not in engine.learning_evidence.questions
    speak(engine, selected, "Nearly. What is it, if not speed?")
    assert not engine.answer_open and engine.states["s1"].remediation == ("partial",)
    assert engine.states["s1"].check("s1c2k").attempts == 1
    assert engine.learning_evidence.questions["s1c2k"].attempts == 1


def test_words_before_the_feedback_is_heard_join_the_answer_and_the_state_does_not_move():
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat = engine.on_learner("speed")
    accept_assessment(engine, beat, judgment(engine, beat, "incorrect"))
    more = engine.on_learner("no wait, a steady pace")
    assert more.kind == "grade" and engine.pending_answer == "speed no wait, a steady pace"
    assert engine.states["s1"].check("s1c2k").attempts == 0
    assert engine.states["s1"].remediation == () and not engine.learning_evidence.questions
    selected = accept_assessment(engine, more, judgment(engine, more, "correct"))
    assert selected.assessment.evidence == "speed no wait, a steady pace"
    speak(engine, selected, "Yes: steady.")
    record = engine.learning_evidence.questions["s1c2k"]
    assert record.attempts == 1 and record.verdicts == ("correct",)


def test_a_question_over_the_feedback_keeps_the_decision_and_is_answered_first():
    # Integration's held decision: the decision on the answer stands with the move the
    # policy chose, and counts once its feedback is heard.
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat = engine.on_learner("not how fast")
    first = accept_assessment(engine, beat, judgment(engine, beat, "partial"))
    added = "wait, what does steady mean here?"
    more = engine.on_learner(added)
    assert engine.states["s1"].check("s1c2k").attempts == 0  # held, not counted
    selected = accept_assessment(
        engine, more, judgment(engine, more, "incorrect", intent="question"),
    )
    assert selected.decision == first.decision and selected.assessment.verdict == "partial"
    assert selected.policy is not None and selected.policy.state == first.policy.state
    assert f'THEY ALSO ASKED: "{added}". Their question comes first' in selected.card
    assert engine.pending_answer == "not how fast" and engine.answer_open
    assert engine.states["s1"].remediation == ()
    speak(engine, selected, "Steady means even. Nearly: what is it, if not speed?")
    assert engine.states["s1"].remediation == ("partial",)
    assert engine.learning_evidence.questions["s1c2k"].verdicts == ("partial",)


def test_more_of_the_answer_over_the_feedback_is_judged_whole_and_never_lower():
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat = engine.on_learner("a steady pace")
    accept_assessment(engine, beat, judgment(engine, beat, "correct"))
    more = engine.on_learner("and no restarts")
    lower = accept_assessment(engine, more, judgment(engine, more, "partial"))
    # Lower than the answer's start: the decision on the start stands.
    assert lower.assessment.verdict == "correct" and lower.decision.praise_allowed
    speak(engine, lower)
    assert engine.learning_evidence.questions["s1c2k"].verdicts == ("correct",)


def test_a_request_to_move_over_the_feedback_counts_the_answer_and_moves():
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat = engine.on_learner("not how fast")
    accept_assessment(engine, beat, judgment(engine, beat, "partial"))
    more = engine.on_learner("let's just move on")
    accept_assessment(engine, more, judgment(engine, more, "uncertain", intent="move_on"))
    # The answer stands and counts at once; the move is theirs.
    assert engine.states["s1"].remediation == ("partial",)
    assert engine.learning_evidence.questions["s1c2k"].attempts == 1
    assert not engine.answer_open


def test_a_question_holding_a_guess_is_answered_without_telling_them_they_are_right():
    # 3 Nov 2026 lab (MCQ, weak learner): asked whether negative marking takes marks away,
    # the tutor opened "Yes, that's exactly it" on a turn that may not praise.
    engine = LessonEngine(blueprint())
    to_check(engine)
    selected, _turn = graded(engine, "question", "is it that a wrong answer takes marks away?",
                             intent="question")
    assert selected.decision.action == "clarify" and not selected.decision.praise_allowed
    assert "never tell them they are right" in selected.card


# -- the lesson's record ------------------------------------------------------------------


def test_the_lesson_summary_says_what_each_reached_target_taught_and_how_it_went():
    engine = LessonEngine(blueprint())
    assert engine.lesson_summary() == {}
    to_check(engine)
    graded(engine, "correct", "a steady pace is what matters most")
    summary = engine.lesson_summary()
    assert set(summary) == {"s1"}
    text = summary["s1"]
    assert text.startswith('- "Not a race" (in_progress).')
    assert "Taught: Idea 1 of Not a race in plain words. Idea 2 of" in text
    assert "Examples shown: 1." in text
    # Each check as the learner heard it (the chunk's, written live), and the document's.
    assert ('Asked: "What do you think?": independent, 1 go(es). '
            'They said: "a steady pace is what matters most".') in text
    assert f'Asked: "{CHECK}": unassessed, 0 go(es).' in text


# -- the board and the words around it ----------------------------------------------------


def test_board_ids_reveal_once_only_from_the_beat_that_lists_them():
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    assert [item.id for item in beat.board] == ["s1b1", "s1b2"]
    turn = speak(engine, beat, "[[s1b1]] Speed is not it. [[s1b1]] [[s2b1]] Steady wins.")
    # The last sentence is the check as heard (it asks no question): its line goes up too.
    assert [item.id for item in turn.reveals] == ["s1b1", f"{ASK_TOKEN}1"]
    assert turn.rejected_tokens == ["s1b1", "s2b1"]


def test_a_single_bracket_board_id_is_revealed_not_spoken():
    from tutor_agent.lesson.turns import TokenNormaliser, normalise_tokens

    engine = LessonEngine(blueprint())
    turn = speak(engine, engine.opening(), "Here's the timing. [s1b1] A short text.")
    notes = [i.id for i in turn.reveals if not i.id.startswith(ASK_TOKEN)]
    assert notes == ["s1b1"] and "s1b1" not in turn.speech
    assert normalise_tokens("[[s1b1]] stays") == "[[s1b1]] stays"
    assert normalise_tokens("an ordinary [bracket] stays") == "an ordinary [bracket] stays"
    for pieces in (["one [s1", "b1] two"], ["one [[s1", "b1]] two"], ["one [", "[s1b1", "]] two"]):
        stream = TokenNormaliser()
        joined = "".join(stream.feed(p) for p in pieces) + stream.flush()
        assert joined == "one [[s1b1]] two", pieces


def test_the_tutor_writes_its_own_notes_as_written_and_only_an_identical_one_is_refused():
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    turn = speak(
        engine, beat,
        "[[note: Breathe at the commas, not the words]] Breathe at the commas. "
        "[[note: breathe at the commas, not the words]] again. "
        "[[note: Rivers shape the map]] Point one.",
    )
    texts = [item.text for item in turn.reveals if not item.id.startswith(ASK_TOKEN)]
    assert texts == ["Breathe at the commas, not the words", "Rivers shape the map"]
    assert all(item.id.startswith(("adhoc", ASK_TOKEN)) for item in turn.reveals)
    assert "[[" not in turn.speech and "Point one." in turn.speech
    long = "note: " + " ".join(["word"] * (int(LESSON["compile"]["maxBoardLineWords"]) + 1))
    assert engine.reveal(beat, long) is not None
    assert engine.reveal(beat, "note: Breathe at the commas, not the words") is None
    lesson_note = engine.blueprint.targets[0].chunks[0].points[0].board[0].text
    assert engine.reveal(beat, f"note: {lesson_note} for the ear") is not None


def test_the_tutors_own_notes_are_marked_only_for_emphasis():
    engine = LessonEngine(blueprint())
    turn = speak(
        engine, engine.opening(),
        "[[note: Chunks beat *single words*]] Chunks. [[note: Hold it as =blocks=]] Blocks.",
    )
    notes = {item.text: item for item in turn.reveals}
    assert not notes["Chunks beat single words"].circle
    assert notes["Hold it as blocks"].highlight == "blocks"
    assert "*" not in turn.speech and "=" not in turn.speech


def test_the_passage_a_read_aloud_check_uses_goes_on_the_board_whole_before_the_turn():
    passage = "My train leaves at six in the morning on Saturday."
    target = _target("s1", "Not a race", kind="perform", focus="performance")
    chunk = target["chunks"][-1]
    chunk["examples"] = [{"id": "s1x1", "kind": "passage", "text": passage, "cites": ["P1"],
                          "use": "Read it at one steady pace."}]
    chunk["check"] = check_intent(
        "s1c2k", "They read the line on the board at one steady pace.",
        "reads the line with no restarts", kind="perform", uses="s1x1",
    )
    engine = LessonEngine(plan_of([target, _target("s2", "Thought groups")]))
    # Taught first: s1c1 in passing, s1c2 taught, then its passage up and the check on it.
    example = engine.opening()
    assert example.then.check_id == "s1c2k" and example.then.question == ""
    assert example.then.why == "" and example.then.points
    # The learner reads it there; the tutor points to it, never reads it aloud. It goes up
    # as the tutor leads to it (its token), never at the turn's start.
    assert not example.auto_reveal
    assert [(item.id, item.text) for item in example.cases] == [("s1x1", passage)]
    assert "begin that sentence with [[s1x1]]" in example.card
    assert "never read it aloud" in example.card
    check_line = next(line.strip() for line in example.card.splitlines()
                      if line.strip().startswith("CHECK"))
    assert "on the case now on the board" in check_line


def test_a_case_a_later_check_works_on_goes_up_raw_and_that_check_finds_it_up():
    """Fix 1a of the first v3 trial's diagnosis: an instance a check works on is never
    talked through, even when it goes up turns before that check (the practice passage
    shown with its chunk, the target check asked on it at mastery). What to notice in it
    is the check's answer."""
    target = _target("s1", "Not a race", check=False, document=False)
    target["chunks"][0]["examples"] = target["chunks"][-1]["examples"]
    target["chunks"][-1]["examples"] = []
    target["targetCheck"]["uses"] = "s1x1"
    engine = LessonEngine(plan_of([target, _target("s2", "Thought groups")]))
    # Both chunks are brief: said in passing, with the passage up raw as s1c1's goes, and
    # the target check folds onto the same turn, on that passage.
    shown = engine.opening()
    assert shown.policy.action == "explain" and shown.then.raw and shown.waits
    assert [part.chunk_id for part in shown.then.briefs] == ["s1c1", "s1c2"]
    assert not shown.then.examples
    assert (f'THE CASE (a passage from the material): "{EXAMPLE}". It goes up on the board '
            "with the sentence that points them to it, said right before the question on it: "
            "begin that sentence with [[s1x1]], never say it is up there before that token, "
            "and ask the question on it in a sentence of its own after that one, which "
            "[[ask]] begins: whatever you say of the case comes before the mark, never "
            "after it, not even in your own words. A check works on it, so what is in it is "
            "theirs to find"
            ) in shown.card
    assert "never read it aloud" in shown.card
    assert "What to notice" not in shown.card and "Notice the flow." not in shown.card
    assert not shown.auto_reveal and [item.text for item in shown.cases] == [EXAMPLE]
    assert shown.then.check_id == "s1k" and shown.then.case.id == "s1x1"
    check_line = next(line.strip() for line in shown.card.splitlines()
                      if line.strip().startswith("CHECK"))
    assert "the case now on the board" in check_line


def test_an_example_no_check_uses_is_talked_through_with_what_to_notice():
    engine = LessonEngine(blueprint())
    example = engine.opening()
    assert [e.id for e in example.then.examples] == ["s1x1"] and not example.then.raw
    assert example.then.case is None  # s1c2k uses no instance
    assert (f'EXAMPLE (a passage from the material): "{EXAMPLE}". What to notice: Notice the '
            "flow. It goes up on the board with the sentence that points them to it: begin "
            "that sentence with [[s1x1]], and never say it is up there before that token."
            ) in example.card
    assert "theirs to find" not in example.card
    # Offered for its own token, never put up before the turn.
    assert [item.id for item in example.examples] == ["s1x1"] and not example.auto_reveal


def test_a_turn_that_forgets_its_question_is_not_asked_again_by_code():
    engine = LessonEngine(blueprint())
    turn = speak(engine, engine.opening(), "Notice how it flows.")
    assert turn.next_beat is None and engine.floor_open
    # The check opens as heard: the turn's last sentence, which the answer is judged by.
    assert engine.pending_question == "Notice how it flows."
    assert engine.open_check.check_id == "s1c2k"
    assert engine.open_check.question == "Notice how it flows."


def test_speaking_over_the_tutor_is_answered_and_the_move_is_picked_back_up():
    from tutor_agent.lesson.turns import finish_turn

    engine = LessonEngine(blueprint())
    finish_turn(engine, engine.opening(), "Here's why speed is not", interrupted=True)
    assert not engine.floor_open and engine.state.delivered == ()
    reply = engine.on_learner("sorry, what does fluency mean?")
    # The reply carries the move's board: its notes are said with it.
    assert reply.kind == "reply" and reply.listens
    assert [item.id for item in reply.board] == ["s1b1", "s1b2"] and "[[s1b1]]" in reply.card
    turn = speak(engine, reply, "INTENT: question\nIt means smooth flow. So, the idea?")
    # The move it picked back up was the whole turn: s1c1 in passing, s1c2 and its check.
    assert engine.state.delivered == ("s1c1", "s1c2", "s1x1")
    assert turn.next_beat is None and engine.floor_open and engine.pending_check == "s1c2k"


def test_silence_on_an_open_check_changes_nothing():
    engine = LessonEngine(blueprint(), clock=lambda: 0.0)
    to_check(engine)
    before = engine.snapshot()
    for _ in range(3):
        assert engine.on_silence() is None
    assert engine.snapshot() == before and engine.floor_open
    quiet = LessonEngine(blueprint())
    quiet.open_with("What do you already know about this?")
    assert quiet.on_silence() is None and quiet.stage == "opening" and quiet.floor_open


def test_praise_is_removed_from_feedback_that_is_not_correct():
    engine = LessonEngine(blueprint(), learner_name="Rakesh")
    to_check(engine)
    _beat, turn = answer(
        engine, "partial", "reading quickly helps the examiner",
        "Exactly, Rakesh. Think about restarts. What else?",
    )
    assert "Exactly" not in turn.speech and "Think about restarts." in turn.speech
    assert not turn.result.praise_allowed


# -- the lesson's end ---------------------------------------------------------------------


def test_the_recap_names_what_was_taught_and_ends_the_lesson():
    engine = LessonEngine(blueprint(targets=[
        _teaching("s1", "Not a race"), _teaching("s2", "Thought groups"),
    ]))
    turn = speak(engine, engine.opening())
    while turn.next_beat is not None and turn.next_beat.kind != "recap":
        turn = speak(engine, turn.next_beat)
    recap = turn.next_beat
    # The lesson reached its own end: the recap names the few things to take away and asks
    # what they will practise; the goodbye comes once they answer.
    assert recap.kind == "recap" and recap.waits and recap.target_id is None
    assert recap.board[0].lines == ["Not a race", "Thought groups"]
    assert "what they will practise first" in recap.card and "no goodbye" in recap.card
    assert "notes sheet holds the rest" in recap.card and "pick up next time" not in recap.card
    assert speak(engine, recap, "That's today. What will you practise first?").next_beat is None
    assert engine.finished and engine.closing_open
    closing = engine.on_learner("The pauses at commas.")
    assert closing.kind == "reply" and "wish them well with that practice" in closing.card
    assert speak(engine, closing, "Good luck with it.").next_beat is None
    assert engine.finished and not engine.closing_open


def test_with_only_the_recaps_time_left_the_lesson_wraps_up_once():
    now = {"t": 0.0}
    engine = LessonEngine(blueprint(), session_seconds=600, clock=lambda: now["t"])
    speak(engine, engine.opening())
    now["t"] = 600 - RESERVE + 1
    assert engine.wrap_due()
    wrapped = engine.wrap_up()
    assert wrapped.kind == "recap" and "Time is nearly up" in wrapped.card
    line = next(line for line in wrapped.card.splitlines() if "There was no time" in line)
    assert "Not a race" in line and "Thought groups" in line
    assert engine.states["s1"].flagged("carried_over")
    assert engine.stage == "recap" and engine.wrap_up() is None


def test_the_lessons_own_greeting_goodbye_and_terms():
    own = blueprint().model_copy(update={
        "opening": "Hey {name}! Read Aloud is where you turn text into smooth speech.",
        "closing": "That's a wrap, {name}! Your notes are ready to download.",
    })
    assert opening_line(own, "Veer").startswith("Hey Veer! Read Aloud")
    assert opening_line(own, "") == "Hey! Read Aloud is where you turn text into smooth speech."
    assert closing_line(own, "Veer") == "That's a wrap, Veer! Your notes are ready to download."
    hint = stt_context(blueprint())
    assert hint.startswith("PTE Read Aloud, Not a race, Thought groups")
    assert "Fluency = steady pace, not speed" in hint
    assert len(hint) <= SESSION["sarvam"]["sttPromptMaxChars"] and stt_context(None) == ""


def _ungraded() -> BlueprintV3:
    """One target that closes on the document's own question with no key found: it is
    asked ungraded."""
    target = _target("s1", "Not a race", check=False)
    target["documentQuestions"] = [document_question(
        "s1q1", "What do you notice about your own reading pace?", "", keyed=False,
    )]
    return blueprint(targets=[target, _target("s2", "Thought groups")])


def test_an_ungraded_answer_counts_only_when_its_turn_meets_it_as_an_answer():
    engine = LessonEngine(_ungraded(), learner_name="Asha")
    to_check(engine)
    assert engine.pending_check == "s1q1" and engine.states["s1"].check_id == "s1q1"
    # They asked something back: the turn answered it, and the question is still theirs.
    beat = engine.on_learner("what do you mean by pace?")
    assert beat.kind == "ack"
    speak(engine, beat, "INTENT: question\nPace is how fast you read. What do you notice?")
    assert engine.pending_check == "s1q1" and engine.states["s1"].check_id == "s1q1"
    # Their answer: met, and the lesson goes on from it; it is never evidence.
    beat = engine.on_learner("I read too fast when I am nervous")
    assert beat.kind == "ack"
    speak(engine, beat, "INTENT: answer\nThat is common. [[ask]] Next one?")
    record = engine.states["s1"].check("s1q1")
    assert record is not None and record.result == "answered" and record.attempts == 0
    assert engine.pending_check != "s1q1" and engine.states["s1"].status == "taught"


def _round_trip(engine: LessonEngine) -> None:
    restored = _restored(engine)
    assert {k: s.to_json() for k, s in restored.states.items()} == {
        k: s.to_json() for k, s in engine.states.items()
    }
    assert (restored.index, restored.stage, restored.pending_check, restored.floor_open) == (
        engine.index, engine.stage, engine.pending_check, engine.floor_open
    )


@pytest.mark.parametrize("verdicts", [
    ["correct"] * 12,
    ["incorrect", "partial", "correct"] * 6,
    ["correct", "blank", "correct", "correct", "blank", "incorrect", "correct"] * 3,
])
def test_every_reachable_state_survives_a_checkpoint(verdicts):
    # Review, 3 Nov: a saved state the policy's own check refused left the restored lesson
    # on a check its target no longer had open: every answer then failed with
    # LOST_THREAD_LINE. Every state a lesson reaches, mid-ladder included, restores whole.
    engine = LessonEngine(_staged())
    turn = speak(engine, engine.opening())
    laddered = False
    for verdict in verdicts:
        if engine.finished:
            break  # the recap is open for what they will practise: the lesson is over
        while not engine.floor_open and turn.next_beat is not None:
            turn = speak(engine, turn.next_beat)
            _round_trip(engine)
        if not engine.floor_open or engine.finished:
            break
        if verdict == "blank":
            _selected, turn = graded(engine, "incorrect", "I don't know", intent="dont_know",
                                     reason="non_answer")
        else:
            _selected, turn = graded(engine, verdict)
        laddered = laddered or any(
            check.help for state in engine.states.values() for check in state.checks
        )
        _round_trip(engine)
    # A walk with misses round-tripped states on the hint ladder.
    assert laddered == any(verdict != "correct" for verdict in verdicts)


def test_a_checkpoint_whose_target_state_cannot_be_restored_starts_afresh():
    engine = LessonEngine(blueprint())
    to_check(engine)
    saved = json.loads(json.dumps(engine.snapshot()))
    broken = json.loads(json.dumps(saved))
    target = next(t for t in broken["targets"]["targets"] if t["target_id"] == "s1")
    # A chunk passed with no unaided answer behind it: the state's own check refuses it.
    next(c for c in target["chunks"] if c["chunk_id"] == "s1c2")["status"] = "passed"
    with pytest.raises(ValueError, match="cannot all be restored"):
        LessonEngine(blueprint()).restore(broken)
    bumped = json.loads(json.dumps(saved))
    bumped["targets"]["policyVersion"] = "an.older.policy"
    with pytest.raises(ValueError, match="cannot all be restored"):
        LessonEngine(blueprint()).restore(bumped)
    missing = json.loads(json.dumps(saved))
    missing["targets"]["targets"] = [
        t for t in missing["targets"]["targets"] if t["target_id"] != "s1"
    ]
    with pytest.raises(ValueError, match="the target the lesson was on is missing"):
        LessonEngine(blueprint()).restore(missing)


def test_a_refused_checkpoint_leaves_the_engine_as_it_was():
    # Re-review N9, 3 Nov: _restore set the position, the states and the open question
    # before it found the task position wrong; the session then started "afresh" on that
    # half-restored engine. A malformed checkpoint raised a KeyError the session does not
    # catch.
    moved = LessonEngine(blueprint())
    to_check(moved)
    graded(moved, "correct")
    saved = json.loads(json.dumps(moved.snapshot()))
    engine = LessonEngine(blueprint(), clock=lambda: 100.0)
    before = engine.snapshot()
    wrong_task = {**saved, "stage": "task", "taskIndex": 7}
    with pytest.raises(ValueError, match="saved task position"):
        engine.restore(wrong_task)
    assert engine.snapshot() == before
    malformed = {key: value for key, value in saved.items() if key != "revealed"}
    with pytest.raises(ValueError, match="cannot be read"):
        engine.restore(malformed)
    assert engine.snapshot() == before
    engine.restore(saved)
    assert engine.pending_check == moved.pending_check and engine.index == moved.index
