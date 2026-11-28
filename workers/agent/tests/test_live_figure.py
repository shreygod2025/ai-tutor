"""A figure the tutor draws on request (``lesson.figure``): the tutor's turn says what it will
draw and writes ``[[figure: what it shows]]``; the lesson's model writes the figure on a
private call while that turn is spoken, checked as a planned figure is; the turn after draws
it part by part as the tutor names each part, and the lesson goes on where it was. Live,
12 Nov 2026, Shiftora session 30c39566: asked for a free body diagram, the tutor said it could
only write words."""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from typing import Any

from support import BRAIN, _lines, picture_plan
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.lesson.compiler import DIAGRAM_RULES, FIGURE_SPEC_RULES
from tutor_agent.lesson.figure import author_card, figure_wanted, read_figure
from tutor_agent.lesson.live import FIGURE_BEAT, LiveLesson
from tutor_agent.lesson.prompts import FIGURE_MARK, TUTOR_SYSTEM

FORCES = {
    "kind": "diagram",
    "title": "Forces on the box",
    "shapes": [{"id": "box", "shape": "rect", "x": 50, "y": 30, "w": 22, "h": 14,
                "label": "4 kg box"}],
    "connectors": [
        {"from": "box", "direction": "right", "length": 24, "label": "push 30 N"},
        {"from": "box", "direction": "left", "length": 10, "label": "friction 10 N"},
    ],
}
ASKED = (
    "Let me sketch the forces on that box for you. "
    f"[[{FIGURE_MARK}: forces on a 4 kg box: push 30 N to the right, friction 10 N to the "
    "left]]"
)


class _Publisher:
    session_id = "test"

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def publish_board(self, commands, *, replace=False):
        self.sent.extend(commands)
        return "seg-1"


def _live() -> tuple[LiveLesson, _Publisher, list[str]]:
    publisher = _Publisher()
    cards: list[str] = []
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=ContinuousBoard(publisher),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )

    async def start_reply(card: str, *_args: Any, **_kwargs: Any) -> None:
        cards.append(card)

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    live = LiveLesson(
        picture_plan(), state=state, learner_name="Asha", session_seconds=None,
        start_reply=start_reply, schedule=lambda coro: coro.close(), session_id="test",
        on_complete=nothing, known=[],
    )
    live.current = live.engine.opening()
    return live, publisher, cards


def _reader(*answers: str, calls: list[str] | None = None):
    pending = list(answers)

    async def read(card: str) -> str:
        if calls is not None:
            calls.append(card)
        return pending.pop(0) if pending else ""

    return read


def test_the_tutor_is_taught_to_draw_a_figure_and_never_to_say_it_cannot():
    assert f"[[{FIGURE_MARK}: what it shows" in TUTOR_SYSTEM
    assert "Never say you cannot draw" in TUTOR_SYSTEM


def test_the_figure_mark_is_read_from_the_tutors_own_text():
    assert figure_wanted(ASKED).startswith("forces on a 4 kg box: push 30 N")
    assert figure_wanted("[[ Figure :  a  cycle ]]") == "a cycle"
    assert figure_wanted("Here is a note. [[note: F = ma]]") == ""


def test_a_written_figure_is_read_and_checked_as_a_planned_one_is():
    item, problems = read_figure("```json\n" + json.dumps(FORCES) + "\n```", "fig1")
    assert problems == [] and item is not None
    assert item.id == "fig1" and item.kind == "diagram" and item.pieces() == 3
    broken = {**FORCES, "connectors": [{"from": "crate", "to": "box"}]}
    item, problems = read_figure(json.dumps(broken), "fig1")
    assert item is not None and problems  # the board cannot draw an arrow from nothing
    assert read_figure("I would draw a box with two arrows.", "fig1") == (
        None, ["no JSON object was written"],
    )


def test_the_author_writes_by_the_rules_of_every_figure_and_puts_right_what_failed():
    card = author_card("a cycle of the seasons", topic="Seasons", asked="draw it please",
                       problems=["the figure: connector 1 names an unknown shape"])
    assert "WHAT TO DRAW, in the tutor's words: a cycle of the seasons" in card
    assert FIGURE_SPEC_RULES in card and "draw it please" in card
    assert "connector 1 names an unknown shape" in card
    # The plan's figure rules are the same rules, after what a planned figure is for.
    assert DIAGRAM_RULES.endswith(FIGURE_SPEC_RULES)


