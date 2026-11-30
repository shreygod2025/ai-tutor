"""The lesson's language model, built through LiveKit's ``LLM`` interface.

The session asks this module for a model by ``LIMITS.enums.llmProvider`` member and
never constructs a vendor client itself. ``LIMITS.session.providers.llm`` names the
provider and the model; DeepSeek is reached through LiveKit's OpenAI-compatible plugin
pointed at its endpoint.
"""

from __future__ import annotations

from typing import Any

from tutor_agent.config import PROVIDERS, Settings
from tutor_agent.limits import ENUMS, SESSION

#: ``LIMITS.enums.llmProvider`` members, bound by name.
LLM_PROVIDERS: tuple[str, ...] = tuple(ENUMS["llmProvider"])

#: ``LIMITS.session.providers.llm``: the configured provider, model, endpoint and thinking.
LLM = PROVIDERS["llm"]


def _provider(name: str) -> str:
    if name not in LLM_PROVIDERS:
        raise KeyError(f"{name!r} is not a member of LIMITS.enums.llmProvider")
    return name


PROVIDER_DEEPSEEK = _provider("deepseek")
PROVIDER_ANTHROPIC = _provider("anthropic")

#: The beta that lets a Claude request name its fallback models (``fallbacks``): a request
#: a safety classifier declines is run again by the API on the fallback model.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def default_provider() -> str:
    """The configured provider (``LIMITS.session.providers.llm.provider``), a member of
    ``LIMITS.enums.llmProvider``."""
    return _provider(LLM["provider"])


def provider_models(settings: Settings, provider: str) -> list[str]:
    """Every model ``build_llm_chain`` may bill for ``provider``, primary first.

    The cost reservation and the approved-rate check both walk this list, so a
    provider added to ``build_llm_chain`` without a branch here is caught by the
    rate check before the first paid call.
    """
    if getattr(settings, "groq_api_key", ""):
        return [getattr(settings, "groq_model", "llama-3.3-70b-versatile")]
    if getattr(settings, "gemini_api_key", "") and not getattr(settings, "deepseek_api_key", ""):
        return [getattr(settings, "gemini_model", "gemini-2.5-flash")]
    if provider == PROVIDER_DEEPSEEK:
        return [settings.deepseek_model]
    if provider == PROVIDER_ANTHROPIC:
        return [settings.anthropic_model]
    raise ValueError(f"no model adapter for the provider {provider!r}")


def build_llm_chain(settings: Settings, provider: str) -> Any:
    """The conversational LLM for ``provider`` (a ``LIMITS.enums.llmProvider`` member).

    ``deepseek`` is the OpenAI plugin pointed at DeepSeek's OpenAI-compatible endpoint,
    with thinking off unless DEEPSEEK_THINKING says otherwise (see ``config.py``).
    ``anthropic`` is Claude through ``plugins/anthropic_llm.py``, the model and settings
    from ``LIMITS.session.providers.llm.alternatives.anthropic``. Request timeouts and
    retries come from ``LIMITS.session.llm`` and are applied by the session's connection
    options.
    """
    # Drop-in Groq support when GROQ_API_KEY is present
    if getattr(settings, "groq_api_key", ""):
        from livekit.plugins import openai

        return openai.LLM(
            model=getattr(settings, "groq_model", "llama-3.3-70b-versatile"),
            api_key=settings.groq_api_key,
            base_url=getattr(settings, "groq_base_url", "https://api.groq.com/openai/v1"),
            max_completion_tokens=min(SESSION["llm"]["maxOutputTokens"], 4096),
        )
    # Drop-in Google Gemini support when GEMINI_API_KEY is present
    if getattr(settings, "gemini_api_key", "") and (not getattr(settings, "deepseek_api_key", "") or provider == "gemini"):
        from livekit.plugins import openai

        return openai.LLM(
            model=getattr(settings, "gemini_model", "gemini-2.5-flash"),
            api_key=settings.gemini_api_key,
            base_url=getattr(settings, "gemini_base_url", "https://generativelanguage.googleapis.com/v1beta/openai/"),
            max_completion_tokens=SESSION["llm"]["maxOutputTokens"],
        )
    if provider == PROVIDER_ANTHROPIC:
        from tutor_agent.plugins.anthropic_llm import TutorAnthropicLLM

        api_key = getattr(settings, "anthropic_api_key", "")
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for the anthropic provider")
        chosen = LLM["alternatives"]["anthropic"]
        return TutorAnthropicLLM(
            model=settings.anthropic_model,
            api_key=api_key,
            workspace_id=getattr(settings, "anthropic_workspace_id", ""),
            max_tokens=int(SESSION["llm"]["maxOutputTokens"]),
            effort=str(chosen["effort"]),
            thinking=str(chosen["thinking"]),
        )
    if provider != PROVIDER_DEEPSEEK:
        raise ValueError(f"no model adapter for the provider {provider!r}")
    from livekit.plugins import openai

    api_key = getattr(settings, "deepseek_api_key", "")
    if not api_key:
        raise ValueError("DEEPSEEK_API_KEY is required for the deepseek provider")
    return openai.LLM(
        model=settings.deepseek_model,
        api_key=api_key,
        base_url=LLM["baseUrl"],
        max_completion_tokens=SESSION["llm"]["maxOutputTokens"],
        extra_body={"thinking": {"type": getattr(settings, "deepseek_thinking", LLM["thinking"])}},
    )


__all__ = [
    "FALLBACK_BETA",
    "LLM",
    "LLM_PROVIDERS",
    "PROVIDER_ANTHROPIC",
    "PROVIDER_DEEPSEEK",
    "build_llm_chain",
    "default_provider",
    "provider_models",
]
