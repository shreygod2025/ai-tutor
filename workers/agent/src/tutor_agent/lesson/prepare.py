"""Prepare a lesson once: understand its recordings and images, then compile it.

One document version is prepared one time and every learner is taught from the result.
The document's text arrives as launch-shaped sources with ``{{media:ID}}`` markers where it
links a recording or an image. Each linked file is fetched, a recording is transcribed and
an image described (both for the tutor only), and the lesson plan is compiled with that
knowledge. While it compiles, each chart picture's features are located for the tutor to
ring (``locate_charts``, ``chart_rings``) and stored with the picture in the plan. Nothing
here names a provider: the caller supplies how a file is loaded, how it is understood and
the compiler's model.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from tutor_agent.chart_rings import called_a_chart
from tutor_agent.lesson.blueprint import BlueprintV3, ChartLayout
from tutor_agent.lesson.compiler import CompileError, JsonModel, compile_lesson, unshown_media
from tutor_agent.lesson.source import MEDIA_KINDS, LessonSource, read_lesson
from tutor_agent.limits import LESSON

log = logging.getLogger("tutor-agent")
PREPARE = LESSON["prepare"]

#: ``(mime type, bytes)`` of one stored file, by its asset id.
LoadAsset = Callable[[str], Awaitable[tuple[str, bytes]]]


class Understanding(Protocol):
    """How a lesson's files are understood. One that can also locate a chart's features has
    ``locate(data, mime_type, about)`` (``MediaUnderstanding.locate``); without it no
    picture is ringed."""

    async def transcribe(self, data: bytes, mime_type: str) -> str: ...

    async def describe(self, data: bytes, mime_type: str) -> str: ...


@dataclass
class PreparedLesson:
    blueprint: BlueprintV3
    #: The sources as given, with what each recording says and each image shows filled in.
    sources: list[dict[str, Any]]
    #: The document's files the lesson is taught without: a picture left out when the
    #: lesson was published, a file that could not be understood, and a picture or
    #: recording the plan never shows. Stored with the lesson (``mediaWarnings``).
    warnings: list[str] = field(default_factory=list)


def omitted_at_publication(sources: Iterable[Mapping[str, Any]]) -> list[str]:
    """The pictures publication left out (over the lesson's size or count budget, or not
    readable), as the web app recorded them on their page (``omitted``)."""
    warnings = []
    for page in sources:
        for raw in page.get("omitted") or []:
            media_id = str(raw.get("id") or "").strip()
            if media_id:
                reason = str(raw.get("reason") or "").strip() or "not stored"
                where = str(page.get("title") or page.get("id") or "").strip()
                warnings.append(
                    f"picture {media_id}{f' on {where}' if where else ''} is never shown: "
                    f"left out when the lesson was published ({reason})"
                )
    return warnings


async def understand_media(
    sources: Iterable[Mapping[str, Any]], *, load_asset: LoadAsset, understanding: Understanding
) -> tuple[list[dict[str, Any]], list[str]]:
    """``sources`` with every linked file's ``about`` filled in, and what could not be."""
    pages = [dict(source) for source in sources]
    # Every file that still needs understanding, once each, in the document's order.
    wanted: dict[str, tuple[str, str]] = {}
    for page in pages:
        for raw in page.get("media") or []:
            media_id, kind = str(raw.get("id") or ""), str(raw.get("kind") or "")
            asset_id = str(raw.get("assetId") or "")
            if kind in MEDIA_KINDS and asset_id and not str(raw.get("about") or "").strip():
                wanted.setdefault(asset_id, (kind, media_id))
    described: dict[str, str] = {}
    warnings: list[str] = []
    gate = asyncio.Semaphore(int(PREPARE["understandConcurrency"]))

    async def understand(asset_id: str, kind: str, media_id: str) -> None:
        async with gate:
            try:
                mime_type, data = await load_asset(asset_id)
            except Exception as error:
                # The file itself is gone or unreadable: a lesson that would show a blank
                # where its picture or recording belongs is not taught. The publisher is
                # told which file, and publishing again stores it afresh.
                raise CompileError(
                    f"the lesson's {kind} {media_id} could not be read from storage"
                ) from error
            try:
                if kind == "audio":
                    described[asset_id] = await understanding.transcribe(data, mime_type)
                else:
                    described[asset_id] = await understanding.describe(data, mime_type)
            except Exception as error:  # noqa: BLE001 - one file never stops a lesson
                # The tutor's card says it does not know this file, so it never guesses.
                described[asset_id] = ""
                warnings.append(f"{kind} {media_id} could not be understood")
                log.warning("lesson media %s not understood: %s", media_id, error)

    # Several files are understood at once, up to the concurrency the providers accept.
    await asyncio.gather(*(understand(a, k, m) for a, (k, m) in wanted.items()))
    enriched: list[dict[str, Any]] = []
    for page in pages:
        media = []
        for raw in page.get("media") or []:
            item = dict(raw)
            asset_id = str(item.get("assetId") or "")
            if asset_id in described and not str(item.get("about") or "").strip():
                item["about"] = described[asset_id][: int(PREPARE["maxAboutChars"])]
            media.append(item)
        enriched.append({**page, "media": media} if media else page)
    return enriched, warnings


