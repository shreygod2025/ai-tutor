"""Blueprint v3: the plan's models, what code sets, and every rule of ``validate_v3`` held and
broken (V1-V17; V10 is ``check_gaps``, V17 ``stated_checks``).

The two hand-written fixtures under ``fixtures/plans`` are the redesign's shared test
currency. ``describe-image.v3.json`` holds Describe Image's t1-t4 and t10, the worked
example with its task, with M1 (the bar chart) as t1's picture example; ``read-aloud.v3.json``
holds Read Aloud's t1-t3. Their content is the production v2 plans' (session 30b8ffda's
Describe Image plan, and the compiled Read Aloud plan of the p6ab pipeline run), rewritten
to 1.3: points from the explain points, real instances as examples, check intents and
criteria in place of items. What code sets in them (source roles, material, the task, the
fidelity numbers) is what the helpers here compute.

Each fixture is written against the repo's blocks reading of its PDF (``fixtures/
documents``, read as ``documents.source(name, "blocks")``; ``sourceDigest`` is that
reading's) and covers part of the document: its source is that reading cut to the blocks
of the fixture's sections (``fixture``). The block ids are that reading's, so Describe
Image's differ from production's: production's P7 ("Understand the task") is P11 here, its
P53 (the worked example's chart) is P65.

Rules a fixture cannot show (a document's own question, a recording) are shown on two
small documents built here.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

import documents
from support import ARTICLES_QUESTION, articles_source
from tutor_agent.lesson.blueprint import (
    CASE_CHECK_KINDS,
    CASE_KINDS,
    CHECK_KINDS,
    EXAMPLE_KINDS,
    ILLUSTRATION,
    QUOTED_KINDS,
    RETIRED_KINDS,
    SOURCE_ROLES,
    UNCHECKED,
    BlueprintV3,
    Chunk,
    Misconception,
    Point,
    TargetV3,
    block_source_role,
    case_required,
    check_gaps,
    chunk_in_depth,
    chunk_material,
    chunk_stated,
    deciding_check,
    later_blocks,
    plan_secrets,
    slashed_alternatives,
    source_facts,
    source_role_of,
    target_rules,
    target_stated,
    task_blocks_of,
    validate_v3,
)
from tutor_agent.lesson.pedagogy import Evidence, Move, TargetState
from tutor_agent.lesson.pedagogy.assessment import Assessment, Credit
from tutor_agent.lesson.pedagogy.state import CheckRecord, ChunkRecord
from tutor_agent.lesson.pedagogy.target import (
    CheckView,
    ChunkView,
    CriterionView,
    TargetView,
)
from tutor_agent.lesson.source import LessonSource, from_sources
from tutor_agent.lesson.task_extract import extract_tasks
from tutor_agent.limits import ENUMS, LESSON

PLANS = Path(__file__).resolve().parent / "fixtures" / "plans"
#: Each fixture's PDF, by the name of its reading under ``fixtures/documents``.
DOCUMENTS = {
    "describe-image": "PTE_Describe_Image_Lesson_2026",
    "read-aloud": "PTE_Read_Aloud_Concise_Chapter-3",
}
NAMES = tuple(DOCUMENTS)

Plan = dict[str, Any]


# -- loading the fixtures --------------------------------------------------------------


def stored(name: str) -> Plan:
    """The fixture as stored JSON, fresh for every caller to change."""
    return json.loads((PLANS / f"{name}.v3.json").read_text(encoding="utf-8"))


def reading(name: str) -> LessonSource:
    """The whole document as the repo reads it into blocks."""
    return documents.source(DOCUMENTS[name], "blocks")


def cut(source: LessonSource, plan: Plan) -> LessonSource:
    """``source`` cut to the blocks of ``plan``'s sections, with the media they link, each
    described as the plan's media describe it: what prepare's ``understand_media`` gives a
    picture before the compile reads it (the repo's readings carry no description)."""
    wanted = {block for section in plan["sections"] for block in section["blockIds"]}
    paragraphs = tuple(p for p in source.paragraphs if p.id in wanted)
    about = {m["id"]: m.get("about") or "" for m in plan.get("media") or []}
    return replace(source, paragraphs=paragraphs, media=tuple(
        replace(m, about=m.about or about.get(m.id, ""))
        for m in source.media_of(p.id for p in paragraphs)
    ))


def fixture(name: str) -> tuple[BlueprintV3, LessonSource]:
    """A fixture's plan and the part of its document it covers."""
    plan = stored(name)
    return BlueprintV3.model_validate(plan), cut(reading(name), plan)


def settled(plan: Plan, source: LessonSource) -> Plan:
    """``plan`` with every chunk's material as code sets it, after a test changed what a
    chunk cites."""
    model = BlueprintV3.model_validate(plan)
    secrets = plan_secrets(source, model.tasks())
    for target in plan["targets"]:
        chunks = [Chunk.model_validate(chunk) for chunk in target["chunks"]]
        for raw, chunk in zip(target["chunks"], chunks, strict=True):
            material = chunk_material(chunk, source, secrets,
                                      later=later_blocks(chunks, chunk.id))
            raw["material"] = material.model_dump(by_alias=True)
    return plan


def problems_after(name: str, change: Callable[[Plan], Any], *,
                   settle: bool = True) -> list[str]:
    """``validate_v3`` on fixture ``name`` after ``change``; its material is set again by
    code unless the change is to material itself."""
    plan = stored(name)
    source = cut(reading(name), plan)
    change(plan)
    if settle:
        plan = settled(plan, source)
    return validate_v3(BlueprintV3.model_validate(plan), source)


def target_of(plan: Plan, target_id: str) -> Plan:
    return next(t for t in plan["targets"] if t["id"] == target_id)


def chunk_of(plan: Plan, chunk_id: str) -> Plan:
    return next(c for t in plan["targets"] for c in t["chunks"] if c["id"] == chunk_id)


def found(problems: list[str], *parts: str) -> bool:
    """A problem names every one of ``parts``."""
    return any(all(part in problem for part in parts) for problem in problems)


# -- two small documents for what the fixtures do not hold -------------------------------


def _target(tid: str, sources: list[tuple[str, str]], **fields: Any) -> Plan:
    return {
        "id": tid, "kind": "know", "capability": "Choose a or an from the sound that follows",
        "evidence": "Names the article for a word and the sound that decides it",
        "focus": "meaning", "needs": [], "difficulty": "foundation", "priority": "core",
        "displayTitle": "", "sourceHeading": "", "bridge": "",
        "sources": [{"blockId": b, "role": r} for b, r in sources],
        "chunks": [], "targetCheck": None, "documentQuestions": [], "misconceptions": [],
        "tasks": [], **fields,
    }


def _plan(source: LessonSource, sections: list[Plan], targets: list[Plan],
          media: list[Plan] | None = None) -> Plan:
    return {
        "schemaVersion": LESSON["blueprintSchemaVersion"],
        "compilerVersion": LESSON["compilerVersion"],
        "pedagogyVersion": LESSON["pedagogy"]["policyVersion"],
        "sourceDigest": source.digest, "locale": "en", "title": source.title,
        "goal": "A goal", "sections": sections, "targets": targets,
        "media": media or [],
    }


def articles_plan() -> tuple[Plan, LessonSource]:
    """The articles page (``support.articles_source``: P1 heading, P2 the rule, P3 its
    example, P4 heading, P5 the document's question, P6 its answer) as a v3 plan whose one
    target asks the document's question at mastery, keyed by P6."""
    source = articles_source()
    known = source.by_id()
    chunk = {
        "id": "t1c1",
        "points": [{"id": "t1c1p1", "cites": ["P2"],
                    "text": "Use a before a consonant sound and an before a vowel sound."}],
        "check": {"id": "t1c1k", "kind": "apply", "uses": "t1c1kc",
                  "intent": "They say which sound decides each article in the sentence.",
                  "case": {"id": "t1c1kc", "kind": "sample_answer", "cites": ["P3"],
                           "text": "She waited an hour for a university bus."},
                  "criteria": [{"id": "t1c1k.1", "cites": ["P2", "P3"],
                                "says": "Says hour opens on a vowel sound, so an"}]},
    }
    question = {
        "id": "t1q1", "blockId": "P5", "prompt": ARTICLES_QUESTION, "stage": "mastery",
        "key": {"expected": "an", "accept": [], "criteria": ["Chooses an"], "cites": ["P6"]},
    }
    target = _target(
        "t1", [(b, block_source_role(known[b])) for b in ("P2", "P3", "P5", "P6")],
        chunks=[chunk], documentQuestions=[question],
    )
    sections = [
        {"blockIds": ["P1"], "heading": "Articles: a and an", "treatment": "skip",
         "reason": "The title restates the topic."},
        {"blockIds": ["P2", "P3"], "heading": "Articles: a and an", "treatment": "in_depth",
         "reason": "The rule the lesson turns on.", "targetIds": ["t1"]},
        {"blockIds": ["P4", "P5", "P6"], "heading": "Questions",
         "treatment": "through_practice", "reason": "The document's own question.",
         "targetIds": ["t1"]},
    ]
    return settled(_plan(source, sections, [target]), source), source


#: P1 heading, P2 what to listen for (with picture I1), P3 heading, P4 the document's
#: question, which plays recording A1.
LISTENING_PAGE = """## Listening for detail
Listen for the one thing the speaker asks of students. {{media:I1}}
## Questions
What does the speaker ask students to bring to the library tomorrow? {{media:A1}}
"""
RECORDING = "Please bring your student card to the library tomorrow."


def listening_plan() -> tuple[Plan, LessonSource]:
    """A page whose taught block links a picture and whose question plays a recording."""
    source = from_sources([{
        "id": "page-1", "text": LISTENING_PAGE,
        "media": [{"id": "I1", "kind": "image", "about": "A library desk with a sign."},
                  {"id": "A1", "kind": "audio", "about": RECORDING}],
    }], title="Listening", locale="en")
    known = source.by_id()
    prompt = "What does the speaker ask students to bring to the library tomorrow?"
    target = _target(
        "t1", [(b, block_source_role(known[b])) for b in ("P1", "P2", "P3", "P4")],
        chunks=[{"id": "t1c1",
                 "points": [{"id": "t1c1p1", "cites": ["P2"],
                             "text": "Listen for the one thing the speaker asks of students."}],
                 "examples": [{"id": "t1c1x1", "kind": "picture", "media": ["I1"],
                               "cites": ["P2"], "use": "Where the speaker is."}]}],
        documentQuestions=[{"id": "t1q1", "blockId": "P4", "prompt": prompt,
                            "stage": "practice", "media": ["A1"]}],
    )
    sections = [
        {"blockIds": ["P1", "P2"], "heading": "Listening for detail", "treatment": "brief",
         "reason": "What to listen for.", "targetIds": ["t1"]},
        {"blockIds": ["P3", "P4"], "heading": "Questions", "treatment": "through_practice",
         "reason": "The document's own question.", "targetIds": ["t1"]},
    ]
    media = [{"id": m.id, "kind": m.kind, "about": m.about} for m in source.media]
    return settled(_plan(source, sections, [target], media), source), source


def small_problems(build: Callable[[], tuple[Plan, LessonSource]],
                   change: Callable[[Plan], Any] = lambda _plan: None) -> list[str]:
    plan, source = build()
    change(plan)
    return validate_v3(BlueprintV3.model_validate(settled(plan, source)), source)


# -- the fixtures -----------------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_each_fixture_is_a_v3_plan_its_document_holds_with_nothing_left_to_check(
    name: str,
) -> None:
    plan, source = fixture(name)
    assert plan.schema_version == LESSON["blueprintSchemaVersion"]
    assert plan.compiler_version == LESSON["compilerVersion"]
    # The policy is runtime only: a plan keeps the policy version it was compiled under,
    # and a newer policy teaches it as it is, with no re-plan.
    assert plan.pedagogy_version.startswith("tcy.tutor.pedagogy.")
    assert plan.source_digest == reading(name).digest
    assert validate_v3(plan, source) == []
    assert check_gaps(plan) == []
    again = BlueprintV3.model_validate(json.loads(plan.model_dump_json(by_alias=True)))
    assert again == plan


