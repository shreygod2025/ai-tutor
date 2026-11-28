#!/usr/bin/env python
"""Measure how far the board's ink is from the tutor's voice in one session.

Two ledgers go in. The worker's brain lines say when each board marker was heard
(``ink_heard``), how long its operation was held for its sentence and how long it then
queued before its ink was published (``ink_run hold_ms queue_ms``; ``saves_queued`` counts
the checkpoint saves it asked for, never waited on), and which markers never fired or were
never drawn
(``ink_unheard``, ``board_dropped``). The browser's ``[tutor]`` console lines, saved one
JSON object per line, say when each batch arrived (``ink.arrive``), when each shape's ink
starts and how long it runs (``ink.commit startsAtMs durationMs waitMs``; a later
``ink.catch_up`` moves the windows of the shapes it sped up), and when the voice was heard
to start and stop (``voice.onset`` / ``voice.offset``). Every browser ``t`` and
``startsAtMs`` is wall time in epoch milliseconds, one clock.

    python -I scripts/ink-sync-measure.py --worker worker.log --browser console.jsonl
    python -I scripts/ink-sync-measure.py --worker worker.log --browser console.jsonl \\
        --session 616cbc7f --json ink-sync.json

Each committed shape is joined to the nearest ``voice.onset`` (its ink start minus that
onset: negative means the ink started before the voice) and its ink end to the nearest
``voice.offset`` (negative: the ink finished before the voice stopped). Printed as counts
and p50 / p95 / max; ``--json`` writes the same numbers. Without ``--session`` the latest
session in the worker log is used. The standard library only.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BRAIN = re.compile(r"brain event=(?P<event>\S+)(?P<rest>.*)$")
FIELD = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|\S+)')
CONSOLE = re.compile(r"\[tutor\]\s+(?P<event>[A-Za-z_.]+)\s*(?P<rest>\{.*\})?\s*$")


# -- reading ---------------------------------------------------------------------------


def brain_fields(line: str) -> dict[str, str] | None:
    """One worker log line as ``{"event": ..., field: value}``, or None."""
    text = line.strip()
    if text.startswith("{"):  # the JSON-wrapped copy of a line
        try:
            text = str(json.loads(text).get("message", ""))
        except ValueError:
            return None
    match = BRAIN.search(text)
    if match is None:
        return None
    fields = {"event": match.group("event")}
    for key, value in FIELD.findall(match.group("rest")):
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        fields[key] = value
    return fields


def worker_entries(lines: list[str], session: str | None) -> tuple[str, list[dict[str, str]]]:
    """The chosen session's brain lines, each once. The latest session when none is named."""
    entries: list[dict[str, str]] = []
    for line in lines:
        fields = brain_fields(line)
        # The worker logs each line twice (plain and JSON-wrapped): keep one.
        if fields and (not entries or fields != entries[-1]):
            entries.append(fields)
    first_seen: dict[str, int] = {}
    for index, entry in enumerate(entries):
        if entry.get("session"):
            first_seen.setdefault(entry["session"], index)
    if session:
        matches = [name for name in first_seen if name.startswith(session)]
        chosen = matches[0] if matches else session
    else:
        chosen = max(first_seen, key=first_seen.__getitem__) if first_seen else ""
    return chosen, [e for e in entries if e.get("session", "") == chosen]


def browser_events(lines: list[str]) -> list[dict[str, Any]]:
    """Every ``[tutor]`` line of the browser ledger: one JSON object per line with an
    ``event`` key, or a ``[tutor] <event> {json}`` console line."""
    events: list[dict[str, Any]] = []
    for line in lines:
        text = line.strip()
        if not text:
            continue
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except ValueError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("event"), str):
                events.append(parsed)
            continue
        match = CONSOLE.search(text)
        if match is None:
            continue
        event: dict[str, Any] = {"event": match.group("event")}
        try:
            fields = json.loads(match.group("rest") or "{}")
        except ValueError:
            fields = {}
        if isinstance(fields, dict):
            event.update(fields)
        events.append(event)
    return events


