"""Development-only observation log: what the tutor extracted, and what it is referring to.

ADR-041. With ``TUTOR_DEV_TRACE`` set, the worker publishes ``DEV_TRACE`` envelopes and the
browser lists them on the board behind a toggle, so a developer can see, for a lesson built
from a PDF, exactly which paragraphs were read, how they became the plan, and which of them
each tutor turn is grounded in. It observes; it never changes what is taught.

Three rules keep it safe to leave wired in:

* ``record`` is synchronous and never raises, so a hook cannot delay or break a turn.
* Entries are kept and replayed when the learner's browser joins or reconnects, so the
  extraction that happened before the join is still in the log.
* No answer key is ever recorded, and a teacher-only source is named but never quoted:
  the log travels to the learner's browser.

This is not ``tutor_agent.observations`` (the learner's learning observations).
"""

from __future__ import annotations

import asyncio
import functools
import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any, TypeVar

from tutor_agent.limits import DATACHANNEL, ENUMS

log = logging.getLogger("tutor-agent")

TRACE = DATACHANNEL["devTrace"]
EXTRACTION, PLAN, TURN, _REFERENCE, _RETRIEVAL, BOARD, VERDICT = ENUMS["devTraceCategory"]

_Recorder = TypeVar("_Recorder", bound=Callable[..., None])


def _never_raises(record: _Recorder) -> _Recorder:
    """A recorder reads whatever it is handed, optional fields included; whatever it finds
    there, it never breaks the turn that called it."""

    @functools.wraps(record)
    def guarded(*args: Any, **kwargs: Any) -> None:
        try:
            record(*args, **kwargs)
        except Exception as error:  # noqa: BLE001 - a diagnostic never stops the lesson
            log.debug("dev trace entry not recorded by %s: %s", record.__name__, error)

    return guarded  # type: ignore[return-value]


def clip(text: Any, limit: int) -> str:
    """``text`` on one line, cut to ``limit`` characters with an ellipsis."""
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: max(0, limit - 1)].rstrip() + "…"


def ref(ref_id: Any, label: Any = "", text: Any = "") -> dict[str, str]:
    """One thing an entry points at, bounded to the contract."""
    item = {"id": clip(ref_id, int(TRACE["maxRefLabelChars"])) or "?"}
    if label := clip(label, int(TRACE["maxRefLabelChars"])):
        item["label"] = label
    if body := clip(text, int(TRACE["maxRefTextChars"])):
        item["text"] = body
    return item


class DevTrace:
    def __init__(self, publisher: Any = None, *, enabled: bool = False) -> None:
        self._publisher = publisher
        self.enabled = bool(enabled and publisher is not None)
        self.entries: list[dict[str, Any]] = []
        self._sequence = 0
        self._open = False
        self._tasks: set[asyncio.Task[Any]] = set()
        self._last_key: tuple[Any, ...] | None = None
        #: The numbered paragraphs of a compiled lesson, so a beat can quote what it cites.
        self.lesson_source: Any = None

    # -- recording -----------------------------------------------------------

    def record(
        self,
        category: str,
        title: str,
        *,
        detail: str = "",
        refs: Iterable[Mapping[str, str]] = (),
        dedupe: bool = False,
    ) -> None:
        """Add one entry. ``dedupe`` drops an entry identical to the one before it."""
        if not self.enabled:
            return
        try:
            kept = [dict(item) for item in refs]
            limit = int(TRACE["maxRefs"])
            if len(kept) > limit:
                more = len(kept) - limit + 1
                kept = [*kept[: limit - 1], ref("…", f"and {more} more")]
            entry: dict[str, Any] = {
                "category": category,
                "title": clip(title, int(TRACE["maxTitleChars"])) or category,
            }
            if detail.strip():
                body = detail.strip()
                cut = int(TRACE["maxDetailChars"])
                entry["detail"] = body if len(body) <= cut else body[: cut - 1] + "…"
            if kept:
                entry["refs"] = kept
            key = (category, entry["title"], entry.get("detail"), repr(kept))
            if dedupe and key == self._last_key:
                return
            self._last_key = key
            entry["sequence"] = self._sequence
            self._sequence += 1
            self.entries.append(entry)
            del self.entries[: -int(TRACE["maxEntries"])]
            if self._open:
                self._spawn(self._send([entry]))
        except Exception as error:  # noqa: BLE001 - a diagnostic never stops the lesson
            log.warning("dev trace entry dropped: %s", error)

    # -- transport -----------------------------------------------------------

    def open(self) -> None:
        """The learner is in the room: send what was recorded so far, then stream."""
        if not self.enabled:
            return
        self._open = True
        self.replay()

    def replay(self) -> None:
        """Send the whole log again (a browser that reconnected lost its copy)."""
        if self.enabled and self._open and self.entries:
            self._spawn(self._send(list(self.entries)))

    def _spawn(self, coroutine: Any) -> None:
        try:
            task = asyncio.get_running_loop().create_task(coroutine)
        except RuntimeError:
            coroutine.close()
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send(self, entries: list[dict[str, Any]]) -> None:
        for entry in entries:
            try:
                await self._publisher.publish_dev_trace(**entry)
            except Exception as error:  # noqa: BLE001 - a diagnostic never stops the lesson
                log.debug("dev trace not sent sequence=%s: %s", entry.get("sequence"), error)
                return


