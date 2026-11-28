"""Many real sessions against a local web app, at no cost: ``python -m eval.load.stack``.

Each learner is the real session (``run_livekit_agent_session``) on the wall clock, around it
the real-path harness's fake LiveKit and scripted model (``eval/tutor_lab/realpath.py``).
Nothing calls a provider and no room is opened. What a session sends the web app is real and
goes to a running web app: the lesson claim, the lesson status, the checkpoint read, claim,
join, saves and lease renewals, the turn journal and the session record.

Every one of those requests is timed attempt by attempt, by its kind; so is each session's
lesson work waiting behind earlier lesson work (``queue_wait``, ``tutor_agent/session_lanes``),
and this process's own event loop, so a slow answer from the web app can be told from a slow
harness. Sessions run ``--processes`` to a process: in production every session has a process
of its own, so a process here gets a thread pool as large as its sessions need.

``eval/load/stack.mjs`` seeds the sessions, runs this in the agent worker's image, samples the
web app and Postgres while it runs and writes the report. See ``eval/load/README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import contextvars
import json
import logging
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from multiprocessing import get_context
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit

from eval.tutor_lab import realpath as rp

log = logging.getLogger("tutor-lab.stack")

_monotonic = time.monotonic
#: The session whose code is running: the patches below find their harness through it.
CURRENT: contextvars.ContextVar[StackHarness] = contextvars.ContextVar("stack_harness")

#: The learner's answers, in turn; every few turns the learner asks for the last words again
#: and pauses the tutor, so a replay and the control lane run under load too (``script``).
ANSWERS = (
    "I have tried it twice. Fluency is my problem.",
    "A steady pace, I think.",
    "Because restarts break the flow for the listener.",
    "Pausing at the commas, so each group is one idea.",
    "I would keep going and not go back over the word.",
    "Steady reading sounds more confident than fast reading.",
)
AGAIN = {"intent": "again", "verdict": "uncertain", "reason": "non_answer", "evidence": ""}
#: Seconds a session may run past its script before it counts as hung.
OVERRUN_SECONDS = 240.0
#: The event loop's own probe: a sleep this long, and how late it wakes.
LAG_PROBE_SECONDS = 0.1


class WallClock:
    """The harness's clock, read from the real monotonic clock."""

    @property
    def now(self) -> float:
        return _monotonic()

    def __call__(self) -> float:
        return _monotonic()


def script(turns: int) -> list[rp.Step]:
    """``turns`` learner turns at the tutor's floor. In every six, the third asks for the
    last words again, right after an answer, while the lesson is on a question the private
    assessor reads (as ``eval/tutor_lab/scenarios/realpath/replay-under-saves.json``); before
    the fifth the learner pauses the tutor mid-sentence and resumes."""
    steps: list[rp.Step] = []
    for turn in range(turns):
        if turn % 6 == 2:
            steps.append(rp.say("Sorry, can you say that again?", assessment=AGAIN))
            continue
        if turn % 6 == 4:
            steps += [rp.pause(when="speaking", after=1.0), rp.resume(when="now", after=3.0)]
        steps.append(rp.say(ANSWERS[turn % len(ANSWERS)], after=2.0))
    return steps


# -- the web app, timed -----------------------------------------------------------------------


class _Answer:
    """A response as ``urlopen`` returns it, with its body already read: the time taken is
    the whole exchange."""

    def __init__(self, status: int, headers: Any, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self._body = body

    def read(self, size: int | None = -1) -> bytes:
        return self._body if size is None or size < 0 else self._body[:size]

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_exc: Any) -> bool:
        return False


def request_kind(request: Any) -> str:
    """What a request to the web app is: ``checkpoint.save``, ``journal``, ``record``, ..."""
    path = urlsplit(request.full_url).path
    if path.endswith("/checkpoint"):
        if request.get_method() == "GET":
            return "checkpoint.read"
        body = json.loads(request.data or b"{}")
        operation = str(body.get("operation", "unknown"))
        if operation == "save" and "checkpoint" not in body:
            return "checkpoint.lease"
        return f"checkpoint.{operation}"
    if path.endswith("/turns"):
        return "journal"
    if path.endswith("/lessons/claim"):
        return "lesson.claim"
    if path.endswith("/end"):
        return "record"
    if path.endswith("/lesson"):
        return "lesson.status"
    return path


