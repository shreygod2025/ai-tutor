"""The v3 compiler: a plan in sections and learning targets whose block roles
are code's, written compactly or in parts when a reply is cut off; the welcome on its own
call; each target authored in chunks with check intents and real instances, checked against
the rules it can meet alone and repaired once; an independent review whose every finding
repairs only its field; code settling what still fails by dropping it, never by filling the
gap; the fidelity block computed by code; ``validate_v3`` the bar."""

from __future__ import annotations

import asyncio
import copy
import json
import re
from pathlib import Path

import pytest

from compile_support import (
    ARTICLES_AUTHOR,
    ARTICLES_PLAN,
    CLEAN_REVIEW,
    RECORDING_AUTHOR,
    REQUEST_AUTHOR,
    TASK_AUTHOR,
    TASK_PLAN,
    ScriptedCompiler,
    articles_compiler,
    author,
    case,
    chunk,
    compiled,
    example,
    intent,
    note,
    plan_entry,
    plan_reply,
    point,
    recording_compiler,
    recording_source,
    request_compiler,
    task_compiler,
)
from support import (
    ARTICLES_PAGE,
    ARTICLES_QUESTION,
    RECORDING_MEDIA,
    SCRIPT,
    SENTENCE,
    articles_source,
)
from tutor_agent.lesson import compiler as compiler_module
from tutor_agent.lesson.blueprint import check_gaps, deciding_check, validate_v3
from tutor_agent.lesson.compiler import (
    AUTHOR_COMPACT,
    AUTHOR_SYSTEM,
    MEDIA_RULES,
    PLAN_COMPACT,
    PLAN_SYSTEM,
    REVIEW_REPAIR,
    REVIEW_SYSTEM,
    CallRefused,
    CompileError,
    ReplyTruncated,
    _block_listing,
    compile_lesson,
    fidelity_numbers,
    fidelity_of,
)
from tutor_agent.lesson.source import from_sources
from tutor_agent.limits import LESSON

ATTEMPTS = int(LESSON["compile"]["repairAttempts"]) + 1
FAILS = int(LESSON["compile"]["callRetries"]) + 1
COMPILER = Path(compiler_module.__file__)


def _repairs(model: ScriptedCompiler, stage: str = "author") -> list[str]:
    return [m for s, _y, m in model.calls if s == stage and m.startswith("Your JSON has")]


def _review_repairs(model: ScriptedCompiler) -> list[str]:
    return [m for s, _y, m in model.calls if s == "author" and "independent reviewer" in m]


def _said(plan) -> str:
    return json.dumps(plan.model_dump(by_alias=True), ensure_ascii=False)


# -- S1. the plan ----------------------------------------------------------------------------


def test_every_block_is_in_one_section_with_a_treatment_and_a_reason():
    plan = compiled(articles_compiler())
    assert [s.block_ids for s in plan.sections] == [["P1"], ["P2", "P3"], ["P4", "P5", "P6"]]
    assert [s.treatment for s in plan.sections] == ["skip", "in_depth", "through_practice"]
    assert all(s.reason for s in plan.sections)
    assert plan.schema_version == LESSON["blueprintSchemaVersion"]
    assert plan.compiler_version == LESSON["compilerVersion"]
    assert plan.pedagogy_version == LESSON["pedagogy"]["policyVersion"]
    assert plan.gist and validate_v3(plan, articles_source()) == []


def test_a_plan_citing_a_question_block_compiles_it_as_practice_and_asks_it():
    plan = compiled(articles_compiler())
    roles = {r.block_id: r.role for r in plan.targets[0].sources}
    assert roles == {"P2": "teach", "P3": "example", "P5": "practice", "P6": "practice"}
    [question] = plan.targets[0].document_questions
    assert (question.id, question.block_id, question.prompt) == ("t1q1", "P5", ARTICLES_QUESTION)


@pytest.mark.parametrize("written", [
    [{"blockId": "P2", "role": "teach"}, {"blockId": "P3", "role": "example"},
     {"blockId": "P5", "role": "question"}, {"blockId": "P6", "role": "answer"}],
    ["P2 practice", "P3 example", "P5 question", "P6 instruction"],
])
def test_a_role_the_plan_writes_is_codes_and_never_sent_back(written):
    """Production, 3 Nov: a Describe Image upload failed with "source role must be one of
    teach, example, reference, practice" when the plan copied a reader's role. Every role
    is code's: a reader's role is read through ``sourceRoleOf``, a plan role that is
    not a tag is code's, and nothing is sent back."""
    reply = copy.deepcopy(ARTICLES_PLAN)
    reply["targets"][0]["sources"] = written
    model = articles_compiler(plan=reply)
    plan = compiled(model)
    assert model.stages().count("plan") == 1 and not _repairs(model, "plan")
    roles = {r.block_id: r.role for r in plan.targets[0].sources}
    assert roles == {"P2": "teach", "P3": "example", "P5": "practice", "P6": "practice"}


def test_a_plan_may_tag_a_block_reference_and_a_question_so_tagged_is_not_asked():
    reply = copy.deepcopy(ARTICLES_PLAN)
    reply["targets"][0]["sources"] = ["P2-P3", "P5 reference", "P6 reference"]
    model = articles_compiler(plan=reply)
    plan = compiled(model)
    roles = {r.block_id: r.role for r in plan.targets[0].sources}
    assert roles == {"P2": "teach", "P3": "teach", "P5": "reference", "P6": "reference"}
    assert plan.targets[0].document_questions == []


def test_sources_are_ranges_expanded_in_the_documents_order():
    reply = copy.deepcopy(ARTICLES_PLAN)
    reply["targets"][0]["sources"] = ["P2–P3", {"from": "P5", "to": "P6"}]
    plan = compiled(articles_compiler(plan=reply))
    assert [r.block_id for r in plan.targets[0].sources] == ["P2", "P3", "P5", "P6"]


def test_sources_that_cannot_be_read_are_sent_back():
    bad = copy.deepcopy(ARTICLES_PLAN)
    bad["targets"][0]["sources"] = ["P2 and P3", "P5-P6"]
    model = articles_compiler(plan=[bad, copy.deepcopy(ARTICLES_PLAN)])
    compiled(model)
    [repair] = _repairs(model, "plan")
    assert "t1: source 'P2 and P3' is not a block or a range of blocks" in repair


def test_the_block_listing_says_what_a_block_is_in_words_no_role_shares():
    listing = _block_listing(articles_source())
    assert "[P5 p1 text (the document asks the learner this)]" in listing
    assert "[P6 p1 list item (the document tells the learner to do this)]" in listing
    assert not re.search(r"\b(question|instruction|practice)\]", listing)


def _bad(change) -> dict:
    reply = copy.deepcopy(ARTICLES_PLAN)
    change(reply)
    return reply


@pytest.mark.parametrize(("change", "problem"), [
    (lambda p: p["targets"][0].update(capability="Understand articles"),
     'capability starts with "understand"'),
    (lambda p: p["targets"][0].update(needs=["t9"]), "needs t9, which names no target"),
    (lambda p: p["sections"][1].update(treatment="deep"), "treatment must be one of"),
    (lambda p: p.update(gist=""), "gist: the short overview"),
    (lambda p: p.update(goal="Choose a or an in 90 seconds"), "never states"),
    (lambda p: p["targets"][0].update(sources=["P2", "P5-P6"]),
     "blocks no target of it cites as a source: P3"),
])
def test_the_plan_is_checked_and_repaired_before_anything_is_written_from_it(change, problem):
    model = articles_compiler(plan=[_bad(change), copy.deepcopy(ARTICLES_PLAN)])
    plan = compiled(model)
    [repair] = _repairs(model, "plan")
    assert problem in repair
    assert model.stages().index("author") > model.stages().index("plan")
    assert validate_v3(plan, articles_source()) == []


