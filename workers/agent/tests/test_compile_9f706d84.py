"""Live session 9f706d84 (5 Nov 2026, Describe Image, the redesign build f6a83a3): what its
plan's compile let through, replayed offline on the plan the session taught
(``fixtures/plans/describe-image-9f706d84-t1t4t12.v3.json``, cut to t1, t4 and t12) over the
document it was compiled from (the blocks reading of ``PTE_Describe_Image_Lesson_2026``,
its pictures described as the session's plan describes them). No model is called.

- The chart misstated (ledger 17.1). With the worked example's bar chart M1 on the board
  the tutor said hotels were the most popular choice in three of the four regions and the
  lowest in Northern Ireland. The document says, beside its chart, "Hotels are highest
  everywhere ... caravans are unusually high in Northern Ireland" (P68, P69) and, in its
  model response, that hotels were the most popular option in every country (P72). The
  words came from the plan: t4c1x1, M1 shown as t4's example, says to notice "the
  exception (hotels lowest in Northern Ireland)", and t1's made case t1c1kc retells the
  chart the same way. The reviewer passed both: it read M1 only by its description, which
  a reader of the picture wrote and which says the same wrong thing, never by what the
  document says about the chart; and code threw away any verdict on a picture example, so
  what one says to notice was never judged. The reviewer now reads each picture an example
  or a case shows, or that an instance in words may talk about, beside what the document
  itself says about it, the description counting only where the document says nothing, and
  a picture example found unfaithful is repaired, then dropped. Nothing is made for a lesson
  any more: the fixture holds the document's words where the session's plan held its made
  cases and examples, on the same ids.
- A target with no chunk kept its target check (t12, "Practice: comparing maps"): see the
  last test.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import test_blueprint_v3 as plans
from compile_support import CLEAN_REVIEW, ScriptedCompiler, recording_compiler
from test_lesson_compiler import _review_repairs, compiled
from tutor_agent.lesson.compiler import (
    REVIEW_REPAIR,
    REVIEW_SYSTEM,
    CompileReport,
    Lesson,
    _after_review,
    _read_review,
    _review_message,
    checking_questions,
    extract_tasks,
    settle_target,
    source_facts,
)

PLAN = (
    Path(__file__).resolve().parent / "fixtures" / "plans"
    / "describe-image-9f706d84-t1t4t12.v3.json"
)
#: What the document says about M1 beside it (P68, P69), and its model response (P72), a
#: secret of the worked example's task until the learner has tried it.
DOCUMENT_SAYS = ("Hotels are highest everywhere",
                 "caravans are unusually high in Northern Ireland")
MODEL_RESPONSE = "Hotels were clearly the most popular option in every country"
#: What the session's t4c1x1 says to notice in M1, and M1's description, both wrong.
USE_SAYS = "the exception (hotels lowest in Northern Ireland)"
DESCRIPTION_SAYS = "Hotels (red) are highest in England, Scotland and Wales, and lowest in"
#: The reviewer's verdict the fixed review lets it give t4c1x1.
UNFAITHFUL = {
    "chunks": [{"id": "t4c1", "examples": [{
        "id": "t4c1x1", "instance": True, "faithful": False,
        "problem": "It says hotels are lowest in Northern Ireland; the document says "
                   "'Hotels are highest everywhere' and caravans are unusually high there.",
    }], "check": None}],
}


def lesson() -> tuple[Lesson, dict[str, dict[str, Any]]]:
    """The compile's view of the session's lesson: its document, tasks and plan."""
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    source = plans.cut(plans.reading("describe-image"), plan)
    extracted = extract_tasks(source)
    tasks = [item.task for item in extracted if item.task is not None]
    masked = {cq.paragraph_id: cq for cq in checking_questions(source)}
    built = Lesson(source, plan, extracted, masked, source_facts(source, tasks),
                   CompileReport())
    return built, {t["id"]: t for t in plan["targets"]}


def _pictures(message: str) -> str:
    return message[message.index("THE DOCUMENT'S PICTURES"):]


def test_t4s_review_reads_m1_by_what_the_document_says_of_it_not_by_its_description() -> None:
    built, targets = lesson()
    message = _review_message(targets["t4"], built, targets)
    # The example is judged by what it says to notice, and M1 is read in the pictures note.
    line = next(x for x in message.splitlines() if "example t4c1x1" in x)
    assert "picture M1 (under THE DOCUMENT'S PICTURES)" in line and USE_SAYS in line
    note = _pictures(message)
    assert "- M1, as a reader of the picture described it:" in note
    assert DESCRIPTION_SAYS in note
    said = note[note.index("What the document itself says about it:"):]
    assert all(words in said for words in DOCUMENT_SAYS)
    assert "[P68]" in said and "[P69]" in said
    # The worked example's model response is its task's secret: withheld, since the
    # review's findings go back to the author.
    assert MODEL_RESPONSE not in message
    # A practice task's picture is never listed.
    assert "- M2," not in note and "- M3," not in note


def test_t1s_case_in_words_is_reviewed_beside_what_the_document_says_of_the_chart() -> None:
    built, targets = lesson()
    message = _review_message(targets["t1"], built, targets)
    assert "The image gives a lot of interesting information about various aspects" in message
    said = _pictures(message)
    assert "- M1, as a reader of the picture described it:" in said
    assert all(words in said for words in DOCUMENT_SAYS)


def test_the_reviewer_is_told_the_documents_words_outrank_a_pictures_description() -> None:
    assert ("A picture example is the document's own picture, so it is judged by what it "
            "says to notice in it") in REVIEW_SYSTEM
    assert ("its description was written from the picture by a reader that can be wrong, so "
            "it counts only where the document says nothing, and where the two disagree the "
            "document is right") in REVIEW_SYSTEM
    assert ("so a picture example or a picture case whose description the document's own "
            "words about the picture contradict is unfaithful too") in REVIEW_SYSTEM
    assert "when one is not an instance or not faithful" in REVIEW_REPAIR


def test_an_unfaithful_verdict_on_t4s_picture_example_is_kept_and_drops_it() -> None:
    built, targets = lesson()
    t4 = copy.deepcopy(targets["t4"])
    review = _read_review(UNFAITHFUL, t4, [])
    assert set(review.unfaithful) == {"t4c1x1"} and review.not_instances == {}
    assert any(line.startswith("- example t4c1x1: states what the document contradicts")
               for line in review.own())
    settled = _after_review(t4, review, built)
    assert [[e["id"] for e in c["examples"]] for c in settled["chunks"]] == [[], ["t4c2x1"]]
    assert ("t4: t4c1x1 dropped on review: it states what the document contradicts or does "
            "not give") in built.report.warnings
    # A picture is still never called a restatement.
    restated = copy.deepcopy(UNFAITHFUL)
    restated["chunks"][0]["examples"][0].update(instance=False, faithful=True)
    assert _read_review(restated, t4, []).not_instances == {}


def test_a_picture_examples_unfaithful_notice_is_repaired_then_dropped() -> None:
    """The scripted compile's own picture example (I1, placed by code on t1c2), given a
    "what to notice" the reviewer finds unfaithful: the author repairs it, and a repair the
    final review still finds unfaithful is dropped, the picture placed again with nothing
    said to notice in it."""
    claim = "Notice that oral fluency is the first row."
    finding = {**copy.deepcopy(CLEAN_REVIEW), "chunks": [{"id": "t1c2", "examples": [
        {"id": "t1c2x1", "instance": True, "faithful": False,
         "problem": "the document's table lists content first"}]}]}
    repair = {"chunks": [{"id": "t1c2", "examples": [
        {"kind": "picture", "text": "", "media": ["I1"], "cites": ["P5"],
         "use": "Notice the three rows: content, pronunciation and oral fluency."}]}]}

    def with_claim() -> ScriptedCompiler:
        model = recording_compiler(reviews={"t1": [finding, CLEAN_REVIEW]},
                                   repairs={"t1": repair})
        original = model._reply

        def reply(system: str, messages: list[dict[str, str]], stage: str) -> Any:
            # The author's first reply puts the claim on the picture code places on t1c2.
            got = original(system, messages, stage)
            if stage == "author" and "independent reviewer" not in messages[-1]["content"]:
                got = copy.deepcopy(got)
                got["chunks"][1]["examples"] = [
                    {"kind": "picture", "text": "", "media": ["I1"], "cites": ["P5"],
                     "use": claim}]
            return got

        model._reply = reply
        return model

    model = with_claim()
    plan = compiled(model)
    [asked] = _review_repairs(model)
    assert "- example t1c2x1: states what the document contradicts or does not give" in asked
    [example] = [e for e in plan.targets[0].examples() if e.picture]
    assert example.use == "Notice the three rows: content, pronunciation and oral fluency."

    still = with_claim()
    still.reviews = {"t1": [finding, finding]}
    plan = compiled(still)
    assert any("t1c2x1 dropped on review: it states what the document contradicts" in w
               for w in plan.warnings)
    assert all(e.use != claim for e in plan.targets[0].examples())


# -- t12: a target with no chunk keeps no target check ----------------------------------------
#
# t12 ("Practice: comparing maps") is built from Practice Task 2's blocks only (P79-P86, all
# task T3's), so its author had nothing of its own to teach from. Its first reply was
# unreadable; the fresh one, and both repairs, cited other targets' blocks (the compile's
# log: P43, P28, P55, P31, P26, P33, P47, P35, P57, P48, P37, P38). Code dropped every point
# for citing outside t12's blocks, and every chunk with them, but kept the target check
# t12k: its case t12kc cites P43, and so does t12k.3, so that criterion stood on its case's
# block alone. The session's plan carried t12 with no chunk and t12k asking for the whole
# capability. The target as its author left it, its points and criteria cited as the log
# names them:

#: Each chunk's points' citations, then its check's criteria's, as the compile's log names
#: them (``compile_target target=t12``).
_T12_CITES = {
    "t12c1": ([["P43"], ["P28", "P55"], ["P31"], ["P26"]], [["P28", "P55"], ["P26"], ["P31"]]),
    "t12c2": ([["P33", "P47"], ["P33"], ["P35", "P57"], ["P37"]], [["P35"], ["P57"]]),
    "t12c3": ([["P48"], ["P35"], ["P38"]], [["P35"], ["P37"]]),
}
_T12K_CITES = [["P26"], ["P28", "P55"], ["P43"], ["P33"], ["P35", "P57"]]


def _t12_as_authored(targets: dict[str, dict[str, Any]], built: Lesson) -> dict[str, Any]:
    known = built.source.by_id()
    t12 = copy.deepcopy(targets["t12"])

    def criteria(check_id: str, cites: list[list[str]]) -> list[dict[str, Any]]:
        return [{"id": f"{check_id}.{n}", "says": f"Uses what {', '.join(c)} teaches.",
                 "cites": c} for n, c in enumerate(cites, start=1)]

    chunks = []
    for cid, (points, checked) in _T12_CITES.items():
        chunks.append({
            "id": cid, "altAngle": "", "examples": [], "checkedBy": "",
            "points": [{"id": f"{cid}p{n}", "text": known[c[0]].text, "cites": c, "board": []}
                       for n, c in enumerate(points, start=1)],
            "check": {"id": f"{cid}k", "kind": "explain", "uses": "", "case": None,
                      "intent": "Verifies the learner can explain the idea.",
                      "criteria": criteria(f"{cid}k", checked)},
        })
    whole = t12["targetCheck"]
    kept = whole["criteria"][0]
    whole["criteria"] = criteria("t12k", _T12K_CITES)
    whole["criteria"][2] = kept  # t12k.3, as the session's plan kept it
    return {**t12, "chunks": chunks, "targetCheck": whole}


def test_t12s_target_check_goes_with_its_last_chunk() -> None:
    built, targets = lesson()
    # The session's plan: no chunk, and t12k standing on t12k.3 and its case's block.
    assert targets["t12"]["chunks"] == []
    assert [c["id"] for c in targets["t12"]["targetCheck"]["criteria"]] == ["t12k.3"]
    assert targets["t12"]["targetCheck"]["case"]["cites"] == ["P43"]
    settled = settle_target(_t12_as_authored(targets, built), built)
    assert settled["chunks"] == []
    assert settled["targetCheck"] is None
    assert "t12: t12k removed: no chunk of the target is left to teach toward it" in (
        built.report.warnings)
    # It still runs Practice Task 2.
    assert [task["id"] for task in settled["tasks"]] == ["T3"]