def test_a_turn_that_asks_for_a_figure_draws_it_in_the_turn_after(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, publisher, cards = _live()
    calls: list[str] = []

    async def run() -> None:
        asking = live.current
        live._figure_reader = _reader(json.dumps(FORCES), calls=calls)
        live._figure_from(ASKED)  # the sentence with the mark is released
        await live.board_token(f"{FIGURE_MARK}: forces on a 4 kg box")  # the mark draws nothing
        assert publisher.sent == []
        await live._carry_on(asking, None, handover_cut=False)
        figure = live.current
        assert figure.kind == FIGURE_BEAT and [item.id for item in figure.board] == ["fig1"]
        assert "[[fig1]]" in cards[-1] and '[[fig1.2]] "push 30 N"' in cards[-1]
        for token in ("fig1", "fig1.1", "fig1.2", "fig1.3"):
            await live.board_token(token)
        await live.tutor_final("Here is the box. This arrow is the push.", interrupted=False)

    asyncio.run(run())
    assert len(calls) == 1 and "forces on a 4 kg box" in calls[0]
    ops = {command.get("op") for command in publisher.sent}
    assert "arrow" in ops  # the force arrows went up as their tokens were said
    assert [line["id"] for line in _lines(caplog, "figure_written")] == ["fig1"]
    assert _lines(caplog, "figure_said")[0]["interrupted"] == "no"
    assert live._after_figure is None and live._figure is None


def test_a_figure_the_board_cannot_draw_is_tried_again_then_said_in_words(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, publisher, cards = _live()
    calls: list[str] = []

    async def run() -> None:
        asking = live.current
        live._figure_reader = _reader("a box with arrows", "{not json", calls=calls)
        live._figure_from(ASKED)
        await live._carry_on(asking, None, handover_cut=False)

    asyncio.run(run())
    assert len(calls) == 2 and "YOUR LAST TRY COULD NOT BE DRAWN" in calls[1]
    assert live.current.kind == FIGURE_BEAT and live.current.board == ()
    assert "YOUR FIGURE, IN WORDS" in cards[-1]
    assert _lines(caplog, "figure_lost")
    assert publisher.sent == []


def test_the_learners_turn_drops_a_figure_still_being_written(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, _publisher, _cards = _live()

    async def run() -> None:
        never = asyncio.Event()

        async def slow(_card: str) -> str:
            await never.wait()
            return json.dumps(FORCES)

        live._figure_reader = slow
        live._figure_from(ASKED)
        work = live._figure[2]
        await asyncio.sleep(0)
        live._learner_turn_starts()
        await asyncio.sleep(0)
        assert work.cancelled() and live._figure is None

    asyncio.run(run())
    assert _lines(caplog, "figure_dropped")[0]["reason"] == "their turn came first"


def test_a_turn_that_asks_for_a_figure_hands_over_nothing_and_its_question_follows_it(caplog):
    """Live, 12 Nov 2026, local Shiftora session 29d4808a: the turn that asked for a figure
    was one that hands a question over, and its last sentence ("Watch how the acceleration
    arrow changes between the two.") was taken for the question and written on the board.
    A turn that asks for a figure asks nothing: the question comes after the figure."""
    from test_live_fidelity import at_handover, chunks, lesson

    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> tuple[LiveLesson, list[str]]:
        live, cards = lesson()
        await at_handover(live)
        asking = live.current
        text = (
            f"Let me sketch that for you. [[{FIGURE_MARK}: a box with a push and a pull on "
            "it]] Watch how the two arrows compare."
        )
        out = "".join([
            piece async for piece in live.stream(
                chunks([text]), figure=_reader(json.dumps(FORCES)),
            )
        ])
        assert live._handover_cut is asking
        await live.tutor_final(out.strip(), interrupted=False)
        assert live.current.kind == FIGURE_BEAT and live.current.board
        await live.tutor_final("Here is the box, and this arrow is the push.", interrupted=False)
        return live, cards

    live, cards = asyncio.run(run())
    assert _lines(caplog, "ask_marked") == []
    (held,) = _lines(caplog, "handover_held")
    (repair,) = _lines(caplog, "ask_repair")
    assert held["reason"] == "a figure comes first" and repair["why"] == "figure"
    # The question is put once the figure is heard, in the ask repair's own turn.
    assert live.current.kind == "ask" and live.current.waits and cards[-1] == live.current.card


def test_a_turn_that_asks_for_a_figure_and_its_question_keeps_it_and_the_figure_hands_it_back(
    caplog,
):
    """Live, 12 Nov 2026, local Shiftora session: the turn that asked for the free body
    diagram also put its card's question, and the ask repair put it in full again after the
    figure. A question the turn asked stands; the figure turn hands it back in a few words."""
    from test_live_fidelity import at_handover, chunks, lesson

    caplog.set_level(logging.INFO, logger=BRAIN)
    question = "So, how does the push compare with the friction?"

    async def run() -> tuple[LiveLesson, list[str]]:
        live, cards = lesson()
        await at_handover(live)
        text = (
            f"Let me sketch that for you. [[{FIGURE_MARK}: a box with a push and a pull on "
            f"it]] {question}"
        )
        out = "".join([
            piece async for piece in live.stream(
                chunks([text]), figure=_reader(json.dumps(FORCES)),
            )
        ])
        assert live._handover_cut is None
        await live.tutor_final(out.strip(), interrupted=False)
        assert live.current.kind == FIGURE_BEAT
        await live.tutor_final("Here is the box, and this arrow is the push.", interrupted=False)
        return live, cards

    live, cards = asyncio.run(run())
    assert [line["text"] for line in _lines(caplog, "ask_marked")] == [question]
    assert _lines(caplog, "handover_held") == [] and _lines(caplog, "ask_repair") == []
    figure_cards = [card for card in cards if card.startswith("TURN CARD — YOUR FIGURE")]
    assert "hand them back the question you asked just before the figure" in figure_cards[-1]
    assert live.engine.floor_open and live.current.kind == FIGURE_BEAT


def test_a_figure_is_never_asked_for_in_a_figures_own_turn_or_twice_in_a_turn(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, _publisher, _cards = _live()

    async def run() -> None:
        live._figure_reader = _reader(json.dumps(FORCES))
        live._figure_from(ASKED)
        live._figure_from(ASKED)  # the same mark read again: still the one figure
        live._figure_from(f"[[{FIGURE_MARK}: a second figure]]")
        live._drop_figure("test over")

    asyncio.run(run())
    reasons = [line["reason"] for line in _lines(caplog, "figure_withheld")]
    assert reasons == ["one figure a turn"]
