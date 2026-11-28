"""Speech in, the model and speech out are built from ``LIMITS.session.providers``."""

from dataclasses import replace

import pytest

from tutor_agent.config import PROVIDERS, get_settings
from tutor_agent.limits import ENUMS, SESSION

LLM = PROVIDERS["llm"]
SPEECH_IN = PROVIDERS["speechIn"]
SPEECH_OUT = PROVIDERS["speechOut"]


def test_the_model_runs_through_the_openai_plugin_at_its_endpoint_with_thinking_off(monkeypatch):
    from types import SimpleNamespace

    from livekit.plugins import openai

    from tutor_agent.plugins.llm_selection import build_llm_chain, default_provider, provider_models
    from tutor_agent.usage import model_rate

    built: list[dict] = []
    monkeypatch.setattr(
        openai, "LLM", lambda **kwargs: built.append(kwargs) or SimpleNamespace(**kwargs)
    )
    settings = replace(
        get_settings(), deepseek_api_key="offline",
        deepseek_model=LLM["model"], deepseek_thinking=LLM["thinking"],
    )
    provider = default_provider()
    assert provider == LLM["provider"] == ENUMS["llmProvider"][0]
    model = build_llm_chain(settings, provider)
    assert built == [
        {
            "model": LLM["model"],
            "api_key": "offline",
            "base_url": LLM["baseUrl"],
            "max_completion_tokens": SESSION["llm"]["maxOutputTokens"],
            "extra_body": {"thinking": {"type": LLM["thinking"]}},
        }
    ]
    assert LLM["thinking"] == "disabled"
    assert model_rate(provider, model.model) is not None
    assert model_rate("api.deepseek.com", model.model) is not None
    assert provider_models(settings, provider) == [LLM["model"]]
    assert (
        build_llm_chain(replace(settings, deepseek_thinking="enabled"), provider)
        .extra_body["thinking"]["type"] == "enabled"
    )
    with pytest.raises(ValueError, match="DEEPSEEK_API_KEY"):
        build_llm_chain(replace(settings, deepseek_api_key=""), provider)
    with pytest.raises(ValueError, match="DEEPSEEK_THINKING"):
        replace(get_settings(), deepseek_thinking="low").validate_runtime()
    with pytest.raises(ValueError, match="no model adapter"):
        build_llm_chain(settings, "mock")
    with pytest.raises(ValueError, match="no model adapter"):
        provider_models(settings, "mock")


def test_model_usage_is_priced_from_its_api_host():
    from types import SimpleNamespace as NS

    from tutor_agent.cost_trace import metric_record
    from tutor_agent.usage import price_llm, usage_rows

    rows = [price_llm(row) for row in usage_rows(NS(model_usage=[NS(
        type="llm_usage", provider="api.deepseek.com", model=LLM["model"],
        input_tokens=3000, input_cached_tokens=2000, output_tokens=100,
    )]))]
    assert rows[0]["provider"] == LLM["provider"]
    assert rows[0]["pricingStatus"] == "priced"
    # 1000 uncached at $0.3/M + 2000 cached at $0.006/M + 100 out at $1.2/M
    assert rows[0]["meteredUsd"] == pytest.approx(0.000432)
    diagnostic = metric_record(NS(
        type="llm_metrics",
        metadata=NS(model_provider="api.deepseek.com", model_name=LLM["model"]),
        prompt_tokens=3000, prompt_cached_tokens=2000, completion_tokens=100,
        cache_creation_tokens=0, cancelled=False,
    ))
    assert diagnostic["provider"] == LLM["provider"]
    assert diagnostic["estimateUsd"] == pytest.approx(rows[0]["meteredUsd"])


def test_the_session_voice_is_the_configured_one_with_its_own_credential_check():
    from tutor_agent.plugins.tts_selection import (
        billing_identity,
        configured_voice,
        reports_sentence_timings,
    )

    settings = replace(
        get_settings(), rumik_api_key="", sarvam_api_key="stt", deepseek_api_key="llm",
        anthropic_api_key="prepare",
    )
    assert settings.missing_provider_keys() == ["RUMIK_API_KEY"]
    assert not replace(settings, rumik_api_key="present").missing_provider_keys()
    assert billing_identity(settings) == (SPEECH_OUT["provider"], SPEECH_OUT["model"])
    assert billing_identity(settings) == ("rumik", "mulberry")
    assert configured_voice(settings, "en") == settings.rumik_tts_speaker == SPEECH_OUT["speaker"]
    # Rumik returns no word timestamps; the session's Rumik stream measures each sentence's
    # place in the audio, and the captions are paced by those times.
    assert reports_sentence_timings(settings) is True


@pytest.mark.parametrize("speaker", ENUMS["rumikVoice"])
def test_launch_voice_reaches_rumik_adapter_and_survives_language_change(speaker):
    from types import SimpleNamespace

    from tutor_agent.launch import Preferences
    from tutor_agent.plugins.preferences import (
        apply_preferences,
        resolve_preferences,
        session_voice,
    )
    from tutor_agent.plugins.tts_selection import (
        build_session_tts,
        live_tts,
        sync_session_language,
    )

    settings = replace(get_settings(), rumik_api_key="offline")
    launch_prefs = Preferences(llm_provider=LLM["provider"], rumik_voice=speaker)
    handoff = SimpleNamespace(launch=SimpleNamespace(preferences=launch_prefs))
    prefs = resolve_preferences(settings, handoff)
    assert prefs.provider == LLM["provider"] and prefs.rumik_voice == speaker
    # A launch without preferences takes the configured model and speaker.
    without = resolve_preferences(settings, None)
    assert without.provider == LLM["provider"] and without.rumik_voice is None
    chosen = apply_preferences(settings, prefs)
    assert session_voice(chosen, prefs) == speaker
    engine = build_session_tts(chosen, locale="en")
    assert engine._opts.speaker == speaker
    assert engine.provider == SPEECH_OUT["provider"] and engine.model == SPEECH_OUT["model"]
    sync_session_language(engine, chosen, "hi")
    assert engine._opts.speaker == speaker
    configured = live_tts(apply_preferences(settings, without), locale="en")
    assert configured._opts.speaker == SPEECH_OUT["speaker"]
    assert settings.rumik_tts_speaker == SPEECH_OUT["speaker"]


