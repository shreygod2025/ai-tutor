import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tutor_agent import main as agent_main
from tutor_agent.cursor import CHECKPOINT_ENTER
from tutor_agent.limits import ENUMS
from tutor_agent.livekit_session import (
    ClassroomState,
    LiveKitLessonLifecycle,
    SessionTaskOwner,
    TutorCaptionOutput,
    publish_conversation_item,
    session_usage_totals,
)
from tutor_agent.ports import LessonPlan, LessonStep, LessonUnit


def test_provider_plugins_are_registered_before_job_threads_start() -> None:
    agent_main.prepare_livekit_runtime()

    errors: list[BaseException] = []

    def import_plugins_from_job_thread() -> None:
        try:
            from livekit.plugins import anthropic, openai, rumik_ai, sarvam, silero  # noqa: F401
        except BaseException as error:
            errors.append(error)

    job_thread = threading.Thread(target=import_plugins_from_job_thread)
    job_thread.start()
    job_thread.join()

    assert errors == []


def test_completed_units_counts_only_finished_units_including_the_last() -> None:
    plan = LessonPlan(
        lesson_plan_id="completion",
        title="Two units",
        locale="en",
        units=tuple(
            LessonUnit(
                unit_id=f"u{index}",
                title=f"Unit {index}",
                steps=tuple(
                    LessonStep(
                        step_id=f"u{index}s{step}", kind="explain", prompt="Teach", expected=""
                    )
                    for step in (1, 2)
                ),
            )
            for index in (1, 2)
        ),
    )
    publisher = SimpleNamespace(publish_lesson_cursor=AsyncMock())
    state = ClassroomState("completion-session", plan, publisher)

    async def teach() -> None:
        assert state.units_completed == 0
        await state.lifecycle.complete_current_step()
        assert state.units_completed == 0
        await state.lifecycle.complete_current_step()
        assert state.units_completed == 1
        await state.lifecycle.complete_current_step()
        assert state.units_completed == 1
        await state.lifecycle.complete_current_step()
        assert state.units_completed == 2
        # The last step stays done: nothing drops the completed final unit from the summary.
        assert not await state.lifecycle.complete_current_step()
        assert state.units_completed == 2

    asyncio.run(teach())


def _finalize(role: str) -> SimpleNamespace:
    publisher = SimpleNamespace(
        publish_tutor_utterance=AsyncMock(),
        publish_caption=AsyncMock(),
    )
    item = SimpleNamespace(
        id="item-42", role=role, interrupted=False, text_content="  Final words.  "
    )
    asyncio.run(
        publish_conversation_item(
            SimpleNamespace(item=item),
            publisher=publisher,
            unit_id="u1",
            step_id="s1",
        )
    )
    return publisher


def test_a_finalized_tutor_item_publishes_no_caption() -> None:
    """Tutor captions stream live from TutorCaptionOutput, never from the final item."""
    publisher = _finalize("assistant")
    publisher.publish_caption.assert_not_awaited()
    publisher.publish_tutor_utterance.assert_not_awaited()


def test_a_finalized_student_item_is_captioned_once_for_the_transcript() -> None:
    """What the student said reaches the lesson transcript as one final caption."""
    publisher = _finalize("user")
    publisher.publish_caption.assert_awaited_once_with(
        utterance_id="student-item-42",
        speaker=ENUMS["captionSpeaker"][1],
        text="Final words.",
        final=True,
    )
    publisher.publish_tutor_utterance.assert_not_awaited()


def test_tutor_caption_output_streams_interim_words_then_one_final() -> None:
    published: list[dict[str, object]] = []

    async def publish_caption(**kwargs: object) -> None:
        published.append(kwargs)

    scheduled: list[object] = []
    output = TutorCaptionOutput(
        SimpleNamespace(publish_caption=publish_caption), scheduled.append
    )

    async def exercise() -> None:
        await output.capture_text("Think ")
        await output.capture_text("of ")
        await output.capture_text("plants.")
        output.flush()
        await output.capture_text("Next.")
        output.flush()
        for coroutine in scheduled:
            await coroutine

    asyncio.run(exercise())

    assert [entry["text"] for entry in published] == [
        "Think",
        "Think of",
        "Think of plants.",
        "Think of plants.",
        "Next.",
        "Next.",
    ]
    assert [entry["final"] for entry in published] == [False, False, False, True, False, True]
    assert all(entry["speaker"] == ENUMS["captionSpeaker"][0] for entry in published)
    first_utterance = {entry["utterance_id"] for entry in published[:4]}
    second_utterance = {entry["utterance_id"] for entry in published[4:]}
    assert len(first_utterance) == 1 and len(second_utterance) == 1
    assert first_utterance != second_utterance
    assert output.utterance_id is None


