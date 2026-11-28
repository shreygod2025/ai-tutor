"""A file shared in a lesson: from the learner's tap to the tutor's memory and its reply."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from livekit.agents.llm import ImageContent

from support import HANDS_OVER
from support import _resume_live as _live
from support import _state as _lesson_state
from tutor_agent import livekit_session, uploads
from tutor_agent.envelopes import StudentAction
from tutor_agent.livekit_session import (
    SHARED_DOCUMENT_NOTE,
    handle_student_action,
    share_with_lesson,
)
from tutor_agent.plugins import media_understanding
from tutor_agent.uploads import UPLOAD_LABEL, Upload

ASSET_ID = "11111111-1111-4111-8111-111111111111"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


class _Dropped(list):
    """The lesson's scheduled saves: not part of these tests, so closed as they arrive."""

    def append(self, coroutine: Any) -> None:
        coroutine.close()


class _Session:
    def __init__(self) -> None:
        self.replies: list[dict[str, Any]] = []

    def interrupt(self, *, force: bool = False) -> None:
        return None

    def say(self, text: str, **options: Any) -> None:
        return None

    def generate_reply(self, **kwargs: Any) -> SimpleNamespace:
        self.replies.append(kwargs)
        return SimpleNamespace(id="speech")


def _world(monkeypatch: Any, upload: Upload) -> tuple[Any, _Session, list[Any], list[dict]]:
    state = _lesson_state()
    state.session_id = "session"
    state.active_locale = "en"
    state.media_playing = None
    watched: list[Any] = []
    state.watch = watched.append

    async def persist() -> None:
        return None

    state.persist = persist
    _live(state, [], _Dropped())
    metered: list[dict] = []

    async def read(asset_id: str, handoff: Any, settings: Any) -> Upload:
        assert asset_id == ASSET_ID
        return upload

    monkeypatch.setattr(uploads, "read_upload", read)
    state.load_upload = lambda asset_id, asked: share_with_lesson(
        asset_id, asked, state=state, handoff=None, settings=None, metered=metered.append
    )
    return state, _Session(), watched, metered


def _chat(text: str) -> StudentAction:
    return StudentAction.model_validate(
        {
            "kind": "STUDENT_ACTION",
            "sessionId": "session",
            "syncEpochUs": "9",
            "action": "chat",
            "text": text,
            "assetId": ASSET_ID,
        }
    )


def test_a_shared_document_goes_into_the_lessons_memory_and_the_reply_is_started(monkeypatch):
    async def run() -> None:
        state, session, watched, _ = _world(
            monkeypatch, Upload("text/plain", b"Q3. Choose the correct form of the verb.")
        )
        live = state.live_lesson
        await live.start()
        await live.tutor_final(HANDS_OVER, interrupted=False)

        await handle_student_action(
            _chat("Can you solve question 3?"),
            state=state,
            session=session,
            publisher=None,
            attended=True,
        )
        # The document's text is kept by the lesson, not pasted into the conversation.
        shared = live.memory.files[0]
        assert (shared.kind, shared.asked) == ("document", "Can you solve question 3?")
        assert shared.about == "Q3. Choose the correct form of the verb."
        reply = session.replies[-1]
        assert reply["user_input"].content == ["Can you solve question 3?", SHARED_DOCUMENT_NOTE]
        # The turn that answers is the lesson's own, so the lesson resumes after it.
        assert reply["instructions"] == live.current.card
        assert "Q3. Choose the correct form of the verb." in live.memory.block(0)
        assert watched == []

    asyncio.run(run())


def test_a_shared_image_is_shown_to_the_model_and_described_off_the_turn(monkeypatch):
    class Understands:
        def __init__(self, settings: Any) -> None:
            pass

        async def describe(self, data: bytes, mime_type: str) -> str:
            assert (data, mime_type) == (PNG, "image/png")
            return "A bar chart of scores by trait."

        def describe_row(self) -> dict[str, Any]:
            return {"provider": "deepseek", "model": "m", "inputTokens": 9, "outputTokens": 3}

    async def run() -> None:
        state, session, watched, metered = _world(monkeypatch, Upload("image/png", PNG))
        monkeypatch.setattr(media_understanding, "MediaUnderstanding", Understands)
        live = state.live_lesson
        await live.start()
        await live.tutor_final(HANDS_OVER, interrupted=False)

        await handle_student_action(
            _chat("What does this show?"),
            state=state,
            session=session,
            publisher=None,
            attended=True,
        )
        content = session.replies[-1]["user_input"].content
        assert content[:2] == ["What does this show?", UPLOAD_LABEL]
        assert isinstance(content[2], ImageContent)
        # The reply does not wait for the description: it runs beside the turn.
        assert live.memory.files[0].about == "" and len(watched) == 1
        await watched[0]
        assert live.memory.files[0].about == "A bar chart of scores by trait."
        assert metered == [Understands(None).describe_row()]

    asyncio.run(run())


def test_an_upload_that_cannot_be_read_is_said_aloud_and_the_lesson_is_untouched(monkeypatch):
    async def run() -> None:
        state, session, _, _ = _world(monkeypatch, Upload("text/plain", b"x"))
        said: list[str] = []
        session.say = lambda text, **options: said.append(text)

        async def broken(asset_id: str, handoff: Any, settings: Any) -> Upload:
            raise ValueError("upload outside policy")

        monkeypatch.setattr(uploads, "read_upload", broken)
        live = state.live_lesson
        await live.start()
        before = live.current
        await handle_student_action(
            _chat("look"), state=state, session=session, publisher=None, attended=True
        )
        assert said and "could not read that upload" in said[-1]
        assert session.replies == [] and live.memory.files == [] and live.current is before

    asyncio.run(run())


def test_the_module_names_the_function_the_session_wires() -> None:
    assert livekit_session.share_with_lesson is share_with_lesson
