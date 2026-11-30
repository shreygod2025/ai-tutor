"""The model that prepares a lesson: JSON completions from Claude (the configured
preparation model, ``LIMITS.session.providers.prepare``) or from DeepSeek's
OpenAI-compatible endpoint."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

log = logging.getLogger("tutor-agent")

from tutor_agent.config import PREPARE
from tutor_agent.lesson.compiler import (
    COMPILE,
    CallRecord,
    CompileError,
    CompileReport,
    ReplyTruncated,
)
from tutor_agent.plugins.llm_selection import (
    FALLBACK_BETA,
    LLM,
    PROVIDER_ANTHROPIC,
    PROVIDER_DEEPSEEK,
)


def _stage(table: str, stage: str) -> float:
    """A stage's value from ``lesson.compile.<table>`` (``pictureFacts``, ``plan``,
    ``openingWrite``, ``opening``, ``author``, ``review``, ``pictureReview``)."""
    return float(COMPILE[table][stage])


def _cut_off(stage: str, record: CallRecord, limit: int | None = None) -> str:
    """What a reply the provider stopped at the stage's output limit is reported as."""
    limit = int(_stage("maxOutputTokens", stage)) if limit is None else limit
    return f"{record.completion_tokens} tokens written, the {stage} stage's limit is {limit}"


def _deepseek_tokens(stage: str) -> int:
    """A stage's output budget on DeepSeek: the stage's own, held to DeepSeek's ceiling on
    one reply (``session.providers.llm.maxOutputTokens``)."""
    return min(int(_stage("maxOutputTokens", stage)), int(LLM["maxOutputTokens"]))


