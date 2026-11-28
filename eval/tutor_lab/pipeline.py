"""Harness 1 — the PDF pipeline: source → blocks → compiled lesson plan, scored.

Prepares the lesson as the worker prepares a claimed one (``prepare_lesson``): each picture
is loaded from the file the ingest stored it in and described by production's understanding
(``MediaUnderstanding``, the teaching model's provider), then the plan is compiled with what
each picture shows. Each file is understood once however many compiles prepare it, as
production understands a document version once. Prepares and compiles the same source
``--runs`` times (a compile is cached per document in production,
so run-to-run variance is what decides whether that one cached lesson is a good one) and
scores each Blueprint v3 plan the way the A/B's compile gate reads it (REDESIGN 6.4, 1): a
compile the compiler refused, ``validate_v3``'s problems (none means it may be taught), and
the targets a failed call degraded (``usage.degraded``/``degradedBy``: taught from their own
blocks with no check). Beside them, what a curriculum lead would check: every section with
a treatment and a reason, nothing skipped that is taught nowhere else, each target's chunks
and checks, the deciding checks it lacks (``check_gaps``), the document's questions asked,
its pictures placed, how alike two compiles are, and what it cost. Every model call of a run
is kept beside its plan (``calls-<n>.jsonl``) so a finding can be traced to the reply, with
the pages it was compiled from (``sources-<n>.json``, each picture's ``about`` filled), and
every describe call in ``describe-calls.jsonl``. A v2 plan is its own tree's to score: this
tree's compiler writes v3 only.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from eval.tutor_lab.common import lesson_source, load_lesson, out_dir, settings, write_json


class RecordingModel:
    """The compiler's model, with every call's stage, request and reply written to a file."""

    def __init__(self, model: Any, path: Path) -> None:
        self.model = model
        self.path = path
        self.path.write_text("", encoding="utf-8")

    async def __call__(self, system, messages, *, stage, report):
        request = messages[-1]["content"]
        # The conversation's first message names the target an author or review call is
        # for, so a recorded run can be replayed call by call.
        named = re.search(r"(?:WRITE TARGET|^TARGET) (t\d+)", messages[0]["content"], re.M)
        target = named.group(1) if named else ""
        try:
            reply = await self.model(system, messages, stage=stage, report=report)
        except Exception as error:
            self._write({"stage": stage, "target": target, "request": request,
                         "error": repr(error)})
            raise
        self._write({"stage": stage, "target": target, "request": request, "reply": reply})
        return reply

    def _write(self, entry: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")


class RecordedMedia:
    """The lesson's stored files and production's understanding of them: ``load_asset``
    reads a picture's file as the worker reads a stored one, and ``describe`` and
    ``transcribe`` call ``understanding`` once per file however many compiles prepare it,
    every call written to ``path`` with what it returned (an error by its type only: a
    provider's message can carry a credential). A file that could not be understood fails
    the same way for every compile."""

    def __init__(
        self, assets: Mapping[str, Mapping[str, Any]], understanding: Any, path: Path
    ) -> None:
        self.assets = assets
        self.understanding = understanding
        self.path = path
        self.path.write_text("", encoding="utf-8")
        self.calls = 0
        self._outcomes: dict[tuple[str, str], tuple[Any, Exception | None]] = {}
        #: The media ids each stored file is, by its digest: the understanding sees bytes.
        self._media: dict[str, list[str]] = {}
        for asset in assets.values():
            self._media.setdefault(str(asset.get("sha256") or ""), []).append(
                str(asset.get("mediaId") or "")
            )

    @property
    def usage(self) -> dict[str, Any]:
        """What the understanding's calls used (``MediaUnderstanding.usage``)."""
        return dict(getattr(self.understanding, "usage", None) or {})

    async def load_asset(self, asset_id: str) -> tuple[str, bytes]:
        stored = self.assets[asset_id]
        data = await asyncio.to_thread(Path(str(stored["file"])).read_bytes)
        return str(stored["mimeType"]), data

    async def describe(self, data: bytes, mime_type: str) -> str:
        return await self._once("describe", data, mime_type)

    async def locate(self, data: bytes, mime_type: str, about: str) -> Any:
        """A chart's features for the tutor to ring (``MediaUnderstanding.locate``), once per
        file and description, written to ``path`` with the features kept and dropped."""
        locate = getattr(self.understanding, "locate", None)
        if not callable(locate):
            return None
        digest = hashlib.sha256(data).hexdigest()
        key = ("locate", hashlib.sha256((digest + about).encode("utf-8")).hexdigest())
        if key not in self._outcomes:
            self.calls += 1
            record = {"call": self.calls, "how": "locate", "media": self._media.get(digest, [])}
            try:
                located = await locate(data, mime_type, about)
            except Exception as error:  # noqa: BLE001 - prepare reads it, as production does
                self._outcomes[key] = (None, error)
                self._write({**record, "errorType": type(error).__name__})
            else:
                self._outcomes[key] = (located, None)
                self._write({
                    **record,
                    "kind": getattr(located, "kind", None),
                    "rings": [f.plan() for f in getattr(located, "features", [])],
                    "dropped": [list(r) for r in getattr(located, "rejected", [])],
                })
        located, error = self._outcomes[key]
        if error is not None:
            raise error
        return located

    async def transcribe(self, data: bytes, mime_type: str) -> str:
        return await self._once("transcribe", data, mime_type)

    async def _once(self, how: str, data: bytes, mime_type: str) -> str:
        key = (how, hashlib.sha256(data).hexdigest())
        if key not in self._outcomes:
            self.calls += 1
            record = {"call": self.calls, "how": how, "media": self._media.get(key[1], []),
                      "mimeType": mime_type, "bytes": len(data)}
            try:
                about = await getattr(self.understanding, how)(data, mime_type)
            except Exception as error:  # noqa: BLE001 - prepare reads it, as production does
                self._outcomes[key] = ("", error)
                self._write({**record, "errorType": type(error).__name__})
            else:
                self._outcomes[key] = (about, None)
                self._write({**record, "about": about})
        about, error = self._outcomes[key]
        if error is not None:
            raise error
        return about

    def _write(self, entry: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def report(self) -> dict[str, Any]:
        """The calls, the files not understood, what they used and what the descriptions
        cost: production's describe row (``describe_row``), priced as a session prices it
        (``usage.price_llm``)."""
        from tutor_agent.usage import price_llm

        describe_row = getattr(self.understanding, "describe_row", None)
        row = describe_row() if callable(describe_row) else None
        usd = 0.0 if row is None else price_llm(row)["meteredUsd"]
        return {
            "calls": self.calls,
            "notUnderstood": sorted(
                media for (_, digest), (_, error) in self._outcomes.items()
                if error is not None for media in self._media.get(digest, [])
            ),
            **self.usage,
            "provider": (row or {}).get("provider"),
            "model": (row or {}).get("model"),
            "usd": round(usd, 4) if usd is not None else None,
        }


async def prepare(lesson: Any, *, model: Any, media: RecordedMedia) -> Any:
    """``lesson`` (``ingest.Ingested``) prepared as the worker prepares a claimed lesson
    (``prepare_lesson``): every picture loaded from its stored file and described, then the
    plan compiled with what each shows. The blueprint carries what understanding used and
    the media warnings, as ``central._prepare`` stores it. Raises ``CompileError`` as
    production does: for a file that cannot be read, or a plan the compiler refuses."""
    from tutor_agent.lesson.prepare import prepare_lesson

    prepared = await prepare_lesson(
        lesson.sources, title=lesson.title, locale=lesson.locale,
        load_asset=media.load_asset, understanding=media, model=model, document=lesson.ir,
    )
    prepared.blueprint.usage["media"] = media.usage
    if prepared.warnings:
        prepared.blueprint.usage["mediaWarnings"] = prepared.warnings
    return prepared


def _usd(usage: dict[str, Any]) -> float | None:
    """What the compile's tokens cost at the preparation model's rate (``cost.modelRates``):
    the model that compiles, ``session.providers.prepare`` or PREPARE_LLM_PROVIDER's."""
    from tutor_agent.limits import LIMITS

    from eval.tutor_lab.common import settings

    configured = settings()
    provider, model = configured.prepare_provider, configured.prepare_model_name
    rate = next(
        (r for r in LIMITS["cost"]["modelRates"]
         if r["provider"] == provider and r["model"] == model),
        None,
    )
    if rate is None:
        return None
    million = float(LIMITS["cost"]["tokensPerMillion"])
    cached = float(usage.get("cachedTokens") or 0)
    fresh = float(usage.get("promptTokens") or 0) - cached
    return round(
        (fresh * rate["inputUsdPerMillionTokens"]
         + cached * rate["cachedInputUsdPerMillionTokens"]
         + float(usage.get("completionTokens") or 0) * rate["outputUsdPerMillionTokens"])
        / million,
        4,
    )


def _shared(blueprint: Any, source: Any) -> dict[str, Any]:
    """What every plan is scored on beside its chunks and checks: its sections, what it
    skips, and what the compile cost."""
    from tutor_agent.lesson.text import word_count

    known = source.by_id()
    sections = blueprint.sections
    words = {pid: word_count(p.text) for pid, p in known.items()}
    total_words = sum(words.values())
    skipped = [b for s in sections if s.skipped for b in s.block_ids]
    usage = blueprint.usage
    return {
        "targets": len(blueprint.targets),
        "gist": blueprint.gist,
        "warnings": blueprint.warnings,
        # The pictures and recordings the lesson is taught without (``prepare_lesson``).
        "mediaWarnings": list((blueprint.usage or {}).get("mediaWarnings") or []),
        "compile": {
            **{k: usage.get(k) for k in (
                "wallSeconds", "calls", "promptTokens", "cachedTokens", "completionTokens",
                "repaired", "byStage",
            )},
            "usd": _usd(usage),
        },
        "sections": {
            "count": len(sections),
            "treatments": dict(Counter(s.treatment for s in sections)),
            "withReason": sum(1 for s in sections if s.reason.strip()),
            "list": [
                {"blocks": f"{s.block_ids[0]}-{s.block_ids[-1]}", "heading": s.heading,
                 "treatment": s.treatment, "reason": s.reason, "targets": s.target_ids}
                for s in sections
            ],
        },
        "coverage": {
            "blocks": len(known),
            "skipped": skipped,
            "skippedWordShare": round(sum(words.get(b, 0) for b in skipped) / total_words, 3)
            if total_words else 0,
        },
    }


def _question_blocks(blueprint: Any, source: Any) -> list[str]:
    """The reader's question blocks outside the tasks."""
    from tutor_agent.lesson.blueprint import block_role

    tasks = {b for t in blueprint.targets for b in t.task_block_ids}
    return [p.id for p in source.paragraphs
            if p.kind != "heading" and block_role(p) == "question" and p.id not in tasks]


def score_v3(blueprint: Any, source: Any) -> dict[str, Any]:
    """A v3 plan: ``validate_v3``'s problems (none means it may be taught), the deciding
    checks it lacks (``check_gaps``: warnings), and per target its chunks, the kinds of its
    checks and examples, its document questions and tasks; the document's question blocks
    it asks word for word, and its pictures shown as an instance or with a question."""
    from tutor_agent.lesson.blueprint import check_gaps, validate_v3

    targets = []
    for target in blueprint.targets:
        targets.append({
            "id": target.id, "kind": target.kind, "capability": target.capability,
            "evidence": target.evidence, "displayTitle": target.display_title,
            "sourceHeading": target.source_heading, "bridge": target.bridge,
            "chunks": len(target.chunks),
            "chunksWithCheck": sum(1 for c in target.chunks if c.check or c.checked_by),
            "checks": dict(Counter(check.kind for check in target.checks())),
            "targetCheck": target.target_check is not None,
            "examples": dict(Counter(example.kind for example in target.examples())),
            "cases": dict(Counter(case.kind for case in target.cases())),
            "documentQuestions": len(target.document_questions),
            "misconceptions": len(target.misconceptions),
            "tasks": [task.id for task in target.tasks],
        })
    # Each picture is placed once (V14): as a chunk's example or a check's practice case,
    # with a document question, or as a task's stimulus; a worked example's picture may be
    # an example or a case as well.
    instances = {m for t in blueprint.targets for x in t.instances() for m in x.media}
    placed = instances | {m for t in blueprint.targets for q in t.document_questions
                          for m in q.media}
    for task in blueprint.tasks():
        placed |= set(task.stimulus.media) | {m for item in task.items for m in item.media}
    images = {item.id for item in source.media if item.kind == "image"}
    return {
        **_shared(blueprint, source),
        "shape": 3,
        "validation": validate_v3(blueprint, source),
        "degraded": degraded(blueprint),
        "checkGaps": check_gaps(blueprint),
        "chunks": {
            "count": sum(t["chunks"] for t in targets),
            "withCheck": sum(t["chunksWithCheck"] for t in targets),
            "targetsWithCheck": sum(1 for t in targets if t["targetCheck"]),
        },
        "documentQuestions": {
            "blocks": len(_question_blocks(blueprint, source)),
            "askedAsPractice": sum(len(t.document_questions) for t in blueprint.targets),
        },
        "figures": {"total": len(images), "inPlace": len(images & placed),
                    "asInstance": len(images & instances)},
        "targetList": targets,
    }


def degraded(blueprint: Any) -> dict[str, Any]:
    """What a failed call left in the plan (``usage.degraded``, ``usage.degradedBy``): each
    reason, and the targets they name, which are taught from their own blocks with no check
    (the A/B's compile gate: no target degraded by a failed call). A reason that names no
    target (the welcome, the opening's review) is reported and degrades no target."""
    usage = blueprint.usage or {}
    reasons = [str(reason) for reason in usage.get("degradedBy") or []]
    known = [target.id for target in blueprint.targets]
    named = {reason.split(":", 1)[0].strip() for reason in reasons if ":" in reason}
    return {
        "degraded": bool(usage.get("degraded")) or bool(reasons),
        "degradedBy": reasons,
        "targets": [target for target in known if target in named],
    }


def score(blueprint: Any, source: Any) -> dict[str, Any]:
    """A compiled plan, scored (``score_v3``): this tree's compiler writes Blueprint v3
    only; arm A of the A/B scores its v2 plans with its own tree's harness."""
    return score_v3(blueprint, source)


def compile_gate(runs: list[dict[str, Any]], refused: list[str]) -> dict[str, Any]:
    """What the A/B's compile gate reads of one document's compiles (REDESIGN 6.4, 1):
    every compile succeeded, ``validate_v3`` passed on each plan, and no target was
    degraded by a failed call."""
    problems = sum(len(run["validation"]) for run in runs)
    targets = sorted({t for run in runs for t in run["degraded"]["targets"]})
    return {
        "runs": len(runs), "refused": len(refused), "problems": problems,
        "degradedTargets": targets,
        "degradedBy": [reason for run in runs for reason in run["degraded"]["degradedBy"]],
        "passed": bool(runs) and not refused and not problems and not targets,
    }


def print_v3(number: int, scored: dict[str, Any]) -> None:
    """One v3 compile on one line; ``report.json`` holds the detail."""
    c, chunks, questions = scored["compile"], scored["chunks"], scored["documentQuestions"]
    print(
        f"run {number}: {scored['targets']} targets, {chunks['count']} chunks "
        f"({chunks['withCheck']} with a check), {chunks['targetsWithCheck']} target checks; "
        f"{scored['sections']['count']} sections {scored['sections']['treatments']} in "
        f"{c['wallSeconds']}s ({c['calls']} calls, {c['promptTokens']} in / "
        f"{c['completionTokens']} out tokens, ${c['usd']}); repaired {c['repaired']}; "
        f"problems={len(scored['validation'])} warnings={len(scored['warnings'])} check gaps="
        f"{len(scored['checkGaps'])} degraded targets="
        f"{scored['degraded']['targets'] or 'none'}; skipped "
        f"{scored['coverage']['skippedWordShare']:.0%} of "
        f"words; document questions asked {questions['askedAsPractice']}/{questions['blocks']};"
        f" figures in place {scored['figures']['inPlace']}/{scored['figures']['total']}"
    )
    for problem in scored["validation"]:
        print(f"  problem  {problem}")
    for warning in scored.get("mediaWarnings") or []:
        print(f"  media    {warning}")
    for reason in scored["degraded"]["degradedBy"]:
        print(f"  degraded {reason}")


def _treatment_by_block(run: dict[str, Any], order: list[str]) -> dict[str, str]:
    at = {pid: n for n, pid in enumerate(order)}
    found = {}
    for section in run["sections"]["list"]:
        first, last = section["blocks"].split("-")
        for pid in order[at[first] : at[last] + 1]:
            found[pid] = section["treatment"]
    return found


def _agreement(runs: list[dict[str, Any]], order: list[str]) -> dict[str, float] | None:
    """How alike the compiles are: best-match capability similarity, and the share of
    blocks given the same treatment."""
    from tutor_agent.lesson.text import similarity

    if len(runs) < 2:
        return None
    capability, treatment = [], []
    for i, a in enumerate(runs):
        for b in runs[i + 1 :]:
            mine = [t["capability"] for t in a["targetList"]]
            theirs = [t["capability"] for t in b["targetList"]]
            best = [max(similarity(x, y) for y in theirs) for x in mine]
            capability.append(sum(best) / len(best))
            left, right = _treatment_by_block(a, order), _treatment_by_block(b, order)
            treatment.append(sum(left[k] == right.get(k) for k in left) / len(left))
    return {
        "capability": round(sum(capability) / len(capability), 2),
        "treatment": round(sum(treatment) / len(treatment), 2),
    }


async def run(args: Any) -> int:
    from tutor_agent.plugins.compiler_llm import build_compiler_model
    from tutor_agent.plugins.media_understanding import MediaUnderstanding

    lesson = load_lesson(args)
    folder = out_dir("pipeline", args.name)
    model = build_compiler_model(settings())
    media = RecordedMedia(
        lesson.assets, MediaUnderstanding(settings()), folder / "describe-calls.jsonl"
    )
    return await compile_runs(lesson, runs=args.runs, folder=folder, model=model, media=media)


async def compile_runs(
    lesson: Any, *, runs: int, folder: Path, model: Any, media: RecordedMedia
) -> int:
    """``lesson`` prepared and compiled ``runs`` times into ``folder``, each plan scored."""
    from tutor_agent.lesson.compiler import CompileError

    # The blocks are the pages' text, whatever the pictures show.
    blocks = lesson_source(lesson).paragraphs
    write_json(
        folder / "blocks.json",
        [{"id": p.id, "source": p.source_id, "kind": p.kind, "text": p.text} for p in blocks],
    )
    scored_runs: list[dict[str, Any]] = []
    refused: list[str] = []
    for index in range(runs):
        recorder = RecordingModel(model, folder / f"calls-{index + 1}.jsonl")
        try:
            prepared = await prepare(lesson, model=recorder, media=media)
        except CompileError as error:
            refused.append(str(error))
            print(f"run {index + 1}: REFUSED: {error}")
            continue
        blueprint = prepared.blueprint
        (folder / f"blueprint-{index + 1}.json").write_text(
            blueprint.model_dump_json(by_alias=True, indent=2), encoding="utf-8"
        )
        # The lesson row's sources after prepare: what ``lesson`` teaches the plan from.
        write_json(folder / f"sources-{index + 1}.json", prepared.sources)
        scored = score(blueprint, lesson_source(lesson, prepared.sources))
        scored_runs.append(scored)
        print_v3(index + 1, scored)
    described = media.report()
    print(
        f"describe {described['calls']} calls, {described.get('describePromptTokens', 0)} in / "
        f"{described.get('describeCompletionTokens', 0)} out tokens, ${described['usd']}; "
        f"not understood {described['notUnderstood'] or 'none'}"
    )
    agreement = _agreement(scored_runs, [p.id for p in blocks])
    if agreement:
        print(f"agreement across runs: {agreement}")
    gate = compile_gate(scored_runs, refused)
    print(
        f"compile  {gate['runs']} plans, {gate['refused']} refused, {gate['problems']} "
        f"validate_v3 problems, degraded targets {gate['degradedTargets'] or 'none'}: "
        + ("PASS" if gate["passed"] else "FAIL")
    )
    write_json(
        folder / "report.json",
        {"source": lesson.title, "runs": scored_runs, "refused": refused,
         "describe": described, "agreement": agreement, "compileGate": gate},
    )
    print(f"report: {folder}")
    return 0 if gate["passed"] else 1


def main(args: Any) -> int:
    return asyncio.run(run(args))
