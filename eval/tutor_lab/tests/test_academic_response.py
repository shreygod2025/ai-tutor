"""Exercise accepted academic decisions through the actual worker and lab turn boundary."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import repair_card
from tutor_agent.lesson.turns import agent_instructions, finish_turn
from tutor_agent.limits import LESSON

from eval.tutor_lab.lesson import run_lesson
from eval.tutor_lab.response import decision_drift, generate_turn, position
from eval.tutor_lab.tests.support import (
    CRITERION,
    QUESTION,
    READING,
    ScriptedModel,
    assessment,
    attempts,
    blueprint,
    chunk,
    past_target,
    plan_of,
)


def ready() -> LessonEngine:
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    finish_turn(engine, beat, f"Today we use go. Yesterday we use went. [[ask]] {QUESTION}")
    assert engine.floor_open
    return engine


def response(engine: LessonEngine, answer: str, *texts: str):
    beat = engine.on_learner(answer)
    model = ScriptedModel(*texts)
    generated = asyncio.run(generate_turn(
        engine, beat,
        [("system", "Tutor instructions"), ("user", answer), ("system", beat.card)], model,
    ))
    finished = finish_turn(engine, generated.beat, generated.generation.text, decoded=True)
    return generated, finished, model


def test_a_renderer_cannot_overwrite_the_accepted_assessment_or_advance_on_a_rephrase(
) -> None:
    engine = ready()
    generated, finished, model = response(
        engine, "He go yesterday.", assessment("incorrect", reason="off_topic"),
        "INTENT: answer\nVERDICT: correct\n<praise>Perfect.</praise>"
        f"<speech>Think about the past form.</speech><speech>[[ask]] {QUESTION}</speech>",
    )
    assert generated.beat.assessment.verdict == "incorrect"
    assert generated.beat.decision.action == "rephrase"
    assert finished.result.verdict == "incorrect"
    assert not finished.result.praise_allowed
    assert "Perfect" not in finished.speech
    assert engine.stage == "ask" and engine.pending_check == "s1q1" and engine.floor_open
    assert decision_drift(generated, engine, finished) == []
    assert len(model.messages) == 2
    assert "ASSESS THE CURRENT RESPONSE" in model.messages[0][-1][1]
    assert model.messages[1][-1][1] == generated.beat.card
    assert assessment("incorrect", reason="off_topic") not in str(model.messages[1])


def test_a_renderer_cannot_overwrite_a_correction_and_the_lesson_goes_on() -> None:
    """A miss is met once (TCY #7): the correction is the accepted action whatever the
    renderer writes, its praise is dropped, and the question is never put again."""
    engine = ready()
    generated, finished, _model = response(
        engine, "He go yesterday.", assessment("incorrect"),
        "INTENT: answer\nVERDICT: correct\n<praise>Perfect.</praise>"
        "<speech>It is went: he went yesterday. [[answered]]</speech>",
    )
    assert generated.beat.decision.action == "correct"
    assert finished.result.verdict == "incorrect" and not finished.result.praise_allowed
    assert "Perfect" not in finished.speech
    assert engine.pending_check != "s1q1" and engine.states["s1"].status == "shown"
    assert decision_drift(generated, engine, finished) == []


def test_two_phase_latency_and_tokens_include_the_private_assessment() -> None:
    engine = ready()
    generated, _, _ = response(
        engine, "He go yesterday.", assessment("incorrect"),
        f"<speech>Think about the past form.</speech><speech>[[ask]] {QUESTION}</speech>",
    )
    assert generated.generation.prompt_tokens == 20
    assert generated.generation.cached_tokens == 8
    assert generated.generation.completion_tokens == 6
    assert generated.generation.cache_written_tokens == 4
    assert generated.generation.seconds == pytest.approx(0.6)
    assert generated.generation.ttft == pytest.approx(0.4)
    assert generated.generation.first_sentence == pytest.approx(0.5)


def test_assistance_and_question_evidence_survive_snapshot_recovery() -> None:
    engine = ready()
    response(
        engine, "He go yesterday.", assessment("incorrect"),
        "<speech>It is went: he went yesterday. [[answered]]</speech>",
    )
    record = engine.learning_evidence.questions["s1q1"]
    assert record.result == "shown" and record.assisted and record.attempts == 1
    saved = engine.snapshot()
    restored = LessonEngine(blueprint())
    restored.restore(saved)
    assert restored.learning_evidence.questions["s1q1"] == record
    assert restored.states["s1"].status == "shown"
    assert restored.states["s1"].check("s1q1").result == "shown"
    assert "shown" in str(restored.snapshot())


def test_invalid_assessment_requests_clarification_without_an_academic_miss() -> None:
    engine = ready()
    generated, finished, _ = response(
        engine, "unreliably heard response", "This answer seems right.",
        f"<speech>Please say your sentence once more.</speech><speech>[[ask]] {QUESTION}</speech>",
    )
    assert generated.beat.assessment.verdict == "uncertain"
    assert generated.beat.decision.action == "clarify"
    assert not generated.beat.decision.counts_attempt
    assert not finished.result.praise_allowed
    assert attempts(engine) == 0
    assert engine.stage == "ask" and engine.floor_open
    assert decision_drift(generated, engine, finished) == []


def test_a_teaching_turn_needs_only_the_rendering_call() -> None:
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    model = ScriptedModel(
        f"<speech>Go changes to went for yesterday.</speech><speech>[[ask]] {QUESTION}</speech>"
    )
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    assert len(generated.calls) == 1 and len(model.messages) == 1
    assert generated.beat.assessment is None
    assert generated.generation.seconds == pytest.approx(0.3)


def test_the_whole_lesson_harness_uses_the_production_academic_boundary() -> None:
    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("correct"),
        "<speech>You used went to express past time.</speech>",
        "<speech>You demonstrated the past form independently today.</speech>",
    )
    learner = ScriptedModel()  # scripts supply every learner turn; no provider is constructed
    scenario = {"maxTurns": 5, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "check", "say": "He went yesterday."},
    ]}
    result = asyncio.run(run_lesson(
        blueprint(), scenario, learner_name="", tutor_model=tutor, learner_model=learner,
    ))
    assert result["finished"]
    graded = next(turn for turn in result["turns"] if turn["beat"] == "grade")
    assert graded["assessment"]["met_criteria"] == (CRITERION,)
    assert graded["decision"]["action"] == "advance"
    assert graded["modelCalls"] == 2 and graded["decisionDrift"] == []
    assert result["targets"]["s1"]["status"] == "mastered"
    assert result["targetsReached"] == ["s1"]
    assert result["snapshot"] and result["memory"]["exchanges"]
    assert not learner.messages


def test_the_simulated_learner_answers_the_question_on_the_floor() -> None:
    """After a hint that ends on a personal follow-up, the floor is that question, not the
    lesson's: the simulated learner is asked it, and the exchange is recorded against it."""
    followup = "Have you used went in a sentence before?"
    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("incorrect"),
        f"<speech>Think about the past form.</speech>"
        f"<speech>{followup} [[followup: {followup}]]</speech>",
        f"INTENT: answer\n<speech>Good to hear.</speech><speech>[[ask]] {QUESTION}</speech>",
    )
    learner = ScriptedModel("Yes, in class last week.", "He went yesterday.")
    scenario = {"maxTurns": 3, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "check", "say": "He go yesterday."},
    ]}
    result = asyncio.run(run_lesson(
        blueprint(), scenario, learner_name="", tutor_model=tutor, learner_model=learner,
    ))
    asked = learner.messages[0][-1][1]
    assert asked.endswith(followup) and not asked.endswith(QUESTION)
    assert "Yes, in class last week." in [entry.get("said") for entry in result["learner"]]
    assert followup in [exchange["asked"] for exchange in result["memory"]["exchanges"]]