#: The articles page as two targets: the rule (t1), then the document's question (t2).
OUTLINE = {
    "title": "Articles", "subtitle": "", "goal": "Choose a or an by sound",
    "gist": "Today we choose a or an by the sound that follows.",
    "sections": [
        {"from": "P1", "to": "P1", "treatment": "skip", "reason": "The title.",
         "targetIds": []},
        {"from": "P2", "to": "P3", "treatment": "in_depth", "reason": "The rule.",
         "targetIds": ["t1"]},
        {"from": "P4", "to": "P6", "treatment": "through_practice",
         "reason": "The document's own question.", "targetIds": ["t2"]},
    ],
    "targets": [{"id": "t1", "displayTitle": "A or an", "capability": "Choose a or an by sound"},
                {"id": "t2", "displayTitle": "The question", "capability": "Answer the question"}],
}
PART_ONE = {"targets": [plan_entry("t1", ["P2 ", "P3 example"], displayTitle="A or an",
                                   capability="Choose a or an by sound")]}
PART_TWO = {"targets": [plan_entry("t2", ["P5-P6"], needs=["t1"], displayTitle="The question",
                                   capability="Answer the question")]}
SECOND_AUTHOR = author([], questions=[{"blockId": "P5", "stage": "mastery",
                                       "key": {"expected": "an", "cites": ["P6"]}}])


def _parts_compiler(plan, parts, **changes) -> ScriptedCompiler:
    first = copy.deepcopy(ARTICLES_AUTHOR)
    first["documentQuestions"] = []
    first["chunks"][0]["check"]["criteria"][0]["cites"] = ["P2", "P3"]
    first["targetCheck"] = intent("They choose a or an for two words of their own by sound.",
                                  "choose", [("Picks the article by the first sound", ["P2"])],
                                  uses="learner")
    return ScriptedCompiler(articles_source(), plan=plan, outline=copy.deepcopy(OUTLINE),
                            parts=parts, authors={"t1": first, "t2": SECOND_AUTHOR}, **changes)


def test_a_truncated_plan_is_asked_again_compactly_in_a_fresh_conversation():
    model = articles_compiler(plan=[ReplyTruncated("7200 tokens written"),
                                    copy.deepcopy(ARTICLES_PLAN)])
    plan = compiled(model)
    plans = [(system, messages) for (stage, system, _m), (_s, messages)
             in zip(model.calls, model.conversations, strict=True) if stage == "plan"]
    assert len(plans) == 2 and PLAN_COMPACT not in plans[0][0] and PLAN_COMPACT in plans[1][0]
    # A fresh conversation: the cut-off reply is never sent back to be repaired.
    assert [m["role"] for m in plans[1][1]] == ["user", "assistant"]
    assert "plan compact" in plan.usage["repaired"]
    assert validate_v3(plan, articles_source()) == []


def test_a_plan_cut_off_twice_is_written_in_parts_that_merge_and_validate(monkeypatch):
    monkeypatch.setitem(compiler_module.COMPILE["planPart"], "targets", 1)
    cut = ReplyTruncated("7200 tokens written")
    model = _parts_compiler([cut, cut], {"t1": copy.deepcopy(PART_ONE),
                                         "t2": copy.deepcopy(PART_TWO)})
    plan = compiled(model)
    systems = [system for stage, system, _m in model.calls if stage == "plan"]
    assert len(systems) == 5
    assert "THE OUTLINE FIRST" in systems[2]
    assert all("SOME TARGETS IN FULL" in s for s in systems[3:])
    writes = [m for s, _y, m in model.calls if s == "plan"][3:]
    assert [re.search(r"^WRITE: (.+)$", m, re.M).group(1) for m in writes] == ["t1", "t2"]
    assert [t.id for t in plan.targets] == ["t1", "t2"] and plan.targets[1].needs == ["t1"]
    assert [s.target_ids for s in plan.sections] == [[], ["t1"], ["t2"]]
    assert "plan in parts" in plan.usage["repaired"]
    assert validate_v3(plan, articles_source()) == []


def test_a_problem_in_a_plan_written_in_parts_goes_back_to_its_part(monkeypatch):
    monkeypatch.setitem(compiler_module.COMPILE["planPart"], "targets", 1)
    wrong = copy.deepcopy(PART_TWO)
    wrong["targets"][0]["focus"] = "listening"
    cut = ReplyTruncated("7200 tokens written")
    model = _parts_compiler([cut, cut], {"t1": copy.deepcopy(PART_ONE),
                                         "t2": [wrong, copy.deepcopy(PART_TWO)]})
    plan = compiled(model)
    part_calls = [(messages[0]["content"], messages[-2]["content"] if len(messages) > 2 else "")
                  for stage, messages in model.conversations
                  if stage == "plan" and "WRITE:" in messages[0]["content"]]
    asked = [re.search(r"^WRITE: (.+)$", first, re.M).group(1) for first, _ in part_calls]
    assert asked == ["t1", "t2", "t2"]
    assert "t2: focus must be one of" in part_calls[-1][1]
    assert plan.targets[1].focus == "meaning"


def test_a_plan_that_stays_invalid_is_written_in_parts_before_it_is_refused(monkeypatch):
    monkeypatch.setitem(compiler_module.COMPILE["planPart"], "targets", 1)
    bad = _bad(lambda p: p["targets"][0].update(capability="Understand articles"))
    wrong = copy.deepcopy(PART_TWO)
    wrong["targets"][0]["capability"] = "Understand the question"
    model = _parts_compiler(bad, {"t1": copy.deepcopy(PART_ONE), "t2": wrong})
    with pytest.raises(CompileError, match='capability starts with "understand"'):
        compiled(model)
    systems = [system for stage, system, _m in model.calls if stage == "plan"]
    assert len(systems) == ATTEMPTS + 1 + 2 + (ATTEMPTS - 1)
    assert "THE OUTLINE FIRST" in systems[ATTEMPTS]
    assert "author" not in model.stages()


def test_an_outline_cut_off_refuses_the_lesson():
    cut = ReplyTruncated("7200 tokens written")
    model = articles_compiler(plan=cut)
    model.replies["outline"] = cut
    with pytest.raises(CompileError, match="cut off at its output limit"):
        compiled(model)


def test_a_task_is_moved_whole_into_one_target_with_the_roles_code_gives_its_blocks():
    reply = copy.deepcopy(TASK_PLAN)
    reply["targets"][0]["sources"] = ["P2"]
    plan = compiled(task_compiler(plan=reply))
    target = plan.targets[0]
    assert {r.block_id: r.role for r in target.sources} == {
        "P2": "teach", "P3": "teach", "P4": "practice", "P5": "practice", "P6": "practice",
        "P7": "practice"}
    assert [t.id for t in target.tasks] == ["T1"] and target.tasks[0].board
    assert deciding_check(target) == "T1"


def test_the_plan_prompt_is_vijis_outline_without_the_fields_the_plan_no_longer_writes():
    shape = PLAN_SYSTEM[PLAN_SYSTEM.index("Return JSON only"):PLAN_SYSTEM.index("RULES")]
    assert '"sources": ["P2-P4", "P6 reference"]' in shape
    for gone in ('"practice"', '"example":', "openingVariants", '"closing"'):
        assert gone not in shape
    assert "Never use vague objectives" in PLAN_SYSTEM  # Viji's OUTLINE v2.1, rule 6


def test_a_bridge_gives_the_lessons_order_never_a_claim_about_the_exam():
    # A/B ab-confirm1, 5 Nov 2026: Describe Image's t3 bridge "the next fifteen seconds decide
    # your Content score", said by the tutor in three lessons, is a claim about the scoring
    # the document never makes (P27 gives the fifteen seconds); t1's "because that decides
    # how you spend your 25 seconds" another.
    start = PLAN_SYSTEM.index("bridge: one or two")
    bridge = " ".join(PLAN_SYSTEM[start:PLAN_SYSTEM.index("sources:", start)].split())
    assert "says nothing about the exam, its scoring or the examiner" in bridge
    assert "gives no reason one is so, that the document does not state" in bridge


# -- S2. the welcome -------------------------------------------------------------------------


def test_the_welcome_is_written_by_its_own_call_from_the_public_blocks_then_reviewed():
    model = task_compiler()
    plan = compiled(model)
    assert model.stages()[:3] == ["plan", "openingWrite", "opening"]
    [written] = model.messages("openingWrite")
    assert "GOAL: Repeat a sentence exactly" in written and "GIST:" in written
    assert SCRIPT not in written and "Task: Listen once" not in written
    assert plan.closing == "Well done {name}. Your notes are ready to download."
    assert [v.id for v in plan.opening_variants] == ["welcome-experience"]


