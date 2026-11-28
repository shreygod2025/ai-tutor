#!/usr/bin/env python
"""Where a session's waits went, stage by stage, from the worker's log.

Every learner turn the worker answers is timed from the moment the learner stopped speaking
to the moment the tutor's voice was audible, cut into the stages the session logs:

- ``final``: the recogniser's final transcript (``turn_ended stt=``, LiveKit's
  ``transcription_delay``);
- ``turn``: the end of the turn, handed to the lesson (``turn_ended eot=``);
- ``decided``: the lesson's decision what to do with it: the private assessor's reading of
  an answer, or at once for a turn no assessor reads (``llm phase=expression|replay`` or
  ``wait``); ``assess`` is the assessor's own call and ``assess_ttft`` its first token;
- ``first_token``: the speaking model's first token (``first_sentence ttft= seconds=``);
- ``released``: the turn's first sentence released to the voice (``first_sentence``);
- ``voice``: the voice's first audio byte for that sentence (``speech what=first_byte
  ttfb=``, a socket opened on the way included);
- ``audible``: the tutor's voice playing out in the room (``speech what=state
  state=speaking``).

Each is printed as the time since the learner stopped speaking, and the summary gives each
stage's own share (what it added after the one before) as p50 / p95 / max. The turn
stages are measured exactly as the session's own ``turn_metrics`` lines measure them
(``tutor_agent.turn_metrics``, replayed on the log's timestamps), so a log whose session
closed and one cut off mid-lesson read the same. LiveKit's own end-to-end figure for the
tutor's replies (``turn latency role=assistant e2e=``) is summarised beside them.

Startup is timed from the worker taking the job (``received job request``, else the
session's first line) to the lesson loaded (``teaching the compiled lesson``) and the
session ready (``official LiveKit AgentSession started``), and from the learner joining the
room (``speech what=learner_joined``; in an older log, the ``student joined ...; greeting``
line less ``LIMITS.session.greetingDelaySeconds``, marked ``~``) to the greeting audible.

    python scripts/latency-breakdown.py worker.log
    docker compose logs agent | python scripts/latency-breakdown.py --session 616cbc7f
    python scripts/latency-breakdown.py railway-agent.log --all --json latency.json

The log is the worker's own, at ``LOG_LEVEL`` INFO or lower, as Railway prints it (each line
ends ``timestamp="..."``) or as LiveKit's JSON handler writes it (``{"message": ...,
"timestamp": ...}``); every time is the line's record timestamp. Without ``--session`` the
latest session in the log is read; ``--all`` reads every one and adds a summary over them.
``--list`` names the sessions. Needs only the standard library and the worker's source.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers" / "agent" / "src"))

from tutor_agent.board_ledger import parse_brain_line  # noqa: E402  (after the path is known)
from tutor_agent.limits import SESSION  # noqa: E402
from tutor_agent.turn_metrics import TurnMetrics, TurnRecord, percentile  # noqa: E402

SESSION_RE = re.compile(
    r"(?:session=|__sess_)([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)
TIMESTAMP_FIELD = re.compile(r'timestamp="?(\d{4}-\d\d-\d\dT[0-9:.]+(?:Z|[+-]\d\d:?\d\d)?)"?')
LEADING_TIME = re.compile(r"^(\d{4}-\d\d-\d\d[T ][0-9:.,]+(?:Z|[+-]\d\d:?\d\d)?)")
LATENCY_LINE = re.compile(r"turn latency role=(\w+) session=\S+ (.*)$")
LATENCY_FIELD = re.compile(r"(\w+)=([0-9.]+)s")
#: The turn stages in the order they happen, each after the one before.
STAGES = ("final", "turn", "decided", "first_token", "released", "voice", "audible")
STAGE_HELP = {
    "final": "recogniser's final transcript",
    "turn": "end of turn, handed to the lesson",
    "decided": "lesson's decision (assessor's reading)",
    "first_token": "speaking model's first token",
    "released": "first sentence to the voice",
    "voice": "voice's first audio byte",
    "audible": "voice audible in the room",
}


@dataclass
class Line:
    at: float
    session: str
    message: str
    brain: dict[str, str] | None


@dataclass
class SessionLog:
    session: str
    lines: list[Line] = field(default_factory=list)


def _epoch(text: str) -> float | None:
    text = text.strip().replace(",", ".").replace(" ", "T", 1)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # Railway prints nanoseconds; datetime takes six digits.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.timestamp()


def read_line(raw: str) -> tuple[float, str, str] | None:
    """A log line's record time, its session and its message, or None when it has none."""
    text = raw.strip()
    if not text:
        return None
    message, at = text, None
    if text.startswith("{"):
        try:
            record = json.loads(text)
        except ValueError:
            return None
        message = str(record.get("message", ""))
        at = _epoch(str(record.get("timestamp", "")))
        room = str(record.get("room", ""))
        session = SESSION_RE.search(message) or SESSION_RE.search(room)
    else:
        stamped = TIMESTAMP_FIELD.search(text)
        leading = LEADING_TIME.search(text)
        at = _epoch(stamped.group(1)) if stamped else None
        if at is None and leading:
            at = _epoch(leading.group(1))
        session = SESSION_RE.search(text)
    if at is None or session is None:
        return None
    return at, session.group(1), message