def test_tutor_caption_output_ignores_whitespace_only_segments() -> None:
    scheduled: list[object] = []
    output = TutorCaptionOutput(SimpleNamespace(publish_caption=AsyncMock()), scheduled.append)

    async def exercise() -> None:
        await output.capture_text("  ")
        output.flush()

    asyncio.run(exercise())
    assert scheduled == []


def test_session_usage_totals_sum_the_billable_counters() -> None:
    usage = SimpleNamespace(
        model_usage=[
            SimpleNamespace(type="stt_usage", audio_duration=12.5),
            SimpleNamespace(type="stt_usage", audio_duration=2.5),
            SimpleNamespace(type="tts_usage", characters_count=300),
            SimpleNamespace(type="llm_usage", input_tokens=900, output_tokens=120),
            SimpleNamespace(type="llm_usage", input_tokens=100, output_tokens=30),
            SimpleNamespace(type="interruption_usage", total_requests=4),
        ]
    )

    assert session_usage_totals(usage) == {
        "stt_seconds": 15.0,
        "tts_characters": 300,
        "llm_input_tokens": 1000,
        "llm_output_tokens": 150,
    }
    assert session_usage_totals(None) == {
        "stt_seconds": 0.0,
        "tts_characters": 0,
        "llm_input_tokens": 0,
        "llm_output_tokens": 0,
    }


def test_assistant_transcript_never_fabricates_synchronized_playout() -> None:
    calls: list[str] = []
    publisher = SimpleNamespace(
        publish_tutor_utterance=AsyncMock(side_effect=lambda **_kwargs: calls.append("utterance")),
        publish_caption=AsyncMock(side_effect=lambda **_kwargs: calls.append("caption")),
    )

    asyncio.run(
        publish_conversation_item(
            SimpleNamespace(
                item=SimpleNamespace(
                    id="item-42",
                    role="assistant",
                    interrupted=False,
                    text_content="Final words.",
                )
            ),
            publisher=publisher,
            unit_id="u1",
            step_id="s1",
        )
    )

    assert calls == []
    publisher.publish_tutor_utterance.assert_not_awaited()


def test_interrupted_assistant_item_does_not_publish_final_caption() -> None:
    publisher = SimpleNamespace(
        publish_tutor_utterance=AsyncMock(),
        publish_caption=AsyncMock(),
    )

    asyncio.run(
        publish_conversation_item(
            SimpleNamespace(
                item=SimpleNamespace(
                    id="item-42",
                    role="assistant",
                    interrupted=True,
                    text_content="Cut off.",
                )
            ),
            publisher=publisher,
            unit_id="u1",
            step_id="s1",
        )
    )

    publisher.publish_tutor_utterance.assert_not_awaited()
    publisher.publish_caption.assert_not_awaited()


@pytest.mark.parametrize("text", ("", "   ", None))
def test_empty_conversation_item_is_ignored(text: str | None) -> None:
    publisher = SimpleNamespace(
        publish_tutor_utterance=AsyncMock(),
        publish_caption=AsyncMock(),
    )

    asyncio.run(
        publish_conversation_item(
            SimpleNamespace(
                item=SimpleNamespace(
                    id="item-42", role="user", interrupted=False, text_content=text
                )
            ),
            publisher=publisher,
            unit_id="u1",
            step_id="s1",
        )
    )

    publisher.publish_tutor_utterance.assert_not_awaited()
    publisher.publish_caption.assert_not_awaited()