def test_a_learner_who_never_speaks_leaves_the_harness_waiting_on_the_opening_question() -> None:
    """Silence proceeds nothing: the greeting's question is asked and the tutor stops.
    No turn is generated, no model is called, and the run says so (``waiting``), which
    the academic gates accept as the rule rather than an unfinished lesson."""
    from eval.tutor_lab.lesson import academic_failures, score

    tutor = ScriptedModel()  # never called: nothing is said into the silence
    result = asyncio.run(run_lesson(
        blueprint(), {"silent": True, "maxTurns": 5, "script": []},
        learner_name="", tutor_model=tutor, learner_model=ScriptedModel(),
    ))
    assert result["turns"] == [] and tutor.messages == []
    assert result["waiting"] and not result["finished"]
    assert result["learner"] == [{"turn": 0, "moment": "opening", "silent": True}]
    assert result["snapshot"]["stage"] == "opening"
    scored = score(result, blueprint(), "")
    assert scored["lesson"]["waiting"]
    assert "lessonUnfinished" not in academic_failures(scored)
    # Nothing reached: no section covered and no item asked.
    taught = sum(1 for s in blueprint().sections if not s.skipped)
    assert scored["lesson"]["sectionsCovered"] == f"0/{taught}"
    assert scored["lesson"]["checksAskedPerTarget"] == {}


