"""The async evidence reader and the opening's private reading (REDESIGN 3.5), on a v3 lesson
taught by the real engine.

The evidence reader reads a content learner turn the private assessment did not read, for
credits against the open criteria (``response.evidence_request``, ``accept_credits``). Its
call is metered like any other (``generate``, the session's model node), starts once the
turn's INTENT line is read, runs off every lane beside the expression, and its credits are
applied on the turn lane in turn order (``engine.credit``): never holding the turn's speech
or the lane, applied once a turn, and applied even when the learner has moved on. The
opening's answer is read privately before the place turn's expression, metered, and
abandoned when the learner speaks again."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from typing import Any

import pytest

from support import (
    BRAIN,
    Context,
    Item,
    SessionRig,
    _lines,
    _live,
    run_virtual,
    taught_task_plan,
)
from test_blueprint_v3 import fixture
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.pedagogy.assessment import Assessment
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.livekit_session import _assessed_lesson_response
from tutor_agent.session_lanes import SessionTaskOwner, TurnOrdered

#: The engine's private cards' first lines (``prompts.evidence_card``,
#: ``prompts.place_reading_card``).
EVIDENCE_HEAD = "READ FOR EVIDENCE"
READING_HEAD = "READ THE OPENING ANSWER"
OPENING = "I have tried it twice. Fluency is my problem."
SAID = "I keep a steady pace so the listener can follow."
REPLY = "INTENT: answer\nTONE: calm\nThat is a good place to start. Here is the idea."


def data_of(card: str) -> dict[str, Any]:
    return json.loads(card.rsplit("DATA: ", 1)[1])


def reading(card: str, kind: str = "shown") -> str:
    """What a reader credits: the first open criterion, quoting the learner's first words."""
    data = data_of(card)
    opened = data.get("openCriteria") or []
    words = str(data.get("learnerAnswer", "")).split()
    credits = [
        {"criterion": opened[0]["id"], "quote": " ".join(words[:4]), "kind": kind},
    ] if opened and words else []
    return json.dumps({"claims": [], "credits": credits})


@pytest.fixture
def credited(monkeypatch) -> list[tuple[int, tuple[Any, ...]]]:
    """Every ``engine.credit`` the session makes, in order, passed on to the engine."""
    calls: list[tuple[int, tuple[Any, ...]]] = []
    credit = LessonEngine.credit

    def spy(engine: Any, credits: Any, turn_id: int = 0) -> None:
        calls.append((int(turn_id), tuple(credits)))
        credit(engine, credits, turn_id)

    monkeypatch.setattr(LessonEngine, "credit", spy)
    return calls


def reader(delay: float, calls: list[tuple[float, str]] | None = None, *,
           kind: str = "shown") -> Any:
    async def read(card: str) -> str:
        if calls is not None:
            calls.append((asyncio.get_running_loop().time(), card))
        await asyncio.sleep(delay)
        return reading(card, kind)

    return read


async def chunks(parts: list[str]) -> Any:
    for part in parts:
        yield part


async def reply(rig: SessionRig, said: str, read: Any, text: str = REPLY) -> tuple[int, str]:
    """The learner speaks over the tutor's teaching turn; the reply streams with the
    evidence reader handed in, as the session hands it in."""
    rig.live.user_turn(said)
    turn = rig.live.turns.current
    out = "".join([
        part async for part in rig.live.stream(
            chunks([text]), evidence=lambda: rig.live.read_evidence(turn, read),
        )
    ])
    return turn, out


async def teaching(rig: SessionRig) -> None:
    """The greeting heard, the opening answer read privately and the place turn heard: the
    v3 lesson's first teaching turn is current. The place turn here says t1 in passing and
    asks nothing, as when the lesson cannot lead on to the next target's asking in the same
    turn (``LessonEngine._lead_on``), so the learner's words fall on a teaching turn."""
    rig.live.engine._lead_on = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    await rig.live.start()
    rig.live.user_turn(OPENING)
    rig.live.current = accept_assessment(
        rig.live.engine, rig.live.current, json.dumps({"claims": [], "credits": []}),
    )
    await rig.live.tutor_final("That is the idea of this part.", interrupted=False)
    assert rig.live.current.kind == "teach"


def v3_rig() -> SessionRig:
    plan, _source = fixture("read-aloud")
    return SessionRig(plan)


# -- the turn-ordered owner ---------------------------------------------------------------