# -- what was extracted ------------------------------------------------------


@_never_raises
def record_paragraphs(trace: DevTrace, source: Any) -> None:
    """The numbered paragraphs the lesson compiler planned over (``lesson.source``)."""
    if not trace.enabled:
        return
    trace.lesson_source = source
    paragraphs = list(source.paragraphs)
    kinds: dict[str, int] = {}
    for paragraph in paragraphs:
        kinds[paragraph.kind] = kinds.get(paragraph.kind, 0) + 1
    trace.record(
        EXTRACTION,
        f"Split into {len(paragraphs)} paragraphs",
        detail=", ".join(f"{count} {kind}" for kind, count in sorted(kinds.items()))
        + f"; {sum(1 for p in paragraphs if p.practice)} marked as practice"
        + f"\nsource digest {source.digest[:12]}",
    )
    size = int(TRACE["maxRefs"]) - 1
    for start in range(0, len(paragraphs), size):
        page = paragraphs[start : start + size]
        trace.record(
            EXTRACTION,
            f"Paragraphs {page[0].id}–{page[-1].id}",
            refs=[
                ref(p.id, f"{p.kind}{' · practice' if p.practice else ''} · {p.source_id}", p.text)
                for p in page
            ],
        )


def _target_lines(target: Any) -> list[str]:
    """A target as the trace lists it: each chunk's points with their board notes, its
    instances and its check (intent and criteria), then the target check, the document's
    own questions and its tasks."""
    lines: list[str] = []
    for chunk in target.chunks:
        lines.append(f"chunk {chunk.id}")
        for point in chunk.points:
            lines.append(f"  point {point.id}: {point.text}")
            lines += [f"    board {item.id}: {item.summary()}" for item in point.board]
        lines += [
            f"  example {example.id} ({example.kind}): "
            + (f'"{example.text}"' if example.text else ", ".join(example.media))
            for example in chunk.examples
        ]
        if chunk.check is not None:
            lines.append(_check_line(chunk.check, "  check"))
        elif chunk.checked_by:
            lines.append(f"  checked by the document's question {chunk.checked_by}")
    if target.target_check is not None:
        lines.append(_check_line(target.target_check, "target check"))
    lines += [
        f"document question {question.id} ({question.stage}): {question.prompt}"
        for question in target.document_questions
    ]
    lines += [f"task {task.id} ({task.kind})" for task in target.tasks]
    return lines


def _check_line(check: Any, label: str) -> str:
    from tutor_agent.lesson.blueprint import USES_LEARNER

    criteria = "; ".join(f"{criterion.id} {criterion.says}" for criterion in check.criteria)
    line = f"{label} {check.id} ({check.kind}): {check.intent} Shows: {criteria}"
    case = check.case
    if case is not None:
        line += (f"\n  worked on case {case.id} ({case.kind}): "
                 + (f'"{case.text}"' if case.text else ", ".join(case.media)))
    elif check.uses:
        line += "\n  worked on " + (
            "the learner's own words" if check.uses == USES_LEARNER else check.uses
        )
    return line


@_never_raises
def record_blueprint(trace: DevTrace, blueprint: Any, source: Any, *, cache_hit: bool) -> None:
    """How the compiler turned the document's blocks into sections and learning targets,
    and what it left out."""
    if not trace.enabled:
        return
    by_id = source.by_id()
    warnings = list(blueprint.warnings)
    trace.record(
        PLAN,
        f"Compiled lesson: {blueprint.title}",
        detail=(
            f"goal: {blueprint.goal}\n{len(blueprint.targets)} learning targets, "
            f"compiler {blueprint.compiler_version}, "
            f"{'served from cache' if cache_hit else 'compiled now'}"
            + ("\nwarnings:\n- " + "\n- ".join(map(str, warnings)) if warnings else "")
        ),
    )
    for target in blueprint.targets:
        trace.record(
            PLAN,
            f"Target {target.id}: {target.display_title or target.capability}",
            detail="\n".join(
                [
                    f"capability: {target.capability}",
                    f"evidence: {target.evidence}",
                    *([f"bridge: {target.bridge}"] if target.bridge else []),
                    *_target_lines(target),
                ]
            ),
            refs=[
                ref(block, "taught from", by_id[block].text if block in by_id else "")
                for block in target.block_ids
            ],
        )
    skipped = [
        block for section in blueprint.sections if section.skipped for block in section.block_ids
    ]
    if skipped:
        trace.record(
            PLAN,
            f"{len(skipped)} block(s) skipped by the compiler",
            refs=[ref(block, "skipped", by_id[block].text if block in by_id else "")
                  for block in skipped],
        )


