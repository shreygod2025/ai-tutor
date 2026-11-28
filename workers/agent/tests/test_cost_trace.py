import asyncio
import json
from types import SimpleNamespace as NS

from livekit.agents.metrics import LLMMetrics, STTMetrics, TTSMetrics
from livekit.agents.metrics.base import Metadata

from tutor_agent.config import PROVIDERS
from tutor_agent.cost_trace import CostTrace, metric_record
from tutor_agent.usage import price_llm, speech_rows

LLM = PROVIDERS["llm"]


def llm(**changes):
    values = dict(
        label="openai",
        request_id="r1",
        timestamp=1.0,
        duration=2.0,
        ttft=0.2,
        cancelled=False,
        completion_tokens=40,
        prompt_tokens=100,
        prompt_cached_tokens=30,
        total_tokens=140,
        tokens_per_second=20,
        speech_id="s1",
        metadata=Metadata(model_provider="api.deepseek.com", model_name=LLM["model"]),
    )
    values.update(changes)
    return LLMMetrics(**values)


def test_prices_reported_cached_and_billable_output_once():
    row = metric_record(llm())
    expected = price_llm(
        dict(
            provider=LLM["provider"],
            model=LLM["model"],
            inputTokens=100,
            cachedInputTokens=30,
            outputTokens=40,
        )
    )
    assert row["estimateUsd"] == expected["meteredUsd"]
    assert row["counters"]["completion_tokens"] == 40
    assert "thinking_tokens" in row["unknownCounters"]
    assert row["requestId"] == "r1" and row["speechId"] == "s1"
    assert row["rateSnapshot"]["model"] == LLM["model"]


def test_unknown_missing_usage_and_cache_writes_are_not_zero_cost():
    assert metric_record(llm(metadata=None))["estimateUsd"] is None
    assert metric_record(llm(cache_creation_tokens=8))["estimateUsd"] is None
    row = metric_record(
        NS(
            type="llm_metrics",
            prompt_tokens=10,
            metadata=Metadata(model_provider="api.deepseek.com", model_name=LLM["model"]),
        )
    )
    assert row["estimateUsd"] is None
    assert "completion_tokens" in row["unknownCounters"]


def test_prices_speech_with_canonical_units():
    common = dict(
        label="sarvam",
        request_id="r",
        timestamp=1.0,
        duration=1.0,
        audio_duration=2.0,
        streamed=True,
    )
    stt = STTMetrics(**common, metadata=Metadata(model_provider="sarvam", model_name="saaras:v3"))
    tts = TTSMetrics(
        **common,
        ttfb=0.2,
        cancelled=True,
        characters_count=30,
        segment_id="seg",
        metadata=Metadata(model_provider="sarvam", model_name="bulbul:v3"),
    )
    rows = speech_rows(
        {"stt_seconds": 2.0, "tts_characters": 30}, tts_provider="sarvam", tts_model="bulbul:v3"
    )
    assert metric_record(stt)["estimateUsd"] == rows[0]["meteredUsd"]
    assert metric_record(tts)["estimateUsd"] == rows[1]["meteredUsd"]
    assert metric_record(tts)["counters"]["cancelled"] is True


def test_export_dedups_exact_metrics_but_preserves_stream_windows_and_links_tools(tmp_path):
    async def run():
        trace = CostTrace(tmp_path, "session")
        trace.metric(llm())
        trace.metric(llm())
        trace.metric(llm(request_id="r2", timestamp=2.0))
        generation = trace.generation_started(NS(items=[NS(text_content="SECRET")]), [object()])
        trace.chunk(
            NS(id="r1", delta=NS(tool_calls=[NS(call_id="c1", name="judge", arguments="SECRET")])),
            generation,
        )
        trace.tools_executed(
            NS(
                function_calls=[NS(call_id="c1", name="judge")],
                function_call_outputs=[
                    NS(call_id="c1", is_error=False, reply_required=True, output="SECRET")
                ],
            )
        )
        trace.generation_finished(generation, False, False)
        await trace.close()
        return trace

    trace = asyncio.run(run())
    rows = [json.loads(line) for line in trace.path.read_text().splitlines()]
    assert len([r for r in rows if r["event"] == "metric"]) == 2
    tool = next(r for r in rows if r["event"] == "tool_completed")
    assert tool["requestId"] == "r1" and tool["generationId"]
    assert tool["estimateUsd"] is None
    assert "SECRET" not in trace.path.read_text()
    assert rows[-1]["event"] == "trace_closed"
    assert rows[-1]["duplicateEvents"] == 1