def test_one_quiet_moment_is_waited_through_and_the_next_words_answer_the_same_question() -> None:
    """A scripted silence on the check: the engine returns no beat and nothing is spoken;
    the learner's next words are graded against the question that stayed open."""
    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("correct"),
        "<speech>You used went to express past time.</speech>",
        "<speech>You demonstrated the past form independently today.</speech>",
    )
    scenario = {"maxTurns": 5, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "check", "silence": True},
        {"when": "check", "say": "He went yesterday."},
    ]}
    result = asyncio.run(run_lesson(
        blueprint(), scenario, learner_name="", tutor_model=tutor, learner_model=ScriptedModel(),
    ))
    assert result["finished"] and not result["waiting"]
    kinds = [turn["beat"] for turn in result["turns"]]
    assert "reask" not in kinds and "presence" not in kinds
    moments = [(e["moment"], e.get("silent", False), e.get("afterSilence", False))
               for e in result["learner"]]
    assert moments == [("opening", False, False), ("ask", True, False), ("ask", False, True)]
    graded = next(turn for turn in result["turns"] if turn["beat"] == "grade")
    assert graded["decision"]["action"] == "advance"
    assert result["targets"]["s1"]["status"] == "mastered"


def test_the_learner_answers_the_personal_follow_up_on_the_floor_not_the_lesson_question():
    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("incorrect", reason="off_topic"),
        "<speech>Think about yesterday. Where did you go yesterday? "
        "[[followup: Where did you go yesterday?]]</speech>",
    )
    scenario = {"maxTurns": 2, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "check", "say": "He go yesterday."},
        {"when": "check", "say": "To the market."},
    ]}
    result = asyncio.run(run_lesson(
        blueprint(), scenario, learner_name="", tutor_model=tutor, learner_model=ScriptedModel(),
    ))
    asked = [entry["asked"] for entry in result["learner"]]
    assert asked[1:] == [QUESTION, "Where did you go yesterday?"]
    assert result["unusedScript"] == []


def test_a_probe_whose_moment_never_comes_fails_the_run_instead_of_passing_unchecked():
    from eval.tutor_lab.lesson import probes

    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("correct"),
        "<speech>You used went to express past time.</speech>",
        "<speech>You demonstrated the past form independently today.</speech>",
    )
    never = {"when": "assess", "say": "I know this part.", "probe": "intent:answer"}
    scenario = {"maxTurns": 5, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "check", "say": "He went yesterday."},
        never,
    ]}
    result = asyncio.run(run_lesson(
        blueprint(), scenario, learner_name="", tutor_model=tutor, learner_model=ScriptedModel(),
    ))
    assert result["finished"] and result["unusedScript"] == [never]
    checked = probes(result, "")
    assert checked["unfired"] == ["intent:answer"]
    assert checked["failed"] == ["intent:answer:unfired"]