def read_sessions(lines: list[str]) -> OrderedDict[str, SessionLog]:
    sessions: OrderedDict[str, SessionLog] = OrderedDict()
    seen: set[tuple[float, str]] = set()
    for raw in lines:
        read = read_line(raw)
        if read is None:
            continue
        at, session, message = read
        key = (at, message.strip()[:200])
        if key in seen:  # the same record twice (plain and JSON-wrapped)
            continue
        seen.add(key)
        log = sessions.setdefault(session, SessionLog(session))
        log.lines.append(Line(at, session, message, parse_brain_line(message)))
    for log in sessions.values():
        log.lines.sort(key=lambda line: line.at)
    return sessions


# -- the turns ---------------------------------------------------------------------------


@dataclass
class Turn:
    record: TurnRecord
    #: When the speaking model's call that made the turn's first sentence started.
    expression_started: float | None = None
    learner_words: str = ""
    #: Spoken (``learner_turn spoken=yes``), or typed, tapped or drawn.
    spoken: bool = True

    def since_speech(self) -> dict[str, float | None]:
        """Seconds from the learner's voice stopping to each stage; None where the turn had
        none. A spoken turn was accepted ``eot`` after their voice stopped; a typed one is
        timed from its arrival, with no final and no end of turn."""
        r = self.record
        base = r.eot if r.eot is not None else 0.0

        def after_turn(at: float | None) -> float | None:
            return None if at is None else base + max(0.0, at - r.started)

        first_token = (
            after_turn(self.expression_started + r.expr_ttft)
            if self.expression_started is not None and r.expr_ttft is not None
            else None
        )
        released = after_turn(r.released)
        voice = (
            released + r.voice_ttfb
            if released is not None and r.voice_ttfb is not None else None
        )
        return {
            "final": r.stt,
            "turn": r.eot,
            "decided": after_turn(r.decided),
            "first_token": first_token,
            "released": released,
            "voice": voice,
            "audible": after_turn(r.spoke_at),
        }


def replay_turns(log: SessionLog) -> list[Turn]:
    """The session's learner turns, measured by ``TurnMetrics`` on the log's own clock."""
    clock = {"now": 0.0}
    metrics = TurnMetrics(log.session, clock=lambda: clock["now"], write=lambda _line: None)
    turns: dict[int, Turn] = {}
    heard = ""
    for line in log.lines:
        brain = line.brain
        if brain is None:
            continue
        event = brain.get("event", "")
        fields = {key: value for key, value in brain.items() if key != "event"}
        clock["now"] = line.at
        metrics.observe(event, fields)
        if event == "heard":
            heard = fields.get("text", "")
        record = metrics.open
        if record is None:
            continue
        turn = turns.setdefault(id(record), Turn(record))
        if event == "learner_turn" and not turn.learner_words:
            turn.learner_words = heard
            turn.spoken = str(fields.get("spoken", "yes")) == "yes"
        if event == "first_sentence" and turn.expression_started is None:
            seconds = _number(fields.get("seconds"))
            if seconds is not None:
                turn.expression_started = line.at - seconds
    metrics.close()
    ordered = {id(record): record for record in metrics.totals.turns}
    return [turns[key] for key in ordered if key in turns]


