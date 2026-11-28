"""Speech in and speech out, built through LiveKit's ``STT`` and ``TTS`` interfaces.

``LIMITS.session.providers`` names both: Sarvam Saaras listens (the realtime socket, open
while the learner's audio reaches it, ``realtime_stt.ReopeningSTT``; or VAD-gated batch
requests) and Rumik Mulberry speaks. The session receives the objects and never constructs a
vendor client itself.
"""

from __future__ import annotations

from typing import Any

from tutor_agent.config import PROVIDERS, Settings
from tutor_agent.limits import SESSION

SPEECH_IN = PROVIDERS["speechIn"]
SPEECH_OUT = PROVIDERS["speechOut"]
GATING = SPEECH_IN["gating"]

_VAD: Any = None


def load_vad() -> Any:
    """One Silero VAD per process (the ONNX load is slow), tuned with the same
    speech/silence/padding limits the Sarvam realtime endpointer uses."""
    global _VAD
    if _VAD is None:
        from livekit.plugins import silero

        limits = SESSION["sarvam"]
        _VAD = silero.VAD.load(
            min_speech_duration=limits["sttMinSpeechSeconds"],
            min_silence_duration=limits["sttMinSilenceSeconds"],
            prefix_padding_duration=limits["sttPrefixPaddingSeconds"],
            # Above Silero's 0.5 default, so a fan or distant voices are not speech.
            activation_threshold=limits["vadActivationThreshold"],
            # The most of one segment's audio Silero keeps, for a VAD-gated batch request
            # (``StreamAdapter`` recognises the segment from it). Past it Silero logs
            # "max_buffered_speech reached" and keeps the segment open but its later audio
            # out of that copy: in gated mode those words never reach the recogniser. On
            # the realtime stream nothing is transcribed from this copy; no word is lost.
            max_buffered_speech=GATING["maxSegmentSeconds"],
            sample_rate=limits["sttSampleRateHz"],
        )
    return _VAD


def build_session_stt(
    settings: Settings, *, sarvam: Any, http_session: Any = None, prompt: str = ""
) -> tuple[Any, Any]:
    """``(stt, vad)`` for the ``AgentSession``. ``prompt`` is the lesson's terminology
    hint (its titles and board words), so exam terms are heard as written.

    ``stream``: Sarvam's realtime socket, interim transcripts, metered for every second of
    the learner's audio it is sent (while the tutor speaks too). Its socket is open only
    while that audio reaches it (``ReopeningSTT``): a
    paused lesson, a muted microphone or a learner not yet joined is a quiet, never a
    recogniser failure. ``vad``: a local Silero VAD segments the mic and each learner
    utterance goes to Sarvam batch STT, so STT is billed for speech seconds only;
    transcripts are final-only, per segment, and the returned VAD must also be handed to
    the session for interruption detection. A ``None`` VAD means the stream is not gated;
    the session still loads its own (``load_vad``) for speech boundaries.
    """
    limits = SESSION["sarvam"]
    http_options = {"http_session": http_session} if http_session is not None else {}
    if getattr(settings, "stt_gating", "stream") != "vad":
        from tutor_agent.plugins.realtime_stt import ReopeningSTT

        realtime = sarvam.STTRealtime(
            language=settings.sarvam_stt_language,
            stream_type=settings.sarvam_stt_stream_type,
            mode=settings.sarvam_stt_mode,
            endpointing="vad",
            encoding="linear16",
            sample_rate=limits["sttSampleRateHz"],
            api_key=settings.sarvam_api_key,
            prompt=prompt or None,
            return_timestamps=True,
            vad_min_speech_ms=int(limits["sttMinSpeechSeconds"] * 1000),
            vad_min_silence_ms=int(limits["sttMinSilenceSeconds"] * 1000),
            vad_prefix_padding_ms=int(limits["sttPrefixPaddingSeconds"] * 1000),
            **http_options,
        )
        return ReopeningSTT(realtime, quiet_s=limits["sttQuietCloseSeconds"]), None
    from livekit.agents import stt as lk_stt

    vad = load_vad()
    # The realtime socket spells auto-detect "auto"; the batch endpoint spells it
    # "unknown" and rejects "auto" outright.
    language = settings.sarvam_stt_language
    if language in ("", "auto"):
        language = "unknown"
    batch = sarvam.STT(
        language=language,
        model=SPEECH_IN["batchModel"],
        mode=settings.sarvam_stt_mode,
        api_key=settings.sarvam_api_key,
        sample_rate=limits["sttSampleRateHz"],
        **http_options,
    )
    return lk_stt.StreamAdapter(stt=batch, vad=vad), vad


async def warm_batch_stt(stt: Any) -> None:
    """Pay the batch endpoint's TLS/connection setup before the learner speaks.

    A fraction of a second of silence costs nothing noticeable and is never used.
    """
    batch = getattr(stt, "wrapped_stt", None)
    if batch is None:
        return
    from livekit import rtc

    rate = SESSION["sarvam"]["sttSampleRateHz"]
    samples = int(rate * SESSION["sarvam"]["sttMinSpeechSeconds"])
    frame = rtc.AudioFrame(
        data=bytes(samples * 2), sample_rate=rate, num_channels=1, samples_per_channel=samples
    )
    try:
        await batch.recognize(buffer=frame)
    except Exception:  # noqa: BLE001 - a failed warm-up costs nothing but the warmth
        return


def billing_identity(settings: Settings) -> tuple[str, str]:
    """``(provider, model)`` the session voice is priced as."""
    return SPEECH_OUT["provider"], SPEECH_OUT["model"]


def build_session_tts(settings: Settings, *, locale: str, http_session: Any = None) -> Any:
    """The session voice for ``locale``: Rumik Mulberry with the session's speaker
    (``settings.rumik_tts_speaker``, which a launch's preferences may have set)."""
    from tutor_agent.plugins.rumik_tts import TTS

    return TTS(
        api_key=settings.rumik_api_key,
        language=locale,
        speaker=settings.rumik_tts_speaker,
        http_session=http_session,
    )


def live_tts(settings: Settings, *, locale: str) -> Any:
    """The session voice for ``locale``."""
    return build_session_tts(settings, locale=locale)


def live_stt(settings: Settings, *, prompt: str = "") -> tuple[Any, Any]:
    """``(stt, vad)`` for the session, with the speech plugin resolved here."""
    from livekit.plugins import sarvam

    return build_session_stt(settings, sarvam=sarvam, prompt=prompt)


def sync_session_language(tts: Any, settings: Settings, locale: str) -> None:
    """Point the live voice at ``locale`` after the learner switches language."""
    update = getattr(tts, "update_options", None)
    if callable(update):
        update(target_language_code=SESSION["sarvam"]["ttsLanguageByLocale"][locale])


def reports_sentence_timings(settings: Settings) -> bool:
    """True when the session voice returns each sentence with its measured place in the
    audio, so the transcript LiveKit paces the captions by is the voice's own.

    Rumik returns no word timestamps, but the session's Rumik stream measures every
    sentence's start and end from the audio it pushes (``rumik_tts.TutorSynthesisStream``).
    """
    return True


def configured_voice(settings: Settings, locale: str) -> Any:
    """The voice the cost trace records for the active TTS."""
    return settings.rumik_tts_speaker


__all__ = [
    "GATING",
    "SPEECH_IN",
    "SPEECH_OUT",
    "billing_identity",
    "build_session_stt",
    "build_session_tts",
    "configured_voice",
    "live_stt",
    "live_tts",
    "load_vad",
    "reports_sentence_timings",
    "sync_session_language",
    "warm_batch_stt",
]