@pytest.mark.parametrize("entry", [False, True])
def test_uncertainty_on_a_mastery_or_entry_answer_cannot_teach_or_reveal_ahead(
    entry: bool,
) -> None:
    """The target check is asked at entry, before the target is taught, the document's
    question at mastery, after it: an answer the assessor cannot read is clarified on the
    same check, and the turn can neither move the lesson nor write the next target's
    note."""
    first = past_target()
    if entry:
        first["targetCheck"] = {
            "id": "s1k", "intent": "They put a sentence about today into the past.",
            "kind": "apply", "criteria": [{"id": "s1k.1", "says": CRITERION, "cites": ["P1"]}],
        }
        first["documentQuestions"][0]["prompt"] = "Change 'She goes today' to describe yesterday."
    second = past_target("s2", "Next target", chunks=[chunk(
        "s2c1", "The next target waits.",
        board=[{"id": "s2c1b1", "kind": "note", "text": "The next target waits"}],
    )])
    second["documentQuestions"][0]["prompt"] = "Change 'They go today' to describe yesterday."
    engine = LessonEngine(plan_of([first, second]))
    # The target check is asked first only of a learner who said they know the target.
    engine.claimed = ["s1"] if entry else []
    beat = engine.opening()
    finish_turn(engine, beat, f"Let us check it. [[ask]] {QUESTION}")
    assert engine.pending_check == ("s1k" if entry else "s1q1") and engine.floor_open
    assert engine.states["s1"].stage == ("entry" if entry else "mastery")
    origin = (position(engine), attempts(engine))
    generated, finished, _ = response(
        engine, "unreliably heard response", "not JSON",
        f"<speech>Please clarify your meaning.</speech><speech>[[ask]] {QUESTION}</speech>"
        "<speech>[[s2c1b1]] The next target waits.</speech><speech>What comes next?</speech>",
    )
    assert generated.beat.decision.action == "clarify"
    assert (position(engine), attempts(engine)) == origin
    assert QUESTION in finished.speech
    # The words are the model's: code no longer cuts a clarifying turn at its question
    # (14 Oct 2026). What it may not do is move the lesson or reveal the next target's note.
    assert "s2c1b1" not in {item.id for item in finished.reveals}
    assert decision_drift(generated, engine, finished) == []


@pytest.mark.parametrize("said", ["मैं कल गया था", "I went in 2020."])
def test_private_assessment_preserves_literal_evidence_without_voice_normalization(
    said: str,
) -> None:
    engine = ready()
    beat = engine.on_learner(said)
    proposed = json.loads(assessment("correct"))
    proposed["evidence"] = said
    voice_system = agent_instructions(engine.blueprint, "")
    model = ScriptedModel(
        json.dumps(proposed, ensure_ascii=False), "<speech>You described the past.</speech>"
    )
    generated = asyncio.run(generate_turn(engine, beat, [
        ("system", voice_system), ("user", said), ("system", beat.card),
    ], model))
    private = model.messages[0]
    assert ("system", voice_system) not in private
    assert ("user", said) in private
    assert "ALWAYS LATIN LETTERS" not in str(private)
    assert generated.beat.assessment.evidence == said
    assert ("system", voice_system) in model.messages[1]


def test_labelled_teaching_preserves_grammar_terms_and_blocks_the_praise_channel():
    engine = ready()
    generated, finished, _ = response(
        engine, "He go yesterday.", assessment("incorrect"),
        "<praise>Exactly right.</praise>"
        "<speech>[[note: The present perfect]] The present perfect is the tense here.</speech>"
        "<speech>Perfect.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
    )
    assert "Exactly right" not in generated.generation.text
    assert "The present perfect is the tense here." in finished.speech
    assert "Perfect." in finished.speech  # the labelled grammar term is never phrase-filtered
    assert "<speech>" not in generated.generation.text


def test_partial_answer_completeness_evaluation_is_gated_without_reclassifying_words():
    engine = ready()
    generated, finished, model = response(
        engine, "He go yesterday.", assessment("partial"),
        "TONE: encourage\n<praise>That's the full method.</praise>"
        "<speech>The sentence still needs the past-time form.</speech>"
        "<speech>Yes, it is about yesterday, and also: he went yesterday. [[answered]]</speech>",
    )
    card = model.messages[-1][-1][1]
    system = agent_instructions(engine.blueprint, "")
    # The card withholds praise; the system message says once what that means: never call
    # the answer right or complete, and what they got is named plainly in speech, with a
    # few of their words. Only congratulation is gated (TCY item 15).
    assert "praise not allowed" in card.splitlines()[0]
    assert ("When a card says praise not allowed: Never call their answer or method right, "
            "complete or mastered") in system
    assert "you may name that part plainly in speech, with a few of their words" in system
    assert "Confirm plainly the part they got, with a few of their words" in card
    assert generated.beat.assessment.verdict == finished.result.verdict == "partial"
    assert generated.beat.decision.action == "complete" and not finished.result.praise_allowed
    assert "full method" not in finished.speech
    # Semantics remain the model's responsibility; no English phrase matcher removes speech.
    assert "The sentence still needs the past-time form." in finished.speech
    assert "and also: he went yesterday." in finished.speech
    # What it missed is given ("and also"), once, and the question is never put again.
    assert f"MISSING: {CRITERION}" in generated.beat.card
    assert "('and also ...')" in generated.beat.card
    assert "never put the question again" in generated.beat.card
    assert ("Right after the sentence that gives it, write [[answered]] inside that "
            "same speech span") in generated.beat.card
    assert engine.pending_check != "s1q1" and engine.states["s1"].status == "assisted"
    private = model.messages[0][-1][1]
    assert "The full key may explain more than the question requests" in private
    # 20 Oct 2026 lab: a correct "which one and why" answer was marked partial for a
    # comparison the question never asked. The rule is general and governs the partition.
    assert "asks for more than the question did (a comparison, a second case" in private
    assert "partition every criterion between those arrays, read against the question" in private


