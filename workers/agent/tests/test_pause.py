"""A pause is a pause: at once, whatever is being said, with no captions after it."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

from tutor_agent.livekit_session import _interrupt_now, make_student_action_handler
from tutor_agent.publish import TOPIC_CONTROL, EnvelopePublisher

SESSION_ID = "6c233faf-ffdb-4903-a38a-e498f9182383"


def _packet(action: str) -> Any:
    payload = {
        "kind": "STUDENT_ACTION",
        "sessionId": SESSION_ID,
        "syncEpochUs": "1",
        "action": action,
    }
    return SimpleNamespace(
        topic=TOPIC_CONTROL,
        data=json.dumps(payload).encode("utf-8"),
        participant=SimpleNamespace(identity="student"),
    )


class _Session:
    def __init__(self) -> None:
        self.interrupts: list[dict[str, Any]] = []

    def interrupt(self, **kwargs: Any) -> None:
        self.interrupts.append(kwargs)


def test_a_pause_takes_effect_on_receipt_not_when_the_task_queue_reaches_it():
    state = SimpleNamespace(paused=False, current_step_id="s1", current_media=lambda: [])
    publisher = SimpleNamespace(captions_paused=False)
    session = _Session()
    queued: list[Any] = []
    handler = make_student_action_handler(
        session_id=SESSION_ID,
        state=state,
        session=session,
        publisher=publisher,
        schedule=queued.append, control=queued.append,
        student_identity="student",
    )
    handler(_packet("pause"))
    # Before anything queued has run: the lesson is paused, the voice is stopped (the
    # greeting and goodbye too, which only a forced interrupt reaches), captions are off.
    assert state.paused and publisher.captions_paused
    assert session.interrupts == [{"force": True}]
    assert len(queued) == 1
    for coro in queued:
        coro.close()


def test_a_resume_is_left_to_the_queue():
    state = SimpleNamespace(paused=True, current_step_id="s1", current_media=lambda: [])
    publisher = SimpleNamespace(captions_paused=True)
    session = _Session()
    queued: list[Any] = []
    handler = make_student_action_handler(
        session_id=SESSION_ID, state=state, session=session, publisher=publisher,
        schedule=queued.append, control=queued.append, student_identity="student",
    )
    handler(_packet("resume"))
    assert state.paused and session.interrupts == [] and len(queued) == 1
    for coro in queued:
        coro.close()


def test_interrupting_a_session_that_cannot_force_still_stops_it():
    class Plain:
        def __init__(self) -> None:
            self.calls = 0

        def interrupt(self) -> None:
            self.calls += 1

    plain = Plain()
    _interrupt_now(plain)
    assert plain.calls == 1
    assert _interrupt_now(SimpleNamespace()) is None


def test_no_caption_is_published_while_paused():
    sent: list[Any] = []

    async def run() -> None:
        publisher = EnvelopePublisher.__new__(EnvelopePublisher)
        publisher.session_id = SESSION_ID

        async def send(topic: str, payload: Any) -> None:
            sent.append(payload)

        publisher._send = send  # type: ignore[method-assign]
        caption = dict(utterance_id="u1", speaker="tutor", text="Hello there", final=False)
        publisher.captions_paused = True
        await publisher.publish_caption(**caption)
        assert sent == []
        publisher.captions_paused = False
        await publisher.publish_caption(**caption)
        assert len(sent) == 1

    asyncio.run(run())
