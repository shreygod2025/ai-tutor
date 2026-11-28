"""A figure the tutor draws on request during a lesson.

The plan draws the figures it decided on when the lesson was prepared
(``compiler.DIAGRAM_RULES``). Any other figure the tutor draws in its own turn: when the
learner asks to see something drawn ("draw a free body diagram"), or when a figure shows what
it is explaining better than words, it says in one sentence what it will draw and writes
``[[figure: what it shows, each part with its label]]`` (``prompts.FIGURE_MARK``). The mark
is silent. While that sentence is spoken, the lesson's own model writes the figure on a
private call (``author_card``), in the form and under the rules of a planned figure
(``compiler.FIGURE_SPEC_RULES``), and code checks it as it checks a plan's
(``blueprint.board_problems``): only what the board can physically draw. The turn after
draws it part by part as the tutor names each part (``prompts.figure_card``), exactly like a
planned figure, and the lesson then goes on where it was (``LiveLesson._carry_on``).

Live, 12 Nov 2026, Shiftora session 30c39566: asked for a free body diagram, the tutor said
"I can only write words on this board, not draw arrows" and wrote a note: a figure could go
up only where the plan had put one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError

from tutor_agent.lesson.blueprint import DIAGRAM_FIELDS, BoardItem, board_problems
from tutor_agent.lesson.prompts import FIGURE_MARK

#: A figure drawn on request is board item ``fig1``, ``fig2`` and so on, in the session's
#: order: never an id of the plan's (``t1c2b1``), so its tokens can only be its own.
FIGURE_ID = "fig"

_MARK = re.compile(r"\[\[\s*" + FIGURE_MARK + r"\s*:\s*(.*?)\s*\]\]", re.IGNORECASE | re.DOTALL)
_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def figure_wanted(text: str) -> str:
    """What the first ``[[figure: ...]]`` mark in the tutor's own text asks to be drawn,
    or "" when it has none. The mark is the tutor's protocol, read like every other mark;
    nothing here reads the learner's words."""
    found = _MARK.search(text or "")
    return " ".join(found.group(1).split()) if found else ""


def author_card(
    what: str, *, topic: str, asked: str = "", problems: Sequence[str] = (),
) -> str:
    """The private card the lesson's model writes the figure from: what the tutor said it
    would draw, the lesson it is in, and the rules every figure is written by. ``problems``:
    what the board could not draw of the first try, to put right in the second."""
    from tutor_agent.lesson.compiler import FIGURE_SPEC_RULES

    lines = [
        "FIGURE TO DRAW: write the figure, nothing else.",
        f'The tutor is about to draw a labelled figure on the whiteboard, in a lesson on '
        f'"{topic}", and talk it through part by part as each part goes up.',
    ]
    if asked.strip():
        lines.append(f'The learner had just said: "{" ".join(asked.split())}"')
    lines += [
        f"WHAT TO DRAW, in the tutor's words: {what}",
        "",
        'Write the figure as ONE JSON object and nothing else, no words before or after it '
        'and no code fence: {"kind": "diagram", "title": "...", "shapes": [...], '
        '"connectors": [...], "labels": [...], "axes": {...}}, with only the keys the figure '
        "needs. The title is a few words naming the figure, or \"\" when it needs none. Draw "
        "what WHAT TO DRAW names, every part it names, and nothing it does not. Its labels, "
        "terms and values are the ones WHAT TO DRAW gives, as written; where the rules below "
        "speak of the document, read WHAT TO DRAW and the lesson in the conversation. Never a "
        "number, unit or quantity that neither gives.",
        "",
        FIGURE_SPEC_RULES,
    ]
    if problems:
        lines += [
            "",
            "YOUR LAST TRY COULD NOT BE DRAWN: " + "; ".join(problems)
            + ". Write it again with each of these put right.",
        ]
    return "\n".join(lines)


def read_figure(raw: str, item_id: str) -> tuple[BoardItem | None, list[str]]:
    """The figure the model wrote, as board item ``item_id``, with what the board cannot
    draw of it (``board_problems``, the plan's own check). ``(None, problems)`` when there is
    no figure to read at all."""
    text = _FENCE.sub("", (raw or "").strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None, ["no JSON object was written"]
    try:
        spec: Any = json.loads(text[start : end + 1])
    except json.JSONDecodeError as error:
        return None, [f"the JSON could not be read ({error.msg})"]
    if not isinstance(spec, dict):
        return None, ["the figure must be one JSON object"]
    fields = {key: spec[key] for key in ("title", *DIAGRAM_FIELDS) if spec.get(key) is not None}
    try:
        item = BoardItem.model_validate({"id": item_id, "kind": "diagram", **fields})
    except ValidationError as error:
        return None, [f"the figure could not be read ({error.error_count()} problem(s))"]
    return item, board_problems(item, "the figure")
