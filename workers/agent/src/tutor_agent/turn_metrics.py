"""How each learner turn went, measured: one ``turn_metrics`` log line per turn.

A ``TurnMetrics`` listens to one session's brain lines (``tutor-agent.brain``, the events the
session already logs, read from the record's structured fields) and measures, from the moment
a learner turn is accepted (``learner_turn``) until the next one:

- ``queue_ms``: the longest any lesson work waited behind earlier work (``queue_wait``);
- ``decided_ms``: from the learner's turn to the decision what to do with it (``llm`` phase
  ``expression``, ``replay`` or ``wait``, or the engine's ``wait`` on the open question);
- ``heard_ms``: from that decision to the tutor's voice becoming audible (``speech`` state
  ``speaking``): for a replay, how long the learner waited to hear their request met;
- ``pause_ack_ms``: from a pause (or resume) arriving (``student_action_received``) to the
  session processing it (``student_action``);
- ``save_ms`` and ``saves``: the longest checkpoint save and how many ran (``save``);
- ``silent``: the floor came back to the learner (the agent went from thinking to listening)
  with no tutor speech and no deliberate wait, and not because they took it. ``superseded``
  marks a turn the learner took the floor from before the tutor had answered it (a typed
  line, a hand or a drawing arriving, ``student_action_received``, or their voice,
  ``speech what=learner_speaking``, while the answer was being made), which is neither: what
  happened decides it, not whether the floor's return or their next turn was logged first.

The stages of the voice loop, each where the session measured it:

- ``eot_ms`` and ``stt_ms``: from the learner's voice stopping to the end of their turn, and
  to the recogniser's final, as LiveKit measured them (``turn_ended``): the wait before the
  turn is handed over, which every other measure starts after;
- ``assess_ttft_ms`` and ``assess_ms``: the private assessment's first token and its whole
  call (``llm`` phase ``assessment``, ``ttft`` and ``seconds``, a call cut short left out);
- ``expr_ttft_ms``: the expression call's first token (``first_sentence``, ``ttft``);
- ``released_ms``: from the learner's turn to its first sentence released to the voice
  (``first_sentence``);
- ``voice_ttfb_ms`` and ``voice_reopened``: the voice's first byte for the turn's first
  sentence, a socket opened on the way included, and whether its request had to open one
  (``speech what=first_byte``);
- ``first_audio_ms``: from the learner's turn to the tutor's voice audible (``speech`` state
  ``speaking``).

``close`` ends the last turn and logs ``turn_metrics_summary`` with the session's counters
and percentiles, each stage's among them. The voice's socket is counted over the whole
session, whoever made the tutor speak (a learner's turn, the tutor's own next beat, a
scripted line, the greeting): ``voice_reopened`` is every request that had to open a socket
before its sentence could go (``speech what=request_opened``, any sentence of any turn), and
``voice_refreshes`` and ``voice_refresh_failed`` the sockets the voice's keeper replaced, and
failed to (``speech what=voice_refresh``). The thresholds the measures are held to are
``LIMITS.slo``; they are read by the real-path harness and by whoever reads the log, never
acted on here. The queue, save, decision and pause measures also ride on each tutor turn in
the turn journal (``current``).

The clock is injectable so a harness on virtual time measures the same way.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from tutor_agent.board_ledger import parse_brain_line
from tutor_agent.lesson.brain_log import RECORD_ATTRIBUTE

log = logging.getLogger("tutor-agent")

BRAIN_LOGGER = "tutor-agent.brain"
#: The agent states LiveKit reports; ``speaking`` means the voice is audible.
SPEAKING, THINKING = "speaking", "thinking"
FLOOR_STATES = frozenset({"listening", "idle"})
DECISIONS = {"expression": "reply", "replay": "replay", "wait": "wait"}
#: The learner's controls whose handling is timed (``pause_ack_ms``).
CONTROLS = frozenset({"pause", "resume"})
#: The learner's actions that take the floor: a turn of theirs (``LEARNER_TURN_ACTIONS``).
TAKES_FLOOR = frozenset({"chat", "confused", "drew"})


@dataclass
class TurnRecord:
    """One learner turn, from its acceptance to the next."""

    ordinal: int
    started: float
    turn: int | None = None
    outcome: str | None = None
    decided: float | None = None
    #: The voice first audible after the decision, and after the turn at all (a recovery
    #: line with no decision still means the learner heard the tutor).
    heard: float | None = None
    spoke_at: float | None = None
    thinking: bool = False
    #: The floor came back to the learner with nothing said; ``taken``: they took it first.
    returned: bool = False
    taken: bool = False
    queue_ms: float = 0.0
    save_ms: float = 0.0
    saves: int = 0
    pause_ack_ms: float | None = None
    stale_dropped: int = 0
    #: The voice loop's stages, in seconds as the brain lines carry them; ``released`` is
    #: the clock's time the first sentence went to the voice.
    eot: float | None = None
    stt: float | None = None
    assess_ttft: float | None = None
    assess: float | None = None
    expr_ttft: float | None = None
    released: float | None = None
    voice_ttfb: float | None = None
    voice_reopened: bool | None = None

    @property
    def spoke(self) -> bool:
        return self.spoke_at is not None

    @property
    def graded(self) -> bool:
        """The turn's words went to the private assessor."""
        return self.assess is not None

    def stages(self) -> dict[str, float | None]:
        """The voice loop's stages in milliseconds, None where the turn had none."""

        def ms(seconds: float | None) -> float | None:
            return None if seconds is None else seconds * 1000

        def since_turn(at: float | None) -> float | None:
            return None if at is None else max(0.0, at - self.started) * 1000

        return {
            "eot": ms(self.eot),
            "stt": ms(self.stt),
            "assess_ttft": ms(self.assess_ttft),
            "assess": ms(self.assess),
            "expr_ttft": ms(self.expr_ttft),
            "released": since_turn(self.released),
            "voice_ttfb": ms(self.voice_ttfb),
            "first_audio": since_turn(self.spoke_at),
        }

    @property
    def silent(self) -> bool:
        return not self.spoke and self.outcome != "wait" and self.returned

    @property
    def superseded(self) -> bool:
        return not self.spoke and self.outcome != "wait" and not self.returned

    def measures(self) -> dict[str, float]:
        """The turn's numbers so far, in milliseconds (what the journal's tutor row carries)."""
        out: dict[str, float] = {"queueWait": round(self.queue_ms), "save": round(self.save_ms)}
        if self.decided is not None:
            out["decided"] = round((self.decided - self.started) * 1000)
        if self.decided is not None and self.heard is not None:
            out["decidedToHeard"] = round(max(0.0, self.heard - self.decided) * 1000)
        if self.pause_ack_ms is not None:
            out["pauseAck"] = round(self.pause_ack_ms)
        return out