def timed_urlopen(real: Any) -> Any:
    def urlopen(request: Any, *args: Any, **kwargs: Any) -> _Answer:
        harness = CURRENT.get(None)
        started = _monotonic()
        status = -1
        try:
            with real(request, *args, **kwargs) as response:
                body = response.read()
                status = int(response.status)
                return _Answer(status, response.headers, body)
        except HTTPError as error:
            status = error.code
            raise
        finally:
            if harness is not None:
                harness.timed(request, status, _monotonic() - started)

    return urlopen


# -- one learner ------------------------------------------------------------------------------


class StackHarness(rp.Harness):
    """The real-path harness for one of many sessions, on the wall clock, against the web
    app at ``plan["baseUrl"]``."""

    def __init__(self, plan: dict[str, Any], session: dict[str, str], latency: rp.Latency) -> None:
        super().__init__(None, latency, WallClock())  # type: ignore[arg-type]
        from tutor_agent.limits import LIVEKIT
        from tutor_agent.turn_metrics import TurnMetrics

        self.plan = plan
        self.session_id = session["sessionId"]
        self.student_id = session["studentId"]
        self.ctx.room.name = LIVEKIT["roomNameTemplate"].format(
            tenantId=plan["tenantId"], sessionId=self.session_id
        )
        self.metrics = TurnMetrics(self.session_id, clock=self.clock, write=lambda _line: None)
        #: (kind, seconds since the run began, milliseconds, HTTP status or -1, bytes sent)
        self.requests: list[tuple[str, float, float, int, int]] = []
        self.began: float | None = None
        self.ended: float | None = None
        self.outcome = "not started"

    def timed(self, request: Any, status: int, seconds: float) -> None:
        try:
            kind = request_kind(request)
        except Exception:  # noqa: BLE001 - an unreadable body is still a request
            kind = "unknown"
        at = _monotonic() - seconds - self.plan["epoch"]
        self.requests.append((kind, round(at, 3), round(seconds * 1000, 1), status,
                              len(request.data or b"")))

    def settings(self) -> Any:
        from tutor_agent.config import get_settings

        return replace(
            get_settings(),
            web_internal_url=self.plan["baseUrl"],
            worker_shared_secret=os.environ["WORKER_SHARED_SECRET"],
            turn_detection_mode="stt",
            dev_trace=False,
            dev_transcript_dir="",
        )

    def handoff(self) -> Any:
        from tutor_agent.launch import AgentDispatchHandoff
        from tutor_agent.limits import ENUMS, SESSION

        return AgentDispatchHandoff.model_validate({
            "contractVersion": SESSION["launchContractVersion"],
            "sessionId": self.session_id,
            "tenantId": self.plan["tenantId"],
            "studentId": self.student_id,
            "launch": {
                "contractVersion": SESSION["launchContractVersion"],
                "mode": ENUMS["mode"][0],
                "lessonPlanId": self.plan["lessonId"],
                "locale": ENUMS["locale"][0],
                "sessionDuration": {"value": 60, "unit": "minutes"},
                "student": {"id": self.student_id, "displayName": "Load Learner"},
                "lesson": {"lessonId": self.plan["lessonId"], "version": self.plan["version"]},
                "questions": [],
                "curriculum": {"lessonPlan": {"lessonPlanId": self.plan["lessonId"], "units": []}},
            },
        })

    def on_brain(self, event: str, fields: dict[str, Any]) -> None:
        self.brain.append((self.clock.now, event, fields))
        if event == "learner_turn":
            self.learner_turns.append(self.clock.now)
        elif event == "llm" and fields.get("phase") == "replay":
            self._replays.append(self.clock.now)
        elif event == "scripted" and fields.get("spoken"):
            self._scripted_pending = True

    def _packet(self, action: str, text: str = "") -> Any:
        from tutor_agent.limits import LIVEKIT
        from tutor_agent.publish import TOPIC_CONTROL

        body: dict[str, Any] = {
            "kind": "STUDENT_ACTION", "sessionId": self.session_id, "action": action,
            "syncEpochUs": str(int(time.time() * 1_000_000)),
        }
        if text:
            body["text"] = text
        identity = LIVEKIT["studentIdentityTemplate"].format(studentId=self.student_id)
        return SimpleNamespace(topic=TOPIC_CONTROL, data=json.dumps(body).encode(),
                               participant=SimpleNamespace(identity=identity))

    def result(self) -> dict[str, Any]:
        run = rp.RealPathRun(
            speeches=self.speeches, brain=self.brain, envelopes=self.envelopes, saves=[],
            crashes=self.crashes, journal=[], metrics=self.metrics.summary(),
            turns=list(self.metrics.totals.turns), problems=self.problems,
            learner_turns=self.learner_turns,
        )
        epoch = self.plan["epoch"]
        return {
            "sessionId": self.session_id,
            "outcome": self.outcome,
            "began": None if self.began is None else round(self.began - epoch, 3),
            "ended": None if self.ended is None else round(self.ended - epoch, 3),
            "requests": self.requests,
            "queueWaitsMs": [round(ms, 1) for ms in self.metrics.totals.queue_waits],
            "metrics": run.metrics,
            "gates": run.gates(),
            "replayHeardMs": [round(ms) for ms in run.replay_heard_ms],
            "pauseAckMs": [round(ms) for ms in run.pause_ack_ms],
            "speeches": len(self.speeches),
            "audible": sum(1 for s in self.speeches if s.audible is not None),
            "learnerTurns": len(self.learner_turns),
            "crashes": [{"where": c.where, "error": c.error} for c in self.crashes],
            "problems": self.problems[:20],
        }


