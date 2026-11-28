"""Provider arithmetic and latency labels; no paid requests."""

import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from tutor_agent.cost_trace import metric_record
from tutor_agent.limits import COST
from tutor_agent.plugins.rates import DEFAULT_TTS_IDENTITY
from tutor_agent.usage import speech_rows


def sarvam_usd_per_character() -> float:
    from tutor_agent.publish import CHARACTERS_PER_TTS_UNIT

    calculator = COST["calculator"]
    return (
        calculator["sarvamInrPerTenThousandCharacters"]
        / CHARACTERS_PER_TTS_UNIT
        / calculator["defaultInrPerUsd"]
    )


def tts(provider, model, **fields):
    return NS(
        type="tts_metrics",
        metadata=NS(model_provider=provider, model_name=model),
        characters_count=1000,
        request_id="tts1",
        timestamp=10,
        ttfb=0.3,
        audio_duration=2,
        cancelled=False,
        **fields,
    )


def test_sarvam_durable_and_diagnostic_cost_match_actual_provider():
    row = speech_rows(
        {"stt_seconds": 2, "tts_characters": 1000}, tts_provider="sarvam", tts_model="bulbul:v3"
    )[1]
    assert row["provider"] == "sarvam"
    assert row["meteredUsd"] == pytest.approx(1000 * sarvam_usd_per_character())
    diagnostic = metric_record(tts("sarvam", "bulbul:v3"))
    assert diagnostic["provider"] == "sarvam"
    assert diagnostic["estimateUsd"] == row["meteredUsd"]
    assert metric_record(tts("Sarvam", "bulbul:v3"))["provider"] == "sarvam"


def test_rumik_advertised_rate_preserves_billing_uncertainty():
    row = metric_record(tts("rumik", "mulberry"))
    assert row["estimateUsd"] is not None
    assert row["pricingStatus"] == "billing_unit_uncertain"
    assert "billing_unit" in row["unknownCounters"]
    assert row["rateSnapshot"]["currency"] == "INR"
    assert row["rateSnapshot"]["pricePerMillionCharacters"] == 500


def test_durable_speech_rows_use_the_session_record_pricing_contract():
    stt, priced = speech_rows(
        {"stt_seconds": 60, "tts_characters": 1000},
        tts_provider="sarvam",
        tts_model="bulbul:v3",
    )
    assert stt["pricingStatus"] == "priced"
    assert priced["pricingStatus"] == "priced"
    assert priced["meteredUsd"] == pytest.approx(1000 * sarvam_usd_per_character())

    # The configured voice is what a row with no identity is priced as.
    assert DEFAULT_TTS_IDENTITY == ("rumik", "mulberry")
    unpriced = speech_rows({"tts_characters": 1000})[1]
    assert (unpriced["provider"], unpriced["model"]) == DEFAULT_TTS_IDENTITY
    assert unpriced["pricingStatus"] == "unpriced"
    assert unpriced["meteredUsd"] is None
    assert "billing_unit" in unpriced["unknownCounters"]


def test_unknown_or_missing_tts_usage_cannot_price_as_sarvam():
    row = speech_rows({"tts_characters": 1000}, tts_provider="unknown", tts_model="x")[1]
    assert row["meteredUsd"] is None
    missing = speech_rows({}, tts_provider="sarvam", tts_model="bulbul:v3")[1]
    assert missing["meteredUsd"] is None


def test_eou_is_latency_not_billable_usage():
    eou = metric_record(
        NS(
            type="eou_metrics",
            timestamp=5,
            speech_id="s1",
            end_of_utterance_delay=0.4,
            transcription_delay=0.2,
            on_user_turn_completed_delay=0.1,
        )
    )
    assert eou["event"] == "latency_metric"
    assert eou["estimateUsd"] is None
    assert eou["counters"]["end_of_utterance_delay"] == pytest.approx(0.4)


def test_session_cost_publishes_selected_tts_rate():
    from tutor_agent.publish import EnvelopePublisher

    publisher = EnvelopePublisher(NS(), "00000000-0000-4000-8000-000000000001")
    asyncio.run(
        publisher.publish_session_cost(
            stt_seconds=0,
            tts_characters=1000,
            llm_input_tokens=0,
            llm_output_tokens=0,
            tts_provider="sarvam",
            tts_model="bulbul:v3",
        )
    )
    assert publisher.last_session_cost.tts_usd == pytest.approx(1000 * sarvam_usd_per_character())
    assert publisher.last_session_cost.model_dump(by_alias=True)["pricingComplete"] is True