def test_a_welcome_that_cannot_be_written_is_written_by_its_review():
    model = articles_compiler(opening_write=[TimeoutError()] * FAILS)
    plan = compiled(model)
    assert plan.usage["degraded"] and "the welcome could not be written" in plan.usage[
        "degradedBy"]
    [reviewed] = model.messages("opening")
    assert '"openingVariants": []' in reviewed
    assert plan.opening_variants and plan.closing == ""


# -- S3. the author --------------------------------------------------------------------------


def test_author_output_becomes_v3_chunks_with_codes_ids_and_material():
    plan = compiled(articles_compiler())
    [target] = plan.targets
    [first] = target.chunks
    assert first.id == "t1c1" and [p.id for p in first.points] == ["t1c1p1", "t1c1p2"]
    assert [b.id for p in first.points for b in p.board] == ["t1c1b1"]
    assert first.alt_angle.startswith("Say the word aloud")
    [shown] = first.examples
    assert (shown.id, shown.kind, shown.cites) == ("t1c1x1", "case", ["P3"])
    check = first.check
    # The document holds no case but the example the tutor explains: the check is worked on
    # the learner's own words, never on the example and never on a case made for it.
    assert (check.id, check.kind, check.uses, check.case) == ("t1c1k", "choose", "learner",
                                                              None)
    assert [(c.id, c.cites) for c in check.criteria] == [("t1c1k.1", ["P2"]),
                                                         ("t1c1k.2", ["P2"])]
    known = articles_source().by_id()
    assert first.material.block_ids == ["P2", "P3"]
    assert first.material.text == f"{known['P2'].text}\n{known['P3'].text}"
    [question] = target.document_questions
    assert (question.stage, question.key.expected, question.key.cites) == ("mastery", "an",
                                                                           ["P6"])
    assert [(m.id, m.wrong_idea) for m in target.misconceptions] == [("t1m1",
                                                                      "The letter decides")]
    assert deciding_check(target) == "t1q1" and target.target_check is None


def test_a_document_question_the_author_puts_on_a_chunk_checks_that_chunk():
    reply = copy.deepcopy(ARTICLES_AUTHOR)
    reply["chunks"][0].update(check=None, checkedBy="P5")
    reply["documentQuestions"] = [{"blockId": "P5", "stage": "chunk", "chunk": "c1",
                                   "key": {"expected": "an", "cites": ["P6"]}}]
    reply["targetCheck"] = intent("They choose a or an for two words of their own by sound.",
                                  "choose", [("Picks the article by the first sound", ["P2"])],
                                  uses="learner")
    plan = compiled(articles_compiler(authors={"t1": reply}))
    [target] = plan.targets
    assert target.chunks[0].checked_by == "t1q1"
    assert (target.document_questions[0].stage, target.document_questions[0].chunk) == (
        "chunk", "t1c1")
    assert check_gaps(plan) == []


def test_the_author_sees_its_blocks_its_questions_and_never_a_tasks_key():
    model = articles_compiler()
    compiled(model)
    [message] = [m for s, _y, m in model.calls if s == "author"]
    assert "WRITE TARGET t1: Idea t1" in message
    assert f"DOCUMENT QUESTIONS, asked word for word by code:\n- P5: {ARTICLES_QUESTION}" in message
    assert "[P5 p1 text (the document asks the learner this) cited as practice]" in message
    assert "PRACTICE PLANNED" not in message and "none needed" not in message


def test_a_target_that_breaks_a_rule_is_sent_back_once_with_the_problems_named():
    bad = copy.deepcopy(ARTICLES_AUTHOR)
    bad["chunks"][0]["examples"][0]["text"] = "She waited an hour for the bus."
    bad["chunks"][0]["check"]["intent"] = "Which article goes before hour?"
    model = articles_compiler(authors={"t1": [bad, copy.deepcopy(ARTICLES_AUTHOR)]})
    plan = compiled(model)
    [repair] = _repairs(model)
    assert "t1c1x1: a case example is the document's words exactly" in repair
    assert "t1c1k: a check intent says what to verify; it is never a question" in repair
    assert plan.targets[0].chunks[0].check.intent.endswith(".")


def test_what_survives_the_repair_is_made_safe_and_never_filled_in():
    bad = copy.deepcopy(ARTICLES_AUTHOR)
    first = bad["chunks"][0]
    first["examples"][0]["text"] = "She waited an hour for the bus."
    first["points"][1]["text"] = "Use an before about 45 words with a vowel sound."
    first["points"][0]["board"].append(note("45 words"))
    first["check"]["criteria"].append({"says": "Answers within 30 seconds", "cites": ["P2"]})
    model = articles_compiler(authors={"t1": bad})
    plan = compiled(model)
    chunk_ = plan.targets[0].chunks[0]
    assert chunk_.examples == []  # not the document's words: dropped, never rewritten
    known = articles_source().by_id()
    assert chunk_.points[1].text == known["P2"].text  # said in its block's own words
    assert [b.id for p in chunk_.points for b in p.board] == ["t1c1b1"]
    assert [c.id for c in chunk_.check.criteria] == ["t1c1k.1", "t1c1k.2"]
    assert chunk_.check.uses == "learner"  # worked on their own words, not the example
    warned = " | ".join(plan.warnings)
    assert "t1c1x1 dropped: it is not the document's words exactly" in warned
    assert "t1c1k.3 dropped: it gives a number the document never states" in warned
    assert validate_v3(plan, articles_source()) == []


def test_a_check_left_with_no_criterion_is_removed_and_nothing_is_asked_instead():
    bad = copy.deepcopy(ARTICLES_AUTHOR)
    bad["chunks"][0]["check"]["criteria"] = [{"says": "Answers in 45 seconds", "cites": ["P2"]}]
    plan = compiled(articles_compiler(authors={"t1": bad}))
    assert plan.targets[0].chunks[0].check is None
    assert plan.targets[0].checks() == []
    assert "own words" not in _said(plan).replace("document's own words", "")


def test_the_author_is_told_which_checks_are_worked_on_a_case_of_their_own():
    kinds = ", ".join(LESSON["compile"]["caseCheckKinds"])
    assert f"A check whose kind is {kinds}, and the target check, is" in AUTHOR_SYSTEM
    assert "{case_check_kinds}" not in AUTHOR_SYSTEM
    assert "It is never the chunk's example, which the tutor shows and explains" in AUTHOR_SYSTEM
    assert "A picture with no description is never a case" in AUTHOR_SYSTEM


def test_a_check_built_on_an_example_is_sent_back_and_worked_on_nothing_after():
    on_example = copy.deepcopy(ARTICLES_AUTHOR)
    on_example["chunks"][0]["check"].update(case=None, uses="x1")
    model = articles_compiler(authors={"t1": on_example})
    plan = compiled(model)
    assert ("t1c1k: uses x1, an example the tutor shows and explains; a check is worked on "
            "a practice case of its own") in _repairs(model)[0]
    # A choice may stand on nothing: kept, never built on the example.
    check = plan.targets[0].chunks[0].check
    assert check is not None and check.uses == "" and check.case is None
    assert validate_v3(plan, articles_source()) == []


def test_a_check_on_the_learners_own_words_needs_no_case_of_the_documents():
    """The Polite Requests page holds a rule and nothing to practise it on: both checks are
    worked on the learner's own words, and nothing is made for them."""
    plan = compiled(request_compiler())
    [target] = plan.targets
    assert [(c.id, c.kind, c.uses, c.case) for c in target.checks()] == [
        ("t1c1k", "produce", "learner", None), ("t1k", "produce", "learner", None)]
    assert target.instances() == []
    assert validate_v3(plan, request_compiler().src) == []