class _Router(logging.Handler):
    """The brain logger's one handler for every session in this process: each line goes to
    its own session's harness and turn metrics."""

    def __init__(self, harnesses: dict[str, StackHarness]) -> None:
        super().__init__(level=logging.INFO)
        self.harnesses = harnesses

    def emit(self, record: logging.LogRecord) -> None:
        from tutor_agent.lesson.brain_log import RECORD_ATTRIBUTE

        carried = getattr(record, RECORD_ATTRIBUTE, None)
        if carried is None:
            return
        event, fields = carried
        harness = self.harnesses.get(str(fields.get("session", "")))
        if harness is None:
            return
        harness.on_brain(event, dict(fields))
        harness.metrics.handle(record)


class _Warnings(logging.Handler):
    """Warnings and errors the sessions log, kept with the session they name."""

    def __init__(self, harnesses: dict[str, StackHarness], spill: list[str]) -> None:
        super().__init__(level=logging.WARNING)
        self.harnesses = harnesses
        self.spill = spill

    def emit(self, record: logging.LogRecord) -> None:
        text = f"{record.levelname} {record.name}: {record.getMessage()}"
        harness = CURRENT.get(None)
        (harness.problems if harness is not None else self.spill).append(text)


@contextlib.contextmanager
def patched(harnesses: dict[str, StackHarness], spill: list[str]) -> Any:
    """Every session in the process shares these patches; each finds its own harness."""
    import livekit.agents
    from tutor_agent import checkpoint, livekit_session, record_writer, turn_journal
    from tutor_agent.lesson import central, status
    from tutor_agent.plugins import compiler_llm, media_understanding, tts_selection

    async def default_llm_node(_agent: Any, chat_ctx: Any, _tools: Any, _settings: Any):
        async for piece in CURRENT.get().model.node(chat_ctx):
            yield piece

    agent_class = type("StackAgent", (rp.FakeAgent,), {
        "default": SimpleNamespace(llm_node=default_llm_node),
    })

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    understanding = SimpleNamespace(describe_row=lambda: None, usage={"transcribedSeconds": 0.0})
    patches: list[tuple[Any, str, Any]] = [
        (livekit.agents, "Agent", agent_class),
        (livekit.agents, "AgentSession", lambda **kwargs: CURRENT.get()._session(**kwargs)),
        (livekit_session, "build_llm_chain", lambda *_a, **_k: SimpleNamespace()),
        (compiler_llm, "build_compiler_model", lambda *_a, **_k: None),
        (media_understanding, "MediaUnderstanding", lambda *_a, **_k: understanding),
        (tts_selection, "live_tts", lambda *_a, **_k: SimpleNamespace()),
        (tts_selection, "live_stt", lambda *_a, **_k: (SimpleNamespace(), None)),
        (tts_selection, "load_vad", lambda *_a, **_k: SimpleNamespace()),
        (tts_selection, "warm_batch_stt", nothing),
        (tts_selection, "sync_session_language", lambda *_a, **_k: None),
        (tts_selection, "reports_sentence_timings", lambda *_a, **_k: False),
    ]
    patches += [
        (module, "urlopen", timed_urlopen(module.urlopen))
        for module in (checkpoint, turn_journal, record_writer, central, status)
    ]
    saved = [(owner, name, getattr(owner, name)) for owner, name, _ in patches]
    brain_logger = logging.getLogger(rp.BRAIN_LOGGER)
    agent_logger = logging.getLogger("tutor-agent")
    router, warnings = _Router(harnesses), _Warnings(harnesses, spill)
    levels = (brain_logger.level, agent_logger.level)
    try:
        for owner, name, value in patches:
            setattr(owner, name, value)
        agent_logger.setLevel(logging.INFO)
        brain_logger.setLevel(logging.INFO)
        brain_logger.addHandler(router)
        agent_logger.addHandler(warnings)
        yield
    finally:
        for owner, name, value in saved:
            setattr(owner, name, value)
        brain_logger.removeHandler(router)
        agent_logger.removeHandler(warnings)
        brain_logger.setLevel(levels[0])
        agent_logger.setLevel(levels[1])


