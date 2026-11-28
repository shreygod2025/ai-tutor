"""Authenticated optimistic checkpoints. Retries reuse an operation ID, never a new write."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from tutor_agent.limits import CANVAS, ENUMS, LIMITS, MATERIALS
from tutor_agent.turn_journal import storable

log = logging.getLogger("tutor-agent")

class CheckpointConflict(RuntimeError):
    """Ownership or revision changed: this worker must stop, never overwrite.

    ``code`` is the HTTP status the web app answered with, ``0`` for a conflict found here.
    """

    def __init__(self, message: str, code: int = 0) -> None:
        super().__init__(message)
        self.code = code


class CheckpointUnwritable(ValueError):
    """This checkpoint can never be written as it is: writing the same state again fails
    the same way (it is over the transport budget, or the lesson's snapshot could not be
    taken). Only a changed lesson is worth another try."""


#: A save that failed for a reason other than ownership is tried again after this; after a
#: checkpoint that could not be written, a changed lesson is tried no sooner than this.
RETRY_SECONDS = float(MATERIALS["checkpoint"]["retrySeconds"])
#: HTTP statuses with which the web app refuses a checkpoint's body as it was sent
#: (malformed, too large, unprocessable): the same body is refused the same way again.
REFUSED_AS_SENT = frozenset({400, 413, 422})
#: A background change (a usage tick, ink, the cursor) is written at most this often.
MIN_INTERVAL_SECONDS = float(MATERIALS["checkpoint"]["minIntervalSeconds"])


def _serialized(body: dict[str, Any]) -> bytes:
    """``body`` as the JSON the web app stores. A value JSON cannot carry (NaN, an object it
    does not know, a lone surrogate UTF-8 cannot encode) is a checkpoint that can never be
    written as it is, not a failure to retry."""
    try:
        return json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as error:  # UnicodeEncodeError is a ValueError
        raise CheckpointUnwritable(
            f"checkpoint cannot be serialized: {type(error).__name__}: {error}"
        ) from error


class CheckpointWriter:
    """The session's one checkpoint writer: the newest state wins.

    ``request()`` marks the lesson changed and returns at once; nothing learner-facing ever
    waits for storage. One writer task writes the newest snapshot (the callback takes it
    when its write begins), so everything requested while a write is in flight goes out
    together in the next one. A background change is written no sooner than
    ``min_interval`` after the last write that carried a checkpoint began, with whatever
    else changed meanwhile; ``request(prompt=True)`` (a turn's boundary) and ``flush`` are
    written at once, and so is a write the lease owes. ``renew()`` keeps the lease when
    nothing has been written for a while: a write that carries no checkpoint. ``flush()``
    is the one awaited durability point (the session's end): it returns once a write that
    began after the call has finished, or failed for a reason other than ownership.

    ``write(full)`` is the session's callback: ``full`` writes the snapshot, otherwise only
    the lease is renewed. It returns False once the session has ended (nothing more is
    written) and raises ``CheckpointConflict`` when another worker owns the session (the
    writer stops and every waiter gets the conflict). ``CheckpointUnwritable`` is
    permanent: that state is not tried again, the error is logged once (until a checkpoint
    is written again) saying what is not saved, a lease the write owed is renewed at once
    without the checkpoint, and the lesson's next change is tried afresh, no sooner than
    ``retry_seconds`` later. Any other failure is transient: logged, the state stays changed
    and is written again after ``retry_seconds``.
    """

    def __init__(
        self,
        write: Callable[[bool], Awaitable[bool | None]],
        *,
        retry_seconds: float = RETRY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        min_interval: float = MIN_INTERVAL_SECONDS,
    ) -> None:
        self._write = write
        self._retry_seconds = retry_seconds
        self._clock = clock
        self._min_interval = float(min_interval)
        #: A turn's boundary or the session's end asked: the next checkpoint goes at once.
        self._prompt = False
        #: When (the loop's clock) the last write that carried a checkpoint began, and what
        #: wakes a writer holding a background change back.
        self._last_full_began: float | None = None
        self._wake: asyncio.Event | None = None
        #: Requests are numbered; a write covers every request made before it began.
        self._requested = 0
        self._written = 0
        self._attempted = 0
        #: Requests whose state could never be written (``CheckpointUnwritable``): not tried
        #: again; only a later request is.
        self._unwritable = 0
        #: The permanent failure was logged and no checkpoint has been written since.
        self._unwritable_logged = False
        self._renew = False
        self._waiters: list[tuple[int, asyncio.Future[None]]] = []
        self._task: asyncio.Task[None] | None = None
        self._failure: BaseException | None = None
        self._stopped = False
        #: Writes that reached storage, and when the last one did (``clock``); when the last
        #: write that carried a checkpoint did.
        self.writes = 0
        self.last_write_at: float | None = None
        self.last_saved_at: float | None = None

    @property
    def dirty(self) -> bool:
        """Something changed that no finished write holds yet."""
        return self._written < self._requested

    @property
    def _due(self) -> bool:
        """A change was asked for that no finished write holds and that was not given up
        as unwritable."""
        return max(self._written, self._unwritable) < self._requested

    @property
    def writing(self) -> bool:
        return self._task is not None and not self._task.done()

    def request(self, *, prompt: bool = False) -> None:
        """The lesson changed: write it soon, or at once when ``prompt`` (a turn's
        boundary). Never waits, never raises."""
        if self._stopped or self._failure is not None:
            return
        self._requested += 1
        if prompt:
            self._prompt = True
            self._poke()
        self._start()

    def renew(self, quiet_seconds: float = 0.0) -> None:
        """Keep the lease alive: unless a write reached storage within ``quiet_seconds`` or
        one is due anyway, write once with no checkpoint."""
        if self._stopped or self._failure is not None:
            return
        if self.last_write_at is not None and self._clock() - self.last_write_at < quiet_seconds:
            return
        self._renew = True
        self._poke()
        self._start()

    async def flush(self) -> None:
        """Wait until a write that began after this call has finished (the session's end)."""
        if self._failure is not None:
            raise self._failure
        if self._stopped:
            return
        self._requested += 1
        self._prompt = True
        self._poke()
        waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        # An abandoned wait must not leave an unobserved conflict exception. Reading
        # it here does not change what an active awaiter receives.
        waiter.add_done_callback(self._observe)
        self._waiters.append((self._requested, waiter))
        self._start()
        await asyncio.shield(waiter)

    async def close(self) -> None:
        """No more writes: the one in flight finishes, a retry waiting is dropped."""
        self._stopped = True
        self._poke()
        task = self._task
        self._release(self._requested)
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    def _poke(self) -> None:
        if self._wake is not None:
            self._wake.set()

    def _held_for(self) -> float:
        """Seconds a background change still waits; 0 when it may go now."""
        if self._prompt or self._renew or self._last_full_began is None:
            return 0.0
        return self._last_full_began + self._min_interval - asyncio.get_running_loop().time()

    async def _hold(self, seconds: float) -> None:
        """Wait ``seconds``, or less when a turn's boundary, the session's end, the lease or
        the writer's close needs a write sooner."""
        self._wake = asyncio.Event()
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except TimeoutError:
            pass
        finally:
            self._wake = None

    def _start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop yet: the request stands, and the next one in a loop writes it
        self._task = loop.create_task(self._run())

    @staticmethod
    def _observe(waiter: asyncio.Future[None]) -> None:
        if not waiter.cancelled():
            waiter.exception()

    def _release(self, through: int) -> None:
        self._attempted = max(self._attempted, through)
        remaining = []
        for requested, waiter in self._waiters:
            if requested <= through:
                if not waiter.done():
                    waiter.set_result(None)
            else:
                remaining.append((requested, waiter))
        self._waiters = remaining

    def _not_saved(self, error: CheckpointUnwritable) -> None:
        """Say once what a checkpoint that cannot be written leaves unsaved."""
        if self._unwritable_logged:
            log.debug("checkpoint still not written: %s", error)
            return
        self._unwritable_logged = True
        since = (
            "none was written this session" if self.last_saved_at is None
            else f"the last was written {round(self._clock() - self.last_saved_at)} s ago"
        )
        log.error(
            "checkpoint not written and not tried again until the lesson changes: %s. The "
            "lesson's progress since the last checkpoint written (%s: its cursor, board, "
            "answers and usage) is not saved, and a worker that resumes this session starts "
            "from that checkpoint. The lease is still renewed.",
            error, since,
        )

    def _settled(self) -> int:
        """Requests a write has held or given up as unwritable: what a write that carried
        no checkpoint may release (a session-end ``flush`` waits for its own checkpoint)."""
        return max(self._written, self._unwritable)

    async def _run(self) -> None:
        try:
            #: A lease is owed and full writes are failing: it goes out alone first.
            lease_first = False
            while not self._stopped and (self._due or self._renew or lease_first):
                full = self._due and not lease_first
                held = self._held_for() if full else 0.0
                if held > 0:
                    # A background change goes out with whatever else changes meanwhile.
                    await self._hold(held)
                    continue
                through = self._requested
                renewing = self._renew or lease_first
                self._renew = False
                if full:
                    self._prompt = False
                    self._last_full_began = asyncio.get_running_loop().time()
                try:
                    keep = await self._write(full)
                except CheckpointConflict:
                    raise
                except Exception as error:  # noqa: BLE001 - see below: never the lesson's end
                    if full and isinstance(error, CheckpointUnwritable):
                        # The same state fails the same way: it is not tried again.
                        self._unwritable = max(self._unwritable, through)
                        self._not_saved(error)
                    else:
                        log.warning("checkpoint not written, trying again: %s", error)
                    # A failed full write released what it was asked for (best effort, the
                    # session's end included); a lease-only one only what was already held.
                    self._release(through if full else self._settled())
                    if full and renewing:
                        # The lease this write owed goes out now, alone: a lease never
                        # lapses because checkpoints are failing.
                        lease_first = True
                        continue
                    # A lease still owed is kept; whatever is due is tried again after this
                    # (a failed lease never holds back the session end's checkpoint).
                    lease_first = False
                    self._renew = self._renew or renewing
                    await asyncio.sleep(self._retry_seconds)
                    continue
                lease_first = False
                self.writes += 1
                self.last_write_at = self._clock()
                # Any write renews the lease; a full one also holds every earlier request.
                self._renew = False
                if full:
                    self._written = max(self._written, through)
                    self.last_saved_at = self.last_write_at
                    self._unwritable_logged = False
                self._release(through if full else self._settled())
                if keep is False:
                    self._stopped = True
                    self._release(self._requested)
                    return
        except (Exception, asyncio.CancelledError) as error:
            if not self._stopped or not isinstance(error, asyncio.CancelledError):
                self._failure = error
                for _requested, waiter in self._waiters:
                    if not waiter.done():
                        waiter.set_exception(error)
                self._waiters.clear()
        finally:
            with contextlib.suppress(RuntimeError):  # a loop already closed has no task
                if self._task is asyncio.current_task():
                    self._task = None


class CheckpointClient:
    def __init__(self, *, base_url: str, secret: str, session_id: str, tenant_id: str) -> None:
        path = LIMITS["paths"]["sessionCheckpoint"].replace(
            "{sessionId}", quote(session_id, safe="")
        )
        self.url = base_url.rstrip("/") + path
        self.secret = secret
        self.tenant_id = tenant_id
        self.worker_id = str(uuid.uuid4())
        self.current: dict[str, Any] = {"revision": 0}
        self._lock = asyncio.Lock()

    async def _request(self, body: dict[str, Any] | None = None) -> dict[str, Any]:
        policy = MATERIALS["checkpoint"]
        payload = _serialized(body) if body is not None else None
        if payload is not None and len(payload) > policy["maxPayloadBytes"]:
            raise CheckpointUnwritable(
                f"checkpoint exceeds transport budget ({len(payload)} bytes, "
                f"at most {policy['maxPayloadBytes']})"
            )
        url = (
            self.url
            if body is not None
            else self.url + "?" + urlencode({"tenantId": self.tenant_id})
        )

        def send() -> dict[str, Any]:
            request = Request(
                url,
                data=payload,
                headers={
                    "Authorization": "Bearer " + self.secret,
                    "Content-Type": "application/json",
                },
                method="POST" if body else "GET",
            )
            with urlopen(request, timeout=policy["requestTimeoutSeconds"]) as response:
                raw = response.read(policy["maxPayloadBytes"] + 1)
                if len(raw) > policy["maxPayloadBytes"]:
                    raise ValueError("checkpoint response exceeds budget")
                result = json.loads(raw)
                if not isinstance(result, dict) or type(result.get("revision")) is not int:
                    raise ValueError("invalid checkpoint response")
                return result

        for attempt in range(int(policy["maxAttempts"])):
            try:
                return await asyncio.to_thread(send)
            except HTTPError as error:
                if error.code in {401, 403, 404, 409, 410}:
                    raise CheckpointConflict(
                        f"checkpoint rejected ({error.code})", error.code
                    ) from error
                if error.code in REFUSED_AS_SENT:
                    # The web app refused the body itself: sending it again changes nothing.
                    raise CheckpointUnwritable(
                        f"checkpoint refused by the web app ({error.code})"
                    ) from error
                if attempt + 1 == policy["maxAttempts"]:
                    raise
            except OSError:
                if attempt + 1 == policy["maxAttempts"]:
                    raise
            await asyncio.sleep(policy["retrySeconds"])
        raise RuntimeError("checkpoint retry budget exhausted")

    async def claim(self) -> dict[str, Any]:
        """Take the session over, waiting out a lease its previous worker still holds.

        A worker is dispatched to a session only when no tutor is in its room, so a lease
        still held at that moment belongs to a worker that is gone: the lease is renewed
        every ``leaseSeconds/3`` while a worker lives and released by nothing. The claim
        is tried again every ``retrySeconds`` until the lease has run out; each try reads
        the checkpoint again first, so the revision it claims against is the current one.
        A refusal that is not a 409 (no such session, not this worker's, past its deadline)
        is final at once.
        """
        policy = MATERIALS["checkpoint"]
        tries = int(policy["leaseSeconds"] // policy["retrySeconds"]) + 1
        for attempt in range(tries):
            self.current = await self._request()
            try:
                return await self.write("claim")
            except CheckpointConflict as conflict:
                if conflict.code != 409 or attempt + 1 == tries:
                    raise
            await asyncio.sleep(policy["retrySeconds"])
        raise RuntimeError("checkpoint claim retry budget exhausted")

    async def write(
        self, operation: str,
        checkpoint: dict[str, Any] | Callable[[], dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        async with self._lock:
            body = {
                "tenantId": self.tenant_id,
                "workerId": self.worker_id,
                "operationId": str(uuid.uuid4()),
                "operation": operation,
                "expectedRevision": self.current["revision"],
            }
            if self.current.get("leaseGeneration") is not None:
                body["leaseGeneration"] = self.current["leaseGeneration"]
            if checkpoint is not None:
                # Capture live state only after acquiring the write lock. A telemetry
                # snapshot taken while another commit is in flight must not later
                # overwrite that commit with old evidence/cursor/usage.
                try:
                    body["checkpoint"] = checkpoint() if callable(checkpoint) else checkpoint
                except Exception as error:
                    raise CheckpointUnwritable(
                        f"the lesson's snapshot could not be taken: "
                        f"{type(error).__name__}: {error}"
                    ) from error
            # Cancelling a speech turn cannot stop urlopen in its worker thread.
            # Keep the lock until that operation's receipt updates our revision;
            # otherwise its commit makes every subsequent save stale (HTTP 409).
            request = asyncio.create_task(self._request(body))
            cancelled = False
            while True:
                try:
                    result = await asyncio.shield(request)
                    break
                except asyncio.CancelledError:
                    if request.cancelled():
                        raise
                    cancelled = True
            if result.get("workerId") != self.worker_id:
                raise CheckpointConflict("checkpoint ownership mismatch")
            self.current = result
            if cancelled:
                raise asyncio.CancelledError
            return result


def board_snapshot(board: Any) -> dict[str, Any]:
    return {
        "y": board.y,
        "stepId": board.step_id,
        "written": sorted(board._written),
        "section": sorted(board.section),
        "diagrams": sorted(board._diagrams),
        "blocks": board.block_snapshot(),
        "notesInStep": board._notes_in_step,
        "commands": board.commands,
    }


def restore_board(board: Any, saved: dict[str, Any]) -> None:
    if (
        len(saved["commands"]) > CANVAS["maxTotalShapes"]
        or not 0 <= saved["y"] <= CANVAS["maxDocumentHeight"]
    ):
        raise ValueError("saved board exceeds canvas capacity")
    board.commands = list(saved["commands"])
    board._shape_count = len(saved["commands"])
    board.y, board.step_id = saved["y"], saved["stepId"]
    board._written = {tuple(value) for value in saved["written"]}
    board.section = {tuple(value) for value in saved.get("section", [])}
    board._diagrams = set(saved["diagrams"])
    board.restore_blocks(saved.get("blocks", {}))
    board._notes_in_step = saved["notesInStep"]
    if callable(getattr(board, "_brain", None)):
        # The ledger shows where a replacement worker picked the board up.
        board._brain(
            "restore", commands=len(board.commands), blocks=len(saved.get("blocks", {})),
            y=round(float(board.y)),
        )


LESSON_KIND = "lesson"


def lesson_digest(blueprint: Any) -> str:
    """Identity of the entire compiled plan, including locale, timing, steps and answer keys."""
    payload = blueprint.model_dump(mode="json", by_alias=True)
    # The additive empty bank must not invalidate checkpoints written before it existed.
    if not payload.get("openingVariants"):
        payload.pop("openingVariants", None)
    return hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _session_digest(live: Any) -> str:
    """The pinned plan's digest, computed once per lesson: a session teaches one plan, and
    the snapshot is taken on every write."""
    cached = getattr(live, "lesson_digest_cache", None)
    if cached is not None and cached[0] is live.blueprint:
        return str(cached[1])
    digest = lesson_digest(live.blueprint)
    with contextlib.suppress(AttributeError):
        live.lesson_digest_cache = (live.blueprint, digest)
    return digest


def _storable(value: Any) -> Any:
    """``value`` with every string in it as Postgres can keep it in jsonb (``storable``: a
    NUL left out, a lone surrogate as U+FFFD), keys included."""
    if isinstance(value, str):
        return storable(value)
    if isinstance(value, dict):
        return {
            storable(key) if isinstance(key, str) else key: _storable(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_storable(item) for item in value]
    return value


def lesson_snapshot(state: Any) -> dict[str, Any]:
    """A `LessonEngine` session's checkpoint: the lesson cursor and ledger, the board, the
    locale and the usage. Taken when the checkpoint writer's write begins, so each write
    holds the newest state; a restarted worker resumes from it. The learner's words reach
    it from many places (their answers, the lesson's memory, a task's gathered attempt, a
    shared document's text); they are all made storable here, the one way into a
    checkpoint, as the turn journal makes them."""
    live = state.live_lesson
    saved = {
        "schemaVersion": MATERIALS["checkpoint"]["schemaVersion"],
        "kind": LESSON_KIND,
        "lessonDigest": _session_digest(live),
        "lesson": live.snapshot(),
        "board": board_snapshot(state.document),
        "paused": state.paused,
        "activeLocale": state.active_locale,
        "usage": state.usage_checkpoint,
    }
    return json.loads(json.dumps(_storable(saved), ensure_ascii=False))


def restore_lesson(state: Any, saved: dict[str, Any]) -> None:
    live = state.live_lesson
    if (
        saved.get("schemaVersion") != MATERIALS["checkpoint"]["schemaVersion"]
        or saved.get("kind") != LESSON_KIND
        or saved.get("lessonDigest") != lesson_digest(live.blueprint)
    ):
        raise ValueError("checkpoint does not belong to this compiled lesson")
    live.restore(saved["lesson"])
    restore_board(state.document, saved["board"])
    state.paused = bool(saved.get("paused"))
    active_locale = saved.get("activeLocale", state.active_locale)
    if active_locale not in ENUMS["locale"]:
        raise ValueError("invalid saved response locale")
    state.active_locale = active_locale
    state.usage_checkpoint = dict(saved.get("usage", {}))