@pytest.mark.parametrize("verdict,reason,action", [
    ("incorrect", "", "correct"), ("partial", "", "complete"),
    ("incorrect", "off_topic", "rephrase"), ("uncertain", "", "clarify"),
])
def test_the_final_selected_card_owns_its_scope_without_generic_teaching_branches(
    verdict, reason, action,
):
    from tutor_agent.lesson.prompts import standing_rules

    engine = ready()
    generated, _finished, model = response(
        engine, "He go yesterday.", assessment(verdict, reason),
        "<speech>[[ask: Which time?]] Which time do you mean? [[answered]]</speech>",
    )
    final_card = model.messages[-1][-1][1]
    assert final_card == generated.beat.card and generated.beat.decision.action == action
    # The selected action owns the card: code chose it, the model only expresses it.
    assert "Code assessed their answer and chose this. Express it only" in final_card
    # No generic teaching branch rides along: not the lesson's parts, the board habit or
    # the example rule. The standing rules, the expression protocol among them, are the
    # system message's, said once (REDESIGN 5.1).
    assert "If what they said is about a part still ahead" not in final_card
    assert "the board fills up as you talk" not in final_card
    rules = [line[2:] for line in standing_rules().splitlines() if line.startswith("- ")]
    assert rules and not any(rule in final_card for rule in rules)
    assert "EXPRESSION PROTOCOL" not in final_card
    assert "EXPRESSION PROTOCOL" in agent_instructions(engine.blueprint, "")
    if action == "rephrase":
        # The question is already up: the turn that puts it again points at it and never
        # writes it again (TCY: "the same question written two or three times").
        assert ("point them to the question on the board, the document's own, and put it "
                "again EXACTLY as written") in final_card
        assert "in fresh words" not in final_card


def test_final_correction_card_keeps_the_answer_receipt_before_the_speech_closer():
    engine = ready()
    generated, finished, _ = response(
        engine, "He go yesterday.", assessment("incorrect"),
        "<speech>He went yesterday. [[answered]]</speech>",
    )
    # The first miss is met with the document's answer (TCY #7), on a line of its own as
    # the document writes it (no second full stop), and its receipt goes inside the speech
    # span that gives it.
    assert "the right answer (THE DOCUMENT'S ANSWER, else" in generated.beat.card
    assert "THE DOCUMENT'S ANSWER: He went yesterday." in generated.beat.card.splitlines()
    assert "yesterday.." not in generated.beat.card
    assert ("Right after the sentence that gives the answer, write [[answered]] inside that "
            "same speech span") in generated.beat.card
    assert generated.beat.decision.action == "correct" and "went" in finished.speech
    record = engine.learning_evidence.questions[generated.beat.question_id]
    assert record.attempts == 1 and record.result == "shown"


