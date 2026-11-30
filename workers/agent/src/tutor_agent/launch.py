"""Validated server-to-worker TCY launch handoff carried by LiveKit dispatch metadata.

The launch the worker reads is the lesson reference, the learner, the session length and
the preferences. Everything else the web app sends (its page skeleton, sources, questions)
parses and is ignored: the lesson is taught from the prepared blueprint.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tutor_agent.limits import ENUMS, LESSON, SESSION


class _Model(BaseModel):
    model_config = ConfigDict(alias_generator=lambda name: _camel(name), populate_by_name=True)


def _camel(name: str) -> str:
    head, *tail = name.split("_")
    return head + "".join(part.title() for part in tail)


class Duration(_Model):
    value: float = Field(gt=0)
    unit: str

    @model_validator(mode="after")
    def valid_unit(self) -> Duration:
        if self.unit not in ENUMS["durationUnit"]:
            raise ValueError("unsupported session duration unit")
        return self

    @property
    def seconds(self) -> float:
        return self.value * SESSION["secondsPerMinute"] if self.unit == "minutes" else self.value


class StudentHistory(_Model):
    summary: str | None = None
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    mistakes: list[str] = Field(default_factory=list)
    performance_notes: list[str] = Field(default_factory=list)


class Student(_Model):
    id: str = Field(min_length=1)
    display_name: str | None = None
    history: StudentHistory = Field(default_factory=StudentHistory)


class Preferences(_Model):
    """The model and the speaker the student chose.

    ``llm_provider`` is a ``LIMITS.enums.llmProvider`` member; ``rumik_voice`` one of
    ``LIMITS.enums.rumikVoice``, or absent for the configured speaker. There is no
    teacher gender field.
    """

    llm_provider: str
    rumik_voice: str | None = None

    @model_validator(mode="after")
    def valid_members(self) -> Preferences:
        if self.llm_provider not in ENUMS["llmProvider"]:
            raise ValueError("unsupported llm provider")
        if self.rumik_voice is not None and self.rumik_voice not in ENUMS["rumikVoice"]:
            raise ValueError("unsupported Rumik voice")
        return self


class LessonReference(_Model):
    lesson_id: str = Field(min_length=1, max_length=LESSON["prepare"]["maxTopicIdChars"])
    version: str = Field(pattern=r"^[a-f0-9]{64}$")


class Launch(_Model):
    contract_version: str
    mode: str
    lesson_plan_id: str | None = None
    topic_id: str | None = None
    topic_title: str | None = None
    locale: str
    session_duration: Duration
    student: Student
    #: Absent means the worker's env defaults for provider and voice.
    preferences: Preferences | None = None
    #: The prepared lesson this session is pinned to; the worker loads it by reference.
    lesson: LessonReference | None = None

    @model_validator(mode="after")
    def valid_contract(self) -> Launch:
        if self.contract_version != SESSION["launchContractVersion"]:
            raise ValueError("unsupported TCY launch contract version")
        if self.mode not in ENUMS["mode"] or self.locale not in ENUMS["locale"]:
            raise ValueError("unsupported launch mode or locale")
        return self


class LearnerRecord(_Model):
    """What the learner record holds for this lesson: its saved target states
    (``TargetStates`` JSON, else None) and the learner's preferences. The session context
    carries it only while ``LIMITS.lesson.pedagogy.learnerRecord`` is true."""

    targets: dict[str, Any] | None = None
    preferences: dict[str, Any] = Field(default_factory=dict)


class AgentDispatchHandoff(_Model):
    contract_version: str
    session_id: str
    tenant_id: str
    student_id: str
    launch: Launch
    learner_record: LearnerRecord | None = None

    @model_validator(mode="after")
    def trusted_identity_matches(self) -> AgentDispatchHandoff:
        if self.contract_version != SESSION["launchContractVersion"]:
            raise ValueError("unsupported dispatch contract version")
        if self.student_id != self.launch.student.id:
            raise ValueError("dispatch student does not match launch student")
        return self

    @property
    def lesson_plan_id(self) -> str:
        """The launch's own id for the lesson, else the lesson it is pinned to."""
        lesson = self.launch.lesson
        return self.launch.lesson_plan_id or (lesson.lesson_id if lesson is not None else "")


def parse_dispatch_handoff(metadata: str) -> AgentDispatchHandoff:
    if not metadata:
        raise ValueError("LiveKit dispatch metadata is missing")
    return AgentDispatchHandoff.model_validate(json.loads(metadata))


def handoff_from_job_context(ctx: object) -> AgentDispatchHandoff:
    job = getattr(ctx, "job", None)
    return parse_dispatch_handoff(getattr(job, "metadata", ""))


async def resolve_job_handoff(ctx: object, settings: object) -> AgentDispatchHandoff:
    """Resolve a durable dispatch reference through the configured internal service only."""
    import asyncio
    from urllib.parse import quote, urlencode
    from urllib.request import Request, urlopen

    from tutor_agent.limits import LIMITS

    metadata = getattr(getattr(ctx, "job", None), "metadata", "")
    reference = json.loads(metadata)
    if reference.get("contractVersion") != SESSION["blueprint"]["dispatchVersion"]:
        return parse_dispatch_handoff(metadata)
    base = getattr(settings, "web_internal_url", "").rstrip("/")
    secret = getattr(settings, "worker_shared_secret", "") or getattr(
        settings, "livekit_api_secret", ""
    )
    if not base or not secret:
        raise ValueError("durable launch requires internal web origin and worker authentication")
    session_id = str(reference["sessionId"])
    tenant_id = str(reference["tenantId"])
    path = LIMITS["paths"]["sessionContext"].replace("{sessionId}", quote(session_id, safe=""))
    url = base + path + "?" + urlencode({"tenantId": tenant_id})

    def fetch() -> AgentDispatchHandoff:
        request = Request(url, headers={"Authorization": "Bearer " + secret})
        timeout = SESSION["htmlIngestion"]["fetchTimeoutMs"] / 1000
        with urlopen(request, timeout=timeout) as response:
            limit = SESSION["htmlIngestion"]["maxResponseBytes"]
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("session context exceeds worker transport budget")
        decoded = raw.decode("utf-8").strip()
        if not decoded.startswith("{"):
            log.error(
                "session context fetch returned non-JSON (len=%d) from %s: %s",
                len(decoded),
                url,
                decoded[:300],
            )
            raise ValueError(f"Expected JSON from {url}, received: {decoded[:200]}")
        handoff = parse_dispatch_handoff(decoded)
        if handoff.session_id != session_id or handoff.tenant_id != tenant_id:
            raise ValueError("session context identity mismatch")
        return handoff

    return await asyncio.to_thread(fetch)


__all__ = [
    "AgentDispatchHandoff",
    "Duration",
    "Launch",
    "LearnerRecord",
    "LessonReference",
    "Preferences",
    "Student",
    "StudentHistory",
    "handoff_from_job_context",
    "parse_dispatch_handoff",
    "resolve_job_handoff",
]
