"""The real path, offline: a whole live session on a virtual clock, no network.

``run_livekit_agent_session`` (``tutor_agent.livekit_session``) runs as a lesson does in a
room: its ``LiveLesson``, its ``TutorAgent.llm_node`` and the private assessment path
(``_assessed_lesson_response``), its task queue, its checkpoint writer, its journal and its
turn metrics. What stands around it is fake, and slow where production is slow:

- ``FakeAgentSession`` plays LiveKit's ``AgentSession``: one speech at a time, a reply
  generated through the agent's ``llm_node`` (cancelled when the learner's voice cuts it, as
  LiveKit cancels the generation), its text handed on as it is generated through the
  session's own text transforms and marker timeline into the session's voice, audible from
  the voice's first audio and ``tutor_words_per_second`` long, a barge-in when the learner
  speaks over it, the end of the learner's turn ``endpointing`` after they stop (with the
  delays LiveKit reports on the learner's message), usage updates while the learner speaks
  and while the voice plays, and the conversation items, agent and user states and speech
  handles the session listens to. An answer spoken in pieces (``say_in_pieces``) is heard as
  LiveKit 1.7's audio recognition hears it: the voice detector's start and end of speech, the
  recogniser's segments and late finals through the agent's own ``stt_node``, and the end of
  the turn decided by the session's turn detector and endpointing.
- The voice is the session's real Rumik adapter (``rumik_tts.TTS``: its stream, its
  requests, its pool and its socket keeper) on a fake Rumik (``RumikService``): opening a
  socket takes ``voice_open``, a sentence's audio starts ``voice_first_audio`` after it is
  sent, and a socket that has carried nothing for ``voice_idle_close`` is closed by the
  service, so the next sentence sent on it is sent again on a fresh one, as production
  logged it. The pool opens a socket as the session starts, as LiveKit's prewarm does, and
  the session closes its voice when the session closes (LiveKit leaves it open).
- ``ScriptedModel`` is the model: the private assessor answers as the step scripts it (else
  it reads the words as a correct answer) and every spoken turn is a short labelled turn (or
  the scenario's own ``reply``), each after ``model_first_token``.
- ``FakeCheckpoints`` is the web app's checkpoint route: every write takes
  ``checkpoint_save`` (1.75 s, the 2 Nov production median); the journal's route takes
  ``journal_post``.
- The event loop runs on virtual time (``VirtualLoop``): a sleep costs nothing, so a
  ninety-second wait reproduces in milliseconds, and the order of events is the order the
  code produces.

A run returns what the learner heard and when (``RealPathRun``), the session's own turn
metrics measured on the virtual clock, the journal rows, the checkpoint writes and every
crash inside a node, and holds them to ``LIMITS.slo`` (``gates``): no silent turn, nothing
spoken for a turn the learner had moved past, the last words said again within
``replayHeardP95Ms``, a pause processed within ``pauseAckP95Ms``, and no sentence held by
the fidelity guard longer than ``fidelitySentenceMs`` (in real time: it runs inside the
sentence hold).

It also measures what the teaching redesign changes in the runtime (REDESIGN 3.9,
``latency_report``), reported beside the gates: the voice loop of every learner turn against
``LIMITS.slo.voiceLoopP95Ms``, by kind (a reply, a graded answer, the opening's privately
read answer) with the model calls in front of it; the fidelity guard's sentences and cuts;
and the evidence reader's readings and when their credits came. The scripted model answers the
engine's own private cards: the assessment, the opening's reading and the evidence reader
(``credits`` says which of them credits the learner's words), and a scenario may script the
model's spoken turns (``expressions``) and name the plan it is written for (``plan``).

``livekit.agents`` is imported (its chat context, ``StopResponse``, its text transforms and
the voice's stream) but no room, no audio device and no provider runs. It needs the agent's
native wheels, so the tests that use this module are in ``workers/agent/tests`` (run in the
agent's Docker image and in CI); ``python -m eval.tutor_lab realpath`` runs its scenarios
from the command line.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import re
import selectors
import time
import traceback
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

log = logging.getLogger("tutor-lab.realpath")

#: The repository, which a scenario's ``plan`` is named from.
REPO = Path(__file__).resolve().parents[2]
BRAIN_LOGGER = "tutor-agent.brain"
#: The first line of the private assessor's card (``pedagogy.assessment_card``).
ASSESSMENT_HEAD = "ASSESS THE CURRENT RESPONSE"
SESSION_ID = "6d5f6c2e-0b1a-4c55-9b8e-0c2b7f3a9e10"
TENANT_ID = "tenant-realpath"
STUDENT_ID = "student-realpath"


class HarnessStalled(RuntimeError):
    """Nothing is scheduled and nothing can wake the loop: the run would hang forever."""


# -- the clock ------------------------------------------------------------------------------


class VirtualClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _VirtualSelector(selectors.DefaultSelector):  # type: ignore[misc,valid-type]
    """Never blocks on time: a wait for the next timer moves the clock to it at once.
    Real readiness (the loop's own wake-up socket) is still polled."""

    def __init__(self, clock: VirtualClock, stall_seconds: float) -> None:
        super().__init__()
        self.clock = clock
        self.stall_seconds = stall_seconds

    def select(self, timeout: float | None = None) -> list[Any]:
        ready = super().select(0)
        if ready:
            return ready
        if timeout is None:
            ready = super().select(self.stall_seconds)
            if not ready:
                raise HarnessStalled("nothing scheduled and nothing ready")
            return ready
        if timeout > 0:
            self.clock.now += timeout
        return []


class VirtualLoop(asyncio.SelectorEventLoop):
    """An event loop whose ``time()`` is the virtual clock."""

    def __init__(self, clock: VirtualClock, stall_seconds: float = 5.0) -> None:
        super().__init__(_VirtualSelector(clock, stall_seconds))
        self.clock = clock
        # asyncio runs a timer early by up to the OS clock's resolution (15.6 ms on Windows);
        # virtual time is exact, so a timer runs at its own instant on every platform.
        self._clock_resolution = 1e-9

    def time(self) -> float:
        return self.clock.now


# -- what the run is made of ------------------------------------------------------------------


@dataclass(frozen=True)
class Latency:
    """Seconds, as production measured them unless noted."""

    checkpoint_save: float = 1.75
    checkpoint_claim: float = 0.3
    model_first_token: float = 0.9
    model_chunk: float = 0.04
    #: A sentence sent to the voice is audible this long after (Rumik's first byte and the
    #: voice node's first window). The study of 4 Nov 2026 measured 0.47-0.51 s locally and
    #: 0.83 s from production's region for a greeting sent whole; this default is the
    #: harness's older, optimistic one.
    voice_first_audio: float = 0.35
    #: Opening a Rumik socket (its session minted, then connected): about 0.45 s locally and
    #: 1.5 s from production's region (30b8ffda, 3 Nov 2026).
    voice_open: float = 1.5
    #: Rumik closes a socket that has carried no synthesis this long, its heartbeat
    #: notwithstanding (every re-open in the 3 Nov logs came after 23 s or more).
    voice_idle_close: float = 25.0
    tutor_words_per_second: float = 2.6
    learner_words_per_second: float = 2.4
    endpointing: float = 0.55
    #: The voice detector reports the end of speech this long after the voice stops
    #: (Silero's ``min_silence_duration``, ``LIMITS.session.sarvam.sttMinSilenceSeconds``):
    #: a shorter pause between two pieces of an answer is no end of speech at all.
    vad_silence: float = 0.3
    #: A piece's first words are transcribed this long into it (an interim transcript).
    interim_after: float = 0.4
    journal_post: float = 0.15
    #: LiveKit reports usage as it goes: a TTS update about this often while the voice
    #: plays, an STT update this often while the learner speaks.
    tts_usage_every: float = 3.0
    stt_usage_every: float = 2.0
    #: A streaming speech-to-text reports usage this often for the whole session, silence
    #: included (live, 3 Nov 2026: about every 0.75 s); None leaves it out.
    stream_usage_every: float | None = None
    #: Once the job is asked to stop, LiveKit closes the AgentSession (its providers'
    #: sockets, a last transcript, at least 2 s) before it runs any shutdown callback
    #: (live, 3 Nov 2026: 2 s, and once 22 s).
    session_close: float = 2.0
    #: The evidence reader's first token (REDESIGN 3.5); None: ``model_first_token``. A slow
    #: reader returns after the learner's next turn.
    evidence_first_token: float | None = None


@dataclass(frozen=True)
class Piece:
    """One segment of a spoken answer as the recogniser closes it: its words, how long the
    voice took over them, the silence after it before the next piece, and how long after the
    voice stopped the recogniser's final transcript of it lands. ``voiced`` False: the voice
    detector never heard it (a short, soft filler under Silero's minimum speech; live,
    6 Nov 2026, c63a6205), only the recogniser did, so LiveKit saw no start or end of
    speech for it."""

    text: str
    seconds: float
    pause: float = 0.0
    final_lag: float = 0.4
    voiced: bool = True


@dataclass(frozen=True)
class Step:
    """One thing the learner does. ``when``: ``floor`` once the tutor is quiet with nothing
    queued to say, ``speaking`` once its voice is audible, ``next`` once the speech now
    being made or played has ended and the tutor's next one is audible (a turn that
    follows another with no learner turn between), ``handover`` once the next turn that
    hands a question over is audible, ``now`` right after the previous step;
    ``after`` seconds from that moment. ``assessment`` is what the private assessor
    answers about these words (merged over a correct reading); ``readings`` is what it
    answers when the learner's answer it is given is exactly that text (else
    ``assessment``). ``pieces``: an answer spoken in segments (``say_in_pieces``)."""

    do: str
    text: str = ""
    when: str = "floor"
    after: float = 1.5
    assessment: dict[str, Any] | None = None
    pieces: tuple[Piece, ...] = ()
    readings: dict[str, dict[str, Any]] | None = None


def say(text: str, **kwargs: Any) -> Step:
    return Step("say", text, **kwargs)


def say_in_pieces(*pieces: Piece, **kwargs: Any) -> Step:
    """One answer, spoken in ``pieces`` with the pauses between them."""
    return Step("pieces", " ".join(piece.text for piece in pieces), pieces=pieces, **kwargs)


def sound(seconds: float, **kwargs: Any) -> Step:
    """A sound from the learner's side that the voice detector hears for ``seconds`` and
    the recogniser writes nothing of (a voice over the greeting, a cough): LiveKit's user
    state goes to speaking and back, and no turn comes of it."""
    return Step("sound", pieces=(Piece("", seconds),), **kwargs)


def type_(text: str, **kwargs: Any) -> Step:
    return Step("type", text, **kwargs)


def pause(**kwargs: Any) -> Step:
    return Step("pause", **kwargs)


def resume(**kwargs: Any) -> Step:
    return Step("resume", **kwargs)


def tap(**kwargs: Any) -> Step:
    return Step("tap", **kwargs)


def leave(**kwargs: Any) -> Step:
    """Exit: the learner leaves the lesson for good."""
    return Step("leave", **kwargs)


def wait(seconds: float, *, when: str = "now") -> Step:
    return Step("wait", when=when, after=seconds)


@dataclass
class SpeechRecord:
    """One speech handle: what was said, and when it was decided, heard and ended."""

    id: str
    source: str
    created: float
    decided: float
    text: str = ""
    audible: float | None = None
    ended: float | None = None
    interrupted: bool = False
    heard: str = ""
    learner_turns_before: int = 0
    #: When the model node gave its first words: a voice that streams as LiveKit's does is
    #: audible ``voice_first_audio`` after it (the voice loop, ``RealPathRun.voice_loop``).
    first_text: float | None = None


@dataclass
class NodeCrash:
    at: float
    where: str
    error: str
    trace: str


@dataclass
class RealPathRun:
    speeches: list[SpeechRecord]
    brain: list[tuple[float, str, dict[str, Any]]]
    envelopes: list[tuple[float, dict[str, Any]]]
    saves: list[tuple[float, float]]
    crashes: list[NodeCrash]
    journal: list[dict[str, Any]]
    metrics: dict[str, Any]
    turns: list[Any]
    problems: list[str]
    learner_turns: list[float]
    #: When the session's end record was posted (the virtual clock).
    records: list[float] = field(default_factory=list)
    #: Each learner turn LiveKit ended, with its words; every answer the assessor was
    #: given; every change the session made to the endpointing.
    turns_ended: list[tuple[float, str]] = field(default_factory=list)
    assessed: list[str] = field(default_factory=list)
    endpointing_changes: list[tuple[float, dict[str, Any]]] = field(default_factory=list)
    #: Every model call with when it started and what it was: ``assessment``, ``reading``
    #: (the opening's private reading), ``evidence`` (the evidence reader) or
    #: ``expression``. ``credited``: each ``engine.credit`` the session made, with when,
    #: for which learner turn, and the credits.
    calls: list[tuple[float, str]] = field(default_factory=list)
    credited: list[tuple[float, int, tuple[Any, ...]]] = field(default_factory=list)
    #: The turn card each spoken turn was made from (``ScriptedModel.cards``).
    cards: list[tuple[float, str]] = field(default_factory=list)
    latency: Latency = field(default_factory=lambda: Latency())
    #: The voice's sockets: how many were opened, and how many sentences were sent on one
    #: Rumik had closed for its quiet (each sent again on a fresh one).
    voice_sockets: int = 0
    sent_on_closed: int = 0
    #: When each of the voice's sockets was opened (the virtual clock).
    voice_opened_at: list[float] = field(default_factory=list)

    def voice_loop(self) -> list[dict[str, Any]]:
        """For each learner turn LiveKit ended and the tutor answered before the learner's
        next: from the end of their turn to the tutor's voice, as a voice streaming from
        the reply's first words hears it (``first_text`` + ``voice_first_audio``), with the
        model calls in front of it (``serial``: the evidence reader is never one) and what
        kind of turn it was: ``place`` (the opening's private reading, then the
        expression), ``graded`` (the private assessment, then the expression) or ``reply``
        (the expression alone)."""
        out: list[dict[str, Any]] = []
        ends = [at for at, _text in self.turns_ended]
        for number, ended in enumerate(ends):
            following = ends[number + 1] if number + 1 < len(ends) else float("inf")
            reply = next((
                s for s in self.speeches
                if s.source == "reply" and s.created >= ended and s.first_text is not None
                and s.first_text < following
            ), None)
            if reply is None or reply.first_text is None:
                continue
            serial = [kind for at, kind in self.calls
                      if ended <= at <= reply.first_text and kind != "evidence"]
            kind = (
                "place" if "reading" in serial else "graded" if "assessment" in serial
                else "reply"
            )
            heard = reply.first_text + self.latency.voice_first_audio
            out.append({
                "turn": number + 1, "kind": kind, "serial": len(serial),
                "ms": round((heard - ended) * 1000),
            })
        return out

    def latency_report(self) -> dict[str, Any]:
        """REDESIGN 3.9 measured: the voice loop against ``LIMITS.slo.voiceLoopP95Ms`` for
        every turn and by kind with its serial model calls; the fidelity guard's time a
        sentence (``fidelity_checked``); the evidence reader's readings and when their
        credits came. Reported beside the gates, never one: graded turns do not meet the
        voice loop today (debt 58)."""
        from tutor_agent.limits import SLO
        from tutor_agent.turn_metrics import percentile

        loops = self.voice_loop()
        limit = SLO["voiceLoopP95Ms"]

        def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
            values = [row["ms"] for row in rows]
            p95 = percentile(values, 0.95)
            return {
                "turns": len(rows), "p50Ms": percentile(values, 0.5), "p95Ms": p95,
                "serialCalls": max((row["serial"] for row in rows), default=0),
                "withinSlo": p95 is not None and p95 <= limit,
            }

        kinds = sorted({row["kind"] for row in loops})
        guard = self.events("fidelity_checked")
        learner_ends = [at for at, _text in self.turns_ended]
        reads = self.events("evidence_started")
        return {
            "voiceLoop": {
                "limitMs": limit, **summary(loops),
                "byKind": {kind: summary([r for r in loops if r["kind"] == kind])
                           for kind in kinds},
            },
            "fidelityGuard": {
                "sentences": sum(int(f.get("sentences", 0)) for _t, f in guard),
                "cut": sum(int(f.get("cut") or 0) for _t, f in guard),
                "maxMsPerSentence": max((float(f["ms_max"]) for _t, f in guard), default=0.0),
            },
            "evidence": {
                "reads": len(reads),
                "credited": sum(1 for _at, _turn, credits in self.credited if credits),
                "afterTheNextTurn": sum(
                    1 for at, turn_id, credits in self.credited if credits
                    if any(read_at < end < at for read_at, f in reads
                           if int(f["turn_id"]) == turn_id for end in learner_ends)
                ),
            },
        }

    def events(self, name: str) -> list[tuple[float, dict[str, Any]]]:
        return [(t, fields) for t, event, fields in self.brain if event == name]

    @property
    def said(self) -> list[str]:
        return [s.text for s in self.speeches if s.audible is not None]

    @property
    def replay_heard_ms(self) -> list[float]:
        """For each replay decided: decision to the voice being audible (``llm`` phase
        ``replay`` to the next audible speech). A replay never heard counts as the time to
        the end of the run."""
        out = []
        end = max([t for t, *_ in self.brain] + [0.0])
        for decided, _fields in [
            (t, f) for t, f in self.events("llm") if f.get("phase") == "replay"
        ]:
            heard = next(
                (s.audible for s in self.speeches if s.audible is not None and s.audible > decided),
                None,
            )
            out.append(((heard if heard is not None else end) - decided) * 1000)
        return out

    @property
    def pause_ack_ms(self) -> list[float]:
        """Each pause: its arrival to the session handling it; one never handled counts as
        the time to the end of the run."""
        end = max([t for t, *_ in self.brain] + [0.0])
        arrived = [t for t, f in self.events("student_action_received") if f.get("kind") == "pause"]
        handled = [t for t, f in self.events("student_action") if f.get("kind") == "pause"]
        return [
            ((handled[i] if i < len(handled) else end) - at) * 1000
            for i, at in enumerate(arrived)
        ]

    @property
    def silent_turns(self) -> int:
        return sum(1 for turn in self.turns if turn.silent)

    @property
    def stale_spoken(self) -> list[SpeechRecord]:
        """Speech audible after a learner turn the learner took once it had been decided:
        the tutor answering a moment the learner had already moved past."""
        return [
            s for s in self.speeches
            if s.audible is not None
            and any(s.decided < t < s.audible for t in self.learner_turns)
        ]

    def gates(self) -> dict[str, dict[str, Any]]:
        from tutor_agent.limits import SLO

        replay = max(self.replay_heard_ms, default=0.0)
        paused = max(self.pause_ack_ms, default=0.0)
        # The fidelity guard's slowest sentence, in real time: it runs inside the sentence
        # hold, so a slow one holds the voice back (``fidelitySentenceMs``).
        guard = max((float(f.get("ms_max") or 0) for _t, f in self.events("fidelity_checked")),
                    default=0.0)
        rows = {
            "silentTurns": (self.silent_turns, SLO["maxSilentTurns"]),
            "staleSpoken": (len(self.stale_spoken), SLO["maxStaleSpoken"]),
            "replayHeardMs": (round(replay), SLO["replayHeardP95Ms"]),
            "pauseAckMs": (round(paused), SLO["pauseAckP95Ms"]),
            "fidelitySentenceMs": (round(guard, 3), SLO["fidelitySentenceMs"]),
        }
        return {
            name: {"value": value, "limit": limit, "ok": value <= limit}
            for name, (value, limit) in rows.items()
        }

    @property
    def passed(self) -> bool:
        return all(row["ok"] for row in self.gates().values())

    def report(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "gates": self.gates(),
            "metrics": self.metrics,
            "crashes": [{"at": c.at, "where": c.where, "error": c.error} for c in self.crashes],
            "speeches": [
                {
                    "source": s.source, "text": s.text, "decided": round(s.decided, 2),
                    "audible": None if s.audible is None else round(s.audible, 2),
                    "ended": None if s.ended is None else round(s.ended, 2),
                    "interrupted": s.interrupted,
                }
                for s in self.speeches
            ],
            "saves": len(self.saves),
            "journalRows": len(self.journal),
            "voice": {
                "sockets": self.voice_sockets,
                "sentOnClosed": self.sent_on_closed,
                "requestOpens": self.metrics.get("voice_reopened"),
                "refreshes": self.metrics.get("voice_refreshes"),
            },
            "problems": self.problems,
            "latency": self.latency_report(),
        }


# -- the model ------------------------------------------------------------------------------


class ScriptedModel:
    """The model behind ``Agent.default.llm_node``."""

    #: Every spoken turn, unless the scenario gives its own.
    REPLY = (
        "TONE: calm\n<speech>That is the idea of this part, put plainly. "
        "Keep the reading steady and even.</speech> <speech>What do you think matters "
        "most here?</speech>"
    )

    def __init__(self, latency: Latency, clock: VirtualClock, reply: str | None = None) -> None:
        self.latency = latency
        self.clock = clock
        self.reply = reply or self.REPLY
        #: What the assessor answers next, set by the learner step that is being assessed.
        self.next_assessment: dict[str, Any] | None = None
        #: What it answers about an answer that is exactly this text, for the steps' runs.
        self.readings: dict[str, dict[str, Any]] = {}
        #: Every answer the assessor was given, in order.
        self.assessed: list[str] = []
        self.calls: list[tuple[float, str]] = []
        #: The system messages each spoken turn was made from after the first (the session's
        #: instructions): its turn card and the lesson's memory, with when the call started.
        self.cards: list[tuple[float, str]] = []
        #: The spoken turns a scenario scripts, in order: each ``(on, text)``, said by the
        #: next expression of that kind of turn (``turn_kind``: ``teach``, ``handover`` or
        #: ``reply``; ``any``); "" is the default turn. Until it comes, the default is said.
        self.expressions: deque[tuple[str, str]] = deque()
        #: What kind of turn the expression being made is (the harness sets it).
        self.turn_kind: Callable[[], str] = lambda: "any"
        #: Which private readers credit what the learner said, and with which kind:
        #: ``{"reading": "claimed", "evidence": "shown", "assessment": "shown"}``. A reader
        #: that credits gives the first open criterion a quote of the learner's own words.
        self.credits: dict[str, str] = {}

    @staticmethod
    def _system(chat_ctx: Any) -> list[str]:
        return [
            item.text_content or ""
            for item in getattr(chat_ctx, "items", [])
            if getattr(item, "type", "") == "message" and str(item.role) in ("system", "developer")
        ]

    def answer(self, chat_ctx: Any) -> str:
        system = self._system(chat_ctx)
        if len(system) == 1 and system[0].startswith(ASSESSMENT_HEAD):
            data: dict[str, Any] = {}
            for line in system[0].splitlines():
                if line.startswith("DATA: "):
                    data = json.loads(line[len("DATA: "):])
            reading = {
                "verdict": "correct", "reason": "demonstrated", "intent": "answer",
                "metCriteria": [_criterion_id(c) for c in data.get("criteria", [])],
                "missingCriteria": [], "misconception": "",
                "evidence": data.get("learnerAnswer", ""), "navigationTarget": "",
                "learnerQuestion": "", "credits": self._credits("assessment", data),
            }
            answer = str(data.get("learnerAnswer", ""))
            self.assessed.append(answer)
            if answer in self.readings:
                reading.update(self.readings[answer])
            elif self.next_assessment is not None:
                reading.update(self.next_assessment)
                self.next_assessment = None
            self.calls.append((self.clock.now, "assessment"))
            return json.dumps(reading)
        if len(system) == 1 and system[0].startswith(READING_HEAD):
            self.calls.append((self.clock.now, "reading"))
            data = _card_data(system[0])
            return json.dumps({"claims": [], "credits": self._credits("reading", data)})
        if len(system) == 1 and system[0].startswith(EVIDENCE_HEAD):
            self.calls.append((self.clock.now, "evidence"))
            return json.dumps({"credits": self._credits("evidence", _card_data(system[0]))})
        self.calls.append((self.clock.now, "expression"))
        self.cards.append((self.clock.now, "\n".join(system[1:])))
        scripted = ""
        if self.expressions and self.expressions[0][0] in ("any", self.turn_kind()):
            scripted = self.expressions.popleft()[1]
        return scripted or self.reply

    def _credits(self, reader: str, data: dict[str, Any]) -> list[dict[str, str]]:
        """What ``reader`` credits: when the scenario says it credits, the first open
        criterion, quoting the learner's first words."""
        kind = self.credits.get(reader)
        opened = data.get("openCriteria") or []
        words = str(data.get("learnerAnswer", "")).split()
        if not kind or not opened or not words:
            return []
        return [{
            "criterion": _criterion_id(opened[0]), "quote": " ".join(words[:4]), "kind": kind,
        }]

    async def node(self, chat_ctx: Any) -> AsyncIterator[str]:
        text = self.answer(chat_ctx)
        first = self.latency.model_first_token
        if self.calls[-1][1] == "evidence" and self.latency.evidence_first_token is not None:
            first = self.latency.evidence_first_token
        await asyncio.sleep(first)
        for piece in re.findall(r"\S+\s*", text):
            yield piece
            await asyncio.sleep(self.latency.model_chunk)


#: The first lines of the engine's other private cards (``prompts.place_reading_card``,
#: ``prompts.evidence_card``), which the scripted model reads.
READING_HEAD = "READ THE OPENING ANSWER"
EVIDENCE_HEAD = "READ FOR EVIDENCE"


def _card_data(card: str) -> dict[str, Any]:
    """A private card's ``DATA:`` line."""
    for line in reversed(card.splitlines()):
        if line.startswith("DATA: "):
            return json.loads(line[len("DATA: "):])
    return {}


def _criterion_id(entry: Any) -> str:
    """A criterion as a card lists it, by its id: a check's criterion is ``{id, says}``, a
    document question's key criterion its own words."""
    return str(entry.get("id", "")) if isinstance(entry, dict) else str(entry)


# -- the voice ------------------------------------------------------------------------------


class RumikSocket:
    """One socket of the fake Rumik's, on the virtual clock. A sentence sent on it starts its
    audio ``voice_first_audio`` later, then its ``done``. Once it has carried nothing for
    ``voice_idle_close`` the service has closed it: the next send meets the close, as aiohttp
    shows a server's close only to the next receive."""

    def __init__(self, service: RumikService) -> None:
        self.service = service
        self.closed = False
        self.close_code = None
        self.opened_at = asyncio.get_running_loop().time()
        self.quiet_since = self.opened_at
        self._queue: deque[tuple[float, Any, bool]] = deque()
        self._arrived = asyncio.Event()

    async def send_str(self, data: str) -> None:
        from aiohttp import WSMsgType

        payload = json.loads(data)
        now = asyncio.get_running_loop().time()
        latency = self.service.latency
        if payload.get("type") == "cancel":
            self._queue = deque([(now, _ws_event({"type": "cancelled"}), True)])
        elif "text" in payload and now - self.quiet_since >= latency.voice_idle_close:
            self.service.met_closed += 1
            self._queue = deque([(now, SimpleNamespace(type=WSMsgType.CLOSED, data=None), False)])
        elif "text" in payload:
            due = now + latency.voice_first_audio
            self._queue = deque([
                (due, SimpleNamespace(type=WSMsgType.BINARY, data=self.service.audio), False),
                (due, _ws_event({"type": "done"}), True),
            ])
        self._arrived.set()

    async def receive(self, **_kwargs: Any) -> Any:
        while not self._queue:
            self._arrived.clear()
            await self._arrived.wait()
        due, message, settles = self._queue.popleft()
        wait = due - asyncio.get_running_loop().time()
        if wait > 0:
            await asyncio.sleep(wait)
        if settles:
            self.quiet_since = asyncio.get_running_loop().time()
        return message

    async def close(self) -> None:
        self.closed = True

    def exception(self) -> None:
        return None


def _ws_event(value: dict[str, Any]) -> Any:
    from aiohttp import WSMsgType

    return SimpleNamespace(type=WSMsgType.TEXT, data=json.dumps(value))


class RumikService:
    """Rumik behind the session's real voice adapter: opening a socket (the session minted,
    then connected) takes ``voice_open``; every socket opened is kept, and ``met_closed``
    counts the sentences sent on a socket it had closed for its quiet."""

    def __init__(self, latency: Latency) -> None:
        self.latency = latency
        #: A tenth of a second of the voice's PCM: each sentence's audio, whatever its words
        #: (the harness times the speech by its words).
        self.audio = b"\x01\x00" * 2400
        self.sockets: list[RumikSocket] = []
        self.met_closed = 0

    def voice(self) -> Any:
        """The session's voice: ``rumik_tts.TTS`` itself, its network this service."""
        from tutor_agent.plugins.rumik_tts import TTS

        voice = TTS(api_key="realpath", language="en")
        voice._mint_ws_session = self._mint
        voice._ensure_session = lambda: self
        return voice

    async def _mint(self, _timeout: float) -> str:
        await asyncio.sleep(self.latency.voice_open)
        return "wss://rumik.realpath.invalid/session"

    async def ws_connect(self, _url: str, **_kwargs: Any) -> RumikSocket:
        socket = RumikSocket(self)
        self.sockets.append(socket)
        return socket


# -- the web app ----------------------------------------------------------------------------


class FakeCheckpoints:
    """The checkpoint route, as slow as production's."""

    def __init__(self, latency: Latency, clock: VirtualClock) -> None:
        self.latency = latency
        self.clock = clock
        self.writes: list[tuple[float, float]] = []
        self.worker_id = "worker-realpath"
        self.current: dict[str, Any] = {
            "revision": 0, "workerId": self.worker_id, "leaseGeneration": 1,
            "checkpoint": None, "firstJoinedAt": None, "deadlineAt": None,
        }

    def __call__(self, **_kwargs: Any) -> FakeCheckpoints:
        return self

    def __getattr__(self, name: str) -> Any:
        # Any other call the session makes on its checkpoint client (a lease renewal, a
        # durability wait) is a round trip to the same slow route.
        if name.startswith("_"):
            raise AttributeError(name)

        async def round_trip(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            started = self.clock.now
            await asyncio.sleep(self.latency.checkpoint_save)
            self.writes.append((started, self.clock.now))
            return dict(self.current)

        return round_trip

    async def claim(self) -> dict[str, Any]:
        await asyncio.sleep(self.latency.checkpoint_claim)
        return dict(self.current)

    async def write(self, operation: str, checkpoint: Any = None) -> dict[str, Any]:
        started = self.clock.now
        await asyncio.sleep(self.latency.checkpoint_save)
        self.writes.append((started, self.clock.now))
        self.current["revision"] += 1
        self.current["checkpoint"] = checkpoint() if callable(checkpoint) else checkpoint
        if operation == "join" and self.current["firstJoinedAt"] is None:
            now = datetime.now(UTC)
            self.current["firstJoinedAt"] = now.isoformat()
            self.current["deadlineAt"] = (now + timedelta(hours=2)).isoformat()
        return dict(self.current)


# -- LiveKit --------------------------------------------------------------------------------


class FakeSpeech:
    """A ``SpeechHandle`` as the session uses it."""

    _ids = itertools.count(1)

    def __init__(self, session: FakeAgentSession, record: SpeechRecord, *,
                 allow_interruptions: bool, add_to_chat_ctx: bool) -> None:
        self.session = session
        self.record = record
        self.id = record.id
        self.allow_interruptions = allow_interruptions
        self.add_to_chat_ctx = add_to_chat_ctx
        self.chat_items: list[Any] = []
        self.interrupted = False
        self._done: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._callbacks: list[Callable[[Any], None]] = []
        self._cut = asyncio.Event()

    def done(self) -> bool:
        return self._done.done()

    def exception(self) -> BaseException | None:
        return None

    def add_done_callback(self, callback: Callable[[Any], None]) -> None:
        if self.done():
            asyncio.get_running_loop().call_soon(callback, self)
        else:
            self._callbacks.append(callback)

    def interrupt(self, *, force: bool = False) -> None:
        if self.done():
            return
        self.interrupted = True
        self._cut.set()

    def _finish(self) -> None:
        if not self._done.done():
            self._done.set_result(None)
            for callback in self._callbacks:
                try:
                    callback(self)
                except Exception:  # noqa: BLE001 - a callback's failure is the session's
                    self.session.harness.problem(
                        f"speech callback failed: {traceback.format_exc()}"
                    )

    async def wait_for_playout(self) -> None:
        await asyncio.shield(self._done)

    def __await__(self) -> Any:
        return asyncio.shield(self._done).__await__()


class FakeAgentSession:
    """LiveKit's ``AgentSession`` as ``run_livekit_agent_session`` drives it."""

    def __init__(self, harness: Harness, **kwargs: Any) -> None:
        self.harness = harness
        self.kwargs = kwargs
        self.handlers: dict[str, Callable[[Any], None]] = {}
        self.agent: Any = None
        self.history: list[Any] = []
        self.current_speech: FakeSpeech | None = None
        self.agent_state = "initializing"
        self.audio_enabled = True
        self.input = SimpleNamespace(set_audio_enabled=self._set_audio)
        self.output = SimpleNamespace(audio=None)
        self._queue: deque[tuple[FakeSpeech, Any]] = deque()
        self._wake = asyncio.Event()
        self._changed = asyncio.Event()
        self._speaker: asyncio.Task[None] | None = None
        self.closed = False
        #: The endpointing in force, as the session set it and later changed it.
        turn_handling = kwargs.get("turn_handling") or {}
        self.endpointing: dict[str, Any] = dict(turn_handling.get("endpointing") or {})
        self.turn_detection: Any = turn_handling.get("turn_detection")
        #: Audio recognition for an answer in pieces: the finals of the turn not yet ended,
        #: the voice detector's state, when the voice last stopped, the pending end of turn.
        self._heard: list[str] = []
        self._vad_speaking = False
        self._last_speaking: float | None = None
        self._end_of_turn: asyncio.Task[None] | None = None
        #: When the last final transcript of the turn not yet ended landed.
        self._final_at: float | None = None

    # -- the surface the session uses -----------------------------------------------------

    def on(self, event: str, callback: Callable[[Any], None]) -> None:
        self.handlers[event] = callback

    def emit(self, event: str, payload: Any) -> None:
        handler = self.handlers.get(event)
        if handler is None:
            return
        try:
            handler(payload)
        except Exception:  # noqa: BLE001 - LiveKit logs a handler's failure and goes on
            self.harness.problem(f"{event} handler failed: {traceback.format_exc()}")

    def _set_audio(self, enabled: bool) -> None:
        self.audio_enabled = bool(enabled)

    async def start(self, *, agent: Any, **_kwargs: Any) -> None:
        self.agent = agent
        voice = self._voice()
        if voice is not None:
            voice.prewarm()  # as LiveKit's AgentActivity does when it starts
        self._speaker = asyncio.create_task(self._speak_in_order())
        self._state("listening")

    def say(self, text: str, *, allow_interruptions: bool = True,
            add_to_chat_ctx: bool = True) -> FakeSpeech:
        return self._schedule("say", text=text, allow_interruptions=allow_interruptions,
                              add_to_chat_ctx=add_to_chat_ctx)

    def generate_reply(self, *, instructions: str | None = None, user_input: Any = None,
                       **_kwargs: Any) -> FakeSpeech:
        from livekit.agents.llm import ChatMessage

        if user_input is not None:
            message = (
                user_input if isinstance(user_input, ChatMessage)
                else ChatMessage(role="user", content=[str(user_input)])
            )
            self._commit(message)
        context = self._context()
        if instructions:
            context.add_message(role="system", content=instructions)
        return self._schedule("reply", context=context)

    def update_options(self, *, endpointing_opts: Any = None, **_kwargs: Any) -> None:
        if endpointing_opts:
            self.endpointing.update(endpointing_opts)
            self.harness.endpointing_changes.append(
                (self.harness.clock.now, dict(self.endpointing))
            )

    def interrupt(self, *, force: bool = False) -> asyncio.Future[None]:
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        speech = self.current_speech
        if speech is None or speech.done():
            future.set_result(None)
            return future
        speech.interrupt(force=force)
        speech.add_done_callback(lambda _s: future.done() or future.set_result(None))
        return future

    # -- the learner ------------------------------------------------------------------------

    async def learner_says(self, text: str) -> None:
        """The learner speaks: over the tutor (a barge-in), then the end of their turn and
        the reply LiveKit generates for it, as ``AgentActivity`` does."""
        latency = self.harness.latency
        speaking_for = max(0.6, len(text.split()) / latency.learner_words_per_second)
        self._user_state("listening", "speaking")
        speech = self.current_speech
        if speech is not None and speech.record.audible is not None and speech.allow_interruptions:
            # The interruption gate passes a moment into their words.
            await asyncio.sleep(min(0.5, speaking_for))
            self.emit("user_input_transcribed", SimpleNamespace(transcript=text, is_final=False))
            speech.interrupt()
        await self._usage_while(speaking_for, latency.stt_usage_every)
        stopped = self.harness.clock.now
        self.emit("user_input_transcribed", SimpleNamespace(transcript=text, is_final=True))
        self._user_state("speaking", "listening")
        await asyncio.sleep(latency.endpointing)
        await self._complete_turn(text, stopped=stopped, final=stopped)

    async def _complete_turn(self, text: str, *, stopped: float | None = None,
                             final: float | None = None) -> None:
        """The learner's turn has ended: the agent's ``on_user_turn_completed`` and the reply
        LiveKit generates for it, as ``AgentActivity`` does. The message carries the delays
        LiveKit measures on it: from the voice stopping (``stopped``) to the turn's end and to
        the last final transcript (``final``)."""
        from livekit.agents import StopResponse
        from livekit.agents.llm import ChatMessage

        if not self.audio_enabled:
            return  # speech-in is off: nothing reaches the agent
        now = self.harness.clock.now
        self.harness.turns_ended.append((now, text))
        message = ChatMessage(role="user", content=[text])
        if stopped is not None:
            landed = final if final is not None else stopped
            message.metrics = {
                "end_of_turn_delay": max(0.0, now - stopped),
                "transcription_delay": max(0.0, landed - stopped),
            }
        turn_ctx = self._context()
        try:
            await self.agent.on_user_turn_completed(turn_ctx, new_message=message)
        except StopResponse:
            return
        except Exception:  # noqa: BLE001 - LiveKit logs it and drops the turn
            self.harness.crash("on_user_turn_completed")
            return
        self._commit(message)
        turn_ctx.items.append(message)
        self._schedule("reply", context=turn_ctx)

    async def learner_says_in_pieces(self, pieces: tuple[Piece, ...]) -> None:
        """The learner speaks one answer in ``pieces``, heard as LiveKit 1.7's audio
        recognition hears it (``livekit.agents.voice.audio_recognition``):

        - the voice detector reports the start of each piece, and its end ``vad_silence``
          after the voice stops unless the next piece starts first; a pause shorter than
          that is no end of speech at all;
        - the recogniser opens a segment at each piece, shows its first words
          ``interim_after`` into it, ends it ``vad_silence`` after the voice stops and
          lands its final ``final_lag`` after the voice stopped, every event passing through
          the agent's own ``stt_node``;
        - at each end of speech, and at each final that lands in the quiet, the session's
          turn detector is asked (``predict_end_of_turn``) and the turn ends ``min_delay``
          after the voice stopped (``max_delay`` when the detector holds it), with the
          finals landed by then, unless the voice starts again first;
        - a transcribed word of theirs interrupts a reply being made or spoken.
        """
        latency = self.harness.latency
        loop = asyncio.get_running_loop()
        start = self.harness.clock.now
        events: list[tuple[float, int, str, str]] = []
        at = start
        for number, piece in enumerate(pieces):
            ends = at + piece.seconds
            last = number == len(pieces) - 1
            before = pieces[number - 1] if number else None
            starts_vad = piece.voiced and (
                before is None or not before.voiced or before.pause >= latency.vad_silence
            )
            if starts_vad:
                events.append((at, 0, "vad_start", ""))
            events.append((at, 1, "start_of_speech", ""))
            events.append((at + min(latency.interim_after, piece.seconds), 2,
                           "interim_transcript", piece.text))
            if piece.voiced and (
                last or piece.pause >= latency.vad_silence or not pieces[number + 1].voiced
            ):
                events.append((ends + latency.vad_silence, 3, "vad_end", str(ends)))
            events.append((ends + latency.vad_silence, 4, "end_of_speech", ""))
            events.append((ends + piece.final_lag, 5, "final_transcript", piece.text))
            at = ends + piece.pause
        for when, _order, kind, value in sorted(events):
            wait = when - self.harness.clock.now
            if wait > 0:
                await asyncio.sleep(wait)
            if kind == "vad_start":
                self._vad_speaking = True
                if self._end_of_turn is not None:
                    self._end_of_turn.cancel()
                    self._end_of_turn = None
                self._user_state("listening", "speaking")
            elif kind == "vad_end":
                self._vad_speaking = False
                self._last_speaking = float(value)
                self._user_state("speaking", "listening")
                self._run_end_of_turn(loop)
            else:
                for heard in await self._through_stt_node(kind, value):
                    self._recognised(heard, loop)

    async def learner_sounds(self, seconds: float) -> None:
        """The voice detector hears the learner for ``seconds`` and the recogniser writes
        nothing: the end of that speech is where LiveKit measures the next end of turn from,
        until a turn is committed (``audio_recognition``'s speaking anchor)."""
        if self._end_of_turn is not None:
            self._end_of_turn.cancel()
            self._end_of_turn = None
        self._vad_speaking = True
        self._user_state("listening", "speaking")
        await asyncio.sleep(seconds)
        self._vad_speaking = False
        self._last_speaking = self.harness.clock.now
        await asyncio.sleep(self.harness.latency.vad_silence)
        self._user_state("speaking", "listening")

    async def _through_stt_node(self, kind: str, text: str) -> list[Any]:
        """One recogniser event through the agent's ``stt_node``: what it lets through."""
        from livekit.agents import stt
        from livekit.agents.language import LanguageCode

        alternatives = (
            [stt.SpeechData(language=LanguageCode("en-IN"), text=text, confidence=1.0)]
            if kind in ("interim_transcript", "final_transcript") else []
        )
        event = stt.SpeechEvent(type=stt.SpeechEventType(kind), alternatives=alternatives)
        return [heard async for heard in self.agent.stt_node([event], None)]

    def _recognised(self, event: Any, loop: Any) -> None:
        kind = str(getattr(event.type, "value", event.type))
        if kind not in ("interim_transcript", "final_transcript") or not event.alternatives:
            return
        text = event.alternatives[0].text
        self.emit("user_input_transcribed", SimpleNamespace(
            transcript=text, is_final=kind == "final_transcript",
        ))
        speech = self.current_speech
        if speech is not None and not speech.done() and speech.allow_interruptions and text:
            speech.interrupt()  # LiveKit's interruption by audio activity, one word in
        if kind == "final_transcript":
            self._heard.append(text)
            self._final_at = self.harness.clock.now
            if not self._vad_speaking:
                self._run_end_of_turn(loop)

    def _run_end_of_turn(self, loop: Any) -> None:
        if not self._heard:
            return  # nothing transcribed yet: LiveKit waits for words
        if self._end_of_turn is not None:
            self._end_of_turn.cancel()
        self._end_of_turn = loop.create_task(self._decide_end_of_turn(self._last_speaking))

    async def _decide_end_of_turn(self, last_speaking: float | None) -> None:
        from livekit.agents.llm import ChatContext

        delay = float(self.endpointing.get("min_delay", self.harness.latency.endpointing))
        detector = self.turn_detection
        if hasattr(detector, "predict_end_of_turn"):
            context = ChatContext()
            context.add_message(role="user", content=" ".join(self._heard))
            probability = await detector.predict_end_of_turn(context)
            threshold = await detector.unlikely_threshold(None)
            if threshold is not None and probability < threshold:
                delay = float(self.endpointing.get("max_delay", delay))
        wait = (last_speaking or self.harness.clock.now) + delay - self.harness.clock.now
        if wait > 0:
            await asyncio.sleep(wait)
        if self._end_of_turn is asyncio.current_task():
            self._end_of_turn = None
        text, self._heard = " ".join(self._heard), []
        if self._last_speaking == last_speaking and not self._vad_speaking:
            # As LiveKit does once a turn is committed: no speech since, no anchor.
            self._last_speaking = None
        await self._complete_turn(text, stopped=last_speaking, final=self._final_at)

    # -- inside ---------------------------------------------------------------------------

    def _user_state(self, old: str, new: str) -> None:
        self.emit("user_state_changed", SimpleNamespace(old_state=old, new_state=new))

    def _context(self) -> Any:
        from livekit.agents.llm import ChatContext

        context = ChatContext()
        context.add_message(role="system", content=self.agent.instructions)
        context.items.extend(self.history)
        return context

    def _commit(self, message: Any) -> None:
        self.history.append(message)
        self.emit("conversation_item_added", SimpleNamespace(item=message))

    def _state(self, new: str) -> None:
        old, self.agent_state = self.agent_state, new
        if old != new:
            self.emit("agent_state_changed", SimpleNamespace(old_state=old, new_state=new))
            self._changed.set()

    def _schedule(self, source: str, *, text: str = "", context: Any = None,
                  allow_interruptions: bool = True, add_to_chat_ctx: bool = True) -> FakeSpeech:
        harness = self.harness
        now = harness.clock.now
        record = SpeechRecord(
            id=f"speech_{next(FakeSpeech._ids)}", source=source, created=now,
            decided=harness.decided_at(source, now), text=text,
            learner_turns_before=len(harness.learner_turns),
        )
        harness.speeches.append(record)
        speech = FakeSpeech(self, record, allow_interruptions=allow_interruptions,
                            add_to_chat_ctx=add_to_chat_ctx)
        self.emit("speech_created", SimpleNamespace(speech_handle=speech, source=source))
        self._queue.append((speech, context))
        self._wake.set()
        self._changed.set()
        return speech

    def idle(self) -> bool:
        return self.current_speech is None and not self._queue

    def queued(self) -> FakeSpeech | None:
        """The next speech to be made, when none is being made or played."""
        return self._queue[0][0] if self._queue else None

    async def until(self, ready: Callable[[], bool]) -> None:
        while not ready():
            self._changed.clear()
            await self._changed.wait()

    async def _usage_while(self, seconds: float, every: float) -> None:
        left = seconds
        while left > 0:
            step = min(every, left)
            await asyncio.sleep(step)
            left -= step
            self.emit("session_usage_updated", SimpleNamespace(usage=None))

    async def _speak_in_order(self) -> None:
        while not self.closed:
            while not self._queue:
                self._wake.clear()
                await self._wake.wait()
                if self.closed:
                    return
            speech, context = self._queue.popleft()
            self.current_speech = speech
            try:
                await self._play(speech, context)
            except Exception:  # noqa: BLE001
                self.harness.problem(f"speech failed: {traceback.format_exc()}")
            finally:
                self.current_speech = None
                speech._finish()
                if not self._queue:
                    self._state("listening")
                self._changed.set()

    def _voice(self) -> Any:
        """The session's voice when it is the real Rumik adapter (``RumikService.voice``),
        else None: a session given another voice (the load stack's) hears each speech
        ``voice_first_audio`` after the whole of it was made."""
        voice = self.kwargs.get("tts")
        return voice if callable(getattr(voice, "quiet_seconds", None)) else None

    async def _play(self, speech: FakeSpeech, context: Any) -> None:
        """One speech through the session's voice, as LiveKit plays it: the reply's text
        goes through the session's text transforms and the voice node's marker timeline into
        the voice's stream as it is generated, and the speech is audible from the voice's
        first audio. A cut before then cancels the generation and the voice; a cut while it
        plays is a barge-in."""
        voice = self._voice()
        if voice is None:
            await self._play_fixed(speech, context)
            return
        from livekit.agents import APIConnectOptions
        from livekit.agents.voice.transcription.text_transforms import _apply_text_transforms
        from tutor_agent.speech_markers import SpeechMarkerTimeline

        latency = self.harness.latency
        record = speech.record
        if speech.interrupted:
            return
        if context is not None:
            self._state("thinking")
        crashed = False

        async def text() -> AsyncIterator[str]:
            # The turn's text as LiveKit hands it on: a reply as its llm_node yields it, a
            # line said whole.
            nonlocal crashed
            if context is None:
                yield record.text
                return
            node = self.agent.llm_node(context, [], None)
            try:
                async with contextlib.aclosing(node) as chunks:
                    async for chunk in chunks:
                        if speech.interrupted:
                            return
                        content = chunk if isinstance(chunk, str) else getattr(
                            getattr(chunk, "delta", None), "content", None
                        )
                        if content:
                            if record.first_text is None:
                                # The reply's first words: the voice loop is measured from
                                # here (``RealPathRun.voice_loop``).
                                record.first_text = self.harness.clock.now
                            record.text += content
                            yield content
            except Exception:  # noqa: BLE001 - LiveKit logs it: nothing more is said
                crashed = True
                self.harness.crash("llm_node")

        stream = voice.stream(conn_options=APIConnectOptions(max_retry=0))

        async def feed() -> None:
            # As LiveKit's default ``tts_node`` forwards it, after the session's transforms
            # and the agent's own node, which keeps the board markers out of the voice.
            try:
                transforms = self.kwargs.get("tts_text_transforms")
                source = _apply_text_transforms(text(), transforms) if transforms else text()
                async for chunk in SpeechMarkerTimeline().speech(source):
                    stream.push_text(chunk)
            except Exception:  # noqa: BLE001
                self.harness.problem(f"voice input failed: {traceback.format_exc()}")
            finally:
                stream.end_input()

        feeding = asyncio.create_task(feed())
        first = asyncio.ensure_future(anext(aiter(stream), None))
        cut = asyncio.create_task(speech._cut.wait())
        settled = False

        async def settle() -> None:
            # Everything of the speech's own ends before its conversation item is added, as
            # in LiveKit, where the item and the agent's return to listening come together.
            nonlocal settled
            settled = True
            cut.cancel()
            if not first.done():
                first.cancel()
            if not feeding.done():
                # Cut while it was being made: LiveKit cancels the generation there and then.
                feeding.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await feeding
            if record.audible is not None and not speech.interrupted:
                # The voice's last requests finish (well before their audio has played).
                with contextlib.suppress(Exception):
                    async for _audio in stream:
                        pass
            await stream.aclose()

        try:
            await asyncio.wait({first, cut}, return_when=asyncio.FIRST_COMPLETED)
            sounded = False
            if first.done():
                try:
                    sounded = first.result() is not None
                except Exception:  # noqa: BLE001 - the voice gave up: nothing was heard
                    self.harness.problem(f"voice failed: {traceback.format_exc()}")
            if crashed:
                record.text = ""
            if not sounded or crashed or speech.interrupted:
                return
            record.audible = self.harness.clock.now
            self._state("speaking")
            # The rest of the reply is made while the voice plays it.
            await asyncio.wait({feeding, cut}, return_when=asyncio.FIRST_COMPLETED)
            words = record.text.split()
            duration = len(words) / latency.tutor_words_per_second
            if not speech.interrupted:
                left = record.audible + duration - self.harness.clock.now
                await self._interruptible(
                    speech, max(0.0, left), usage_every=latency.tts_usage_every
                )
            played = self.harness.clock.now - record.audible
            record.ended = self.harness.clock.now
            record.interrupted = speech.interrupted
            heard = (
                words if not speech.interrupted
                else words[: int(len(words) * played / duration)] if duration else []
            )
            record.heard = " ".join(heard)
            await settle()
            if speech.add_to_chat_ctx and (record.heard or speech.interrupted):
                from livekit.agents.llm import ChatMessage

                item = ChatMessage(role="assistant", content=[record.heard],
                                   interrupted=speech.interrupted)
                speech.chat_items.append(item)
                self._commit(item)
        finally:
            if not settled:
                await settle()
            if context is not None and not crashed:
                self.emit("session_usage_updated", SimpleNamespace(usage=None))

    async def _play_fixed(self, speech: FakeSpeech, context: Any) -> None:
        latency = self.harness.latency
        record = speech.record
        if speech.interrupted:
            return
        if context is not None:
            self._state("thinking")
            text = await self._generate(speech, context)
            record.text = text
        if speech.interrupted or not record.text.strip():
            return
        await self._interruptible(speech, latency.voice_first_audio)
        if speech.interrupted:
            return
        record.audible = self.harness.clock.now
        self._state("speaking")
        self._changed.set()  # audible, even when the turn before was speaking too
        words = record.text.split()
        duration = len(words) / latency.tutor_words_per_second
        played = await self._interruptible(speech, duration, usage_every=latency.tts_usage_every)
        record.ended = self.harness.clock.now
        record.interrupted = speech.interrupted
        heard = words if not speech.interrupted else words[: int(len(words) * played / duration)]
        record.heard = " ".join(heard)
        if speech.add_to_chat_ctx and (record.heard or speech.interrupted):
            from livekit.agents.llm import ChatMessage

            item = ChatMessage(role="assistant", content=[record.heard],
                               interrupted=speech.interrupted)
            speech.chat_items.append(item)
            self._commit(item)

    async def _generate(self, speech: FakeSpeech, context: Any) -> str:
        """The agent's ``llm_node`` over ``context``, as text. A crash inside it is LiveKit's
        to log: the speech ends with nothing said."""
        text = ""
        node = self.agent.llm_node(context, [], None)
        crashed = False

        async def consume() -> None:
            nonlocal text, crashed
            try:
                async with contextlib.aclosing(node) as chunks:
                    async for chunk in chunks:
                        if speech.interrupted:
                            break
                        content = chunk if isinstance(chunk, str) else getattr(
                            getattr(chunk, "delta", None), "content", None
                        )
                        if content and speech.record.first_text is None:
                            speech.record.first_text = self.harness.clock.now
                        text += content or ""
            except Exception:  # noqa: BLE001
                crashed = True
                self.harness.crash("llm_node")

        generating = asyncio.create_task(consume())
        cut = asyncio.create_task(speech._cut.wait())
        await asyncio.wait({generating, cut}, return_when=asyncio.FIRST_COMPLETED)
        if not generating.done():
            # Cut while it was being made: LiveKit cancels the generation there and then.
            generating.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await generating
        cut.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await cut
        if crashed:
            return ""
        self.emit("session_usage_updated", SimpleNamespace(usage=None))
        return text

    async def _interruptible(self, speech: FakeSpeech, seconds: float, *,
                             usage_every: float | None = None) -> float:
        """Wait ``seconds`` unless the speech is cut first; the seconds actually waited."""
        started = self.harness.clock.now
        deadline = started + seconds
        while not speech.interrupted:
            left = deadline - self.harness.clock.now
            if left <= 0:
                break
            step = min(left, usage_every) if usage_every else left
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(speech._cut.wait(), step)
            if usage_every and not speech.interrupted and self.harness.clock.now < deadline:
                self.emit("session_usage_updated", SimpleNamespace(usage=None))
        return self.harness.clock.now - started

    async def close(self) -> None:
        self.closed = True
        self._wake.set()
        # LiveKit leaves the session's providers open: the session closes its own voice.
        self.emit("close", SimpleNamespace(reason="harness", error=None))


class FakeAgent:
    """``livekit.agents.Agent`` as ``TutorAgent`` subclasses it: its default nodes are the
    scripted model."""

    default = SimpleNamespace()

    def __init__(self, *, instructions: str = "", tools: Any = None, **_kwargs: Any) -> None:
        self.instructions = instructions
        self.tools = list(tools or [])


class FakeParticipant:
    def __init__(self, harness: Harness) -> None:
        self.harness = harness

    async def publish_data(self, data: bytes, **_kwargs: Any) -> None:
        self.harness.envelopes.append((self.harness.clock.now, json.loads(data)))


class FakeContext:
    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.room_handlers: dict[str, Callable[..., None]] = {}
        self.room = SimpleNamespace(
            name=f"tenant_{TENANT_ID}__sess_{SESSION_ID}",
            local_participant=FakeParticipant(harness),
            on=lambda event, callback: self.room_handlers.__setitem__(event, callback),
        )
        self.shutdown_reason: str | None = None
        self.shutdown_callbacks: list[Callable[[], Any]] = []
        #: The job's shutdown as LiveKit runs it, once asked for (``shutdown``).
        self.stopping: asyncio.Task[None] | None = None

    async def connect(self, **_kwargs: Any) -> None:
        return None

    async def wait_for_participant(self, **kwargs: Any) -> Any:
        return SimpleNamespace(identity=kwargs.get("identity"))

    def shutdown(self, reason: str = "") -> None:
        self.shutdown_reason = self.shutdown_reason or reason
        if self.stopping is None:
            self.stopping = asyncio.get_running_loop().create_task(self._stop())

    async def _stop(self) -> None:
        """As LiveKit's job process does: the AgentSession is closed, which takes
        ``session_close``, and only then the shutdown callbacks run."""
        await asyncio.sleep(self.harness.latency.session_close)
        session = self.harness.session
        if session is not None and not session.closed:
            await session.close()
        for callback in self.shutdown_callbacks:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(callback(), 120)

    def add_shutdown_callback(self, callback: Callable[[], Any]) -> None:
        self.shutdown_callbacks.append(callback)


# -- the harness ----------------------------------------------------------------------------


class _BrainTap(logging.Handler):
    """Every brain line of the session, on the virtual clock, unclipped."""

    def __init__(self, harness: Harness) -> None:
        super().__init__(level=logging.INFO)
        self.harness = harness

    def emit(self, record: logging.LogRecord) -> None:
        from tutor_agent.lesson.brain_log import RECORD_ATTRIBUTE

        carried = getattr(record, RECORD_ATTRIBUTE, None)
        if carried is None:
            return
        event, fields = carried
        self.harness.on_brain(event, dict(fields))


class _Problems(logging.Handler):
    """Warnings and errors the session logs: what a run must read before it is trusted."""

    def __init__(self, harness: Harness) -> None:
        super().__init__(level=logging.WARNING)
        self.harness = harness

    def emit(self, record: logging.LogRecord) -> None:
        self.harness.problems.append(f"{record.levelname} {record.name}: {record.getMessage()}")


class Harness:
    def __init__(self, blueprint: Any, latency: Latency, clock: VirtualClock,
                 reply: str | None = None) -> None:
        self.blueprint = blueprint
        self.latency = latency
        self.clock = clock
        self.model = ScriptedModel(latency, clock, reply)
        self.model.turn_kind = self.turn_kind
        #: When each beat the tutor starts began, and whether it hands a question over.
        self.begins: list[tuple[float, bool]] = []
        #: Rumik behind the session's own voice adapter.
        self.rumik = RumikService(latency)
        self.checkpoints = FakeCheckpoints(latency, clock)
        self.speeches: list[SpeechRecord] = []
        self.brain: list[tuple[float, str, dict[str, Any]]] = []
        self.envelopes: list[tuple[float, dict[str, Any]]] = []
        self.crashes: list[NodeCrash] = []
        self.problems: list[str] = []
        self.journal_rows: list[dict[str, Any]] = []
        self.learner_turns: list[float] = []
        #: Each learner turn LiveKit ended, with the words it ended with.
        self.turns_ended: list[tuple[float, str]] = []
        #: Each change to the endpointing the session made, with the delays then in force.
        self.endpointing_changes: list[tuple[float, dict[str, Any]]] = []
        self.records: list[float] = []
        self._replays: deque[float] = deque()
        self._scripted_pending = False
        self.session: FakeAgentSession | None = None
        self.ctx = FakeContext(self)
        self.metrics: Any = None
        #: Every ``engine.credit`` the session made: when, for which learner turn, what.
        self.credited: list[tuple[float, int, tuple[Any, ...]]] = []

    # -- observations -------------------------------------------------------------------

    def on_brain(self, event: str, fields: dict[str, Any]) -> None:
        if fields.get("session") not in (None, SESSION_ID):
            return
        self.brain.append((self.clock.now, event, fields))
        if event == "learner_turn":
            self.learner_turns.append(self.clock.now)
        elif event == "begin" and not fields.get("moved_unspoken"):
            self.begins.append((self.clock.now, fields.get("waits") is True))
        elif event == "llm" and fields.get("phase") == "replay":
            self._replays.append(self.clock.now)
        elif event == "scripted" and fields.get("spoken"):
            self._scripted_pending = True

    def decided_at(self, source: str, now: float) -> float:
        """When the words a new speech says were decided: a replay at the assessor's reading
        of the request, everything else as it is created."""
        if source == "say" and self._scripted_pending:
            self._scripted_pending = False
            if self._replays:
                return self._replays.popleft()
        return now

    def crash(self, where: str) -> None:
        self.crashes.append(NodeCrash(self.clock.now, where, traceback.format_exc().strip()
                                      .splitlines()[-1], traceback.format_exc()))

    async def _post_record(self, *_args: Any, **_kwargs: Any) -> None:
        self.records.append(self.clock.now)

    def problem(self, text: str) -> None:
        self.problems.append(text)

    def turn_kind(self) -> str:
        """The kind of turn the expression being made is: ``reply`` when the learner spoke
        after the last beat the tutor started, else ``handover`` when that beat hands a
        question over, else ``teach``."""
        last = self.begins[-1] if self.begins else None
        if last is None or (self.learner_turns and self.learner_turns[-1] > last[0]):
            return "reply"
        return "handover" if last[1] else "teach"

    # -- the session's surroundings -----------------------------------------------------------

    def settings(self) -> Any:
        from tutor_agent.config import get_settings

        return replace(
            get_settings(),
            web_internal_url="http://web.realpath.invalid",
            worker_shared_secret="realpath",
            # The lesson's own turn detector (the default), which the fake session asks
            # at the end of an answer spoken in pieces.
            turn_detection_mode="auto",
            dev_trace=False,
            dev_transcript_dir="",
        )

    def handoff(self) -> Any:
        from tutor_agent.launch import AgentDispatchHandoff
        from tutor_agent.limits import ENUMS, SESSION

        return AgentDispatchHandoff.model_validate({
            "contractVersion": SESSION["launchContractVersion"],
            "sessionId": SESSION_ID,
            "tenantId": TENANT_ID,
            "studentId": STUDENT_ID,
            "launch": {
                "contractVersion": SESSION["launchContractVersion"],
                "mode": ENUMS["mode"][0],
                "lessonPlanId": "plan-realpath",
                "locale": ENUMS["locale"][0],
                "sessionDuration": {"value": 60, "unit": "minutes"},
                "student": {"id": STUDENT_ID, "displayName": "Asha"},
                "lesson": {"lessonId": "lesson-realpath", "version": "b" * 64},
                "questions": [],
                "curriculum": {"lessonPlan": {"lessonPlanId": "plan-realpath", "units": []}},
            },
        })

    @contextlib.contextmanager
    def patched(self) -> Iterator[None]:
        import livekit.agents
        from tutor_agent import livekit_session
        from tutor_agent.lesson import central, status
        from tutor_agent.lesson.central import CentralLesson
        from tutor_agent.plugins import compiler_llm, media_understanding, tts_selection
        from tutor_agent.turn_journal import TurnJournal

        harness = self
        model = self.model

        async def default_llm_node(_agent: Any, chat_ctx: Any, _tools: Any, _settings: Any):
            async for piece in model.node(chat_ctx):
                yield piece

        async def default_stt_node(_agent: Any, events: Any, _settings: Any):
            # The recogniser's events the fake session hands the agent's ``stt_node``.
            for event in events:
                yield event

        agent_class = type("RealPathAgent", (FakeAgent,), {
            "default": SimpleNamespace(llm_node=default_llm_node, stt_node=default_stt_node),
        })

        async def central_lesson(*_args: Any, **_kwargs: Any) -> Any:
            return CentralLesson(blueprint=harness.blueprint, title=harness.blueprint.title,
                                 sources=[], prepared_here=False)

        async def nothing(*_args: Any, **_kwargs: Any) -> None:
            return None

        async def journal_post(body: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(harness.latency.journal_post)
            harness.journal_rows.extend(body["turns"])
            return {"accepted": len(body["turns"]), "duplicates": 0, "conflicts": []}

        def journal(settings: Any, *, session_id: str, tenant_id: str,
                    lease_generation: int) -> TurnJournal:
            return TurnJournal(session_id=session_id, tenant_id=tenant_id,
                               transport=journal_post, lease_generation=lease_generation)

        understanding = SimpleNamespace(
            describe_row=lambda: None, usage={"transcribedSeconds": 0.0},
        )
        patches = [
            (livekit.agents, "Agent", agent_class),
            (livekit.agents, "AgentSession", lambda **kwargs: harness._session(**kwargs)),
            (livekit_session, "build_llm_chain", lambda *_a, **_k: SimpleNamespace()),
            (livekit_session, "session_journal", journal),
            (central, "central_lesson", central_lesson),
            (central, "LessonStore", lambda *_a, **_k: None),
            (status, "report_lesson_status", nothing),
            (compiler_llm, "build_compiler_model", lambda *_a, **_k: None),
            (media_understanding, "MediaUnderstanding", lambda *_a, **_k: understanding),
            (tts_selection, "live_tts", lambda *_a, **_k: harness.rumik.voice()),
            (tts_selection, "live_stt", lambda *_a, **_k: (SimpleNamespace(), None)),
            (tts_selection, "load_vad", lambda *_a, **_k: SimpleNamespace()),
            (tts_selection, "warm_batch_stt", nothing),
            (tts_selection, "sync_session_language", lambda *_a, **_k: None),
            (tts_selection, "reports_sentence_timings", lambda *_a, **_k: False),
            (time, "monotonic", self.clock),
        ]
        from tutor_agent import checkpoint, record_writer

        patches += [
            (checkpoint, "CheckpointClient", self.checkpoints),
            (record_writer, "post_session_record", self._post_record),
        ]
        from tutor_agent.lesson.engine import LessonEngine

        credit = LessonEngine.credit

        def credited(engine: Any, credits: Any, turn_id: int = 0) -> None:
            # Every credit the session applies, recorded as it is applied.
            harness.credited.append((harness.clock.now, int(turn_id), tuple(credits)))
            credit(engine, credits, turn_id)

        patches.append((LessonEngine, "credit", credited))
        if not getattr(harness, "lead_on", True):
            patches.append((LessonEngine, "_lead_on", lambda *_args, **_kwargs: None))
        saved = [(owner, name, getattr(owner, name)) for owner, name, _ in patches]
        brain_logger = logging.getLogger(BRAIN_LOGGER)
        agent_logger = logging.getLogger("tutor-agent")
        tap, problems = _BrainTap(self), _Problems(self)
        levels = (brain_logger.level, agent_logger.level)
        try:
            for owner, name, value in patches:
                setattr(owner, name, value)
            agent_logger.setLevel(logging.INFO)
            brain_logger.setLevel(logging.INFO)
            brain_logger.addHandler(tap)
            agent_logger.addHandler(problems)
            yield
        finally:
            for owner, name, value in reversed(saved):
                setattr(owner, name, value)
            brain_logger.removeHandler(tap)
            agent_logger.removeHandler(problems)
            brain_logger.setLevel(levels[0])
            agent_logger.setLevel(levels[1])

    def _session(self, **kwargs: Any) -> FakeAgentSession:
        self.session = FakeAgentSession(self, **kwargs)
        return self.session

    # -- the learner ----------------------------------------------------------------------

    def _packet(self, action: str, text: str = "") -> Any:
        from tutor_agent.limits import LIVEKIT
        from tutor_agent.publish import TOPIC_CONTROL

        body: dict[str, Any] = {
            "kind": "STUDENT_ACTION", "sessionId": SESSION_ID, "action": action,
            "syncEpochUs": str(int(time.time() * 1_000_000)),
        }
        if text:
            body["text"] = text
        identity = LIVEKIT["studentIdentityTemplate"].format(studentId=STUDENT_ID)
        return SimpleNamespace(topic=TOPIC_CONTROL, data=json.dumps(body).encode(),
                               participant=SimpleNamespace(identity=identity))

    def _audible(self) -> int:
        return sum(1 for speech in self.speeches if speech.audible is not None)

    async def perform(self, step: Step) -> None:
        session = self.session
        assert session is not None
        if step.when == "floor":
            await session.until(session.idle)
        elif step.when == "speaking":
            await session.until(lambda: session.agent_state == "speaking")
        elif step.when == "handover":
            # The next turn that hands a question over, once its voice is audible.
            since = len(self.begins)

            def handing_over() -> bool:
                starts = [at for at, waits in self.begins[since:] if waits]
                return bool(starts) and any(
                    s.audible is not None and s.created >= starts[0] for s in self.speeches
                )

            await session.until(handing_over)
        elif step.when == "next":
            playing = session.current_speech or session.queued()
            if playing is not None:
                await playing.wait_for_playout()
            heard = self._audible()
            await session.until(lambda: self._audible() > heard)
        await asyncio.sleep(step.after)
        if step.do == "wait":
            return
        if step.do == "say":
            self.model.next_assessment = step.assessment
            await session.learner_says(step.text)
            return
        if step.do == "pieces":
            self.model.next_assessment = step.assessment
            self.model.readings = dict(step.readings or {})
            await session.learner_says_in_pieces(step.pieces)
            return
        if step.do == "sound":
            await session.learner_sounds(step.pieces[0].seconds)
            return
        actions = {
            "pause": "pause", "resume": "resume", "tap": "confused", "type": "chat",
            "leave": "leave",
        }
        if step.do not in actions:
            raise ValueError(f"unknown step {step.do!r}")
        if step.do == "type":
            self.model.next_assessment = step.assessment
        handler = self.ctx.room_handlers.get("data_received")
        if handler is None:
            raise RuntimeError("the session never listened for the learner's actions")
        handler(self._packet(actions[step.do], step.text))


async def _stream_usage(harness: Harness, every: float) -> None:
    """The streaming speech-to-text's usage, reported all session long."""
    while harness.session is not None and not harness.session.closed:
        await asyncio.sleep(every)
        harness.session.emit("session_usage_updated", SimpleNamespace(usage=None))


async def _drive(harness: Harness, steps: list[Step], settle: float) -> None:
    from tutor_agent.livekit_session import run_livekit_agent_session
    from tutor_agent.turn_metrics import TurnMetrics

    metrics = TurnMetrics(SESSION_ID, clock=harness.clock, write=lambda _line: None)
    harness.metrics = metrics
    logging.getLogger(BRAIN_LOGGER).addHandler(metrics)
    try:
        await run_livekit_agent_session(
            harness.ctx, settings=harness.settings(), handoff=harness.handoff()
        )
        ticking = None
        every = harness.latency.stream_usage_every
        if every:
            ticking = asyncio.create_task(_stream_usage(harness, every))
        for step in steps:
            await harness.perform(step)
        await asyncio.sleep(settle)
        if ticking is not None:
            ticking.cancel()
    finally:
        if harness.ctx.stopping is not None:
            await harness.ctx.stopping  # the lesson ended itself: LiveKit's shutdown ran
        else:
            session = harness.session
            if session is not None:
                await session.close()
            for callback in harness.ctx.shutdown_callbacks:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(callback(), 120)
        logging.getLogger(BRAIN_LOGGER).removeHandler(metrics)
        metrics.close()


def run_realpath(
    blueprint: Any,
    steps: list[Step],
    *,
    latency: Latency | None = None,
    settle: float = 30.0,
    credits: dict[str, str] | None = None,
    expressions: tuple[tuple[str, str] | str, ...] = (),
    reply: str | None = None,
    lead_on: bool = True,
) -> RealPathRun:
    """Teach ``blueprint`` through the real session to a learner who takes ``steps``.
    ``credits``: which private readers credit the learner's words (``ScriptedModel``);
    ``expressions``: the spoken turns the model makes, in order, each ``(on, text)`` or a
    text for any turn (``ScriptedModel.expressions``; "" for the default); ``reply``: the
    spoken turn the model makes whenever no expression is scripted for it (a short
    labelled turn when None); ``lead_on`` False: a target said in passing is a turn of its
    own that asks nothing, as when the lesson cannot lead on to the next target's asking in
    the same turn (``LessonEngine._lead_on``), for a scenario about a turn that teaches."""
    clock = VirtualClock()
    harness = Harness(blueprint, latency or Latency(), clock, reply)
    harness.lead_on = lead_on
    harness.model.credits = dict(credits or {})
    harness.model.expressions.extend(
        entry if isinstance(entry, tuple) else ("any", entry) for entry in expressions
    )
    loop = VirtualLoop(clock)

    def unhandled(_loop: Any, context: dict[str, Any]) -> None:
        error = context.get("exception")
        harness.problem(f"unhandled: {context.get('message')} {error!r}")

    loop.set_exception_handler(unhandled)
    try:
        with harness.patched():
            loop.run_until_complete(_drive(harness, steps, settle))
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
    finally:
        loop.close()
    metrics = harness.metrics
    return RealPathRun(
        speeches=harness.speeches,
        brain=harness.brain,
        envelopes=harness.envelopes,
        saves=harness.checkpoints.writes,
        crashes=harness.crashes,
        journal=harness.journal_rows,
        metrics=metrics.summary() if metrics is not None else {},
        turns=list(metrics.totals.turns) if metrics is not None else [],
        problems=harness.problems,
        learner_turns=harness.learner_turns,
        records=harness.records,
        turns_ended=harness.turns_ended,
        assessed=harness.model.assessed,
        endpointing_changes=harness.endpointing_changes,
        calls=harness.model.calls,
        credited=harness.credited,
        cards=harness.model.cards,
        latency=harness.latency,
        voice_sockets=len(harness.rumik.sockets),
        sent_on_closed=harness.rumik.met_closed,
        voice_opened_at=[socket.opened_at for socket in harness.rumik.sockets],
    )


# -- the command line -----------------------------------------------------------------------


def load_scenario(path: Any) -> tuple[list[Step], Latency, float]:
    """A scenario's steps, latency and settle (``scenario_options``: what else it scripts)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = [
        Step(**{**entry, "pieces": tuple(Piece(**piece) for piece in entry.get("pieces", ()))})
        for entry in data["steps"]
    ]
    latency = replace(Latency(), **data.get("latency", {}))
    return steps, latency, float(data.get("settle", 30.0))


def scenario_options(path: Any) -> dict[str, Any]:
    """A scenario's ``credits`` (which private readers credit the learner's words),
    ``expressions`` (the model's spoken turns, in order), ``reply`` (the turn it makes
    when none is scripted) and ``leadOn`` (False: a target said in passing is a turn of its
    own), as ``run_realpath`` takes them."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "reply": data.get("reply"),
        "lead_on": bool(data.get("leadOn", True)),
        "credits": {str(k): str(v) for k, v in (data.get("credits") or {}).items()},
        "expressions": tuple(
            (str(entry.get("on", "any")), str(entry.get("text", "")))
            if isinstance(entry, dict) else ("any", str(entry))
            for entry in data.get("expressions", ())
        ),
    }


def scenario_plan(path: Any) -> Path | None:
    """The plan a scenario is written for (``plan``, from the repository's root), if it
    names one."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return REPO / str(data["plan"]) if data.get("plan") else None


def main(args: Any) -> int:
    """``python -m eval.tutor_lab realpath``: a scenario through the real session, offline,
    held to ``LIMITS.slo``. No model is called and nothing is billed."""
    from eval.tutor_lab.common import SCENARIOS, load_blueprint, out_dir, write_json

    path = SCENARIOS / "realpath" / f"{args.scenario}.json"
    # A scenario written for a plan is played on it; any other, on the lesson given.
    blueprint = load_blueprint(scenario_plan(path) or args.blueprint)
    steps, latency, settle = load_scenario(path)
    result = run_realpath(
        blueprint, steps, latency=latency, settle=settle, **scenario_options(path),
    )
    report = result.report()
    target = out_dir("realpath", args.name or args.scenario)
    write_json(target / "result.json", report)
    for name, row in report["gates"].items():
        mark = "ok  " if row["ok"] else "FAIL"
        print(f"{mark} {name}: {row['value']} (limit {row['limit']})")
    loop = report["latency"]["voiceLoop"]
    print(
        f"voice loop p95 {loop['p95Ms']} ms over {loop['turns']} turns (slo "
        f"{loop['limitMs']}, reported): "
        + ", ".join(f"{kind} {row['p95Ms']} ms with {row['serialCalls']} serial calls"
                    for kind, row in loop["byKind"].items())
    )
    for crash in result.crashes:
        print(f"crash in {crash.where} at {crash.at:.1f}s: {crash.error}")
    graded = [turn.stages()["first_audio"] for turn in result.turns if turn.graded]
    voice = report["voice"]
    print(
        f"voice: {voice['sockets']} sockets opened, {voice['refreshes']} by its keeper, "
        f"{voice['requestOpens']} by a request; {voice['sentOnClosed']} sentences sent on a "
        "closed one; graded first audio "
        + (", ".join(f"{ms:.0f} ms" for ms in graded if ms is not None) or "-")
    )
    print(f"report: {target / 'result.json'}")
    return 0 if result.passed else 1


__all__ = [
    "FakeAgentSession",
    "HarnessStalled",
    "Latency",
    "Piece",
    "RealPathRun",
    "ScriptedModel",
    "scenario_plan",
    "Step",
    "VirtualClock",
    "VirtualLoop",
    "pause",
    "main",
    "resume",
    "run_realpath",
    "scenario_options",
    "say",
    "say_in_pieces",
    "sound",
    "tap",
    "type_",
    "wait",
]
