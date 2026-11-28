"""The session's lanes, its turn identity and the one boundary a failed turn lands on.

A live lesson does four kinds of work, and none waits on another:

* **control**: pause, resume, a barge-in, the learner going away and coming back. Its work
  publishes the learner's control state and stops or starts the voice; it never awaits
  lesson work or storage, so it reaches the browser within
  ``LIMITS.session.controlDeadlineMs``. The ending runs as its own task, outside every lane.
* **turn**: ordered lesson work: a beat, the end of a tutor turn, a typed turn, a replay, a
  presence line, the lesson's resume. Work queued for a turn (``LiveLesson.queue``) carries
  the turn current when it was queued (``TurnClock``); when it comes up after a newer
  learner turn or beat was accepted it is dropped unrun (``brain event=stale_dropped``).
  Bookkeeping the session owes whatever happens (a tutor turn's end, a task attempt, the
  lesson's goodbye) carries no turn.
* **ink**: the board's own queue (ADR-049). Lesson work waits for the ink queued before it;
  the ink never waits for lesson work.
* Persistence is no lane: lesson work asks the checkpoint writer for a save
  (``checkpoint.CheckpointWriter.request``) and never waits for it.
* Work started for a learner's turn beside its generation (the evidence reader's private
  call) is no lane either: it runs as a task of its own, and only its result comes onto
  the turn lane, in turn order (``TurnOrdered``).

A piece of work that fails, or is cancelled from inside, ends only itself: the lane logs it
and goes on with the next. Work whose failure the learner would otherwise meet as silence
(it starts the session's next generation) hands that failure to the turn's boundary itself
(``LiveLesson.speaking``, ``LiveLesson.begin``); a failure that reaches a lane is bookkeeping,
logged with its traceback, and marks nothing in the lesson. Closing the session closes every
lane on its own and the turn lane last, whose finalizer (the session's record) always runs.

``GenerationBoundary`` is where an exception inside a turn's generation lands, once per
turn, and becomes a settled turn, one scripted line and the floor back to the learner.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from tutor_agent.lesson.brain_log import brain
from tutor_agent.lesson.prompts import LOST_THREAD_LINE, THINKING_LINE
from tutor_agent.limits import SESSION
from tutor_agent.publish import SessionTransportClosed

log = logging.getLogger("tutor-agent")

#: A control action (pause, resume, a barge-in, Exit, the learner going away and coming
#: back) reaches the browser within this.
CONTROL_DEADLINE_S = float(SESSION["controlDeadlineMs"]) / 1000.0
#: A beat the tutor started whose generation failed is tried again this many times in a
#: row before the learner is asked to go on instead.
CRASH_RETRIES = int(SESSION["llm"]["lostTurnMaxRetries"])


class TurnClock:
    """The session's monotonic turn identity: a new id each time a learner turn (spoken,
    typed or a tap) or a beat the tutor starts is accepted."""

    def __init__(self) -> None:
        self.current = 0

    def mint(self) -> int:
        self.current += 1
        return self.current

    def stale(self, turn: int | None) -> bool:
        """Whether work queued for ``turn`` was overtaken by a newer turn."""
        return turn is not None and turn < self.current


def _log_callback_failure(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        log.warning("LiveKit session callback failed: %s", error)


def _discard(work: Any) -> None:
    """Close a coroutine that will never run, so it is not reported as never awaited."""
    close = getattr(work, "close", None)
    if callable(close):
        with contextlib.suppress(Exception):
            close()


def _cancelled_from_outside() -> bool:
    """Whether the running task itself was asked to stop (``Task.cancel``), as opposed to
    work inside it raising ``CancelledError`` on its own (an awaited future that was
    cancelled)."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


