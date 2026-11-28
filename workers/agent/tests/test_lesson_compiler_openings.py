"""The welcome: written by its own call from the public blocks, then reviewed; prepared
alternatives keep their paired introductions and public source references."""

from __future__ import annotations

import asyncio
import json
import re
from copy import deepcopy

import pytest

from compile_support import author, compiled, opening_written, request_compiler, task_compiler
from support import SCRIPT, TASK_PAGE, task_source
from support import request_source as source
from tutor_agent.lesson.blueprint import validate_v3
from tutor_agent.lesson.compiler import OPENING_SYSTEM, CompileReport, _review_opening
from tutor_agent.lesson.source import from_sources
from tutor_agent.lesson.task_extract import checking_questions, extract_tasks, task_paragraph_ids
from tutor_agent.limits import LESSON

ATTEMPTS = int(LESSON["compile"]["repairAttempts"]) + 1


def variants(src, *, reference: str | None = None) -> list[dict]:
    last = src.paragraphs[-1].id
    return [{
        "id": "welcome-experience", "approach": "experience",
        "introduction": "Hello {name}. Let's make requests that open doors politely.",
        "question": "Have you ever found it hard to ask for a favour?",
        "paragraphIds": [reference or last],
    }, {
        "id": "welcome-confidence", "approach": "confidence",
        "introduction": "Hi {name}. Today we can give your requests a friendly voice.",
        "question": "How comfortable do you feel asking for help in English?",
        "paragraphIds": [last],
    }]


def reviewed(bank: list[dict], **changes) -> dict:
    return {"ready": True, "reason": "Each pair is grounded and novice-accessible.",
            "openingVariants": deepcopy(bank), **changes}


def opened_plainly(opening, warnings: list[str], problem: str) -> None:
    """An unapproved bank is dropped, never shipped: no greeting is prepared, and the plan
    names why. ``opening`` is a compiled plan or ``_review_opening``'s outline."""
    if isinstance(opening, dict):
        bank, first = opening["openingVariants"], (opening["opening"], opening["openingQuestion"])
    else:
        bank, first = opening.opening_variants, (opening.opening, opening.opening_question)
    assert bank == [] and first == ("", "")
    plain = [w for w in warnings if w.endswith("the lesson opens with no prepared greeting")]
    assert plain and re.search(problem, plain[0]), warnings


def model_with(reviews):
    return request_compiler(opening=reviews)


def test_the_welcome_is_written_first_then_its_review_sees_the_written_bank():
    bank = variants(source())
    model = request_compiler(opening_write=opening_written("P2", openingVariants=bank),
                             opening=reviewed(bank))
    plan = compiled(model)
    assert model.stages()[1:3] == ["openingWrite", "opening"]
    assert [system for stage, system, _m in model.calls if stage == "openingWrite"] == [
        OPENING_SYSTEM]
    [review] = model.messages("opening")
    assert json.dumps(bank[0]["introduction"]) in review
    assert plan.closing == "Well done {name}. Your notes are ready to download."


def test_the_welcome_is_written_from_the_public_blocks_only():
    model = task_compiler()
    compiled(model)
    [written] = model.messages("openingWrite")
    assert "Listen to a sentence and repeat" in written
    assert SCRIPT not in written and "up to 15 seconds" not in written
    assert "Retain the complete opening phrase" not in written


def test_a_closing_with_a_number_the_document_never_states_is_cleared():
    write = opening_written("P2", closing="Well done {name}: 90 more minutes and you are ready.")
    plan = compiled(request_compiler(opening_write=write))
    assert plan.closing == ""
    assert any(w.startswith("closing cleared") for w in plan.warnings)


def test_opening_semantic_rejection_retries_then_opens_plainly():
    # Owner decision, 3 Nov: a lesson refused because its greeting is not approved is worse
    # than a plain welcome. The rejected bank is never shipped.
    bank = variants(source())
    bank[0]["question"] = "How confident are you speaking for forty seconds?"
    model = model_with(reviewed(bank, ready=False,
                                reason="The confidence question still volunteers exam timing."))
    plan = compiled(model)
    assert model.stages().count("opening") == ATTEMPTS
    assert model.stages().index("author") > model.stages().index("opening")
    opened_plainly(plan, plan.warnings, "not approved.*exam timing")
    assert validate_v3(plan, source()) == []