def _ms(value: float | None) -> str:
    return "-" if value is None else str(round(value))


def percentile(values: list[float], share: float) -> float | None:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * share // 1))
    return ordered[int(rank) - 1]


@dataclass
class SessionTotals:
    turns: list[TurnRecord] = field(default_factory=list)
    pause_acks: list[float] = field(default_factory=list)
    saves: list[float] = field(default_factory=list)
    queue_waits: list[float] = field(default_factory=list)
    stale_dropped: int = 0
    #: Requests to the voice that had to open a socket first, and the keeper's refreshes.
    request_opens: int = 0
    refreshes: int = 0
    refresh_failed: int = 0


class TurnMetrics(logging.Handler):
    """Attach to the brain logger for one session (``attach``); ``close`` at its end."""

    def __init__(
        self,
        session_id: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        write: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(level=logging.INFO)
        self.session_id = session_id
        self._clock = clock
        self._write = write or log.info
        self.totals = SessionTotals()
        self.open: TurnRecord | None = None
        self._arrived: dict[str, list[float]] = {}
        self._closed = False

    # -- events ------------------------------------------------------------------------

    def emit(self, record: logging.LogRecord) -> None:
        try:
            carried = getattr(record, RECORD_ATTRIBUTE, None)
            if carried is not None:
                event, fields = carried
            else:
                parsed = parse_brain_line(record.getMessage())
                if parsed is None:
                    return
                event = parsed.pop("event")
                fields = parsed
            if str(fields.get("session", "")) != self.session_id:
                return
            self.observe(str(event), fields)
        except Exception:  # noqa: BLE001 - measuring never breaks a turn
            pass

    def observe(self, event: str, fields: dict[str, Any]) -> None:
        now = self._clock()
        turn = self.open
        if event == "learner_turn":
            self._finish()
            self.open = TurnRecord(ordinal=len(self.totals.turns) + 1, started=now)
        elif event == "llm":
            phase = str(fields.get("phase", ""))
            outcome = DECISIONS.get(phase)
            if turn is not None and outcome is not None and turn.decided is None:
                turn.decided, turn.outcome = now, outcome
                turn.turn = _int(fields.get("turn"))
            if turn is not None and phase == "assessment" and not _flag(fields.get("halted")):
                # The reading the turn was answered on: a call cut short read nothing.
                turn.assess = _float(fields.get("seconds"))
                turn.assess_ttft = _float(fields.get("ttft"))
        elif event == "turn_ended" and turn is not None:
            turn.eot, turn.stt = _float(fields.get("eot")), _float(fields.get("stt"))
        elif event == "first_sentence" and turn is not None and turn.released is None:
            turn.released, turn.expr_ttft = now, _float(fields.get("ttft"))
        elif (
            event == "speech" and fields.get("what") == "first_byte"
            and turn is not None and turn.voice_ttfb is None
        ):
            turn.voice_ttfb = _float(fields.get("ttfb"))
            turn.voice_reopened = _flag(fields.get("reopened"))
        elif event == "speech" and fields.get("what") == "request_opened":
            self.totals.request_opens += 1
        elif event == "speech" and fields.get("what") == "voice_refresh":
            if _flag(fields.get("ok")):
                self.totals.refreshes += 1
            else:
                self.totals.refresh_failed += 1
        elif event == "wait" and turn is not None and turn.spoke_at is None:
            # The engine waits on the open question (a fragment, a remark): deliberate, on
            # either path, the private assessor's or the speaking model's own reading.
            turn.outcome = "wait"
            if turn.decided is None:
                turn.decided, turn.turn = now, _int(fields.get("turn"))
        elif event == "speech" and fields.get("what") == "state":
            state = str(fields.get("state", ""))
            if turn is None:
                return
            if state == SPEAKING:
                if turn.spoke_at is None:
                    turn.spoke_at = now
                if turn.heard is None and turn.decided is not None:
                    turn.heard = now
            elif state == THINKING:
                turn.thinking = True
            elif (
                state in FLOOR_STATES and turn.thinking and turn.spoke_at is None
                and not turn.taken
            ):
                turn.returned = True
        elif event == "speech" and fields.get("what") == "learner_speaking":
            self._taken(turn)
        elif event == "student_action_received" and fields.get("kind") in TAKES_FLOOR:
            self._taken(turn)
        elif event == "queue_wait":
            waited = float(fields.get("ms", 0) or 0)
            self.totals.queue_waits.append(waited)
            if turn is not None:
                turn.queue_ms = max(turn.queue_ms, waited)
        elif event == "save":
            took = float(fields.get("ms", 0) or 0)
            self.totals.saves.append(took)
            if turn is not None:
                turn.save_ms = max(turn.save_ms, took)
                turn.saves += 1
        elif event == "student_action_received" and fields.get("kind") in CONTROLS:
            self._arrived.setdefault(str(fields["kind"]), []).append(now)
        elif event == "student_action" and fields.get("kind") in CONTROLS:
            arrivals = self._arrived.get(str(fields["kind"]))
            if arrivals:
                took = (now - arrivals.pop(0)) * 1000
                self.totals.pause_acks.append(took)
                if turn is not None:
                    turn.pause_ack_ms = max(turn.pause_ack_ms or 0.0, took)
        elif event == "stale_dropped":
            self.totals.stale_dropped += 1
            if turn is not None:
                turn.stale_dropped += 1

    @staticmethod
    def _taken(turn: TurnRecord | None) -> None:
        """The learner took the floor while the answer to their turn was being made: if the
        floor had not come back to them with nothing said, their next turn supersedes it."""
        if turn is not None and turn.thinking and turn.spoke_at is None and not turn.returned:
            turn.taken = True

    # -- lines ---------------------------------------------------------------------------

    def current(self) -> dict[str, float] | None:
        """The open turn's measures so far, or None before the first learner turn."""
        return self.open.measures() if self.open is not None else None

    def _finish(self) -> None:
        turn = self.open
        if turn is None:
            return
        self.open = None
        self.totals.turns.append(turn)
        decided = None if turn.decided is None else (turn.decided - turn.started) * 1000
        heard = (
            None if turn.decided is None or turn.heard is None
            else max(0.0, turn.heard - turn.decided) * 1000
        )
        stages = turn.stages()
        reopened = "-" if turn.voice_reopened is None else "yes" if turn.voice_reopened else "no"
        self._write(
            f"turn_metrics session={self.session_id} learner_turn={turn.ordinal} "
            f"turn={turn.turn if turn.turn is not None else '-'} outcome={turn.outcome or 'none'} "
            f"decided_ms={_ms(decided)} heard_ms={_ms(heard)} queue_ms={_ms(turn.queue_ms)} "
            f"save_ms={_ms(turn.save_ms)} saves={turn.saves} "
            f"pause_ack_ms={_ms(turn.pause_ack_ms)} silent={'yes' if turn.silent else 'no'} "
            f"superseded={'yes' if turn.superseded else 'no'} "
            + " ".join(
                f"{name}_ms={_ms(stages[name])}"
                for name in ("eot", "stt", "assess_ttft", "assess", "expr_ttft", "released")
            )
            + f" voice_ttfb_ms={_ms(stages['voice_ttfb'])} voice_reopened={reopened}"
            + f" first_audio_ms={_ms(stages['first_audio'])}"
        )

    def close(self) -> dict[str, Any]:
        """End the last turn and log the session's summary, once. Returns the summary."""
        if self._closed:
            return self.summary()
        self._closed = True
        self._finish()
        summary = self.summary()
        self._write(
            "turn_metrics_summary "
            + " ".join(f"{key}={'-' if value is None else value}" for key, value in summary.items())
        )
        return summary

    def summary(self) -> dict[str, Any]:
        totals = self.totals
        heard = [
            (t.heard - t.decided) * 1000 for t in totals.turns
            if t.decided is not None and t.heard is not None
        ]
        replays = [
            (t.heard - t.decided) * 1000 for t in totals.turns
            if t.outcome == "replay" and t.decided is not None and t.heard is not None
        ]

        def rounded(value: float | None) -> int | None:
            return None if value is None else round(value)

        summary: dict[str, Any] = {
            "session": self.session_id,
            "turns": len(totals.turns),
            "silent": sum(t.silent for t in totals.turns),
            "superseded": sum(t.superseded for t in totals.turns),
            "stale_dropped": totals.stale_dropped,
            "heard_p50_ms": rounded(percentile(heard, 0.5)),
            "heard_p95_ms": rounded(percentile(heard, 0.95)),
            "replays": len(replays),
            "replay_heard_max_ms": rounded(max(replays, default=None)),
            "pause_acks": len(totals.pause_acks),
            "pause_ack_p95_ms": rounded(percentile(totals.pause_acks, 0.95)),
            "pause_ack_max_ms": rounded(max(totals.pause_acks, default=None)),
            "queue_wait_max_ms": rounded(max(totals.queue_waits, default=None)),
            "saves": len(totals.saves),
            "save_p50_ms": rounded(percentile(totals.saves, 0.5)),
            "save_p95_ms": rounded(percentile(totals.saves, 0.95)),
        }
        # Each stage of the voice loop over the turns that had it; the first audio of the
        # graded turns (the ones the private assessor read) on its own.
        staged = [(turn, turn.stages()) for turn in totals.turns]
        for name in (
            "eot", "stt", "assess_ttft", "assess", "expr_ttft", "released", "voice_ttfb",
            "first_audio",
        ):
            values = [stages[name] for _turn, stages in staged if stages[name] is not None]
            summary[f"{name}_p50_ms"] = rounded(percentile(values, 0.5))
            summary[f"{name}_p95_ms"] = rounded(percentile(values, 0.95))
        graded = [
            stages["first_audio"] for turn, stages in staged
            if turn.graded and stages["first_audio"] is not None
        ]
        summary["graded_first_audio_p50_ms"] = rounded(percentile(graded, 0.5))
        summary["graded_first_audio_p95_ms"] = rounded(percentile(graded, 0.95))
        summary["voice_reopened"] = totals.request_opens
        summary["voice_refreshes"] = totals.refreshes
        summary["voice_refresh_failed"] = totals.refresh_failed
        return summary


def _int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    """A brain line's number, carried or parsed back from the line; None for anything else."""
    if isinstance(value, bool):
        return None
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _flag(value: Any) -> bool:
    """A brain line's flag, carried (a bool) or parsed back from the line (``yes``)."""
    return value is True or str(value).lower() in ("yes", "true")


def attach(session_id: str, *, clock: Callable[[], float] = time.monotonic) -> TurnMetrics:
    """Start measuring ``session_id``'s turns."""
    metrics = TurnMetrics(session_id, clock=clock)
    logging.getLogger(BRAIN_LOGGER).addHandler(metrics)
    return metrics


def detach(metrics: TurnMetrics | None) -> dict[str, Any] | None:
    """Stop measuring and log the summary. Never raises."""
    if metrics is None:
        return None
    try:
        logging.getLogger(BRAIN_LOGGER).removeHandler(metrics)
        return metrics.close()
    except Exception as error:  # noqa: BLE001
        log.warning("turn metrics not closed session=%s: %s", metrics.session_id, error)
        return None


__all__ = ["TurnMetrics", "TurnRecord", "attach", "detach", "percentile"]
