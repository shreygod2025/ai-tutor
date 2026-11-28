"""A turn that answers the learner puts up what it teaches before it is spoken.

TCY (15 Oct 2026, item 10): "the tutor asks students to look at a graph before the graph
appears". A turn that answers the learner can go on to the next move in the same breath, and
no ``begin`` runs for it: the picture its check is built on goes up before the turn is
spoken; a passage it is built on is its case, offered for its token and drawn as the tutor
leads to it; and a passage counts as shown only once it is drawn.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from support import (
    ANSWER,
    PICTURE,
    _target,
    blueprint,
    check_intent,
    judged,
    live_for,
    picture_plan,
    to_check,
)
from tutor_agent.lesson.pedagogy import Credit
from tutor_agent.lesson.response import accept_assessment

PASSAGE = "Astronomy is a multifaceted scientific discipline"
#: What the learner said earlier of the second target's first chunk: a claim, which has it
#: checked first, on its instance, before it is taught.
CLAIM = "I already read in thought groups"


def _plan(instance: str = "passage") -> Any:
    """The first target's chunks ask nothing and it closes on the document's question; the
    second opens on a chunk whose check is built on its instance: the passage to read
    aloud, or the picture."""
    first = _target("s1", "Not a race", check=False, example=False)
    second = _target("s2", "Thought groups", example=False, check=False)
    second["chunks"][0]["examples"] = [
        {"id": "s2x1", "kind": "picture", "media": ["M1"], "cites": ["P1"],
         "use": "Where the line stays level."}
        if instance == "picture" else
        {"id": "s2x1", "kind": "passage", "text": PASSAGE, "cites": ["P1"],
         "use": "Where one thought group ends."}
    ]
    second["chunks"][0]["check"] = check_intent(
        "s2c1k", "They read the line aloud in thought groups.", "pauses between thought groups",
        kind="perform", uses="s2x1",
    )
    return blueprint(targets=[first, second], media=[
        {"id": "M1", "kind": "image", "assetId": "asset-1", "title": PICTURE},
    ])


def _answered(
    verdict: str, instance: str = "passage", reason: str = "",
) -> tuple[Any, Any, Any]:
    """The first target's mastery question answered live and assessed ``verdict`` (for
    ``reason``, when given), after the learner claimed the second target's first chunk (the
    evidence reader's credit)."""
    live, state = live_for(_plan(instance))
    to_check(live.engine)
    assert live.engine.pending_check == "s1q1"
    live.engine.credit((Credit("s2c1k.1", CLAIM, 1, "claimed"),), 1)
    live.user_turn(ANSWER)
    reading = judged(live, verdict)
    if reason:
        reading = json.dumps({**json.loads(reading), "reason": reason})
    selected = accept_assessment(live.engine, live.current, reading)
    live.current = selected
    return live, state, selected


@pytest.mark.parametrize("instance", ["picture", "passage"])
def test_an_answer_turn_that_asks_the_next_check_first_shows_its_instance_first(instance):
    async def run() -> None:
        live, state, selected = _answered("correct", instance)
        assert selected.decision.action == "advance"
        then = selected.then
        assert then is not None and then.target.id == "s2" and then.check_id == "s2c1k"
        assert then.purpose == "check_first"
        assert not any(line.startswith("diagram:") for line in state.document.log)
        await live.prepare_turn(selected)
        if instance == "picture":
            assert f"diagram:{PICTURE}" in state.document.log
        else:
            # A passage the check works on is its case: offered for its token, it goes up
            # as the tutor leads to it, under its part's heading, never before the turn.
            assert not any(line.startswith(f"note:{PASSAGE}") for line in state.document.log)
            assert [item.id for item in selected.cases] == ["s2x1"]
            await live.board_token("s2x1")
            log = state.document.log
            assert log.index("heading:Thought groups") < log.index(f"note:{PASSAGE}")
            # Drawn, so shown: the next card will not offer the passage again.
            assert " ".join(PASSAGE.split()).casefold() in live.engine._shown
        # Once per beat: a second call draws nothing more.
        drawn = len(state.document.log)
        assert drawn
        await live.prepare_turn(selected)
        assert len(state.document.log) == drawn

    asyncio.run(run())


def test_a_rephrase_shows_nothing_of_the_next_move_and_its_passage_stays_on_offer():
    async def run() -> None:
        # An answer off its point: the question put again in fresh words, the one
        # response that keeps it open.
        live, state, selected = _answered("incorrect", reason="off_topic")
        assert selected.decision.action == "rephrase" and not selected.auto_reveal
        await live.prepare_turn(selected)
        assert not any(line.startswith("diagram:") for line in state.document.log)
        assert not any(line.startswith(f"note:{PASSAGE}") for line in state.document.log)
        assert " ".join(PASSAGE.split()).casefold() not in live.engine._shown
        # The rephrase was heard and the question answered, right: the turn that moves
        # on offers the passage, still unshown.
        live.engine.after_tutor(selected, "TONE: encourage\nThink about the rhythm. " + (
            "Why does steady reading score better than fast reading?"
        ))
        live.user_turn(ANSWER)
        advanced = accept_assessment(live.engine, live.current, judged(live, "correct"))
        assert advanced.decision.action == "advance"
        assert [item.text for item in advanced.cases] == [PASSAGE]

    asyncio.run(run())


def test_a_beat_code_starts_is_prepared_by_begin_and_never_drawn_twice():
    async def run() -> None:
        live, state = live_for(picture_plan())
        await live.begin(live.engine.opening())
        drawn = list(state.document.log)
        await live.prepare_turn(live.current)
        assert state.document.log == drawn

    asyncio.run(run())