def test_missing_item_id_gets_a_stable_event_local_fallback() -> None:
    publisher = SimpleNamespace(
        publish_tutor_utterance=AsyncMock(),
        publish_caption=AsyncMock(),
    )
    event = SimpleNamespace(
        item=SimpleNamespace(role="user", interrupted=False, text_content="My answer.")
    )

    asyncio.run(
        publish_conversation_item(
            event,
            publisher=publisher,
            unit_id="u1",
            step_id="s1",
            handoff=SimpleNamespace(),
        )
    )

    # The fallback id names the student's transcript caption.
    publisher.publish_caption.assert_awaited_once_with(
        utterance_id=f"student-conversation-item-{id(event.item)}",
        speaker=ENUMS["captionSpeaker"][1],
        text="My answer.",
        final=True,
    )


def _two_step_plan() -> LessonPlan:
    return LessonPlan(
        lesson_plan_id="lesson",
        title="Introductions",
        locale="en",
        units=(
            LessonUnit(
                unit_id="u1",
                title="Introductions",
                steps=(
                    LessonStep(step_id="s1", kind="ask", prompt="First", expected="one"),
                    LessonStep(step_id="s2", kind="ask", prompt="Second", expected="two"),
                ),
            ),
        ),
    )


def test_lesson_lifecycle_advances_only_after_explicit_completion() -> None:
    publisher = SimpleNamespace(publish_lesson_cursor=AsyncMock())
    lifecycle = LiveKitLessonLifecycle("session", _two_step_plan(), publisher)

    asyncio.run(lifecycle.complete_current_step())

    assert lifecycle.current.step_id == "s2"
    publisher.publish_lesson_cursor.assert_awaited_with(
        unit_id="u1", step_id="s2", checkpoint=CHECKPOINT_ENTER
    )


def test_barge_in_invalidates_before_interrupted_state_and_retains_cursor() -> None:
    calls: list[tuple[str, str]] = []
    publisher = SimpleNamespace(
        publish_lesson_cursor=AsyncMock(),
        publish_turn_state=AsyncMock(side_effect=lambda state: calls.append(("state", state))),
        publish_barge_in=AsyncMock(side_effect=lambda reason: calls.append(("barge", reason))),
    )
    lifecycle = LiveKitLessonLifecycle("session", _two_step_plan(), publisher)

    async def exercise() -> None:
        await lifecycle.announce()
        await lifecycle.interrupt()

    asyncio.run(exercise())

    assert calls == [("barge", "student_speech"), ("state", "interrupted")]
    assert lifecycle.current.step_id == "s1"


def test_task_owner_serializes_publications_and_flushes_on_close() -> None:
    seen: list[str] = []

    async def exercise() -> None:
        owner = SessionTaskOwner()

        async def record(value: str, delay: float) -> None:
            await asyncio.sleep(delay)
            seen.append(value)

        owner.enqueue(record("first", 0.01))
        owner.enqueue(record("second", 0))
        await owner.close()
        await owner.close()

    asyncio.run(exercise())
    assert seen == ["first", "second"]


def test_task_owner_cancels_deadline_and_awaits_finalizer_once() -> None:
    finalized = 0
    deadline_cancelled = False

    async def exercise() -> None:
        nonlocal finalized, deadline_cancelled
        owner = SessionTaskOwner()

        async def deadline() -> None:
            nonlocal deadline_cancelled
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                deadline_cancelled = True
                raise

        async def finalize() -> None:
            nonlocal finalized
            await asyncio.sleep(0)
            finalized += 1

        owner.set_deadline(deadline())
        await asyncio.sleep(0)
        await owner.close(finalize)
        await owner.close(finalize)

    asyncio.run(exercise())
    assert deadline_cancelled
    assert finalized == 1


def test_telemetry_coalesces_while_control_remains_responsive():
    from tutor_agent.livekit_session import LatestTaskOwner
    async def exercise():
        started, release = asyncio.Event(), asyncio.Event()
        versions = []
        current = 0
        async def update():
            versions.append(current)
            started.set()
            await release.wait()
        telemetry = LatestTaskOwner(update)
        control = SessionTaskOwner()
        handled = []
        async def action():
            handled.append("learner")
        telemetry.request()
        await started.wait()
        for current in range(1, 50):
            telemetry.request()
        control.enqueue(action())
        await control.close()
        assert handled == ["learner"]
        assert versions == [0]
        release.set()
        await telemetry.close()
        assert versions == [0, 49]
    asyncio.run(exercise())
