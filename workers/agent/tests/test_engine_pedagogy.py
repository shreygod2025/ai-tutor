"""The lesson cursor follows accepted academic evidence, independently of the speaker.

The private assessment is accepted and frozen before the tutor speaks; what the speaking
model says (a VERDICT header, praise, a cut-off turn) neither grades nor moves anything,
and an attempt counts once, when its feedback has been heard.
"""

from __future__ import annotations

import json

import pytest

from support import CRITERION, EXPECTED, QUESTION, judgment, start
from support import past_tense_plan as plan
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.response import WAIT, accept_assessment
from tutor_agent.lesson.turns import finish_turn

#: The document's own question the past-tense target closes on, keyed: its deciding check.
ITEM = "past-check"


def accepted(engine: LessonEngine, verdict: str, said: str = "He went yesterday.", *,
             intent: str = "answer", reason: str = "") -> Beat:
    """The learner's answer to the open check, privately assessed as ``verdict``."""
    beat = engine.on_learner(said)
    return accept_assessment(
        engine, beat, judgment(engine, beat, verdict, intent=intent, reason=reason),
    )


def _partial(text: str) -> str:
    return json.dumps({
        "verdict": "partial", "reason": "missing", "metCriteria": [],
        "missingCriteria": [CRITERION], "misconception": "", "intent": "answer",
        "evidence": text,
    })


def test_a_spoken_verdict_cannot_override_the_accepted_assessment() -> None:
    engine = LessonEngine(plan())
    start(engine)
    beat = accepted(engine, "incorrect", "He goed yesterday.")
    assert beat.decision.action == "correct"
    result, _ = engine.after_tutor(beat, "INTENT: next\nVERDICT: correct\nIt is went.")
    assert result.verdict == "incorrect" and not result.praise_allowed
    assert engine.states["past"].check(ITEM).attempts == 1
    assert engine.states["past"].check(ITEM).result == "shown"
    assert engine.states["past"].status == "shown"


def test_an_unsure_reading_spends_nothing_and_keeps_the_question_open() -> None:
    engine = LessonEngine(plan())
    start(engine)
    beat = accepted(engine, "uncertain", "He... I mean...", reason="uncertain")
    assert beat.decision.action == "clarify" and not beat.decision.counts_attempt
    assert engine.stops_at_question(beat, "uncertain")
    assert engine.decide("correct", beat) == "question"
    result, _ = engine.after_tutor(beat, "Could you tell me the verb you would use?")
    assert result.verdict == "uncertain" and not result.praise_allowed
    assert engine.states["past"].check(ITEM).attempts == 0
    assert engine.stage == "ask" and engine.floor_open


def test_many_clarification_questions_do_not_turn_into_incorrect_answers() -> None:
    engine = LessonEngine(plan())
    start(engine)
    for _ in range(3):
        beat = accepted(engine, "question", "What does yesterday mean?", intent="question",
                        reason="question")
        assert beat.decision.action == "clarify"
        engine.after_tutor(beat, "Yesterday means a day in the past. Which verb is past?")
    assert engine.states["past"].check(ITEM).attempts == 0
    assert engine.states["past"].remediation == ()
    assert engine.stage == "ask" and ITEM not in engine.learning_evidence.questions


def test_a_later_closing_success_keeps_the_earlier_answer_completed() -> None:
    engine = LessonEngine(plan(quiz=True))
    start(engine)
    assert engine.pending_check == "past-word"
    completed = accept_assessment(engine, engine.on_learner("He"), _partial("He"))
    assert completed.decision.action == "complete" and completed.then.check_id == ITEM
    engine.after_tutor(completed, "Yes, and also yesterday is the time word. Which past "
                                  "verb fits?")
    assert engine.pending_check == ITEM
    closing = accepted(engine, "correct")
    engine.after_tutor(closing, "You used went for the past.")
    assert closing.policy.state.status == "mastered"
    assert engine.learning_evidence.questions["past-word"].result == "assisted"
    assert engine.learning_evidence.questions[ITEM].result == "independent"


def test_an_early_success_cannot_replace_the_targets_mastery_check() -> None:
    engine = LessonEngine(plan(steps=True))
    start(engine)
    assert engine.pending_check == "past-guided"  # the first chunk's check, written live
    beat = accepted(engine, "correct", "The past")
    # Right first time is unaided (REDESIGN 3.6), and it passes only its chunk.
    assert beat.decision.result == "independent"
    engine.after_tutor(beat, f"Use a past verb. [[ask]] {QUESTION}")
    assert engine.states["past"].chunk("first").status == "passed"
    assert engine.pending_check == ITEM and engine.pending_question == QUESTION
    assert engine.states["past"].status == "in_progress"


def test_an_unaided_answer_right_first_time_is_independent_and_never_assisted() -> None:
    engine = LessonEngine(plan())
    start(engine)
    beat = accepted(engine, "correct")
    engine.after_tutor(beat, "Went refers to the past.")
    assert beat.decision.result == "independent"
    assert not engine.learning_evidence.questions[ITEM].assisted


def test_an_interrupted_assessment_does_not_commit_attempts_or_evidence() -> None:
    engine = LessonEngine(plan())
    start(engine)
    engine.after_tutor(accepted(engine, "correct"), "Went", interrupted=True)
    assert not engine.learning_evidence.questions
    assert engine.states["past"].check(ITEM).attempts == 0
    assert engine.answer_open and engine.floor_open


