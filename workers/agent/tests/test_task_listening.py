"""The live session during a task (ADR-048): how it listens, what it shows, what it holds.

``LiveLesson`` is driven with a fake engine that exposes the task entry points lane 2 adds
(``on_performance``, ``on_item_answer``, ``prepare_window_ended``), so the wiring is pinned
before the engine lands. Timers run against ``LIMITS.lesson.tasks.taskTurns`` shrunk to
milliseconds; a fake clock covers the rules themselves in ``test_turn_taking.py``.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from support import blueprint
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.envelopes import StudentAction
from tutor_agent.lesson.blueprint import BlueprintV3, BoardItem, Media, Task
from tutor_agent.lesson.engine import Beat, TurnResult
from tutor_agent.lesson.live import LiveLesson, perform_mode, reveals, task_secrets, task_window
from tutor_agent.lesson.turn_taking import (
    LISTEN_ITEMS,
    LISTEN_MONOLOGUE,
    LISTEN_PREPARE,
    LISTEN_TYPED,
    TASK_TURNS,
)
from tutor_agent.livekit_session import handle_student_action

CLIP = "22222222-2222-4222-8222-222222222222"
TICK = 0.02
SETTLE = 0.08
TRANSCRIPT = (
    "The lecturer argues that coral reefs recover faster when fishing is banned for a decade."
)
MODEL = "A strong answer names the ban, the decade and the recovery, in that order, briefly."


def _task(kind: str = "read_aloud", **fields: Any) -> Task:
    base: dict[str, Any] = {
        "id": "task-1",
        "kind": kind,
        "instruction": "Look at the text below. In 40 seconds, you must read this text aloud.",
        "responseMode": "spoken_monologue",
        "timing": {"prepareSeconds": 1, "respondSeconds": 1},
    }
    base.update(fields)
    return Task.model_validate(base)


def _beat(task: Task, *, phase: str = "perform", listen: str = "", card: str = "Go.") -> Beat:
    return Beat("present", card, "s1", task=task, task_phase=phase, listen_mode=listen)


class FakeEngine:
    """The engine's surface the live session touches, plus the task entry points."""

    def __init__(self) -> None:
        self.turn_no = 1
        self.session_id = ""
        self.floor_open = True
        self.pending_question = "Read it aloud."
        self.pending_kind = "perform"
        self.pending_intent = ""
        self.board_epoch = 0
        self.locale = "en"
        self.stage = "teach"
        self.target = None
        self.finished = False
        self.closing_open = False
        self.questions_written: set[str] = set()
        self.revealed: set[str] = set()
        self.calls: list[tuple[str, Any]] = []
        self.media: tuple[Media, ...] = ()
        self.window_beat: Beat | None = None

    @property
    def listening_question(self) -> str:
        return self.pending_question

    def passage_delivered(self, _item: BoardItem) -> None:
        pass

    def in_language(self, beat: Beat) -> Beat:
        return beat

    def step_media(self) -> tuple[Media, ...]:
        return self.media

    def cursor_step(self) -> str:
        return "teach"

    def target_of_board(self, _item_id: str) -> Any:
        return None

    def hear(self, _text: str) -> None:
        pass

    def over_name_cap(self) -> bool:
        return False

    def after_tutor(
        self, _beat: Beat, raw: str, *, interrupted: bool = False, asked: bool = True,
        said: str = "",
    ) -> Any:
        self.calls.append(("after_tutor", interrupted))
        return TurnResult(speech=raw), None

    def on_learner(self, text: str) -> Beat:
        self.calls.append(("on_learner", text))
        return Beat("reply", "REPLY", "s1")

    def on_performance(self, text: str) -> Beat:
        self.calls.append(("on_performance", text))
        return Beat("grade", "GRADE the attempt", "s1", task_phase="grade")

    def on_item_answer(self, text: str, *, item: int) -> Beat:
        self.calls.append(("on_item_answer", (text, item)))
        return Beat("present", "NEXT ITEM", "s1", task_item=item + 1, listen_mode=LISTEN_ITEMS)

    def prepare_window_ended(self, *, reason: str) -> Beat | None:
        self.calls.append(("prepare_window_ended", reason))
        return self.window_beat

    def snapshot(self) -> dict[str, Any]:
        return {}

    def restore(self, _saved: dict[str, Any]) -> None:
        pass