def test_results_are_delivered_in_turn_order_whatever_order_the_work_finishes() -> None:
    async def run() -> tuple[list[tuple[int, str, float]], list[float]]:
        loop = asyncio.get_running_loop()
        lane = SessionTaskOwner(name="turn")
        delivered: list[tuple[int, str, float]] = []
        lane_work: list[float] = []

        async def other_lane_work() -> None:
            lane_work.append(loop.time())

        async def deliver(turn: int, result: str) -> None:
            delivered.append((turn, result, loop.time()))

        owner = TurnOrdered(schedule=lane.enqueue, deliver=deliver)

        async def work(seconds: float, result: str) -> str:
            await asyncio.sleep(seconds)
            return result

        assert owner.start(5, work(4.0, "five"))
        assert owner.start(7, work(1.0, "seven"))
        assert owner.start(9, work(2.0, "nine"))
        assert owner.running == (5, 7, 9)
        # The turn lane is never held by the work: lesson work queued now runs now.
        lane.enqueue(other_lane_work())
        await asyncio.sleep(6.0)
        await lane.close()
        return delivered, lane_work

    delivered, lane_work = run_virtual(run())
    assert lane_work == [0.0]
    assert [(turn, result) for turn, result, _at in delivered] == [
        (5, "five"), (7, "seven"), (9, "nine"),
    ]
    # Seven and nine finished first and waited for five; nothing was delivered before it.
    assert all(at == pytest.approx(4.0) for _turn, _result, at in delivered)


def test_a_turns_work_starts_once_and_failed_work_holds_nothing_back(caplog) -> None:
    async def run() -> tuple[list[int], bool]:
        lane = SessionTaskOwner(name="turn")
        delivered: list[int] = []

        async def deliver(turn: int, _result: str) -> None:
            delivered.append(turn)

        owner = TurnOrdered(schedule=lane.enqueue, deliver=deliver, name="evidence")

        async def fails() -> str:
            await asyncio.sleep(2.0)
            raise RuntimeError("provider gave up")

        async def works() -> str:
            await asyncio.sleep(1.0)
            return "ok"

        owner.start(3, fails())
        owner.start(4, works())
        again = works()
        started_again = owner.start(4, again)
        assert again.cr_frame is None  # closed, never awaited
        await asyncio.sleep(3.0)
        await lane.close()
        return delivered, started_again

    delivered, started_again = run_virtual(run())
    assert delivered == [4] and not started_again
    assert any("evidence work failed turn_id=3" in r.getMessage() for r in caplog.records)


def test_close_cancels_the_work_still_running_and_nothing_starts_after() -> None:
    async def run() -> tuple[list[int], bool]:
        lane = SessionTaskOwner(name="turn")
        delivered: list[int] = []

        async def deliver(turn: int, _result: str) -> None:
            delivered.append(turn)

        owner = TurnOrdered(schedule=lane.enqueue, deliver=deliver)

        async def slow() -> str:
            await asyncio.sleep(30.0)
            return "late"

        owner.start(1, slow())
        await owner.close()
        late = slow()
        started = owner.start(2, late)
        await lane.close()
        return delivered, started

    delivered, started = run_virtual(run())
    assert delivered == [] and not started


# -- the reader in the live lesson --------------------------------------------------------


def test_the_reader_never_holds_the_reply_and_its_credits_come_after_on_the_turn_lane(
    credited, caplog,
) -> None:
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> tuple[int, str, float, list, list]:
        loop = asyncio.get_running_loop()
        rig = v3_rig()
        await teaching(rig)
        calls: list[tuple[float, str]] = []
        began = loop.time()
        turn, out = await reply(rig, SAID, reader(3.0, calls))
        spoken = loop.time() - began
        before = [entry for entry in credited if entry[1]]
        await asyncio.sleep(3.5)
        await rig.idle()
        await rig.close()
        return turn, out, spoken, before, calls

    turn, out, spoken, before, calls = run_virtual(run())
    assert "Here is the idea." in out and spoken < 3.0  # the reply never waited for it
    assert before == []  # the reading was still under way when the reply was out
    (card,) = [card for _at, card in calls]
    assert card.startswith(EVIDENCE_HEAD) and data_of(card)["learnerAnswer"] == SAID
    ((turn_id, credits),) = [entry for entry in credited if entry[1]]
    assert turn_id == turn and [(c.quote, c.kind, c.turn_id) for c in credits] == [
        ("I keep a steady", "shown", turn),
    ]
    (started,) = _lines(caplog, "evidence_started")
    assert started["turn_id"] == str(turn) and started["beat"] == "reply"
    (applied,) = _lines(caplog, "evidence")
    assert applied["credits"] == "1" and "shown" in applied["kinds"]
    assert [f["phase"] for f in _lines(caplog, "llm")] == ["evidence"]