class SessionTaskOwner:
    """One ordered lane: work runs one piece at a time, in the order it was queued, and
    owns its lifetime past the ``AgentSession`` event that queued it.

    A piece of work ends only itself. One that raises is handed to ``on_error`` (logged as
    the lane's by default); one that raises ``CancelledError`` on its own is logged; either
    way the lane goes on with the next. Only the lane's own task being cancelled stops it.
    Waiting for the work before is waiting for its end, never inheriting its outcome."""

    def __init__(
        self, on_error: Callable[[BaseException], None] | None = None, *, name: str = "lane",
    ) -> None:
        self._tail: asyncio.Task[None] | None = None
        self._deadline: asyncio.Task[None] | None = None
        self._close_task: asyncio.Task[None] | None = None
        self._on_error = on_error
        self.name = name
        #: Told how long a piece of work waited behind earlier work (``queue_wait``).
        self.waited: Callable[[float], None] | None = None

    def _failed(self, error: BaseException) -> None:
        try:
            if self._on_error is not None:
                self._on_error(error)
            else:
                log.warning("%s lane work failed: %s: %s", self.name, type(error).__name__, error)
        except Exception:  # noqa: BLE001 - reporting a failure never stops the lane
            log.exception("%s lane could not report a failed piece of work", self.name)

    def enqueue(self, coroutine: Any) -> None:
        previous = self._tail
        behind = previous is not None and not previous.done()
        queued = time.monotonic()

        async def run_in_order() -> None:
            if previous is not None and not previous.done():
                try:
                    # How the work before ended is its own business: only its end is waited
                    # for, so neither its failure nor its cancellation reaches this work.
                    await asyncio.wait([previous])
                except asyncio.CancelledError:
                    _discard(coroutine)
                    raise
            if behind and self.waited is not None:
                self.waited(time.monotonic() - queued)
            try:
                await coroutine
            except asyncio.CancelledError:
                if _cancelled_from_outside():
                    raise  # the lane itself is being stopped
                log.warning("%s lane work was cancelled; the lane goes on", self.name)
            except Exception as error:  # noqa: BLE001 - the lane goes on with the next
                self._failed(error)

        self._tail = asyncio.create_task(run_in_order())
        self._tail.add_done_callback(_log_callback_failure)

    async def after(self, coroutine: Any) -> None:
        """Run ``coroutine`` once the work queued here before it started has run. Another
        lane's task awaits this to follow this lane without this lane waiting for it."""
        tail = self._tail
        if tail is not None and not tail.done():
            # How that work ended is its own lane's business; only its end is waited for.
            await asyncio.wait([tail])
        await coroutine

    @property
    def idle(self) -> bool:
        """Nothing queued here is still running or waiting to run."""
        return self._tail is None or self._tail.done()

    def set_deadline(self, coroutine: Any) -> None:
        self._deadline = asyncio.create_task(coroutine)
        self._deadline.add_done_callback(_log_callback_failure)

    async def close(self, finalizer: Callable[[], Any] | None = None) -> None:
        """The lane's deadline is cancelled and the work queued so far runs out, then
        ``finalizer`` runs, once, whatever that work did."""
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close(finalizer))
        await asyncio.shield(self._close_task)

    async def _close(self, finalizer: Callable[[], Any] | None) -> None:
        try:
            deadline = self._deadline
            if deadline is not None and not deadline.done():
                deadline.cancel()
                await asyncio.wait([deadline])
            tail = self._tail
            if tail is not None and not tail.done():
                # How the last work ended was logged as it ended; only its end is waited for.
                await asyncio.wait([tail])
        finally:
            if finalizer is not None:
                await finalizer()


class LatestTaskOwner:
    """Coalesce replaceable telemetry without queueing it ahead of learner actions."""

    def __init__(self, callback: Callable[[], Awaitable[None]]) -> None:
        self._callback = callback
        self._task: asyncio.Task[None] | None = None
        self._dirty = False
        self._closed = False

    def request(self) -> None:
        if self._closed:
            return
        self._dirty = True
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())
            self._task.add_done_callback(_log_callback_failure)

    async def _run(self) -> None:
        while self._dirty:
            self._dirty = False
            await self._callback()

    async def close(self) -> None:
        self._closed = True
        if self._task is not None:
            await self._task


#: Work for a turn that finished with nothing to hand on (it failed or was cancelled).
_NOTHING: Any = object()