def _number(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def livekit_e2e(log: SessionLog) -> list[float]:
    """LiveKit's own end-to-end figure for each tutor reply (``turn latency e2e=``)."""
    out = []
    for line in log.lines:
        match = LATENCY_LINE.search(line.message)
        if match and match.group(1) == "assistant":
            fields = dict(LATENCY_FIELD.findall(match.group(2)))
            if "e2e" in fields:
                out.append(float(fields["e2e"]))
    return out


# -- startup -------------------------------------------------------------------------------


def startup(log: SessionLog) -> dict[str, Any]:
    """Seconds from the job to the lesson loaded and the session ready, and from the
    learner joining to the greeting audible."""
    first = log.lines[0].at if log.lines else None
    job = next((x.at for x in log.lines if "received job request" in x.message), first)
    loaded = next((x.at for x in log.lines if "teaching the compiled lesson" in x.message), None)
    ready = next(
        (x.at for x in log.lines if "official LiveKit AgentSession started" in x.message), None,
    )
    joined, estimated = None, False
    for line in log.lines:
        if line.brain and line.brain.get("event") == "speech" and (
            line.brain.get("what") == "learner_joined"
        ):
            joined = line.at
            break
    if joined is None:
        greeting = next((x.at for x in log.lines if "student joined room=" in x.message), None)
        if greeting is not None:
            joined, estimated = greeting - float(SESSION["greetingDelaySeconds"]), True
    audible = None
    if joined is not None:
        audible = next(
            (
                x.at for x in log.lines
                if x.at >= joined and x.brain and x.brain.get("event") == "speech"
                and x.brain.get("what") == "state" and x.brain.get("state") == "speaking"
            ),
            None,
        )

    def gap(a: float | None, b: float | None) -> float | None:
        return None if a is None or b is None else max(0.0, b - a)

    return {
        "job_to_loaded_s": gap(job, loaded),
        "job_to_ready_s": gap(job, ready),
        "join_to_audible_s": gap(joined, audible),
        "join_estimated": estimated,
        "job_to_audible_s": gap(job, audible),
    }


# -- report --------------------------------------------------------------------------------


def stage_shares(turn: Turn) -> dict[str, float | None]:
    """What each stage added after the one before it, in seconds."""
    times = turn.since_speech()
    shares: dict[str, float | None] = {}
    previous: float | None = 0.0
    for stage in STAGES:
        at = times[stage]
        if stage == "final":
            shares[stage] = at
            continue  # the final and the end of turn both count from the voice stopping
        shares[stage] = None if at is None or previous is None else max(0.0, at - previous)
        previous = at if at is not None else previous
    return shares


def summarise(values: list[float]) -> dict[str, float | None]:
    return {
        "n": len(values),
        "p50": percentile(values, 0.5),
        "p95": percentile(values, 0.95),
        "max": max(values, default=None),
    }


def measure(log: SessionLog) -> dict[str, Any]:
    turns = replay_turns(log)
    rows = []
    for turn in turns:
        r = turn.record
        rows.append({
            "learner_turn": r.ordinal,
            "turn": r.turn,
            "outcome": r.outcome or "none",
            "graded": r.graded,
            "spoken": turn.spoken,
            "heard": turn.learner_words,
            "since_speech_s": turn.since_speech(),
            "stage_s": stage_shares(turn),
            "assess_s": r.assess,
            "assess_ttft_s": r.assess_ttft,
            "voice_reopened": r.voice_reopened,
        })
    summary = {}
    for stage in STAGES:
        summary[f"since_speech.{stage}"] = summarise(
            [row["since_speech_s"][stage] for row in rows
             if row["since_speech_s"][stage] is not None]
        )
        summary[f"stage.{stage}"] = summarise(
            [row["stage_s"][stage] for row in rows if row["stage_s"][stage] is not None]
        )
    summary["assess"] = summarise([row["assess_s"] for row in rows if row["assess_s"]])
    e2e = livekit_e2e(log)
    summary["livekit_e2e"] = summarise(e2e)
    return {
        "session": log.session, "startup": startup(log), "turns": rows,
        "livekit_e2e_s": e2e, "summary": summary,
    }


def _fmt(value: float | None, mark: str = "") -> str:
    return "-" if value is None else f"{mark}{value:.2f}"


def print_session(result: dict[str, Any]) -> None:
    print(f"session {result['session']}")
    s = result["startup"]
    mark = "~" if s["join_estimated"] else ""
    print(
        f"  startup: job->lesson loaded {_fmt(s['job_to_loaded_s'])} s, job->ready "
        f"{_fmt(s['job_to_ready_s'])} s, learner joined->greeting audible "
        f"{_fmt(s['join_to_audible_s'], mark)} s, job->greeting audible "
        f"{_fmt(s['job_to_audible_s'])} s"
    )
    rows = result["turns"]
    if not rows:
        print("  no learner turns")
        return
    print("  seconds after the learner stopped speaking:")
    header = f"  {'#':>3} {'outcome':8} " + " ".join(f"{stage:>11}" for stage in STAGES)
    print(header + "  heard")
    for row in rows:
        times = row["since_speech_s"]
        graded = "*" if row["graded"] else " " if row["spoken"] else "t"
        heard = (row["heard"] or "")[:40]
        print(
            f"  {row['learner_turn']:>3} {row['outcome'][:7] + graded:8} "
            + " ".join(f"{_fmt(times[stage]):>11}" for stage in STAGES)
            + f"  {heard!r}"
        )
    print("  (* the assessor read the turn; t typed; a turn with no final and no end of turn is "
          "timed from its arrival)")
    print_summary(result["summary"])


def print_summary(summary: dict[str, Any]) -> None:
    print(f"  {'stage':48} {'n':>3} {'p50':>6} {'p95':>6} {'max':>6}   since speech p50/p95")
    for stage in STAGES:
        share, total = summary[f"stage.{stage}"], summary[f"since_speech.{stage}"]
        label = f"{stage}: {STAGE_HELP[stage]}"
        print(
            f"  {label:48} {share['n']:>3} {_fmt(share['p50']):>6} {_fmt(share['p95']):>6} "
            f"{_fmt(share['max']):>6}   {_fmt(total['p50'])} / {_fmt(total['p95'])}"
        )
    for name, label in (("assess", "assessor's call"), ("livekit_e2e", "LiveKit e2e (reply)")):
        row = summary[name]
        print(
            f"  {label:48} {row['n']:>3} {_fmt(row['p50']):>6} {_fmt(row['p95']):>6} "
            f"{_fmt(row['max']):>6}"
        )


def combined(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Every session's turns together, and their startups."""
    rows = [row for result in results for row in result["turns"]]
    summary: dict[str, Any] = {}
    for stage in STAGES:
        summary[f"since_speech.{stage}"] = summarise(
            [r["since_speech_s"][stage] for r in rows if r["since_speech_s"][stage] is not None]
        )
        summary[f"stage.{stage}"] = summarise(
            [r["stage_s"][stage] for r in rows if r["stage_s"][stage] is not None]
        )
    summary["assess"] = summarise([r["assess_s"] for r in rows if r["assess_s"]])
    summary["livekit_e2e"] = summarise(
        [value for result in results for value in result["livekit_e2e_s"]]
    )
    for key in ("job_to_loaded_s", "job_to_ready_s", "join_to_audible_s", "job_to_audible_s"):
        summary[f"startup.{key}"] = summarise(
            [result["startup"][key] for result in results if result["startup"][key] is not None]
        )
    return {"sessions": len(results), "turns": len(rows), "summary": summary}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("log", nargs="?", default="-", help="worker log file, or - for stdin")
    parser.add_argument("--session", help="session id or a prefix of it (default: the latest)")
    parser.add_argument("--all", action="store_true", help="every session in the log")
    parser.add_argument("--list", action="store_true", help="list the sessions and exit")
    parser.add_argument("--json", help="also write the numbers to this file")
    args = parser.parse_args(argv)
    # A learner's words in Hindi must not stop the report on a console that cannot show them.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(errors="replace")

    text = (
        Path(args.log).read_text(encoding="utf-8", errors="replace")
        if args.log != "-" else sys.stdin.read()
    )
    sessions = read_sessions(text.splitlines())
    if not sessions:
        print("no timed session lines found (is this the worker's log, at LOG_LEVEL INFO?)")
        return 1
    if args.list:
        for log in sessions.values():
            print(f"{len(log.lines):6d}  {log.session}")
        return 0
    if args.all:
        chosen = list(sessions.values())
    elif args.session:
        chosen = [log for log in sessions.values() if log.session.startswith(args.session)]
        if not chosen:
            print(f"no session starts with {args.session!r}; sessions: {', '.join(sessions)}")
            return 1
    else:
        chosen = [max(sessions.values(), key=lambda log: log.lines[-1].at)]
    results = [measure(log) for log in chosen]
    for result in results:
        print_session(result)
        print()
    report: dict[str, Any] = {"sessions": results}
    if len(results) > 1:
        overall = combined(results)
        report["all"] = overall
        print(f"all {overall['sessions']} sessions, {overall['turns']} learner turns")
        print_summary(overall["summary"])
        startups = overall["summary"]
        print(
            "  startup p50/p95: job->ready "
            f"{_fmt(startups['startup.job_to_ready_s']['p50'])} / "
            f"{_fmt(startups['startup.job_to_ready_s']['p95'])} s, joined->audible "
            f"{_fmt(startups['startup.join_to_audible_s']['p50'])} / "
            f"{_fmt(startups['startup.join_to_audible_s']['p95'])} s"
        )
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