# -- numbers ---------------------------------------------------------------------------


def number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(result) else result


def percentile(ordered: list[float], share: float) -> float:
    """Nearest rank on a sorted, non-empty list."""
    return ordered[min(len(ordered) - 1, max(0, round(share * (len(ordered) - 1))))]


def stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "min": round(ordered[0]),
        "p50": round(percentile(ordered, 0.5)),
        "p95": round(percentile(ordered, 0.95)),
        "max": round(ordered[-1]),
    }


def signed_stats(deltas: list[float]) -> dict[str, Any]:
    """Signed deltas, plus their magnitude and how many fell either side of zero."""
    summary = stats(deltas)
    if deltas:
        magnitude = sorted(abs(d) for d in deltas)
        summary["abs_p50"] = round(percentile(magnitude, 0.5))
        summary["abs_p95"] = round(percentile(magnitude, 0.95))
        summary["before"] = sum(d < 0 for d in deltas)
        summary["after"] = sum(d > 0 for d in deltas)
    return summary


def nearest(ordered: list[float], value: float) -> float | None:
    if not ordered:
        return None
    at = bisect.bisect_left(ordered, value)
    candidates = ordered[max(0, at - 1) : at + 1]
    return min(candidates, key=lambda c: (abs(c - value), c))


# -- measuring -------------------------------------------------------------------------


def measure(worker: list[dict[str, str]], browser: list[dict[str, Any]]) -> dict[str, Any]:
    heard = [e for e in worker if e["event"] == "ink_heard"]
    runs = [e for e in worker if e["event"] == "ink_run"]
    unheard = Counter(e.get("reason", "") for e in worker if e["event"] == "ink_unheard")
    dropped = Counter(e.get("reason", "") for e in worker if e["event"] == "board_dropped")

    def values(rows: list[dict[str, str]], key: str) -> list[float]:
        return [v for v in (number(row.get(key)) for row in rows) if v is not None]

    onsets = sorted(
        t for t in (number(e.get("t")) for e in browser if e.get("event") == "voice.onset")
        if t is not None
    )
    offsets = sorted(
        t for t in (number(e.get("t")) for e in browser if e.get("event") == "voice.offset")
        if t is not None
    )
    arrivals = [e for e in browser if e.get("event") == "ink.arrive"]
    commits = [dict(e) for e in browser if e.get("event") == "ink.commit"]
    # A catch-up moves the windows of the shapes it sped up: the last window stands.
    by_id = {str(c.get("id")): c for c in commits if c.get("id") is not None}
    for caught in (e for e in browser if e.get("event") == "ink.catch_up"):
        for moved in caught.get("shapes") or []:
            if isinstance(moved, dict) and str(moved.get("id")) in by_id:
                by_id[str(moved["id"])].update(
                    startsAtMs=moved.get("startsAtMs"), durationMs=moved.get("durationMs")
                )
    waits: list[float] = []
    starts: list[float] = []
    ends: list[float] = []
    for commit in commits:
        wait = number(commit.get("waitMs"))
        if wait is not None:
            waits.append(wait)
        start = number(commit.get("startsAtMs"))
        duration = number(commit.get("durationMs"))
        if start is None:
            continue
        onset = nearest(onsets, start)
        if onset is not None:
            starts.append(start - onset)
        if duration is not None:
            offset = nearest(offsets, start + duration)
            if offset is not None:
                ends.append(start + duration - offset)
    # The worker's publish and the browser's arrival, joined on the batch's segment. Both
    # are wall clocks, so this is transport only when worker and browser share a machine.
    published: dict[str, float] = {}
    for run in runs:
        at = number(run.get("at_ms"))
        for segment in (run.get("segments") or "").split(","):
            if segment and at is not None:
                published.setdefault(segment, at)
    transport = [
        t - published[str(e.get("audioSegmentId"))]
        for e in arrivals
        if str(e.get("audioSegmentId")) in published and (t := number(e.get("t"))) is not None
    ]
    return {
        "worker": {
            "heard": len(heard),
            "runs": len(runs),
            "unheard": dict(unheard),
            "dropped": dict(dropped),
            "hold_ms": stats(values(runs, "hold_ms")),
            "queue_ms": stats(values(runs, "queue_ms")),
            "send_ms": stats(values(runs, "send_ms")),
            "saves_queued": int(sum(values(runs, "saves_queued"))),
            "total_ms": stats(values(runs, "total_ms")),
        },
        "browser": {
            "arrived": len(arrivals),
            "committed": len(commits),
            "ops": dict(Counter(str(c.get("op", "")) for c in commits)),
            "voice_onsets": len(onsets),
            "voice_offsets": len(offsets),
            "wait_ms": stats(waits),
            "start_minus_onset_ms": signed_stats(starts),
            "end_minus_offset_ms": signed_stats(ends),
        },
        "publish_to_arrive_ms": stats(transport),
    }