class TurnOrdered:
    """Work started for a learner's turn beside that turn's generation, off every lane, with
    its result handed on in turn order (the evidence reader, REDESIGN 3.5).

    ``start(turn, work)`` runs ``work`` as a task of its own: nothing waits for it, so it
    never holds the turn lane or the turn's speech. When it has finished, its result goes to
    ``deliver(turn, result)`` as lesson work on the turn lane (``schedule``), after the result
    of every earlier turn's work, so results are applied in turn order whatever order the
    work finished in, and whether or not their turn is still the session's: a result for a
    turn the learner has moved past still counts. Each turn's work starts once and is
    delivered once. Work that fails or is cancelled delivers nothing (a failure is logged)
    and holds no later turn's result back. ``close`` cancels the work still running."""

    def __init__(
        self,
        *,
        schedule: Callable[[Any], None],
        deliver: Callable[[int, Any], Awaitable[None]],
        name: str = "ordered",
        session_id: str = "",
    ) -> None:
        self._schedule = schedule
        self._deliver = deliver
        self.name = name
        self.session_id = session_id
        self._running: dict[int, asyncio.Task[Any]] = {}
        self._finished: dict[int, Any] = {}
        self._started: set[int] = set()
        self._closed = False

    def start(self, turn: int, work: Any) -> bool:
        """Run ``work`` (a coroutine) for ``turn``; False, and the coroutine closed, when
        that turn's work has already started or the owner is closed."""
        if self._closed or turn in self._started:
            _discard(work)
            return False
        self._started.add(turn)
        task = asyncio.create_task(work)
        self._running[turn] = task
        task.add_done_callback(lambda done, turn=turn: self._done(turn, done))
        return True

    def started(self, turn: int) -> bool:
        """Whether ``turn``'s work has been started (it starts once)."""
        return turn in self._started

    @property
    def running(self) -> tuple[int, ...]:
        """The turns whose work has not finished, oldest first."""
        return tuple(sorted(self._running))

    def _done(self, turn: int, task: asyncio.Task[Any]) -> None:
        self._running.pop(turn, None)
        result = _NOTHING
        if not task.cancelled():
            error = task.exception()
            if error is None:
                result = task.result()
            else:
                log.warning(
                    "%s work failed turn_id=%d session=%s: %s: %s", self.name, turn,
                    self.session_id, type(error).__name__, error,
                )
        self._finished[turn] = result
        self._release()

    def _release(self) -> None:
        """Hand on every finished result no running work of an earlier turn holds back."""
        oldest = min(self._running, default=None)
        for turn in sorted(self._finished):
            if oldest is not None and turn > oldest:
                return
            result = self._finished.pop(turn)
            if result is not _NOTHING:
                self._schedule(self._deliver(turn, result))

    async def close(self) -> None:
        """Cancel the work still running; nothing more starts. What finished before is
        already on the turn lane."""
        self._closed = True
        running = list(self._running.values())
        for task in running:
            task.cancel()
        if running:
            await asyncio.wait(running)


class SessionLanes:
    """The lanes of one session, wired as the session runs them: lesson work on the turn
    lane after the ink queued before it, control and signals beside it, never behind it.

    A failure that reaches the turn or control lane is bookkeeping: logged with its
    traceback (``lane_failed``), it never reaches the generation boundary, so it never marks
    a beat whose speech is playing or was heard. The ink, caption and signal lanes log a
    failure (a publish after the room closed) and go on."""

    def __init__(self, *, session_id: str = "") -> None:
        self.session_id = session_id
        self.ink = SessionTaskOwner(self._side_failed("ink"), name="ink")
        self.captions = SessionTaskOwner(self._side_failed("captions"), name="captions")
        self.signals = SessionTaskOwner(self._side_failed("signals"), name="signals")
        self.control = SessionTaskOwner(self._work_failed("control"), name="control")
        self.turn = SessionTaskOwner(self._work_failed("turn"), name="turn")

    def _work_failed(self, lane: str) -> Callable[[BaseException], None]:
        def failed(error: BaseException) -> None:
            log.error(
                "%s lane work failed session=%s: %s", lane, self.session_id,
                type(error).__name__, exc_info=(type(error), error, error.__traceback__),
            )
            brain(
                "lane_failed", session=self.session_id or None, lane=lane,
                error=type(error).__name__, detail=str(error) or None,
            )

        return failed

    def _side_failed(self, lane: str) -> Callable[[BaseException], None]:
        def failed(error: BaseException) -> None:
            log.warning(
                "%s lane work failed session=%s: %s: %s", lane, self.session_id,
                type(error).__name__, error,
            )

        return failed

    def schedule(self, coroutine: Any) -> None:
        """Lesson work: in order on the turn lane, once the ink queued before it is drawn
        (it reads the board the learner was shown). The ink never waits for it."""
        self.turn.enqueue(self.ink.after(coroutine))

    async def close(self, finalizer: Callable[[], Any] | None = None) -> None:
        """The side lanes run out, each on its own (one that cannot close is logged and the
        next is closed), and then the turn lane, whose ``finalizer`` (the session's record)
        always runs."""
        try:
            for lane in (self.signals, self.captions, self.ink, self.control):
                try:
                    await lane.close()
                except Exception:  # noqa: BLE001 - one lane never keeps the session's end
                    log.exception(
                        "%s lane did not close cleanly session=%s", lane.name, self.session_id,
                    )
        finally:
            await self.turn.close(finalizer)