def test_a_check_that_must_have_a_case_and_has_none_is_sent_back_then_removed():
    caseless = copy.deepcopy(REQUEST_AUTHOR)
    caseless["chunks"][0]["check"].update(case=None, uses="")
    caseless["targetCheck"].update(case=None, uses="")
    model = request_compiler(authors={"t1": caseless})
    plan = compiled(model)
    [repair, *_] = _repairs(model)
    assert ("t1c1k: is a check of kind produce and has nothing to work on: a practice case "
            "from the document, or the learner's own words (learner)") in repair
    assert "t1k: is the target check, asked unaided, and has nothing to work on" in repair
    [target] = plan.targets
    assert target.checks() == []  # never filled in by code
    warned = " | ".join(plan.warnings)
    assert ("t1c1k removed: a produce check is worked on a case of the document's or the "
            "learner's own words, and has neither; its chunk flows on unchecked") in warned
    assert ("t1k removed: the target check is worked on a case of the document's or the "
            "learner's own words, and has neither") in warned
    assert validate_v3(plan, request_compiler().src) == []


def test_a_made_case_or_example_is_sent_back_and_never_taught():
    """TCY approves the document's own material only: an author reply that makes a case or
    an example up (kind made) is sent back with the kinds there are, and what it still
    makes up after the repair is dropped, the checks worked on it with it. Nothing is made
    in its place."""
    invented = copy.deepcopy(REQUEST_AUTHOR)
    invented["chunks"][0]["examples"] = [example(
        "x1", "made", "Close the door. / Could you close the door?", ["P2"],
        use="The command becomes a question with could.")]
    invented["chunks"][0]["check"].update(
        uses="", case=case("made", "Open the window.", ["P2"]))
    invented["targetCheck"].update(
        uses="", case=case("made", "You need a friend to lend you a pen.", ["P2"]))
    model = request_compiler(authors={"t1": [invented, copy.deepcopy(invented)]})
    plan = compiled(model)
    [repair, *_] = _repairs(model)
    kinds = "picture, sample_answer, case, pair, passage, illustration, not 'made'"
    case_kinds = "picture, sample_answer, case, pair, passage, not 'made'"
    assert f"t1c1x1: example kind must be one of {kinds}" in repair
    assert f"t1c1kc: practice case kind must be one of {case_kinds}" in repair
    assert f"t1kc: practice case kind must be one of {case_kinds}" in repair
    [target] = plan.targets
    assert target.instances() == [] and target.checks() == []
    assert '"made"' not in plan.model_dump_json(by_alias=True)
    assert validate_v3(plan, request_compiler().src) == []


def test_a_picture_case_is_its_checks_and_a_second_check_on_it_is_worked_on_the_first():
    reply = copy.deepcopy(RECORDING_AUTHOR)
    chart = case("picture", "", ["P5"], media=["I1"])
    reply["chunks"][1]["check"] = intent(
        "They say which scoring area the table names second.", "apply",
        [("Names pronunciation", ["P5"])], case=chart)
    reply["targetCheck"] = intent("They say which area of the table is last.", "apply",
                                  [("Names oral fluency", ["P5"])], case=copy.deepcopy(chart))
    plan = compiled(recording_compiler(authors={"t1": reply}))
    [target] = plan.targets
    # Shown once, as t1c2k's case: never also a picture example, and t1k is worked on it.
    assert [e.id for e in target.instances() if e.picture] == ["t1c2kc"]
    assert target.target_check.case is None and target.target_check.uses == "t1c2kc"
    assert validate_v3(plan, recording_source()) == []


def test_a_picture_with_no_description_is_never_a_case():
    reply = copy.deepcopy(RECORDING_AUTHOR)
    reply["chunks"][1]["check"]["case"] = case("picture", "", ["P5"], media=["I1"])
    undescribed = [{**m, "about": ""} if m["id"] == "I1" else m for m in RECORDING_MEDIA]
    model = recording_compiler(recording_source(undescribed), authors={"t1": reply})
    plan = compiled(model)
    assert "t1c2kc: picture I1 has no description, so an answer on it cannot be judged" in (
        _repairs(model)[0])
    assert plan.targets[0].chunks[1].check is None
    assert any("t1c2kc dropped: picture I1 has no description" in w for w in plan.warnings)
    # The picture is still shown, as the example of the chunk that cites its block.
    assert [e.id for e in plan.targets[0].examples() if e.picture] == ["t1c2x1"]


def test_a_check_on_what_a_section_only_states_is_sent_back_then_removed():
    brief = copy.deepcopy(ARTICLES_PLAN)
    brief["sections"][1]["treatment"] = "brief"
    whole = copy.deepcopy(ARTICLES_AUTHOR)
    whole["targetCheck"] = intent("They choose a or an for two words of their own by sound.",
                                  "choose", [("Picks the article by the first sound", ["P2"])],
                                  uses="learner")
    model = articles_compiler(plan=brief, authors={"t1": whole})
    plan = compiled(model)
    [repair, *_] = _repairs(model)
    assert "t1c1k: its chunk t1c1 rests only on sections stated, not practised" in repair
    [target] = plan.targets
    # Its practice section is through practice, so a target check may stand; the chunk's
    # check goes, and the document's own question still decides it.
    assert target.chunks[0].check is None and target.target_check is not None
    assert "t1: t1c1k removed: its chunk rests only on sections stated, not practised; it " \
           "flows on unchecked" in plan.warnings
    assert validate_v3(plan, articles_source()) == []

    stated = copy.deepcopy(brief)
    stated["sections"][2]["treatment"] = "reference"
    plan = compiled(articles_compiler(plan=stated, authors={"t1": copy.deepcopy(whole)}))
    assert plan.targets[0].checks() == []
    assert any(w.startswith("t1: t1k removed: the target's sections are all stated")
               for w in plan.warnings)
    assert validate_v3(plan, articles_source()) == []


def test_the_reviewer_reads_which_sections_a_chunk_rests_on_and_that_recall_is_echo():
    model = articles_compiler()
    compiled(model)
    [message] = [m for s, _y, m in model.calls if s == "review"]
    assert "- chunk t1c1 (rests on sections: in_depth):" in message
    assert "A check to state, name, list, recall or describe what was just taught is echo" in (
        REVIEW_SYSTEM)


def test_the_author_keeps_a_brief_section_in_a_chunk_of_its_own_and_never_asks_recall():
    assert "A section stated briefly is said in ONE short chunk of its own" in AUTHOR_SYSTEM
    assert "that is recall, whatever its kind is called" in AUTHOR_SYSTEM


def test_a_document_questions_key_not_in_the_document_is_asked_ungraded():
    reply = copy.deepcopy(ARTICLES_AUTHOR)
    reply["documentQuestions"][0]["key"] = {"expected": "the", "cites": ["P6"]}
    plan = compiled(articles_compiler(authors={"t1": reply}))
    assert plan.targets[0].document_questions[0].key is None
    assert "t1: t1q1: its answer is not in the document; asked ungraded" in plan.warnings


def test_a_checking_questions_printed_answer_is_its_key_and_the_author_never_sees_it():
    page = (
        "Repeat Sentence\nHold short phrases in order rather than single words.\n"
        "Checking Questions\nWhat do you hold in your head? – Short phrases in order.\n"
    )
    src = from_sources([{"id": "page-1", "text": page}], title="Repeat", locale="en")
    question = next(p.id for p in src.paragraphs if p.text.startswith("What do you hold"))
    plan_ = plan_reply([("P1", src.paragraphs[-1].id, "in_depth", ["t1"])],
                       [plan_entry("t1", ["P2", question])])
    reply = author([chunk("c1", [point("Hold short phrases in order.", ["P2"])],
                          checked_by=question)],
                   questions=[{"blockId": question, "stage": "chunk", "chunk": "c1"}])
    model = ScriptedCompiler(src, plan=plan_, authors={"t1": reply})
    target = compiled(model).targets[0]
    [asked] = target.document_questions
    assert asked.prompt == "What do you hold in your head?"
    assert (asked.key.expected, asked.key.cites) == ("Short phrases in order.", [question])
    assert target.chunks[0].checked_by == asked.id
    assert all("Short phrases in order." not in m for s, _y, m in model.calls if s != "review")


