"""One LiveKit room, from the dispatch to the session-end record, with the room faked."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from support import blueprint
from tutor_agent.launch import AgentDispatchHandoff
from tutor_agent.lesson.central import CentralLesson
from tutor_agent.lesson.turns import agent_instructions, closing_line, opener_line, opening_line
from tutor_agent.limits import ENUMS, SESSION
from tutor_agent.livekit_session import run_livekit_agent_session
from tutor_agent.session_end import closing_line as ending_line

PAGE = "Read Aloud Basics\nAstronomy is a multifaceted scientific discipline.\n"


def _handoff() -> AgentDispatchHandoff:
    return AgentDispatchHandoff.model_validate(
        {
            "contractVersion": SESSION["launchContractVersion"],
            "sessionId": "session-trusted",
            "tenantId": "tenant-trusted",
            "studentId": "student-trusted",
            "launch": {
                "contractVersion": SESSION["launchContractVersion"],
                "mode": ENUMS["mode"][0],
                "lessonPlanId": "plan-trusted",
                "locale": ENUMS["locale"][0],
                "sessionDuration": {"value": 0.001, "unit": "seconds"},
                "student": {"id": "student-trusted"},
                "lesson": {"lessonId": "lesson-1", "version": "a" * 64},
                # What the web app sends beside the reference, and the worker ignores.
                "blueprintSources": [{"id": "page-1", "text": PAGE}],
                "questions": [],
                "curriculum": {"lessonPlan": {"lessonPlanId": "plan-trusted", "units": []}},
            },
        }
    )


def test_a_launch_without_a_lesson_is_refused() -> None:
    handoff = _handoff().model_copy(
        update={"launch": _handoff().launch.model_copy(update={"lesson": None})}
    )
    context = SimpleNamespace(connect=AsyncMock())
    with pytest.raises(ValueError, match="names no lesson"):
        asyncio.run(run_livekit_agent_session(context, settings=SimpleNamespace(), handoff=handoff))
    context.connect.assert_not_awaited()


@pytest.mark.parametrize("durable", [False, True])
def test_the_lesson_is_taught_from_its_reference_and_closes_once(
    monkeypatch, durable, tmp_path
) -> None:
    import livekit.agents
    import livekit.plugins

    monkeypatch.setenv("TUTOR_COST_TRACE_DIR", str(tmp_path))
    monkeypatch.setitem(SESSION, "greetingDelaySeconds", 0)
    handoff = _handoff()
    lesson = blueprint()
    captured: dict[str, object] = {}

    async def central_lesson(ref, *, store, owner, understanding, model_factory):
        captured["lesson_ref"] = (ref.tenant_id, ref.lesson_id, ref.version)
        return CentralLesson(
            blueprint=lesson,
            title="PTE Read Aloud",
            sources=[{"id": "page-1", "text": PAGE}],
            prepared_here=False,
        )

    monkeypatch.setattr("tutor_agent.lesson.central.central_lesson", central_lesson)
    monkeypatch.setattr("tutor_agent.lesson.central.LessonStore", lambda settings: None)
    status = AsyncMock()
    monkeypatch.setattr("tutor_agent.lesson.status.report_lesson_status", status)
    record_writer = AsyncMock()
    monkeypatch.setattr("tutor_agent.record_writer.post_session_record", record_writer)

    if durable:

        class FakeCheckpointClient:
            def __init__(self, **_kwargs):
                self.worker_id = "worker-fixture"
                self.current = {
                    "revision": 0,
                    "workerId": self.worker_id,
                    "leaseGeneration": 1,
                    "checkpoint": None,
                }

            async def claim(self):
                captured.setdefault("checkpoint_operations", []).append("claim")
                return self.current

            async def write(self, operation, checkpoint=None):
                captured.setdefault("checkpoint_operations", []).append(operation)
                self.current["revision"] += 1
                self.current["checkpoint"] = checkpoint() if callable(checkpoint) else checkpoint
                if operation == "join":
                    self.current["firstJoinedAt"] = datetime.now(UTC).isoformat()
                    # A deadline still ahead: the lesson starts, and a learner turn is a
                    # turn (one already past would end the session before the greeting).
                    self.current["deadlineAt"] = (
                        datetime.now(UTC) + timedelta(seconds=60)
                    ).isoformat()
                return self.current

        monkeypatch.setattr("tutor_agent.checkpoint.CheckpointClient", FakeCheckpointClient)

    class FakeAgent:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    class FakeSession:
        def __init__(self, **_kwargs):
            self.handlers = {}
            self.tts = _kwargs["tts"]
            captured["turn_handling"] = _kwargs["turn_handling"]
            captured["vad"] = _kwargs["vad"]
            captured["stt"] = _kwargs["stt"]
            captured["session"] = self
            self.current_speech = None

        def on(self, event, callback):
            self.handlers[event] = callback

        async def start(self, **_kwargs):
            self.agent = _kwargs["agent"]
            return None

        def say(self, text, **kwargs):
            captured.setdefault("said", []).append(text)
            item = SimpleNamespace(id=f"scripted-{len(captured['said'])}", role="assistant",
                                   interrupted=False, text_content="A provider-normalized line")
            self.handlers["conversation_item_added"](SimpleNamespace(item=item))
            return SimpleNamespace(text=text, chat_items=[item])

        async def generate_reply(self, **kwargs):
            captured["reply_instructions"] = kwargs["instructions"]
            await self.agent.on_user_turn_completed(
                SimpleNamespace(
                    truncate=lambda **_kwargs: None,
                    add_message=lambda **message: captured.update(
                        learner_turn_card=message["content"]
                    ),
                ),
                SimpleNamespace(text_content="Can you explain that again?"),
            )
            # JobContext runs shutdown callbacks concurrently. A diagnostic callback
            # may run before the SDK finishes flushing its provider metrics.
            await asyncio.gather(
                *(callback() for callback in captured.get("shutdown_callbacks", []))
            )
            self.handlers["metrics_collected"](
                SimpleNamespace(
                    metrics=SimpleNamespace(
                        type="stt_metrics",
                        request_id="shutdown-tail",
                        timestamp=1.0,
                        audio_duration=1.0,
                    )
                )
            )
            self.handlers["close"](SimpleNamespace())
            await asyncio.sleep(0.02)

    class FakeProvider:
        def __init__(self, **kwargs):
            self.model = kwargs.get("model", "test")
            self.provider = "api.deepseek.com"

        def update_options(self, **kwargs):
            captured["speech_language"] = kwargs["target_language_code"]

    from livekit.agents import stt as lk_stt

    class FakeRealtime(lk_stt.STT):
        def __init__(self, **_kwargs):
            super().__init__(
                capabilities=lk_stt.STTCapabilities(streaming=True, interim_results=True)
            )

        async def _recognize_impl(self, buffer, *, language=None, conn_options=None):
            raise NotImplementedError

    class FakeParticipant:
        async def publish_data(self, data, **kwargs):
            captured.setdefault("published", []).append((data, kwargs))
            return None

    room_handlers: dict[str, object] = {}

    class FakeContext:
        room = SimpleNamespace(
            name="tenant_tenant-trusted__sess_session-trusted",
            local_participant=FakeParticipant(),
            on=lambda event, callback: room_handlers.__setitem__(event, callback),
        )

        async def connect(self, **_kwargs):
            return None

        async def wait_for_participant(self, **kwargs):
            captured["waited_for"] = kwargs
            return SimpleNamespace(identity=kwargs.get("identity"))

        def shutdown(self, reason):
            captured["shutdown"] = reason

        def add_shutdown_callback(self, callback):
            captured["shutdown_callback"] = callback
            captured.setdefault("shutdown_callbacks", []).append(callback)

    monkeypatch.setattr(livekit.agents, "Agent", FakeAgent)
    monkeypatch.setattr(livekit.agents, "AgentSession", FakeSession)
    monkeypatch.setattr(livekit.plugins, "openai", SimpleNamespace(LLM=FakeProvider), raising=False)
    monkeypatch.setattr(
        livekit.plugins,
        "sarvam",
        SimpleNamespace(STTRealtime=FakeRealtime, STT=FakeProvider),
        raising=False,
    )
    monkeypatch.setattr("tutor_agent.plugins.rumik_tts.TTS", FakeProvider)
    settings = SimpleNamespace(
        sarvam_stt_language="en-IN",
        sarvam_stt_stream_type="transcribe",
        sarvam_stt_mode="codemix",
        sarvam_api_key="test",
        deepseek_api_key="test",
        deepseek_model="test",
        deepseek_thinking="disabled",
        rumik_api_key="test",
        rumik_tts_speaker="test",
        turn_detection_mode="stt",
        web_internal_url="http://internal.invalid" if durable else "",
        worker_shared_secret="worker-fixture",
    )
    async def exercise():
        await run_livekit_agent_session(FakeContext(), settings=settings, handoff=handoff)
        # The greeting ended on a question about the learner. Their answer is a learner
        # turn, and the SDK generates the reply that begins the lesson.
        await captured["session"].generate_reply(instructions="")
        await captured["shutdown_callback"]()
        await captured["shutdown_callback"]()  # repeated close cannot duplicate accounting

    asyncio.run(exercise())

    # The lesson came from the launch's reference and the browser was told it is ready.
    assert captured["lesson_ref"] == ("tenant-trusted", "lesson-1", "a" * 64)
    assert status.await_args.kwargs["status"] == "ready"
    trace_files = list(tmp_path.glob("*.jsonl"))
    assert len(trace_files) == 1
    trace_rows = [json.loads(line) for line in trace_files[0].read_text().splitlines()]
    assert trace_rows[-1]["event"] == "trace_closed"
    assert any(row.get("requestId") == "shutdown-tail" for row in trace_rows)

    # The model holds no tools; its one system message is the lesson's instructions.
    assert captured["tools"] == []
    assert captured["instructions"] == agent_instructions(lesson, "", [])
    # The only lines spoken outside the model are the lesson's own opening and, when the
    # deadline wins the race with the close, its time's-up line and the lesson's goodbye.
    said = captured["said"]
    time_up = ending_line("timeout", "en", lambda: closing_line(lesson, ""))
    # The greeting ends on one of the lesson's opening questions about the learner.
    assert said[0].startswith(opening_line(lesson, ""))
    assert said[0].removeprefix(opening_line(lesson, "")).strip() == opener_line(lesson)
    assert set(said[1:]) <= {time_up}
    # The learner's answer to the opening question is a learner turn, and the place beat's
    # card rides it as the turn's own card. The answer is read privately first (REDESIGN
    # 3.5): this card holds the place, and the one that meets the answer, with the gist
    # and the first move, replaces it in the generation once the reading is in.
    card = captured["learner_turn_card"]
    assert isinstance(card, str) and "WHERE TO BEGIN" in card
    assert "Their answer is read privately first" in card
    # Closing first is allowed to cancel the deadline; either winner must drain
    # the same finalization task before the runtime's executor is destroyed.
    assert captured.get("shutdown") in (None, "session safety stop reached")
    kinds = [json.loads(data)["kind"] for data, _ in captured["published"]]
    # The opening cursor went out with the greeting; the first heading is written with the
    # first note, once the learner has answered the opening question.
    assert "LESSON_CURSOR" in kinds
    if time_up in said:
        assert "TURN_STATE" in kinds  # the deadline said goodbye and told the browser
    cursors = [json.loads(data) for data, _ in captured["published"]
               if json.loads(data)["kind"] == "LESSON_CURSOR"]
    assert cursors[0]["stepId"] == "s1-teach"
    assert cursors[0]["unitId"] == "plan-trusted-s1"
    assert captured["turn_handling"]["preemptive_generation"]["enabled"] is False
    # The realtime stream still gets a local VAD: without it a noise pause never resumes.
    assert captured["vad"] is not None
    assert captured["turn_handling"]["interruption"]["mode"] == "vad"
    # The learner takes the floor with the clear words and the speech the limits name, and
    # a pause that was no interruption resumes the voice.
    interruption = captured["turn_handling"]["interruption"]
    assert interruption["min_words"] == SESSION["sarvam"]["interruptionMinWords"]
    assert interruption["min_duration"] == SESSION["sarvam"]["interruptionMinSeconds"]
    assert interruption["resume_false_interruption"] is True
    assert captured["waited_for"] == {"identity": "student_student-trusted"}
    # The recogniser hears from the session's voice detector when the learner speaks: a
    # failure of its loses their words, and counts towards hearing_down, only then.
    from tutor_agent.plugins.realtime_stt import ReopeningSTT

    hearing = captured["stt"]
    assert isinstance(hearing, ReopeningSTT) and not hearing.words_owed
    user_state = captured["session"].handlers["user_state_changed"]
    user_state(SimpleNamespace(new_state="speaking", old_state="listening"))
    assert hearing.words_owed
    user_state(SimpleNamespace(new_state="listening", old_state="speaking"))
    hearing.heard_words()
    assert not hearing.words_owed

    # Noise heard over the tutor never reaches LiveKit; once the floor is free it does.
    from livekit.agents import stt

    def heard(text, language):
        return SimpleNamespace(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[SimpleNamespace(text=text, language=language, metadata=None)],
        )

    noise, answer = heard("আমি", "bn-IN"), heard("wait what is that", "en-IN")

    async def transcribed(*_args):
        for event in (noise, answer):
            yield event

    async def passed():
        return [event async for event in captured["session"].agent.stt_node(None, None)]

    FakeAgent.default = SimpleNamespace(stt_node=transcribed)
    session = captured["session"]
    session.current_speech = SimpleNamespace(done=lambda: False, interrupted=False)
    assert asyncio.run(passed()) == [answer]
    # Once the floor is the learner's, every transcript reaches the model (18 Oct 2026).
    session.current_speech = None
    assert asyncio.run(passed()) == [noise, answer]
    assert {"data_received", "participant_disconnected", "participant_connected"} <= set(
        room_handlers
    )
    if durable:
        record_writer.assert_awaited_once()
        payload = record_writer.await_args.args[0].as_payload()
        assert payload["sessionId"] == "session-trusted"
        assert payload["cursorUnitId"] == "plan-trusted-s1"
        assert captured["checkpoint_operations"][0] == "claim"
        assert "join" in captured["checkpoint_operations"]
        assert "save" in captured["checkpoint_operations"]
    else:
        record_writer.assert_not_awaited()
