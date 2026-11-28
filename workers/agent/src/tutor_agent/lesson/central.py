"""The central lesson store: a lesson prepared once and taught to every learner.

The web app keeps each lesson version (its text, the stored copies of the files it links
and, once prepared, its compiled blueprint). This worker has no database: it asks for a
lesson through the authenticated internal routes. ``ready`` returns the compiled lesson.
``claimed`` means this worker holds the lease and prepares it now; ``held`` means another
worker is, so this one waits. Two learners who open an unprepared lesson together are both
taught from the one result.

Only a plan of the shape this worker teaches (``LIMITS.lesson.blueprintSchemaVersion``) is
taught. The web's claim plans a version of another shape again and hands this worker the
lease to prepare it (``claimLesson``); a plan of another shape handed out as ready anyway
(a web of an earlier release, mid-deploy) is refused before anything reads it, with one
plain reason, and the next launch plans it again.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tutor_agent.lesson.blueprint import SCHEMA_VERSION, BlueprintV3
from tutor_agent.lesson.compiler import CompileError, JsonModel
from tutor_agent.lesson.prepare import Understanding, prepare_lesson
from tutor_agent.lesson.source import LessonSource, read_lesson
from tutor_agent.limits import ENUMS, LESSON, LIMITS, SESSION

log = logging.getLogger("tutor-agent")
PREPARE = LESSON["prepare"]
PATHS = LIMITS["paths"]
_PREPARING, READY, FAILED = ENUMS["lessonStatus"]
#: Why a lesson handed out as ready is not taught when its plan has another shape.
OUTDATED_PLAN = (
    "this lesson's plan was made for an earlier version of the tutor; it is planned again "
    "when the lesson is next opened"
)


@dataclass(frozen=True, slots=True)
class LessonRef:
    tenant_id: str
    lesson_id: str
    version: str

    def body(self) -> dict[str, str]:
        return {"tenantId": self.tenant_id, "lessonId": self.lesson_id, "version": self.version}


def prepare_job(metadata: str) -> LessonRef | None:
    """The lesson a dispatch asks this worker to prepare; ``None`` for a tutoring job."""
    try:
        job = json.loads(metadata or "{}")
    except ValueError:
        return None
    if not isinstance(job, dict) or job.get("kind") != PREPARE["jobKind"]:
        return None
    return LessonRef(str(job["tenantId"]), str(job["lessonId"]), str(job["version"]))


class LessonStore:
    """The web app's internal lesson routes, called with the worker's shared secret."""

    def __init__(self, settings: Any) -> None:
        self._base = str(getattr(settings, "web_internal_url", "") or "").rstrip("/")
        self._secret = getattr(settings, "worker_shared_secret", "") or getattr(
            settings, "livekit_api_secret", ""
        )
        if not self._base or not self._secret:
            raise ValueError("the lesson store needs the internal web origin and the worker secret")
        self._timeout = SESSION["htmlIngestion"]["fetchTimeoutMs"] / 1000

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        request = Request(
            self._base + path,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": "Bearer " + self._secret,
                "Content-Type": "application/json",
            },
        )
        with urlopen(request, timeout=self._timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    async def claim(self, ref: LessonRef, owner: str) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._post, PATHS["lessonClaim"], {**ref.body(), "owner": owner}
        )

    async def complete(self, ref: LessonRef, owner: str, **result: Any) -> bool:
        """False when the lease was lost: another worker owns the lesson now."""

        def post() -> bool:
            try:
                self._post(PATHS["lessonComplete"], {**ref.body(), "owner": owner, **result})
            except HTTPError as error:
                if error.code == 409:
                    return False
                raise
            return True

        return await asyncio.to_thread(post)

    async def asset(self, ref: LessonRef, asset_id: str) -> tuple[str, bytes]:
        """``(mime type, bytes)`` of one of the lesson's linked files."""

        def get() -> tuple[str, bytes]:
            url = self._base + PATHS["lessonAsset"] + "?" + urlencode(
                {**ref.body(), "assetId": asset_id}
            )
            request = Request(url, headers={"Authorization": "Bearer " + self._secret})
            limit = int(SESSION["media"]["maxAudioBytes"])
            with urlopen(request, timeout=SESSION["media"]["fetchTimeoutMs"] / 1000) as response:
                data = response.read(limit + 1)
                mime_type = response.headers.get_content_type()
            if not data or len(data) > limit:
                raise ValueError("lesson asset outside the size budget")
            return mime_type, data

        return await asyncio.to_thread(get)


@dataclass
class CentralLesson:
    blueprint: BlueprintV3
    title: str
    #: The document's pages as they were compiled, each linked file's ``about`` filled in.
    sources: list[dict[str, Any]]
    #: This call prepared the lesson (so its compile is this session's cost); False when
    #: the lesson was already prepared or another worker prepared it.
    prepared_here: bool
    #: The DocumentIR the pages were read into (the claim's ``ir``); None for a lesson read
    #: before documents were kept.
    document: dict[str, Any] | None = None

    def source(self, *, locale: str) -> LessonSource:
        """The lesson's paragraphs as the plan was compiled from them (``read_lesson``):
        the ids the plan cites hold the text it was planned over."""
        return read_lesson(
            self.sources, self.document, title=self.title, locale=locale,
            plan_digest=self.blueprint.source_digest,
        )


