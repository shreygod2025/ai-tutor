"""Provider plugins. The only package allowed to name a vendor.

The session's speech and model objects are built by ``plugins/tts_selection.py`` and
``plugins/llm_selection.py``; the lesson compiler's model by ``plugins/compiler_llm.py``;
recordings and images are understood by ``plugins/media_understanding.py``. Nothing is
imported eagerly here, so importing this package drags in no vendor SDK before
anything has decided it is needed.
"""


def register_livekit_plugins() -> None:
    """Import every provider plugin on the calling thread.

    LiveKit registers a plugin where it is first imported, and that has to be the
    main thread, before job threads start.
    """
    # anthropic: the model switch (plugins/anthropic_llm.py); registered here, on the main
    # thread, or a Claude session crashes on its first turn (seen 2026-10-12).
    from livekit.plugins import anthropic, openai, rumik_ai, sarvam, silero  # noqa: F401


__all__ = ["register_livekit_plugins"]