class CompilerModel:
    """DeepSeek (or any OpenAI-compatible endpoint) in JSON mode, when PREPARE_LLM_PROVIDER
    prepares lessons on it."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        thinking: str = "disabled",
        provider: str = PROVIDER_DEEPSEEK,
    ) -> None:
        from openai import AsyncOpenAI

        #: The ``LIMITS.enums.llmProvider`` member a compile is billed under.
        self.provider = provider
        self.model = model
        #: Reasoning tokens bought nothing measurable for a structured rewrite and doubled
        #: compile time; the tutor runtime disables it for the same reason.
        self.thinking = thinking
        # A call the provider refuses for now (too many at once) is tried again, with the
        # client's own backoff: one refused call must not fail a whole lesson.
        self._client = AsyncOpenAI(
            api_key=api_key, base_url=base_url, max_retries=int(COMPILE["modelRetries"])
        )

    async def __call__(
        self, system: str, messages: list[dict[str, str]], *, stage: str, report: CompileReport
    ) -> dict[str, Any]:
        started = time.monotonic()
        record = CallRecord(stage, 0.0)
        report.calls.append(record)
        try:
            extra_body = None
            is_non_deepseek_openai = any(
                domain in str(self._client.base_url)
                for domain in ("generativelanguage.googleapis.com", "api.groq.com")
            )
            if self.thinking and not is_non_deepseek_openai:
                extra_body = {"thinking": {"type": self.thinking}}
            max_tokens = _deepseek_tokens(stage)
            if "api.groq.com" in str(self._client.base_url):
                # Groq on-demand free tier limits Prompt + max_tokens to 8,000 TPM
                max_tokens = min(max_tokens, 3800)
            response = await asyncio.wait_for(
                self._client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "system", "content": system}, *messages],
                    response_format={"type": "json_object"},
                    temperature=_stage("temperature", stage),
                    max_tokens=max_tokens,
                    extra_body=extra_body,
                ),
                timeout=_stage("timeoutSeconds", stage),
            )
        except BaseException as exc:
            record.ok = False
            record.seconds = time.monotonic() - started
            log.warning(
                "CompilerModel failed: stage=%s model=%s base_url=%s error=%r",
                stage, self.model, str(self._client.base_url), exc
            )
            raise
        record.seconds = time.monotonic() - started
        usage = response.usage
        if usage is not None:
            record.prompt_tokens = int(usage.prompt_tokens or 0)
            record.completion_tokens = int(usage.completion_tokens or 0)
            record.cached_tokens = int(
                getattr(usage, "prompt_cache_hit_tokens", 0)
                or getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0)
                or 0
            )
        choice = response.choices[0]
        content = choice.message.content or "{}"
        messages.append({"role": "assistant", "content": content})
        if choice.finish_reason == "length":
            # The provider stopped at max_tokens: the JSON is cut off, not malformed.
            raise ReplyTruncated(_cut_off(stage, record, _deepseek_tokens(stage)))
        parsed = json.loads(content)
        if not isinstance(parsed, dict):
            raise json.JSONDecodeError("the reply is not a JSON object", content, 0)
        return parsed


class AnthropicCompilerModel:
    """Claude as the lesson's preparation model (``LIMITS.session.providers.prepare``,
    Claude Opus 5.5): the same JSON contract, asked for in the prompt and read out of the
    reply. Thinking is adaptive (Opus 5.5 cannot turn it off) at each stage's effort
    (``lesson.compile.effort``), and the output budget holds the reasoning as well as the
    reply. Claude takes no temperature. The call streams, so a long plan never meets an
    HTTP timeout, and a request a safety classifier declines is run again by the API on
    its default fallback model (``fallbacks``); a reply the whole chain declines refuses
    the call (``ModelDeclined``). Earlier replies are sent back as their text: no thinking
    block is replayed, so no edit of the conversation can invalidate one."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        workspace_id: str = "",
        provider: str = PROVIDER_ANTHROPIC,
        thinking: str = "",
        fallbacks: str = "",
    ) -> None:
        import anthropic

        self.provider = provider
        self.model = model
        self.thinking = thinking or str(PREPARE["thinking"])
        self.fallbacks = fallbacks or str(PREPARE["fallbacks"])
        headers = {"anthropic-workspace-id": workspace_id} if workspace_id else None
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key, default_headers=headers, max_retries=int(COMPILE["modelRetries"])
        )

    async def __call__(
        self, system: str, messages: list[dict[str, str]], *, stage: str, report: CompileReport
    ) -> dict[str, Any]:
        started = time.monotonic()
        record = CallRecord(stage, 0.0)
        report.calls.append(record)
        turns = [{"role": m["role"], "content": m["content"]} for m in messages]
        if not turns or turns[0]["role"] != "user":
            turns.insert(0, {"role": "user", "content": "(Compile the lesson as instructed.)"})
        try:
            response = await asyncio.wait_for(
                self._reply(system, turns, stage), timeout=_stage("timeoutSeconds", stage)
            )
        except BaseException as exc:
            record.ok = False
            record.seconds = time.monotonic() - started
            log.warning(
                "CompilerModel failed: stage=%s model=%s base_url=%s error=%r",
                stage, self.model, str(self._client.base_url), exc
            )
            raise
        record.seconds = time.monotonic() - started
        usage = response.usage
        read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        written = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        record.prompt_tokens = int(usage.input_tokens or 0) + read + written
        record.completion_tokens = int(usage.output_tokens or 0)
        record.cached_tokens = read
        if response.stop_reason == "refusal":
            raise ModelDeclined(f"the {stage} call was declined by the model's safeguards")
        content = "".join(
            block.text for block in response.content if getattr(block, "type", "") == "text"
        )
        messages.append({"role": "assistant", "content": content})
        if response.stop_reason == "max_tokens":
            raise ReplyTruncated(_cut_off(stage, record))
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end <= start:
            raise json.JSONDecodeError("the reply holds no JSON object", content, 0)
        parsed = json.loads(content[start : end + 1])
        if not isinstance(parsed, dict):
            raise json.JSONDecodeError("the reply is not a JSON object", content, 0)
        return parsed

    async def _reply(self, system: str, turns: list[dict[str, Any]], stage: str) -> Any:
        """The stage's whole reply, streamed and gathered. An error the API sends inside the
        stream arrives with the stream's own HTTP 200; it is raised as ``StreamError`` with
        the status its type stands for, so an overloaded API is tried again and a refused
        request is not."""
        import anthropic

        try:
            async with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=int(_stage("maxOutputTokens", stage)),
                system=[
                    {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
                ],
                messages=turns,
                thinking={"type": self.thinking},
                output_config={"effort": str(COMPILE["effort"][stage])},
                betas=[FALLBACK_BETA],
                fallbacks=self.fallbacks,
            ) as stream:
                return await stream.get_final_message()
        except anthropic.APIStatusError as error:
            if error.status_code != HTTP_OK:
                raise
            raise StreamError(_stream_error_kind(error)) from error


