"""A figure is taught where the document introduces it.

A picture drawn on a page ends the paragraph it is set in, so its caption never swallows
the heading and text that follow it. The paragraph that introduces a figure ("the sample
flowchart below") is its anchor, across a page break; a plan that files the figure's
caption under another target is corrected in code: the caption's block moves to the
target that cites the block introducing it, and the picture is shown at that target's
chunk that cites it.
"""

from __future__ import annotations

from compile_support import ScriptedCompiler, compiled, plan_entry, plan_reply
from tutor_agent.lesson.blueprint import validate_v3
from tutor_agent.lesson.compiler import bind_protected
from tutor_agent.lesson.source import from_sources

PICTURE = {"id": "M1", "kind": "image", "assetId": "asset-1", "title": "", "about": ""}
RECORDING = {"id": "M2", "kind": "audio", "assetId": "asset-2", "title": "", "about": ""}

PAGE_ONE = """Flowchart completion
Flowchart completion questions show the steps of a process. The process has a start and
an end, with several steps in between.
The sample flowchart below shows three stages of a project to design a water treatment
system. Like many flowchart completion questions, it comes from Section 3.
"""

PAGE_TWO = """Example: a flowchart completion question (Section 3, Questions 21-24) {{media:M1}}
Strategy and tips
You will have a short time to prepare before the speakers begin talking. Use this time to
familiarise yourself with the question and to focus your mind on what to listen for.
1. Read the instructions
Read the instructions carefully, paying attention to how many words you may write.
"""


def lesson():
    return from_sources(
        [
            {"id": "page-1", "text": PAGE_ONE},
            {"id": "page-2", "text": PAGE_TWO, "media": [PICTURE]},
        ],
        title="Diagram labelling",
        locale="en",
    )


def test_a_picture_ends_its_paragraph_and_is_anchored_to_the_text_before_it():
    src = lesson()
    texts = [p.text for p in src.paragraphs]
    caption = next(p for p in src.paragraphs if p.media == ("M1",))
    assert caption.text == "Example: a flowchart completion question (Section 3, Questions 21-24)"
    # The picture ends its paragraph: what follows it starts a paragraph of its own.
    after = texts[texts.index(caption.text) + 1]
    assert after.startswith("Strategy and tips")
    # The figure's anchor is the paragraph before its caption, on the page before.
    anchor = src.figure_anchor("M1")
    assert anchor is not None and anchor.text.startswith("The sample flowchart below")
    assert anchor.source_id == "page-1" and caption.source_id == "page-2"


def test_a_recording_in_an_exercise_is_not_a_boundary_and_has_no_anchor():
    src = from_sources(
        [
            {
                "id": "page-1",
                "text": (
                    "Practice Test 1: Pollination Listen to the recording once. {{media:M2}}\n"
                    "Questions 1 to 5 are the five labels on the diagram.\n"
                ),
                "media": [RECORDING],
            }
        ],
        title="Practice",
        locale="en",
    )
    assert len(src.paragraphs) == 1 and "Questions 1 to 5" in src.paragraphs[0].text
    assert src.figure_anchor("M2") is None


def _plan(caption_with_strategy: bool):
    """Intro (P1-P3) taught by t1, the rest by t2; the caption P4 cited by t2 or t1."""
    src = lesson()
    ids = [p.id for p in src.paragraphs]
    caption = next(p.id for p in src.paragraphs if p.media)
    text = [i for i in ids if src.by_id()[i].kind != "heading"]
    intro = [i for i in text if ids.index(i) < ids.index(caption)]
    rest = [i for i in text if ids.index(i) > ids.index(caption)]
    first = [{"blockId": b, "role": "teach"} for b in intro]
    second = [{"blockId": b, "role": "teach"} for b in rest]
    (second if caption_with_strategy else first).append({"blockId": caption, "role": "example"})
    return src, caption, plan_reply(
        [(ids[0], caption, "brief", ["t1", "t2"]), (rest[0], ids[-1], "brief", ["t2"])],
        [plan_entry("t1", first), plan_entry("t2", second, needs=["t1"])],
    )


def test_a_caption_filed_under_another_target_is_moved_beside_its_anchor():
    src, caption, plan = _plan(caption_with_strategy=True)
    plan["sections"][0]["blockIds"] = [p.id for p in src.paragraphs][:4]
    plan["sections"][1]["blockIds"] = [p.id for p in src.paragraphs][4:]
    anchor = src.figure_anchor("M1").id
    bound = bind_protected(plan, src, [])
    first, second = bound["targets"]
    assert anchor in [r["blockId"] for r in first["sources"]]
    assert caption in [r["blockId"] for r in first["sources"]]
    assert caption not in [r["blockId"] for r in second["sources"]]
    # Already beside its anchor: nothing moves.
    src, caption, plan = _plan(caption_with_strategy=False)
    assert bind_protected(plan, src, [])["targets"] == plan["targets"]


def test_a_compiled_lesson_shows_the_figure_on_the_chunk_beside_its_introduction():
    src, caption, plan = _plan(caption_with_strategy=True)
    anchor = src.figure_anchor("M1").id
    rest = [r["blockId"] for r in plan["targets"][1]["sources"] if r["blockId"] != caption]

    def author(cites: list[str]) -> dict:
        return {"chunks": [{"points": [{"text": "A flowchart shows the steps of a process.",
                                        "cites": cites}]}]}

    model = ScriptedCompiler(src, plan=plan, authors={"t1": author([anchor]),
                                                      "t2": author(rest)})
    blueprint = compiled(model)
    first = blueprint.targets[0]
    assert caption in first.block_ids and anchor in first.block_ids
    assert [(e.media, e.cites) for e in first.examples() if e.picture] == [(["M1"], [caption])]
    assert not [m for e in blueprint.targets[1].examples() for m in e.media]
    assert validate_v3(blueprint, src) == []