@pytest.mark.parametrize("name", NAMES)
def test_what_code_sets_in_a_fixture_is_what_code_computes(name: str) -> None:
    plan, source = fixture(name)
    secrets = plan_secrets(source, plan.tasks())
    known = source.by_id()
    for target in plan.targets:
        assert [r.role for r in target.sources] == [
            block_source_role(known[r.block_id]) for r in target.sources
        ]
        for chunk in target.chunks:
            assert chunk.material == chunk_material(
                chunk, source, secrets, later=later_blocks(target.chunks, chunk.id),
            )
    extracted = {e.task.id: e.task for e in extract_tasks(reading(name)) if e.task}
    for task in plan.tasks():
        assert task.model_copy(update={"board": ""}) == extracted[task.id]


def test_describe_image_holds_the_cases_the_other_lanes_need() -> None:
    plan, source = fixture("describe-image")
    t1, t2, t3, t4, t10 = plan.targets
    # The worked example's chart is the practice case t1c2k is worked on, not an example
    # the tutor explains first.
    chart = t1.chunks[1].check.case
    assert (chart.id, chart.kind, chart.media, chart.cites) == ("t1c2kc", "picture", ["M1"],
                                                                ["P65"])
    assert t1.chunks[1].examples == [] and t1.chunks[1].check.uses == "t1c2kc"
    assert plan.media_by_id()["M1"].about and source.media_by_id()["M1"].about
    # A brief chunk is taught and flows on; an in-depth one has its check on the chart.
    assert t1.chunks[0].check is None and not chunk_in_depth(t1.chunks[0], plan.sections)
    # A brief target has no check; later chunks' checks are worked on the chart t1c2k put
    # up, and every target check, the document holding no other case, on the learner's own
    # words: nothing is made for the lesson.
    assert t2.checks() == [] and deciding_check(t2) == ""
    assert {c.uses for t in (t3, t4) for c in t.checks()
            if c is not t.target_check} == {"t1c2kc"}
    assert [(t.target_check.uses, t.target_check.case) for t in (t1, t3, t4)] == [
        ("learner", None), ("learner", None), ("learner", None)
    ]
    assert [c.id for t in plan.targets for c in t.cases()] == ["t1c2kc"]
    # A demonstration the tutor explains stays an example, with no check built on it.
    assert [e.id for e in t3.examples()] == ["t3c2x1"]
    assert [c.id for c in t4.checks()] == ["t4c1k", "t4c2k", "t4k"]
    # The worked example only runs its task, which decides it.
    assert t10.chunks == [] and [t.id for t in t10.tasks] == ["T1"]
    assert t10.tasks[0].role == "worked" and t10.tasks[0].stimulus.media == ["M1"]
    assert deciding_check(t10) == "T1"
    assert {k.kind for t in plan.targets for k in t.checks()} <= set(CHECK_KINDS)
    assert source.media_of(["P65"])[0].id == "M1"


def test_read_aloud_holds_each_kind_of_check_and_nothing_made() -> None:
    plan, _source = fixture("read-aloud")
    t1, t2, t3 = plan.targets
    assert all(chunk.check is None for chunk in t1.chunks) and t1.target_check is None
    # t2's checks are worked on the document's own readings (the broken one, a sample of
    # another part, and the fluent sentence), and the target check on the learner's own
    # reading aloud.
    assert [(c.id, c.kind, c.uses) for c in t2.checks()] == [
        ("t2c1k", "apply", "t2c1kc"), ("t2c2k", "predict", "t2c2kc"),
        ("t2k", "apply", "learner")]
    assert [(c.id, c.kind, c.cites) for c in t2.cases()] == [
        ("t2c1kc", "sample_answer", ["P18"]), ("t2c2kc", "passage", ["P19"])]
    assert [(c.id, c.kind) for c in t3.cases()] == [("t3c1kc", "pair"), ("t3kc", "passage")]
    assert t2.examples() == [] and t3.examples() == []
    # t3c2k is worked on the pair t3c1k put up; the perform check reads its own passage.
    assert t3.chunks[1].check.uses == "t3c1kc"
    assert t3.target_check is not None and t3.target_check.kind == "perform"
    assert t3.target_check.uses == "t3kc"
    assert [s.items for s in plan.fidelity.sequences] == [
        ["Content", "Pronunciation", "Oral Fluency"]
    ]