@pytest.mark.parametrize("invalid", [
    "Unlabelled teaching.",
    "<speech>Teaching without a closer.",
    "<praise>Exactly right.</praise>",
])
def test_expression_repair_reuses_one_assessment_and_meters_every_call(invalid):
    engine = ready()
    generated, finished, model = response(
        engine, "He go yesterday.", assessment("incorrect", reason="off_topic"), invalid,
        f"<speech>Think about yesterday.</speech><speech>[[ask]] {QUESTION}</speech>",
    )
    assert len(generated.calls) == len(model.messages) == 3
    assert sum("ASSESS THE CURRENT RESPONSE" in str(m) for m in model.messages) == 1
    # The repair is the live session's: the same context, the card replaced by its repair.
    assert model.messages[2] == [
        *model.messages[1][:-1], ("system", repair_card(generated.beat.card)),
    ]
    assert generated.beat.decision.action == "rephrase" and attempts(engine) == 1
    assert finished.result.verdict == "incorrect" and engine.floor_open
    assert generated.generation.prompt_tokens == 30
    assert generated.generation.cached_tokens == 12
    assert generated.generation.completion_tokens == 9
    assert generated.generation.cache_written_tokens == 6
    assert generated.generation.seconds == pytest.approx(0.9)
    assert generated.generation.ttft == pytest.approx(0.7)
    assert generated.generation.first_sentence == pytest.approx(0.8)


def test_marker_only_expression_repairs_before_answer_delivery_or_progression():
    engine = ready()
    response(
        engine, "He go yesterday.", assessment("incorrect", reason="off_topic"),
        f"<speech>[[supported]] Think about yesterday.</speech><speech>[[ask]] {QUESTION}</speech>",
    )
    beat = engine.on_learner("He go yesterday.")
    origin = position(engine)

    class ObservingModel(ScriptedModel):
        async def __call__(self, messages):
            if len(self.messages) == 2:
                assert position(engine) == origin
                # The second go is frozen, not counted, until its feedback is heard.
                record = next(iter(engine.learning_evidence.questions.values()))
                assert record.result == "unassessed" and record.attempts == 1
            return await super().__call__(messages)

    marker_only = "<speech>[[answered]]</speech>"
    model = ObservingModel(
        assessment("incorrect"), marker_only,
        "<speech>He went yesterday. [[answered]]</speech>",
    )
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    assert len(generated.calls) == len(model.messages) == 3
    assert model.messages[2][-1] == ("system", repair_card(generated.beat.card))
    assert ("assistant", marker_only) not in model.messages[2]
    record = engine.learning_evidence.questions[generated.beat.question_id]
    assert record.result == "unassessed" and record.attempts == 1
    assert position(engine) == origin
    assert generated.generation.prompt_tokens == 30
    assert generated.generation.cached_tokens == 12
    assert generated.generation.completion_tokens == 9
    assert generated.generation.cache_written_tokens == 6
    assert generated.generation.seconds == pytest.approx(0.9)
    assert generated.generation.ttft == pytest.approx(0.7)
    assert generated.generation.first_sentence == pytest.approx(0.8)
    finished = finish_turn(engine, generated.beat, generated.generation.text, decoded=True)
    assert "He went yesterday." in finished.speech
    record = engine.learning_evidence.questions[generated.beat.question_id]
    assert record.result == "shown" and record.attempts == 2


def test_expression_protocol_failure_stops_after_the_configured_repair_budget():
    engine = ready()
    beat = engine.on_learner("He go yesterday.")
    model = ScriptedModel(
        assessment("incorrect"),
        *["Unlabelled teaching."] * (1 + int(LESSON["expressionProtocolRepairs"])),
    )
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    # As in a session: the last attempt is read leniently, nothing it held could be
    # spoken, and the turn is recorded as failed instead of ending the run.
    assert generated.expression_failed
    assert len(model.messages) == 2 + int(LESSON["expressionProtocolRepairs"])
    assert "Unlabelled teaching" not in generated.generation.text
    finish_turn(engine, generated.beat, generated.generation.text, decoded=True, interrupted=True)
    # Nothing of it was heard: the decision is still owed and the go is not counted.
    assert attempts(engine) == 0 and engine.answer_open and engine.floor_open


def test_a_marker_between_spans_needs_no_repair_and_the_lenient_last_attempt_saves_a_turn():
    engine = ready()
    beat = engine.on_learner("He go yesterday.")
    model = ScriptedModel(
        assessment("incorrect"),
        "TONE: encourage\n<speech>Not yet.</speech> <speech>[[ask: Which form is past?]] "
        "Which form is past?</speech> [[supported]]",
    )
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    assert not generated.expression_failed and len(model.messages) == 2
    assert generated.generation.text.rstrip().endswith("[[supported]]")
    engine = ready()
    beat = engine.on_learner("He go yesterday.")
    model = ScriptedModel(
        assessment("incorrect"),
        "TONE: encourage\nUnlabelled teaching.",
        "TONE: encourage\nStill unlabelled. <speech>Which form is past?</speech>",
    )
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    assert not generated.expression_failed and len(model.messages) == 3
    assert "Which form is past?" in generated.generation.text
    assert "unlabelled" not in generated.generation.text.lower()