def _line(name: str, summary: dict[str, Any], signed: bool = False) -> str:
    if not summary.get("n"):
        return f"{name:<40} n=0"
    text = (
        f"{name:<40} n={summary['n']} p50={summary['p50']} p95={summary['p95']} "
        f"max={summary['max']} min={summary['min']}"
    )
    if signed:
        text += (
            f" |d| p50={summary['abs_p50']} p95={summary['abs_p95']}"
            f" (before {summary['before']}, after {summary['after']})"
        )
    return text


def report(session: str, result: dict[str, Any]) -> list[str]:
    worker, browser = result["worker"], result["browser"]
    unheard = ", ".join(f"{k} {v}" for k, v in worker["unheard"].items()) or "none"
    dropped = ", ".join(f"{k} {v}" for k, v in worker["dropped"].items()) or "none"
    ops = ", ".join(f"{k} {v}" for k, v in browser["ops"].items()) or "none"
    lines = [
        f"session {session or '(none)'}",
        (
            f"worker: {worker['heard']} markers heard, {worker['runs']} published ink; "
            f"unheard: {unheard}; dropped: {dropped}"
        ),
        _line("worker hold_ms (heard -> its sentence)", worker["hold_ms"]),
        _line("worker queue_ms (release -> publish)", worker["queue_ms"]),
        _line("worker send_ms (publish)", worker["send_ms"]),
        f"worker checkpoint saves asked for: {worker['saves_queued']}",
        _line("worker total_ms (heard -> op done)", worker["total_ms"]),
        (
            f"browser: {browser['arrived']} batches arrived, {browser['committed']} shapes "
            f"committed ({ops}), {browser['voice_onsets']} voice onsets, "
            f"{browser['voice_offsets']} offsets"
        ),
        _line("browser waitMs (arrive -> ink start)", browser["wait_ms"]),
        _line("ink start - nearest voice.onset (ms)", browser["start_minus_onset_ms"], True),
        _line("ink end - nearest voice.offset (ms)", browser["end_minus_offset_ms"], True),
        _line("worker publish -> browser arrive (ms)", result["publish_to_arrive_ms"]),
    ]
    if browser["committed"] and not browser["voice_onsets"]:
        lines.append(
            "no voice.onset lines: the meter heard nothing (look for mouth.blocked in the ledger)"
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--worker", required=True, help="the worker log (brain lines)")
    parser.add_argument("--browser", required=True, help="the browser ledger, JSON per line")
    parser.add_argument("--session", help="session id or a prefix of it (default: the latest)")
    parser.add_argument("--json", dest="json_out", help="also write the numbers to this file")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # a Windows console is cp1252 by default

    def read(path: str) -> list[str]:
        return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()

    session, worker = worker_entries(read(args.worker), args.session)
    result = {"session": session, **measure(worker, browser_events(read(args.browser)))}
    for line in report(session, result):
        print(line)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
