"""A picture description the document contradicts loses only its contradicted sentences.

Live, 12 Nov 2026, local tcy/int: TCY's holiday-accommodation chart had one contradicted
statement and the picture check gave no description put right, so the whole description
was dropped and the tutor was told it had not seen the chart; the chart could then not be
ringed either.
"""

from __future__ import annotations

from tutor_agent.lesson.compiler import _without_contradicted

ABOUT = (
    "This is a grouped bar chart titled 'Holiday accommodation in 2010'. It compares hotels, "
    "self-catering, caravans and camping in England, Scotland, Wales and Northern Ireland. "
    "Self-catering is the second most popular choice in every country. Hotels are highest "
    "everywhere."
)


def test_only_the_contradicted_sentence_is_taken_out():
    left = _without_contradicted(
        ABOUT, ["Self-catering is the second most popular choice in every country"]
    )
    assert "second most popular" not in left
    assert left.startswith("This is a grouped bar chart") and "Hotels are highest" in left


def test_a_statement_found_in_no_sentence_drops_the_description():
    assert _without_contradicted(ABOUT, ["Camping is the most popular in Wales"]) == ""


def test_nothing_left_is_nothing():
    assert _without_contradicted("Hotels are highest everywhere.",
                                 ["Hotels are highest everywhere"]) == ""