# -- the models -------------------------------------------------------------------------


def test_the_enums_come_from_limits() -> None:
    assert EXAMPLE_KINDS == tuple(ENUMS["exampleKind"])
    assert CHECK_KINDS == tuple(ENUMS["checkKind"]) and "recall" not in CHECK_KINDS
    assert set(QUOTED_KINDS) == set(EXAMPLE_KINDS) - {"picture", ILLUSTRATION}
    # The tutor's own illustration is an example only, never a practice case.
    assert set(CASE_KINDS) == set(EXAMPLE_KINDS) - {ILLUSTRATION}
    # Nothing is made for the lesson as a case: the retired made kind stays retired.
    assert set(RETIRED_KINDS) == set(LESSON["compile"]["retiredInstanceKinds"]) == {"made"}
    assert not set(RETIRED_KINDS) & set(EXAMPLE_KINDS)
    # The current plan number is a v3 plan's.
    current = BlueprintV3.model_validate(stored("read-aloud"))
    assert current.schema_version == LESSON["blueprintSchemaVersion"]


def test_a_plan_of_another_shape_number_is_not_a_v3_plan() -> None:
    plan = stored("read-aloud")
    with pytest.raises(ValidationError, match="schemaVersion"):
        BlueprintV3.model_validate({**plan, "schemaVersion": 2})


def test_the_models_hold_each_field_to_its_shape() -> None:
    with pytest.raises(ValidationError, match="scaffold"):
        Misconception.model_validate({"id": "t1m1", "wrongIdea": "x", "scaffold": "y"})
    with pytest.raises(ValidationError, match="cites the blocks"):
        Point.model_validate({"id": "t1c1p1", "text": "A point", "cites": []})
    with pytest.raises(ValidationError, match="at least one point"):
        Chunk.model_validate({"id": "t1c1", "points": []})
    with pytest.raises(ValidationError, match="example kind"):
        Chunk.model_validate({"id": "t1c1", "points": [
            {"id": "t1c1p1", "text": "A point", "cites": ["P1"]}],
            "examples": [{"id": "t1c1x1", "kind": "illustrative", "text": "x"}]})
    with pytest.raises(ValidationError, match="teaches no chunk and runs no task"):
        TargetV3.model_validate(_target("t1", [("P1", "teach")]))


def v2_shaped(number: int) -> Plan:
    """A plan as the v2 compiler stored it over ``support.articles_source``: one target of
    explain points, examples with an origin, pre-written items (a guided one with its
    half-built start, the document's question at mastery) and a misconception's scaffold
    and retry item, under schema ``number``."""
    key = {"expected": "an", "accept": ["an"], "criteria": ["Chooses an"], "cites": ["P6"]}
    return {
        "schemaVersion": number, "compilerVersion": LESSON["compilerVersion"],
        "pedagogyVersion": "tcy.tutor.pedagogy.v2",
        "sourceDigest": articles_source().digest,
        "title": "Articles", "goal": "Choose a or an by sound", "locale": "en",
        "gist": "Today is about a and an: the sound after them decides, and you hear it.",
        "sections": [
            {"blockIds": ["P1"], "heading": "Articles: a and an", "treatment": "skip",
             "reason": "The title restates the topic."},
            {"blockIds": ["P2", "P3"], "heading": "Articles: a and an",
             "treatment": "in_depth", "reason": "The rule the lesson turns on.",
             "targetIds": ["t1"]},
            {"blockIds": ["P4", "P5", "P6"], "heading": "Questions",
             "treatment": "through_practice", "reason": "The document's own question.",
             "targetIds": ["t1"]},
        ],
        "targets": [{
            "id": "t1", "kind": "know",
            "capability": "Choose a or an from the sound that follows",
            "evidence": "Names the article for a word and says which sound decides it",
            "focus": "meaning", "needs": [], "difficulty": "foundation", "priority": "core",
            "displayTitle": "A or an: listen to the sound",
            "sources": [{"blockId": "P2", "role": "teach"}, {"blockId": "P3", "role": "example"},
                        {"blockId": "P5", "role": "practice"},
                        {"blockId": "P6", "role": "reference"}],
            "explain": [{
                "id": "t1e1", "cites": ["P2"],
                "point": "Use a before a consonant sound and an before a vowel sound.",
            }],
            "examples": [{"text": "She waited an hour for a university bus.",
                          "origin": "source", "cites": ["P3"], "point": "t1e1",
                          "use": "Hour starts with a vowel sound, university does not."}],
            "items": [
                {"id": "t1i2", "stage": "guided", "origin": "grounded", "kind": "explain",
                 "point": "t1e1", "prompt": "Why is it an hour?",
                 "scaffold": "Say hour aloud. Its first sound is...",
                 "key": {"expected": "Hour starts with a vowel sound.", "cites": ["P2"],
                         "criteria": ["Says the first sound is a vowel sound"]}},
                {"id": "t1i4", "stage": "mastery", "origin": "source", "kind": "choose",
                 "prompt": ARTICLES_QUESTION, "key": key},
            ],
            "misconceptions": [{"id": "t1m1", "wrongIdea": "The letter decides the article",
                                "cites": ["P2"], "scaffold": "Listen: university starts with you.",
                                "retryItem": "t1i2"}],
            "tasks": [],
        }],
    }


def test_a_v2_plan_is_refused_under_its_own_number_or_the_current_one() -> None:
    """A stored v2 plan is not a v3 plan, whether it carries schema 2 or the current number:
    its explain points, items, frames and example origins are refused, never taught."""
    with pytest.raises(ValidationError, match="schemaVersion"):
        BlueprintV3.model_validate(v2_shaped(2))
    with pytest.raises(ValidationError) as refused:
        BlueprintV3.model_validate(v2_shaped(LESSON["blueprintSchemaVersion"]))
    fields = {str(error["loc"][-1]) for error in refused.value.errors()}
    assert {"explain", "items"} <= fields


# -- what code sets ---------------------------------------------------------------------


def test_source_role_of_maps_every_document_block_role_to_a_plan_role() -> None:
    mapping = LESSON["compile"]["sourceRoleOf"]
    assert set(mapping) == set(ENUMS["documentBlockRole"])
    for role in ENUMS["documentBlockRole"]:
        assert source_role_of(role) in SOURCE_ROLES
    assert [source_role_of(r) for r in ("question", "instruction", "answer", "script")] == [
        "practice"] * 4
    assert source_role_of("furniture") == "reference"
    assert (source_role_of("teach"), source_role_of("example")) == ("teach", "example")
    assert all(source_role_of(role) == role for role in SOURCE_ROLES)
    assert source_role_of("bank") == ""


def test_a_chunk_is_taught_in_depth_only_when_all_it_rests_on_is() -> None:
    plan, _source = fixture("describe-image")
    basics, explain = plan.targets[0].chunks
    assert not chunk_in_depth(basics, plan.sections)  # P4-P9, brief
    assert chunk_in_depth(explain, plan.sections)  # P11, in depth
    both = basics.model_copy(update={"points": [
        point.model_copy(update={"cites": [*point.cites, "P11"]}) for point in basics.points
    ]})
    assert not chunk_in_depth(both, plan.sections)  # brief and in depth