class _Publisher:
    def __init__(self) -> None:
        self.step_media: Any = None
        self.cursors = 0

    async def publish_board(self, commands: Any, replace: bool = False) -> None:
        pass

    async def publish_lesson_cursor(self, **_kwargs: Any) -> None:
        self.cursors += 1


class World:
    def __init__(self, lesson: BlueprintV3 | None = None) -> None:
        self.publisher = _Publisher()
        self.state = SimpleNamespace(
            speak_in=lambda locale: None,
            paused=False,
            media_playing=None,
            document=ContinuousBoard(self.publisher),
            lifecycle=SimpleNamespace(
                current_step=None,
                current=SimpleNamespace(unit_id="u1", step_id="s1-teach", checkpoint="enter"),
            ),
            plan=SimpleNamespace(units=[]),
            publisher=self.publisher,
            active_locale="en",
            usage_checkpoint={},
        )
        self.replies: list[tuple[str, str | None]] = []
        self.scheduled: list[Any] = []
        self.engine = FakeEngine()
        self.live = LiveLesson(
            lesson or blueprint(),
            state=self.state,
            learner_name="Rakesh",
            session_seconds=600,
            start_reply=self._start_reply,
            schedule=self.scheduled.append,
            session_id="test",
        )
        self.live.engine = self.engine  # type: ignore[assignment]
        self.live.started = True
        self.state.live_lesson = self.live

    async def _start_reply(self, card: str, *, user_input: str | None = None) -> None:
        self.replies.append((card, user_input))

    async def run_scheduled(self) -> None:
        """Run what the lesson queued for the session's task owner, in order, until quiet."""
        while self.scheduled:
            pending, self.scheduled[:] = list(self.scheduled), []
            for coroutine in pending:
                await coroutine

    async def settle(self, seconds: float = SETTLE) -> None:
        await asyncio.sleep(seconds)
        await self.run_scheduled()

    async def spoken(self, beat: Beat, text: str = "Go ahead.") -> None:
        """The tutor's turn for ``beat`` has been heard."""
        self.live.current = beat
        await self.live.tutor_final(text, interrupted=False)
        await self.run_scheduled()

    def close(self) -> None:
        """This world is done with: its timer and anything it queued are dropped."""
        self.live._cancel_timer()
        for coroutine in self.scheduled:
            coroutine.close()
        self.scheduled.clear()


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(TASK_TURNS, "monologueSilenceSeconds", TICK)
    monkeypatch.setitem(TASK_TURNS, "monologueGraceSeconds", 0)
    monkeypatch.setitem(TASK_TURNS, "prepareMinSeconds", TICK)
    monkeypatch.setitem(TASK_TURNS, "itemPauseSeconds", TICK)


def _brain_events(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage().split()[1].removeprefix("event=")
        for record in caplog.records
        if record.name == "tutor-agent.brain"
    ]


# -- the listen modes --------------------------------------------------------------------


