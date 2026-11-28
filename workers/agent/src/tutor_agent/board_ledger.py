"""The board as the learner saw it, and every speech segment with its stop reason, both
rebuilt from brain lines alone.

The worker logs one ``brain event=... key=value`` line per board decision
(``continuous_board.py``), per revealed token's sentence (``board_said``) and per voice
segment (``speech``). This module turns those lines into a per-session board ledger and a
speech timeline. The worker uses it to keep ``board-<session>.md`` current while a lesson
runs (``dev_transcript.py``); ``scripts/brain-trace.py --board`` and ``--speech`` use it on
a worker log after the fact, so a complaint about the board or the voice can be diagnosed
from the files without running the lesson again.

Only the standard library is used: the script runs wherever the repo is checked out.
"""

from __future__ import annotations

import json
import re
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Any

LINE = re.compile(r"brain event=(?P<event>\S+)(?P<rest>.*)$")
FIELD = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|\S+)')

#: What a ledger line is. ``refused`` lines are inline where the item would have been.
DRAWN_KINDS = ("heading", "note", "own", "question", "visual", "piece", "image", "mark")
EVENT_KINDS = ("clear", "restore")
#: The status of a board item a turn taught and never wrote, which code put up whole
#: (``board_owed``): its draw is the ledger's next line, so it is not counted as undrawn.
OWED = "OWED"

#: Refusal reasons whose text is already on the board, so the ledger may show it.
#: Any other refused text is shown by length only.
PUBLIC_REASONS = (
    "already on the board",
    "already revealed",
    "piece already drawn",
    "same as an earlier note",
    "says what a lesson note says",
    "restored from checkpoint",
)


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return value


def parse_brain_line(line: str) -> dict[str, str] | None:
    """The event and fields of one log line, or None when it is not a brain line."""
    text = line.strip()
    # Lines may be plain or JSON-wrapped ({"message": "brain event=...", ...}).
    if text.startswith("{"):
        try:
            text = str(json.loads(text).get("message", ""))
        except ValueError:
            return None
    match = LINE.search(text)
    if match is None:
        return None
    fields: dict[str, str] = OrderedDict(event=match.group("event"))
    for key, value in FIELD.findall(match.group("rest")):
        fields[key] = _unquote(value)
    return fields


def _int(value: str | None) -> int | None:
    try:
        return int(float(value)) if value not in (None, "") else None
    except ValueError:
        return None


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


@dataclass
class Entry:
    """One line of the ledger: a thing drawn, a refusal, a board event, or ink that never
    went up (``status`` LEFT for a list the voice stopped inside, UNHEARD for a marker that
    never fired)."""

    kind: str
    text: str = ""
    refused: str = ""
    status: str = ""
    detail: str = ""
    y: int | None = None
    t: float | None = None
    turn: str = ""
    beat: str = ""
    segment: str = ""
    step: str = ""
    token: str = ""
    said: str = ""
    #: What the model read in the learner's words on the turn that drew it (its accepted
    #: INTENT); "" for a turn no learner words led to.
    intent: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def drawn(self) -> bool:
        return not self.refused and self.kind in DRAWN_KINDS

    def render(self) -> str:
        where = " ".join(
            part
            for part in (
                f"t={self.t:.1f}s" if self.t is not None else "",
                f"turn {self.turn}" if self.turn else "",
                self.beat,
                f"seg={self.segment}" if self.segment else "",
                f"step={self.step}" if self.step else "",
                f"intent={self.intent}" if self.intent else "",
                f"y={self.y}" if self.y is not None else "",
            )
            if part
        )
        if self.refused:
            what = f"**REFUSED {self.kind}** ({self.refused})"
        elif self.status:
            what = f"**{self.status} {self.kind}**"
        else:
            what = f"**{self.kind}**"
        body = f'"{self.text}"' if self.text else ""
        detail = f" {self.detail}" if self.detail else ""
        token = f" `[[{self.token}]]`" if self.token else ""
        said = f' -- said: "{self.said}"' if self.said else ""
        return f"- [{where}] {what} {body}{detail}{token}{said}".rstrip()


@dataclass
class _Attribution:
    """A session's current board generation and speech waiting for its queued ink."""

    start: int = 0
    last_draw: int = 0
    pending: dict[tuple[str, str], str] = field(default_factory=dict)