def test_a_chunk_or_target_is_only_stated_when_all_it_rests_on_is_brief_or_reference() -> None:
    plan, _source = fixture("describe-image")
    t1, t2 = plan.targets[:2]
    assert UNCHECKED == tuple(LESSON["compile"]["uncheckedTreatments"])
    # t1c1 rests on brief P4-P9 only: stated. t1c2 rests on in-depth P11: practised. A
    # chunk resting on both is practised in part, so it may be checked.
    assert chunk_stated(t1.chunks[0], plan.sections)
    assert not chunk_stated(t1.chunks[1], plan.sections)
    both = t1.chunks[0].model_copy(update={"points": [
        point.model_copy(update={"cites": [*point.cites, "P11"]}) for point in t1.chunks[0].points
    ]})
    assert not chunk_stated(both, plan.sections)
    assert all(chunk_stated(chunk, plan.sections) for chunk in t2.chunks)
    assert target_stated("t2", plan.sections) and not target_stated("t1", plan.sections)
    assert not target_stated("t10", plan.sections)  # through practice


def test_what_decides_a_target_is_its_check_then_a_keyed_mastery_question_then_a_task() -> None:
    plan, _source = articles_plan()
    target = TargetV3.model_validate(plan["targets"][0])
    assert deciding_check(target) == "t1q1"
    checked = target.model_copy(update={"target_check": target.chunks[0].check})
    assert deciding_check(checked) == "t1c1k"
    unkeyed = target.model_copy(update={"document_questions": [
        target.document_questions[0].model_copy(update={"key": None})]})
    assert deciding_check(unkeyed) == ""


def test_material_is_the_cited_blocks_less_a_task_s_held_back_ones() -> None:
    plan, source = fixture("describe-image")
    chunk = plan.targets[0].chunks[1]
    check = chunk.check
    leaky = chunk.model_copy(update={"check": check.model_copy(update={
        "case": check.case.model_copy(update={"cites": ["P65", "P72"]})})})
    secrets = plan_secrets(source, plan.tasks())
    assert chunk_material(leaky, source, secrets).block_ids == ["P11", "P65"]
    assert chunk_material(leaky, source).block_ids == ["P11", "P65", "P72"]


# -- V1-V3: sections ---------------------------------------------------------------------


def test_v1_every_block_in_exactly_one_section_in_the_document_s_order() -> None:
    assert problems_after("describe-image", lambda p: None) == []
    left_out = problems_after(
        "describe-image", lambda p: p["sections"][0]["blockIds"].remove("P9"))
    assert found(left_out, "blocks in no section: P9")
    twice = problems_after(
        "describe-image", lambda p: p["sections"][0]["blockIds"].append("P10"))
    assert found(twice, "block P10 is in more than one section")
    unknown = problems_after(
        "describe-image", lambda p: p["sections"][0]["blockIds"].append("P99"))
    assert found(unknown, "unknown block P99")

    def swap(plan: Plan) -> None:
        plan["sections"][2], plan["sections"][3] = plan["sections"][3], plan["sections"][2]

    assert found(problems_after("describe-image", swap), "not the document's blocks in order")


def test_v2_a_skipped_section_loses_nothing_taught_nowhere_else() -> None:
    def skip_why_it_matters(plan: Plan) -> None:
        plan["sections"][1:2] = [
            {**plan["sections"][1], "blockIds": ["P4", "P5"]},
            {"blockIds": ["P6"], "heading": "Why it matters", "treatment": "skip",
             "reason": "Not needed.", "targetIds": []},
        ]
        t1 = target_of(plan, "t1")
        t1["sources"] = [s for s in t1["sources"] if s["blockId"] != "P6"]
        t1["chunks"] = [c for c in t1["chunks"] if c["id"] != "t1c3"]
        t1["misconceptions"] = [m for m in t1["misconceptions"] if m["id"] != "t1m3"]

    assert problems_after("read-aloud", lambda p: None) == []  # P14, furniture, is skipped
    assert found(problems_after("read-aloud", skip_why_it_matters),
                 "skipped blocks teach content found nowhere else: P6")


def test_v3_every_block_of_a_taught_section_is_a_target_s_source_or_a_task_s() -> None:
    def drop_source(plan: Plan) -> None:
        t1 = target_of(plan, "t1")
        t1["sources"] = [s for s in t1["sources"] if s["blockId"] != "P9"]
        chunk_of(plan, "t1c1")["points"][0]["cites"].remove("P9")

    assert found(problems_after("describe-image", drop_source), "no target of it teaches: P9")
    # The worked example's blocks are its task's; the furniture heading among them, P70,
    # needs no target.
    assert "P70" not in target_of(stored("describe-image"), "t10")["sources"]

    def build_on_the_skip(plan: Plan) -> None:
        target_of(plan, "t1")["sources"].append({"blockId": "P14", "role": "reference"})

    assert found(problems_after("read-aloud", build_on_the_skip),
                 "target t1: is built from a skipped section")


# -- V4: ids and references --------------------------------------------------------------


def test_v4_ids_are_unique_and_shaped_and_every_reference_lands() -> None:
    def rename(plan: Plan) -> None:
        target_of(plan, "t3")["misconceptions"][0]["id"] = "t1m1"

    assert found(problems_after("describe-image", rename), "id t1m1 repeats across the plan")

    def misnamed(plan: Plan) -> None:
        chunk_of(plan, "t1c2")["check"]["id"] = "t1c2check"
        for n, criterion in enumerate(chunk_of(plan, "t1c2")["check"]["criteria"], start=1):
            criterion["id"] = f"t1c2check.{n}"

    assert found(problems_after("describe-image", misnamed), "id t1c2check is not t1c2k")

    def forward(plan: Plan) -> None:
        target_of(plan, "t1")["needs"] = ["t2"]

    assert found(problems_after("describe-image", forward), "comes before t2, which it needs")

    def unknown_need(plan: Plan) -> None:
        target_of(plan, "t2")["needs"] = ["t9"]

    assert found(problems_after("describe-image", unknown_need), "needs unknown target t9")

    def unknown_target(plan: Plan) -> None:
        plan["sections"][0]["targetIds"].append("t9")

    assert found(problems_after("describe-image", unknown_target),
                 "maps to unknown target t9")


def test_v4_a_check_uses_its_case_one_put_up_by_then_the_learner_or_nothing() -> None:
    def other(plan: Plan) -> None:
        chunk_of(plan, "t1c2")["check"]["uses"] = "t1kc"

    assert found(problems_after("describe-image", other),
                 "t1c2k: has the practice case t1c2kc and is built on t1kc")

    def later(plan: Plan) -> None:
        chunk_of(plan, "t3c1")["check"]["uses"] = "t4kc"

    assert found(problems_after("describe-image", later),
                 "t3c1k: uses t4kc, which is no practice case put up by then")

    def unknown(plan: Plan) -> None:
        chunk_of(plan, "t3c2")["check"]["uses"] = "t9c9x9"

    assert found(problems_after("describe-image", unknown), "t3c2k: uses t9c9x9")


def test_v4_no_check_is_built_on_an_example_the_tutor_explains() -> None:
    def on_the_demonstration(plan: Plan) -> None:
        chunk_of(plan, "t3c2")["check"]["uses"] = "t3c2x1"

    assert found(problems_after("describe-image", on_the_demonstration),
                 "t3c2k: uses t3c2x1, an example the tutor shows and explains")


def test_v4_an_apply_produce_or_perform_check_and_a_target_check_have_something_to_work_on(
) -> None:
    def caseless(plan: Plan) -> None:
        check = chunk_of(plan, "t1c2")["check"]
        check.update(case=None, uses="")
        # t3 and t4 are worked on t1c2k's chart, which is gone with it.
        for cid in ("t3c1", "t3c2", "t4c1", "t4c2"):
            chunk_of(plan, cid)["check"]["uses"] = ""

    problems = problems_after("describe-image", caseless)
    assert found(problems, "t1c2k: is a check of kind apply and has nothing to work on: a "
                 "practice case from the document, or the learner's own words (learner)")
    assert found(problems, "t3c1k: is a check of kind apply and has nothing to work on")
    # A choice is built on the learner's words or nothing as well as on a case.
    assert not found(problems, "t3c2k:") and not found(problems, "t4c2k:")

    def on_their_words(plan: Plan) -> None:
        chunk_of(plan, "t1c2")["check"].update(case=None, uses="learner")
        for cid in ("t3c1", "t3c2", "t4c1", "t4c2"):
            chunk_of(plan, cid)["check"]["uses"] = "learner"

    # The learner's own words are something to work on: nothing is made for the lesson.
    assert not found(problems_after("describe-image", on_their_words), "to work on")

    def unaided(plan: Plan) -> None:
        target_of(plan, "t1")["targetCheck"].update(case=None, uses="")

    assert found(problems_after("describe-image", unaided),
                 "t1k: is the target check, asked unaided, and has nothing to work on")
    assert CASE_CHECK_KINDS == tuple(LESSON["compile"]["caseCheckKinds"])
    assert case_required("explain", whole=True) and not case_required("explain", whole=False)


