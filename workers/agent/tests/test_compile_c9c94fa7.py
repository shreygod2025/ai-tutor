"""Live session c9c94fa7 (5 Nov 2026, Describe Image, the redesign build rd/integration
c8fb626): t5, "Step 4: Introduction and body", was taught from its own block with no check,
replayed offline on the plan the session taught (``fixtures/plans/describe-image-c9c94fa7-
t1t6.v3.json``, cut to t1-t6) over the blocks reading of ``PTE_Describe_Image_Lesson_2026``.
No model is called.

t5 rests on P32 (its section's heading, "Step 4: Deliver the introduction and body (0-30
seconds)") and P33. Its author split P33 into five chunks, one point each; the final review
found each point unsupported by its cited blocks, quoting one sentence of each, and code,
finding none of its points supported, taught t5 from its blocks with no check (the plan's
warnings; the worker log's ``compile_review`` and ``compile_unreviewed``). Three of the five
sentences say what the document says where the reviewer was not shown, or not asked to
look: "That is the body you speak in the first thirty seconds" (P32, t5's own heading, which
the point does not cite), "You already have your first sentence ready from your plan, so you
simply say it" (P31, t4's: t5 builds on t4) and "They show the listener how one feature
relates to another" (P11, t1's). The review now sees the blocks of the targets a target
builds on, and judges a point against every block it is shown, its section's heading
included. The other two ("The first thing to protect is the start", "you do not need the
exact number") are the author's own, and a review may still find them unsupported.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import documents
from tutor_agent.lesson.compiler import (
    REVIEW_SYSTEM,
    CompileReport,
    Lesson,
    _review_message,
    checking_questions,
    extract_tasks,
    source_facts,
)

PLAN = (
    Path(__file__).resolve().parent / "fixtures" / "plans"
    / "describe-image-c9c94fa7-t1t6.v3.json"
)
#: The sentence of each authored t5 point the session's final review quoted as unsupported,
#: each in a point that otherwise says P33's words for its chunk.
QUOTED = {
    "t5c1p1": "The first thing to protect is the start.",
    "t5c2p1": "You already have your first sentence ready from your plan, so you simply say it.",
    "t5c3p1": "That is the body you speak in the first thirty seconds.",
    "t5c4p1": "You do not need the exact number.",
    "t5c5p1": "They show the listener how one feature relates to another.",
}
#: What each point says of P33 before its quoted sentence.
P33_SAYS = {
    "t5c1p1": "Start immediately: if the microphone detects more than three seconds of "
              "silence, the recording stops.",
    "t5c2p1": "Give your one-sentence introduction first.",
    "t5c3p1": "Then give the main feature with figures, then the comparison or exception.",
    "t5c4p1": "When a value falls between gridlines, use approximate language: about, just "
              "over, nearly.",
    "t5c5p1": "Link ideas with contrast and comparison words: while, whereas, however, by "
              "contrast.",
}


def _lesson() -> tuple[Lesson, dict[str, dict[str, Any]]]:
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    source = documents.source("PTE_Describe_Image_Lesson_2026", "blocks")
    extracted = extract_tasks(source)
    tasks = [item.task for item in extracted if item.task is not None]
    masked = {cq.paragraph_id: cq for cq in checking_questions(source)}
    built = Lesson(source, plan, extracted, masked, source_facts(source, tasks),
                   CompileReport())
    return built, {target["id"]: target for target in plan["targets"]}


def _authored_t5(t5: dict[str, Any]) -> dict[str, Any]:
    """t5 as its author wrote it for the final review: five chunks of P33, one point each,
    the sentence the review quoted at its end."""
    authored = copy.deepcopy(t5)
    authored["chunks"] = [
        {
            "id": point[:4], "check": None, "examples": [], "altAngle": "", "checkedBy": "",
            "points": [{"id": point, "text": f"{P33_SAYS[point]} {quoted}", "board": [],
                        "cites": ["P33"]}],
            "material": {"text": P33_SAYS[point], "blockIds": ["P33"]},
        }
        for point, quoted in QUOTED.items()
    ]
    return authored


def test_t5s_review_sees_what_it_builds_on_and_its_heading() -> None:
    lesson, targets = _lesson()
    t5 = _authored_t5(targets["t5"])
    assert t5["needs"] == ["t4"] and targets["t4"]["needs"] == ["t3"]
    message = _review_message(t5, lesson, {**targets, "t5": t5})
    built_on, own = message.split("WHAT IT BUILDS ON", 1)[1].split("SECTIONS TO CHECK:", 1)
    # Its own blocks, its section's: the heading that gives "0-30 seconds", and P33.
    assert "[P32 " in own and "(0–30 seconds)" in own and "[P33 " in own
    # t4's P31 ("have your first sentence ready") and t1's P11 ("show how they relate"):
    # t5 builds on t4, which builds on t3, t2 and t1.
    assert "[P31 " in built_on and "have your first sentence ready" in built_on
    assert "[P11 " in built_on and "show how they relate" in built_on
    # Nothing of a target it does not build on (t6 comes after it).
    assert "[P35 " not in message
    # Every point is still shown with its claim to judge.
    for point, quoted in QUOTED.items():
        assert point in message and quoted in message


def test_the_review_judges_a_point_against_every_block_it_is_shown() -> None:
    rule = " ".join(REVIEW_SYSTEM.split())
    assert "that none of the blocks you are given supports" in rule
    assert "its section's heading among them" in rule
    assert "the blocks of the targets it builds on, which the learner was taught before it" in rule
    assert "its cited blocks do not support, or gives" not in rule


def test_a_target_that_builds_on_nothing_has_no_such_listing() -> None:
    lesson, targets = _lesson()
    assert targets["t1"]["needs"] == []
    assert "WHAT IT BUILDS ON" not in _review_message(targets["t1"], lesson, targets)
