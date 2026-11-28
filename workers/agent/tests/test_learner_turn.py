"""``TURN_STATE listening`` says whether it is the learner's turn (TCY 12 Nov, point 16).

TCY: "Unclear when the microphone is listening or the student should answer." The worker
knows when the tutor has handed the floor over (``LiveLesson.answering``, a task's
listening); the browser only knew ``listening``, which every turn's end publishes, a beat
that hands the floor over and one that goes straight on alike. ``learnerTurn`` carries it,
and the screen says "Your turn" while it is true.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from support import FakeParticipant
from tutor_agent.envelopes import TurnState
from tutor_agent.livekit_session import floor_is_learners
from tutor_agent.publish import EnvelopePublisher

SESSION_ID = "11111111-1111-4111-8111-111111111111"


class FakeRoom:
    def __init__(self) -> None:
        self.local_participant = FakeParticipant()


def _sent_turn_states(room: FakeRoom) -> list[dict]:
    return [
        payload for _topic, payload in room.local_participant.sent
        if payload["kind"] == "TURN_STATE"
    ]


def test_listening_carries_whose_turn_it_is_and_other_states_carry_nothing() -> None:
    room = FakeRoom()
    publisher = EnvelopePublisher(room, SESSION_ID)

    async def run() -> None:
        await publisher.publish_turn_state("listening", learner_turn=True)
        await publisher.publish_turn_state("listening", learner_turn=False)
        await publisher.publish_turn_state("speaking")

    asyncio.run(run())
    sent = _sent_turn_states(room)
    assert [(p["state"], p.get("learnerTurn")) for p in sent] == [
        ("listening", True), ("listening", False), ("speaking", None),
    ]
    assert "learnerTurn" not in sent[2]


def test_learner_turn_is_a_boolean_and_nothing_else() -> None:
    turn = TurnState(sessionId=SESSION_ID, syncEpochUs="1", state="listening", learnerTurn=True)
    assert turn.model_dump(by_alias=True, exclude_none=True)["learnerTurn"] is True
    with pytest.raises(Exception):
        TurnState(sessionId=SESSION_ID, syncEpochUs="1", state="listening", learnerTurn="yes")


def _live(*, answering: bool = False, task_listening: bool = False) -> SimpleNamespace:
    return SimpleNamespace(answering=answering, listening=SimpleNamespace(armed=task_listening))


@pytest.mark.parametrize(
    ("live", "expected"),
    [
        (None, False),  # no lesson yet: the greeting is still on its way
        (_live(), False),  # the tutor went straight on, or is waiting on nothing of theirs
        (_live(answering=True), True),  # a question of the tutor's is open for their answer
        (_live(task_listening=True), True),  # a task listens for their attempt
    ],
)
def test_the_floor_is_the_learners_when_a_question_is_open_or_a_task_listens(
    live: SimpleNamespace | None, expected: bool
) -> None:
    assert floor_is_learners(live) is expected


def test_the_real_lesson_hands_the_floor_over_on_the_greeting_and_on_a_lesson_question() -> None:
    from support import SessionRig

    async def run() -> None:
        rig = SessionRig()
        # The greeting is still being said: nothing is the learner's yet.
        assert floor_is_learners(rig.live) is False
        await rig.live.start()
        # The greeting ended on a question about them.
        assert floor_is_learners(rig.live) is True
        await rig.at_open_question()
        assert floor_is_learners(rig.live) is True
        await rig.close()

    asyncio.run(run())
