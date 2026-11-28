"""Shared plumbing: load the worker, turn a source into paragraphs, call the tutor model."""

from __future__ import annotations

import json
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from eval.tutor_lab.runtime import REPO_ROOT, load_worker_runtime

OUT_ROOT = REPO_ROOT / "tmp" / "tutor-lab"
SCENARIOS = Path(__file__).parent / "scenarios"


def out_dir(kind: str, name: str | None) -> Path:
    stamp = time.strftime("%Y%m%dT%H%M%S")
    path = OUT_ROOT / kind / (name or stamp)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )


def pct(values: list[float | None], q: float) -> float | None:
    ordered = sorted(value for value in values if value is not None)
    if not ordered:
        return None
    return round(ordered[min(len(ordered) - 1, int(q * (len(ordered) - 1) + 0.5))], 2)


def median(values: list[float]) -> float | None:
    return round(statistics.median(values), 2) if values else None


def load_blueprint(path: str | Path) -> Any:
    """The compiled lesson at ``path`` (``pipeline``'s ``blueprint-<n>.json``), a
    ``BlueprintV3``: the only plan this tree teaches. Another arm's v2 plan is read as
    stored, by ``naturalness.PlanView``, never taught here."""
    from tutor_agent.lesson.blueprint import BlueprintV3

    return BlueprintV3.model_validate_json(Path(path).read_text(encoding="utf-8"))


def load_lesson(args: Any) -> Any:
    """The lesson row for --pdf, through the real ingest (``ingest.Ingested``): its pages
    (only --source-id's, when given), its DocumentIR, and each picture's stored file."""
    load_worker_runtime()
    from eval.tutor_lab import ingest

    if not getattr(args, "pdf", None):
        raise SystemExit("give --pdf")
    ingested = ingest.ingest_pdf(Path(args.pdf), args.minutes, args.learner_name)
    if getattr(args, "source_id", None):
        ingested.sources = [s for s in ingested.sources if s.get("id") == args.source_id]
    return ingested


def lesson_source(ingested: Any, sources: list[dict[str, Any]] | None = None) -> Any:
    """The ``LessonSource`` of ``ingested``'s pages, or of ``sources`` (those pages with each
    picture's ``about`` filled by prepare), read as the worker compiles and teaches a lesson
    (``read_lesson``): from the DocumentIR's blocks."""
    from tutor_agent.lesson.source import read_lesson

    pages = ingested.sources if sources is None else sources
    return read_lesson(pages, ingested.ir, title=ingested.title, locale=ingested.locale)


def load_source(
    args: Any, sources: list[dict[str, Any]] | None = None
) -> tuple[Any, float, str]:
    """``(LessonSource, minutes, learner_name)`` from --pdf, through the real ingest; with
    ``sources`` (``compiled_sources``), the pages a compile prepared in place of the PDF's
    undescribed ones."""
    ingested = load_lesson(args)
    if sources is not None and getattr(args, "source_id", None):
        sources = [s for s in sources if s.get("id") == args.source_id]
    return lesson_source(ingested, sources), ingested.minutes, args.learner_name


def compiled_sources(blueprint: str | Path) -> list[dict[str, Any]] | None:
    """The pages a ``pipeline`` run prepared the plan at ``blueprint`` from, every picture's
    ``about`` as prepare filled it (``sources-<n>.json`` beside ``blueprint-<n>.json``): the
    lesson row's ``sources`` a session is taught from. ``None`` when there are none."""
    path = Path(blueprint)
    if not path.name.startswith("blueprint-"):
        return None
    found = path.with_name("sources-" + path.name.removeprefix("blueprint-"))
    return json.loads(found.read_text(encoding="utf-8")) if found.is_file() else None


def settings() -> Any:
    load_worker_runtime()
    from tutor_agent.config import get_settings

    return get_settings()


@dataclass
class Generation:
    text: str
    ttft: float | None
    first_sentence: float | None
    seconds: float
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    #: Prompt tokens written to a cache this call (billed above the plain input rate on
    #: Anthropic; DeepSeek reports none).
    cache_written_tokens: int = 0


class RecordingModel:
    """Persist each completed provider call before later protocol checks can fail.

    The local report includes the exact model context and output, plus usage. Provider
    exception messages are excluded because they can contain credentials.
    """

    def __init__(self, model: Any, path: Path, *, role: str) -> None:
        self.model, self.path, self.role = model, path, role
        self.name = model.name
        self.run_id = str(time.time_ns())
        self.calls = 0
        path.parent.mkdir(parents=True, exist_ok=True)

    def _write(self, record: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(record, ensure_ascii=False) + "\n")

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        self.calls += 1
        record = {
            "run": self.run_id, "role": self.role, "call": self.calls,
            "model": self.name, "messages": messages,
        }
        try:
            generation = await self.model(messages)
        except Exception as error:
            self._write({**record, "errorType": type(error).__name__})
            raise
        self._write({**record, **asdict(generation)})
        return generation


#: How thinking is turned off per Claude model: a voice turn cannot wait for reasoning.
_CLAUDE_THINKING_OFF = {
    "claude-haiku-5-5": {"type": "disabled"},
    "claude-sonnet-5-5": {"type": "between_tools"},
}