def test_a_revised_opening_bank_sets_both_legacy_defaults_before_targets_are_written():
    bank = variants(source())
    bank[0]["introduction"] = "Hi {name}. Today we make requests sound friendly."
    model = model_with([
        reviewed(bank, ready=False, reason="The earlier question required exam knowledge."),
        reviewed(bank, reason="Every pair introduces the action before its question."),
    ])
    result = compiled(model)
    assert model.stages().count("opening") == 2
    assert model.stages().index("author") > model.stages().index("opening")
    assert result.opening == bank[0]["introduction"]
    assert result.opening_question == bank[0]["question"]
    assert [v.model_dump(by_alias=True) for v in result.opening_variants] == bank


def test_a_greeting_that_fails_the_final_check_is_dropped_and_the_lesson_still_prepares():
    bank = variants(source())
    bank[0]["question"] = "Shall we [[s1b1]] begin?"
    plan = compiled(model_with(reviewed(bank)))
    assert [item.id for item in plan.opening_variants] == ["welcome-confidence"]
    assert plan.opening == bank[1]["introduction"]
    assert plan.opening_question == bank[1]["question"]
    assert any("welcome-experience" in w and "dropped" in w for w in plan.warnings)


def test_a_lesson_whose_every_greeting_fails_the_final_check_opens_plainly():
    bank = variants(source())
    for variant in bank:
        variant["question"] = "Shall we [[s1b1]] begin?"
    plan = compiled(model_with(reviewed(bank)))
    assert plan.opening_variants == []
    assert (plan.opening, plan.opening_question) == ("", "")


@pytest.mark.parametrize("changes,problem", [
    ({"openingVariants": []}, "nonempty reviewed bank"),
    ({"openingVariants": None}, "must be a list"),
    ({"ready": "true"}, "ready must be a boolean"),
    ({"reason": ""}, "concrete reason"),
])
def test_fresh_compile_cannot_ship_an_empty_or_unreviewed_bank(changes, problem):
    # Never shipped, never a refused lesson: the bank is dropped and the lesson opens plainly.
    model = model_with(reviewed(variants(source()), **changes))
    plan = compiled(model)
    assert model.stages().count("opening") == ATTEMPTS
    opened_plainly(plan, plan.warnings, problem)


def test_the_review_cannot_omit_its_bank():
    plan = compiled(model_with({"ready": True, "reason": "Ready."}))
    opened_plainly(plan, plan.warnings, "nonempty reviewed bank")


def test_an_opening_review_that_never_answers_opens_the_lesson_plainly():
    # Only the plan stage refuses a lesson (ship review, 3 Nov): a welcome that could not
    # be reviewed is left out, and the lesson opens with no prepared greeting.
    for failure in (TimeoutError(), json.JSONDecodeError("bad JSON", "?", 0)):
        model = model_with(failure)
        result = compiled(model)
        assert result.opening_variants == [] and result.opening == ""
        assert any("the lesson opens with no prepared greeting" in w for w in result.warnings)


def test_reviewed_bank_references_are_repaired_before_any_target_uses_them():
    good = variants(source())
    bad = variants(source(), reference="not-in-public-source")
    model = model_with([reviewed(bad), reviewed(good, reason="The reference is now public.")])
    result = compiled(model)
    assert [v.model_dump(by_alias=True) for v in result.opening_variants] == good
    assert "unknown paragraph not-in-public-source" in model.messages("opening")[-1]


def test_review_receives_public_source_without_task_paragraphs_keys_or_media_descriptions():
    model = task_compiler()
    compiled(model)
    message = model.messages("opening")[0]
    assert SCRIPT not in message
    assert "up to 15 seconds" not in message
    assert "Retain the complete opening phrase" not in message
    assert "Listen to a sentence and repeat" in message
    assert "PUBLIC TASK INSTRUCTIONS" not in message

    # An authored checking answer is withheld even though it is outside task extraction.
    key = "A violet elephant balances twelve saucers."
    src = task_source(TASK_PAGE.replace(
        "Practice task 1",
        f"Checking Questions\nWhat is the private example? – {key}\nPractice task 1",
    ))
    checks = checking_questions(src)
    assert checks and checks[0].answer.startswith(key)
    private_ids = task_paragraph_ids(extract_tasks(src)) | {check.paragraph_id for check in checks}
    model = task_compiler()
    asyncio.run(_review_opening(model, {}, src, CompileReport(), private_ids=private_ids))
    message = model.calls[-1][2]
    assert key not in message and SCRIPT not in message
    assert "What is the private example?" not in message