def test_a_fragment_on_an_open_question_waits_like_silence() -> None:
    # Live, 18 Oct 2026: "I" and "Okay." were read as INTENT more, and the whole question
    # was asked again twice. A fragment means wait: no turn, the question open. A remark
    # gets the model's brief reply, and the question stays open the same way.
    engine = LessonEngine(plan())
    start(engine)
    for fragment, intent in (("I", "more"), ("Okay.", "chat")):
        attempt = engine.on_learner(fragment)
        read = accept_assessment(engine, attempt, json.dumps({
            "verdict": "uncertain", "reason": "non_answer", "metCriteria": [],
            "missingCriteria": [], "misconception": "", "intent": intent, "evidence": "",
        }))
        if intent == "more":
            assert read.kind == WAIT and read.card == ""
        else:
            assert read.kind != WAIT and read.decision.action == "clarify"
            finish_turn(engine, read, "INTENT: chat\n<speech>Sure.</speech>")
        assert engine.floor_open and engine.pending_question == QUESTION
        assert engine.states["past"].check(ITEM).attempts == 0
        assert not engine.learning_evidence.questions


def test_a_partial_answer_is_completed_once_and_never_asked_again() -> None:
    engine = LessonEngine(plan())
    start(engine)
    first = accept_assessment(engine, engine.on_learner("He go yesterday."), _partial("go"))
    assert first.decision.action == "complete" and first.attempt_recorded
    assert first.decision.result == "assisted" and not first.decision.praise_allowed
    # The decision is frozen when the verdict lands; the go counts once it is heard.
    assert engine.answer_open and ITEM not in engine.learning_evidence.questions
    # The card completes what is missing, never asks for it, never the question again.
    assert [line for line in first.card.splitlines() if QUESTION in line] == [
        f'YOU ASKED: "{QUESTION}"'
    ]
    assert "and also" in first.card and "never put the question again" in first.card
    finish_turn(engine, first, "Yes, and also the verb: he went yesterday. [[answered]]")
    record = engine.learning_evidence.questions[ITEM]
    assert record.attempts == 1 and record.result == "assisted" and record.assisted
    assert engine.states["past"].check(ITEM).asked == 1
    assert first.policy.state.status == "assisted" and engine.pending_check != ITEM


def test_a_completing_turn_interrupted_mid_speech_still_counts_the_attempt() -> None:
    engine = LessonEngine(plan())
    start(engine)
    completing = accept_assessment(engine, engine.on_learner("He go yesterday."),
                                   _partial("go"))
    assert completing.decision.action == "complete"
    engine.feedback_delivered(completing, assistance=True)  # the help reached them
    finish_turn(engine, completing, "Yes, and also the verb in the", interrupted=True)
    assert engine.states["past"].check(ITEM).attempts == 1
    assert engine.learning_evidence.questions[ITEM].attempts == 1
    assert engine.learning_evidence.has_assistance(ITEM)


def test_interrupted_support_with_no_audible_words_does_not_mark_assistance() -> None:
    engine = LessonEngine(plan())
    start(engine)
    hint = accepted(engine, "incorrect", "He goed yesterday.")
    engine.after_tutor(hint, "[[ask]]", interrupted=True)
    assert not engine.learning_evidence.has_assistance(ITEM)


def test_putting_the_question_again_does_not_consume_attempts() -> None:
    engine = LessonEngine(plan())
    start(engine)
    before = engine.snapshot()
    for _ in range(2):
        beat = engine.resume_question()
        assert beat is not None and beat.kind == "ask"
        engine.after_tutor(beat, f"[[ask]] {QUESTION}")
    after = engine.snapshot()
    for name in ("targets", "learningEvidence"):
        assert after[name] == before[name]


def test_question_evidence_and_assistance_survive_engine_recovery() -> None:
    engine = LessonEngine(plan())
    start(engine)
    engine.after_tutor(accepted(engine, "incorrect", "He goed yesterday."),
                       "Not quite: it is went. [[answered]]")
    saved = json.loads(json.dumps(engine.snapshot()))
    restored = LessonEngine(engine.blueprint)
    restored.restore(saved)
    assert restored.learning_evidence.snapshot() == engine.learning_evidence.snapshot()
    assert restored.states["past"].to_json() == engine.states["past"].to_json()
    assert restored.states["past"].status == "shown"
    assert restored.learning_evidence.questions[ITEM].result == "shown"


def test_a_key_with_no_criteria_is_judged_against_its_approved_answer() -> None:
    document = plan().model_dump(by_alias=True)
    document["targets"][0]["documentQuestions"][-1]["key"]["criteria"] = []
    engine = LessonEngine(BlueprintV3.model_validate(document))
    start(engine)
    beat = engine.on_learner("He went yesterday")
    assert engine.assessment_context(beat)["criteria"] == (EXPECTED,)


def test_a_checkpoint_from_another_policy_version_restores_no_target_evidence() -> None:
    # Its states cannot vouch for evidence under these rules, and a lesson restored without
    # them would sit on a check its target no longer has open: it is refused, and the
    # lesson starts afresh (review, 3 Nov).
    engine = LessonEngine(plan())
    start(engine)
    engine.after_tutor(accepted(engine, "correct"), "You used the past tense.")
    saved = json.loads(json.dumps(engine.snapshot()))
    saved["targets"]["policyVersion"] = "another.policy"
    with pytest.raises(ValueError, match="cannot all be restored"):
        LessonEngine(engine.blueprint).restore(saved)
    # A saved state that claims mastery with no unaided answer behind it is refused whole.
    forged = json.loads(json.dumps(engine.snapshot()))
    forged["targets"]["targets"][0].update(status="mastered", checks=[], decided_by="")
    forged.pop("learningEvidence")
    with pytest.raises(ValueError, match="cannot all be restored"):
        LessonEngine(engine.blueprint).restore(forged)