def test_credits_for_a_turn_the_learner_moved_past_still_apply_once(credited) -> None:
    async def run() -> tuple[int, int, bool]:
        rig = v3_rig()
        await teaching(rig)
        first, _out = await reply(rig, SAID, reader(5.0))
        # They speak again before the reading of their first turn is back.
        await asyncio.sleep(1.0)
        rig.live.user_turn("And I pause at the commas.")
        second = rig.live.turns.current
        again = rig.live.read_evidence(first, reader(0.1))
        await asyncio.sleep(5.0)
        await rig.idle()
        await rig.close()
        return first, second, again

    first, second, again = run_virtual(run())
    assert second > first and not again
    assert [turn for turn, credits in credited if credits] == [first]


def test_credits_apply_in_turn_order_when_a_later_reading_returns_first(credited) -> None:
    async def run() -> tuple[int, int]:
        rig = v3_rig()
        await teaching(rig)
        first, _out = await reply(rig, SAID, reader(6.0))
        second, _out = await reply(rig, "I pause at the commas.", reader(1.0, kind="claimed"))
        await asyncio.sleep(7.0)
        await rig.idle()
        await rig.close()
        return first, second

    first, second = run_virtual(run())
    assert [turn for turn, credits in credited if credits] == [first, second]


@pytest.mark.parametrize("intent", ["presence", "more", "again", "stop", "next", "goto"])
def test_presence_a_replay_or_a_move_gets_no_reader(intent: str) -> None:
    live, _state, _waits = _live()
    asyncio.run(live.start())
    live.user_turn(SAID)
    live._intent = intent
    assert not live.reads_evidence(live.current)


def test_a_turn_already_read_privately_or_in_a_task_gets_no_reader() -> None:
    live, _state, _waits = _live()
    asyncio.run(live.start())
    live.user_turn(SAID)
    live._intent = "answer"
    beat = live.current
    assert live.reads_evidence(beat)
    assert not live.reads_evidence(replace(beat, assessment=Assessment("correct", "x")))
    assert not live.reads_evidence(replace(beat, listens=False))
    live._intent = "show_source"
    assert live.reads_evidence(beat)


def test_a_lesson_with_nothing_to_credit_and_the_opening_start_no_reader() -> None:
    """The engine gives no evidence request when no criterion is open to credit (a lesson
    whose teaching asks nothing before its tasks), nor in the opening (its answer is read
    privately before the place turn)."""

    async def run() -> tuple[bool, bool]:
        rig = SessionRig(taught_task_plan())
        await rig.live.start()
        await rig.live.begin(rig.live.engine.opening())
        assert rig.live.engine.open_criteria() == ()
        rig.live.user_turn(SAID)
        assert rig.live.reads_evidence(rig.live.current)  # a content turn of the lesson's
        nothing_open = rig.live.read_evidence(rig.live.turns.current, reader(0.1))
        await rig.close()
        opening = v3_rig()
        await opening.live.start()
        opening.live.user_turn(OPENING)
        opening.live.current = replace(opening.live.current, assessment=None)
        placed = opening.live.read_evidence(opening.live.turns.current, reader(0.1))
        await opening.close()
        return nothing_open, placed

    assert run_virtual(run()) == (False, False)


# -- through the session's model node -------------------------------------------------------


def _context(live: Any, said: str = SAID) -> Context:
    return Context([
        Item("system", ["Voice rendering instructions: always speak INTENT headers"], "standing"),
        Item("user", [said], "answer"),
        Item("system", [live.current.card], "turn"),
    ])


def test_the_readers_call_is_the_metered_model_node_on_a_private_context(credited) -> None:
    async def run() -> tuple[list[tuple[float, Any]], str, float, list, int]:
        loop = asyncio.get_running_loop()
        rig = v3_rig()
        await teaching(rig)
        rig.live.user_turn(SAID)
        turn = rig.live.turns.current
        context = _context(rig.live)
        calls: list[tuple[float, Any]] = []
        closed: list[int] = []

        async def generate(ctx: Any, _tools: Any) -> Any:
            number = len(calls)
            calls.append((loop.time(), ctx))
            try:
                system = [i.content[0] for i in ctx.items if i.role == "system"]
                if system and system[0].startswith(EVIDENCE_HEAD):
                    await asyncio.sleep(2.0)
                    yield reading(system[0])
                    return
                await asyncio.sleep(0.9)
                for part in ("INTENT: answer\nTONE: calm\n", "<speech>That is a good ",
                             "place to start.</speech>"):
                    yield part
            finally:
                closed.append(number)

        out = "".join([part async for part in _assessed_lesson_response(
            rig.live, context, ["tool"], generate=generate, halted=lambda: False,
            selected=lambda _beat: None,
        )])
        spoken = loop.time()
        await asyncio.sleep(3.0)
        await rig.idle()
        await rig.close()
        return calls, out, spoken, closed, turn

    calls, out, spoken, closed, turn = run_virtual(run())
    assert "good place to start" in out
    assert len(calls) == 2 and sorted(closed) == [0, 1]  # two metered calls, both closed
    (_expressed_at, _expression), (read_at, private) = calls
    system = [item.content[0] for item in private.items if item.role == "system"]
    assert len(system) == 1 and system[0].startswith(EVIDENCE_HEAD)
    assert [item.content for item in private.items if item.role == "user"] == [[SAID]]
    # It started once the INTENT line was read, and the reply did not wait for it.
    assert read_at == pytest.approx(0.9) and spoken < read_at + 2.0
    assert [(turn_id, len(credits)) for turn_id, credits in credited if credits] == [(turn, 1)]