def test_disabled_does_not_create_directory(monkeypatch):
    monkeypatch.delenv("TUTOR_COST_TRACE_DIR", raising=False)
    assert CostTrace.from_env("session") is None


def test_export_failure_does_not_escape(tmp_path):
    async def run():
        bad = tmp_path / "file"
        bad.write_text("occupied")
        trace = CostTrace(bad, "session")
        trace.metric(llm())
        await trace.close()
        assert trace.write_errors > 0

    asyncio.run(run())


def test_generation_request_links_and_end_elapsed(tmp_path):
    async def run():
        trace = CostTrace(tmp_path, "session")
        ctx = NS(items=[NS(type="function_call_output", call_id="previous", text_content=None)])
        generation = trace.generation_started(ctx, [])
        trace.chunk(NS(id="next-request", delta=None), generation)
        trace.chunk(NS(id="next-request", delta=None), generation)
        await trace.close()
        return [json.loads(line) for line in trace.path.read_text().splitlines()]

    rows = asyncio.run(run())
    assert rows[-1]["elapsedSeconds"] >= 0
    started = next(r for r in rows if r["event"] == "generation_started")
    assert started["inputToolCallIds"] == ["previous"]
    assert len([r for r in rows if r["event"] == "generation_request"]) == 1


def test_callback_registration_is_safe_and_cumulative_not_priced(tmp_path):
    async def run():
        trace = CostTrace(tmp_path, "session")
        callbacks = {}
        trace.attach(NS(on=lambda name, callback: callbacks.update({name: callback})))
        callbacks["metrics_collected"](NS())  # malformed SDK event must not affect teaching
        callbacks["session_usage_updated"](NS(usage=NS(model_usage=[])))
        await trace.close()
        return [json.loads(line) for line in trace.path.read_text().splitlines()]

    rows = asyncio.run(run())
    cumulative = next(r for r in rows if r["event"] == "cumulative_usage")
    assert cumulative["additive"] is False and "estimateUsd" not in cumulative


def test_event_cap_bounds_dedup_and_reports_loss(tmp_path, monkeypatch):
    from tutor_agent.limits import COST

    monkeypatch.setitem(COST["trace"], "maxEvents", 2)

    async def run():
        trace = CostTrace(tmp_path, "session")
        for i in range(20):
            trace.metric(llm(timestamp=float(i)))
        await trace.close()
        assert len(trace._seen) <= 2
        return [json.loads(line) for line in trace.path.read_text().splitlines()]

    rows = asyncio.run(run())
    assert rows[-1]["droppedEvents"] > 0


def test_realtime_stt_uses_duration_estimate_and_exposes_rounding_uncertainty():
    metric = STTMetrics(
        label="sarvam",
        request_id="stream",
        timestamp=1.0,
        duration=0.0,
        audio_duration=0.3,
        streamed=True,
        metadata=Metadata(model_provider="Sarvam", model_name="saaras:v3-realtime"),
    )
    row = metric_record(metric)
    assert row["estimateUsd"] == speech_rows({"stt_seconds": 0.3})[0]["meteredUsd"]
    assert "provider_request_rounding" in row["unknownCounters"]


def test_llm_request_dedup_differs_from_streaming_stt_windows(tmp_path):
    async def run():
        trace = CostTrace(tmp_path, "session")
        trace.metric(llm())
        trace.metric(llm(timestamp=9.0))
        for stamp in (1.0, 2.0):
            trace.metric(
                STTMetrics(
                    label="sarvam",
                    request_id="stream",
                    timestamp=stamp,
                    duration=0.0,
                    audio_duration=1.0,
                    streamed=True,
                )
            )
        await trace.close()
        return [json.loads(line) for line in trace.path.read_text().splitlines()]

    rows = asyncio.run(run())
    metrics = [r for r in rows if r["event"] == "metric"]
    assert len([r for r in metrics if r["meter"] == "llm"]) == 1
    assert len([r for r in metrics if r["meter"] == "stt"]) == 2


def test_full_writer_queue_drops_without_blocking_teaching(tmp_path, monkeypatch):
    import threading

    from tutor_agent.limits import COST

    monkeypatch.setitem(COST["trace"], "queueCapacity", 1)
    gate = threading.Event()
    original = CostTrace._write

    def paused_writer(self):
        gate.wait()
        original(self)

    monkeypatch.setattr(CostTrace, "_write", paused_writer)

    async def run():
        trace = CostTrace(tmp_path, "session")
        try:
            trace.metric(llm())
            assert trace.dropped_events == 1
        finally:
            gate.set()
            await trace.close()
        rows = [json.loads(line) for line in trace.path.read_text().splitlines()]
        assert rows[-1]["droppedEvents"] == 1

    asyncio.run(run())


