"""Opt-in, payload-free diagnostic trace. Durable usage.py accounting is authoritative.

LiveKit 1.7 metrics report billable output as the provider counts it, with no separate
thoughts or retry-attempt counters. Streaming metric windows may share a request ID.
LLM requests and speech windows are deduplicated separately. Every tariff comes through
``plugins/rates.py``; no vendor is named here.
"""

from __future__ import annotations

import asyncio
import functools
import json
import math
import os
import queue
import threading
import time
import uuid
from http import HTTPStatus
from pathlib import Path
from typing import Any

from tutor_agent.limits import COST, PATHS
from tutor_agent.plugins.rates import (
    OUTPUT_TOKEN_SEMANTICS,
    SPEECH_IDENTITIES,
    stt_rate_snapshot,
)
from tutor_agent.usage import model_rate, price_llm, price_tts, provider_name, speech_rows


def _safe(function: Any) -> Any:
    @functools.wraps(function)
    def guarded(*args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except Exception:
            # Diagnostics must never interrupt the provider stream or teaching.
            if args and isinstance(args[0], CostTrace):
                args[0].observation_errors += 1
            return None

    return guarded


def metric_record(metric: Any, source: str = "session") -> dict[str, Any]:
    kind = getattr(metric, "type", "")
    meter = kind.removesuffix("_metrics")
    metadata = getattr(metric, "metadata", None)
    provider = provider_name(
        str(getattr(metadata, "model_provider", None) or "unknown"), meter=meter
    )
    model = str(getattr(metadata, "model_name", None) or "unknown")
    fields = (
        "timestamp",
        "duration",
        "ttft",
        "ttfb",
        "cancelled",
        "prompt_tokens",
        "prompt_cached_tokens",
        "cache_creation_tokens",
        "completion_tokens",
        "total_tokens",
        "tokens_per_second",
        "audio_duration",
        "characters_count",
        "input_tokens",
        "output_tokens",
        "streamed",
        "acquire_time",
        "connection_reused",
        "end_of_utterance_delay",
        "transcription_delay",
        "on_user_turn_completed_delay",
    )
    counters = {}
    for field in fields:
        value = getattr(metric, field, None)
        counters[field] = (
            value if isinstance(value, int | float) and math.isfinite(value) else None
        )
    required = {
        "llm": ("prompt_tokens", "prompt_cached_tokens", "completion_tokens"),
        "stt": ("audio_duration",),
        "tts": ("characters_count",),
    }.get(meter, ())
    missing = [name for name in required if counters[name] is None or counters[name] < 0]
    unknown = [*missing, "retry_attempts", "failed_attempt_billable_usage"]
    if meter == "llm":
        unknown.append("thinking_tokens")
    estimate = None
    rate = model_rate(provider, model) if meter == "llm" else None
    status = "missing_usage" if missing else "unpriced"
    if not missing and meter == "llm" and not counters["cache_creation_tokens"]:
        try:
            priced = price_llm(
                dict(
                    provider=provider,
                    model=model,
                    inputTokens=counters["prompt_tokens"],
                    cachedInputTokens=counters["prompt_cached_tokens"],
                    outputTokens=counters["completion_tokens"],
                )
            )
            estimate = priced["meteredUsd"]
        except ValueError:
            status = "invalid_usage"
    if counters["cache_creation_tokens"]:
        unknown.append("cache_creation_price")
    if not missing and (provider, model, meter) in SPEECH_IDENTITIES:
        priced = speech_rows(
            dict(
                stt_seconds=counters["audio_duration"] or 0,
                tts_characters=counters["characters_count"] or 0,
            )
        )
        estimate = next(row["meteredUsd"] for row in priced if row["meter"] == meter)
        rate = dict(COST["calculator"])
        if meter == "stt":
            unknown.append("provider_request_rounding")
            rate = stt_rate_snapshot()
    if estimate is not None:
        status = "estimated"
    if meter == "tts":
        priced = price_tts(counters["characters_count"], provider, model)
        estimate, rate, status = (
            priced["meteredUsd"],
            priced["rateSnapshot"],
            priced["pricingStatus"],
        )
        unknown.extend(priced["unknownCounters"])
        if counters["cancelled"]:
            unknown.append("cancelled_attempt_billable_usage")
    return dict(
        event="latency_metric" if meter == "eou" else "metric",
        meter=meter,
        provider=provider,
        model=model,
        requestId=getattr(metric, "request_id", None) or None,
        speechId=getattr(metric, "speech_id", None),
        segmentId=getattr(metric, "segment_id", None),
        source=source,
        counters=counters,
        estimateUsd=estimate,
        pricingStatus=status,
        rateVersion=COST["rateVersion"],
        rateSnapshot=rate,
        unknownCounters=unknown,
    )


class CostTrace:
    """Bounded queue and daemon writer: no disk I/O in teaching callbacks."""

    def __init__(self, directory: Path, session_id: str) -> None:
        self.trace_id = uuid.uuid4().hex
        self._started = time.monotonic()
        self.session_id = session_id
        self.path = Path(directory) / PATHS["costTrace"].format(traceId=self.trace_id)
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(COST["trace"]["queueCapacity"])
        self._stopping = threading.Event()
        self._seen: set[tuple[Any, ...]] = set()
        self._calls: dict[str, dict[str, Any]] = {}
        self._requests: set[tuple[str | None, str]] = set()
        self._sequence = 0
        self.dropped_events = self.duplicate_events = 0
        self.write_errors = self.observation_errors = 0
        self._writer = threading.Thread(target=self._write, daemon=True)
        self._writer.start()
        self.emit(
            "trace_started",
            rateVersion=COST["rateVersion"],
            pricingSnapshot={
                "modelRates": COST["modelRates"],
                "calculator": COST["calculator"],
                "speechRates": COST.get("speechRates", []),
            },
            unknownCounters=["retry_attempts", "failed_attempt_billable_usage"],
            outputTokenSemantics=OUTPUT_TOKEN_SEMANTICS,
        )

    @classmethod
    @_safe
    def from_env(cls, session_id: str) -> CostTrace | None:
        directory = os.environ.get("TUTOR_COST_TRACE_DIR")
        return cls(Path(directory), session_id) if directory else None

    @_safe
    def emit(self, event: str, **data: Any) -> None:
        if self._stopping.is_set():
            return
        if self._sequence >= COST["trace"]["maxEvents"]:
            self.dropped_events += 1
            return
        self._sequence += 1
        row = dict(
            schemaVersion=1,
            traceId=self.trace_id,
            sessionId=self.session_id,
            sequence=self._sequence,
            observedAt=time.time(),
            event=event,
            **data,
        )
        try:
            self._queue.put_nowait(row)
        except queue.Full:
            self.dropped_events += 1

    @_safe
    def metric(self, metric: Any, source: str = "session") -> None:
        if getattr(metric, "type", "") == "eou_metrics":
            self.emit(**metric_record(metric, source))
            return
        if getattr(metric, "type", "") not in ("llm_metrics", "stt_metrics", "tts_metrics"):
            return
        if self._sequence >= COST["trace"]["maxEvents"]:
            self.dropped_events += 1
            return
        row = metric_record(metric, source)
        identity = (
            row["meter"],
            row["provider"],
            row["model"],
            row["requestId"],
            row["segmentId"],
            row["counters"]["timestamp"],
        )
        if row["meter"] == "llm":
            identity = (row["meter"], row["provider"], row["model"], row["requestId"])
        # Missing identities remain visible and cannot safely be deduplicated.
        if row["requestId"] and (row["meter"] == "llm" or row["counters"]["timestamp"] is not None):
            if identity in self._seen:
                self.duplicate_events += 1
                return
            self._seen.add(identity)
        self.emit(**row)

    @_safe
    def generation_started(self, chat_ctx: Any, tools: Any) -> str:
        generation_id = uuid.uuid4().hex
        items = getattr(chat_ctx, "items", ())
        self.emit(
            "generation_started",
            generationId=generation_id,
            historyItems=len(items),
            historyTextCharacters=sum(
                len(getattr(item, "text_content", None) or "") for item in items
            ),
            inputToolCallIds=[
                item.call_id
                for item in items
                if getattr(item, "type", "") == "function_call_output"
            ],
            toolCount=len(tools),
            toolSchemaTokens=None,
            contextTokens=None,
        )
        return generation_id

    @_safe
    def chunk(self, chunk: Any, generation_id: str | None) -> None:
        if self._sequence >= COST["trace"]["maxEvents"]:
            self.dropped_events += 1
            return
        request_id = getattr(chunk, "id", None)
        if request_id and (generation_id, request_id) not in self._requests:
            self._requests.add((generation_id, request_id))
            self.emit("generation_request", generationId=generation_id, requestId=request_id)
        for call in getattr(getattr(chunk, "delta", None), "tool_calls", None) or ():
            linkage = dict(
                requestId=request_id,
                generationId=generation_id,
                callId=call.call_id,
                name=call.name,
            )
            if call.call_id not in self._calls:
                self._calls[call.call_id] = linkage
                self.emit("tool_requested", **linkage)

    @_safe
    def generation_finished(
        self, generation_id: str | None, complete: bool, usage_reported: bool
    ) -> None:
        self.emit(
            "generation_finished",
            generationId=generation_id,
            complete=complete,
            usageReported=usage_reported,
            retryAttempts=None,
        )

    @_safe
    def tools_executed(self, event: Any) -> None:
        outputs = {output.call_id: output for output in event.function_call_outputs}
        for call in event.function_calls:
            output = outputs.get(call.call_id)
            linkage = self._calls.get(
                call.call_id,
                dict(callId=call.call_id, name=call.name, requestId=None, generationId=None),
            )
            self.emit(
                "tool_completed",
                **linkage,
                isError=getattr(output, "is_error", None),
                replyRequired=getattr(output, "reply_required", None),
                estimateUsd=None,
                pricingStatus="no_separate_tool_fee",
                correlation="provider_chunk_call_id" if linkage["requestId"] else "unknown",
            )

    @_safe
    def attach(self, session: Any) -> None:
        session.on("metrics_collected", self._metric_event)
        session.on("function_tools_executed", self.tools_executed)
        session.on("session_usage_updated", self._cumulative)
        session.on("error", self._error)
        session.on("conversation_item_added", self._conversation)
        session.on("speech_created", self._speech)

    @_safe
    def _metric_event(self, event: Any) -> None:
        self.metric(event.metrics)

    @_safe
    def _speech(self, event: Any) -> None:
        self.emit("speech_created", speechId=event.speech_handle.id, source=event.source)

    @_safe
    def _conversation(self, event: Any) -> None:
        item_type = getattr(event.item, "type", None)
        if item_type not in COST["trace"]["conversationItemTypes"]:
            item_type = "unknown"
        role = getattr(event.item, "role", None)
        role = getattr(role, "value", role)
        if role not in COST["trace"]["conversationRoles"]:
            role = None
        interrupted = getattr(event.item, "interrupted", None)
        self.emit(
            "conversation_observed",
            itemId=getattr(event.item, "id", None),
            itemType=item_type,
            role=role,
            interrupted=interrupted if type(interrupted) is bool else None,
        )
        # SDK e2e_latency ends at worker output playback start; it does not
        # observe remote browser buffering or audibility. Export no message text.
        metrics = getattr(event.item, "metrics", None)
        value = metrics.get("e2e_latency") if isinstance(metrics, dict) else None
        if (
            role == "assistant"
            and isinstance(value, int | float)
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value >= 0
        ):
            self.emit(
                "latency_observed",
                measurement="worker_student_end_to_reply_start",
                seconds=value,
                itemId=getattr(event.item, "id", None),
                source="livekit_conversation_metrics",
                interrupted=interrupted if type(interrupted) is bool else None,
            )

    @_safe
    def _error(self, event: Any) -> None:
        error = event.error
        cause = getattr(error, "error", None)
        status = getattr(cause, "status_code", None)
        try:
            status = int(HTTPStatus(status)) if type(status) is int else None
        except ValueError:
            status = None
        retryable = getattr(cause, "retryable", None)
        recoverable = getattr(error, "recoverable", None)
        body = getattr(cause, "body", None)
        code = None
        # Bodies and exception messages can contain prompts, URLs and credentials.
        # Never stringify them; only exact known identifiers may cross this boundary.
        if isinstance(body, dict):
            details = body.get("error", body)
            if isinstance(details, dict):
                candidate = details.get("code")
                if (
                    isinstance(candidate, str)
                    and candidate in COST["trace"]["safeProviderErrorCodes"]
                ):
                    code = candidate
        self.emit(
            "provider_error",
            errorType=type(error).__name__,
            recoverable=recoverable if type(recoverable) is bool else None,
            statusCode=status,
            retryable=retryable if type(retryable) is bool else None,
            code=code,
            requestId=None,
            retryAttempts=None,
            estimateUsd=None,
        )

    @_safe
    def _cumulative(self, event: Any) -> None:
        rows = []
        for item in getattr(event.usage, "model_usage", ()):
            fields = (
                "type",
                "provider",
                "model",
                "input_tokens",
                "input_cached_tokens",
                "output_tokens",
                "audio_duration",
                "characters_count",
            )
            rows.append({field: getattr(item, field, None) for field in fields})
        self.emit("cumulative_usage", modelUsage=rows, additive=False)

    def _write(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("x", encoding="utf-8") as stream:
                while not self._stopping.is_set() or not self._queue.empty():
                    try:
                        row = self._queue.get(timeout=COST["trace"]["flushTimeoutSeconds"])
                    except queue.Empty:
                        continue
                    if row.get("event") == "_wake":
                        continue
                    stream.write(json.dumps(row, allow_nan=False) + "\n")
                    stream.flush()
                stream.write(
                    json.dumps(
                        dict(
                            schemaVersion=1,
                            traceId=self.trace_id,
                            sessionId=self.session_id,
                            event="trace_closed",
                            observedAt=time.time(),
                            elapsedSeconds=time.monotonic() - self._started,
                            droppedEvents=self.dropped_events,
                            duplicateEvents=self.duplicate_events,
                            writeErrors=self.write_errors,
                            observationErrors=self.observation_errors,
                        )
                    )
                    + "\n"
                )
        except Exception:
            self.write_errors += 1

    async def close(self) -> None:
        self._stopping.set()
        try:
            self._queue.put_nowait({"event": "_wake"})
        except queue.Full:
            pass
        try:
            await asyncio.to_thread(self._writer.join, COST["trace"]["flushTimeoutSeconds"])
        except Exception:
            self.write_errors += 1
