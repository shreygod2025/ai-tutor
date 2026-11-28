"""An upload or a typed line stops the tutor at once, and an upload is acknowledged aloud."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

from livekit.agents.llm import ChatMessage

from tutor_agent.livekit_session import (
    ClassroomState,
    _learner_words,
    handle_student_action,
    make_student_action_handler,
)
from tutor_agent.ports import LessonPlan, LessonStep, LessonUnit
from tutor_agent.publish import TOPIC_CONTROL
from tutor_agent.tutor_language import support_message

SESSION_ID = "session"
ASSET_ID = "11111111-1111-4111-8111-111111111111"


def _state() -> ClassroomState:
    plan = LessonPlan(
        "plan", "Lesson", "en", (LessonUnit("u", "Unit", (LessonStep("s1", "explain", "Idea"),)),)
    )
    state = ClassroomState(SESSION_ID, plan, SimpleNamespace())
    # The lesson answers the typed line; these tests are about what happens before it.
    state.live_lesson = SimpleNamespace(user_turn=lambda text, spoken=True: "CARD")
    return state


def _packet(**fields: Any) -> SimpleNamespace:
    payload = {"kind": "STUDENT_ACTION", "sessionId": SESSION_ID, "syncEpochUs": "7", **fields}
    return SimpleNamespace(topic=TOPIC_CONTROL, data=json.dumps(payload).encode())


class _Session:
    """Records the order of calls; ``interrupt`` returns a future like LiveKit's."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.events: list[Any] = []
        self.stopped: asyncio.Future[None] = loop.create_future()

    def interrupt(self, *, force: bool = False) -> asyncio.Future[None]:
        self.events.append(("interrupt", force))
        return self.stopped

    def say(self, text: str, **options: Any) -> None:
        self.events.append(("say", text, options))

    def generate_reply(self, **kwargs: Any) -> SimpleNamespace:
        self.events.append(("reply", kwargs["user_input"]))
        return SimpleNamespace(id="speech")


def test_an_upload_stops_the_tutor_and_is_acknowledged_before_the_file_is_read() -> None:
    async def run() -> None:
        state = _state()
        session = _Session(asyncio.get_running_loop())
        queued: list[Any] = []
        loaded: list[str] = []

        async def load(asset_id: str, asked: str) -> list[Any]:
            loaded.append(asset_id)
            return ["Learner-provided attachment:\nPAGE TEXT"]

        state.load_upload = load
        handler = make_student_action_handler(
            session_id=SESSION_ID,
            state=state,
            session=session,
            publisher=state.publisher,
            schedule=queued.append, control=queued.append,
        )
        handler(_packet(action="chat", text="Solve question 3", assetId=ASSET_ID))

        # Stopped and acknowledged in the handler itself: the greeting is not exempt,
        # and the acknowledgement is not a lesson turn.
        assert session.events[0] == ("interrupt", True)
        kind, spoken, options = session.events[1]
        assert (kind, spoken) == ("say", support_message("reading_upload", "en"))
        assert options == {"allow_interruptions": True, "add_to_chat_ctx": False}
        # Nothing is queued until the cut-off speech has been recorded.
        assert queued == [] and loaded == []

        session.stopped.set_result(None)
        await asyncio.sleep(0)
        assert len(queued) == 1
        await queued[0]

        assert loaded == [ASSET_ID]
        assert [event[0] for event in session.events] == ["interrupt", "say", "reply"]
        message = session.events[2][1]
        assert message.content == ["Solve question 3", "Learner-provided attachment:\nPAGE TEXT"]

    asyncio.run(run())


def test_a_typed_line_stops_the_tutor_without_an_acknowledgement() -> None:
    async def run() -> None:
        state = _state()
        session = _Session(asyncio.get_running_loop())
        session.stopped.set_result(None)
        queued: list[Any] = []
        handler = make_student_action_handler(
            session_id=SESSION_ID,
            state=state,
            session=session,
            publisher=state.publisher,
            schedule=queued.append, control=queued.append,
        )
        handler(_packet(action="chat", text="Why is that?"))
        assert session.events == [("interrupt", True)]
        assert len(queued) == 1
        await queued[0]
        assert [event[0] for event in session.events] == ["interrupt", "reply"]

    asyncio.run(run())


def test_a_direct_call_still_stops_and_acknowledges() -> None:
    async def run() -> None:
        state = _state()
        session = _Session(asyncio.get_running_loop())
        session.stopped.set_result(None)

        async def load(_asset_id: str, _asked: str) -> list[Any]:
            return ["Learner-provided attachment:\nPAGE TEXT"]

        state.load_upload = load
        from tutor_agent.envelopes import StudentAction

        await handle_student_action(
            StudentAction.model_validate(
                {
                    "kind": "STUDENT_ACTION",
                    "sessionId": SESSION_ID,
                    "syncEpochUs": "9",
                    "action": "chat",
                    "text": "Read this",
                    "assetId": ASSET_ID,
                }
            ),
            state=state,
            session=session,
            publisher=state.publisher,
        )
        assert [event[0] for event in session.events] == ["interrupt", "say", "reply"]

    asyncio.run(run())


def test_the_learners_caption_is_their_words_not_the_uploaded_text() -> None:
    typed = ChatMessage(
        id="typed:7", role="user", content=["Solve question 3", "Learner-provided attachment:\nX"]
    )
    spoken = ChatMessage(id="item_1", role="user", content=["first part", "second part"])
    assert _learner_words(typed) == "Solve question 3"
    assert _learner_words(spoken) == "first part\nsecond part"
