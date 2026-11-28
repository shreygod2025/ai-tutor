""""Start the lesson again" starts it again on a clean board, in the turn that agrees
(TCY, 23 Oct 2026: "When I ask the tutor to begin the lesson again, it does not clear the
existing content from the whiteboard and start afresh").

The model reads the request (INTENT restart); code makes the move when it reads it and,
before the first target's heading goes up, clears the board, starts over everything the
session drew and offered, and rewinds the lesson cursor: the one rewind there is. Nothing
waits for the learner's next words. What the run recorded of the learner is archived for
the session record, never deleted; the clock keeps running.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from typing import Any

from support import _target, answer, blueprint, judgment, speak, to_check
from tutor_agent.board_ledger import BoardLedger, parse_brain_line
from tutor_agent.checkpoint import board_snapshot, restore_board
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.live import LiveLesson, lesson_plan
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.ports import LessonPlan

SESSION = "sess-restart"
BRAIN = "tutor-agent.brain"
NOTE = "Fluency = steady pace, not speed"


def lesson() -> BlueprintV3:
    """The engine tests' two targets, the first chunk of the first showing a picture after
    its point."""
    targets = [_target("s1", "Not a race", difficulty="foundation"),
               _target("s2", "Thought groups", chunks=3)]
    targets[0]["chunks"][0]["examples"] = [{
        "id": "s1c1x1", "kind": "picture", "media": ["m-pic"], "cites": ["P1"],
        "use": "Where the line stays level.",
    }]
    return blueprint(targets=targets, media=[
        {"id": "m-pic", "kind": "image", "assetId": "asset-pic", "title": "Pace",
         "about": "Reading pace over a passage: a level line."},
    ])


class Publisher:
    session_id = SESSION

    def __init__(self) -> None:
        self.step_media: Any = None
        self.cursors: list[tuple[str, str, str]] = []

    async def publish_board(self, commands: Any, *, replace: bool) -> None:
        pass

    async def publish_lesson_cursor(self, *, unit_id: str, step_id: str, checkpoint: str,
                                    **_: Any) -> None:
        self.cursors.append((unit_id, step_id, checkpoint))


def classroom() -> tuple[LiveLesson, Any, Publisher, list[Any]]:
    """A live lesson on the session's own board, cursor and checkpoint shapes; nothing of
    LiveKit. ``scheduled`` holds what the lesson hands the session's task owner."""
    from tutor_agent.livekit_session import ClassroomState

    plan = lesson_plan(lesson(), LessonPlan(
        lesson_plan_id="plan", title="PTE Read Aloud", locale="en", units=(),
    ))
    publisher = Publisher()
    state = ClassroomState(SESSION, plan, publisher)
    scheduled: list[Any] = []

    async def reply(card: str, **_: Any) -> None:
        return None

    live = LiveLesson(
        lesson(), state=state, learner_name="", session_seconds=None, start_reply=reply,
        schedule=scheduled.append, session_id=SESSION,
    )
    state.live_lesson = live
    state.document.context = lambda: {"turn": live.engine.turn_no}
    return live, state, publisher, scheduled


async def drain(scheduled: list[Any]) -> None:
    while scheduled:
        await scheduled.pop(0)


async def generate(live: LiveLesson, *parts: str) -> str:
    """The generation of the beat the lesson started (``begin``), as the session streams it."""

    async def chunks():
        for part in parts:
            yield part

    return "".join([piece async for piece in live.stream(chunks())])


async def say(live: LiveLesson, heard: str, header: str, words: str) -> None:
    """The learner says ``heard``; the model's turn reads ``header`` and says ``words``."""
    live.user_turn(heard)

    async def chunks():
        for part in [f"{header}\nVERDICT: question\nTONE: warm\n", words]:
            yield part

    spoken = "".join([piece async for piece in live.stream(chunks())])
    await live.tutor_final(spoken, interrupted=False)


def ledger(caplog: Any) -> BoardLedger:
    board = BoardLedger(SESSION)
    for record in caplog.records:
        if record.name == BRAIN:
            fields = parse_brain_line(record.getMessage())
            if fields:
                board.feed(fields)
    return board


async def into_the_second_part(live: LiveLesson, scheduled: list[Any]) -> None:
    """The first chunk taught with its note, then, while its picture is being shown, on to
    the second target, which the model names (with a question open and no part named, a
    move on skips only that question)."""
    await live.start()
    await live.begin(live.engine.opening())
    await generate(live, "TONE: warm\n", "Fluency is a steady pace. ", "Keep it even.")
    await live.board_token("s1b1")
    await live.tutor_final("Fluency is a steady pace. Keep it even.", interrupted=False)
    await say(live, "can we skip to the next part?", "INTENT: next s2", "Sure, moving on.")
    await drain(scheduled)
    assert live.engine.index == 1