def test_a_task_secret_in_the_teaching_is_cut_and_sent_back_first():
    reply = copy.deepcopy(TASK_AUTHOR)
    said = f"Hold short phrases in order. The sentence is: {SCRIPT}"
    reply["chunks"][0]["points"][0]["text"] = said
    model = task_compiler(authors={"t1": reply})
    plan = compiled(model)
    assert plan.targets[0].chunks[0].points[0].text == "Hold short phrases in order."
    assert "gives away task T1's transcript" in _repairs(model)[0]


def test_an_example_from_a_practice_task_is_dropped():
    reply = copy.deepcopy(TASK_AUTHOR)
    known = task_compiler().src.by_id()
    reply["chunks"][0]["examples"] = [example("x1", "case", known["P6"].text, ["P6"])]
    plan = compiled(task_compiler(authors={"t1": reply}))
    assert plan.targets[0].chunks[0].examples == []
    assert any("it comes from a practice task, which it would give away" in w
               for w in plan.warnings)


def test_a_picture_goes_on_the_chunk_whose_points_cite_its_block():
    plan = compiled(recording_compiler())
    pictures = [(c.id, e.id, e.media, e.cites) for c in plan.targets[0].chunks
                for e in c.examples if e.picture]
    assert pictures == [("t1c2", "t1c2x1", ["I1"], ["P5"])]
    assert validate_v3(plan, recording_source()) == []


def test_a_recording_no_task_or_question_plays_is_reported_and_its_words_never_said():
    reply = copy.deepcopy(RECORDING_AUTHOR)
    reply["chunks"][0]["points"][0]["text"] += f" It says: {SENTENCE}"
    model = recording_compiler(authors={"t1": reply})
    plan = compiled(model)
    assert SENTENCE not in _said(plan.targets[0].chunks[0])
    assert any("recording A1" in w and "is never shown" in w for w in plan.warnings)
    assert "says recording A1's words before the learner hears it" in _repairs(model)[0]
    assert validate_v3(plan, recording_source()) == []


def test_media_rules_join_the_prompt_only_where_a_block_links_media():
    with_media = recording_compiler()
    compiled(with_media)
    assert all(system.startswith(f"{AUTHOR_SYSTEM}\n\n{MEDIA_RULES}")
               for s, system, _m in with_media.calls if s == "author")
    plain = articles_compiler()
    compiled(plain)
    assert [system for s, system, _m in plain.calls if s == "author"] == [AUTHOR_SYSTEM]


def test_a_target_whose_reply_is_never_readable_is_taught_from_its_blocks_with_no_check():
    broken = json.JSONDecodeError("Expecting ','", "{", 0)
    model = articles_compiler(authors={"t1": broken})
    plan = compiled(model)
    [target] = plan.targets
    known = articles_source().by_id()
    assert [[p.text for p in c.points] for c in target.chunks] == [[known["P2"].text],
                                                                   [known["P3"].text]]
    assert target.checks() == []
    assert [(q.block_id, q.stage, q.key) for q in target.document_questions] == [
        ("P5", "practice", None)]
    assert plan.usage["degraded"]
    assert any("taught from its own blocks, with no check" in w for w in plan.warnings)
    # Fresh conversations, never the same one sent back again and again.
    assert model.stages().count("author") == ATTEMPTS * (
        int(LESSON["compile"]["freshAuthorAttempts"]) + 1)
    assert validate_v3(plan, articles_source()) == []


def test_a_cut_off_author_reply_is_asked_for_afresh_and_compactly():
    model = articles_compiler(authors={"t1": [ReplyTruncated("6000 tokens written"),
                                              copy.deepcopy(ARTICLES_AUTHOR)]})
    plan = compiled(model)
    authors = [(system, messages) for (stage, system, _m), (_s, messages)
               in zip(model.calls, model.conversations, strict=True) if stage == "author"]
    assert len(authors) == 2 and AUTHOR_COMPACT in authors[1][0]
    assert [m["role"] for m in authors[1][1]] == ["user", "assistant"]
    assert not plan.usage["degraded"] and plan.targets[0].chunks[0].check is not None


def test_an_author_call_that_keeps_failing_is_taught_from_its_blocks():
    model = articles_compiler(authors={"t1": [TimeoutError()] * FAILS})
    plan = compiled(model)
    assert "t1: its author call failed" in plan.usage["degradedBy"]
    assert plan.targets[0].checks() == []


def test_a_chunk_taught_in_depth_with_nothing_worth_testing_has_no_check_and_no_repair():
    """TCY #2, #9: a chunk with nothing worth testing has no check; the tutor works through
    it with the learner, ungraded. Its author is never asked for one, nothing is warned,
    and code fills nothing in."""
    reply = copy.deepcopy(ARTICLES_AUTHOR)
    reply["chunks"][0]["check"] = None
    model = articles_compiler(authors={"t1": reply})
    plan = compiled(model)
    assert not any("has no check intent" in r for r in _repairs(model))
    assert plan.targets[0].chunks[0].check is None  # never filled in by code
    assert not any("has no check intent" in w for w in plan.warnings)


def test_a_target_taught_in_depth_that_nothing_decides_is_asked_for_once_then_reported():
    reply = copy.deepcopy(ARTICLES_AUTHOR)
    reply["targetCheck"] = None
    reply["documentQuestions"] = [
        {**q, "stage": "practice"} for q in reply.get("documentQuestions") or []]
    model = articles_compiler(authors={"t1": reply})
    plan = compiled(model)
    asked = [r for r in _repairs(model) if "t1: is taught in depth and nothing decides it" in r]
    assert asked and "leave it null only when the only check possible" in asked[0]
    assert any("t1: is taught in depth and nothing decides it" in w for w in plan.warnings)


def test_a_target_of_only_the_documents_questions_is_a_target():
    reply = copy.deepcopy(ARTICLES_PLAN)
    reply["sections"][2]["targetIds"] = ["t2"]
    reply["targets"][0]["sources"] = ["P2-P3"]
    reply["targets"].append(plan_entry("t2", ["P5-P6"], needs=["t1"]))
    first = copy.deepcopy(ARTICLES_AUTHOR)
    first["documentQuestions"] = []
    first["targetCheck"] = intent("They choose a or an for two words of their own.",
                                  "choose", [("Picks the article by the first sound", ["P2"])],
                                  uses="learner")
    plan = compiled(articles_compiler(plan=reply, authors={"t1": first, "t2": SECOND_AUTHOR}))
    assert plan.targets[1].chunks == [] and plan.targets[1].document_questions[0].graded
    assert validate_v3(plan, articles_source()) == []


# -- S5-S7. review, repair, settle -----------------------------------------------------------


def test_the_reviewer_reads_the_teaching_and_checks_never_the_authoring_context():
    model = articles_compiler()
    compiled(model)
    [(system, message)] = [(y, m) for s, y, m in model.calls if s == "review"]
    assert system == REVIEW_SYSTEM and "WRITE TARGET" not in message
    assert "TEACHING AND CHECKS" in message
    assert ("check t1c1k (choose, built on the learner's own words): They choose the "
            "article") in message
    assert "worked on its practice case" not in message
    assert "APPROVED DOCUMENT BLOCKS THE TARGET CITES" in message


def _finding(kind: str) -> dict:
    review = copy.deepcopy(CLEAN_REVIEW)
    if kind == "example":
        review["chunks"] = [{"id": "t1c1", "examples": [
            {"id": "t1c1x1", "instance": False, "problem": "it restates the rule"}]}]
    elif kind in ("echo", "trivial"):
        review["chunks"] = [{"id": "t1c1", "check": {kind: True, "problem": "..."}}]
    elif kind == "answerable":
        review["chunks"] = [{"id": "t1c1", "check": {"answerable": False,
                                                     "problem": "needs a reason"}}]
    elif kind == "unasked":
        review["chunks"] = [{"id": "t1c1", "check": {
            "unasked": ["t1c1k.2"], "problem": "the case asks only which article goes in"}}]
    elif kind == "unsupported":
        review["unsupportedPoints"] = [{"id": "t1c1p2", "claim": "an hour"}]
    elif kind == "order":
        review["order"] = [{"id": "t1c1p2", "claim": "the letter decides second",
                            "problem": "the document says the sound decides"}]
    return review