async def locate_charts(
    sources: Iterable[Mapping[str, Any]], *, load_asset: LoadAsset, understanding: Any
) -> dict[str, ChartLayout]:
    """The features the tutor may ring in each chart picture, by the picture's asset id:
    for every linked image whose description calls it a chart or a graph
    (``chart_rings.called_a_chart``), once each, whether it was described now or before
    (a plan made again from stored pages). Nothing here stops a lesson: an understanding
    that cannot locate, a file that cannot be loaded, a call that fails or a chart with no
    feature confirmed leaves that picture without rings, and the log says why."""
    locate = getattr(understanding, "locate", None)
    if not callable(locate):
        return {}
    wanted: dict[str, tuple[str, str]] = {}
    for page in sources:
        for raw in page.get("media") or []:
            asset_id, about = str(raw.get("assetId") or ""), str(raw.get("about") or "")
            if raw.get("kind") == "image" and asset_id and called_a_chart(about):
                wanted.setdefault(asset_id, (str(raw.get("id") or ""), about))
    found: dict[str, ChartLayout] = {}
    gate = asyncio.Semaphore(int(PREPARE["understandConcurrency"]))

    async def one(asset_id: str, media_id: str, about: str) -> None:
        async with gate:
            try:
                mime_type, data = await load_asset(asset_id)
                located = await locate(data, mime_type, about)
            except Exception as error:  # noqa: BLE001 - a picture is taught with no rings
                log.warning("chart %s not located: %s", media_id, error)
                return
        if located is None:
            return
        log.info(
            "chart %s located kind=%s rings=%d dropped=%d %s", media_id, located.kind,
            len(located.features), len(located.rejected),
            "; ".join(f"{name}: {why}" for name, why in located.rejected)[:600],
        )
        if located.features:
            found[asset_id] = ChartLayout.model_validate(located.layout())

    await asyncio.gather(*(one(a, m, about) for a, (m, about) in wanted.items()))
    return found


def with_charts(blueprint: BlueprintV3, charts: Mapping[str, ChartLayout]) -> BlueprintV3:
    """``blueprint`` with each chart picture's features beside what it shows. A picture the
    compile left with no description (one its document contradicted and no description put
    right could be had) carries none: the tutor is told it has not seen it."""
    blueprint.media = [
        item.model_copy(update={"chart": charts[item.asset_id]})
        if item.kind == "image" and item.asset_id in charts and item.about.strip()
        else item
        for item in blueprint.media
    ]
    return blueprint


async def prepare_lesson(
    sources: Iterable[Mapping[str, Any]],
    *,
    title: str,
    locale: str,
    load_asset: LoadAsset,
    understanding: Understanding,
    model: JsonModel,
    document: Mapping[str, Any] | None = None,
) -> PreparedLesson:
    """The compiled lesson for these sources, read from the blocks of ``document`` (the
    DocumentIR the pages were read into) where it has them. Raises ``CompileError`` when
    none can be taught: the compiler refuses a plan that fails ``validate_v3``, with the
    problems."""
    sources = [dict(source) for source in sources]
    omitted = omitted_at_publication(sources)
    enriched, warnings = await understand_media(
        sources, load_asset=load_asset, understanding=understanding
    )
    source: LessonSource = read_lesson(enriched, document, title=title, locale=locale)
    if not source.paragraphs:
        raise CompileError("the document has no readable text to teach")
    # The charts are located while the plan compiles: neither waits for the other.
    charts = asyncio.create_task(
        locate_charts(enriched, load_asset=load_asset, understanding=understanding)
    )
    try:
        blueprint = await compile_lesson(source, model=model)
    except BaseException:
        charts.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await charts
        raise
    blueprint = with_charts(blueprint, await charts)
    warnings = [*omitted, *warnings, *unshown_media(blueprint, source)]
    for warning in warnings:
        log.warning("lesson media warning: %s", warning)
    return PreparedLesson(blueprint=blueprint, sources=enriched, warnings=warnings)


__all__ = [
    "LoadAsset",
    "PreparedLesson",
    "Understanding",
    "locate_charts",
    "omitted_at_publication",
    "prepare_lesson",
    "understand_media",
    "with_charts",
]
