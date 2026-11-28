"""The policy's numbers and names, read from ``limits.json`` (``lesson.pedagogy``).

``PolicyConfig.from_limits()`` is what production uses; a test builds a variant
with ``dataclasses.replace`` (a smaller budget) without retyping a value. Nothing here is
a threshold over the learner's words or the tutor's speech: the numbers are retrieval
spacing and the session plan's estimates.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from tutor_agent.limits import LESSON

POLICY: Mapping[str, Any] = LESSON["pedagogy"]
TEACH: Mapping[str, Any] = LESSON["teach"]
MEMORY: Mapping[str, Any] = LESSON["memory"]
PACE: Mapping[str, Any] = LESSON["pace"]

VERSION: str = POLICY["policyVersion"]
VERDICTS: tuple[str, ...] = tuple(POLICY["verdicts"])
REASONS: tuple[str, ...] = tuple(POLICY["reasons"])
ACTIONS: tuple[str, ...] = tuple(POLICY["actions"])
DELIVERIES: tuple[str, ...] = tuple(POLICY["deliveries"])
RESULTS: tuple[str, ...] = tuple(POLICY["results"])
STAGES: tuple[str, ...] = tuple(POLICY["stages"])
STATUSES: tuple[str, ...] = tuple(POLICY["statuses"])
FLAGS: tuple[str, ...] = tuple(POLICY["flags"])
MISS_CLASSES: tuple[str, ...] = tuple(POLICY["missClasses"])
FOCUSES: tuple[str, ...] = tuple(POLICY["assessmentFocus"])
#: Where one teaching chunk is (``chunkStatuses``).
CHUNK_STATUSES: tuple[str, ...] = tuple(POLICY["chunkStatuses"])
#: What a credit says of a criterion: shown or claimed (``credits.kinds``).
CREDIT_KINDS: tuple[str, ...] = tuple(POLICY["credits"]["kinds"])
#: The stages a target teaches in, in order; retrieval and done are not taught in order.
TEACHING_STAGES: tuple[str, ...] = STAGES[: STAGES.index("retrieval")]
#: The estimates the session plan reads (``moveSeconds``).
MOVE_SECONDS: tuple[str, ...] = ("explain", "example", "chunk")

# The names the policy's code reads: a limits.json that lost one is refused at import,
# never at a learner.
_READ = {
    "stages": (STAGES, ("entry", "chunks", "practice", "mastery", "retrieval", "done")),
    "chunkStatuses": (CHUNK_STATUSES, (
        "unseen", "taught", "checking", "passed", "assisted", "shown", "credited", "skipped",
    )),
    "actions": (ACTIONS, (
        "advance", "complete", "correct", "rephrase", "clarify", "acknowledge",
    )),
    "deliveries": (DELIVERIES, ("explain", "example", "guide", "ask", "close")),
    "credits.kinds": (CREDIT_KINDS, ("shown", "claimed")),
    "missClasses": (MISS_CLASSES, ("blank", "partial", "misconception", "form", "off_topic")),
}
for _name, (_have, _names) in _READ.items():
    if not set(_names) <= set(_have):
        raise ValueError(f"lesson.pedagogy.{_name} lost a name the policy reads")


@dataclass(frozen=True, slots=True)
class PolicyConfig:
    """Every number and switch the policies read, from ``LIMITS.lesson.pedagogy``.

    - ``entry_check``: when a target opens on its target check (``entryCheck``).
    - ``lookahead_targets``: how many targets past the current one have their criteria
      open to credit (``credits.lookaheadTargets``).
    - ``retrieval_*``: when an earlier target is asked again (``retrieval``).
    - ``move_seconds``: the session plan's estimate of each move (``moveSeconds``).
    - ``base_seconds``: the length a lesson is planned for (``lesson.pace.baseMinutes``).
    """

    version: str
    entry_check: str
    lookahead_targets: int
    retrieval_spacing: int
    retrieval_per_target: int
    retrieval_statuses: tuple[str, ...]
    move_seconds: Mapping[str, float] = field(default_factory=dict)
    recap_reserve_seconds: float = 0.0
    base_seconds: float = 0.0

    @classmethod
    def from_limits(cls, policy: Mapping[str, Any] = POLICY) -> PolicyConfig:
        """The policy ``limits.json`` sets (``lesson.pedagogy``), checked."""
        retrieval = policy["retrieval"]
        config = cls(
            version=policy["policyVersion"],
            entry_check=policy["entryCheck"],
            lookahead_targets=int(policy["credits"]["lookaheadTargets"]),
            retrieval_spacing=int(retrieval["spacingTargets"]),
            retrieval_per_target=int(retrieval["perTarget"]),
            retrieval_statuses=tuple(retrieval["statuses"]),
            move_seconds=MappingProxyType(
                {name: float(value) for name, value in policy["moveSeconds"].items()}
            ),
            recap_reserve_seconds=float(PACE["recapReserveSeconds"]),
            base_seconds=float(PACE["baseMinutes"]) * 60.0,
        )
        config.check()
        return config

    def check(self) -> None:
        """A configuration the rules cannot run on is refused at start, never at a learner."""
        if self.entry_check not in POLICY["entryCheckUses"]:
            raise ValueError(f"entryCheck must be one of {POLICY['entryCheckUses']}")
        if self.lookahead_targets < 0:
            raise ValueError("lookahead targets cannot be negative")
        if not set(self.retrieval_statuses) <= set(STATUSES):
            raise ValueError("retrieval.statuses must be target statuses")
        if self.retrieval_spacing < 1 or self.retrieval_per_target < 0:
            raise ValueError("retrieval spacing must be at least one target")
        if set(self.move_seconds) != set(MOVE_SECONDS):
            raise ValueError(f"moveSeconds must estimate {', '.join(MOVE_SECONDS)}")


#: A published lesson's policy: what every session uses.
DEFAULT = PolicyConfig.from_limits()
