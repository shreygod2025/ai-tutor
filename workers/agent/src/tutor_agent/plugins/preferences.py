"""One session's model and speaker, resolved against the configured stack."""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from tutor_agent.config import Settings
from tutor_agent.plugins.llm_selection import default_provider

if TYPE_CHECKING:
    from tutor_agent.launch import AgentDispatchHandoff


@dataclasses.dataclass(frozen=True, slots=True)
class SessionPreferences:
    """Model and speaker for one session. A ``None`` speaker is the configured one."""

    provider: str
    rumik_voice: str | None = None


def resolve_preferences(
    settings: Settings, handoff: AgentDispatchHandoff | None
) -> SessionPreferences:
    """``launch.preferences`` when present, else ``LIMITS.session.providers``."""
    prefs = handoff.launch.preferences if handoff is not None else None
    if prefs is None:
        return SessionPreferences(provider=default_provider())
    return SessionPreferences(provider=prefs.llm_provider, rumik_voice=prefs.rumik_voice)


def apply_preferences(settings: Settings, prefs: SessionPreferences) -> Settings:
    """A per-session ``Settings`` copy with the chosen speaker; the process one is untouched."""
    speaker = prefs.rumik_voice or settings.rumik_tts_speaker
    if getattr(settings, "rumik_tts_speaker", None) == speaker:
        return settings
    try:
        return dataclasses.replace(settings, rumik_tts_speaker=speaker)
    except TypeError:  # a lightweight test double, not the frozen dataclass
        settings.rumik_tts_speaker = speaker
        return settings


def session_voice(settings: Settings, prefs: SessionPreferences) -> str:
    """The speaker the session log reports for the active TTS."""
    return settings.rumik_tts_speaker


__all__ = ["SessionPreferences", "apply_preferences", "resolve_preferences", "session_voice"]