class ClaudeTutorModel:
    """A Claude model in the tutor's seat, called the way the session calls its model: the
    lesson's system prompt first (cached), then the history, then the turn card last. The
    learner and the fidelity judge stay on the session's own model (``TutorModel``), so a
    run with this model changes the tutor and nothing else.

    The card is sent as a mid-conversation system message when the learner has just
    spoken; a chained beat (the learner said nothing in between) carries it in a user
    message, since a system message must follow a user turn.
    """

    def __init__(self, model: str, *, effort: str = "low") -> None:
        import os

        import anthropic
        from dotenv import dotenv_values

        env = {**dotenv_values(REPO_ROOT / ".env"), **os.environ}
        # A key that is not scoped to a workspace must name one on every request.
        headers = (
            {"anthropic-workspace-id": env["ANTHROPIC_WORKSPACE_ID"]}
            if env.get("ANTHROPIC_WORKSPACE_ID")
            else None
        )
        self.client = anthropic.AsyncAnthropic(
            api_key=env.get("ANTHROPIC_API_KEY"), default_headers=headers
        )
        self.model = model
        self.effort = effort
        self.name = f"anthropic:{model}"

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        system: list[dict[str, Any]] = []
        turns: list[dict[str, str]] = []
        for role, content in messages:
            if role == "system" and not turns:
                system.append({"type": "text", "text": content})
            elif role == "system":
                last_role = turns[-1]["role"]
                turns.append(
                    {"role": "system", "content": content}
                    if last_role == "user"
                    else {"role": "user", "content": content}
                )
            else:
                turns.append({"role": role, "content": content})
        if system:
            system[0]["cache_control"] = {"type": "ephemeral"}
        if not turns or turns[0]["role"] != "user":
            turns.insert(0, {"role": "user", "content": "(The learner has joined the room.)"})
        # The history is a growing prefix: a breakpoint on its last turn (the card after it
        # changes every call) lets the next call read it from the cache, as DeepSeek does.
        history = [t for t in turns if t["role"] != "system"]
        if len(history) > 1:
            tail = history[-1] if turns[-1]["role"] == "system" else history[-2]
            tail["content"] = [
                {"type": "text", "text": tail["content"], "cache_control": {"type": "ephemeral"}}
            ]
        started = time.monotonic()
        text = ""
        ttft = first_sentence = None
        async with self.client.messages.stream(
            model=self.model,
            max_tokens=1024,
            system=system,
            messages=turns,
            thinking=_CLAUDE_THINKING_OFF.get(self.model, {"type": "adaptive"}),
            output_config={"effort": self.effort},
        ) as stream:
            async for event in stream:
                if event.type != "content_block_delta" or event.delta.type != "text_delta":
                    continue
                now = time.monotonic() - started
                ttft = now if ttft is None else ttft
                text += event.delta.text
                spoken = (
                    text.split("\n", 1)[-1]
                    if text.lstrip().upper().startswith("VERDICT")
                    else text
                )
                if first_sentence is None and any(m in spoken for m in (". ", "? ", "! ")):
                    first_sentence = now
            final = await stream.get_final_message()
        seconds = time.monotonic() - started
        usage = final.usage
        read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        written = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        return Generation(
            text,
            ttft,
            first_sentence if first_sentence is not None else seconds,
            seconds,
            int(usage.input_tokens) + read + written,
            read,
            int(usage.output_tokens),
            written,
        )


class TutorModel:
    """The session's conversational model (``build_llm_chain``), called as a session calls it."""

    def __init__(self) -> None:
        load_worker_runtime()
        import dataclasses

        from tutor_agent.plugins.llm_selection import (
            LLM,
            build_llm_chain,
            default_provider,
        )

        # The configured model, whatever DEEPSEEK_MODEL says in this shell: the lab
        # measures the model the lesson ships with.
        tuned = dataclasses.replace(settings(), deepseek_model=LLM["model"])
        provider = default_provider()
        self.llm = build_llm_chain(tuned, provider)
        self.name = f"{provider}:{tuned.deepseek_model}"

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        from livekit.agents import APIConnectOptions, llm
        from tutor_agent.limits import SESSION

        ctx = llm.ChatContext()
        for role, content in messages:
            ctx.add_message(role=role, content=content)
        limits = SESSION["llm"]
        options = APIConnectOptions(
            max_retry=int(limits["maxRetries"]),
            retry_interval=float(limits["retryIntervalSeconds"]),
            timeout=float(limits["requestTimeoutSeconds"]),
        )
        started = time.monotonic()
        text, usage = "", None
        ttft = first_sentence = None
        async with self.llm.chat(chat_ctx=ctx, conn_options=options) as stream:
            async for chunk in stream:
                now = time.monotonic() - started
                if chunk.usage is not None:
                    usage = chunk.usage
                if chunk.delta is not None and chunk.delta.content:
                    ttft = now if ttft is None else ttft
                    text += chunk.delta.content
                    spoken = (
                        text.split("\n", 1)[-1]
                        if text.lstrip().upper().startswith("VERDICT")
                        else text
                    )
                    if first_sentence is None and any(
                        m in spoken for m in (". ", "? ", "! ")
                    ):
                        first_sentence = now
        seconds = time.monotonic() - started
        return Generation(
            text,
            ttft,
            first_sentence if first_sentence is not None else seconds,
            seconds,
            int(getattr(usage, "prompt_tokens", 0) or 0),
            int(getattr(usage, "prompt_cached_tokens", 0) or 0),
            int(getattr(usage, "completion_tokens", 0) or 0),
        )