def test_cancelled_tts_is_not_a_successful_latency_sample():
    metric = tts("rumik", "mulberry")
    metric.cancelled = True
    row = metric_record(metric)
    assert row["counters"]["cancelled"] is True
    assert "cancelled_attempt_billable_usage" in row["unknownCounters"]


def test_trace_exports_real_sdk_eou_and_latency_observations(tmp_path):
    from livekit.agents.metrics import EOUMetrics

    from tutor_agent.cost_trace import CostTrace

    async def capture():
        trace = CostTrace(tmp_path, "session")
        trace.metric(
            EOUMetrics(
                timestamp=10,
                end_of_utterance_delay=0.3,
                transcription_delay=0.1,
                on_user_turn_completed_delay=0.05,
                speech_id="s1",
            )
        )
        trace.emit(
            "latency_observed",
            measurement="student_end_to_first_audio",
            seconds=1.7,
            speechId="s1",
            source="test",
        )
        await trace.close()
        return trace.path

    rows = [json.loads(line) for line in asyncio.run(capture()).read_text().splitlines()]
    eou = [row for row in rows if row.get("event") == "latency_metric"]
    assert len(eou) == 1
    assert eou[0]["counters"]["end_of_utterance_delay"] == pytest.approx(0.3)
    observed = [row for row in rows if row.get("event") == "latency_observed"]
    assert len(observed) == 1 and observed[0]["seconds"] == pytest.approx(1.7)
    assert rows[-1]["event"] == "trace_closed"


def test_worker_reply_latency_is_payload_free(tmp_path):
    from tutor_agent.cost_trace import CostTrace

    async def capture():
        trace = CostTrace(tmp_path, "session")
        for role, value in [
            ("assistant", 1.2), ("user", 8), ("assistant", float("nan")), ("assistant", -1)
        ]:
            trace._conversation(NS(item=NS(type="message", role=role, id="m", interrupted=False,
                metrics={"e2e_latency": value}, content=["PRIVATE TEXT"])))
        await trace.close()
        return trace.path

    raw = asyncio.run(capture()).read_text()
    assert "PRIVATE TEXT" not in raw
    rows = [json.loads(line) for line in raw.splitlines()]
    replies = [
        row for row in rows if row.get("measurement") == "worker_student_end_to_reply_start"
    ]
    assert [row["seconds"] for row in replies] == [pytest.approx(1.2)]


def test_rumik_live_cost_is_explicitly_provisional():
    from tutor_agent.publish import EnvelopePublisher

    publisher = EnvelopePublisher(NS(), "00000000-0000-4000-8000-000000000001")
    asyncio.run(publisher.publish_session_cost(stt_seconds=0, tts_characters=1000,
        llm_input_tokens=0, llm_output_tokens=0, tts_provider="rumik", tts_model="mulberry"))
    assert publisher.last_session_cost.tts_usd > 0
    assert publisher.last_session_cost.model_dump(by_alias=True)["pricingComplete"] is False
    # No identity given: the configured voice, priced the same way.
    asyncio.run(publisher.publish_session_cost(
        stt_seconds=0, tts_characters=1000, llm_input_tokens=0, llm_output_tokens=0,
    ))
    assert publisher.last_session_cost.model_dump(by_alias=True)["pricingComplete"] is False


def test_session_cost_falls_back_to_the_configured_model_rate_through_rates():
    from tutor_agent.plugins.rates import llm_fallback_usd
    from tutor_agent.publish import EnvelopePublisher

    publisher = EnvelopePublisher(NS(), "00000000-0000-4000-8000-000000000001")
    asyncio.run(publisher.publish_session_cost(
        stt_seconds=60, tts_characters=0, llm_input_tokens=1000, llm_output_tokens=100,
        tts_provider="sarvam", tts_model="bulbul:v3",
    ))
    cost = publisher.last_session_cost
    assert cost.llm_usd == pytest.approx(llm_fallback_usd(1000, 100))
    assert cost.llm_usd > 0
    assert cost.stt_usd == pytest.approx(speech_rows({"stt_seconds": 60})[0]["meteredUsd"])
    asyncio.run(publisher.publish_session_cost(
        stt_seconds=0, tts_characters=0, llm_input_tokens=1000, llm_output_tokens=100,
        llm_metered_usd=0.5, tts_provider="sarvam", tts_model="bulbul:v3",
    ))
    assert publisher.last_session_cost.llm_usd == pytest.approx(0.5)