def test_a_monologue_is_one_attempt_ended_by_silence(fast: None, caplog: Any) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")

    async def run() -> World:
        world = World()
        task = _task(timing={"prepareSeconds": 0, "respondSeconds": 40})
        await world.spoken(_beat(task, listen=LISTEN_MONOLOGUE))
        assert world.live.listening.mode == LISTEN_MONOLOGUE
        world.live.learner_speaking()
        world.live.learner_quiet()
        assert world.live.heard_voice("Astronomy is a multifaceted")
        await asyncio.sleep(TICK / 4)
        world.live.learner_speaking()  # a pause under the threshold: still their turn
        await asyncio.sleep(TICK * 2)
        world.live.learner_quiet()
        assert world.live.heard_voice("scientific discipline.")
        assert world.engine.calls == [("after_tutor", False)]  # nothing generated yet
        await world.settle()
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == (
        "on_performance", "Astronomy is a multifaceted scientific discipline."
    )
    # The attempt rides the grade generation as the learner's words, with the grade card.
    attempt = "Astronomy is a multifaceted scientific discipline."
    assert world.replies == [("GRADE the attempt", attempt)]
    assert not world.live.listening.armed
    events = _brain_events(caplog)
    assert "listen_armed" in events and "monologue_ended" in events
    lines = [record.getMessage() for record in caplog.records]
    ended = next(line for line in lines if "event=monologue_ended" in line)
    assert "why=silence" in ended and "words=6" in ended


def test_a_monologue_ends_at_the_clock_even_unspoken(fast: None, monkeypatch: Any) -> None:
    monkeypatch.setitem(TASK_TURNS, "monologueSilenceSeconds", 60)

    async def run() -> World:
        world = World()
        task = _task(timing={"prepareSeconds": 0, "respondSeconds": 1})
        monkeypatch.setattr(
            "tutor_agent.lesson.live.task_window", lambda _task, _mode: (TICK * 2, 0.0)
        )
        await world.spoken(_beat(task, listen=LISTEN_MONOLOGUE))
        assert world.live.listening.window_seconds() == pytest.approx(TICK * 2)
        await world.settle()
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == ("on_performance", "")
    assert world.replies == [("GRADE the attempt", None)]


def test_a_prepare_window_is_silent_and_ends_when_the_learner_speaks(
    fast: None, caplog: Any
) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")

    async def run() -> World:
        world = World()
        task = _task("speak_about", timing={"prepareSeconds": 25, "respondSeconds": 40})
        # A silent window has no card: nothing is generated, nothing is asked.
        await world.live.begin(_beat(task, phase="prepare", listen=LISTEN_PREPARE, card=""))
        await world.run_scheduled()
        assert world.replies == [] and world.live.listening.mode == LISTEN_PREPARE
        assert world.live.heard_voice("This chart shows the rise")
        await world.run_scheduled()
        # The engine was told; the performance is listened for from those words on.
        assert world.engine.calls[-1] == ("prepare_window_ended", "speech")
        assert world.live.listening.mode == LISTEN_MONOLOGUE
        assert world.live.listening.text == "This chart shows the rise"
        world.live.learner_quiet()
        assert world.live.heard_voice("in sales over five years.")
        await world.settle()
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == (
        "on_performance", "This chart shows the rise in sales over five years."
    )
    events = _brain_events(caplog)
    assert events.count("prepare_started") == 1 and "prepare_ended" in events
    assert events.index("prepare_ended") < events.index("monologue_ended")


def test_a_prepare_window_that_runs_out_tells_the_engine_and_speaks_its_beat(fast: None) -> None:
    async def run() -> World:
        world = World()
        world.engine.window_beat = Beat(
            "present", "YOUR TIME STARTS NOW", "s1", listen_mode=LISTEN_MONOLOGUE
        )
        task = _task("speak_about", timing={"prepareSeconds": 1, "respondSeconds": 40})
        await world.spoken(_beat(task, phase="prepare", listen=LISTEN_PREPARE), "Take a moment.")
        assert world.live.listening.mode == LISTEN_PREPARE
        # The document's second, over the minimum the test shrank.
        assert world.live.listening.window_seconds() == pytest.approx(1)
        world.live.listening.prepare_seconds = TICK  # shrink the window for the test
        world.live._arm_timer()
        await world.settle()
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == ("prepare_window_ended", "window")
    assert world.replies == [("YOUR TIME STARTS NOW", None)]


