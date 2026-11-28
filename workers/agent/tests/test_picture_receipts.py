"""A picture's receipt is taken the moment it arrives, never behind the lesson's queue.

The first audio of the turn that shows a picture waits for the browser's ``media_ready``
(``LiveLesson.media_hold``). That wait runs inside the lesson's own work, so a receipt
queued behind it would arrive only once the wait had run out: the data handler hands it
to the lesson at once.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from tutor_agent.livekit_session import make_student_action_handler
from tutor_agent.publish import TOPIC_CONTROL

SESSION_ID = "6c233faf-ffdb-4903-a38a-e498f9182383"
ASSET = "f041f982-2111-42cb-a0b7-b713af81f001"


def _packet(action: str) -> Any:
    payload = {
        "kind": "STUDENT_ACTION",
        "sessionId": SESSION_ID,
        "syncEpochUs": "1",
        "action": action,
        "assetId": ASSET,
    }
    return SimpleNamespace(
        topic=TOPIC_CONTROL,
        data=json.dumps(payload).encode("utf-8"),
        participant=SimpleNamespace(identity="student"),
    )


class _Lesson:
    def __init__(self) -> None:
        self.receipts: list[tuple[str, bool]] = []

    def media_ready(self, asset_id: str, *, ok: bool = True) -> None:
        self.receipts.append((asset_id, ok))


def _handler(lesson: _Lesson, queued: list[Any]) -> Any:
    state = SimpleNamespace(paused=False, live_lesson=lesson, greeting_playback=None)
    return make_student_action_handler(
        session_id=SESSION_ID, state=state, session=SimpleNamespace(),
        publisher=SimpleNamespace(captions_paused=False), schedule=queued.append,
        control=queued.append,
        student_identity="student",
    )


def test_a_pictures_media_ready_reaches_the_lesson_at_once_and_queues_nothing():
    lesson, queued = _Lesson(), []
    _handler(lesson, queued)(_packet("media_ready"))
    assert lesson.receipts == [(ASSET, True)]
    assert queued == []


def test_a_media_error_ends_the_wait_at_once_and_still_reaches_the_queue_for_a_recording():
    lesson, queued = _Lesson(), []
    _handler(lesson, queued)(_packet("media_error"))
    assert lesson.receipts == [(ASSET, False)]
    # A recording that failed to play closes its playback in the queued handler.
    assert len(queued) == 1
    for coro in queued:
        coro.close()


def test_other_media_actions_are_left_to_the_queue():
    lesson, queued = _Lesson(), []
    _handler(lesson, queued)(_packet("media_play"))
    assert lesson.receipts == []
    assert len(queued) == 1
    for coro in queued:
        coro.close()