def test_provider_error_exposes_safe_status_and_code_without_payload(tmp_path):
    from livekit.agents import APIStatusError
    from livekit.agents.stt import STTError

    async def run():
        trace = CostTrace(tmp_path, "session")
        error = APIStatusError(
            "SECRET message",
            status_code=402,
            body={"error": {"code": "credits_exhausted", "message": "SECRET body"}},
        )
        trace._error(
            NS(error=STTError(timestamp=1.0, label="sarvam", error=error, recoverable=False))
        )
        await trace.close()
        content = trace.path.read_text()
        assert "SECRET" not in content
        return next(
            json.loads(line)
            for line in content.splitlines()
            if json.loads(line)["event"] == "provider_error"
        )

    row = asyncio.run(run())
    assert row["statusCode"] == 402
    assert row["retryable"] is False
    assert row["code"] == "credits_exhausted"


def test_attacker_error_fields_are_not_exported(tmp_path):
    async def run():
        trace = CostTrace(tmp_path, "session")
        for value in (
            "SECRET_TOKEN_abcdefghijklmnopqrstuvwxyz",
            "https://SECRET.invalid",
            "credits_exhausted\nSECRET",
            {"code": "SECRET"},
            "x" * 10000,
        ):
            cause = NS(status_code="SECRET", retryable="SECRET", body={"code": value})
            trace._error(NS(error=NS(error=cause, recoverable=False)))
        await trace.close()
        text = trace.path.read_text()
        assert "SECRET" not in text
        rows = [json.loads(line) for line in text.splitlines()]
        return [r for r in rows if r["event"] == "provider_error"]

    for row in asyncio.run(run()):
        assert row["statusCode"] is None and row["retryable"] is None and row["code"] is None


def test_conversation_type_distinguishes_non_messages_and_normalizes_role(tmp_path):
    from enum import Enum

    from livekit.agents.llm import ChatMessage, FunctionCallOutput

    class Role(Enum):
        ASSISTANT = "assistant"

    async def run():
        trace = CostTrace(tmp_path, "session")
        trace._conversation(NS(item=ChatMessage(role="assistant", content=["SECRET"])))
        trace._conversation(
            NS(item=FunctionCallOutput(call_id="c", output="SECRET", is_error=False))
        )
        trace._conversation(NS(item=NS(type="message", role=Role.ASSISTANT)))
        await trace.close()
        content = trace.path.read_text()
        assert "SECRET" not in content
        return [
            json.loads(line)
            for line in content.splitlines()
            if json.loads(line)["event"] == "conversation_observed"
        ]

    message, output, wrapped = asyncio.run(run())
    assert message["itemType"] == "message" and message["role"] == "assistant"
    assert message["interrupted"] is False
    assert output["itemType"] == "function_call_output" and output["role"] is None
    assert output["interrupted"] is None
    assert wrapped["role"] == "assistant"


def test_llm_without_timestamp_still_deduplicates_by_request(tmp_path):
    async def run():
        trace = CostTrace(tmp_path, "session")
        metric = NS(**llm().model_dump(exclude={"timestamp", "metadata"}), metadata=llm().metadata)
        trace.metric(metric)
        trace.metric(metric)
        await trace.close()
        return [json.loads(line) for line in trace.path.read_text().splitlines()]

    rows = asyncio.run(run())
    assert len([r for r in rows if r["event"] == "metric"]) == 1


def test_trace_is_readable_before_close(tmp_path, monkeypatch):
    import threading
    from contextlib import contextmanager
    from pathlib import Path

    from tutor_agent.limits import COST

    flushed = threading.Event()
    original_open = Path.open

    @contextmanager
    def observe_open(path, *args, **kwargs):
        with original_open(path, *args, **kwargs) as stream:
            if args and args[0] == "x":

                def flush():
                    stream.flush()
                    flushed.set()

                yield NS(write=stream.write, flush=flush)
            else:
                yield stream

    monkeypatch.setattr(Path, "open", observe_open)

    async def run():
        trace = CostTrace(tmp_path, "session")
        try:
            assert await asyncio.to_thread(flushed.wait, COST["trace"]["flushTimeoutSeconds"])
            rows = [json.loads(line) for line in trace.path.read_text().splitlines()]
            assert rows[0]["event"] == "trace_started"
            assert not any(row["event"] == "trace_closed" for row in rows)
        finally:
            await trace.close()

    asyncio.run(run())