def test_items_are_taken_one_at_a_time_with_a_pause_between(fast: None, caplog: Any) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")

    async def run() -> World:
        world = World()
        task = _task(
            "short_answer",
            responseMode="spoken_items",
            items=[{"id": "i1", "prompt": "Capital of France?", "key": "Paris"},
                   {"id": "i2", "prompt": "Capital of Spain?", "key": "Madrid"}],
        )
        beat = Beat("present", "ASK ITEM 1", "s1", task=task, task_item=0, listen_mode=LISTEN_ITEMS)
        await world.spoken(beat)
        assert world.live.listening.mode == LISTEN_ITEMS
        assert world.live.heard_voice("Paris")
        assert world.engine.calls == [("after_tutor", False)]  # the pause first
        await world.settle()
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == ("on_item_answer", ("Paris", 0))
    assert world.replies == [("NEXT ITEM", "Paris")]
    assert "item_taken" in _brain_events(caplog)


def test_a_typed_task_ignores_the_voice_and_takes_the_chat_input(fast: None) -> None:
    async def run() -> World:
        world = World()
        task = _task("write_text", responseMode="typed_text", timing={"totalMinutes": 10})
        await world.spoken(_beat(task, listen=LISTEN_TYPED), "Type your summary.")
        assert world.live.listening.mode == LISTEN_TYPED
        assert world.live.listening.window_seconds() == pytest.approx(600)
        assert world.live.heard_voice("the passage says that reading")  # ignored
        await world.settle()
        assert world.engine.calls == [("after_tutor", False)]
        card = world.live.user_turn("The passage argues that steady reading scores better.")
        assert card == "GRADE the attempt" and not world.live.listening.armed
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == (
        "on_performance", "The passage argues that steady reading scores better."
    )


def test_short_and_empty_listen_modes_keep_todays_turns(fast: None) -> None:
    async def run() -> World:
        world = World()
        for mode in ("", "short"):
            await world.spoken(_beat(_task(), listen=mode))
            assert not world.live.listening.armed
            assert not world.live.heard_voice("a lesson turn")
        return world

    asyncio.run(run())


def test_the_attempt_falls_back_to_on_learner_until_the_engine_has_the_entry_points(
    fast: None,
) -> None:
    async def run() -> World:
        world = World()
        world.engine.on_performance = None  # type: ignore[assignment]
        await world.spoken(_beat(_task(timing={"respondSeconds": 40}), listen=LISTEN_MONOLOGUE))
        world.live.learner_quiet()
        world.live.heard_voice("read aloud words")
        await world.settle()
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == ("on_learner", "read aloud words")
    assert world.replies == [("REPLY", "read aloud words")]


# -- media and hidden text ----------------------------------------------------------------


def _recorded_lesson() -> tuple[BlueprintV3, Task]:
    lesson = blueprint()
    lesson = lesson.model_copy(
        update={
            "media": [
                Media(id="A1", kind="audio", assetId=CLIP, title="Audio 1", about=TRANSCRIPT)
            ]
        }
    )
    task = _task(
        "reproduce",
        timing={"prepareSeconds": 0, "respondSeconds": 15},
        stimulus={"kind": "recording", "media": ["A1"], "hiddenText": TRANSCRIPT},
        modelResponse=MODEL,
    )
    return lesson, task