# -- what the tutor is referring to now --------------------------------------


@_never_raises
def record_beat(trace: DevTrace, beat: Any, blueprint: Any) -> None:
    """A compiled-lesson beat is starting: the target and the blocks behind it."""
    if not trace.enabled:
        return
    target = next((t for t in blueprint.targets if t.id == beat.target_id), None)
    if target is None:
        trace.record(TURN, f"Beat {beat.kind}", detail="No target: the whole lesson is in scope.")
        return
    by_id = trace.lesson_source.by_id() if trace.lesson_source is not None else {}
    lines = [f"capability: {target.capability}"]
    then = getattr(beat, "then", None)
    if then is not None and then.point:
        lines.append(f"explains: {then.point}")
    shows = [*getattr(then, "examples", ()), then.instance] if then is not None else []
    for instance in (item for item in shows if item is not None):
        # The move's examples, shown with its teaching, and the instance it puts up or its
        # check is built on.
        shown = f'"{instance.text}"' if instance.text else ", ".join(instance.media)
        lines.append(f"example {instance.id} ({instance.kind}): {shown}")
    if then is not None and then.check:
        # A check has no question until the tutor speaks it: its intent is what it asks.
        lines.append(
            f"checks {then.check.get('id', '')} ({then.purpose or 'check'}), written live: "
            f"{then.check.get('intent', '')}"
        )
    if then is not None and then.question:
        lines.append(f"asks ({then.check_stage}): {then.question}")
    if beat.board:
        lines.append("may reveal: " + ", ".join(item.id for item in beat.board))
    offered = [*getattr(beat, "examples", ()), *getattr(beat, "cases", ())]
    if offered:
        lines.append("offered for their token: " + ", ".join(item.id for item in offered))
    if beat.auto_reveal:
        lines.append("code draws first: " + ", ".join(item.id for item in beat.auto_reveal))
    trace.record(
        TURN,
        f"Beat {beat.kind} · target {target.id}: {target.display_title or target.capability}",
        detail="\n".join(lines),
        refs=[
            ref(block, "grounded in", by_id[block].text if block in by_id else "")
            for block in target.block_ids
        ],
    )


@_never_raises
def record_board(trace: DevTrace, item: Any) -> None:
    """A pre-written board note was drawn."""
    if trace.enabled:
        trace.record(BOARD, f"Board {item.id} drawn", detail=item.summary())


@_never_raises
def record_verdict(trace: DevTrace, *, said: str | None, kept: str, answer: str) -> None:
    """How a learner answer was judged: the model's verdict and the one code kept."""
    if trace.enabled:
        trace.record(
            VERDICT,
            f"Verdict {kept}" + (f" (model said {said})" if said and said != kept else ""),
            detail=f'learner: "{clip(answer, int(TRACE["maxRefTextChars"]))}"',
        )


@_never_raises
def record_decision(trace: DevTrace, beat: Any) -> None:
    """The academic decision a turn was given: the accepted verdict, the action code chose
    and whether it counts as an attempt. A turn with no private assessment (a request for
    the question again, a replay) has none, and records only that."""
    if not trace.enabled:
        return
    assessment = getattr(beat, "assessment", None)
    decision = getattr(beat, "decision", None)
    if assessment is None or decision is None:
        trace.record(VERDICT, "No academic decision", detail=f"turn {getattr(beat, 'kind', '?')}")
        return
    trace.record(
        VERDICT, "Academic decision accepted",
        detail=(
            f"verdict={assessment.verdict}; action={decision.action}; "
            f"result={decision.result}; reason={assessment.reason}; "
            f"counts_attempt={decision.counts_attempt}"
        ),
    )


__all__ = [
    "DevTrace",
    "record_beat",
    "record_blueprint",
    "record_board",
    "record_decision",
    "record_paragraphs",
    "record_verdict",
]
