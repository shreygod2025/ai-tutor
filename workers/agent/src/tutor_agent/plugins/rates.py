"""Which tariff applies to which provider. ``usage.py`` prices; this module names.

The vendor-keyed rows of ``LIMITS.cost`` (``modelRates``, ``speechRates``, ``calculator``)
are read here and nowhere outside ``plugins/``: ``publish.py`` and ``cost_trace.py`` ask
this module for a rate and never name a vendor themselves.
"""

from __future__ import annotations

from typing import Any

from tutor_agent.config import PROVIDERS
from tutor_agent.limits import COST, ENUMS

#: The OpenAI plugin reports its ``provider`` as the API host it was pointed at, so an
#: OpenAI-compatible vendor arrives here as a hostname.
LLM_HOST_PROVIDERS = {"api.deepseek.com": "deepseek", "api.anthropic.com": "anthropic"}

#: The voice a speech row is priced as when the caller names none: the configured one.
DEFAULT_TTS_IDENTITY = (PROVIDERS["speechOut"]["provider"], PROVIDERS["speechOut"]["model"])

#: The model a speech-to-text usage row is reported as. Sarvam's realtime socket and
#: its batch endpoint bill the same per-second tariff.
STT_IDENTITY = ("sarvam", "saaras:v3")

#: ``(provider, model, meter)`` identities whose usage is priced from
#: ``LIMITS.cost.calculator`` (Sarvam's published tariffs).
SPEECH_IDENTITIES = frozenset(
    {
        (*STT_IDENTITY, "stt"),
        ("sarvam", PROVIDERS["speechIn"]["realtimeModel"], "stt"),
        ("sarvam", PROVIDERS["speechIn"]["batchModel"], "stt"),
        ("sarvam", "bulbul:v3", "tts"),
    }
)

#: Where the speech-to-text tariff in ``LIMITS.cost.calculator`` is published.
STT_RATE_SOURCE = "https://docs.sarvam.ai/api/getting-started/pricing"

#: How a trace reads a model's ``completion_tokens``: as the provider reports them; the
#: model rate's ``outputIncludesThinking`` says whether reasoning tokens are inside.
OUTPUT_TOKEN_SEMANTICS = "completion_tokens as reported by the provider; see outputIncludesThinking"


def provider_name(value: str, *, meter: str = "llm") -> str:
    lowered = value.casefold()
    if meter == "llm" and lowered in LLM_HOST_PROVIDERS:
        return LLM_HOST_PROVIDERS[lowered]
    return lowered


def tts_rate(provider: str, model: str) -> tuple[dict[str, Any] | None, float | None]:
    """``(rate snapshot, USD per character)`` for a voice; ``(None, None)`` when unpriced."""
    from tutor_agent.publish import CHARACTERS_PER_TTS_UNIT

    calculator = COST["calculator"]
    rate = next(
        (
            dict(row)
            for row in COST.get("speechRates", [])
            if row["provider"] == provider and row["model"] == model
        ),
        None,
    )
    per_character = None
    if (provider, model, "tts") in SPEECH_IDENTITIES:
        rate = dict(calculator)
        per_character = (
            calculator["sarvamInrPerTenThousandCharacters"]
            / CHARACTERS_PER_TTS_UNIT
            / calculator["defaultInrPerUsd"]
        )
    elif rate is not None:
        per_character = rate["pricePerMillionCharacters"] / COST["tokensPerMillion"]
        if rate["currency"] == "INR":
            rate["inrPerUsd"] = calculator["defaultInrPerUsd"]
            per_character /= rate["inrPerUsd"]
        elif rate["currency"] != "USD":
            rate = None
    return rate, per_character


def stt_rate_snapshot() -> dict[str, Any]:
    """The speech-to-text tariff a trace records beside a priced STT metric."""
    return {**COST["calculator"], "source": STT_RATE_SOURCE}


def stt_row(seconds: Any) -> dict[str, Any]:
    """The speech-recognition usage row for ``seconds`` of metered audio."""
    from tutor_agent.publish import SECONDS_PER_HOUR

    rates = COST["calculator"]
    return {
        "meter": "stt",
        "provider": STT_IDENTITY[0],
        "model": STT_IDENTITY[1],
        "units": seconds,
        "unitType": "seconds",
        "meteredUsd": seconds
        / SECONDS_PER_HOUR
        * rates["sarvamInrPerAudioHour"]
        / rates["defaultInrPerUsd"],
        "pricingStatus": ENUMS["pricingStatus"][0],
    }


def llm_fallback_usd(input_tokens: Any, output_tokens: Any) -> float | None:
    """The configured model's tariff over raw token counts, for a cost publish that
    carries no priced rows of its own; ``None`` when that model has no rate."""
    llm = PROVIDERS["llm"]
    rate = next(
        (
            row
            for row in COST["modelRates"]
            if row["provider"] == llm["provider"] and row["model"] == llm["model"]
        ),
        None,
    )
    if rate is None:
        return None
    return (
        input_tokens * rate["inputUsdPerMillionTokens"]
        + output_tokens * rate["outputUsdPerMillionTokens"]
    ) / COST["tokensPerMillion"]


__all__ = [
    "DEFAULT_TTS_IDENTITY",
    "LLM_HOST_PROVIDERS",
    "OUTPUT_TOKEN_SEMANTICS",
    "SPEECH_IDENTITIES",
    "STT_IDENTITY",
    "STT_RATE_SOURCE",
    "llm_fallback_usd",
    "provider_name",
    "stt_rate_snapshot",
    "stt_row",
    "tts_rate",
]
