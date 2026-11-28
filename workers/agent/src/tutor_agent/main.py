"""LiveKit worker dispatch.

A dispatch is one of two jobs. A prepare job has no learner: it prepares one published
lesson and leaves. Every other dispatch is a lesson: the launch names the prepared lesson
the session is pinned to, and ``livekit_session.run_livekit_agent_session`` teaches it
through LiveKit's ``AgentSession``, which owns streaming speech, interruption and playout.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from tutor_agent.config import Settings, _is_loopback, get_settings
from tutor_agent.health import check_or_exit
from tutor_agent.limits import LESSON

log = logging.getLogger("tutor-agent")


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "AGENTS.md").is_file():
            return parent
    return Path.cwd()


load_dotenv(_repo_root() / ".env")


async def entrypoint(ctx: Any) -> None:
    """One job, one room: prepare a lesson, or teach the one the launch names."""
    settings = get_settings()
    from tutor_agent.launch import resolve_job_handoff

    settings.validate_runtime()
    from tutor_agent.lesson.central import prepare_job

    lesson = prepare_job(getattr(getattr(ctx, "job", None), "metadata", ""))
    if lesson is not None:
        await prepare_lesson_job(ctx, settings, lesson)
        return
    handoff = await resolve_job_handoff(ctx, settings)
    if handoff.launch.lesson is None:
        # The worker teaches a prepared lesson by reference and nothing else: a launch
        # without one is refused here, before a room is joined.
        log.error(
            "dispatch refused: launch names no lesson session=%s tenant=%s",
            handoff.session_id,
            handoff.tenant_id,
        )
        ctx.shutdown("launch names no lesson")
        return
    from tutor_agent.livekit_session import run_livekit_agent_session

    await run_livekit_agent_session(
        ctx,
        settings=settings,
        handoff=handoff,
    )


async def prepare_lesson_job(ctx: Any, settings: Any, lesson: Any) -> None:
    """A job with no learner: prepare one lesson for everyone who will open it later.

    The same steps a session runs when it is the first to open an unprepared lesson, under
    the same lease, so publishing and a first learner can never both compile it.
    """
    from tutor_agent.lesson.central import LessonStore, central_lesson
    from tutor_agent.lesson.compiler import CompileError
    from tutor_agent.plugins.compiler_llm import build_compiler_model
    from tutor_agent.plugins.media_understanding import MediaUnderstanding

    await ctx.connect()
    owner = f"prepare-{getattr(getattr(ctx, 'job', None), 'id', '') or lesson.version[:12]}"
    try:
        await central_lesson(
            lesson,
            store=LessonStore(settings),
            owner=owner,
            understanding=MediaUnderstanding(settings),
            model_factory=lambda: build_compiler_model(settings),
        )
    except CompileError as error:
        log.warning("lesson prepare failed id=%s: %s", lesson.lesson_id, error)
    finally:
        ctx.shutdown("lesson prepare finished")


def prepare_livekit_runtime() -> tuple[Any, Any]:
    """Register provider plugins on the main thread before jobs are spawned."""
    from livekit.agents import WorkerOptions, cli

    from tutor_agent.plugins import register_livekit_plugins

    register_livekit_plugins()

    # The end-of-turn model registers an inference runner; that has to happen in
    # the main process before job processes fork, or the model is never loaded.
    try:
        from livekit.plugins import turn_detector  # noqa: F401
    except ImportError:  # pragma: no cover - optional plugin
        log.warning("livekit-plugins-turn-detector not installed; turn detection falls back to stt")

    return WorkerOptions, cli


class PrepareAdmission:
    """How many prepare jobs this worker takes at once, decided in the main process.

    A prepare job compiles a lesson with the model and runs beside the lessons being
    taught. Above ``LIMITS.lesson.prepare.maxConcurrentJobs`` a dispatch is rejected: the
    SFU offers it to another worker, and if none takes it the publisher's next status poll
    dispatches it again. A lesson job is always admitted. An accepted prepare job is
    forgotten after ``ttl`` seconds, which the lease bounds, so a job that died quietly
    never holds a slot for good.
    """

    def __init__(self, cap: int, ttl: float) -> None:
        self.cap = cap
        self.ttl = ttl
        self._taken: dict[str, float] = {}

    def running(self, now: float) -> int:
        self._taken = {k: t for k, t in self._taken.items() if now - t < self.ttl}
        return len(self._taken)

    def admit(self, job_id: str, metadata: str, now: float | None = None) -> bool:
        from tutor_agent.lesson.central import prepare_job

        if prepare_job(metadata) is None:
            return True
        now = time.monotonic() if now is None else now
        if self.running(now) >= self.cap:
            return False
        self._taken[job_id] = now
        return True

    def finished(self, job_id: str) -> None:
        self._taken.pop(job_id, None)


def prepare_admission() -> PrepareAdmission:
    prepare = LESSON["prepare"]
    return PrepareAdmission(int(prepare["maxConcurrentJobs"]), float(prepare["leaseSeconds"]) * 2)


def make_request_fnc(admission: PrepareAdmission) -> Any:
    """LiveKit asks before each job: a prepare job past the cap is rejected."""

    async def request_fnc(request: Any) -> None:
        job = getattr(request, "job", None)
        if admission.admit(str(getattr(job, "id", "")), str(getattr(job, "metadata", "") or "")):
            await request.accept()
        else:
            log.info("prepare dispatch rejected: %d prepare job(s) already running", admission.cap)
            await request.reject()

    return request_fnc


def _local_lesson_load(worker: Any) -> float:
    """Advertise local lesson occupancy, not whole-laptop CPU contention.

    The SFU applies its own CPU-load cutoff even when the SDK's threshold is
    infinite. Idle/full occupancy lets an idle worker on a busy laptop receive a job.
    """
    return float(bool(worker.active_jobs))


def worker_capacity_options(settings: Settings) -> dict[str, Any]:
    options: dict[str, Any] = {}
    if settings.worker_load_threshold is not None:
        options["load_threshold"] = settings.worker_load_threshold
    if settings.worker_idle_processes is not None:
        options["num_idle_processes"] = settings.worker_idle_processes
    if _is_loopback(settings.livekit_url):
        options["load_fnc"] = _local_lesson_load
    return options


def worker_options(settings: Settings) -> dict[str, Any]:
    """What the worker is started with. Logging is LiveKit's alone: its CLI puts one handler
    on the root logger (JSON on stdout in production) at ``LOG_LEVEL``, and job processes
    forward their records to it. A second root handler here would print every record again,
    on stderr, which a host such as Railway reads as an error."""
    opts: dict[str, Any] = {
        "entrypoint_fnc": entrypoint,
        "agent_name": settings.livekit_agent_name,
        "log_level": settings.log_level,
    }
    if settings.livekit_worker_port is not None:
        opts["port"] = settings.livekit_worker_port
        opts["host"] = "0.0.0.0"
    opts["request_fnc"] = make_request_fnc(prepare_admission())
    opts.update(worker_capacity_options(settings))
    return opts


def main() -> None:
    settings = get_settings()
    check_or_exit()
    WorkerOptions, cli = prepare_livekit_runtime()
    cli.run_app(WorkerOptions(**worker_options(settings)))


if __name__ == "__main__":
    main()