def test_the_board_is_cleared_in_the_turn_that_agrees_before_the_first_step_goes_up(
    caplog: Any,
) -> None:
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> None:
        live, state, publisher, scheduled = classroom()
        engine = live.engine
        await into_the_second_part(live, scheduled)
        assert state.lifecycle.current.step_id == "s2-teach"
        await say(live, "can we start the whole lesson again?", "INTENT: restart",
                  "Sure, from the top.")
        # The restarted target's own turn: its note goes up as its words are said.
        await generate(live, "TONE: warm\n", "Fluency is a steady pace. ", "Keep it even.")
        await live.board_token("s1b1")
        await drain(scheduled)
        # The cursor went back to the first target and LESSON_CURSOR said so.
        assert state.lifecycle.current.step_id == "s1-teach"
        assert publisher.cursors[-1][1] == "s1-teach"
        assert ("plan-s1", "s1-teach", "enter") in publisher.cursors
        # Its picture goes up with the turn after it, the one that shows it.
        await live.tutor_final("Fluency is a steady pace. Keep it even.", interrupted=False)
        await drain(scheduled)
        board = ledger(caplog)
        kinds = [(entry.kind, entry.refused, entry.text) for entry in board.entries]
        clear = kinds.index(("clear", "", ""))
        after = kinds[clear + 1 :]
        assert ("image", "", "Pace") in kinds[:clear]  # it was up before the restart
        # The first chunk goes up again on the clean board from the restart's own turn:
        # its heading and its note, then its picture, none refused as already there.
        assert ("heading", "", "Not a race") in after
        assert ("note", "", NOTE) in after
        assert ("image", "", "Pace") in after
        assert not [entry for entry in after if entry[1]]
        assert board.entries[clear].turn == next(
            entry.turn for entry in board.entries[clear + 1 :] if entry.kind == "heading"
        )
        assert engine.board_epoch == 1 and live._board_epoch == 1
        # The learner's next turn clears nothing.
        live.user_turn("okay")
        await drain(scheduled)
        assert [entry.kind for entry in ledger(caplog).entries].count("clear") == 1

    asyncio.run(run())


def test_a_checkpoint_between_the_request_and_the_clear_clears_exactly_once(
    caplog: Any,
) -> None:
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> None:
        live, state, _publisher, scheduled = classroom()
        await into_the_second_part(live, scheduled)
        live.user_turn("start again from the beginning please")

        async def chunks():
            for part in ["INTENT: restart\nVERDICT: question\nTONE: warm\n", "Sure."]:
                yield part

        [piece async for piece in live.stream(chunks())]
        # The move is made (the INTENT line was read); the worker goes down before the
        # agreement ends, so the board saved is still the old one.
        assert live.engine.board_epoch == 1 and live._board_epoch == 0
        # Copied, not sent through JSON: a checkpoint on an explain point with board items
        # is not JSON (the engine bug marked in test_lesson_resume.py).
        saved = copy.deepcopy({
            "lesson": live.snapshot(), "board": board_snapshot(state.document),
        })
        assert saved["board"]["commands"]
        caplog.clear()
        other, other_state, _other_publisher, other_scheduled = classroom()
        other.restore(saved["lesson"])
        restore_board(other_state.document, saved["board"])
        await other.resume_from_checkpoint()
        await drain(other_scheduled)
        await other.begin(other.engine.resume_beat())  # a later beat: nothing to clear
        await drain(other_scheduled)
        board = ledger(caplog)
        assert [entry.kind for entry in board.entries].count("clear") == 1
        clear = [entry.kind for entry in board.entries].index("clear")
        assert any(
            entry.kind == "heading" and entry.text == "Not a race" and not entry.refused
            for entry in board.entries[clear + 1 :]
        )
        assert other._board_epoch == other.engine.board_epoch == 1
        assert other_state.lifecycle.current.step_id == "s1-teach"

    asyncio.run(run())