#: A repair that rewrites everything it can name: only the finding's field may be taken.
GREEDY_REPAIR = {
    "chunks": [{"id": "t1c1",
                "points": [{"id": "t1c1p1", "text": "CHANGED one.", "cites": ["P2"]},
                           {"id": "t1c1p2", "text": "The sound decides: an hour.",
                            "cites": ["P2"]}],
                "altAngle": "CHANGED angle.",
                "examples": [example("x1", "case", "an hour, a university", ["P2"],
                                     use="The sound decides.")],
                "check": intent("They choose the article for hour and university by sound.",
                                "choose", [("Chooses an hour and a university", ["P2"])])}],
    "targetCheck": intent("CHANGED target check.", "choose", [("CHANGED", ["P2"])]),
    "newChunks": [chunk("c9", [point("CHANGED new chunk.", ["P2"])])],
}


@pytest.mark.parametrize(("kind", "changed"), [
    ("example", "examples"), ("echo", "check"), ("trivial", "check"),
    ("answerable", "check"), ("unasked", "check"), ("unsupported", "point 2"),
    ("order", "point 2"),
])
def test_each_reviewer_finding_repairs_only_its_field(kind, changed):
    model = articles_compiler(reviews={"t1": [_finding(kind), CLEAN_REVIEW]},
                              repairs={"t1": copy.deepcopy(GREEDY_REPAIR)})
    plan = compiled(model)
    [repair] = _review_repairs(model)
    before = compiled(articles_compiler()).targets[0]
    after = plan.targets[0]
    first, was = after.chunks[0], before.chunks[0]
    assert len(after.chunks) == 1 and after.target_check is None
    assert first.alt_angle == was.alt_angle
    assert first.points[0].text == was.points[0].text
    assert (first.points[1].text != was.points[1].text) == (changed == "point 2")
    assert (first.examples != was.examples) == (changed == "examples")
    assert (first.check != was.check) == (changed == "check")
    assert any("changes no finding asked for were set aside" in w for w in plan.warnings)
    assert {"example": "not an instance", "echo": "repeating the points",
            "trivial": "nothing a learner could get wrong", "answerable": "does not give",
            "unasked": "never ask for all it judges, so no answer could show t1c1k.2",
            "unsupported": "do not support", "order": "out of the document's order"}[kind] in repair
    assert '"material"' not in repair  # the author wrote from the blocks; no need to resend
    assert validate_v3(plan, articles_source()) == []


def test_a_check_found_wanting_is_replaced_or_its_chunk_says_why_it_has_none():
    # ab-confirm3: DI's compile reported eight chunks "taught in depth and has no check",
    # their checks dropped on review with no reason given, and the lesson taught seven of
    # them in one floor. The repair now replaces such a check, or names why there can be
    # none; a null with no reason is set aside and the final review judges the check.
    assert 'null with "noCheck"' in REVIEW_REPAIR
    assert "When nothing in the chunk is worth testing it is null" in REVIEW_REPAIR
    reason = "Choosing the article by sound has nothing here a learner could get wrong apart."
    explained = articles_compiler(
        reviews={"t1": [_finding("echo"), CLEAN_REVIEW]},
        repairs={"t1": {"chunks": [{"id": "t1c1", "check": None, "noCheck": reason}]}},
    )
    plan = compiled(explained)
    assert plan.targets[0].chunks[0].check is None
    assert f"t1: t1c1 has no check, as its author says: {reason}" in plan.warnings
    bare = articles_compiler(
        reviews={"t1": [_finding("echo"), CLEAN_REVIEW]},
        repairs={"t1": {"chunks": [{"id": "t1c1", "check": None}]}},
    )
    plan = compiled(bare)
    # The final review passed the check it found wanting: it stays, never dropped unexplained.
    assert plan.targets[0].chunks[0].check is not None
    assert any("t1c1 check (null with no noCheck)" in w for w in plan.warnings)


def test_a_criterion_no_answer_to_the_asking_could_show_is_repaired_then_dropped():
    # Live, 5 Nov 2026, session e4a587d2: t2k's case was a friend's question naming two of
    # its three criteria, and no asking of it on that case reached the third until the
    # tutor asked past the case. The reviewer names such a criterion (unasked); the author
    # repairs the check, asking for every criterion; one the final review still finds is
    # dropped, and the check asks and judges the rest.
    assert "EVERY CRITERION ASKED" in REVIEW_SYSTEM and '"unasked": []' in REVIEW_SYSTEM
    assert "whose intent and case ask for every one of its criteria" in " ".join(
        REVIEW_REPAIR.split()
    )
    finding = _finding("unasked")
    model = articles_compiler(reviews={"t1": [finding, finding]}, repairs={"t1": {}})
    plan = compiled(model)
    [repair] = _review_repairs(model)
    assert ("- check t1c1k: its intent and case never ask for all it judges, so no answer "
            "could show t1c1k.2 (the case asks only which article goes in)") in repair
    check = plan.targets[0].chunks[0].check
    assert check is not None and [c.id for c in check.criteria] == ["t1c1k.1"]
    assert ("t1: t1c1k: t1c1k.2 dropped on review: its intent and case never ask for all "
            "it judges, so no answer could show") in plan.warnings
    assert validate_v3(plan, articles_source()) == []
    # A criterion id that is not the check's own is never read.
    stray = copy.deepcopy(CLEAN_REVIEW)
    stray["chunks"] = [{"id": "t1c1", "check": {"unasked": ["t9k.1"]}}]
    plan = compiled(articles_compiler(reviews={"t1": [stray]}))
    check = plan.targets[0].chunks[0].check
    assert check is not None and [c.id for c in check.criteria] == ["t1c1k.1", "t1c1k.2"]
    assert not any("review" in w for w in plan.warnings)


def test_a_target_check_finding_repairs_only_the_target_check():
    review = {**copy.deepcopy(CLEAN_REVIEW),
              "targetCheck": {"echo": True, "problem": "it repeats the point"}}
    better = intent("They make a polite request with could for a need of their own.",
                    "produce", [("Begins with could and names the action", ["P2"])],
                    uses="learner")
    repair = {"targetCheck": better,
              "chunks": [{"id": "t1c1", "check": None, "points": [
                  {"id": "t1c1p1", "text": "CHANGED", "cites": ["P2"]}]}]}
    plan = compiled(request_compiler(reviews={"t1": [review, CLEAN_REVIEW]},
                                     repairs={"t1": repair}))
    target = plan.targets[0]
    assert target.target_check.intent == better["intent"]
    assert target.chunks[0].check is not None
    assert target.chunks[0].points[0].text == REQUEST_AUTHOR["chunks"][0]["points"][0]["text"]


def test_a_figure_of_speech_the_final_review_finds_is_reported_once_and_kept():
    review = {**copy.deepcopy(CLEAN_REVIEW),
              "figures": [{"id": "t1c1p1", "phrase": "the letter is a red herring"}]}
    plan = compiled(articles_compiler(reviews={"t1": [review, review]}, repairs={"t1": {}}))
    said = [w for w in plan.warnings if "red herring" in w]
    assert said == ["t1: review: - t1c1p1: a figure of speech not in the document: "
                    "'the letter is a red herring'"]
    assert plan.targets[0].chunks[0].points[0].text == ARTICLES_AUTHOR["chunks"][0]["points"][0][
        "text"]