class BoardLedger:
    """Feed brain events in log order; render the board top to bottom in draw order."""

    def __init__(self, session: str | None = None) -> None:
        self.session = session
        self.entries: list[Entry] = []
        self._turn = ""
        self._beat = ""
        self._segment = ""
        self._t: float | None = None
        self._intent = ""
        self._event_session = session or ""
        self._event_source_id = ""
        self._event_source_token = ""
        self._attributions: dict[str, _Attribution] = {}

    # -- feeding -------------------------------------------------------------

    def feed(self, fields: dict[str, str]) -> bool:
        """Consume one parsed brain line. True when the ledger changed."""
        if self.session is not None and fields.get("session", "") not in ("", self.session):
            return False
        self._event_session = fields.get("session") or self.session or ""
        self._event_source_id = fields.get("source_id", "")
        self._event_source_token = fields.get("source_token", "")
        event = fields.get("event", "")
        if fields.get("turn"):
            self._turn = fields["turn"]
        if fields.get("t"):
            self._t = _float(fields["t"])
        if event == "begin":
            self._beat = fields.get("kind", "")
            self._segment = fields.get("target", "") or fields.get("segment", "") or self._segment
            self._intent = ""  # a beat code started: no learner words led to it
            return False
        if event in ("learner_turn", "turn_shape", "assess", "replay"):
            # The turn's accepted reading of the learner's words, on every row it draws.
            self._intent = "again" if event == "replay" else fields.get("intent", "")
            return False
        if event == "board_tool":
            return self._board_tool(fields)
        if event == "board" and fields.get("drawn") == "none":
            self._add(
                Entry(
                    kind="note",
                    refused=fields.get("reason", "refused"),
                    token=fields.get("token", ""),
                    detail=f"listed={fields['listed']}" if fields.get("listed") else "",
                )
            )
            return True
        if event == "note_refused":
            self._add(
                self._refusal(
                    "own", fields.get("reason", "refused"), fields.get("text", ""),
                    detail=f"like={fields['like']}" if fields.get("like") else "",
                )
            )
            return True
        if event == "withheld" and fields.get("where") == "board":
            self._add(
                Entry(
                    kind="note", refused=f"withheld {fields.get('reason', '')}".strip(),
                    token=fields.get("id", ""),
                )
            )
            return True
        if event == "draw":
            return self._attach_token(
                fields.get("id", ""), fields.get("token", ""), self._event_source_id,
            )
        if event == "board_said":
            return self._attach_sentence(
                fields.get("token", ""), fields.get("text", ""), self._event_source_id,
            )
        if event == "list_left":
            why = fields.get("reason", "") or "not said"
            self._add(
                Entry(
                    kind="list", status="LEFT", token=fields.get("id", ""),
                    detail=f"({why}) lines {fields.get('lines', '')}", extra={"why": why},
                )
            )
            return True
        if event == "board_owed":
            # Taught and never written by the turn: code puts it up whole now (its draw is
            # the line after this one).
            why = fields.get("why", "")
            self._add(
                Entry(
                    kind="item", status=OWED, token=fields.get("item", ""),
                    text=fields.get("text", ""),
                    detail=f"{fields.get('kind', '')} ({why}) put up whole by code".strip(),
                    extra={"why": why},
                )
            )
            return True
        if event == "example_unsaid":
            self._add(
                Entry(
                    kind="example", status="UNSAID", token=fields.get("example", ""),
                    detail="(never pointed to)", extra={"why": "never pointed to"},
                )
            )
            return True
        if event == "ink_unheard":
            why = fields.get("reason", "")
            self._add(
                Entry(
                    kind="marker", status="UNHEARD", token=fields.get("token", ""),
                    detail=(
                        f"({why}) offset={fields.get('offset', '')} "
                        f"audible={fields.get('audible', '')} spoken={fields.get('spoken', '')}"
                    ),
                    extra={"why": why},
                )
            )
            return True
        return False

    def _board_tool(self, fields: dict[str, str]) -> bool:
        op = fields.get("op", "")
        written = fields.get("written", "yes") != "no"
        reason = fields.get("reason", "")
        if op == "heading":
            self._add(
                Entry(kind="heading", text=fields.get("title", ""))
                if written
                else self._refusal("heading", reason, fields.get("title", ""))
            )
        elif op == "write":
            role = fields.get("role", "note")
            if written:
                detail = ""
                if fields.get("col"):
                    beside = " (beside)" if fields.get("beside") == "yes" else ""
                    detail = f"col {fields['col']}{beside}"
                marks = _int(fields.get("marks"))
                if marks:
                    detail = f"{detail} marks={marks}".strip()
                self._add(Entry(kind=role, text=fields.get("text", ""), detail=detail))
            else:
                self._add(self._refusal(role, reason, fields.get("text", "")))
        elif op == "diagram":
            kind = fields.get("kind", "")
            if not written:
                self._add(self._refusal("visual", reason, fields.get("title", "")))
            elif kind == "image":
                self._add(
                    Entry(
                        kind="image", text=fields.get("title", ""),
                        detail=f"asset={fields.get('asset_id', '')}",
                    )
                )
            else:
                return False  # the block's pieces follow as their own lines
        elif op == "piece":
            self._add(
                Entry(
                    kind="visual" if fields.get("part") == "0" else "piece",
                    text=fields.get("text", ""),
                    detail=(
                        f"{fields.get('kind', '')} part {fields.get('part', '')}"
                        f"/{fields.get('parts_total', '')}"
                    ),
                )
            )
        elif op == "mark":
            kind = fields.get("kind", "mark")
            if fields.get("placed", "yes") != "no":
                self._add(
                    Entry(
                        kind="mark", text=fields.get("phrase", ""),
                        detail=f"{kind} on \"{fields.get('on', '')}\"",
                        token=fields.get("token", ""),
                    )
                )
            else:
                self._add(
                    Entry(
                        kind="mark", text=fields.get("phrase", ""), refused=reason or "not placed",
                        detail=kind, token=fields.get("token", ""),
                    )
                )
        elif op == "capacity":
            self._add(
                Entry(
                    kind=fields.get("what", "item"), refused=f"board full: {reason}",
                    detail=f"height={fields.get('height', '')} shapes={fields.get('shapes', '')}",
                )
            )
        elif op == "visual":
            self._add(
                Entry(
                    kind="visual", refused=reason or "not drawn",
                    detail=f"chars={fields.get('chars', '')}",
                )
            )
        elif op == "clear":
            self._add(Entry(kind="clear", detail=f"shapes={fields.get('shapes', '')}"))
        elif op == "restore":
            self._add(
                Entry(
                    kind="restore",
                    detail=(
                        f"commands={fields.get('commands', '')} "
                        f"blocks={fields.get('blocks', '')}"
                    ),
                )
            )
        else:
            return False
        last = self.entries[-1]
        last.y = _int(fields.get("y"))
        last.step = fields.get("step", "") or last.step
        if fields.get("beat"):
            last.beat = fields["beat"]
        if fields.get("target") or fields.get("segment"):
            last.segment = fields.get("target") or fields["segment"]
        if op in EVENT_KINDS:
            # A clear or replacement worker starts another board generation. Unmatched
            # speech from the old one must never label a newly drawn copy of its token.
            state = self._attribution()
            state.start = state.last_draw = len(self.entries)
            state.pending.clear()
        return True

    def _refusal(self, kind: str, reason: str, text: str, detail: str = "") -> Entry:
        # Refused text is shown only when it is already on the board; a key or a model
        # response that never reached the learner stays out of the ledger.
        public = any(reason.startswith(known) for known in PUBLIC_REASONS)
        return Entry(
            kind=kind,
            refused=reason or "refused",
            text=text if public else "",
            detail=" ".join(
                part for part in (detail, "" if public else f"chars={len(text)}") if part
            ),
        )

    def _add(self, entry: Entry) -> None:
        entry.t = self._t if entry.t is None else entry.t
        entry.turn = entry.turn or self._turn
        entry.beat = entry.beat or self._beat
        entry.segment = entry.segment or self._segment
        entry.intent = entry.intent or self._intent
        entry.extra["session"] = self._event_session
        if self._event_source_id:
            entry.extra["source_id"] = self._event_source_id
            entry.extra["source"] = self._event_source_token
        self.entries.append(entry)
        if entry.drawn and (entry.token or self._event_source_id):
            key = self._source_key(entry.token, self._event_source_id)
            entry.said = self._attribution().pending.get(key, "")

    def _attribution(self) -> _Attribution:
        return self._attributions.setdefault(self._event_session, _Attribution())

    def _same_session(self, entry: Entry) -> bool:
        return entry.extra.get("session", "") == self._event_session

    @staticmethod
    def _source_key(token: str, source_id: str) -> tuple[str, str]:
        return (source_id, "") if source_id else ("", token)

    def _attach_token(self, token: str, source: str = "", source_id: str = "") -> bool:
        """Name a draw's lines and join speech that arrived before the ordered board job.

        ``token`` is the board's id; ``source`` is the original caption marker when code
        renamed it (an ``ask`` or an own note) or an inline visual has no compiler id.
        """
        source = source or token
        if not source:
            return False
        state = self._attribution()
        key = self._source_key(source, source_id)
        changed = False
        for entry in self.entries[state.last_draw :]:
            if (
                self._same_session(entry) and entry.drawn
                and not entry.token and entry.kind != "mark"
                and (not source_id or entry.extra.get("source_id") == source_id)
            ):
                entry.token = token or source
                entry.extra["source"] = source
                entry.said = entry.said or state.pending.get(key, "")
                changed = True
        if changed and not source_id:
            state.pending.pop(key, None)
        state.last_draw = len(self.entries)
        return changed

    def _attach_sentence(self, token: str, sentence: str, source_id: str = "") -> bool:
        """The sentence the tutor said around a token goes on the lines it put up."""
        if not token or not sentence:
            return False
        state = self._attribution()
        key = self._source_key(token, source_id)
        targets = [
            entry for entry in self.entries[state.start :]
            if self._same_session(entry) and entry.drawn and not entry.said
            and self._source_key(
                entry.extra.get("source", entry.token), entry.extra.get("source_id", ""),
            ) == key
        ]
        for entry in targets:
            entry.said = sentence
        if source_id or not targets:
            # An occurrence id is unique even when a marker such as [[ask]] is reused.
            # Retain it for every piece that the same queued operation has yet to draw.
            state.pending[key] = sentence
        return bool(targets)

    # -- reading -------------------------------------------------------------

    def empty_headings(self) -> list[Entry]:
        """Headings with nothing drawn under them before the next heading or clear."""
        empty: list[Entry] = []
        open_heading: Entry | None = None
        filled = False
        for entry in self.entries:
            if entry.kind in ("heading", "clear", "restore") and not entry.refused:
                if open_heading is not None and not filled:
                    empty.append(open_heading)
                open_heading = entry if entry.kind == "heading" else None
                filled = False
            elif entry.drawn and entry.kind != "mark":
                filled = True
        if open_heading is not None and not filled:
            empty.append(open_heading)
        return empty

    def summary(self) -> dict[str, Any]:
        drawn: Counter[str] = Counter(e.kind for e in self.entries if e.drawn)
        refusals: Counter[str] = Counter(e.refused for e in self.entries if e.refused)
        marks: Counter[str] = Counter(
            e.detail.split(" on ")[0] for e in self.entries if e.kind == "mark" and e.drawn
        )
        undrawn: Counter[str] = Counter(
            f"{e.status} ({e.extra.get('why', '')})" for e in self.entries
            if e.status and e.status != OWED
        )
        owed: Counter[str] = Counter(
            e.extra.get("why", "") for e in self.entries if e.status == OWED
        )
        return {
            "drawn": dict(drawn),
            "refusals": dict(refusals),
            "marks": dict(marks),
            "undrawn": dict(undrawn),
            "owed": dict(owed),
            "empty_headings": self.empty_headings(),
        }

    def render(self) -> str:
        lines = [f"# Board ledger {self.session or ''}".rstrip(), ""]
        lines.append(
            "One line per thing drawn, top to bottom in draw order; a refusal sits where the "
            "item would have appeared. `t` is seconds since the board was created."
        )
        lines.append("")
        lines.extend(entry.render() for entry in self.entries)
        if not self.entries:
            lines.append("_(nothing drawn yet)_")
        summary = self.summary()
        lines.extend(["", "## Summary", ""])
        def counts(name: str, empty: str) -> str:
            return ", ".join(f"{k} {v}" for k, v in summary[name].items()) or empty

        lines.append("Drawn: " + counts("drawn", "nothing"))
        lines.append("Refusals: " + counts("refusals", "none"))
        lines.append("Marks: " + counts("marks", "none"))
        lines.append("Never drawn: " + counts("undrawn", "none"))
        lines.append("Taught, never written, put up by code: " + counts("owed", "none"))
        empty = summary["empty_headings"]
        lines.append(f"Headings with nothing under them: {len(empty)}")
        for entry in empty:
            lines.append(f'- turn {entry.turn or "?"}: "{entry.text}"')
        return "\n".join(lines) + "\n"


