"""Claude in the tutor's seat, through LiveKit's ``LLM`` interface.

LiveKit's stock Anthropic plugin folds every system message into the request's top-level
``system`` block. The lesson sends two: the session's instructions first and the turn card
last, so with the stock plugin the card would come before the whole conversation, and the
cache breakpoint it places on the last system block (the card, new every turn) would cache
nothing that stays the same. This subclass keeps the shape the session has with DeepSeek:
the instructions first and cached, the history with its last turn cached, the card last as
a mid-conversation system message, and thinking off (``between_tools`` on Claude Sonnet 5.5,
which takes no ``disabled``) so the first token comes in about a second. A photo or a page
the learner shares travels with their words as an image block, so the tutor sees it as
well as reading its description. The plugin's own stream does the parsing and the usage
accounting.
"""

from __future__ import annotations

from typing import Any

import anthropic
from livekit.agents import APIConnectOptions, llm
from livekit.agents.llm import ChatContext
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN, NotGivenOr
from livekit.plugins import anthropic as lk_anthropic

#: The host the plugin reports as the provider; ``plugins/rates.py`` maps it to the rate.
ANTHROPIC_HOST = "api.anthropic.com"

_EPHEMERAL: dict[str, Any] = {"type": "ephemeral"}


def tutor_messages(chat_ctx: ChatContext) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(system, messages)`` for the Messages API from the session's chat context.

    The first system message is the request's ``system`` (cached). A later system message
    is the turn card: a mid-conversation ``system`` message after the learner's words, or,
    on a beat chained after the tutor's own turn, a user message, since a system message
    must follow a user turn. The conversation starts with a user turn, and its last turn
    before the card carries a cache breakpoint so the next call reads it from the cache.
    """
    system: list[dict[str, Any]] = []
    turns: list[dict[str, Any]] = []
    for item in chat_ctx.items:
        if getattr(item, "type", "") != "message":
            continue
        text = item.text_content or ""
        images = _image_blocks(item) if item.role == "user" else []
        if not text and not images:
            continue
        if item.role == "system" and not turns:
            system.append({"type": "text", "text": text})
        elif item.role == "system":
            role = "system" if turns[-1]["role"] == "user" else "user"
            turns.append({"role": role, "content": text})
        elif images:
            blocks: list[dict[str, Any]] = [*images]
            if text:
                blocks.append({"type": "text", "text": text})
            turns.append({"role": "user", "content": blocks})
        else:
            turns.append({"role": item.role, "content": text})
    if system:
        system[0] = {**system[0], "cache_control": _EPHEMERAL}
    if not turns or turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": "(The learner has joined the room.)"})
    history = [t for t in turns if t["role"] != "system"]
    if len(history) > 1:
        tail = history[-1] if turns[-1]["role"] == "system" else history[-2]
        if isinstance(tail["content"], str):
            tail["content"] = [{"type": "text", "text": tail["content"]}]
        tail["content"][-1] = {**tail["content"][-1], "cache_control": _EPHEMERAL}
    return system, turns


def _image_blocks(item: Any) -> list[dict[str, Any]]:
    """The Messages API image blocks for the ``ImageContent`` parts of a learner's message.

    ``uploads.image_content`` shares a photo as a base64 data URL; anything else (a raw
    frame, a remote URL) is not what the lesson sends and is left out.
    """
    blocks: list[dict[str, Any]] = []
    for part in getattr(item, "content", None) or []:
        image = getattr(part, "image", None)
        if not isinstance(image, str) or not image.startswith("data:"):
            continue
        header, _, data = image.partition(",")
        if not data or ";base64" not in header:
            continue
        mime = getattr(part, "mime_type", None) or header[len("data:"):].split(";", 1)[0]
        blocks.append(
            {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}
        )
    return blocks


class TutorAnthropicLLM(lk_anthropic.LLM):
    """A Claude model behind the lesson's prompts; see the module note."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        workspace_id: str = "",
        max_tokens: int,
        effort: str,
        thinking: str,
    ) -> None:
        headers = {"anthropic-workspace-id": workspace_id} if workspace_id else None
        client = anthropic.AsyncAnthropic(api_key=api_key, default_headers=headers, max_retries=0)
        super().__init__(model=model, api_key=api_key, client=client, max_tokens=max_tokens)
        self._max_tokens = max_tokens
        self._effort = effort
        self._thinking = thinking

    @property
    def provider(self) -> str:
        return ANTHROPIC_HOST

    def chat(
        self,
        *,
        chat_ctx: ChatContext,
        tools: list[Any] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        parallel_tool_calls: NotGivenOr[bool] = NOT_GIVEN,
        tool_choice: NotGivenOr[Any] = NOT_GIVEN,
        response_format: NotGivenOr[Any] = NOT_GIVEN,
        extra_kwargs: NotGivenOr[dict[str, Any]] = NOT_GIVEN,
    ) -> llm.LLMStream:
        # In a LessonEngine session the model holds no tools: code decides every move.
        system, messages = tutor_messages(chat_ctx)

        async def create_anthropic_stream() -> Any:
            return await self._client.messages.create(
                model=self._opts.model,
                max_tokens=self._max_tokens,
                system=system,
                messages=messages,
                thinking={"type": self._thinking},
                output_config={"effort": self._effort},
                stream=True,
            )

        return lk_anthropic.LLMStream(
            self,
            create_anthropic_stream=create_anthropic_stream,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=conn_options,
        )


__all__ = ["ANTHROPIC_HOST", "TutorAnthropicLLM", "tutor_messages"]