def test_the_reviewer_rejects_a_cause_the_blocks_do_not_give_and_a_case_of_its_own():
    # An exam fact, rule or number the blocks do not give is unsupported; natural
    # explanation from general knowledge passes (the CLAUDE.md document rule, 11 Nov 2026).
    assert ("A rule of the exam the blocks do not state is unsupported however familiar it "
            'sounds ("the three-second rule").') in REVIEW_SYSTEM
    assert "Natural explanation from general knowledge passes" in REVIEW_SYSTEM
    assert "each\n    second angle" not in REVIEW_SYSTEM  # prose: one line per paragraph
    assert "and each second angle (by its chunk's id)" in REVIEW_SYSTEM
    assert "credits the chart with a value or a ranking the chart does not show" in (
        REVIEW_SYSTEM)
    assert "Any other example or case that is not the document's own" in REVIEW_SYSTEM
    assert "a practice case that is an illustration is unfaithful too" in REVIEW_SYSTEM
    # A target with a picture example is reviewed beside the document's pictures: each
    # one's description, a reader's, and what the document says about it.
    model = recording_compiler()
    compiled(model)
    [message] = [m for s, _y, m in model.calls if s == "review"]
    assert "THE DOCUMENT'S PICTURES (a picture example, a picture case and what an" in message
    assert ("- I1, as a reader of the picture described it: A table with three rows: content, "
            "pronunciation and oral fluency.") in message
    assert "  [P5] Possible chunking:" in message
    plain = articles_compiler(authors={"t1": {**copy.deepcopy(ARTICLES_AUTHOR), "chunks": [
        {**copy.deepcopy(ARTICLES_AUTHOR["chunks"][0]), "check": None}]}})
    compiled(plain)
    assert all("THE DOCUMENT'S PICTURES" not in m for s, _y, m in plain.calls if s == "review")


def test_an_unfaithful_example_is_repaired_then_dropped_on_the_final_review():
    finding = {**copy.deepcopy(CLEAN_REVIEW), "chunks": [{"id": "t1c1", "examples": [
        {"id": "t1c1x1", "instance": True, "faithful": False,
         "problem": "the document's sentence says a university bus"}]}]}
    model = articles_compiler(reviews={"t1": [finding, finding]}, repairs={"t1": {}})
    plan = compiled(model)
    [repair] = _review_repairs(model)
    assert "- example t1c1x1: states what the document contradicts or does not give" in repair
    assert plan.targets[0].chunks[0].examples == []
    assert ("t1: t1c1x1 dropped on review: it states what the document contradicts or does "
            "not give") in plan.warnings
    assert validate_v3(plan, articles_source()) == []


def test_an_unfaithful_case_takes_its_check_on_the_final_review():
    finding = {**copy.deepcopy(CLEAN_REVIEW), "chunks": [{"id": "t1c1", "check": {
        "answerable": True, "echo": False, "trivial": False, "faithful": False,
        "problem": "the case poses as the exam's own item"}}]}
    plan = compiled(articles_compiler(reviews={"t1": [finding, finding]}, repairs={"t1": {}}))
    assert plan.targets[0].chunks[0].check is None
    assert any(w.startswith("t1: t1c1k removed on review (its practice case states what the "
                            "document contradicts or does not give)") for w in plan.warnings)


def test_a_second_angle_that_adds_a_cause_is_repaired_then_dropped():
    finding = {**copy.deepcopy(CLEAN_REVIEW), "unsupportedPoints": [
        {"id": "t1c1", "claim": "its first sound picks the article because examiners listen"}]}
    model = articles_compiler(reviews={"t1": [finding, finding]},
                              repairs={"t1": {"chunks": [{"id": "t1c1", "altAngle": "Say it."}]}})
    plan = compiled(model)
    [repair] = _review_repairs(model)
    assert "- t1c1 altAngle: its cited blocks do not support:" in repair
    # The repair's angle was reviewed again and still found wanting: it goes.
    assert plan.targets[0].chunks[0].alt_angle == ""
    assert "t1: t1c1 altAngle dropped on review: its blocks do not support it" in plan.warnings

    once = articles_compiler(reviews={"t1": [finding, CLEAN_REVIEW]},
                             repairs={"t1": {"chunks": [{"id": "t1c1", "altAngle": "Say it."}]}})
    assert compiled(once).targets[0].chunks[0].alt_angle == "Say it."


def test_a_final_not_an_instance_drops_the_example():
    finding = _finding("example")
    model = articles_compiler(reviews={"t1": [finding, finding]}, repairs={"t1": {}})
    plan = compiled(model)
    first = plan.targets[0].chunks[0]
    assert first.examples == []
    assert first.check is not None and first.check.uses == "learner"  # its words stay
    assert "t1: t1c1x1 dropped on review: not an instance of the idea" in plan.warnings
    assert validate_v3(plan, articles_source()) == []


@pytest.mark.parametrize("kind", ["echo", "trivial", "answerable"])
def test_a_final_echo_trivial_or_unanswerable_check_is_removed_and_nothing_replaces_it(kind):
    finding = _finding(kind)
    model = articles_compiler(reviews={"t1": [finding, finding]}, repairs={"t1": {}})
    plan = compiled(model)
    [target] = plan.targets
    assert target.chunks[0].check is None
    assert target.checks() == [] and target.target_check is None
    assert [q.id for q in target.document_questions] == ["t1q1"]  # the document's, unchanged
    assert any(w.startswith("t1: t1c1k removed on review") and "flows on unchecked" in w
               for w in plan.warnings)
    said = _said(plan).replace("document's own words", "")
    assert "own words" not in said and "explain" not in said.casefold().replace("explained", "")
    assert validate_v3(plan, articles_source()) == []


@pytest.mark.parametrize("kind", ["unsupported", "order"])
def test_a_final_unsupported_or_misordered_point_is_said_in_its_blocks_own_words(kind):
    finding = _finding(kind)
    plan = compiled(articles_compiler(reviews={"t1": [finding, finding]}, repairs={"t1": {}}))
    known = articles_source().by_id()
    point_ = plan.targets[0].chunks[0].points[1]
    assert point_.text == known["P2"].text and point_.board == []
    assert validate_v3(plan, articles_source()) == []


def test_a_section_fact_is_repaired_by_the_target_built_from_its_block():
    found = {**copy.deepcopy(CLEAN_REVIEW), "missingFacts": [
        {"blockId": "P2", "fact": "the sound, not the letter, decides"},
        {"blockId": "P1", "fact": "the title"},  # not a block this review checks
    ]}
    added = {"newChunks": [chunk("c2", [point("The letter does not decide: an hour.",
                                              ["P2"])])]}
    model = articles_compiler(reviews={"t1": [found, CLEAN_REVIEW]}, repairs={"t1": added})
    plan = compiled(model)
    [repair] = _review_repairs(model)
    assert "P2: not taught, shown or kept as reference" in repair and "the title" not in repair
    assert [c.id for c in plan.targets[0].chunks] == ["t1c1", "t1c2"]
    assert model.stages().count("review") == 2


def test_a_target_no_review_passed_is_taught_from_its_blocks():
    model = articles_compiler(reviews={"t1": [TimeoutError()] * FAILS})
    plan = compiled(model)
    assert "t1: its review failed" in plan.usage["degradedBy"]
    assert plan.targets[0].checks() == []


def test_a_repair_call_that_keeps_failing_keeps_the_text_its_review_read():
    finding = _finding("echo")
    model = articles_compiler(reviews={"t1": [finding, CLEAN_REVIEW]},
                              repairs={"t1": [TimeoutError()] * FAILS})
    plan = compiled(model)
    assert "t1: its review repair failed" in plan.usage["degradedBy"]
    assert plan.targets[0].chunks[0].check is not None


def test_a_review_that_finds_every_point_unsupported_teaches_the_target_from_its_blocks():
    review = {**copy.deepcopy(CLEAN_REVIEW), "unsupportedPoints": [
        {"id": "t1c1p1", "claim": "x"}, {"id": "t1c1p2", "claim": "y"}]}
    plan = compiled(articles_compiler(reviews={"t1": [review, review]}, repairs={"t1": {}}))
    assert any("found none of its points supported" in w for w in plan.warnings)
    assert plan.targets[0].checks() == []


# -- S8. fidelity ----------------------------------------------------------------------------


def test_the_fidelity_numbers_bind_a_unit_in_the_same_clause_only():
    page = ("Timing\nYou have 25 seconds to study. Speak for 30–40 seconds.\n"
            "Give two or three key points.\nUsually 5, then the questions.\n"
            "Sales rose in 2010.\n")
    src = from_sources([{"id": "page-1", "text": page}], title="Timing", locale="en")
    numbers = {n["value"]: (n["forms"], n["units"]) for n in fidelity_numbers(src)}
    assert numbers["25"] == ([], ["time"])
    assert numbers["30"] == ([], ["time"]) and numbers["40"] == ([], ["time"])
    # "points" names a score and the items of a list: both classes.
    assert numbers["2"] == (["two"], ["score", "count"])
    assert numbers["3"] == (["three"], ["score", "count"])
    assert numbers["5"] == ([], [])  # the comma ends its clause before "questions"
    assert numbers["2010"] == ([], [])
    assert list(numbers) == sorted(numbers, key=float)


