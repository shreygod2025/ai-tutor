"""Describe Image and Read Aloud compiled from recorded replies.

``fixtures/compile/<name>.v3.calls.jsonl`` holds every reply the compile's stages give, in
order per stage and target: the check of the pictures' descriptions (Describe Image's M1,
which the document does not contradict), the plan, the welcome and its review, one author
reply per target, an independent review per target, and the review of the instances about
the pictures (none unfaithful). They were written from the hand-written v3
plans (``fixtures/plans/<name>.v3.json``), with no paid call, as an author would write
them: Describe Image's t3 and t4 give the worked example's chart as their checks' practice
case themselves (an author cannot know t1's ids), Read Aloud's t3c2k is worked on the case
t3c1k puts up, and t3 declares the order of Step 1's three questions.

Replayed through ``compile_lesson`` over the document each plan covers, Read Aloud
compiles to its plan: every target, chunk, example, check and criterion, the fidelity
block code computes, and a plan ``validate_v3`` holds. Describe Image's replies work
checks on the worked example's chart, which a compile now sends back (a worked example is
a demonstration, never a case), so its replay shows that rule instead. What code derives
from the reading itself (a heading over an item that only looks like one) is left out of
the comparison.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

import test_blueprint_v3 as plans
from tutor_agent.lesson.blueprint import (
    CASE_CHECK_KINDS,
    RETIRED_KINDS,
    check_gaps,
    validate_v3,
    worked_on,
)
from tutor_agent.lesson.compiler import compile_lesson
from tutor_agent.limits import LESSON

FIXTURES = Path(__file__).parent / "fixtures" / "compile"
NAMES = ("describe-image", "read-aloud")


class Unrecorded(BaseException):
    """A call the recording does not hold: ``(stage, target, its last message)``. Not an
    Exception: it stops the replay, and no compile retry or fallback may take it for a
    failed call."""


class RecordedModel:
    """Each call answered with the next recorded reply for its stage and target; a call
    with none left raises ``Unrecorded``, or, when ``repeat``, is answered with the last
    reply of its stage and target again (an author that repeats itself on a repair)."""

    def __init__(self, calls: list[dict[str, Any]], *, repeat: bool = False) -> None:
        self.replies: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for call in calls:
            self.replies[(call["stage"], call["target"])].append(call["reply"])
        self.used: dict[tuple[str, str], int] = defaultdict(int)
        self.repeat = repeat
        #: Every call's stage, in the order it was made.
        self.stages: list[str] = []
        #: The last message of every call answered by repeating a reply.
        self.repeated: list[tuple[str, str, str]] = []

    async def __call__(self, system, messages, *, stage, report):
        named = re.search(r"(?:WRITE TARGET|^TARGET) (t\d+)", messages[0]["content"], re.M)
        key = (stage, named.group(1) if named and stage in ("author", "review") else "")
        self.stages.append(stage)
        at = self.used[key]
        if at >= len(self.replies[key]):
            if not (self.repeat and self.replies[key]):
                raise Unrecorded(stage, key[1], messages[-1]["content"])
            self.repeated.append((stage, key[1], messages[-1]["content"]))
            at = len(self.replies[key]) - 1
        else:
            self.used[key] += 1
        reply = self.replies[key][at]
        messages.append({"role": "assistant", "content": json.dumps(reply)})
        return json.loads(json.dumps(reply))

    def unused(self) -> dict[tuple[str, str], int]:
        return {k: len(v) - self.used[k] for k, v in self.replies.items()
                if len(v) != self.used[k]}


def replayed(name: str):
    """``(the compiled plan, the hand-written plan with its ids as the compile numbers them, the
    document, the model)``."""
    fixture = plans.stored(name)
    source = plans.cut(plans.reading(name), fixture)
    calls = [json.loads(line) for line in
             (FIXTURES / f"{name}.v3.calls.jsonl").read_text(encoding="utf-8").splitlines()]
    # Describe Image's recorded authors work checks on the worked example's chart, which
    # the compile now sends back (a worked example is a demonstration, never a case): the
    # author repeats itself, and what it repeats is settled.
    model = RecordedModel(calls, repeat=name == "describe-image")
    plan = asyncio.run(compile_lesson(source, model=model))
    # The compile numbers its targets t1..tn; the fixture keeps production's t10.
    renamed = {t["id"]: f"t{n}" for n, t in enumerate(fixture["targets"], start=1)
               if t["id"] != f"t{n}"}
    text = json.dumps(fixture, ensure_ascii=False)
    for old, new in renamed.items():
        text = re.sub(rf'"{old}([bckmpqx.\d]*)"', lambda m, new=new: f'"{new}{m.group(1)}"', text)
    return plan, json.loads(text), source, model


def _shape(plan: dict[str, Any]) -> dict[str, Any]:
    """A plan without what code derives from the reading alone (headings) and what a
    compile adds to it (versions, usage, warnings, the fidelity numbers' word forms)."""
    targets = [{k: v for k, v in t.items() if k != "sourceHeading"} for t in plan["targets"]]
    return {
        "sections": [{k: v for k, v in s.items() if k != "heading"} for s in plan["sections"]],
        "targets": targets,
        "sequences": plan["fidelity"]["sequences"],
        "numbers": [n["value"] for n in plan["fidelity"]["numbers"]],
        "welcome": [plan[k] for k in ("opening", "openingQuestion", "openingVariants",
                                      "closing", "title", "subtitle", "goal", "gist")],
        "media": [m["id"] for m in plan["media"]],
    }


@pytest.mark.parametrize("name", ["read-aloud"])
def test_the_recorded_replies_compile_to_the_hand_written_plan(name: str) -> None:
    plan, fixture, source, model = replayed(name)
    assert validate_v3(plan, source) == []
    assert model.unused() == {}
    assert plan.schema_version == LESSON["blueprintSchemaVersion"]
    assert plan.compiler_version == LESSON["compilerVersion"]
    assert _shape(plan.model_dump(by_alias=True)) == _shape(fixture)
    assert check_gaps(plan) == []
    assert plan.usage["degraded"] is False


def test_a_worked_example_is_never_a_case_and_its_chart_is_its_task_s() -> None:
    """Describe Image's recorded authors, written against the 9 Nov compiler, give the
    worked example's chart (M1, P65, task T1) as their checks' practice case. A worked
    example is a demonstration, never a case (TCY #19): each such reply is sent back, and
    what the author repeats is settled with no case on a task's block. The chart is shown
    by its task, and the plan still holds."""
    plan, _fixture, source, model = replayed("describe-image")
    assert validate_v3(plan, source) == []
    sent_back = [m for _stage, _target, m in model.repeated if "worked example's block" in m]
    assert {t for _s, t, m in model.repeated if "worked example's block" in m} == {
        "t1", "t3", "t4"}
    assert all("a worked example is demonstrated, never a case" in m for m in sent_back)
    task_blocks = {b for t in plan.targets for b in t.task_block_ids}
    assert not [c.id for t in plan.targets for c in t.cases()
                if set(c.cites) & task_blocks]
    assert [w for w in plan.warnings if "comes from a worked example" in w]
    t10 = plan.targets[-1]
    assert [task.id for task in t10.tasks] == ["T1"] and "M1" in t10.tasks[0].stimulus.media
    assert plan.compiler_version == LESSON["compilerVersion"]


def test_every_check_that_must_be_is_worked_on_the_documents_case_or_the_learners_words(
) -> None:
    """No check is built on an example the tutor explains; every apply, produce or perform
    check and every target check is worked on a practice case put up by then or on the
    learner's own words; and nothing in the plan is made for the lesson."""
    for name in NAMES:
        plan, _fixture, _source, _model = replayed(name)
        cases = {c.id for t in plan.targets for c in t.cases()}
        examples = {e.id for t in plan.targets for e in t.examples()}
        for target in plan.targets:
            assert not {i.kind for i in target.instances()} & set(RETIRED_KINDS)
            for check in target.checks():
                assert check.uses not in examples
                if check.kind in CASE_CHECK_KINDS or check is target.target_check:
                    assert worked_on(check.uses, cases), (name, check.id)


def test_code_finds_the_documents_ordered_lists_and_keeps_the_one_an_author_declared() -> None:
    plan, _fixture, _source, _model = replayed("describe-image")
    sequences = {s.id: (s.items, s.cites) for s in plan.fidelity.sequences}
    assert sequences["s2"] == (["Content", "Pronunciation", "Oral fluency"],
                               ["P14", "P15", "P16"])
    # Declared by t3's author, found in P23-P25 in that order.
    assert sequences["s3"][1] == ["P23", "P24", "P25"]
    numbers = {n.value: n for n in plan.fidelity.numbers}
    assert "time" in numbers["25"].units and "time" in numbers["40"].units
    assert numbers["0"].forms == ["zero"]  # "Zero-content rule"


def test_the_stages_run_in_order_and_a_clean_review_asks_for_no_repair() -> None:
    _plan, _fixture, _source, model = replayed("read-aloud")
    assert model.stages == ["plan", "openingWrite", "opening", *["author"] * 3,
                            *["review"] * 3]
