"""Live session c1011c5e (5 Nov 2026, Describe Image, the redesign build c585359): the
document's chart retold wrongly by the plan's made examples, replayed offline on the plan
the session taught (``fixtures/plans/describe-image-c1011c5e-t1t7.v3.json``, cut to t1-t7)
over the whole document it was compiled from (the blocks reading of
``PTE_Describe_Image_Lesson_2026``, M1 described as the session's plan describes it). No
model is called.

- M1, the holiday-accommodation chart, was described by its reader as "Hotels are highest
  for England, Scotland and Wales, lowest in Northern Ireland". The document says "Hotels
  are highest everywhere ... caravans are unusually high in Northern Ireland" (P68, P69),
  quotes "hotels were the most popular choice / in all four regions" (P38) and, in its
  model response, "Hotels were clearly the most popular option in every country" (P72).
  The plan carried the reader's words as what M1 shows, so the tutor was told them too.
- Six made examples retold M1 from that description: "three of the four regions" (t2c3x1,
  t2c4x1, t6c1x1, t7c1x1 and t10c1x1) and "camping in Wales is nearly 20 per cent"
  (t6c2x1; the chart shows about 14). Each target's review was shown M1's description and
  the blocks of the worked example (P68, P69) and passed them: the description agreed
  with them, P38 stands in another section, P72 is a secret, and the review judged them
  among nine jobs. t2c3x1 went on the board at ledger 8.1 and the tutor endorsed it ("That
  phrase covers the image accurately").

A picture's description is now checked against what the whole document says about it
before anything is planned, and put right from the document's words or dropped; and every
example and case of the plan, wherever it sits, is judged by a review of its own against
the document's words about the pictures: what one says to notice about a picture is put
right, or else the instance is dropped. Nothing is made for a lesson any more, so no
instance retells a picture in words of its own: the fixture holds the document's words where
the session's plan held its made examples and cases, on the same ids, and those words are
never rewritten.
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import test_blueprint_v3 as plans
from compile_support import RECORDING_AUTHOR, recording_compiler, recording_source
from compile_support import example as authored_example
from support import RECORDING_MEDIA
from tutor_agent.lesson.blueprint import TargetV3
from tutor_agent.lesson.compiler import (
    PICTURE_FACTS_SYSTEM,
    PICTURE_REVIEW_SYSTEM,
    CompileReport,
    Lesson,
    ReplyTruncated,
    _check_pictures,
    _review_pictures,
    checking_questions,
    compile_lesson,
    extract_tasks,
    source_facts,
)
from tutor_agent.lesson.source import LessonSource

PLAN = (
    Path(__file__).resolve().parent / "fixtures" / "plans"
    / "describe-image-c1011c5e-t1t7.v3.json"
)
#: M1's description, as the session's plan carried it, and its statement the document
#: contradicts.
WRONG = "Hotels are highest for England, Scotland and Wales, lowest in Northern Ireland"
#: What the document says about M1 beside it (P68, P69) and in a tip (P38).
DOCUMENT_SAYS = {
    "P68": "Hotels are highest everywhere",
    "P69": "caravans are unusually high in Northern Ireland",
    "P38": "hotels were the most popular choice / in all four regions",
}
#: The worked example's model response (P72): a secret of its task, never shown.
MODEL_RESPONSE = "Hotels were clearly the most popular option in every country"
#: M1's description put right from the document's words.
PUT_RIGHT = (
    "This is a grouped vertical bar chart titled \"The holiday accommodation chosen by the "
    "British in 2010\", with the axis label \"Percentage\". Hotels are highest everywhere; "
    "caravans are unusually high in Northern Ireland."
)
#: What t2c3x1 says to notice, put right, as the reviewer of the pictures gives it.
T2C3X1_RIGHT = (
    "Notice that hotels are the most popular choice in all four regions, while caravans are "
    "unusually high in Northern Ireland."
)


class Scripted:
    """A compile model that answers each call with the next reply for its stage and keeps
    every message it was sent."""

    def __init__(self, **replies: list[Any]) -> None:
        self.replies = {stage: list(given) for stage, given in replies.items()}
        self.sent: list[tuple[str, str, str]] = []

    async def __call__(self, system, messages, *, stage, report):
        self.sent.append((stage, system, messages[-1]["content"]))
        reply = self.replies[stage].pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return copy.deepcopy(reply)


def document() -> LessonSource:
    """The whole document as the compile read it, M1 described as the session's plan
    describes it."""
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    about = {m["id"]: m.get("about") or "" for m in plan["media"]}
    whole = plans.reading("describe-image")
    return replace(whole, media=tuple(replace(m, about=m.about or about.get(m.id, ""))
                                      for m in whole.media))


def lesson(source: LessonSource | None = None) -> tuple[Lesson, list[dict[str, Any]]]:
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    source = source or document()
    extracted = extract_tasks(source)
    tasks = [item.task for item in extracted if item.task is not None]
    masked = {cq.paragraph_id: cq for cq in checking_questions(source)}
    built = Lesson(source, plan, extracted, masked, source_facts(source, tasks),
                   CompileReport())
    return built, plan["targets"]


def _checked(reply: Any) -> tuple[LessonSource, dict[str, tuple[str, ...]], CompileReport,
                                   Scripted]:
    source = document()
    built, _targets = lesson(source)
    model = Scripted(pictureFacts=[reply])
    report = CompileReport()
    checked, said = asyncio.run(_check_pictures(
        model, source, report, secrets=built.secrets, masked=built.masked,
    ))
    return checked, said, report, model


def _m1(about: str = PUT_RIGHT, contradicted: bool = True) -> dict[str, Any]:
    return {"pictures": [
        {"id": "M1", "blocks": ["P38", "P68", "P69", "P72"], "about": about,
         "contradicted": [{"says": WRONG, "document": "Hotels are highest everywhere",
                           "block": "P68"}] if contradicted else []},
        {"id": "M2", "blocks": [], "contradicted": [], "about": ""},
        {"id": "M3", "blocks": [], "contradicted": [], "about": ""},
    ]}


def _about(source: LessonSource, media_id: str) -> str:
    return source.media_by_id()[media_id].about


# -- M1's description, checked against the whole document --------------------------------------


def test_m1s_description_is_read_beside_every_block_of_the_document_but_a_secret() -> None:
    _checked_source, _said, _report, model = _checked(_m1())
    [(stage, system, message)] = model.sent
    assert stage == "pictureFacts" and system == PICTURE_FACTS_SYSTEM
    assert "- M1 (set on P65): " in message and WRONG in message
    # What the document says of M1, wherever it stands: beside it and in a tip of t8's.
    for block, words in DOCUMENT_SAYS.items():
        assert f"[{block}] " in message and words in message
    # The worked example's model response is its task's secret: never shown.
    assert MODEL_RESPONSE not in message and "[P72]" not in message


def test_m1s_description_is_put_right_from_the_documents_words() -> None:
    checked, said, report, _model = _checked(_m1())
    assert _about(checked, "M1") == PUT_RIGHT
    # The blocks about M1 are kept for the reviews, a block it was never shown (the secret
    # P72) aside; M2 and M3 stand as their reader wrote them.
    assert said["M1"] == ("P38", "P68", "P69")
    assert _about(checked, "M2") == _about(document(), "M2")
    assert any(w.startswith("picture M1: its description is put right from the document's "
                            f"words (the document contradicts \"{WRONG}\", where P68 says")
               for w in report.warnings)
    assert not report.degraded


def test_m1_loses_only_what_the_document_contradicts_rather_than_carry_a_wrong_one() -> None:
    # None put right, the same description again, or one that still says what the
    # document contradicts: M1 keeps its description less the sentence the document
    # contradicts (live, 12 Nov 2026: dropping all of it left a chart unseen and unringed).
    original = _about(document(), "M1")
    for about in ("", original, f"{PUT_RIGHT} {WRONG}."):
        checked, _said, report, _model = _checked(_m1(about))
        left = _about(checked, "M1")
        assert left and WRONG not in left and left != original
        assert any(w.startswith("picture M1: the sentences of its description the document "
                                "contradicts are taken out") for w in report.warnings)


def test_a_description_the_document_does_not_contradict_stands() -> None:
    checked, said, report, _model = _checked(_m1("", contradicted=False))
    assert _about(checked, "M1") == _about(document(), "M1")
    assert said["M1"] == ("P38", "P68", "P69") and not report.warnings


def test_a_check_that_cannot_be_had_leaves_the_descriptions_and_degrades_the_plan() -> None:
    checked, said, report, _model = _checked(ReplyTruncated("cut off"))
    assert _about(checked, "M1") == _about(document(), "M1") and said == {}
    assert report.degraded == ["the pictures' descriptions could not be checked"]


# -- the plan's instances about M1, wherever they sit ------------------------------------------


def _reviewed(*replies: Any) -> tuple[list[dict[str, Any]], Lesson, Scripted]:
    built, targets = lesson()
    built.pictures = {"M1": ("P38", "P68", "P69")}
    model = Scripted(pictureReview=list(replies))
    settled = asyncio.run(_review_pictures(model, copy.deepcopy(targets), built,
                                           asyncio.Semaphore(1)))
    return settled, built, model


def _instance(targets: list[dict[str, Any]], iid: str) -> dict[str, Any] | None:
    for target in targets:
        for chunk in target["chunks"]:
            for example in chunk["examples"]:
                if example["id"] == iid:
                    return example
    return None


FIRST = {"instances": [
    {"id": "t2c3x1", "picture": "M1", "faithful": False,
     "problem": "what to notice credits the chart with a relationship the document does not "
                "give; P68 says 'Hotels are highest everywhere'", "use": T2C3X1_RIGHT},
    {"id": "t6c2x1", "picture": "M1", "faithful": False,
     "problem": "what to notice credits the chart with a value neither the document nor the "
                "description gives", "use": ""},
    {"id": "t7c1x1", "picture": "M1", "faithful": False, "problem": "'the exception'",
     "use": "Notice it is a single sentence naming the dominant category."},
    {"id": "t3c2x1", "picture": "M1", "faithful": True, "problem": "", "use": ""},
]}
#: The second review passes t2c3x1 as put right and still finds t7c1x1's repair unfaithful.
SECOND = {"instances": [
    {"id": "t2c3x1", "picture": "M1", "faithful": True},
    {"id": "t7c1x1", "picture": "M1", "faithful": False, "problem": "'three regions'"},
]}


def test_every_instance_that_retells_m1_is_judged_against_what_the_document_says_of_it():
    _settled, _built, model = _reviewed(FIRST, SECOND)
    stage, system, message = model.sent[0]
    assert stage == "pictureReview" and system == PICTURE_REVIEW_SYSTEM
    pictures, instances = message.split("\nINSTANCES:\n")
    # M1 beside the document's words about it, wherever they stand, the secret aside.
    assert "- M1, as a reader of the picture described it: " in pictures and WRONG in pictures
    for block, words in DOCUMENT_SAYS.items():
        assert f"  [{block}] " in pictures and words in pictures
    assert MODEL_RESPONSE not in message
    assert "- M2," not in pictures and "- M3," not in pictures  # a practice task's
    # Every example of the plan in words, in whatever target it sits: the document's own,
    # with what it says to notice. Nothing is made for the lesson.
    lines = {line.split(" ", 2)[1]: line for line in instances.splitlines()}
    assert "made for the lesson" not in instances
    for iid in ("t2c3x1", "t2c4x1", "t6c1x1", "t6c2x1", "t7c1x1"):
        assert f"{iid} (an example in {iid[:-2]}, the document's own words): " in lines[iid]
        assert "| what to notice: " in lines[iid]
    # M1 shown as itself, by what to notice in it, and every practice case.
    assert lines["t3c2x1"].startswith("- t3c2x1 (an example in t3c2: the document's picture "
                                      "M1 itself) | what to notice: ")
    assert lines["t2kc"].startswith("- t2kc (the practice case of check t2k, the document's "
                                    "own words): Did I describe the main features")


def test_an_unfaithful_one_is_put_right_or_else_dropped() -> None:
    settled, built, model = _reviewed(FIRST, SECOND)
    # Only what was put right is reviewed again.
    again = model.sent[1][2].split("\nINSTANCES:\n")[1]
    assert sorted(line.split(" ", 2)[1] for line in again.splitlines()) == ["t2c3x1", "t7c1x1"]
    assert T2C3X1_RIGHT in again
    # Put right and passed: the plan carries what to notice put right, and the document's
    # words as they are.
    original = _instance(lesson()[1], "t2c3x1")
    put_right = _instance(settled, "t2c3x1")
    assert put_right["use"] == T2C3X1_RIGHT and put_right["text"] == original["text"]
    # Not put right, or still unfaithful put right: dropped.
    assert _instance(settled, "t6c2x1") is None and _instance(settled, "t7c1x1") is None
    # Everything else stands as it was.
    assert _instance(settled, "t2c4x1") == _instance(lesson()[1], "t2c4x1")
    assert _instance(settled, "t3c2x1")["use"]
    warnings = built.report.warnings
    assert any(w.startswith("t2: t2c3x1 put right on the review of the pictures: it said of "
                            "picture M1 what the document contradicts") for w in warnings)
    assert any(w.startswith("t6: t6c2x1 dropped on the review of the pictures: it says of "
                            "picture M1 what the document contradicts") for w in warnings)
    assert ("t7: t7c1x1 dropped on the review of the pictures: put right, it still says what "
            "the document contradicts or does not give") in warnings
    assert not built.report.degraded


def _check_of(targets: list[dict[str, Any]], check_id: str) -> dict[str, Any] | None:
    for target in targets:
        whole = target.get("targetCheck")
        if whole and whole["id"] == check_id:
            return whole
        for chunk in target["chunks"]:
            if chunk.get("check") and chunk["check"]["id"] == check_id:
                return chunk["check"]
    return None


def test_a_practice_case_found_unfaithful_is_dropped_never_given_what_to_notice() -> None:
    # Live, 9 Nov 2026, the re-plan of Describe Image on 405baae: the reviewer gave a case
    # "what to notice", it was written onto the case, and the whole compile failed on the
    # case's shape ("check.case.use Extra inputs are not permitted").
    assert _check_of(lesson()[1], "t2k")["case"]["id"] == "t2kc"  # a target check's
    assert _check_of(lesson()[1], "t4c1k")["case"]["id"] == "t4c1kc"  # a chunk check's
    noticed = "Identify the visual immediately and the strongest pattern."
    first = {"instances": [
        {"id": case, "picture": "M1", "faithful": False,
         "problem": "it says of M1 what the document does not give", "use": noticed}
        for case in ("t2kc", "t4c1kc")
    ]}
    settled, built, model = _reviewed(first)
    assert len(model.sent) == 1  # nothing was put right, so nothing is reviewed again
    for check_id in ("t2k", "t4c1k"):
        check = _check_of(settled, check_id)
        assert check is None or check["case"] is None
    for target in settled:
        TargetV3.model_validate(target)
    for owner, case in (("t2", "t2kc"), ("t4", "t4c1kc")):
        assert any(w.startswith(f"{owner}: {case} dropped on the review of the pictures: it "
                                "says of picture M1 what the document contradicts")
                   for w in built.report.warnings)


def test_a_repair_that_cannot_be_reviewed_again_is_dropped() -> None:
    settled, built, _model = _reviewed(FIRST, ReplyTruncated("cut off"))
    assert _instance(settled, "t2c3x1") is None and _instance(settled, "t7c1x1") is None
    assert built.report.degraded == ["the review of the instances put right failed"]


def test_a_review_of_the_pictures_that_cannot_be_had_leaves_the_plan_degraded() -> None:
    settled, built, _model = _reviewed(ReplyTruncated("cut off"))
    assert _instance(settled, "t2c3x1") == _instance(lesson()[1], "t2c3x1")
    assert built.report.degraded == ["the review of the instances about the pictures failed"]


def test_a_picture_example_found_unfaithful_keeps_its_picture_with_nothing_to_notice() -> None:
    finding = {"instances": [{"id": "t3c2x1", "picture": "M1", "faithful": False,
                              "problem": "what to notice is wrong", "text": "", "use": ""}]}
    settled, _built, _model = _reviewed(finding)
    shown = _instance(settled, "t3c2x1")
    assert shown is not None and shown["media"] == ["M1"] and shown["use"] == ""


# -- the whole compile: the plan carries the description put right ------------------------------


def test_the_compile_checks_the_pictures_first_and_reviews_their_instances_last() -> None:
    """The scripted Repeat Sentence compile, its scoring table I1 described wrongly: the
    plan's media carry the description put right, its digest is the document's as read, and
    the review of the instances about the pictures runs after every target's review."""
    wrong = [dict(m) for m in RECORDING_MEDIA]
    wrong[1]["about"] = "A table with two rows: content and pronunciation."
    # Its chunk on the chunking shows I1 and says what to notice in it.
    reply = copy.deepcopy(RECORDING_AUTHOR)
    reply["chunks"][1]["examples"] = [authored_example(
        "x1", "picture", "", ["P5"], media=["I1"],
        use="The table names the three scoring areas.")]
    model = recording_compiler(
        src=recording_source(wrong), authors={"t1": reply},
        pictures={"pictures": [{
            "id": "I1", "blocks": ["P5"], "about": "A table with three rows: content, "
            "pronunciation and oral fluency.",
            "contradicted": [{"says": "two rows: content and pronunciation", "block": "P5",
                              "document": "lists content, pronunciation and oral fluency"}],
        }]},
    )
    read = model.src.digest
    plan = asyncio.run(compile_lesson(model.src, model=model))
    stages = model.stages()
    assert stages[0] == "pictureFacts" and stages[-1] == "pictureReview"
    assert stages.index("pictureReview") > max(i for i, s in enumerate(stages) if s == "review")
    assert plan.media_by_id()["I1"].about == ("A table with three rows: content, pronunciation "
                                              "and oral fluency.")
    assert plan.source_digest == read
    # The review of the pictures reads the plan's instances beside I1 put right.
    [message] = model.messages("pictureReview")
    assert "three rows: content, pronunciation and oral fluency" in message
    assert ("- t1c2x1 (an example in t1c2: the document's picture I1 itself) | what to "
            "notice: The table names the three scoring areas.") in message