def test_v4_a_practice_case_is_named_for_its_check() -> None:
    def misnamed(plan: Plan) -> None:
        check = chunk_of(plan, "t1c2")["check"]
        check["case"]["id"] = "t1c9x1"
        check["uses"] = "t1c9x1"

    assert found(problems_after("describe-image", misnamed), "id t1c9x1 is not t1c2kc")


def test_v4_a_document_question_s_chunk_and_checked_by_agree() -> None:
    def on_chunk(plan: Plan) -> None:
        question = plan["targets"][0]["documentQuestions"][0]
        question.update({"stage": "chunk", "chunk": "t1c1"})
        plan["targets"][0]["chunks"][0]["checkedBy"] = "t1q1"

    assert small_problems(articles_plan, on_chunk) == []

    def no_chunk(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"][0]["stage"] = "chunk"

    assert found(small_problems(articles_plan, no_chunk),
                 "t1q1: names a chunk exactly when its stage is chunk")

    def elsewhere(plan: Plan) -> None:
        plan["targets"][0]["chunks"][0]["checkedBy"] = "t1q1"

    assert found(small_problems(articles_plan, elsewhere),
                 "t1c1: is checked by t1q1, which is not placed on it")

    def unknown(plan: Plan) -> None:
        plan["targets"][0]["chunks"][0]["checkedBy"] = "t1q9"

    assert found(small_problems(articles_plan, unknown), "unknown document question t1q9")


def test_v4_every_medium_the_plan_names_is_one_of_its_media() -> None:
    def lose_the_chart(plan: Plan) -> None:
        plan["media"] = []

    problems = problems_after("describe-image", lose_the_chart)
    assert found(problems, "target t1: media M1 is not one of the plan's media")
    assert found(problems, "target t10: media M1 is not one of the plan's media")


# -- V5: source roles -------------------------------------------------------------------


def test_v5_every_source_role_is_a_plan_role() -> None:
    plan = stored("read-aloud")
    plan["targets"][0]["sources"][0]["role"] = "question"
    with pytest.raises(ValidationError, match="source role must be one of"):
        BlueprintV3.model_validate(plan)
    model, source = fixture("read-aloud")
    target = model.targets[0]
    wrong = target.model_copy(update={"sources": [
        target.sources[0].model_copy(update={"role": "question"}), *target.sources[1:]]})
    bad = model.model_copy(update={"targets": [wrong, *model.targets[1:]]})
    assert found(validate_v3(bad, source), "source P1 has role 'question'")


# -- V6: citations ----------------------------------------------------------------------


def test_v6_a_cite_names_a_block_and_rests_on_the_target_s_own() -> None:
    def no_block(plan: Plan) -> None:
        chunk_of(plan, "t1c1")["points"][0]["cites"] = ["P999"]

    assert found(problems_after("describe-image", no_block),
                 "t1c1p1: cites P999, no block of the document")

    def another_target_s(plan: Plan) -> None:
        chunk_of(plan, "t1c1")["points"][0]["cites"] = ["P18"]

    assert found(problems_after("describe-image", another_target_s),
                 "t1c1p1: cites P18, blocks this target is not built from")

    def criterion_off_its_instance(plan: Plan) -> None:
        chunk_of(plan, "t3c1")["check"]["criteria"][0]["cites"] = ["P23", "P11"]

    assert found(problems_after("describe-image", criterion_off_its_instance),
                 "t3c1k.1: cites P11, blocks this target is not built from")

    def misconception_elsewhere(plan: Plan) -> None:
        target_of(plan, "t2")["misconceptions"][0]["cites"] = ["P11"]

    assert found(problems_after("describe-image", misconception_elsewhere),
                 "t2m1: cites P11, blocks this target is not built from")


def test_v6_an_example_may_cite_a_worked_example_s_block_never_a_practice_task_s() -> None:
    assert problems_after("describe-image", lambda p: None) == []  # t1c2kc cites P65 (T1)
    # A compile holds a new plan's cases off every task, the worked example's included: a
    # worked example is demonstrated, never a case (TCY #19). A stored plan still loads.
    plan, source = fixture("describe-image")
    facts = source_facts(source, plan.tasks())
    t1 = plan.target("t1")
    assert found(target_rules(t1, source, facts, task_blocks=task_blocks_of(plan.targets)),
                 "t1c2kc: a practice case cites P65, a worked example's block")
    assert not found(target_rules(t1, source, facts), "worked example's block")

    def practise_it(plan: Plan) -> None:
        target_of(plan, "t10")["tasks"][0]["role"] = "practice"

    # A practice case may no more give a practice task away than an example may.
    assert found(problems_after("describe-image", practise_it),
                 "t1c2kc: cites P65, a practice task's block")

    def cite_off_its_case(plan: Plan) -> None:
        target_of(plan, "t4")["targetCheck"]["criteria"][0]["cites"] = ["P65"]

    assert found(problems_after("describe-image", cite_off_its_case),
                 "t4k.1: cites P65, blocks this target is not built from")
    # A criterion judged on the chart t1c2k put up may cite the chart's block.
    assert "P65" in chunk_of(stored("describe-image"), "t4c1")["check"]["criteria"][0]["cites"]


def test_v6_material_is_what_code_assembles_from_the_cited_blocks() -> None:
    def hand_written(plan: Plan) -> None:
        chunk_of(plan, "t1c1")["material"]["blockIds"] = ["P11"]

    assert found(problems_after("describe-image", hand_written, settle=False),
                 "t1c1: its material is not the blocks it cites")

    def reworded(plan: Plan) -> None:
        chunk_of(plan, "t3c2")["material"]["text"] += " And a word of the compiler's."

    assert found(problems_after("describe-image", reworded, settle=False),
                 "t3c2: its material text is not its blocks' own words")


# -- V7: examples -----------------------------------------------------------------------


def test_v7_a_quoted_example_is_the_document_s_words_exactly() -> None:
    def misquote(plan: Plan) -> None:
        chunk_of(plan, "t3c2")["examples"][0]["text"] = "2011, 2007–2015"

    assert found(problems_after("describe-image", misquote),
                 "t3c2x1: a case example is the document's words exactly")

    def reword_one_side(plan: Plan) -> None:
        case = chunk_of(plan, "t3c1")["check"]["case"]
        case["text"] = case["text"].replace("Fluent: Astronomy", "Fluent: Astrology")

    assert found(problems_after("read-aloud", reword_one_side),
                 "t3c1kc: a pair practice case", "Fluent: Astrology")

    def reword_the_passage(plan: Plan) -> None:
        case = target_of(plan, "t3")["targetCheck"]["case"]
        case["text"] = case["text"].replace("multifaceted", "many-sided")

    assert found(problems_after("read-aloud", reword_the_passage),
                 "t3kc: a passage practice case is the document's words exactly")


def test_v7_a_picture_names_an_image_its_cited_block_links_and_says_nothing() -> None:
    def as_example(plan: Plan) -> None:
        # The chart shown as t1c2's example instead of t1c2k's case.
        check = chunk_of(plan, "t1c2")["check"]
        picture = {**check["case"], "id": "t1c2x1", "use": "What stands out first."}
        chunk_of(plan, "t1c2")["examples"] = [picture]
        target_of(plan, "t1")["chunks"][1]["check"] = None
        for cid in ("t3c1", "t3c2", "t4c1", "t4c2"):
            chunk_of(plan, cid)["check"] = None
        return picture

    def off_its_block(plan: Plan) -> None:
        as_example(plan)["cites"] = ["P11"]
        chunk_of(plan, "t1c2")["check"] = None

    assert found(problems_after("describe-image", off_its_block),
                 "t1c2x1: M1 is not an image linked from a block it cites")

    def case_off_its_block(plan: Plan) -> None:
        chunk_of(plan, "t1c2")["check"]["case"]["cites"] = ["P11"]

    assert found(problems_after("describe-image", case_off_its_block),
                 "t1c2kc: M1 is not an image linked from a block it cites")

    def captioned(plan: Plan) -> None:
        chunk_of(plan, "t1c2")["check"]["case"]["text"] = "Hotels are highest everywhere."

    assert found(problems_after("describe-image", captioned), "t1c2kc: a picture has no text")

    def nothing_shown(plan: Plan) -> None:
        as_example(plan)["media"] = []

    assert found(problems_after("describe-image", nothing_shown),
                 "t1c2x1: a picture names the image it shows")

    def a_case_with_a_picture(plan: Plan) -> None:
        chunk_of(plan, "t3c2")["examples"][0]["media"] = ["M1"]

    assert found(problems_after("describe-image", a_case_with_a_picture),
                 "t3c2x1: only a picture shows media")


def test_v7_a_case_in_words_is_the_documents_own_words() -> None:
    def invent(plan: Plan) -> None:
        chunk_of(plan, "t2c1")["check"]["case"]["text"] += " It has 45 seconds left."

    assert found(problems_after("read-aloud", invent),
                 "t2c1kc: a sample_answer practice case is the document's words exactly")


def test_v7_an_illustration_of_the_tutor_s_own_is_an_example_only() -> None:
    """Where the document gives no instance of an idea, the tutor's own illustration may
    show it (TCY #6): written in full, citing the target's own block whose idea it shows,
    with no media and no number the document does not state. It is never a case."""
    sentence = "Keep going after a slip instead of starting the sentence again."

    def illustrate(plan: Plan) -> None:
        chunk_of(plan, "t3c1")["examples"] = [{
            "id": "t3c1x1", "kind": ILLUSTRATION, "text": sentence, "media": [],
            "cites": ["P16"], "use": "It moves on past the slip."}]

    assert problems_after("read-aloud", illustrate) == []

    def elsewhere(plan: Plan) -> None:
        illustrate(plan)
        chunk_of(plan, "t3c1")["examples"][0]["cites"] = ["P8"]

    assert found(problems_after("read-aloud", elsewhere),
                 "t3c1x1: cites P8, blocks this target is not built from")

    def bare(plan: Plan) -> None:
        illustrate(plan)
        chunk_of(plan, "t3c1")["examples"][0].update(text="", media=["M1"])

    problems = problems_after("read-aloud", bare)
    assert found(problems, "t3c1x1: an illustration needs its text")
    assert found(problems, "t3c1x1: an illustration shows no media")

    def counted(plan: Plan) -> None:
        illustrate(plan)
        chunk_of(plan, "t3c1")["examples"][0]["text"] = "She read 37 words in a row."

    assert found(problems_after("read-aloud", counted), "t3c1x1: gives a number")
    # A case is the document's own: an illustration is never one.
    plan = stored("read-aloud")
    chunk_of(plan, "t2c1")["check"]["case"]["kind"] = ILLUSTRATION
    with pytest.raises(ValidationError, match="practice case kind"):
        BlueprintV3.model_validate(plan)


def test_a_plan_says_what_the_document_is_for_and_how_it_is_taught() -> None:
    """The plan's profile (enums.documentRole, the kind of material, the approach) is
    optional: a plan made before it loads with none."""
    plan = stored("read-aloud")
    assert BlueprintV3.model_validate(plan).profile is None
    plan["profile"] = {"role": "teaching_notes", "kind": "PTE Read Aloud task",
                       "approach": "The method once,  then a practice reading."}
    profile = BlueprintV3.model_validate(plan).profile
    assert profile is not None and profile.role in ENUMS["documentRole"]
    assert profile.approach == "The method once, then a practice reading."
    plan["profile"]["role"] = "poem"
    with pytest.raises(ValidationError, match="document role"):
        BlueprintV3.model_validate(plan)


def test_v16_no_slash_sets_alternatives_apart_on_the_board() -> None:
    """TCY #21: alternatives go one per line or joined with "or", never split by a slash,
    unless the document writes them so itself (a pause mark, "and/or")."""
    assert slashed_alternatives("rose/fell sharply", "The value rose.") == ["rose/fell"]
    assert slashed_alternatives("Use a / an", "Use a or an.") == ["a / an"]
    assert slashed_alternatives("rose or fell", "The value rose.") == []
    assert slashed_alternatives("Results 3/4 of 2010/11", "Results.") == []
    assert slashed_alternatives("and/or", "Use one and/or the other.") == []
    passage = "hotels were the most popular choice / in all four regions"
    assert slashed_alternatives("most popular / in all regions", passage) == []

    def slashed(plan: Plan) -> None:
        chunk_of(plan, "t3c1")["points"][0]["board"][0]["text"] = "Keep moving/never restart"

    assert found(problems_after("read-aloud", slashed),
                 "t3c1b1: 'moving/never' sets alternatives apart with a slash")


def test_a_stored_plan_is_read_without_what_was_made_for_the_lesson() -> None:
    """A plan compiled before the compiler stopped making cases and examples still reads,
    with each made one absent, and absent with it every check worked on a made case, its
    own or one an earlier check put up: their intents and criteria were written on it.
    Nothing is put in their place."""
    plan = stored("read-aloud")
    made = {"kind": "made", "text": "A reader trips on one word and finishes the phrase.",
            "media": [], "cites": ["P20"]}
    chunk_of(plan, "t3c2")["examples"] = [{"id": "t3c2x1", "use": "It keeps going.", **made}]
    chunk_of(plan, "t3c1")["check"]["case"].update(kind="made")
    target_of(plan, "t2")["targetCheck"].update(uses="t2kc", case={"id": "t2kc", **made})
    model = BlueprintV3.model_validate(plan)
    t2, t3 = model.targets[1:]
    assert t3.examples() == []
    # t3c1k's case was made, and t3c2k is worked on it: both go; the passage case stays.
    assert [c.id for c in t3.checks()] == ["t3k"] and t3.chunks[1].check is None
    assert t2.target_check is None and [c.id for c in t2.checks()] == ["t2c1k", "t2c2k"]
    assert [c.id for c in t2.cases()] == ["t2c1kc", "t2c2kc"]
    assert {i.kind for t in model.targets for i in t.instances()} <= set(EXAMPLE_KINDS)
    # The stored JSON itself is left as it was.
    assert chunk_of(plan, "t3c2")["examples"][0]["kind"] == "made"
    # A plan with nothing made reads as it is stored.
    untouched = stored("read-aloud")
    assert BlueprintV3.model_validate(untouched).model_dump(by_alias=True)["targets"] == (
        BlueprintV3.model_validate(stored("read-aloud")).model_dump(by_alias=True)["targets"])


def test_v7_a_picture_case_is_one_the_tutor_has_a_description_of() -> None:
    plan = stored("describe-image")
    source = cut(reading("describe-image"), {**plan, "media": []})
    assert not source.media_by_id()["M1"].about
    problems = validate_v3(BlueprintV3.model_validate(plan), source)
    assert found(problems, "t1c2kc: picture M1 has no description, so an answer on it "
                 "cannot be judged")


# -- V8, V9: check intents, criteria and numbers -------------------------------------------


def test_v8_a_check_intent_is_never_a_question_and_has_a_criterion() -> None:
    def asked(plan: Plan) -> None:
        chunk_of(plan, "t2c1")["check"]["intent"] = "What changed in the reading?"

    assert found(problems_after("read-aloud", asked), "t2c1k: a check intent says what to "
                 "verify; it is never a question")

    def no_criteria(plan: Plan) -> None:
        target_of(plan, "t2")["targetCheck"]["criteria"] = []

    assert found(problems_after("read-aloud", no_criteria),
                 "t2k: has no criterion a right answer meets")
    plan = stored("read-aloud")
    chunk_of(plan, "t2c1")["check"]["kind"] = "recall"
    with pytest.raises(ValidationError, match="check kind must be one of"):
        BlueprintV3.model_validate(plan)


def test_v9_every_criterion_cites_and_states_only_the_document_s_numbers() -> None:
    def uncited(plan: Plan) -> None:
        chunk_of(plan, "t3c2")["check"]["criteria"][1]["cites"] = []

    assert found(problems_after("read-aloud", uncited),
                 "t3c2k.2: cites no block that makes it right")

    def invented_in_a_criterion(plan: Plan) -> None:
        chunk_of(plan, "t4c2")["check"]["criteria"][0]["says"] = "Chooses 7 points"

    assert found(problems_after("describe-image", invented_in_a_criterion),
                 "t4c2k.1: gives a number the document never states", "(7)")

    def invented_in_a_point(plan: Plan) -> None:
        chunk_of(plan, "t1c2")["points"][0]["text"] += " Take 35 seconds over it."

    assert found(problems_after("read-aloud", invented_in_a_point),
                 "t1c2p1: gives a number the document never states", "(35)")

    def invented_on_the_board(plan: Plan) -> None:
        chunk_of(plan, "t1c1")["points"][0]["board"][0]["lines"][1] = "35 seconds to study"

    assert found(problems_after("describe-image", invented_on_the_board),
                 "t1c1p1: gives a number the document never states", "(35)")


# -- V10: what a target taught in depth lacks -------------------------------------------


def test_v10_an_in_depth_target_has_a_deciding_check_and_a_chunk_may_have_none() -> None:
    # A chunk taught in depth with nothing worth testing has no check: no gap (TCY #2, #9).
    plan = stored("describe-image")
    chunk_of(plan, "t1c2")["check"] = None
    for later in ("t3c1", "t3c2", "t4c1", "t4c2"):
        chunk_of(plan, later)["check"]["uses"] = ""
        chunk_of(plan, later)["check"]["kind"] = "choose"
    model = BlueprintV3.model_validate(plan)
    assert chunk_in_depth(model.target("t1").chunk("t1c2"), model.sections)
    assert not found(check_gaps(model), "t1c2")
    plan = stored("describe-image")
    target_of(plan, "t1")["targetCheck"] = None
    assert found(check_gaps(BlueprintV3.model_validate(plan)),
                 "target t1: is taught in depth and nothing decides it")
    # A brief chunk or target needs neither; a chunk checked by the document's own
    # question needs no intent, and a keyed question at mastery decides its target.
    assert check_gaps(BlueprintV3.model_validate(stored("read-aloud"))) == []
    plan, _source = articles_plan()
    plan["targets"][0]["chunks"][0]["check"] = None
    plan["targets"][0]["chunks"][0]["checkedBy"] = "t1q1"
    plan["targets"][0]["documentQuestions"][0].update({"stage": "chunk", "chunk": "t1c1"})
    plan["targets"][0]["targetCheck"] = {
        "id": "t1k", "kind": "choose", "intent": "They choose a or an for a new word.",
        "criteria": [{"id": "t1k.1", "says": "Chooses by the sound", "cites": ["P2"]}]}
    assert check_gaps(BlueprintV3.model_validate(plan)) == []


# -- V11: the document's own questions ---------------------------------------------------


def test_v11_the_document_s_question_is_asked_word_for_word_with_its_own_key() -> None:
    assert small_problems(articles_plan) == []

    def reworded(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"][0]["prompt"] = "Which article goes with honest?"

    assert found(small_problems(articles_plan, reworded),
                 "t1q1: asks P5's question word for word")

    def made_up_key(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"][0]["key"]["expected"] = "honestly"

    assert found(small_problems(articles_plan, made_up_key),
                 "t1q1: its key is the document's own, and 'honestly'")

    def uncited_key(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"][0]["key"]["cites"] = []

    assert found(small_problems(articles_plan, uncited_key),
                 "t1q1: its key cites the block that gives it")

    def not_asked(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"] = []

    assert found(small_problems(articles_plan, not_asked),
                 "P5 is the document's question to the learner")

    def a_rule_asked(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"][0]["blockId"] = "P2"

    assert found(small_problems(articles_plan, a_rule_asked),
                 "t1q1: P2 is not a question this target cites as practice")


# -- V12, V13: what is held back ----------------------------------------------------------


def test_v12_no_task_s_held_back_part_in_the_teaching_or_its_material() -> None:
    model = stored("describe-image")
    response = target_of(model, "t10")["tasks"][0]["modelResponse"]

    def model_response_early(plan: Plan) -> None:
        chunk_of(plan, "t4c1")["examples"] = [{
            "id": "t4c1x1", "kind": "sample_answer", "text": response, "cites": ["P72"],
            "use": "A whole description."}]

    assert found(problems_after("describe-image", model_response_early),
                 "target t4 t4c1x1: gives away task T1's model response")

    def practised_on_it(plan: Plan) -> None:
        target_of(plan, "t4")["targetCheck"].update(uses="t4kc", case={
            "id": "t4kc", "kind": "sample_answer", "text": response, "media": [],
            "cites": ["P72"]})

    assert found(problems_after("describe-image", practised_on_it),
                 "target t4 t4kc: gives away task T1's model response")

    def in_the_material(plan: Plan) -> None:
        chunk_of(plan, "t4c2")["material"]["text"] += "\n" + response

    assert found(problems_after("describe-image", in_the_material, settle=False),
                 "t4c2 material: gives away task T1's model response")


def test_v13_no_recording_s_words_before_the_learner_hears_it() -> None:
    assert small_problems(listening_plan) == []

    def said_early(plan: Plan) -> None:
        plan["targets"][0]["chunks"][0]["points"][0]["text"] += f" {RECORDING}"

    assert found(small_problems(listening_plan, said_early),
                 "t1c1p1: says recording A1's words before the learner hears it")


# -- V14: media placed once; nothing acoustic ----------------------------------------------


def test_v14_each_image_and_recording_is_placed_exactly_once() -> None:
    def unshown(plan: Plan) -> None:
        plan["targets"][0]["chunks"][0]["examples"] = []

    assert found(small_problems(listening_plan, unshown),
                 "image I1 is shown nowhere")

    def shown_by_the_question(plan: Plan) -> None:
        unshown(plan)
        plan["targets"][0]["documentQuestions"][0]["media"].append("I1")

    assert small_problems(listening_plan, shown_by_the_question) == []

    def shown_by_both(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"][0]["media"].append("I1")

    assert found(small_problems(listening_plan, shown_by_both), "image I1 is shown more than once")

    def a_case_too(plan: Plan) -> None:
        plan["targets"][0]["targetCheck"] = {
            "id": "t1k", "kind": "choose", "uses": "t1kc",
            "intent": "They say where the speaker is, from the picture.",
            "case": {"id": "t1kc", "kind": "picture", "media": ["I1"], "cites": ["P2"]},
            "criteria": [{"id": "t1k.1", "says": "Says the speaker is at a library desk",
                          "cites": ["P2"]}],
        }

    assert found(small_problems(listening_plan, a_case_too), "image I1 is shown more than once")

    def the_case_only(plan: Plan) -> None:
        a_case_too(plan)
        unshown(plan)

    assert small_problems(listening_plan, the_case_only) == []

    def foreign(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"][0]["media"].append("M9")
        plan["media"].append({"id": "M9", "kind": "image"})

    assert found(small_problems(listening_plan, foreign),
                 "t1q1: shows or plays M9, which the target's blocks do not link")

    def unplayed(plan: Plan) -> None:
        plan["targets"][0]["documentQuestions"][0]["media"] = []

    assert found(small_problems(listening_plan, unplayed),
                 "recording A1 is played by exactly one document question")

    def shown_twice(plan: Plan) -> None:
        chunk_of(plan, "t3c2")["examples"].append({
            "id": "t3c2x2", "kind": "picture", "media": ["M1"], "cites": ["P65"],
            "use": "The chart again."})

    assert found(problems_after("describe-image", shown_twice),
                 "image M1 is shown more than once")


def test_v14_a_perform_check_asks_nothing_a_transcript_cannot_show() -> None:
    def acoustic(plan: Plan) -> None:
        target_of(plan, "t3")["targetCheck"]["criteria"][0]["says"] = (
            "Reads at a steady pace without long pauses")

    assert found(problems_after("read-aloud", acoustic),
                 "t3k.1: needs acoustic evidence a transcript cannot give")


# -- V15: sequences ---------------------------------------------------------------------


def test_v15_a_sequence_s_items_are_in_its_blocks_in_that_order() -> None:
    def reorder(plan: Plan) -> None:
        plan["fidelity"]["sequences"][0]["items"] = ["Pronunciation", "Content",
                                                     "Oral Fluency"]

    assert found(problems_after("read-aloud", reorder),
                 "fidelity sequence s1: 'Content' is not in its blocks after the item before")

    def uncited(plan: Plan) -> None:
        plan["fidelity"]["sequences"][0]["cites"] = ["P99"]

    assert found(problems_after("read-aloud", uncited),
                 "fidelity sequence s1: cites the blocks that state it; P99 is no block")


# -- V16: boards and tasks --------------------------------------------------------------


def test_v16_a_board_can_be_drawn_and_a_target_is_built_from_its_task_s_blocks() -> None:
    def ragged(plan: Plan) -> None:
        chunk_of(plan, "t3c2")["points"][0]["board"][0]["rows"][0] = ["Completed dates"]

    assert found(problems_after("describe-image", ragged),
                 "t3c2b1: every table row needs one cell per header")

    def not_from_its_task(plan: Plan) -> None:
        t10 = target_of(plan, "t10")
        t10["sources"] = [s for s in t10["sources"] if s["blockId"] != "P72"]

    assert found(problems_after("describe-image", not_from_its_task),
                 "target t10: runs task T1 but is not built from its blocks P72")


# -- V17: what a section only states takes no check -------------------------------------


def test_v17_no_check_on_a_chunk_or_target_whose_sections_are_only_stated() -> None:
    def recall(plan: Plan) -> None:
        chunk_of(plan, "t2c1")["check"] = {
            "id": "t2c1k", "kind": "explain", "uses": "",
            "intent": "They name the three criteria with their score ranges.",
            "criteria": [{"id": "t2c1k.1", "says": "Names Content, 0 to 6", "cites": ["P14"]}],
        }
        target_of(plan, "t2")["targetCheck"] = {
            "id": "t2k", "kind": "explain", "uses": "learner",
            "intent": "They say what the zero-content rule would do to the other scores of a "
                      "response of their own.",
            "criteria": [{"id": "t2k.1", "says": "Says the other two are not scored",
                          "cites": ["P18"]}],
        }

    problems = problems_after("describe-image", recall)
    assert found(problems, "t2c1k: its chunk t2c1 rests only on sections stated, not "
                 "practised (brief, reference), and has no check")
    assert found(problems, "t2k: its sections are all stated, not practised")
    # A chunk that rests on a section practised as well may be checked: t1c1 here.
    assert not found(problems_after("read-aloud", lambda p: None), "stated, not practised")

    def mixed(plan: Plan) -> None:
        # t1c1 rests on the brief P4-P9 and, here, on the in-depth P11 as well.
        chunk_of(plan, "t1c1")["points"][0]["cites"].append("P11")
        chunk_of(plan, "t1c1")["check"] = {
            "id": "t1c1k", "kind": "choose", "uses": "",
            "intent": "They choose which of two plans uses the twenty-five seconds well.",
            "criteria": [{"id": "t1c1k.1", "says": "Chooses selecting main features",
                          "cites": ["P11"]}],
        }

    assert not found(problems_after("describe-image", mixed), "t1c1k:")


# -- the interfaces the other lanes code against ----------------------------------------


def _read(view: type, value: Any) -> None:
    """``value`` has every attribute ``view`` names."""
    missing = [name for name in view.__annotations__ if not hasattr(value, name)]
    assert missing == [], f"{type(value).__name__} lacks {missing} of {view.__name__}"


@pytest.mark.parametrize("name", NAMES)
def test_the_plan_models_are_what_the_policy_views_read(name: str) -> None:
    plan, _source = fixture(name)
    for target in plan.targets:
        _read(TargetView, target)
        for chunk in target.chunks:
            _read(ChunkView, chunk)
        for check in target.checks():
            _read(CheckView, check)
            for criterion in check.criteria:
                _read(CriterionView, criterion)


def test_a_target_s_chunks_and_checks_round_trip_with_their_credits() -> None:
    credit = Credit("t1c2k.1", "the highs and the lows", 3, "claimed")
    state = (
        TargetState("t1")
        .with_chunk(ChunkRecord("t1c1", status="taught"))
        .with_chunk(ChunkRecord("t1c2", status="checking", credits=(credit,)))
        .with_check(CheckRecord("t1c2k", "Which bar would you lead with?", 1, ("complete",),
                                "assisted"))
    )
    assert list(state.chunks) == ["t1c1", "t1c2"]
    assert TargetState.from_json(state.to_json()) == state
    assert state.check("t1c2k").help == ("complete",)
    unaided = CheckRecord("t1c2k", "Which bar?", 1, ("complete",), "independent")
    assert TargetState.from_json(state.with_check(unaided).to_json()) is None
    assert Credit.from_json(credit.to_json()) == credit
    with pytest.raises(ValueError, match="credit kind"):
        Credit("t1c2k.1", "the highs", 3, "heard")


def test_a_move_names_its_check_and_rung_and_evidence_carries_credits() -> None:
    state = TargetState("t1")
    move = Move("entry", "t1c2k", "ask", {}, state, rung=1)
    assert (move.check_id, move.rung) == ("t1c2k", 1)
    credit = Credit("t1c2k.1", "the highs", 3, "shown")
    assert Evidence.credits([credit]).credited == (credit,)
    assert Evidence.answer("t1c2k", Assessment("correct", "demonstrated")).ref == "t1c2k"
    assert Assessment("correct", "demonstrated").credits == ()
    with pytest.raises(ValueError, match="at least one credit"):
        Evidence.credits([])
    with pytest.raises(ValueError, match="rung"):
        Move("entry", None, "ask", {}, state, rung=-1)


def test_a_chunk_s_material_holds_no_block_a_later_chunk_of_its_target_teaches() -> None:
    """Live, 5 Nov 2026 (session c97eccc0): t1c1's points cited P11, t1c2's point, so its
    material held it and the reply to t1c1's first try taught t1c2 before its case. A
    block a later chunk teaches stays out of an earlier chunk's slice, unless that
    chunk's own check needs it."""
    plan, source = fixture("describe-image")
    basics, explain = plan.targets[0].chunks
    ahead = basics.model_copy(update={"points": [
        point.model_copy(update={"cites": [*point.cites, "P11"]}) for point in basics.points
    ]})
    later = later_blocks([ahead, explain], ahead.id)
    assert "P11" in later and "P11" in chunk_material(ahead, source).block_ids
    assert "P11" not in chunk_material(ahead, source, later=later).block_ids
    assert later_blocks([ahead, explain], explain.id) == frozenset()
    # Its own check needs P11: then it stays.
    checked = ahead.model_copy(update={"check": explain.check})
    assert "P11" in chunk_material(checked, source, later=later).block_ids
    # No fixture chunk's material holds a block a later chunk of its target teaches,
    # beyond what its own check needs.
    for name in NAMES:
        lesson, _source = fixture(name)
        for target in lesson.targets:
            for chunk in target.chunks:
                needed = {b for c in (chunk.check.criteria if chunk.check else ())
                          for b in c.cites}
                if chunk.check is not None and chunk.check.case is not None:
                    needed |= set(chunk.check.case.cites)
                ahead_blocks = later_blocks(target.chunks, chunk.id) - needed
                assert not ahead_blocks & set(chunk.material.block_ids), chunk.id