@dataclass
class Segment:
    """One voice segment: a TTS run, from its first word to its stop."""

    seg: str
    turn: str = ""
    t: float | None = None
    first: str = ""
    chars: int | None = None
    audio_s: float | None = None
    stop: str = ""
    cause: str = ""
    source: str = ""

    def render(self) -> str:
        when = f"t={self.t:.1f}s " if self.t is not None else ""
        turn = f"turn {self.turn} " if self.turn else ""
        size = " ".join(
            part
            for part in (
                f"chars={self.chars}" if self.chars is not None else "",
                f"audio={self.audio_s:.1f}s" if self.audio_s is not None else "",
            )
            if part
        )
        stop = self.stop or "no end logged (worker closed or still speaking)"
        cause = f" <- {self.cause}" if self.cause else ""
        src = f" [{self.source}]" if self.source else ""
        return f'- seg {self.seg} [{when}{turn}{size}]{src} "{self.first}" -> {stop}{cause}'


class SpeechTrace:
    """Every speech segment in order, with why it stopped."""

    def __init__(self, session: str | None = None) -> None:
        self.session = session
        self.segments: list[Segment] = []
        self.events: list[str] = []
        self._by_seg: dict[str, Segment] = {}
        self._last_cause = ""
        self._last_source = ""

    def feed(self, fields: dict[str, str]) -> bool:
        if self.session is not None and fields.get("session", "") not in ("", self.session):
            return False
        event = fields.get("event", "")
        t = _float(fields.get("t"))
        when = f"t={t:.1f}s " if t is not None else ""
        if event == "student_action":
            self._last_cause = f"student action {fields.get('kind', '')}"
            return False
        if event != "speech":
            return False
        what = fields.get("what", "")
        seg = fields.get("seg", "")
        if what == "created":
            self._last_source = fields.get("source", "")
            self.events.append(
                f"{when}created by {fields.get('source', '?')} handle={fields.get('handle', '')}"
            )
        elif what == "started":
            segment = Segment(
                seg=seg, turn=fields.get("turn", ""), t=t, first=fields.get("first", ""),
                source=self._last_source,
            )
            self._by_seg[seg] = segment
            self.segments.append(segment)
            self._last_cause = ""
        elif what in ("finished", "interrupted", "error", "empty"):
            segment = self._by_seg.get(seg)
            if segment is None:
                segment = Segment(seg=seg, turn=fields.get("turn", ""), t=t)
                self._by_seg[seg] = segment
                self.segments.append(segment)
            segment.chars = _int(fields.get("chars"))
            segment.audio_s = _float(fields.get("audio_s"))
            if what == "finished":
                segment.stop = "finished (end of the segment)"
            elif what == "empty":
                segment.stop = "EMPTY: the voice returned no audio"
            elif what == "error":
                segment.stop = f"ERROR {fields.get('error', '')}".rstrip()
            else:
                segment.stop = "INTERRUPTED"
                segment.cause = self._last_cause or "no barge-in logged: cut by code or a close"
        elif what == "barge_in":
            heard = fields.get("heard", "")
            trigger = fields.get("trigger", "")
            self._last_cause = (
                f'barge-in ({trigger}) heard "{heard}"'
                if heard
                else f"barge-in ({trigger}, no transcript yet)"
            )
            self.events.append(f"{when}{self._last_cause}")
        elif what == "false_interruption":
            self.events.append(f"{when}false interruption resumed={fields.get('resumed', '')}")
            self._last_cause = ""
        elif what == "provider_error":
            cause = (
                f"{fields.get('type', 'error')} recoverable={fields.get('recoverable', '')}"
                f" {fields.get('error', '')}"
            ).strip()
            self._last_cause = cause
            self.events.append(f"{when}{cause}")
        elif what == "handle_done":
            self.events.append(
                f"{when}handle={fields.get('handle', '')} done interrupted="
                f"{fields.get('interrupted', '')} error={fields.get('error', '') or '-'}"
            )
        elif what == "turn_end":
            self.events.append(
                f"{when}turn end chars={fields.get('chars', '')} interrupted="
                f"{fields.get('interrupted', '')}"
            )
        elif what == "session_close":
            self.events.append(
                f"{when}session closed reason={fields.get('reason', '')}"
                f" error={fields.get('error', '') or '-'}"
            )
            self._last_cause = f"session closed ({fields.get('reason', '')})"
        else:
            return False
        return True

    def render(self) -> str:
        lines = [f"# Speech {self.session or ''}".rstrip(), ""]
        lines.extend(segment.render() for segment in self.segments)
        if not self.segments:
            lines.append("_(no speech segments logged)_")
        stops: Counter[str] = Counter(s.stop.split(" ")[0] or "open" for s in self.segments)
        lines.extend(["", "Stops: " + (", ".join(f"{k} {v}" for k, v in stops.items()) or "none")])
        if self.events:
            lines.extend(["", "## Events", ""])
            lines.extend(f"- {event}" for event in self.events)
        return "\n".join(lines) + "\n"


__all__ = [
    "BoardLedger",
    "Entry",
    "Segment",
    "SpeechTrace",
    "parse_brain_line",
]