#: The status of a stream that opened: an error inside it says what went wrong by its type.
HTTP_OK = 200
#: The HTTP status each kind of error an API stream can carry stands for. A kind not listed
#: is a request the API refused, which no retry changes.
_STREAM_ERROR_STATUS = {
    "overloaded_error": 529,
    "api_error": 500,
    "rate_limit_error": 429,
    "timeout_error": 408,
}
_REFUSED_STATUS = 400


def _stream_error_kind(error: Any) -> str:
    """The ``error.type`` an API stream's error event carries ("" when it carries none)."""
    body = getattr(error, "body", None)
    inner = body.get("error") if isinstance(body, dict) else None
    kind = inner.get("type") if isinstance(inner, dict) else None
    return kind if isinstance(kind, str) else ""


class StreamError(RuntimeError):
    """An error the API sent inside a stream that had opened with HTTP 200: its
    ``status_code`` is the one its type stands for (``_STREAM_ERROR_STATUS``), so the
    compile tries an overloaded or failing API again and stops at a refused request (an
    invalid request, a credit balance too low) at once. Never the API's message, which can
    carry what it was sent."""

    def __init__(self, kind: str) -> None:
        super().__init__(f"the model's stream ended with {kind or 'an error'}")
        self.kind = kind
        self.status_code = _STREAM_ERROR_STATUS.get(kind, _REFUSED_STATUS)


class ModelDeclined(RuntimeError):
    """The model's safeguards declined the request, and every fallback model did too.
    Trying the same request again cannot change that."""


def build_compiler_model(settings: Any, provider: str | None = None) -> Any:
    """The model that prepares lessons, from the worker's settings: the configured
    preparation provider and model (``LIMITS.session.providers.prepare``, overridden by
    PREPARE_LLM_PROVIDER and PREPARE_LLM_MODEL), whatever model a session teaches on.
    ``provider`` overrides the configured one (a lab run). No key is a ``CompileError``."""
    groq_key = getattr(settings, "groq_api_key", "")
    gemini_key = getattr(settings, "gemini_api_key", "")
    anthropic_key = getattr(settings, "anthropic_api_key", "")
    deepseek_key = getattr(settings, "deepseek_api_key", "")

    log.info(
        "build_compiler_model: groq=%s gemini=%s anthropic=%s deepseek=%s provider_override=%s",
        bool(groq_key), bool(gemini_key), bool(anthropic_key), bool(deepseek_key), provider
    )

    # 1. Google Gemini: Preferred compiler (1M token context window, handles entire PDFs & plans without token size limits)
    if gemini_key and (provider == "gemini" or not provider or provider == "anthropic"):
        return CompilerModel(
            api_key=gemini_key,
            base_url=getattr(settings, "gemini_base_url", "https://generativelanguage.googleapis.com/v1beta/openai/"),
            model=getattr(settings, "gemini_model", "gemini-2.5-flash"),
            thinking="disabled",
            provider="gemini",
        )

    # 2. Groq: Alternative compiler
    if groq_key:
        return CompilerModel(
            api_key=groq_key,
            base_url=getattr(settings, "groq_base_url", "https://api.groq.com/openai/v1"),
            model=getattr(settings, "groq_model", "openai/gpt-oss-120b"),
            thinking="disabled",
            provider="groq",
        )

    provider = provider or getattr(settings, "prepare_provider", "") or str(PREPARE["provider"])
    if provider == PROVIDER_ANTHROPIC:
        api_key = getattr(settings, "anthropic_api_key", "")
        if not api_key:
            raise CompileError("ANTHROPIC_API_KEY is required to prepare a lesson with Claude")
        return AnthropicCompilerModel(
            api_key=api_key,
            workspace_id=getattr(settings, "anthropic_workspace_id", ""),
            model=getattr(settings, "prepare_model", "") or str(PREPARE["model"]),
        )
    api_key = getattr(settings, "deepseek_api_key", "")
    if not api_key:
        raise CompileError("DEEPSEEK_API_KEY is required to compile a lesson")
    return CompilerModel(
        api_key=api_key,
        base_url=LLM["baseUrl"],
        model=getattr(settings, "deepseek_model", "") or LLM["model"],
        thinking=getattr(settings, "deepseek_thinking", "") or LLM["thinking"],
    )


__all__ = [
    "AnthropicCompilerModel",
    "CompilerModel",
    "ModelDeclined",
    "StreamError",
    "build_compiler_model",
]