async def timed_control(
    work: Awaitable[Any], *, session_id: str, kind: str, arrived: float | None = None,
) -> None:
    """Run a control action and log how long it took from its arrival (``loop.time()``,
    when it started by default): ``control`` within the deadline, ``control_late`` past
    it."""
    loop = asyncio.get_running_loop()
    since = loop.time() if arrived is None else arrived
    try:
        await work
    finally:
        elapsed = loop.time() - since
        brain(
            "control_late" if elapsed > CONTROL_DEADLINE_S else "control",
            session=session_id, kind=kind, ms=round(elapsed * 1000),
        )


#: ``GenerationBoundary.crashed``'s default ``failed``: the beat on the floor is the one whose
#: generation failed (the model or voice node failing inside that beat's own generation).
ON_FLOOR: Any = object()


class GenerationBoundary:
    """Where every exception inside a turn's generation lands, once per turn.

    The places a generation can fail: the model node (the private assessment, its
    acceptance, the card it selects, the expression, a provider that gave up), the voice
    node's own code around the provider, the card a learner's turn builds
    (``LiveLesson.user_turn``), the start of a beat or of a reply once its beat is current
    (``LiveLesson.begin``, a typed turn's reply, a task attempt's) and lesson work that was
    to start the next generation (``lost``, from ``LiveLesson.speaking``). ``crashed`` logs
    the traceback (``turn_crash``) and marks the beat whose generation failed, and only
    that beat: what the voice delivered of it is the turn's heard text, and its transcript
    settles it as unheard. A beat whose speech is playing or was heard is never marked by a
    failure outside its own generation. Once the audio the learner is hearing is over, on
    the turn lane and only while that turn is still the session's: an expression that broke
    the speech protocol with repairs left is expressed again from what was heard (ADR-047);
    otherwise the failed turn is settled as unheard, an ending owed comes now, and one
    scripted line is said with no model call. A turn that answered the learner gets
    ``LOST_THREAD_LINE``: the floor is theirs, the question on it still open. A beat the
    tutor started gets ``THINKING_LINE`` and is tried again, ``lostTurnMaxRetries`` times in
    a row at most, then ``LOST_THREAD_LINE``. Nothing here raises.
    """

    def __init__(
        self,
        *,
        session_id: str,
        lesson: Callable[[], Any],
        say: Callable[[str], Any],
        watch: Callable[[Any], None],
        halted: Callable[[], bool],
        speech: Callable[[], Any] | None = None,
        retries: int = CRASH_RETRIES,
    ) -> None:
        self.session_id = session_id
        self._lesson = lesson
        self._say = say
        self._watch = watch
        self._halted = halted
        #: The speech the learner is hearing now, if any (``AgentSession.current_speech``):
        #: the recovery from failed lesson work waits for its end.
        self._speech = speech
        self._retries = int(retries)
        #: Turns whose failure is already being recovered: one recovery per turn.
        self._handled: set[int] = set()
        #: Failures in a row with no tutor turn heard between them.
        self._run = 0
        self._heard_at_last = -1

    def crashed(
        self,
        where: str,
        error: BaseException,
        *,
        answered: bool | None = None,
        speech: Any = None,
        turn: int | None = None,
        repair: bool = False,
        failed: Any = ON_FLOOR,
        what: str | None = None,
    ) -> None:
        """An exception reached the turn's boundary. ``failed``: the beat whose generation
        failed, marked so: the beat on the floor by default (a node failing inside that
        beat's own generation); a beat ``begin`` or a reply made current whose speech never
        started; None when no beat's generation was under way (a card that could not be
        built, lesson work that failed before it made a beat of its own current), and then
        nothing is marked. ``answered``: the turn answered the learner (by default, the beat
        on the floor listens or grades); ``speech`` is the handle whose audio ends before
        the recovery; ``turn`` the turn it happened in (the current one by default);
        ``repair``: the expression broke the speech protocol; ``what``: the lesson work that
        failed, for the log."""
        try:
            live = self._lesson()
            if live is None:
                log.error("generation failed before the lesson existed", exc_info=error)
                return
            current = live.turns.current
            turn = current if turn is None else turn
            beat = live.current
            failed_beat = beat if failed is ON_FLOOR else failed
            if answered is None:
                answered = beat is None or bool(beat.listens or beat.grades)
            # ``turn=`` on every brain line is the lesson's beat number (``engine.turn_no``),
            # the one the failure happened in; ``turn_id`` is the session's turn identity
            # (``TurnClock``) the boundary keys its recovery by.
            beat_no = getattr(getattr(live, "engine", None), "turn_no", None)
            log.error(
                "turn failed where=%s turn=%s turn_id=%s session=%s: %s", where, beat_no, turn,
                self.session_id, type(error).__name__,
                exc_info=(type(error), error, error.__traceback__),
            )
            stale = live.turns.stale(turn)
            # The room's transport closed under the session: nobody can hear a recovery.
            closed = isinstance(error, SessionTransportClosed)
            brain(
                "turn_crash", session=self.session_id, turn=beat_no, turn_id=turn, where=where,
                what=what,
                beat=getattr(beat, "kind", None), failed=getattr(failed_beat, "kind", None),
                answered=answered, error=type(error).__name__, detail=str(error) or None,
                stale=stale or None, held="transport closed" if closed else None,
            )
            if stale or turn in self._handled:
                # A newer turn already has the floor, or this turn's recovery is under way.
                return
            self._handled.add(turn)
            heard = int(getattr(live, "settled_turns", 0))
            self._run = self._run + 1 if heard == self._heard_at_last else 1
            self._heard_at_last = heard
            if failed_beat is not None:
                # Marked even when nothing is said now: a resume says the failed turn again.
                live.turn_failed(failed_beat)
            if not closed:
                self._watch(self._after_playout(speech, beat, turn, answered, repair))
        except Exception:  # noqa: BLE001 - the boundary itself never raises
            log.exception("generation boundary failed session=%s", self.session_id)

    def lost(
        self, what: str, error: BaseException, *, turn: int, answered: bool | None = None,
    ) -> None:
        """Lesson work that was to start the session's next generation (the end of a tutor
        turn, a typed turn, the attempt a task gathered, the recap at the safety stop, a
        resume, a turn the voice lost said again) failed before it made a beat of its own
        current. No beat's generation failed, so none is marked: the beat on the floor,
        whose speech may be playing or was heard, is left as it is. The learner is not left
        in silence: once what they are hearing has ended, and only while ``turn`` (the turn
        the work was queued in) is still the session's, the recovery comes as for any
        failed turn (``crashed``)."""
        speech = None
        if self._speech is not None:
            with contextlib.suppress(Exception):
                speech = self._speech()
        self.crashed(
            "queued", error, answered=answered, speech=speech, turn=turn, failed=None,
            what=what,
        )

    async def _after_playout(
        self, speech: Any, beat: Any, turn: int, answered: bool, repair: bool,
    ) -> None:
        # Off every lane: what the learner was hearing of the turn ends first, so the
        # recovery knows what they heard.
        wait = getattr(speech, "wait_for_playout", None)
        if callable(wait):
            with contextlib.suppress(Exception):
                await wait()
        live = self._lesson()
        live.queue(
            self._recover(beat, answered, repair), what="recover", turn=turn,
        )

    async def _recover(self, beat: Any, answered: bool, repair: bool) -> None:
        live = self._lesson()
        away = bool(getattr(getattr(live, "state", None), "away", False))
        if away or self._halted():
            # Paused, ending, or the learner's browser is away: nothing is said into the
            # room. The failed turn stays marked, and the resume says it again.
            brain("recovery_held", session=self.session_id, why="away" if away else "halted")
            return
        repairs = int(getattr(live, "expression_repairs_remaining", 0) or 0)
        if repair and beat is live.current and live.expression_failed and repairs > 0:
            # The accepted action, said again from what was heard; the repair budget is
            # shared with the inline repairs and a manual resume.
            brain("turn_recovered", session=self.session_id, how="expressed again")
            await live.say_again()
            return
        try:
            await live.expression_exhausted()
        except Exception:  # noqa: BLE001 - the learner still gets the floor and a line
            log.exception("failed turn not settled session=%s", self.session_id)
        within = self._run <= self._retries
        try:
            # An ending whose own start keeps failing is tried as often as a beat is.
            if within and await live.end_owed(beat):
                brain("turn_recovered", session=self.session_id, how="ending owed")
                return
        except Exception:  # noqa: BLE001
            log.exception("ending owed after a failed turn not given session=%s", self.session_id)
        retry = not answered and within
        line = THINKING_LINE if retry else LOST_THREAD_LINE
        brain(
            "turn_recovered", session=self.session_id, how="said again" if retry else "floor",
            run=self._run, line=line,
        )
        live.floor_back()
        try:
            self._say(line)
        except Exception:  # noqa: BLE001
            log.exception("recovery line not said session=%s", self.session_id)
        if retry:
            await live.say_again()


__all__ = [
    "CONTROL_DEADLINE_S",
    "ON_FLOOR",
    "GenerationBoundary",
    "LatestTaskOwner",
    "SessionLanes",
    "SessionTaskOwner",
    "TurnClock",
    "TurnOrdered",
    "timed_control",
]