def test_the_stimulus_recording_is_offered_and_the_attempt_waits_for_its_end(
    fast: None, caplog: Any
) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")

    async def run() -> World:
        lesson, task = _recorded_lesson()
        world = World(lesson)
        beat = _beat(task, phase="present", listen=LISTEN_MONOLOGUE, card="Listen, then repeat.")
        await world.live.begin(beat)
        await world.run_scheduled()
        # Offered before the card is spoken, and nothing of what it says reaches the screen.
        assert world.publisher.step_media == [
            {"id": "A1", "assetId": CLIP, "kind": "audio", "title": "Audio 1",
             "mimeType": world.publisher.step_media[0]["mimeType"]},
        ]
        assert world.live.offered_recordings() == {CLIP}
        assert world.replies == [("Listen, then repeat.", None)]
        await world.spoken(beat, "Listen, then repeat.")
        assert not world.live.listening.armed  # armed only once the recording has played
        assert not world.live.heard_voice("umm")  # a lesson turn, as any other
        world.live.media_started(CLIP)
        await world.live.media_ended(CLIP)
        assert world.live.listening.mode == LISTEN_MONOLOGUE
        world.live.learner_quiet()
        assert world.live.heard_voice("coral reefs recover faster")
        await world.settle()
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == ("on_performance", "coral reefs recover faster")
    events = _brain_events(caplog)
    assert "listen_waits_media" in events and events.count("task_media") == 2


def test_a_recording_playing_holds_the_tutors_beat_and_stops_the_clock(fast: None) -> None:
    async def run() -> World:
        lesson, task = _recorded_lesson()
        world = World(lesson)
        world.live._played.add(CLIP)  # heard once already: listening arms at once
        await world.spoken(_beat(task, listen=LISTEN_MONOLOGUE))
        assert world.live.listening.armed
        world.live.media_started(CLIP)  # they play it again: the clock waits
        assert world.live.listening.paused
        world.state.media_playing = CLIP
        await world.live.begin(Beat("ask", "HELD", "s1"))
        assert world.replies == []  # the tutor does not speak over the recording
        world.state.media_playing = None
        await world.live.media_ended(CLIP)
        assert world.replies == [("HELD", None)]
        assert not world.live.listening.armed  # the new beat took the floor
        return world

    asyncio.run(run())


def test_hidden_text_and_the_model_response_stay_off_the_board_and_out_of_speech() -> None:
    _lesson, task = _recorded_lesson()
    secrets = task_secrets(task)
    assert TRANSCRIPT in secrets and MODEL in secrets
    assert reveals("She said: coral reefs recover faster when fishing is banned.", secrets)
    assert not reveals("Play the recording, then say the sentence back.", secrets)
    assert reveals("Paris", ["Paris"], whole=True) and not reveals("Paris is big", ["Paris"])

    async def run() -> tuple[list[str], list[str], int]:
        world = World()
        world.live.current = _beat(task, phase="present")
        note = BoardItem(id="s1b9", kind="note", text=f"Transcript: {TRANSCRIPT}")
        await world.live._draw(note)
        drawn_before = len(world.state.document.commands)
        chunks = [
            "Listen carefully. ",
            f"The recording says: {TRANSCRIPT} ",
            "Now say it back to me.",
        ]

        async def stream() -> Any:
            for chunk in chunks:
                yield chunk

        spoken = [chunk async for chunk in world.live.stream(stream())]
        world.live.current = _beat(task, phase="grade")
        await world.live._draw(note)
        revealed = [chunk async for chunk in world.live.stream(stream())]
        return spoken, revealed, drawn_before

    spoken, revealed, drawn_before = asyncio.run(run())
    assert drawn_before == 0  # the transcript note was withheld during the attempt
    assert "".join(spoken).strip() == "Listen carefully. Now say it back to me."
    assert TRANSCRIPT in "".join(revealed)


# -- pause, resume and the checkpoint ---------------------------------------------------


def test_a_pause_stops_the_tasks_clock_and_resume_continues_the_same_phase(fast: None) -> None:
    async def run() -> World:
        world = World()
        await world.spoken(_beat(_task(timing={"respondSeconds": 40}), listen=LISTEN_MONOLOGUE))
        world.live.learner_quiet()
        world.live.heard_voice("the first half")
        world.state.paused = True
        world.live.pause()
        assert world.live.listening.paused
        await world.settle(SETTLE * 2)
        assert world.engine.calls == [("after_tutor", False)]  # the silence did not count
        world.state.paused = False
        await world.live.resume()
        assert world.replies == [] and world.live.listening.mode == LISTEN_MONOLOGUE
        await world.settle()
        return world

    world = asyncio.run(run())
    assert world.engine.calls[-1] == ("on_performance", "the first half")


