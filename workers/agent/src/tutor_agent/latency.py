"""How fast the tutor answered, measured on every turn of a session.

LiveKit reports each turn's stages with its conversation item: how long the end-of-turn
decision took, the model's first token, the voice's first byte, and the whole loop from the
learner going quiet to the tutor's audio leaving the worker. A session keeps them and its end
record carries their percentiles, so the voice-loop target (``LIMITS.slo.voiceLoopP95Ms``) is
checked against real lessons from the session table. The loop ends at the worker: the
learner's network and audio buffer come after it. A restarted worker measures from its
restart.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

#: The stages LiveKit reports with a conversation item, and what the record calls them.
STAGES = (
    ("e2e_latency", "voiceLoop"),
    ("llm_node_ttft", "llmFirstToken"),
    ("tts_node_ttfb", "speechFirstByte"),
    ("end_of_turn_delay", "endOfTurn"),
)
VOICE_LOOP = STAGES[0][1]
_MS_PER_SECOND = 1000


def percentile(values: list[float], share: float) -> float:
    """The value ``share`` of ``values`` are at or under (nearest rank)."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


class TurnLatency:
    def __init__(self) -> None:
        self._seconds: dict[str, list[float]] = {name: [] for _key, name in STAGES}

    def observe(self, report: Mapping[str, Any]) -> None:
        """One conversation item's stages, in seconds; anything that is not a time is skipped."""
        for key, name in STAGES:
            value = report.get(key)
            if isinstance(value, bool) or not isinstance(value, int | float):
                continue
            if math.isfinite(value) and value >= 0:
                self._seconds[name].append(float(value))

    def record(self) -> dict[str, int] | None:
        """The session's latency for its end record, in milliseconds: the voice loop
        (``turns`` measured, its median and 95th percentile) when the learner spoke and was
        answered, and the 95th percentile of every other stage measured. LiveKit measures
        the voice loop only for a reply to spoken words: a learner who typed every turn has
        the model's first token and the voice's first byte, and no loop. None when nothing
        was measured."""
        found: dict[str, int] = {}
        loop = self._seconds[VOICE_LOOP]
        if loop:
            found["turns"] = len(loop)
            found[f"{VOICE_LOOP}P50Ms"] = round(percentile(loop, 0.5) * _MS_PER_SECOND)
        for _key, name in STAGES:
            seconds = self._seconds[name]
            if seconds:
                found[f"{name}P95Ms"] = round(percentile(seconds, 0.95) * _MS_PER_SECOND)
        return found or None