async def _learner(harness: StackHarness, steps: list[rp.Step], start_at: float,
                   settle: float) -> None:
    from tutor_agent.livekit_session import run_livekit_agent_session

    await asyncio.sleep(max(0.0, start_at - _monotonic()))
    harness.began = _monotonic()
    harness.outcome = "started"
    try:
        await run_livekit_agent_session(
            harness.ctx, settings=harness.settings(), handoff=harness.handoff()
        )
        if harness.session is None:
            harness.outcome = f"no session ({harness.ctx.shutdown_reason or 'not started'})"
            return
        every = harness.latency.stream_usage_every
        ticking = asyncio.create_task(rp._stream_usage(harness, every)) if every else None
        for step in steps:
            await harness.perform(step)
        await asyncio.sleep(settle)
        if ticking is not None:
            ticking.cancel()
        harness.outcome = "completed"
    except Exception:  # noqa: BLE001 - one learner's failure is its own result
        harness.outcome = "failed"
        harness.problem(f"learner failed: {traceback.format_exc()}")
    finally:
        if harness.session is not None:
            await harness.session.close()
        for callback in harness.ctx.shutdown_callbacks:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(callback(), 120)
        harness.ended = _monotonic()


async def _loop_lag(samples: list[float], stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    while not stop.is_set():
        before = loop.time()
        await asyncio.sleep(LAG_PROBE_SECONDS)
        samples.append(round((loop.time() - before - LAG_PROBE_SECONDS) * 1000, 1))


async def _run_slice(plan: dict[str, Any], harnesses: list[StackHarness],
                     offsets: list[float], steps: list[rp.Step]) -> list[float]:
    lag: list[float] = []
    stop = asyncio.Event()
    probe = asyncio.create_task(_loop_lag(lag, stop))
    budget = len(steps) * 60.0 + OVERRUN_SECONDS
    learners = []
    for harness, offset in zip(harnesses, offsets, strict=True):
        context = contextvars.copy_context()
        context.run(CURRENT.set, harness)
        coroutine = asyncio.wait_for(
            _learner(harness, steps, plan["epoch"] + offset, plan["settleSeconds"]),
            offset + budget,
        )
        learners.append(asyncio.create_task(coroutine, context=context))
    for harness, outcome in zip(
        harnesses, await asyncio.gather(*learners, return_exceptions=True), strict=True
    ):
        if isinstance(outcome, TimeoutError):
            harness.outcome = "hung"
        elif isinstance(outcome, BaseException):
            harness.outcome = f"failed: {type(outcome).__name__}"
    stop.set()
    await probe
    return lag


def run_slice(plan: dict[str, Any], index: int) -> dict[str, Any]:
    """One process's share of the sessions: every ``processes``-th, from ``index``."""
    import psutil

    # The sessions' brain lines are read by the router, not printed: the console gets warnings.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    for handler in logging.getLogger().handlers:
        handler.setLevel(logging.WARNING)
    sessions = plan["sessions"][index::plan["processes"]]
    offsets = [
        plan["rampSeconds"] * (index + plan["processes"] * i) / max(1, len(plan["sessions"]))
        for i in range(len(sessions))
    ]
    latency = replace(rp.Latency(), **plan.get("latency", {}))
    steps = script(int(plan["turns"]))
    harnesses = [StackHarness(plan, session, latency) for session in sessions]
    by_id = {h.session_id: h for h in harnesses}
    spill: list[str] = []
    process = psutil.Process()
    cpu_before = process.cpu_times()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    # In production each session is a process with a pool of its own; here one pool serves
    # them all, sized so no request waits for a thread.
    loop.set_default_executor(ThreadPoolExecutor(max_workers=len(sessions) * 4 + 4))
    began = _monotonic()
    try:
        with patched(by_id, spill):
            lag = loop.run_until_complete(_run_slice(plan, harnesses, offsets, steps))
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
    finally:
        loop.close()
    cpu_after = process.cpu_times()
    wall = _monotonic() - began
    return {
        "process": index,
        "wallSeconds": round(wall, 1),
        "cpuSeconds": round(
            (cpu_after.user + cpu_after.system) - (cpu_before.user + cpu_before.system), 2
        ),
        "rssBytes": process.memory_info().rss,
        "loopLagMs": lag,
        "unattributedWarnings": spill[:20],
        "sessions": [harness.result() for harness in harnesses],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m eval.load.stack",
        description="Run many real sessions against a local web app (eval/load/stack.mjs "
        "seeds them and reads the report). No provider is called.",
    )
    parser.add_argument("--plan", type=Path, required=True, help="the plan stack.mjs wrote")
    parser.add_argument("--out", type=Path, required=True, help="where to write the result")
    args = parser.parse_args()
    if not os.environ.get("WORKER_SHARED_SECRET"):
        raise SystemExit("WORKER_SHARED_SECRET must be set: the web app's internal routes need it")
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    # Every process measures from the same instant: the monotonic clock is the host's.
    plan["epoch"] = _monotonic() + float(plan.get("startDelaySeconds", 2.0))
    processes = int(plan["processes"])
    with get_context("spawn").Pool(processes) as pool:
        slices = pool.starmap(run_slice, [(plan, index) for index in range(processes)])
    args.out.write_text(json.dumps({"plan": {k: v for k, v in plan.items() if k != "sessions"},
                                    "processes": slices}), encoding="utf-8")
    sessions = [s for one in slices for s in one["sessions"]]
    done = sum(1 for s in sessions if s["outcome"] == "completed")
    print(f"{done}/{len(sessions)} sessions completed; result: {args.out}")
    return 0 if done == len(sessions) else 1


if __name__ == "__main__":
    raise SystemExit(main())