def _poll_seconds() -> float:
    return float(SESSION["lessonStatus"]["pollMs"]) / 1000


async def _keep_lease(store: LessonStore, ref: LessonRef, owner: str) -> None:
    """Renew the lease while a long prepare runs, so a slow provider is not taken over."""
    while True:
        await asyncio.sleep(float(PREPARE["leaseSeconds"]) / 3)
        with contextlib.suppress(Exception):
            await store.claim(ref, owner)


async def central_lesson(
    ref: LessonRef,
    *,
    store: LessonStore,
    owner: str,
    understanding: Understanding,
    model_factory: Any,
) -> CentralLesson:
    """The compiled lesson for ``ref``, preparing it here when nobody has yet.

    ``model_factory`` builds the compiler's model only when this worker has to compile.
    Raises ``CompileError`` when the lesson failed to prepare or never becomes ready.

    While another worker holds the lease this one waits, as long as a preparation can take
    (``LIMITS.livekit.prepareRoomEmptyTimeoutSeconds``): the other renews the lease while it
    works, and one that died lets it lapse, so this one claims it and prepares it here.
    """
    waited = 0.0
    limit = float(LIMITS["livekit"]["prepareRoomEmptyTimeoutSeconds"])
    while True:
        claim = await store.claim(ref, owner)
        state = claim.get("state")
        if state == "ready":
            lesson = claim["lesson"]
            blueprint = lesson.get("blueprint")
            shape = blueprint.get("schemaVersion") if isinstance(blueprint, dict) else None
            if shape != SCHEMA_VERSION:
                log.warning(
                    "lesson plan of another shape refused id=%s schemaVersion=%s",
                    ref.lesson_id, shape,
                )
                raise CompileError(OUTDATED_PLAN)
            return CentralLesson(
                BlueprintV3.model_validate(lesson["blueprint"]),
                str(lesson["title"]),
                list(lesson["sources"]),
                False,
                document=lesson.get("ir"),
            )
        if state == "failed":
            raise CompileError(str(claim.get("error") or "this lesson could not be prepared"))
        if state == "claimed":
            return await _prepare(
                ref, claim["lesson"], store, owner, understanding, model_factory()
            )
        if waited >= limit:
            raise CompileError("this lesson is still being prepared; try again shortly")
        await asyncio.sleep(_poll_seconds())
        waited += _poll_seconds()


async def _prepare(
    ref: LessonRef,
    lesson: dict[str, Any],
    store: LessonStore,
    owner: str,
    understanding: Understanding,
    model: JsonModel,
) -> CentralLesson:
    lease = asyncio.create_task(_keep_lease(store, ref, owner))
    try:
        prepared = await prepare_lesson(
            lesson["sources"],
            title=str(lesson["title"]),
            locale=str(lesson["locale"]),
            load_asset=lambda asset_id: store.asset(ref, asset_id),
            understanding=understanding,
            model=model,
            document=lesson.get("ir"),
        )
    except Exception as error:
        limit = int(SESSION["lessonStatus"]["maxErrorChars"])
        reason = (str(error) or type(error).__name__)[:limit]
        with contextlib.suppress(Exception):
            await store.complete(ref, owner, status=FAILED, error=reason)
        if isinstance(error, CompileError):
            raise
        raise CompileError(reason) from error
    finally:
        lease.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await lease
    blueprint = prepared.blueprint
    usage = getattr(understanding, "usage", None)
    if isinstance(usage, dict):
        blueprint.usage["media"] = dict(usage)
    if prepared.warnings:
        blueprint.usage["mediaWarnings"] = prepared.warnings
    saved = await store.complete(
        ref,
        owner,
        status=READY,
        blueprint=json.loads(blueprint.model_dump_json(by_alias=True)),
        sources=prepared.sources,
    )
    if not saved:
        # The lease was lost while this worker compiled. The lesson every learner is
        # taught is the stored one, so that is the one to teach here too.
        log.warning("lesson lease lost; using the stored lesson id=%s", ref.lesson_id)
        return await central_lesson(
            ref, store=store, owner=owner, understanding=understanding,
            model_factory=lambda: model,
        )
    log.info(
        "lesson prepared id=%s version=%s targets=%d media=%d",
        ref.lesson_id, ref.version[:12], len(blueprint.targets), len(blueprint.media),
    )
    return CentralLesson(
        blueprint, str(lesson["title"]), prepared.sources, True, document=lesson.get("ir")
    )


__all__ = ["CentralLesson", "LessonRef", "LessonStore", "central_lesson", "prepare_job"]