def test_a_graded_answer_starts_no_reader_its_assessment_carries_the_credits() -> None:
    from support import assessment, waiting

    async def run() -> list[str]:
        live, state, context = waiting()
        proposed = assessment(live)
        kinds: list[str] = []

        async def generate(ctx: Any, _tools: Any) -> Any:
            system = [i.content[0] for i in ctx.items if i.role == "system"]
            kinds.append("evidence" if system[-1].startswith(EVIDENCE_HEAD) else "call")
            if len(kinds) == 1:
                yield proposed
            else:
                yield "TONE: calm\n<speech>Yes, that is it.</speech>"

        [part async for part in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: state.paused,
            selected=lambda _beat: None,
        )]
        await asyncio.sleep(0)
        return kinds

    assert asyncio.run(run()) == ["call", "call"]


# -- the opening's private reading ------------------------------------------------------------


def _placed() -> tuple[Any, Any, Context]:
    rig_plan, source = fixture("read-aloud")
    live, state, _waits = _live()
    from tutor_agent.lesson.live import LiveLesson

    live = LiveLesson(
        rig_plan, state=state, learner_name="Asha", session_seconds=None,
        start_reply=live._start_reply, schedule=lambda coro: coro.close(),
        session_id="test", source=source,
    )
    asyncio.run(live.start())
    live.user_turn(OPENING)
    assert live.current.kind == "place" and live.current.grades
    return live, state, _context(live, OPENING)


def test_the_place_turn_is_read_privately_first_and_metered(credited, caplog) -> None:
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, state, context = _placed()
    calls: list[Any] = []
    closed: list[int] = []

    async def generate(ctx: Any, tools: Any) -> Any:
        number = len(calls)
        calls.append((ctx, tools))
        try:
            if number == 0:
                yield reading([i for i in ctx.items if i.role == "system"][0].content[0],
                              "claimed")
            else:
                yield "TONE: calm\n<speech>Fluency is exactly where we start.</speech>"
        finally:
            closed.append(number)

    async def run() -> str:
        return "".join([part async for part in _assessed_lesson_response(
            live, context, ["tool"], generate=generate, halted=lambda: state.paused,
            selected=lambda _beat: None,
        )])

    out = asyncio.run(run())
    assert "exactly where we start" in out
    assert len(calls) == 2 and closed == [0, 1]
    private, tools = calls[0]
    assert tools == []
    assert [i.content[0] for i in private.items if i.role == "system"][0].startswith(READING_HEAD)
    assert [f["phase"] for f in _lines(caplog, "llm")] == ["reading", "expression"]
    # The reading's claim is credited before the place turn is spoken, and the turn that
    # meets it is the speaking place beat.
    assert [credit.kind for _turn, credits in credited for credit in credits] == ["claimed"]
    assert live.current.kind == "place" and not live.current.grades


@pytest.mark.parametrize("cut", ["barge_in", "pause"])
def test_the_place_reading_halts_when_the_learner_speaks_again(credited, cut, caplog) -> None:
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, state, context = _placed()
    calls: list[int] = []
    closed: list[int] = []

    async def generate(_ctx: Any, _tools: Any) -> Any:
        calls.append(1)
        try:
            yield '{"claims": [], "credits": ['
            if cut == "pause":
                state.paused = True
            else:
                live.user_turn("Sorry, one more thing: I also rush the long words.")
            yield "]}"
        finally:
            closed.append(1)

    async def run() -> list[str]:
        return [part async for part in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: state.paused,
            selected=lambda _beat: None,
        )]

    assert asyncio.run(run()) == []
    assert calls == [1] and closed == [1]  # its one call closed: metered, never accepted
    assert [entry for entry in credited if entry[1]] == []
    (line,) = _lines(caplog, "llm")
    assert line["phase"] == "reading" and line["halted"] == "yes"