def test_fidelity_sequences_keep_only_lists_found_in_their_blocks_in_order():
    src = articles_source()
    declared = [
        {"items": ["a before a consonant sound", "an before a vowel sound"], "cites": ["P2"]},
        {"items": ["an before a vowel sound", "a before a consonant sound"], "cites": ["P2"]},
        {"items": ["an hour", "a university"], "cites": ["P5"]},  # not in P5
        {"items": ["an hour"], "cites": ["P2"]},  # one item is no order
        {"items": ["an hour", "a university"], "cites": ["P2", "P9"]},
    ]
    sequences = fidelity_of(src, declared)["sequences"]
    assert [(s["id"], s["items"], s["cites"]) for s in sequences] == [
        ("s1", ["a before a consonant sound", "an before a vowel sound"], ["P2"]),
        ("s2", ["an hour", "a university"], ["P2"]),
    ]


def test_the_documents_lists_and_tables_are_its_sequences_a_tables_header_aside():
    import documents

    src = documents.source("PTE_Describe_Image_Lesson_2026", "blocks")
    sequences = [(s["items"], s["cites"]) for s in fidelity_of(src, [])["sequences"]]
    assert (["Content", "Pronunciation", "Oral fluency"], ["P14", "P15", "P16"]) in sequences
    assert any(items[0].startswith("Usually 5") for items, _cites in sequences)
    assert not any("Criterion" in items for items, _cites in sequences)


# -- the compile as a whole ------------------------------------------------------------------


def test_the_compiler_writes_no_explain_back_scaffold_or_illustrative_drill():
    """``grep -R "EXPLAIN_BACK\\|scaffold\\|illustrative" ta/lesson/compiler.py`` finds
    nothing."""
    text = COMPILER.read_text(encoding="utf-8")
    assert re.search(r"EXPLAIN_BACK|scaffold|illustrative", text) is None


def test_a_clean_compile_is_not_degraded_and_repairs_nothing():
    model = articles_compiler()
    plan = compiled(model)
    assert plan.usage["degraded"] is False and plan.usage["degradedBy"] == []
    assert plan.usage["repaired"] == [] and plan.warnings == []
    assert model.stages() == ["plan", "openingWrite", "opening", "author", "review"]


@pytest.mark.parametrize("stage", ["plan", "author", "review"])
@pytest.mark.parametrize("status", [401, 402])
def test_a_refusal_no_retry_can_change_refuses_the_lesson_at_once(stage, status):
    class Refused(Exception):
        status_code = status

    model = articles_compiler()
    if stage == "plan":
        model.replies["plan"] = Refused()
    elif stage == "author":
        model.authors["t1"] = Refused()
    else:
        model.reviews["t1"] = Refused()
    with pytest.raises(CallRefused, match=f"HTTP {status}"):
        compiled(model)
    assert model.stages().count(stage) == 1


def test_only_a_failure_a_later_try_can_change_is_tried_again():
    model = articles_compiler(authors={"t1": [TimeoutError(), copy.deepcopy(ARTICLES_AUTHOR)]})
    plan = compiled(model)
    assert model.stages().count("author") == 2 and not plan.usage["degraded"]


def test_the_compile_is_refused_when_the_finished_plan_fails_its_document(monkeypatch):
    monkeypatch.setattr(compiler_module, "validate_v3", lambda b, s: ["target t1: broken"])
    with pytest.raises(CompileError, match="failed 1 check.*broken"):
        compiled(articles_compiler())


def test_a_task_the_reader_cannot_prepare_is_withheld_and_the_lesson_still_prepares():
    page = ARTICLES_PAGE + (
        "Practice Task 1\nTutor: Play the recording and wait.\n"
        "What is the speaker's main point?\nA Birds. B Trees. C Rivers. D Roads.\nKey: B.\n"
    )
    src = from_sources([{"id": "page-1", "text": page}], title="Articles", locale="en")
    model = articles_compiler()
    model.src = src
    plan = compiled(model)
    listed = {b for section in plan.sections for b in section.block_ids}
    held = [p.id for p in src.paragraphs if p.id not in listed]
    assert held and all(p.id in held for p in src.paragraphs if p.text == "Key: B.")
    assert any(w.startswith("tasks: Practice Task 1: has a stimulus but no instruction")
               for w in plan.warnings)
    assert all("Key: B." not in message for _stage, _sys, message in model.calls)


def test_compiling_is_a_coroutine_a_worker_awaits():
    model = articles_compiler()
    plan = asyncio.run(compile_lesson(model.src, model=model))
    assert plan.targets and isinstance(plan.usage["wallSeconds"], float)


# -- one idea a chunk (the floors lane, 5 Nov 2026) -------------------------------------------


def _two_ideas() -> dict:
    review = copy.deepcopy(CLEAN_REVIEW)
    review["chunks"] = [{"id": "t1c1", "oneIdea": False,
                         "ideas": "a or an by sound; the sound, not the letter, decides"}]
    return review


#: The repair that splits t1c1: the article by sound, then the sound over the letter, each
#: with a check of its own on the learner's own words.
SPLIT = {"split": [{"id": "t1c1", "chunks": [
    chunk("c1", [point("Use a before a consonant sound and an before a vowel sound.", ["P2"])],
          check=intent("They choose the article for two words of their own.", "choose",
                       [("Chooses a before a consonant sound and an before a vowel sound",
                         ["P2"])], uses="learner")),
    chunk("c2", [point("It is the sound that counts, not the letter: an hour, a university.",
                       ["P2"])],
          examples=[example("x1", "case", "She waited an hour for a university bus.", ["P3"],
                            use="Hour starts with a vowel sound.")],
          check=intent("They say which first sound decides the article for a word of "
                       "their own whose letter misleads.", "choose",
                       [("Says the first sound, not the first letter, decides", ["P2"])],
                       uses="learner")),
]}]}


def test_a_chunk_found_to_teach_two_ideas_is_split_into_one_chunk_each() -> None:
    model = articles_compiler(reviews={"t1": [_two_ideas(), CLEAN_REVIEW]},
                              repairs={"t1": copy.deepcopy(SPLIT)})
    plan = compiled(model)
    [repair] = _review_repairs(model)
    assert "chunk t1c1: teaches more than one idea; split it into one chunk per idea" in repair
    assert '"split"' in repair
    target = plan.targets[0]
    assert [c.id for c in target.chunks] == ["t1c1", "t1c2"]
    assert [len(c.points) for c in target.chunks] == [1, 1]
    assert all(c.check is not None and c.check.uses == "learner" for c in target.chunks)
    # The document's question placed on the target stays where it was.
    assert target.document_questions[0].stage == "mastery"
    assert validate_v3(plan, articles_source()) == []


def test_a_split_no_review_asked_for_is_set_aside_and_one_idea_is_read_only_of_a_check() -> None:
    review = copy.deepcopy(CLEAN_REVIEW)
    review["chunks"] = [{"id": "t1c1", "check": {"echo": True, "problem": "it repeats"}}]
    model = articles_compiler(reviews={"t1": [review, CLEAN_REVIEW]},
                              repairs={"t1": copy.deepcopy(SPLIT)})
    plan = compiled(model)
    assert len(plan.targets[0].chunks) == 1
    assert any("t1c1 split" in w and "set aside" in w for w in plan.warnings)
    from tutor_agent.lesson.compiler import _read_review

    target = {"chunks": [{"id": "t1c1", "points": [], "examples": [], "check": None},
                         {"id": "t1c2", "points": [], "examples": [],
                          "check": {"id": "t1c2k", "criteria": []}}],
              "targetCheck": None}
    read = _read_review({"chunks": [{"id": "t1c1", "oneIdea": False, "ideas": "two"},
                                    {"id": "t1c2", "oneIdea": False, "ideas": "three"}]},
                        target, [])
    assert read.several_ideas == {"t1c2": "three"} and not read.clean