def test_a_restart_archives_the_runs_evidence_and_starts_everything_else_over() -> None:
    engine = LessonEngine(blueprint())
    engine.locale = "hi"
    engine.note_learner("I get nervous when I read aloud")
    to_check(engine)
    answer(engine, "incorrect", "because it is faster")  # a graded miss, recorded
    assert engine.learning_evidence.questions
    assert engine.states["s1"].check("s1c2k").attempts == 1
    engine.claimed = ["s2"]
    engine.taught_ahead.add("s2")
    started = engine.started_at
    beat = engine.on_learner("can we start again?")
    selected = accept_assessment(engine, beat, judgment(engine, beat, "uncertain",
                                                        intent="restart"))
    turn = speak(engine, selected, "Sure.")
    restarted = turn.next_beat
    assert restarted is not None and restarted.fresh_board and restarted.heading == "Not a race"
    assert "the board is clean" in restarted.card
    assert "What they told you about themselves still stands." in restarted.card
    assert (engine.index, engine.stage) == (0, "teach") and not engine.pending_check
    assert not engine.learning_evidence.questions
    assert not engine.claimed and not engine.taught_ahead and not engine.revealed
    assert not any(state.checks for state in engine.states.values())
    assert engine.open_check is None and not engine.snapshot()["checksAsked"]
    assert engine.states["s2"].status == "unseen"
    # Archived, never deleted: in the snapshot and the session record.
    assert len(engine.earlier_runs) == 1
    archived = engine.earlier_runs[0]
    assert archived["learningEvidence"]["questions"]
    first = next(t for t in archived["targets"]["targets"] if t["target_id"] == "s1")
    assert first["checks"][0]["check_id"] == "s1c2k" and first["checks"][0]["attempts"] == 1
    assert "Before they asked to start again (run 1):" in engine.evidence_summary()
    saved = copy.deepcopy(engine.snapshot())
    assert saved["boardEpoch"] == 1 and saved["earlierRuns"] == engine.earlier_runs
    assert json.loads(json.dumps(saved["earlierRuns"])) == engine.earlier_runs
    restored = LessonEngine(blueprint())
    restored.restore(saved)
    assert restored.earlier_runs == engine.earlier_runs and restored.board_epoch == 1
    # What they told the tutor, the lesson's language and the clock stay.
    assert engine.learner_told == ["I get nervous when I read aloud"]
    assert engine.locale == "hi" and engine.started_at == started


def test_the_late_end_of_a_turn_spoken_over_never_closes_the_turn_after_it(
    caplog: Any,
) -> None:
    # Live, 26 Oct 2026: the end of a turn the learner spoke over arrived 20 seconds late,
    # behind the board's ink, and closed the 40-second turn after it as cut at 48
    # characters; the lesson stayed on a question the learner had heard answered.
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> None:
        live, _state, _publisher, scheduled = classroom()
        await into_the_second_part(live, scheduled)
        spoken_over = live.current
        live.user_turn("so I should read it slowly?")
        answering = live.current
        assert answering is not None and answering is not spoken_over
        keys = ("index", "stage", "pendingQuestion", "floorOpen", "lastTurnSpeech")
        before = {key: live.engine.snapshot()[key] for key in keys}
        await live.tutor_final("Fluency is a st", interrupted=True, owner=spoken_over)
        await drain(scheduled)
        assert live.current is answering
        assert {key: live.engine.snapshot()[key] for key in keys} == before
        superseded = [
            record.getMessage() for record in caplog.records
            if "event=final_superseded" in record.getMessage()
        ]
        assert superseded and "interrupted=yes" in superseded[0]

    asyncio.run(run())


def test_spoken_over_the_agreement_the_restart_still_clears_before_the_first_step(
    caplog: Any,
) -> None:
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> None:
        live, _state, _publisher, scheduled = classroom()
        await into_the_second_part(live, scheduled)
        live.user_turn("start again from the top")

        async def chunks():
            for part in ["INTENT: restart\nVERDICT: question\nTONE: warm\n", "Sure, fr"]:
                yield part

        heard = "".join([piece async for piece in live.stream(chunks())])
        # Their words land over the agreement: they take the restart, and its first step's
        # heading goes up for the turn that answers them, on a board cleared first.
        live.user_turn("okay from the very beginning then")
        await drain(scheduled)
        await live.tutor_final(heard, interrupted=True)  # the cut agreement's late end
        await drain(scheduled)
        board = ledger(caplog)
        kinds = [(entry.kind, entry.refused, entry.text) for entry in board.entries]
        clear = kinds.index(("clear", "", ""))
        assert ("heading", "", "Not a race") in kinds[clear + 1 :]
        assert [kind for kind, _refused, _text in kinds].count("clear") == 1
        assert live.engine.index == 0 and live._board_epoch == 1

    asyncio.run(run())
