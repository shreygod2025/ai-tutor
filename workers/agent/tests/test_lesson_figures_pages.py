"""Figures in the shapes a document takes: a page that is nothing but a picture, a figure
that opens a section, and a figure the plan skipped."""

from __future__ import annotations

from tutor_agent.lesson.compiler import bind_protected
from tutor_agent.lesson.source import from_sources


def picture(media_id: str) -> dict:
    return {
        "id": media_id,
        "kind": "image",
        "assetId": f"asset-{media_id}",
        "title": "",
        "about": "",
    }


def test_a_page_that_is_only_a_picture_goes_with_the_text_before_it():
    src = from_sources(
        [
            {
                "id": "page-1",
                "text": "## Predicting\nThe diagram on the next page shows the cycle.\n",
            },
            {"id": "page-2", "text": "{{media:M1}}\n", "media": [picture("M1")]},
            {"id": "page-3", "text": "## Synonyms\nListen for synonyms and paraphrasing.\n"},
        ],
        title="Pages",
        locale="en",
    )
    figure = src.figure_paragraph("M1")
    assert figure is not None and figure.text == "The diagram on the next page shows the cycle."
    assert [m.id for m in src.media] == ["M1"]
    # Set in the text that introduces it, the figure needs no further anchor.
    anchor = src.figure_anchor("M1")
    assert anchor is None or anchor.kind != "heading"


def test_a_picture_before_any_text_goes_with_the_first_text_after_it():
    src = from_sources(
        [
            {"id": "page-1", "text": "{{media:M1}}\n", "media": [picture("M1")]},
            {"id": "page-2", "text": "## The cycle\nThe cycle has four stages.\n"},
        ],
        title="Pages",
        locale="en",
    )
    figure = src.figure_paragraph("M1")
    assert figure is not None and figure.text == "The cycle has four stages."
    assert [m.id for m in src.media] == ["M1"]


def test_a_figure_right_after_a_heading_opens_its_section_and_has_no_anchor():
    src = from_sources(
        [
            {
                "id": "page-1",
                "text": (
                    "Diagrams from past papers have included a beehive and a soda can.\n"
                    "## The operational cycle\n"
                    "Figure 2: the cycle {{media:M1}}\n"
                    "The cycle starts when the float sinks.\n"
                ),
                "media": [picture("M1")],
            }
        ],
        title="Sections",
        locale="en",
    )
    assert src.figure_anchor("M1") is None
    ids = [p.id for p in src.paragraphs]
    caption = src.figure_paragraph("M1").id
    plan = {
        "sections": [{"blockIds": ids, "targetIds": ["t1", "t2"]}],
        "targets": [
            {"id": "t1", "sources": [{"blockId": ids[0], "role": "teach"}]},
            {"id": "t2", "sources": [{"blockId": caption, "role": "example"},
                                     {"blockId": ids[-1], "role": "teach"}]},
        ],
    }
    # With no anchor the figure opens its section: wherever the plan put it stands.
    assert bind_protected(plan, src, [])["targets"] == plan["targets"]