def test_a_review_cannot_ground_a_welcome_in_a_private_paragraph():
    src = source()
    model = model_with(reviewed(variants(src)))
    report = CompileReport()
    outline = asyncio.run(_review_opening(
        model, {}, src, report, private_ids={src.paragraphs[-1].id},
    ))
    opened_plainly(outline, report.warnings, "unknown paragraph.*in public document")


def test_tutor_only_media_descriptions_are_not_added_to_public_opening_evidence():
    private_description = "The card depicts a confidential example request."
    src = from_sources([{
        "id": "page-1", "text": "Polite Requests\nMake requests sound friendly. {{media:I1}}",
        "media": [{"id": "I1", "kind": "image", "about": private_description}],
    }], title="Polite Requests", locale="en")
    model = request_compiler()
    asyncio.run(_review_opening(model, {}, src, CompileReport(), private_ids=set()))
    message = model.calls[-1][2]
    assert "Make requests sound friendly" in message
    assert private_description not in message and "{image I1" not in message


def test_task_only_document_reviews_public_action_without_exposing_private_material():
    page = TASK_PAGE[TASK_PAGE.index("Practice task 1"):]
    src = task_source(page)
    extracted = extract_tasks(src)
    assert task_paragraph_ids(extracted) == set(src.by_id())
    model = task_compiler()
    model.src = src
    model.replies["plan"]["sections"] = [
        {"from": "P1", "to": src.paragraphs[-1].id, "treatment": "through_practice",
         "reason": "The task.", "targetIds": ["t1"]},
    ]
    model.replies["plan"]["targets"][0]["sources"] = ["P1"]
    # Every block is the task's: the target teaches no chunk and runs the task.
    model.authors["t1"] = author([], boards=[{"task": "T1", "board": "Repeat sentence: 15 s"}])
    task = extracted[0].task
    model.replies["openingWrite"] = {"openingVariants": [], "closing": ""}
    model.replies["opening"] = {"ready": True, "reason": "The action only.", "openingVariants": [{
        "id": "welcome-experience", "approach": "experience",
        "introduction": "Hi {name}! We listen to a sentence and say it back.",
        "question": "Have you tried repeating something you heard?", "paragraphIds": [],
    }]}
    plan = compiled(model)
    assert plan.targets[0].tasks[0].stimulus.hidden_text == SCRIPT and plan.opening_variants
    assert plan.targets[0].chunks == []
    assert plan.opening_variants[0].paragraph_ids == []
    assert validate_v3(plan, src) == []
    message = model.messages("opening")[0]
    assert task.instruction in message and "PUBLIC TASK INSTRUCTIONS" in message
    assert SCRIPT not in message and "Retain the complete opening phrase" not in message


def test_ordinary_lesson_still_requires_public_paragraph_grounding():
    bank = variants(source())
    bank[0]["paragraphIds"] = []
    plan = compiled(model_with(reviewed(bank)))
    opened_plainly(plan, plan.warnings, "needs its public document paragraphs")


@pytest.mark.parametrize("approach,private_reference,problem", [
    ("misconception", False, "needs its public document paragraphs"),
    ("experience", True, "unknown paragraph.*in public document"),
])
def test_task_instruction_fallback_never_authorizes_private_refs_or_ungrounded_misconceptions(
    approach, private_reference, problem,
):
    src = task_source(TASK_PAGE[TASK_PAGE.index("Practice task 1"):])
    extracted = extract_tasks(src)
    variant = variants(src)[0]
    variant["approach"] = approach
    variant["paragraphIds"] = [src.paragraphs[0].id] if private_reference else []
    model = model_with(reviewed([variant]))
    report = CompileReport()
    outline = asyncio.run(_review_opening(
        model, {}, src, report, private_ids=task_paragraph_ids(extracted),
        task_instructions=tuple(item.task.instruction for item in extracted if item.task),
    ))
    opened_plainly(outline, report.warnings, problem)
