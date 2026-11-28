"""The turn journal: every learner and tutor turn of a session, whole, kept by the web app.

The journal is the session's record of what was said: the learner's words as they were said,
typed or tapped, and the tutor's turn as it was generated or scripted, with what of it was
heard and what code decided for it. The lesson's memory and an operator read it
(``session_turns``, ``POST LIMITS.paths.sessionTurns``). Nothing is clipped.

Writing it must never cost the learner anything. ``TurnJournal.learner`` and ``.tutor`` add a
row and return at once; they never wait and never raise. One writer task posts the rows in
batches (``LIMITS.session.journal``): when a batch is full or ``flushSeconds`` after the first
unsent row, each body within ``LIMITS.materials.maxJsonBytes``. A post that fails is sent
again, the same rows under the same keys, after ``retrySeconds`` doubling to
``maxRetrySeconds``; the web app keeps a stored key as it is, so a repeat is harmless. A
refusal that cannot change (the secret, an erased session, a malformed row) stops the journal
and is logged; rows past ``maxBufferedTurns`` unsent are dropped and counted, never silently.
At the session's end ``close`` waits at most ``closeSeconds`` for what is left.

A row is keyed by (turn id, seq). A turn is a learner turn the session accepted, with the
tutor's answer to it, or a turn the tutor began on its own (the greeting, the next step after
a turn ended): learner words open a new turn, the first tutor row after them is that turn's
answer, and any other tutor row opens a turn of its own. ``seq`` counts the rows of one turn.
A worker that claims a session as lease generation ``g`` numbers its turns from
``(g - 1) * turnIdsPerLease``, so a replacement worker never reuses an id an earlier one
journalled. A caller that holds its own turn identity passes it as ``turn``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from tutor_agent.limits import ENUMS, MATERIALS, PATHS, SESSION

log = logging.getLogger("tutor-agent")

JOURNAL = SESSION["journal"]
LEARNER, TUTOR = ENUMS["turnRole"]
SAID, TYPED, TAPPED = ENUMS["learnerTurnKind"]
GENERATED, SCRIPTED = ENUMS["tutorTurnKind"]

#: Posts one body and returns the web app's answer. Raises ``JournalRefused`` for a refusal
#: that sending again cannot change; anything else it raises is retried.
Transport = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class JournalRefused(RuntimeError):
    """The web app refused the batch in a way a retry cannot change."""

    def __init__(self, status: int) -> None:
        super().__init__(f"turn journal refused ({status})")
        self.status = status


def storable(text: str) -> str:
    """The words as Postgres can keep them in JSON: a NUL is left out, and a lone surrogate
    (half of an emoji a client cut) is U+FFFD. Everything else is kept as it came."""
    # A pair is one character in a Python string, so a surrogate left in one is alone.
    return "".join(
        "�" if "\ud800" <= ch <= "\udfff" else ch for ch in text if ch != "\x00"
    )


@dataclass(frozen=True)
class TurnRow:
    turn_id: int
    seq: int
    at: datetime
    role: str
    kind: str
    text: str
    heard: str | None = None
    spoken: bool | None = None
    interrupted: bool | None = None
    beat: str | None = None
    target_id: str | None = None
    stage: str | None = None
    verdict: str | None = None
    action: str | None = None
    latency_ms: dict[str, float] | None = None

    def payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "turnId": self.turn_id,
            "seq": self.seq,
            "at": self.at.astimezone(UTC).isoformat(timespec="milliseconds"),
            "role": self.role,
            "kind": self.kind,
            "text": self.text,
        }
        optional = {
            "heard": self.heard,
            "spoken": self.spoken,
            "interrupted": self.interrupted,
            "beat": self.beat or None,
            "targetId": self.target_id or None,
            "stage": self.stage or None,
            "verdict": self.verdict or None,
            "action": self.action or None,
            "latencyMs": self.latency_ms or None,
        }
        body.update({key: value for key, value in optional.items() if value is not None})
        return body


def http_transport(*, base_url: str, secret: str, session_id: str) -> Transport:
    """Post to the web app's internal route, as the checkpoint client does."""
    url = base_url.rstrip("/") + PATHS["sessionTurns"].replace(
        "{sessionId}", quote(session_id, safe="")
    )
    limit = int(MATERIALS["maxJsonBytes"])

    async def post(body: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")

        def send() -> dict[str, Any]:
            request = Request(
                url,
                data=payload,
                headers={"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urlopen(  # noqa: S310 - the configured internal origin
                    request, timeout=float(JOURNAL["requestTimeoutSeconds"])
                ) as response:
                    result = json.loads(response.read(limit + 1))
            except HTTPError as error:
                # A timeout, a rate limit or a server error may pass; anything else is final.
                if error.code in (408, 429) or error.code >= 500:
                    raise
                raise JournalRefused(error.code) from error
            if not isinstance(result, dict):
                raise ValueError("turn journal answer is not an object")
            return result

        return await asyncio.to_thread(send)

    return post


@dataclass
class JournalStats:
    sent: int = 0
    duplicates: int = 0
    conflicts: int = 0
    dropped: int = 0
    failures: int = 0
    refused: int | None = None
    unsent_at_close: int = 0


class TurnJournal:
    """One session's journal writer. Add rows from the event loop; ``close`` at the end."""

    def __init__(
        self,
        *,
        session_id: str,
        tenant_id: str,
        transport: Transport,
        lease_generation: int = 1,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.session_id = session_id
        self.tenant_id = tenant_id
        self._transport = transport
        self._now = now
        #: The first turn id this worker may use: earlier leases journalled below it.
        self.turn_base = max(0, int(lease_generation) - 1) * int(JOURNAL["turnIdsPerLease"])
        #: This worker's turns so far, and whether the latest has its tutor row yet.
        self._turns = 0
        self._answered = True
        self._seq: dict[int, int] = {}
        self._unsent: deque[TurnRow] = deque()
        #: Set when a row arrives or the journal closes; ``_stop`` only when it closes.
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()
        self._writer: asyncio.Task[None] | None = None
        self._closing = False
        #: The buffer is full and rows are being dropped: logged once until it drains.
        self._overflowing = False
        self.stats = JournalStats()

    # -- rows ------------------------------------------------------------------------------

    def learner(
        self, text: str, *, kind: str, turn: int | None = None, beat: str | None = None,
        target_id: str | None = None, stage: str | None = None,
    ) -> None:
        """The learner's words, accepted as a turn: said, typed or tapped."""
        self._add(
            turn, LEARNER, kind, text, spoken=kind == SAID, beat=beat, target_id=target_id,
            stage=stage,
        )

    def tutor(
        self, text: str, *, kind: str, turn: int | None = None, heard: str | None = None,
        spoken: bool | None = None, interrupted: bool | None = None, beat: str | None = None,
        target_id: str | None = None, stage: str | None = None, verdict: str | None = None,
        action: str | None = None, latency_ms: dict[str, float] | None = None,
    ) -> None:
        """A tutor turn that ended: generated by the model or scripted by code."""
        self._add(
            turn, TUTOR, kind, text, heard=heard, spoken=spoken, interrupted=interrupted,
            beat=beat, target_id=target_id, stage=stage, verdict=verdict, action=action,
            latency_ms=latency_ms,
        )

    def _turn_for(self, role: str, turn: int | None) -> int:
        if turn is not None:
            return self.turn_base + max(0, int(turn))
        if role == LEARNER or self._answered:
            self._turns += 1
        self._answered = role == TUTOR
        return self.turn_base + self._turns

    def _add(self, turn: int | None, role: str, kind: str, text: str, **fields: Any) -> None:
        try:
            if self._closing or self.stats.refused is not None:
                return
            turn_id = self._turn_for(role, turn)
            seq = self._seq.get(turn_id, 0)
            if fields.get("heard") is not None:
                fields["heard"] = storable(fields["heard"])
            row = TurnRow(turn_id, seq, self._now(), role, kind, storable(text), **fields)
            if len(self._unsent) >= int(JOURNAL["maxBufferedTurns"]):
                self.stats.dropped += 1
                if not self._overflowing:
                    self._overflowing = True
                    log.error(
                        "journal full session=%s unsent=%d: turns are dropped until it drains",
                        self.session_id, len(self._unsent),
                    )
                return
            self._seq[turn_id] = seq + 1
            self._unsent.append(row)
            self._wake.set()
            self._start()
        except Exception as error:  # noqa: BLE001 - the journal never breaks a turn
            log.warning("journal row not added session=%s: %s", self.session_id, error)

    def _start(self) -> None:
        if self._writer is not None and not self._writer.done():
            return
        try:
            self._writer = asyncio.get_running_loop().create_task(self._write())
        except RuntimeError:
            return  # no loop yet: the next row from the loop starts the writer

    # -- the writer ------------------------------------------------------------------------

    def _batch(self) -> tuple[list[TurnRow], dict[str, Any]]:
        """The oldest unsent rows that fit one post. A single row over the body's cap can
        never be accepted: it is dropped and counted."""
        rows: list[TurnRow] = []
        body: dict[str, Any] = {"tenantId": self.tenant_id, "turns": []}
        limit = int(MATERIALS["maxJsonBytes"])
        for row in list(self._unsent)[: int(JOURNAL["maxBatchTurns"])]:
            trial = {**body, "turns": [*body["turns"], row.payload()]}
            try:
                size = len(json.dumps(trial, ensure_ascii=False).encode("utf-8"))
            except (TypeError, ValueError) as error:
                # A row that cannot be written as JSON would stop every later row behind it.
                self._unsent.remove(row)
                self.stats.dropped += 1
                log.error(
                    "journal row not encodable dropped session=%s turn=%d: %s",
                    self.session_id, row.turn_id, error,
                )
                continue
            if size > limit:
                if not rows:
                    self._unsent.popleft()
                    self.stats.dropped += 1
                    log.error(
                        "journal row over the body cap dropped session=%s turn=%d chars=%d",
                        self.session_id, row.turn_id, len(row.text),
                    )
                    continue
                break
            rows.append(row)
            body = trial
        return rows, body

    async def _gather(self) -> None:
        """Wait until there is a batch to send: full, due, or the journal is closing."""
        while not self._unsent and not self._closing:
            self._wake.clear()
            await self._wake.wait()
        if self._closing or len(self._unsent) >= int(JOURNAL["maxBatchTurns"]):
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time() + float(JOURNAL["flushSeconds"])
        while not self._closing and len(self._unsent) < int(JOURNAL["maxBatchTurns"]):
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), remaining)

    async def _write(self) -> None:
        delay = float(JOURNAL["retrySeconds"])
        while True:
            await self._gather()
            rows, body = self._batch()
            if not rows:
                if self._closing and not self._unsent:
                    return
                continue
            try:
                answer = await self._transport(body)
            except JournalRefused as refusal:
                self.stats.refused = refusal.status
                self.stats.dropped += len(self._unsent)
                log.error(
                    "journal refused session=%s status=%d: %d unsent turns dropped, "
                    "nothing more is journalled", self.session_id, refusal.status,
                    len(self._unsent),
                )
                self._unsent.clear()
                return
            except Exception as error:  # noqa: BLE001 - retried with the same keys
                self.stats.failures += 1
                log.warning(
                    "journal post failed session=%s rows=%d retry_s=%.1f: %s",
                    self.session_id, len(rows), delay, error,
                )
                if self._closing:
                    return  # close() bounds the wait; what is unsent is reported there
                with contextlib.suppress(TimeoutError):
                    # Closing cuts the wait short for one last try.
                    await asyncio.wait_for(self._stop.wait(), delay)
                delay = min(delay * 2, float(JOURNAL["maxRetrySeconds"]))
                continue
            delay = float(JOURNAL["retrySeconds"])
            for _row in rows:
                self._unsent.popleft()
            if self._overflowing and len(self._unsent) < int(JOURNAL["maxBufferedTurns"]):
                self._overflowing = False
            self.stats.sent += len(rows)
            self._observe(answer, len(rows))

    def _observe(self, answer: dict[str, Any], rows: int) -> None:
        duplicates = int(answer.get("duplicates", 0) or 0)
        conflicts = list(answer.get("conflicts", []) or [])
        self.stats.duplicates += duplicates
        self.stats.conflicts += len(conflicts)
        if conflicts:
            # Another row is stored under these keys: it is kept, this one is not.
            log.error(
                "journal conflict session=%s keys=%s", self.session_id,
                ",".join(f"{c.get('turnId')}:{c.get('seq')}" for c in conflicts),
            )
        log.debug(
            "journal sent session=%s rows=%d accepted=%s duplicates=%d",
            self.session_id, rows, answer.get("accepted"), duplicates,
        )

    async def close(self) -> None:
        """Send what is left, waiting at most ``closeSeconds``. Never raises."""
        self._closing = True
        self._wake.set()
        self._stop.set()
        writer = self._writer
        if writer is None or writer.done():
            if self._unsent and self.stats.refused is None:
                self._writer = writer = asyncio.get_running_loop().create_task(self._write())
            else:
                return
        try:
            await asyncio.wait_for(asyncio.shield(writer), float(JOURNAL["closeSeconds"]))
        except Exception as error:  # noqa: BLE001 - the session still closes
            writer.cancel()
            with contextlib.suppress(BaseException):
                await writer
            log.debug("journal close stopped session=%s: %r", self.session_id, error)
        self.stats.unsent_at_close = len(self._unsent)
        if self._unsent:
            log.error(
                "journal closed with %d turns unsent session=%s", len(self._unsent),
                self.session_id,
            )
        log.info(
            "journal closed session=%s sent=%d duplicates=%d conflicts=%d dropped=%d "
            "failures=%d", self.session_id, self.stats.sent, self.stats.duplicates,
            self.stats.conflicts, self.stats.dropped, self.stats.failures,
        )


# -- what the session journals ------------------------------------------------------------


def _beat_fields(live: Any, beat: Any) -> dict[str, Any]:
    engine = getattr(live, "engine", None)
    phase = getattr(beat, "task_phase", "") if beat is not None else ""
    assessment = getattr(beat, "assessment", None)
    decision = getattr(beat, "decision", None)
    return {
        "beat": getattr(beat, "kind", None),
        "target_id": getattr(beat, "segment_id", None),
        "stage": phase or getattr(engine, "stage", None),
        "verdict": getattr(assessment, "verdict", None),
        "action": getattr(decision, "action", None),
    }


def journal_conversation_item(
    journal: TurnJournal | None, live: Any, item: Any, *, owner: Any, scripted: bool,
    words: str = "", latency_ms: dict[str, float] | None = None,
) -> None:
    """A message the conversation took: the learner's ``words`` (said, or typed in the chat)
    or a tutor turn that ended. ``owner`` is the beat current as it arrived. A tutor row's text
    is the turn as generated, markers included, when the item is the current beat's; ``heard``
    is what the conversation recorded, which a cut turn ends early."""
    if journal is None or live is None:
        return
    try:
        role = str(getattr(item, "role", ""))
        fields = _beat_fields(live, owner)
        if role == "user":
            text = words.strip()
            if not text:
                return
            kind = TYPED if str(getattr(item, "id", "")).startswith("typed:") else SAID
            journal.learner(
                text, kind=kind, beat=fields["beat"], target_id=fields["target_id"],
                stage=fields["stage"],
            )
        elif role == "assistant":
            heard = (getattr(item, "text_content", None) or "").strip()
            generated = (
                str(getattr(live, "generated_text", "") or "").strip()
                if not scripted and owner is not None and owner is getattr(live, "current", None)
                else ""
            )
            text = generated or heard
            if not text:
                return
            journal.tutor(
                text, kind=SCRIPTED if scripted else GENERATED, heard=heard,
                spoken=bool(heard), interrupted=bool(getattr(item, "interrupted", False)),
                latency_ms=latency_ms, **fields,
            )
    except Exception as error:  # noqa: BLE001 - the journal never breaks a turn
        log.warning("conversation item not journalled: %s", error)


def journal_tap(state: Any, words: str) -> None:
    """A tap that stands for words (I'm confused), taken as the learner's turn."""
    journal = getattr(state, "turn_journal", None)
    live = getattr(state, "live_lesson", None)
    if journal is None or live is None:
        return
    try:
        fields = _beat_fields(live, getattr(live, "current", None))
        journal.learner(
            words, kind=TAPPED, beat=fields["beat"], target_id=fields["target_id"],
            stage=fields["stage"],
        )
    except Exception as error:  # noqa: BLE001
        log.warning("tap not journalled: %s", error)


def session_journal(
    settings: Any, *, session_id: str, tenant_id: str, lease_generation: int,
) -> TurnJournal | None:
    """The session's journal, posting to the web app; None without an internal web origin."""
    base_url = getattr(settings, "web_internal_url", "")
    if not base_url:
        return None
    secret = getattr(settings, "worker_shared_secret", "") or settings.livekit_api_secret
    return TurnJournal(
        session_id=session_id,
        tenant_id=tenant_id,
        transport=http_transport(base_url=base_url, secret=secret, session_id=session_id),
        lease_generation=lease_generation,
    )


__all__ = [
    "JournalRefused",
    "TurnJournal",
    "TurnRow",
    "http_transport",
    "journal_conversation_item",
    "journal_tap",
    "session_journal",
]