def test_invalid_model_or_rumik_voice_rejected_in_launch_and_adapter():
    from tutor_agent.launch import Preferences
    from tutor_agent.plugins.rumik_tts import TTS

    with pytest.raises(ValueError, match="Rumik voice"):
        Preferences(llm_provider=LLM["provider"], rumik_voice="unknown")
    with pytest.raises(ValueError, match="llm provider"):
        Preferences(llm_provider="mock")
    with pytest.raises(ValueError, match="Rumik voice"):
        TTS(api_key="offline", speaker="unknown")
    # A launch that still carries a Sarvam voice parses: the field is ignored, not refused.
    stale = Preferences.model_validate({"llmProvider": LLM["provider"], "voice": "shruti"})
    assert stale.rumik_voice is None and not hasattr(stale, "voice")


def test_vad_gated_stt_sends_segments_to_batch_sarvam_and_returns_the_vad(monkeypatch):
    from types import SimpleNamespace

    from livekit.agents import stt as lk_stt

    from tutor_agent.plugins import tts_selection

    built: list[dict] = []

    class _Batch(lk_stt.STT):
        def __init__(self, **kwargs):
            built.append(kwargs)
            super().__init__(
                capabilities=lk_stt.STTCapabilities(streaming=False, interim_results=False)
            )

        async def _recognize_impl(self, buffer, *, language=None, conn_options=None):
            raise NotImplementedError

    class _Realtime(lk_stt.STT):
        def __init__(self, **kwargs):
            self.realtime = kwargs
            super().__init__(
                capabilities=lk_stt.STTCapabilities(streaming=True, interim_results=True)
            )

        async def _recognize_impl(self, buffer, *, language=None, conn_options=None):
            raise NotImplementedError

    fake_vad = object()
    monkeypatch.setattr(tts_selection, "load_vad", lambda: fake_vad)
    sarvam = SimpleNamespace(STT=_Batch, STTRealtime=_Realtime)
    settings = replace(
        get_settings(), stt_gating="vad", sarvam_api_key="offline", sarvam_stt_language="auto"
    )

    gated, vad = tts_selection.build_session_stt(settings, sarvam=sarvam)
    assert isinstance(gated, lk_stt.StreamAdapter) and vad is fake_vad
    assert built[0]["model"] == SPEECH_IN["batchModel"]
    assert built[0]["api_key"] == "offline"
    assert built[0]["language"] == "unknown"  # batch auto-detect spelling, not "auto"
    assert built[0]["sample_rate"] == SESSION["sarvam"]["sttSampleRateHz"]

    streamed, none = tts_selection.build_session_stt(
        replace(settings, stt_gating="stream"), sarvam=sarvam
    )
    # The realtime socket is open only while the learner's audio reaches it.
    from tutor_agent.plugins.realtime_stt import ReopeningSTT

    assert none is None and isinstance(streamed, ReopeningSTT)
    assert streamed.quiet_s == SESSION["sarvam"]["sttQuietCloseSeconds"]
    assert streamed.capabilities.interim_results
    realtime = streamed.wrapped_stt.realtime
    assert realtime["endpointing"] == "vad" and realtime["api_key"] == "offline"
    with pytest.raises(ValueError, match="STT_GATING"):
        replace(settings, stt_gating="off").validate_runtime()


def test_the_voice_detector_listens_with_the_limits_thresholds(monkeypatch):
    """Silero calls a frame speech at ``vadActivationThreshold`` (and holds an utterance down
    to its own 0.15 below it), with the recogniser's speech, silence and padding times."""
    from livekit.plugins import silero

    from tutor_agent.plugins import tts_selection

    loaded: dict = {}
    monkeypatch.setattr(tts_selection, "_VAD", None)
    monkeypatch.setattr(silero.VAD, "load", staticmethod(lambda **kw: loaded.update(kw) or kw))

    tts_selection.load_vad()
    sarvam = SESSION["sarvam"]
    assert loaded["activation_threshold"] == sarvam["vadActivationThreshold"]
    assert 0.5 < sarvam["vadActivationThreshold"] < 1  # above Silero's own default
    assert "deactivation_threshold" not in loaded
    assert loaded["min_speech_duration"] == sarvam["sttMinSpeechSeconds"]
    assert loaded["min_silence_duration"] == sarvam["sttMinSilenceSeconds"]
    assert loaded["sample_rate"] == sarvam["sttSampleRateHz"]


def test_turn_detection_defaults_to_the_lessons_own_detector():
    from tutor_agent.livekit_session import build_turn_detection

    base = replace(get_settings(), turn_detection_mode="auto")
    for gating in ("vad", "stream"):
        chosen = build_turn_detection(replace(base, stt_gating=gating))
        assert type(chosen).__name__ == "LessonTurnDetector"
    assert build_turn_detection(replace(base, turn_detection_mode="stt")) == "stt"
    opted_in = build_turn_detection(replace(base, turn_detection_mode="model"))
    assert type(opted_in).__name__ in ("MultilingualModel", "LessonTurnDetector")