def test_the_opening_answer_is_read_privately_and_a_follow_up_on_it_is_refused():
    """The opening answer is read privately before the place turn is spoken (the whole
    parts it claims, what it shows or claims of the criteria), so the speaking card asks
    for no control marker. The opening offers no personal question: one written anyway
    is refused and the lesson starts, with nothing claimed and nothing recorded."""
    engine = LessonEngine(blueprint())
    engine.open_with("What feels difficult about this topic?")
    beat = engine.on_learner("I get confused when I talk about yesterday.")
    assert beat.kind == "place" and beat.grades
    followup = "When do you lose track of the time you mean?"
    model = ScriptedModel(
        READING,
        "INTENT: answer\nTONE: warm\n"
        "<speech>We can work through the time words together.</speech>"
        f"<speech>{followup} [[followup: {followup}]]</speech>",
    )
    generated = asyncio.run(generate_turn(engine, beat, [
        ("system", agent_instructions(engine.blueprint, "")),
        ("user", engine.pending_answer), ("system", beat.card),
    ], model))
    finished = finish_turn(engine, generated.beat, generated.generation.text, decoded=True)
    # One private reading, then the one speaking call, whose card holds no [[knows]].
    assert len(generated.calls) == len(model.messages) == 2
    reading = model.messages[0][-1][1]
    assert reading.startswith("READ THE OPENING ANSWER") and '"claims"' in reading
    assert "[[knows" not in generated.beat.card
    assert followup in finished.speech and "knows" not in finished.speech
    assert engine.stage != "opening" and engine.pending_kind != "personal"
    assert not engine.learning_evidence.questions and not engine.claimed


def test_system_voice_examples_follow_the_strict_expression_grammar():
    import re

    from tutor_agent.expression import expression_text
    from tutor_agent.lesson.prompts import TUTOR_SYSTEM
    from tutor_agent.lesson.tone import split_headers

    examples = TUTOR_SYSTEM.split("TURNS FROM ANOTHER LESSON", 1)[1].split("\n", 1)[1]
    turns = [turn.strip() for turn in re.split(r"(?m)^\[[A-Z][^\]]*\] ", examples)]
    turns = [turn for turn in turns if turn]
    assert len(turns) >= 3
    for example in turns:
        _, content = split_headers(example)
        decoded = expression_text(content, praise_allowed=False)
        assert decoded.strip() and "<speech>" not in decoded
        # The examples follow the rules they illustrate: a written question is never a
        # yes-or-no one about the learner.
        for asked in re.findall(r"\[\[ask[^\]]*\]\]\s*([^<\[]+)", content):
            assert not re.match(r"(Have|Do|Did|Are|Is) you\b", asked.strip()), asked


def test_a_wait_decision_spends_only_the_private_assessment_call():
    engine = ready()
    beat = engine.on_learner("I")
    proposed = json.loads(assessment("incorrect"))
    proposed.update(verdict="uncertain", reason="non_answer", intent="more", evidence="")
    model = ScriptedModel(json.dumps(proposed))
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    assert generated.beat.kind == "wait" and generated.generation.text == ""
    assert generated.presence == "more"
    assert len(model.messages) == len(generated.calls) == 1
    assert generated.generation.seconds == pytest.approx(0.3)
    assert generated.generation.ttft is None and generated.generation.first_sentence is None
    assert attempts(engine) == 0 and engine.floor_open


@pytest.mark.parametrize("intent", ["more", "presence"])
def test_a_silent_intent_header_waits_without_repairing_missing_speech(intent):
    engine = ready()
    beat = replace(engine.on_learner("Okay."), grades=False)
    model = ScriptedModel(f"INTENT: {intent}\nTONE: calm\n")
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    assert len(model.messages) == 1 and "<speech>" not in generated.generation.text
    assert generated.generation.ttft is None and generated.generation.first_sentence is None
    assert generated.presence == intent
    finished = finish_turn(engine, generated.beat, generated.generation.text, decoded=True)
    assert not finished.speech and engine.floor_open and attempts(engine) == 0