def test_a_checkpoint_carries_the_listening_into_the_restarted_worker(fast: None) -> None:
    async def run() -> tuple[dict[str, Any], World]:
        world = World()
        await world.spoken(_beat(_task(timing={"respondSeconds": 40}), listen=LISTEN_MONOLOGUE))
        world.live.heard_voice("the words so far")
        saved = world.live.snapshot()
        world.close()
        other = World()
        other.live.restore(saved)
        await other.spoken(_beat(_task(timing={"respondSeconds": 40}), listen=LISTEN_MONOLOGUE))
        assert other.live.listening.text == "the words so far"
        other.live.learner_quiet()
        other.live.heard_voice("and the rest")
        await other.settle()
        return saved, other

    saved, other = asyncio.run(run())
    assert saved["listening"]["mode"] == LISTEN_MONOLOGUE
    assert other.engine.calls[-1] == ("on_performance", "the words so far and the rest")


# -- the session's wiring ---------------------------------------------------------------


def _action(kind: str, asset_id: str = CLIP) -> StudentAction:
    return StudentAction.model_validate(
        {"kind": "STUDENT_ACTION", "sessionId": "session", "syncEpochUs": "1",
         "action": kind, "assetId": asset_id}
    )


def test_the_session_tells_the_lesson_about_media_and_the_pause() -> None:
    events: list[Any] = []

    async def media_ended(asset_id: str) -> None:
        events.append(("ended", asset_id))

    live = SimpleNamespace(
        engine=SimpleNamespace(step_media=lambda: ()),
        offered_recordings=lambda: {CLIP},
        media_started=lambda asset_id: events.append(("started", asset_id)),
        media_ended=media_ended,
        pause=lambda: events.append(("pause", None)),
        resume=None,
    )
    state = SimpleNamespace(
        live_lesson=live, paused=False, media_playing=None, session_id="s",
        lifecycle=SimpleNamespace(interrupt=lambda: asyncio.sleep(0)),
        watch=lambda coroutine: coroutine.close(),
        persist=lambda: asyncio.sleep(0),
    )
    session = SimpleNamespace(
        interrupt=lambda **_kwargs: None,
        input=SimpleNamespace(set_audio_enabled=lambda on: None),
    )
    publisher = SimpleNamespace(captions_paused=False)

    async def send(kind: str) -> None:
        await handle_student_action(
            _action(kind), state=state, session=session, publisher=publisher
        )

    async def run() -> None:
        await send("media_play")
        assert state.media_playing == CLIP
        for kind in ("media_pause", "media_play", "media_ended", "pause"):
            await send(kind)

    asyncio.run(run())
    assert events == [("started", CLIP), ("started", CLIP), ("ended", CLIP), ("pause", None)]
    assert state.paused and publisher.captions_paused


def test_the_perform_mode_and_the_window_come_from_the_task() -> None:
    assert perform_mode(None) == "" and task_window(None, LISTEN_TYPED) == (0.0, 0.0)
    assert perform_mode(_task()) == LISTEN_MONOLOGUE
    assert perform_mode(_task("select_one", responseMode="selection")) == "short"
    stated = _task(timing={"prepareSeconds": 3, "respondSeconds": 7})
    assert task_window(stated, LISTEN_MONOLOGUE) == (7.0, 3.0)
    typed = _task("write_text", responseMode="typed_text", timing={"totalMinutes": 2})
    assert task_window(typed, LISTEN_TYPED) == (120.0, 0.0)
    defaults = _task("speak_about", timing={})
    assert task_window(defaults, LISTEN_MONOLOGUE) == (40.0, 25.0)  # the kind's defaults
