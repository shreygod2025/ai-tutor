#!/usr/bin/env python
"""Turn the worker's log into a per-session timeline of the tutor brain's decisions.

The worker writes one ``brain event=...`` line per decision (``tutor_agent/lesson/brain_log.py``).
This reads those lines back, from a file or from stdin, picks one session, and prints them
grouped by beat so a session can be followed turn by turn: what the learner said, what the
model read, what code decided, what went on the board, and why something was cut or refused.

    docker compose logs agent | python scripts/brain-trace.py
    docker compose logs agent | python scripts/brain-trace.py --session 616cbc7f
    python scripts/brain-trace.py worker.log --list
    python scripts/brain-trace.py worker.log --event verdict --event steer
    python scripts/brain-trace.py worker.log --board
    python scripts/brain-trace.py worker.log --speech

Without ``--session`` the most recent session in the log is shown. ``--list`` names the
sessions seen with their line counts. ``--event`` keeps only those events (repeatable).
``--raw`` prints the lines as logged instead of the timeline. ``--board`` rebuilds the board
ledger (the board as the learner saw it, refusals inline, headings left empty) and
``--speech`` lists every voice segment with why it stopped; both are the same renderers
the worker uses for ``board-<session>.md`` (``tutor_agent/board_ledger.py``), so a Railway
log gives the same ledger a local session writes.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers" / "agent" / "src"))

from tutor_agent.board_ledger import (  # after the path is known
    BoardLedger,
    SpeechTrace,
    parse_brain_line,
)

parse = parse_brain_line


def read_lines(path: str | None) -> list[str]:
    if path and path != "-":
        return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    return sys.stdin.read().splitlines()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("log", nargs="?", default="-", help="log file, or - for stdin")
    parser.add_argument("--session", help="session id or a prefix of it (default: the latest)")
    parser.add_argument("--event", action="append", help="keep only these events")
    parser.add_argument("--list", action="store_true", help="list sessions and exit")
    parser.add_argument("--raw", action="store_true", help="print the lines as logged")
    parser.add_argument("--board", action="store_true", help="rebuild the board ledger")
    parser.add_argument("--speech", action="store_true", help="every speech segment and its stop")
    args = parser.parse_args(argv)

    entries: list[dict[str, str]] = []
    for parsed in (parse(line) for line in read_lines(args.log)):
        # The worker logs each line twice (plain and JSON-wrapped): keep one.
        if parsed and (not entries or parsed != entries[-1]):
            entries.append(parsed)
    if not entries:
        print("no brain lines found (is the worker log the input, and LOG_LEVEL at least INFO?)")
        return 1
    sessions: Counter[str] = Counter(e.get("session", "(no session)") for e in entries)
    if args.list:
        for session, count in sessions.most_common():
            print(f"{count:6d}  {session}")
        return 0
    wanted = args.session
    if wanted:
        matches = [s for s in sessions if s.startswith(wanted)]
        if not matches:
            print(f"no session starts with {wanted!r}; sessions: {', '.join(sessions)}")
            return 1
        wanted = matches[0]
    else:
        # The latest session: the one whose first line comes last.
        first_seen: dict[str, int] = {}
        for index, entry in enumerate(entries):
            first_seen.setdefault(entry.get("session", "(no session)"), index)
        wanted = max(first_seen, key=first_seen.get)  # type: ignore[arg-type]
    chosen = [e for e in entries if e.get("session", "(no session)") == wanted]
    if args.board:
        ledger = BoardLedger(None)
        for entry in chosen:
            ledger.feed(entry)
        ledger.session = wanted
        print(ledger.render(), end="")
        return 0
    if args.speech:
        trace = SpeechTrace(None)
        for entry in chosen:
            trace.feed(entry)
        trace.session = wanted
        print(trace.render(), end="")
        return 0
    if args.event:
        keep = set(args.event)
        chosen = [e for e in chosen if e["event"] in keep]
    print(f"session {wanted}: {len(chosen)} brain lines")
    if args.raw:
        for entry in chosen:
            print(" ".join(f"{k}={v}" for k, v in entry.items()))
        return 0
    turn = None
    for entry in chosen:
        this = entry.get("turn")
        if this != turn:
            turn = this
            print(f"\n== beat {turn}")
        event = entry["event"]
        body = " ".join(
            f"{k}={v}" for k, v in entry.items() if k not in ("event", "session", "turn")
        )
        marker = {
            "learner": ">>", "heard": ">>", "learner_turn": ">>", "beat": "##", "begin": "##",
            "spoken": "<<", "verdict": "==", "policy": "==", "assess": "==",
            "assess_deviation": "==", "steer": "->", "advance": "->", "note_refused": "xx",
            "row_unsaid": "xx", "board_withheld": "xx", "board_tool": "[]",
            "board_said": "[]", "speech": "))", "ink_heard": "[]", "ink_run": "[]",
            "ink_unheard": "xx", "board_dropped": "xx", "list_left": "xx",
        }.get(event, "  ")
        print(f"{marker} {event:<18} {body}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
