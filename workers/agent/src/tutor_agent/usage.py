"""Model-specific usage accounting from reported provider counters, including cached input."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from tutor_agent.limits import COST, ENUMS
from tutor_agent.plugins.rates import DEFAULT_TTS_IDENTITY, provider_name, stt_row, tts_rate

PRICED_STATUS, UNPRICED_STATUS = ENUMS["pricingStatus"]


def model_rate(provider: str, model: str) -> dict[str, Any] | None:
    return next(
        (
            rate
            for rate in COST["modelRates"]
            if rate["provider"] == provider_name(provider) and rate["model"] == model
        ),
        None,
    )


def price_tts(characters: Any, provider: str, model: str) -> dict[str, Any]:
    """Configured character estimate; uncertain billing units never become priced facts."""
    provider = provider_name(provider, meter="tts")
    rate, per_character = tts_rate(provider, model)
    valid = (
        isinstance(characters, int | float)
        and not isinstance(characters, bool)
        and math.isfinite(characters)
        and characters >= 0
    )
    uncertain = bool(rate and rate.get("billingUnitUncertain"))
    status = (
        "missing_usage"
        if not valid
        else "unpriced"
        if rate is None
        else "billing_unit_uncertain"
        if uncertain
        else "estimated"
    )
    return dict(
        meter="tts",
        provider=provider,
        model=model,
        units=characters if valid else None,
        unitType="characters",
        meteredUsd=characters * per_character if valid and rate else None,
        pricingStatus=status,
        rateVersion=COST["rateVersion"],
        rateSnapshot=rate,
        unknownCounters=["billing_unit"] if uncertain else [],
    )


def speech_rows(
    totals: dict[str, Any],
    *,
    tts_provider: str = DEFAULT_TTS_IDENTITY[0],
    tts_model: str = DEFAULT_TTS_IDENTITY[1],
    settings: Any = None,
) -> list[dict[str, Any]]:
    """``settings`` resolves the voice identity through ``billing_identity``; explicit
    ``tts_provider`` / ``tts_model`` (the trace's shape) are used as given."""
    if settings is not None:
        from tutor_agent.plugins.tts_selection import billing_identity

        tts_provider, tts_model = billing_identity(settings)

    tts_row = price_tts(totals.get("tts_characters"), tts_provider, tts_model)
    if tts_row["meteredUsd"] is None or tts_row["unknownCounters"]:
        # Diagnostic traces retain the estimated amount and detailed reason, but the
        # authoritative record contract is deliberately binary: a row is either a
        # priced fact or it is unpriced with no durable amount.
        tts_row.update(meteredUsd=None, pricingStatus=UNPRICED_STATUS)
    else:
        tts_row["pricingStatus"] = PRICED_STATUS
    return [stt_row(totals.get("stt_seconds", 0)), tts_row]


def output_reservation(provider: str, models: list[str], *, tokens: int, attempts: int) -> float:
    rates = [model_rate(provider, model) for model in models]
    if not rates or any(rate is None for rate in rates):
        raise ValueError("cannot reserve output budget for an unpriced model")
    return (
        sum(rate["outputUsdPerMillionTokens"] for rate in rates if rate is not None)
        * tokens
        * attempts
        / COST["tokensPerMillion"]
    )


def price_llm(row: dict[str, Any]) -> dict[str, Any]:
    rate = model_rate(row["provider"], row["model"])
    result = {
        **row,
        "meter": "llm",
        "unitType": "tokens",
        "units": row["inputTokens"] + row["outputTokens"],
        "rateVersion": COST["rateVersion"],
        "pricingStatus": "priced" if rate else "unpriced",
        "meteredUsd": None,
    }
    if rate is not None:
        cached = row["cachedInputTokens"]
        if not 0 <= cached <= row["inputTokens"]:
            raise ValueError("cached input must be a subset of total input")
        result["meteredUsd"] = (
            (row["inputTokens"] - cached) * rate["inputUsdPerMillionTokens"]
            + cached * rate["cachedInputUsdPerMillionTokens"]
            + row["outputTokens"] * rate["outputUsdPerMillionTokens"]
        ) / COST["tokensPerMillion"]
    return result


def usage_rows(usage: Any) -> list[dict[str, Any]]:
    rows = []
    for item in getattr(usage, "model_usage", ()) or ():
        if getattr(item, "type", "") != "llm_usage":
            continue
        rows.append(
            {
                "provider": provider_name(str(getattr(item, "provider", "unknown"))),
                "model": str(getattr(item, "model", "unknown")),
                "inputTokens": int(getattr(item, "input_tokens", 0) or 0),
                "cachedInputTokens": int(getattr(item, "input_cached_tokens", 0) or 0),
                "outputTokens": int(getattr(item, "output_tokens", 0) or 0),
            }
        )
    return rows


def merge_rows(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counters: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"inputTokens": 0, "cachedInputTokens": 0, "outputTokens": 0}
    )
    for rows in groups:
        for row in rows:
            totals = counters[(row["provider"], row["model"])]
            for key in totals:
                totals[key] += row[key]
    return [
        {"provider": provider, "model": model, **values}
        for (provider, model), values in sorted(counters.items())
    ]
