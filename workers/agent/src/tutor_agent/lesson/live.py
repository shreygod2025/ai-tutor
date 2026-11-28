"""The lesson engine inside a LiveKit session: the few places a live room differs from a harness.

``run_livekit_agent_session`` calls into this object at six points and otherwise keeps its
own transport, captions, cost metering, deadline, pause and notes machinery unchanged:

* ``instructions`` — the agent's one system message.
* ``start`` — after the scripted greeting has played: the first beat.
* ``stream`` — wraps the model's text stream for the current generation. On a GRADE beat it
  holds the first line, lets code decide the verdict, drops the VERDICT line before speech,
  cancels feedback that code overruled (and starts a probe instead), and drops a sentence
  that is nothing but praise when praise is not allowed. On a GRADE or REPLY beat it also
  holds and drops the TONE line, and sets the voice code allows before any word is spoken.
  Every other sentence is spoken as the model wrote it.
* ``board_token`` — the caption sink found ``[[id]]`` as its words became audible: draw that
  pre-written note, once, only if the current beat lists it.
* ``user_turn`` — a learner's voice or typed turn: the beat that answers it; its card rides
  that generation.
* ``tutor_final`` — a tutor turn finished playing: advance, start the next beat, or hand the
  floor to the learner and wait, however long. When the recap has been spoken the lesson is
  over, and ``on_complete`` lets the session say goodbye and close the room.
* ``turns`` and ``queue`` — the session's turn identity (``session_lanes.TurnClock``): a new
  turn for each learner turn accepted (``user_turn``) and each beat started (``begin``).
  Lesson work queued for a turn is dropped when it comes up after a newer one.
* ``acknowledge_presence`` and the quiet timer — while a question is open, a greeting, a
  filler or a fragment gets a short scripted line and the question stays open; after
  ``lesson.turns.presenceQuietSeconds`` of quiet the tutor says once that it is listening.
* ``media_ready`` and ``media_hold`` — the browser's receipt for a picture on the board, taken
  the moment it arrives; and the voice's wait, before a turn's first audio, for the pictures
  that turn shows, bounded by ``LIMITS.session.media.readyWaitMs``.

Cursor envelopes follow the segments, so the web progress view and the notes download keep
working unchanged.

A task's beats (ADR-048, ``docs/reference/tasks.md``) add a seventh point: after a beat that
names a listen mode the floor is the task's. ``TaskListener`` (``turn_taking.py``) holds the
rule; this object arms it when the tutor's turn ends, feeds it what the room hears
(``heard_voice``, ``learner_speaking``, ``learner_quiet``), stops its clock on a pause or a
recording, and hands the finished attempt to the engine. The engine methods a task needs
that the engine does not yet have are reached through ``_engine_call``:
``on_performance(text)``, ``on_item_answer(text, item=)`` and
``prepare_window_ended(reason=)``; until they exist the attempt goes down ``on_learner``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from dataclasses import replace
from datetime import timedelta
from typing import Any

from tutor_agent.board_source import board_source_fields, shown_whole
from tutor_agent.chart_rings import RING_MARK, rings_unsaid
from tutor_agent.continuous_board import MARK_TOOLS, OWN_NOTE_INK, QUESTION_INK
from tutor_agent.dev_trace import DevTrace, record_beat, record_board, record_verdict
from tutor_agent.ink_markers import voiced
from tutor_agent.lesson import response as lesson_response
from tutor_agent.lesson.blueprint import (
    BlueprintV3,
    BoardItem,
    Media,
    Task,
    deciding_check,
)
from tutor_agent.lesson.board_speech import (
    ASK_TOKEN,
    RowWriter,
    ask_form,
    board_asking,
    board_question,
    is_ask_token,
    note_report,
    points_to_case,
    rows_unsaid,
    sentences_of,
    trailing_row_tokens,
)
from tutor_agent.lesson.brain_log import brain
from tutor_agent.lesson.delivery import Delivery
from tutor_agent.lesson.engine import (
    ADHOC_ID,
    ADHOC_PREFIX,
    GOODBYE,
    Beat,
    LessonEngine,
)
from tutor_agent.lesson.fidelity import Ruling, TurnGuard
from tutor_agent.lesson.figure import FIGURE_ID, author_card, figure_wanted, read_figure
from tutor_agent.lesson.latin import Romaniser
from tutor_agent.lesson.memory import SessionMemory
from tutor_agent.lesson.pedagogy import TeachingPolicy
from tutor_agent.lesson.prompts import (
    ANSWER_TOKEN,
    ASKED_TOKEN,
    EXAMPLE_TOKEN,
    FIGURE_MARK,
    FOLLOWUP_TOKEN,
    INTENT_PREFIX,
    NEED_TOKEN,
    PRESENCE_INTENTS,
    STEERING_INTENTS,
    SUPPORT_TOKEN,
    TAUGHT_TOKEN,
    VERDICT_PREFIX,
    figure_card,
    figure_lost_card,
    lost_turn_card,
    parse_intent,
    parse_intent_target,
    parse_verdict,
    resume_card,
    title_of,
    welcome_back_card,
)
from tutor_agent.lesson.response import task_hidden_secrets
from tutor_agent.lesson.source import LessonSource
from tutor_agent.lesson.text import reveals as text_reveals
from tutor_agent.lesson.tone import (
    HEADER_PREFIXES,
    TONE_BEATS,
    TONES,
    LateHeaders,
    choose_tone,
    could_be_header,
    header_at,
    header_fragment,
    opening_headers,
    parse_tone,
    past_markers,
    syntax_streaming,
    without_stray_marks,
)
from tutor_agent.lesson.turn_taking import (
    ENDED_SPEECH,
    ENDED_TYPED,
    LISTEN_ITEMS,
    LISTEN_MONOLOGUE,
    LISTEN_PREPARE,
    LISTEN_SHORT,
    LISTEN_TYPED,
    TASK_LISTEN_MODES,
    TASK_TURNS,
    VOICE_IGNORED,
    TaskListener,
)
from tutor_agent.lesson.turns import (
    TokenNormaliser,
    agent_instructions,
    agreement_only,
    closing_line,
    handover_marked,
    hands_over_live,
    is_asking,
    release,
    select_opening,
    short_ask,
    turn_guard,
    unmarked,
)
from tutor_agent.limits import CANVAS, LESSON, SESSION
from tutor_agent.ports import LessonPlan, LessonStep, LessonUnit
from tutor_agent.session_lanes import TurnClock, TurnOrdered
from tutor_agent.tutor_language import support_message
from tutor_agent.voice_pauses import PAUSES

log = logging.getLogger("tutor-agent")

#: How many words of a question line already up the pen points at when it is asked again.
POINT_WORDS = int(CANVAS["questionPointWords"])
#: The pen's highlighter, by its name on the board.
HIGHLIGHT_TOOL = MARK_TOOLS[0]
#: A recording whose type the document did not state plays as the first allowed audio type.
DEFAULT_AUDIO_MIME = SESSION["media"]["audioMimeTypes"][0]
#: How long after a picture went up the first audio of the turn that shows it may wait for
#: the browser to have it on screen: the bytes have to arrive.
READY_WAIT_S = float(SESSION["media"]["readyWaitMs"]) / 1000.0
#: Text put up before the words about it is written over this span; the sentence after an
#: example of the tutor's own waits this long first.
SHOW_REVEAL_MS = int(CANVAS["showRevealMs"])
SHOW_LEAD_MS = int(CANVAS["showLeadMs"])
#: How long a figure drawn on request may take to write, both tries together.
FIGURE_AUTHOR_S = float(CANVAS["diagram"]["liveAuthorSeconds"])
#: The turn that draws a figure the turn before it asked for (``lesson.figure``): a turn of
#: the live session's own, never the engine's, so the engine settles nothing for it.
FIGURE_BEAT = "figure"
#: Quiet on an open question this long, and the tutor says once that it is listening.
PRESENCE_QUIET_S = float(LESSON["turns"]["presenceQuietSeconds"])
#: The scripted lines of presence (``tutor_language``): a greeting, a check that the tutor is
#: there, a filler or a remark while a question is open; the same with the question on the
#: board; a fragment of an answer; and the line after a quiet period.
PRESENCE = "presence"
PRESENCE_BOARD = "presence_board"
PRESENCE_MORE = "presence_more"
PRESENCE_LISTENING = "presence_listening"

#: A board marker in the tutor's text: never part of what was said.
_MARKERS = re.compile(r"\[\[[^\]]*\]\]")
#: The receipt of a personal question the tutor asked: ``[[followup: the question]]``.
_FOLLOWUP_MARK = re.compile(r"\[\[\s*" + FOLLOWUP_TOKEN + r"\s*:", re.IGNORECASE)

#: Stands for "the screen has been offered nothing yet", so the next offer is always sent.
_NOT_SHOWN = "\0"

#: The task phases before the engine's reveal: a key, a transcript or a model response
#: is the worker's alone while the attempt is live.
_UNREVEALED_PHASES = frozenset({"present", "prepare", "perform"})
#: How a task listens for its performance, by the way the learner answers.
_PERFORM_MODE = {
    "spoken_monologue": LISTEN_MONOLOGUE,
    "spoken_short": LISTEN_SHORT,
    "spoken_items": LISTEN_ITEMS,
    "typed_text": LISTEN_TYPED,
    "selection": LISTEN_SHORT,
    "ordering": LISTEN_SHORT,
    "blanks": LISTEN_SHORT,
}

#: ``(card, user_input=None)``: start the model turn for ``card``; ``user_input`` is the
#: learner's words the turn answers when they are not in the conversation yet (a task
#: attempt gathered outside LiveKit's turns).
StartReply = Callable[..., Awaitable[Any]]
SetTone = Callable[[str], None]
#: ``(text, done=None)``: say ``text`` as it is, with no model call, and call ``done(cut)``
#: once the words are over (``cut``: the learner spoke over them). Never waits for them.
SayScripted = Callable[..., Awaitable[Any]]


def perform_mode(task: Task | None) -> str:
    """How the live session listens for ``task``'s performance ("" without a task)."""
    if task is None:
        return ""
    return _PERFORM_MODE.get(task.response_mode, LISTEN_SHORT)


def task_window(task: Task | None, mode: str) -> tuple[float, float]:
    """``(respond seconds, prepare seconds)`` the listening runs on, from the task's clock:
    a typed response gets the written time when no respond time is stated."""
    if task is None:
        return 0.0, 0.0
    clock = task.clock()
    respond = float(clock.respond_seconds)
    if mode == LISTEN_TYPED and not respond and clock.total_minutes:
        respond = timedelta(minutes=float(clock.total_minutes)).total_seconds()
    return respond, float(clock.prepare_seconds)


def task_secrets(task: Task | None) -> list[str]:
    """What stays worker-side until the task's reveal: the hidden stimulus text, the key,
    the model response and its reasoning, and every item's key."""
    if task is None:
        return []
    texts = [
        task.stimulus.hidden_text, task.key, task.model_response, task.why_it_works,
        *(item.key for item in task.items), *(a for item in task.items for a in item.accepted),
    ]
    return [t for t in (" ".join(str(t).split()) for t in texts) if t]


def reveals(text: str, secrets: list[str], *, whole: bool = False) -> bool:
    """Whether ``text`` gives a secret away: it carries ``hiddenRunWords`` consecutive
    words of one, or (``whole``) is one of them word for word."""
    return text_reveals(text, secrets, run=int(TASK_TURNS["hiddenRunWords"]), whole=whole)


def learner_known(handoff: Any) -> list[str]:
    """What TCY already knows this learner finds hard, for the session header. The plan is the
    same for every learner; what changes is where the tutor leans."""
    student = getattr(getattr(handoff, "launch", None), "student", None)
    history = getattr(student, "history", None)
    if history is None:
        return []
    limit = int(LESSON["teach"]["maxEchoes"])
    notes = [*history.weaknesses, *history.mistakes]
    return [" ".join(str(note).split()) for note in notes if str(note).strip()][:limit]


def lesson_plan(blueprint: BlueprintV3, base: LessonPlan) -> LessonPlan:
    """The cursor's view of a compiled lesson: a unit per learning target, its teaching
    step and, when something decides it, its check step."""
    units = [
        LessonUnit(
            unit_id=f"{base.lesson_plan_id}-{target.id}",
            title=title_of(target),
            objective=target.capability,
            steps=(
                LessonStep(step_id=f"{target.id}-teach", kind="explain", prompt=target.capability),
                *(
                    [LessonStep(step_id=f"{target.id}-check", kind="ask", prompt=prompt,
                                expected=expected)]
                    if prompt else []
                ),
            ),
        )
        for target in blueprint.targets
        for prompt, expected in [_check_step(target)]
    ]
    return LessonPlan(
        lesson_plan_id=base.lesson_plan_id,
        title=blueprint.title,
        locale=base.locale,
        units=tuple(units),
        version=base.version,
        exam_family=base.exam_family,
        estimated_minutes=base.estimated_minutes,
    )


def _check_step(target: Any) -> tuple[str, str]:
    """``(prompt, expected)`` of a target's check step on the cursor, ("", "") for none: its
    deciding check, a document question as printed with its key, or the target check's
    intent (a live check has no written question)."""
    decided_by = deciding_check(target)
    if target.target_check is not None and target.target_check.id == decided_by:
        return target.target_check.intent, ""
    question = target.document_question(decided_by)
    if question is not None:
        return question.prompt, question.key.expected if question.key is not None else ""
    return "", ""


class _Stream:
    """What one generation decided once its header lines were read."""

    def __init__(self) -> None:
        #: The learner asked the lesson to move, or a quick check on a claimed part was
        #: judged: the turn agrees or says the result in one sentence; code moves next.
        self.agree_only = False
        #: The learner asked the lesson to move, and code moved it when the INTENT line was
        #: read: the turn agrees, and nothing of where it goes is drawn under it.
        self.steering = False
        #: Starts the evidence reader once the INTENT line is read (``read_evidence``).
        self.evidence: Callable[[], Any] | None = None


class LiveLesson:
    def __init__(
        self,
        blueprint: BlueprintV3,
        *,
        state: Any,
        learner_name: str,
        session_seconds: float | None,
        start_reply: StartReply,
        schedule: Callable[[Any], None],
        session_id: str,
        set_tone: SetTone | None = None,
        on_complete: Callable[[], Awaitable[Any]] | None = None,
        known: list[str] | None = None,
        previous_opening_id: str = "",
        say_scripted: SayScripted | None = None,
        source: LessonSource | None = None,
        policy: TeachingPolicy | None = None,
    ) -> None:
        self.blueprint = blueprint
        #: Says words as they are, with no model call: the session's scripted path, the
        #: greeting's (``play_script``, "say that again").
        self._say_scripted = say_scripted
        self.known = list(known or [])
        self._headed: set[str] = set()
        #: This turn puts the pending question again (a hint, a re-ask): the board then
        #: writes that question, not the next step's. Code decides which; it cuts nothing.
        self._reasks = False
        #: ``policy``: the teaching policy (``limits.json``'s when None).
        self.engine = LessonEngine(
            blueprint, learner_name=learner_name, session_seconds=session_seconds,
            source=source, policy=policy,
        )
        self.state = state
        self.learner_name = learner_name
        self._start_reply = start_reply
        self._schedule = schedule
        self.session_id = session_id
        self.engine.session_id = session_id  # every brain log line names the session
        self.current: Beat | None = None
        #: What outlives the conversation window: shared files and every exchange; the
        #: turns that left it are read as the lesson's own record of their targets.
        self.memory = SessionMemory()
        self.memory.summarise = self.engine.lesson_summary
        #: The learner turn being answered: (their words, the question they had, spoken).
        self._answering: tuple[str, str, bool] | None = None
        self._verdict: str | None = None
        #: What the model read in the learner's words this turn (``prompts.INTENTS``).
        self._intent: str | None = None
        #: The part a goto named, as the model read it from the plan ("" when none).
        self._intent_target: str = ""
        #: The board over the session, for the log: items drawn, the tutor's own among
        #: them, questions written, and how much of each revealed note the voice said.
        self._board_tally: dict[str, Any] = {
            "turns": 0, "writes": 0, "own": 0, "questions": 0, "marks": 0,
            "notes": 0, "said": 0.0,
        }
        #: Lists the tutor opened line by line this turn, by base id: whatever it did not
        #: reach is completed by code when the turn ends.
        self._partial: dict[str, BoardItem] = {}
        #: The lines of each partly drawn list that are up, by list id.
        self._parts_drawn: dict[str, set[int]] = {}
        self._tallied: set[str] = set()
        self._set_tone = set_tone
        self.tone: str | None = None
        self._on_complete = on_complete
        self._completed = False
        #: Lesson images already on the board, and the recordings the screen offers now.
        self._images_drawn: set[str] = set()
        self._media_shown: tuple[str, ...] = ()
        #: The lesson's pictures, by asset id: a receipt for anything else is not ours.
        self._picture_assets = {
            item.asset_id for item in blueprint.media if item.kind == "image" and item.asset_id
        }
        #: When this worker put each picture up (``time.monotonic()``), and the browser's
        #: receipt for it (``media_ready`` True, ``media_error`` False) with when it came.
        self._media_drawn_at: dict[str, float] = {}
        self._media_receipts: dict[str, tuple[bool, float]] = {}
        #: Set and replaced on every receipt, so a wait wakes when one arrives.
        self._media_changed = asyncio.Event()
        #: The pictures the beat being started shows: its first audio waits for them
        #: (``media_hold``). Each picture's ``media what=shown`` line is written once.
        self._media_wanted: tuple[str, ...] = ()
        self._media_logged: set[str] = set()
        #: The question the greeting ends on; a lesson that resumes has none.
        self.opening_selection = select_opening(
            self.blueprint, self.learner_name, session_id=session_id,
            previous_id=previous_opening_id,
        )
        self.opener = self.opening_selection.question
        #: This generation's question carries its board marker, the model's or code's.
        #: The model's text for the turn being spoken, and whether its question has been
        #: written: the question goes up as it is asked, not after.
        self._turn_text = ""
        self._asked_this_turn = False
        #: The rows of the list this turn is writing, put up as their words are said.
        self._rows = RowWriter(lambda _token: None)
        #: This turn is a hint: it ends on the missing piece, written as its own line.
        self._short_ask = False
        #: The hand-over question the stream marked itself when the model wrote no
        #: [[ask]]: drawn as spoken, in the model's words (TCY: every question on the board).
        self._asked_as_spoken = ""
        #: What the learner heard of the turn before a pause cut it: the text the voice
        #: delivered, not what the model generated.
        self._heard_text = ""
        #: What the learner has heard of the turn being spoken, as its captions are
        #: released (``audible``).
        self._audible = ""
        #: One budget covers inline expression repairs and recovery after playout.
        self.expression_repairs_remaining: int | None = None
        #: The current beat's generation failed (its expression broke the speech protocol,
        #: or the turn's boundary caught an exception in it): what the voice delivered is
        #: what was heard, and the turn is settled as unheard.
        self.expression_failed = False
        self.expression_failed_beat: Beat | None = None
        #: The last beat whose finished turn the engine has settled.
        self._settled_beat: Beat | None = None
        #: The agreement the learner spoke over to a move made when their request was read:
        #: its end, when it arrives after their words, closes that turn only.
        self._cut: Beat | None = None
        #: What the generation being streamed decided once its header lines were read.
        self._turn: _Stream | None = None
        #: The last learner-answer beat whose passages and pictures went up before speech.
        self._prepared: Beat | None = None
        #: The board this session has drawn is for this many restarts of the lesson
        #: (``LessonEngine.board_epoch``): behind the engine, the board is cleared before
        #: anything else goes up (``_reset_board``), once.
        self._board_epoch = 0
        #: The greeting has been heard and its question asked: only then are the learner's
        #: words the lesson's to answer. Words over the greeting are dropped (2026-10-12).
        self.started = False
        #: Parts whose first point has already been given its pause.
        self._paused_for: set[str] = set()
        #: Development-only observation log; disabled unless the session enabled it.
        self._trace: DevTrace = getattr(state, "dev_trace", None) or DevTrace()
        #: How the task on the floor is listening (ADR-048), and the timer that asks it.
        self.listening = TaskListener()
        self._listen_timer: asyncio.Task[None] | None = None
        #: Listening that waits for the stimulus recording to be played first:
        #: ``(mode, task, item, phase)``, armed at ``media_ended``.
        self._listen_after_media: tuple[str, Task, int, str] | None = None
        #: Recordings the learner has played in this task; the stimulus is heard once.
        self._played: set[str] = set()
        #: A beat held back while a recording plays: the tutor does not speak over it.
        self._deferred: Beat | None = None
        #: The listener's clock is stopped for a recording, not for the pause button.
        self._listening_for_media = False
        #: Only the recap's time is left (``time_is_up``): a turn that leaves the learner
        #: the floor is followed by the recap instead of a wait.
        self._wrap_due = False
        #: The session's turn identity: a new turn for each learner turn accepted and each
        #: beat started. Work queued for a turn the session has moved past is dropped.
        self.turns = TurnClock()
        #: Tutor turns heard to their end: the generation boundary counts failures in a row
        #: between them.
        self.settled_turns = 0
        #: The quiet timer on an open question, the turn its line was said for (once per
        #: quiet period; -1 before any, as turn 0 is the greeting's question), and whether
        #: the learner's voice is on.
        self._presence_timer: asyncio.Task[None] | None = None
        self._presence_said = -1
        self._learner_voice = False
        #: The fidelity guard over the generation being streamed (``fidelity.TurnGuard``),
        #: held to the engine's inputs read once per generation; with none it reads nothing.
        self._guard = TurnGuard()
        #: The beat whose hand-over question the guard cut: the turn asked nothing, and once
        #: it is heard the ask repair asks again (``tutor_final``).
        self._handover_cut: Beat | None = None
        #: A figure the turn being spoken asked for (``[[figure: ...]]``, ``lesson.figure``):
        #: the beat that asked, what it said it would draw, and the private call writing it.
        self._figure: tuple[Beat, str, asyncio.Future[BoardItem | None]] | None = None
        #: The private call that writes a figure, for the generation being streamed: the
        #: lesson's own model on a private context (``livekit_session``); None draws none.
        self._figure_reader: Callable[[str], Awaitable[str]] | None = None
        #: Figures drawn on request so far: the next is ``fig<n+1>``.
        self._figures = 0
        #: The turn being streamed asked for a figure and ended on no question: it hands
        #: over nothing, and its question is put after the figure (``stream``).
        self._figure_holds_handover = False
        #: While a figure turn is spoken: the turn that asked for it and the beat the engine
        #: had next, which the lesson goes on with once the figure is heard.
        self._after_figure: tuple[Beat, Beat | None] | None = None
        #: An ask repair was begun and no turn has ended on its question since: a repair
        #: whose own question is cut is not repaired again.
        self._repaired = False
        #: The evidence reader's private calls, one per content learner turn, each started
        #: beside the turn's expression; their credits come onto the turn lane in turn
        #: order (``read_evidence``, REDESIGN 3.5).
        self.evidence = TurnOrdered(
            schedule=schedule, deliver=self._credit, name="evidence", session_id=session_id,
        )

    # -- voice ---------------------------------------------------------------

    def _voice(self, beat: Beat, verdict: str | None = None, proposed: str | None = None) -> None:
        """Speak ``beat`` in the tone code allows; a voice that has no tones ignores it."""
        tone = choose_tone(beat.kind, verdict, proposed)
        if tone != self.tone:
            log.info(
                "voice tone=%s beat=%s verdict=%s proposed=%s session=%s",
                tone,
                beat.kind,
                verdict,
                proposed,
                self.session_id,
            )
        self.tone = tone
        if self._set_tone is not None:
            try:
                self._set_tone(tone)
            except Exception as error:  # noqa: BLE001 - a tone never stops the lesson
                log.warning(
                    "voice tone %s not applied session=%s: %s", tone, self.session_id, error
                )

    # -- fixed text ----------------------------------------------------------

    def instructions(self) -> str:
        """The lesson's one system message, with THE DOCUMENT SAYS: the document's teaching
        text (``LessonEngine.document_blocks``), which a question of the learner's about
        the exam is answered from, and no card carries."""
        return agent_instructions(self.blueprint, self.learner_name, self.known,
                                  document=self.engine.document_blocks())

    def greeting(self) -> str:
        # The voice pauses before the question the greeting hands over on, as before
        # every hand-over question (user, 14 Oct 2026: "in the intro it doesn't take a
        # pause"). Inside a sentence only punctuation pauses, so the compiler writes the
        # opening question in short sentences.
        PAUSES.before(self.opener)
        self._brain(
            "opening_selected", variant=self.opening_selection.variant_id or None,
            approach=self.opening_selection.approach or None,
        )
        return self.opening_selection.utterance

    def farewell(self) -> str:
        return closing_line(self.blueprint, self.learner_name)

    # -- beats ---------------------------------------------------------------

    async def _draw(
        self, item: BoardItem, *, whole: bool = True, token: str = "", show: bool = False,
        case_top: float | None = None,
    ) -> bool:
        """Put ``item`` on the board. A list the tutor reveals itself (``whole=False``)
        goes up piece by piece: its bare id writes the title, ``[[id.n]]`` writes line n
        as the tutor says it, and the turn's end completes what was not reached. Code's
        own draws (the plan, owed notes, auto reveals) are whole. ``show``: it is put up
        before the words about it (``Beat.show_first``), its text written over
        ``canvas.showRevealMs``. ``case_top``: a question's line names where the case it
        asks on begins (``ContinuousBoard.write``)."""
        document = self.state.document
        reason = self._withheld_reason(" ".join(item.texts()), whole=True)
        if reason:
            # A key, a transcript or a model response stays the worker's until the
            # engine's reveal beat (ADR-048): nothing of it goes on the board before.
            self._brain("withheld", id=item.id, where="board", reason=reason)
            return False
        base, _dot, suffix = item.id.partition(".")
        part = item.piece_index(suffix) if suffix else None
        if part is None:
            base = item.id
        try:
            with shown_whole(SHOW_REVEAL_MS) if show else contextlib.nullcontext():
                if item.kind == "note":
                    ink: dict[str, Any] = {}
                    if item.id.startswith(ASK_TOKEN) or item.id.endswith("question"):
                        ink = {"color": QUESTION_INK, "flow": False}
                        if case_top is not None:
                            ink["case_top"] = case_top
                    elif item.id.startswith(ADHOC_ID):
                        ink = {"color": OWN_NOTE_INK}
                    await document.write(item.text, marks=_ink_marks(item), **ink)
                else:
                    if part is None and not whole and item.parts():
                        part = 0  # the title now; each line when the tutor reaches it
                    if part is not None:
                        self._partial[base] = item.model_copy(update={"id": base})
                        if part:
                            self._parts_drawn.setdefault(base, set()).add(part)
                    await document.diagram(
                        item.kind, marks=_ink_marks(item), part=part, **item.spec()
                    )
        except Exception as error:  # noqa: BLE001 - a note never stops the lesson
            log.warning("board item %s not drawn session=%s: %s", item.id, self.session_id, error)
            if part:
                self._parts_drawn.get(base, set()).discard(part)
            return False
        else:
            self.engine.passage_delivered(item)
            self._brain(
                "draw",
                id=item.id,
                token=token or None,
                **board_source_fields(),
                kind=item.kind,
                part=part,
                whole=whole,
                shown=show or None,
                text=getattr(item, "text", "") or getattr(item, "title", "") or None,
            )
            if base in self._tallied:
                return True  # one list, however many pieces it went up in
            self._tallied.add(base)
            record_board(self._trace, item)
            self._board_tally["writes"] += 1
            if item.id.startswith(ADHOC_ID):
                self._board_tally["own"] += 1
            elif item.id.startswith(ASK_TOKEN):
                self._board_tally["questions"] += 1
            return True

    async def _complete_lists(self) -> None:
        """A list the tutor opened line by line and did not finish stays as it was said:
        code completes nothing after speech and says nothing for it (user decision, 14 Oct
        2026). The rows not reached are logged here; the step's next card lists them as
        still to write."""
        for base, item in self._partial.items():
            drawn = self._parts_drawn.pop(base, set())
            missing = [n for n in range(1, item.pieces() + 1) if n not in drawn]
            if missing:
                self._brain("list_left", id=base, lines=missing, reason="not said")
        self._partial = {}

    async def _follow_cursor(self) -> None:
        """Move LESSON_CURSOR to where the lesson is, completing what lies between."""
        lifecycle = self.state.lifecycle
        order = [step.step_id for unit in self.state.plan.units for step in unit.steps]
        current = self.engine.target
        if self.engine.stage in ("recap", "done"):
            target_index = len(order)  # complete everything
        elif current is None:
            return
        else:
            target = f"{current.id}-{self.engine.cursor_step()}"
            if target not in order:
                return
            target_index = order.index(target)
        # Forward only, and only to a step the plan has: the cursor never rewinds or overruns.
        while (
            lifecycle.current_step is not None
            and order.index(lifecycle.current.step_id) < target_index
        ):
            if not await lifecycle.complete_current_step():
                break

    async def begin(self, beat: Beat | None) -> None:
        """Start ``beat``: board heading and code-owned notes first, then the model turn.
        A task's asset comes first (owner, 12 Nov 2026; TCY #19): its heading, then its
        stimulus (the picture drawn, the recording's play button offered), then the
        instruction and what code writes under it (the task's board jot, the worked
        example's model answer), then the tutor speaks; while a recording plays the beat
        waits for its end. Any other beat puts its notes up, then its media. The turn's
        first audio waits for a picture to be on the learner's screen (``media_hold``)."""
        if beat is None:
            return
        if getattr(self.state, "ending", False):
            # The session is closing (``session_end.SessionEnding``): no new beat starts,
            # and nothing more goes on the board.
            self._brain("beat_dropped", kind=beat.kind, reason="the lesson is ending")
            return
        if getattr(self.state, "media_playing", None):
            self._deferred = beat
            self._brain("beat_deferred", kind=beat.kind, reason="a recording is playing")
            return
        if beat.kind == GOODBYE:
            # The lesson is over with no turn of its own (a stop during the wrap-up): the
            # session says the goodbye.
            self._complete()
            return
        if beat.script:
            await self._play_script(beat)
            return
        # A beat the tutor starts is a turn of its own: work queued for the turn before it
        # is stale from here, and a failure while it starts belongs to it.
        turn = self.turns.mint()
        try:
            self._cancel_presence()
            self._stop_listening()
            beat = self.engine.in_language(beat)
            self.current = beat
            self._verdict = None
            self._intent = None
            self._turn_text = ""
            self._asked_this_turn = False
            self._media_wanted = ()
            record_beat(self._trace, beat, self.blueprint)
            if beat.fresh_board or self._board_owed:
                await self._reset_board(beat)
            await self._follow_cursor()
            await self._complete_lists()
            if beat.target_id and beat.heading:
                await self._head(beat.target_id, beat.heading)
            elif beat.heading:
                await self.state.document.heading(beat.heading)
            if beat.task is not None:
                # The asset first, then the instruction and the question under it.
                self._media_wanted = await self._show_media()
                for item in beat.auto_reveal:
                    await self._draw(item, show=beat.show_first)
            else:
                for item in beat.auto_reveal:
                    await self._draw(item, show=beat.show_first)
                self._media_wanted = await self._show_media()
            self._prepared = beat  # what it works with is up: ``prepare_turn`` has nothing more
            log.info(
                "lesson beat kind=%s segment=%s board=%s session=%s",
                beat.kind,
                beat.target_id,
                [i.id for i in beat.board],
                self.session_id,
            )
            self._voice(beat)
            self._brain(
                "begin",
                kind=beat.kind,
                target=beat.target_id,
                tone=self.tone,
                waits=beat.waits,
                heading=beat.heading or None,
                auto_reveal=[item.id for item in beat.auto_reveal] or None,
                task=beat.task.id if beat.task is not None else None,
                phase=beat.task_phase or None,
                listen=beat.listen_mode or None,
            )
            if beat.listen_mode == LISTEN_PREPARE and not beat.card.strip():
                # A silent window has nothing to say first: it starts now.
                self._arm_listening(beat.listen_mode, beat.task, beat.task_item, beat.task_phase)
                return
            await self._start_reply(beat.card)
        except Exception as error:
            # The beat's speech never began: the turn's boundary marks it failed and says
            # the recovery, in this beat's own turn.
            failed = beat if self.current is beat else None
            if not self._generation_failed("begin", error, turn, failed):
                raise

    def play_script(self, beat: Beat) -> None:
        """A scripted beat the private assessment chose (``response.accept_assessment``):
        it is said once the generation that read it has stepped aside, unless a newer turn
        came first (the latest request wins). It answers the learner, so a failure before
        the words are said is recovered aloud."""
        self.queue(self.begin(beat), what="replay", speaks=True, answered=True)

    def queue(
        self, work: Awaitable[Any], *, what: str, turn: int | None = None, speaks: bool = False,
        answered: bool = False,
    ) -> None:
        """Lesson work on the session's turn lane for ``turn`` (the current one by default):
        when it comes up after a newer turn was accepted it is dropped unrun and logged
        (``stale_dropped``). ``speaks``: the work starts the session's next generation, so a
        failure in it is recovered aloud (``speaking``, with ``answered``); any other failure
        is bookkeeping, logged by the lane."""
        turn = self.turns.current if turn is None else turn
        self._schedule(self._for_turn(turn, work, what, speaks, answered))

    async def _for_turn(
        self, turn: int, work: Awaitable[Any], what: str, speaks: bool = False,
        answered: bool = False,
    ) -> None:
        if self.turns.stale(turn):
            close = getattr(work, "close", None)
            if callable(close):
                close()
            self._brain("stale_dropped", what=what, queued_for=turn, current=self.turns.current)
            return
        if speaks:
            await self._speaks(work, what, turn, answered)
        else:
            await work

    def speaking(
        self, work: Awaitable[Any], *, what: str, answered: bool = False,
    ) -> Coroutine[Any, Any, None]:
        """``work`` as lesson work that starts the session's next generation: the end of a
        tutor turn, a typed turn, the attempt a task gathered, the recap at the safety stop.
        A failure in it before it made a beat of its own current would leave the learner in
        silence, so it goes to the turn's boundary for the turn current now
        (``GenerationBoundary.lost``), which recovers it aloud and marks no beat; a failure
        once its beat is current is that beat's own (``begin``, ``_finish_attempt``).
        ``answered``: the work answered the learner (``LOST_THREAD_LINE``), rather than
        carrying the tutor's own next beat (``THINKING_LINE`` and the lesson again). It is
        scheduled as it is, never dropped as stale."""
        return self._speaks(work, what, self.turns.current, answered)

    async def _speaks(
        self, work: Awaitable[Any], what: str, turn: int, answered: bool,
    ) -> None:
        try:
            await work
        except Exception as error:
            boundary = getattr(self.state, "boundary", None)
            if boundary is None:
                raise
            boundary.lost(what, error, turn=turn, answered=answered)

    def _generation_failed(
        self, where: str, error: Exception, turn: int, failed: Beat | None,
        *, answered: bool | None = None,
    ) -> bool:
        """A generation could not be started once ``failed`` was made current (None when no
        beat of it was): the turn's boundary marks that beat failed, its speech never having
        begun, and recovers aloud in ``turn``. False when the session has no boundary, and
        the caller raises."""
        boundary = getattr(self.state, "boundary", None)
        if boundary is None:
            return False
        boundary.crashed(where, error, turn=turn, failed=failed, answered=answered)
        return True

    def _bookkeeping_failed(self, what: str, error: Exception) -> None:
        """Bookkeeping around a turn (a publish to the board or the cursor, a log, the
        lesson's memory) failed: logged with its traceback (``lane_failed``), never handed to
        the turn's boundary, so it never fails a turn that was heard."""
        log.error(
            "turn bookkeeping failed what=%s session=%s: %s", what, self.session_id,
            type(error).__name__, exc_info=(type(error), error, error.__traceback__),
        )
        self._brain(
            "lane_failed", lane="turn", what=what, error=type(error).__name__,
            detail=str(error) or None,
        )

    def _quietly(self, what: str, call: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        try:
            call(*args, **kwargs)
        except Exception as error:  # noqa: BLE001 - bookkeeping never fails the turn
            self._bookkeeping_failed(what, error)

    async def _quietly_await(self, what: str, work: Awaitable[Any]) -> None:
        try:
            await work
        except Exception as error:  # noqa: BLE001 - bookkeeping never fails the turn
            self._bookkeeping_failed(what, error)

    async def _play_script(self, beat: Beat) -> None:
        """The tutor's last words once more, as they were ("say that again"): said through
        the session's scripted path, the greeting's, so there is no model call and their
        end is no teaching turn (``tutor_final`` is not called for it). Nothing is drawn,
        and the beat on the floor, the floor and the engine's state are left as they are.
        Inside a task the task's listening comes back once the words are over, unless the
        learner spoke over them: their words are then the turn. Otherwise the floor's quiet
        timer starts again."""
        self._stop_listening()
        self._cancel_presence()
        spoken = self._say_scripted is not None and not getattr(self.state, "paused", False)
        self._brain(
            "scripted", kind=beat.kind, chars=len(beat.script), spoken=spoken,
            floor_open=self.engine.floor_open, listen=beat.listen_mode or None,
        )
        if not spoken:
            return

        def done(cut: bool = False) -> None:
            if cut or self.engine.last_beat is not beat:
                return  # the learner spoke: their turn decides what comes next
            if beat.listen_mode in TASK_LISTEN_MODES:
                self._arm_listening(beat.listen_mode, beat.task, beat.task_item, beat.task_phase)
            else:
                self._arm_presence()

        try:
            await self._say_scripted(beat.script, done=done)
        except Exception as error:  # noqa: BLE001 - a replay never stops the lesson
            log.warning("scripted words not spoken session=%s: %s", self.session_id, error)
        self._persist()

    def _brain(self, event: str, **fields: Any) -> None:
        """One brain log line from the live session, the session and beat number first."""
        brain(event, session=self.session_id, turn=self.engine.turn_no, **fields)

    async def _head(self, segment_id: str, title: str) -> None:
        """A segment's heading, once, before its first note."""
        if segment_id in self._headed:
            return
        self.state.document.start_step(segment_id)
        await self.state.document.heading(title)
        self._headed.add(segment_id)

    def lesson_media(self) -> tuple[Media, ...]:
        """The recordings and images the learner's screen should offer now: the step's,
        and the stimulus of the task on the floor (its own media and the current item's)."""
        found: dict[str, Media] = {item.id: item for item in self.engine.step_media()}
        beat = self.current
        task = beat.task if beat is not None else None
        if task is not None:
            known = self.blueprint.media_by_id()
            ids = list(task.stimulus.media)
            if 0 <= beat.task_item < len(task.items):
                ids.extend(task.items[beat.task_item].media)
            for media_id in ids:
                if media_id in known and media_id not in found:
                    found[media_id] = known[media_id]
        return tuple(found.values())

    def offered_recordings(self) -> set[str]:
        """The asset ids the learner may play right now."""
        return {item.asset_id for item in self.lesson_media() if item.kind == "audio"}

    def _taught_next(self, beat: Beat) -> tuple[Media, ...]:
        """The recordings and images of the step a turn that answers the learner teaches in
        the same breath: the selected action goes on with ``beat.then`` (an advance, a
        completion, a correction, an acknowledgement, the opening or a reply that leads into
        the next move). Nothing for a rephrase, a clarification, a move the learner asked
        for, or a task put next instead of taught."""
        then = beat.then
        if then is None or then.task_next:
            return ()
        decision = beat.decision
        if decision is not None:
            assessment = beat.assessment
            steering = assessment is not None and self.engine.steers(
                assessment.intent, assessment.navigation_target,
            )
            if steering or decision.action not in ("advance", "complete", "correct",
                                                   "acknowledge"):
                return ()
            return then.media
        # A turn no private assessment selected (the opening answer, an ungraded answer,
        # a reply) goes on with ``then`` in the same breath.
        return then.media if beat.kind in ("place", "reply", "ack") else ()

    async def prepare_turn(self, beat: Beat | None) -> None:
        """A turn that answers the learner can teach the next step in the same breath, and
        no ``begin`` runs for it: what that step works with goes up before the turn is
        spoken. What code shows first is drawn (``Beat.auto_reveal``) and the step's
        pictures and recordings are on the screen, so the tutor never points at a picture
        that is not there yet; its examples and cases in words, and the document's pictures
        it talks through as examples, wait for the lines that point to them
        (``Beat.examples``, ``Beat.cases``, ``Beat.pictures``). Once per beat; a beat code
        started had all of this from ``begin``."""
        if beat is None or beat is self._prepared:
            return
        self._prepared = beat
        for item in beat.auto_reveal:
            await self._draw(item, show=beat.show_first)
        self._media_wanted = await self._show_media(extra=(*beat.media, *self._taught_next(beat)))

    async def _show_media(self, extra: tuple[Media, ...] = ()) -> tuple[str, ...]:
        """What the step the lesson is on works with reaches the learner: an image goes on
        the board once, and the screen offers a play button for each of its recordings.
        A task's stimulus goes up the same way, before its present card is spoken; what a
        recording says or an image shows is never put up or described by code. ``extra``
        is the media of a step a turn is about to teach before the lesson reaches it. A
        picture the turn talks through as an example waits for the line that points to it
        (``Beat.pictures``). Returns the asset ids of the pictures the step shows, for
        ``media_hold``."""
        found = {item.id: item for item in (*self.lesson_media(), *extra)}
        waiting = self._pictures_waiting()
        media = [item for item in found.values() if item.asset_id and item.id not in waiting]
        pictures = [item for item in media if item.kind == "image"]
        await self._draw_images(pictures)
        recordings = [item for item in media if item.kind == "audio"]
        shown = tuple(item.id for item in recordings)
        if shown != self._media_shown:
            await self._offer_recordings(recordings, shown)
        return tuple(item.asset_id for item in pictures)

    def _pictures_waiting(self) -> set[str]:
        """The images of the pictures offered for a token and not pointed to yet, by the
        turn being spoken and by the beat the lesson has gone on to (``engine.last_beat``):
        they go up with the line that points to them, never before. A turn that ends shows
        the media of the step the lesson is on, the next beat's (``step_media``), before
        that beat is current: live, 5 Nov 2026, session c1011c5e (ledger 19.0), M1, t3c2's
        example, went up as the ack turn before it ended, and the tutor pointed to it 80
        seconds later, when lists had pushed it off the screen."""
        following = getattr(self.engine, "last_beat", None)
        beats = {id(beat): beat for beat in (self.current, following) if beat is not None}
        return {
            item.id for beat in beats.values() for key, media in beat.pictures
            if key not in self.engine.revealed for item in media
        }

    async def _offer_recordings(self, recordings: list[Media], shown: tuple[str, ...]) -> None:
        """The screen offers a play button for each recording of the step, and no other."""
        self._media_shown = shown
        self._brain(
            "media",
            recordings=shown or "none",
            images=sorted(self._images_drawn) or "none",
            step=self.engine.cursor_step(),
        )
        publisher = self.state.publisher
        publisher.step_media = [
            {
                "id": item.id,
                "assetId": item.asset_id,
                "kind": item.kind,
                "title": item.title or "Recording",
                "mimeType": item.mime_type or DEFAULT_AUDIO_MIME,
            }
            for item in recordings
        ] or None
        cursor = self.state.lifecycle.current
        await publisher.publish_lesson_cursor(
            unit_id=cursor.unit_id, step_id=cursor.step_id, checkpoint=cursor.checkpoint
        )

    async def _draw_images(self, pictures: list[Media]) -> None:
        """Put each picture on the board once, as the document has it: nothing is written
        over it, so no name the document does not print appears ("Image 3"); its name is
        its alt text. When it went up is kept, so the turn that shows it can wait for the
        browser to have it on screen."""
        for item in pictures:
            if item.id in self._images_drawn or not item.asset_id:
                continue
            self._images_drawn.add(item.id)
            # Before the draw: the board's save comes after the publish, and the browser's
            # receipt can arrive before it does.
            self._media_drawn_at[item.asset_id] = time.monotonic()
            try:
                await self.state.document.diagram(
                    "image", title="", asset_id=item.asset_id, alt=item.title or "Lesson image"
                )
            except Exception as error:  # noqa: BLE001 - a picture never stops the lesson
                self._media_drawn_at.pop(item.asset_id, None)
                log.warning(
                    "lesson image %s not drawn session=%s: %s", item.id, self.session_id, error
                )
                continue
            self._brain(
                "media", what="drawn", asset=item.asset_id, id=item.id,
                step=self.engine.cursor_step(),
            )

    def media_ready(self, asset_id: str, *, ok: bool = True) -> None:
        """The browser's receipt for a picture: ``media_ready`` once its bitmap is decoded
        and on the learner's screen (``ok``), ``media_error`` when it could not be shown.
        Either ends the wait of the turn that shows it. The session's data handler calls
        this the moment the receipt arrives, never behind the lesson's queue, where a turn
        waiting for it would be waiting behind itself."""
        if asset_id not in self._picture_assets or asset_id in self._media_receipts:
            return
        now = time.monotonic()
        self._media_receipts[asset_id] = (ok, now)
        drawn_at = self._media_drawn_at.get(asset_id)
        self._brain(
            "media", what="ready" if ok else "error", asset=asset_id,
            after_ms=round((now - drawn_at) * 1000) if drawn_at is not None else None,
        )
        changed, self._media_changed = self._media_changed, asyncio.Event()
        changed.set()

    async def media_hold(self) -> None:
        """Called by the voice before the first audio of a turn: the pictures the turn
        shows (its step's, its task's, the next step's it goes on to) are on the learner's
        screen first. It waits for each one's receipt, at most ``readyWaitMs`` after the
        picture went up, a physical limit: the bytes have to arrive. The model's generation
        is never held, only the first sound, so a picture already confirmed costs nothing.
        A picture up longer than that, or one this worker never drew (a restored board),
        holds nothing; nor does any picture once the turn's first audio has gone."""
        wanted = [asset for asset in self._media_wanted if asset in self._media_drawn_at]
        self._media_wanted = ()
        if not wanted:
            return
        started = time.monotonic()

        def waiting() -> list[str]:
            now = time.monotonic()
            return [
                asset for asset in wanted
                if asset not in self._media_receipts
                and self._media_drawn_at[asset] + READY_WAIT_S > now
            ]

        while pending := waiting():
            changed = self._media_changed
            deadline = min(self._media_drawn_at[asset] for asset in pending) + READY_WAIT_S
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(changed.wait(), timeout=deadline - time.monotonic())
        spoken = time.monotonic()
        for asset in wanted:
            if asset in self._media_logged:
                continue
            self._media_logged.add(asset)
            ok, at = self._media_receipts.get(asset, (None, None))
            self._brain(
                "media", what="shown", asset=asset,
                before_speech=ok is True,
                waited_ms=round((spoken - started) * 1000),
                receipt={True: "ready", False: "error"}.get(ok, "none"),
                lead_ms=round((spoken - at) * 1000) if at is not None else None,
                step=self.engine.cursor_step(),
            )

    async def show_again(self) -> None:
        """The learner's browser came back without its play buttons: offer the current
        step's recordings again."""
        self._media_shown = (_NOT_SHOWN,)
        await self._show_media()

    async def write_title(self) -> None:
        """The pen moves as the greeting starts: the lesson's title goes up as the board's
        first heading, so the board is never blank while the tutor says hello."""
        if not self.blueprint.title.strip():
            return
        self.state.document.start_step("opening")
        await self.state.document.heading(self.blueprint.title)

    async def start(self) -> None:
        """The greeting has been heard and it ended on a question about the learner: the
        lesson begins from their answer."""
        if self.started:
            return
        self.engine.open_with(
            self.opener, greeting=self.opening_selection.introduction,
        )
        self.started = True
        self._persist()
        # The lesson waits for the learner's answer, however long: a tutor who starts
        # teaching into silence is talking to an empty chair (user decision, 8 Oct 2026).
        # The greeting's question is open like any other: after a quiet period the tutor
        # says once that it is listening.
        self._arm_presence()

    # -- the clock -----------------------------------------------------------------

    def align_clock(self, seconds_left: float) -> None:
        """The session's deadline is known: the lesson's clock counts down to it."""
        self.engine.align_clock(seconds_left)

    async def time_is_up(self) -> None:
        """Only the recap's time is left before the session's deadline. A lesson waiting
        on the learner goes to its recap now; a turn being spoken, an answer on its way
        or a task attempt reaches it when that turn ends (``tutor_final``, and the
        engine's own clock for every move it makes from here)."""
        engine = self.engine
        if not self.started or engine.stage in ("recap", "done"):
            return
        self._wrap_due = True
        settled = self.current is None or self._settled_beat is self.current
        waiting = (
            settled and engine.floor_open and not self.listening.armed
            and not getattr(self.state, "paused", False)
        )
        self._brain(
            "time_is_up", stage=engine.stage, floor_open=engine.floor_open,
            listening=self.listening.mode or None, recap_now=waiting,
        )
        if waiting:
            await self.begin(engine.wrap_up())

    @property
    def _board_owed(self) -> bool:
        """The learner asked to start again and the board has not been cleared for it."""
        return self._board_epoch < int(getattr(self.engine, "board_epoch", 0))

    async def _reset_board(self, beat: Beat | None = None) -> None:
        """The learner asked for the lesson again from its first step: before that step's
        heading goes up, in the same turn, the board is cleared and everything this session
        drew or offered starts over with it (the headings, the pictures, the recordings on
        the screen, a list left part-written, what went up for a turn), and the lesson
        cursor goes back to the first step, LESSON_CURSOR saying so (``lifecycle.restart``:
        the one rewind there is; a barge-in never rewinds it). Once per restart
        (``LessonEngine.board_epoch``): a board already cleared for it is left alone, and a
        checkpoint taken between the request and the clear clears exactly once."""
        epoch = int(getattr(self.engine, "board_epoch", 0))
        if self._board_epoch >= epoch:
            return
        self._headed.clear()
        self._images_drawn.clear()
        # A picture drawn again waits for its own receipt, never the cleared board's.
        self._media_drawn_at.clear()
        self._media_receipts.clear()
        self._media_logged.clear()
        self._media_wanted = ()
        self._media_shown = (_NOT_SHOWN,)
        self._partial = {}
        self._parts_drawn = {}
        self._tallied.clear()
        self._paused_for.clear()
        self._played.clear()
        # What went up for a turn is gone with the board; the beat starting now puts up
        # its own (``begin``, ``_stage_moved``).
        self._prepared = beat
        publisher = getattr(self.state, "publisher", None)
        if publisher is not None:
            publisher.step_media = None  # the old step's recordings go with its board
        try:
            await self.state.document.clear()
            restart = getattr(self.state.lifecycle, "restart", None)
            if callable(restart):
                await restart()
        except Exception as error:  # noqa: BLE001 - the board never stops the lesson
            log.warning("board not reset session=%s: %s", self.session_id, error)
        self._board_epoch = epoch
        self._brain(
            "board_reset", epoch=epoch, beat=beat.kind if beat is not None else None,
            target=beat.target_id if beat is not None else None,
        )

    # -- live events -----------------------------------------------------------

    def board_token(self, token: str) -> Awaitable[None]:
        """Capture the beat when a caption marker is reached, before queued drawing.

        Delivery receipts mutate evidence synchronously at this point. A later board
        task must not attribute a receipt to whichever question is current by then.
        """
        beat = self.current
        name, _colon, value = token.strip().partition(":")
        name = name.strip().lower()
        handled = False
        if (
            beat is not None and not beat.waits and self.engine.stage in ("recap", "done")
            and (name == FOLLOWUP_TOKEN or is_ask_token(token))
        ):
            # Measured, never acted on: the lesson is ending, and the tutor reached a
            # question of its own anyway (a turn that puts the end offer waits for it).
            self._brain(
                "asked_after_stop", token=name, beat=beat.kind, stage=self.engine.stage,
            )
        if beat is not None and name in (SUPPORT_TOKEN, ANSWER_TOKEN):
            decision = beat.decision
            if decision is not None and decision.action in ("complete", "correct"):
                self.engine.feedback_delivered(
                    beat, assistance=True,
                    answer=name == ANSWER_TOKEN and decision.action == "correct",
                )
                self._persist()
            handled = True
        elif beat is not None and name == FOLLOWUP_TOKEN:
            self.engine.followup_delivered(beat, value.strip())
            self._persist()
            handled = True
        elif beat is not None and name == TAUGHT_TOKEN:
            # The turn's spoken text reaches the engine without its markers, so a part
            # taught early is recorded the moment its marker is heard.
            self.engine.taught_delivered(value)
            handled = True
        return self._board_token(token, beat=beat, handled=handled)

    async def _board_token(self, token: str, *, beat: Beat | None, handled: bool) -> None:
        if handled:
            return
        if self.current is not beat:
            # Heard on a beat the lesson has since left: its queued ink is not drawn.
            self._brain(
                "board_dropped", token=token.strip(), reason="beat changed",
                source_id=board_source_fields().get("source_id"),
            )
            return
        if self.current is None:
            return
        turn = self._turn
        if turn is not None and turn.steering:
            # A turn that agrees to a move writes nothing: the board is the destination's.
            self._brain("board_withheld", token=token.strip(), reason="the turn agrees to a move")
            return
        source_token = token.strip()
        lowered = token.strip().lower()
        if is_ask_token(token):
            await self._draw_asked(token)
            return
        if lowered.startswith(ASKED_TOKEN + ":"):
            # The learner's question is never written on the board (the mark is retired):
            # a stray one draws nothing, and the answer's own note is what goes up.
            self._brain("board_withheld", token=source_token, reason="their question")
            return
        if lowered.startswith(EXAMPLE_TOKEN + ":"):
            # An example of the tutor's own is a note of its own, in its ink: put up before
            # the words about it, once the words before it are heard (``shows_first``).
            token = f"{ADHOC_PREFIX}{token.strip().partition(':')[2].strip()}"
            lowered = token.lower()
        if lowered.startswith((TAUGHT_TOKEN, NEED_TOKEN)):
            return  # read by the engine when the turn ends; never drawn
        if lowered.startswith(f"{FIGURE_MARK}:"):
            # Read as the turn was generated (``_figure_from``) and drawn in the turn after:
            # the mark itself writes nothing.
            return
        if lowered.startswith(f"{RING_MARK}:"):
            await self._ring(token.strip()[len(RING_MARK) + 1 :])
            return
        for tool in MARK_TOOLS:
            if lowered.startswith(f"{tool}:"):
                # The tutor's pen on words already on the board, as it says them.
                phrase = token.strip()[len(tool) + 1 :]
                placed = await self.state.document.mark(tool, phrase)
                if placed:
                    self._board_tally["marks"] += 1
                else:
                    log.info("board mark not placed token=%s session=%s", token, self.session_id)
                self._brain("pen", tool=tool, phrase=phrase, placed=placed)
                return
        if any(case.id == token.strip() for case in self.current.cases):
            # The line that leads to the case comes right before its question: what the turn
            # taught and never wrote goes up first, so nothing stands between the two.
            await self._put_owed_board(why="case")
        pictures = self.engine.picture_pointed(self.current, token)
        if pictures:
            # A picture the turn talks through goes up as the line that points to it is
            # heard, under its own part's heading.
            try:
                async with self._together():
                    owner = self.engine.target_of_board(source_token)
                    if owner is not None:
                        await self._head(owner.id, title_of(owner))
                    await self._draw_images(list(pictures))
            except Exception as error:  # noqa: BLE001 - a picture never stops the lesson
                log.warning("board picture not drawn session=%s: %s", self.session_id, error)
            return
        before = set(self.engine.revealed)
        item = self.engine.reveal(self.current, token)
        if item is None:
            log.info("board token ignored token=%s session=%s", token, self.session_id)
            return
        # A turn that answers the learner may carry on into the next segment: its first note
        # arrives mid-turn, and its heading goes up with it, in one batch.
        added = set(self.engine.revealed) - before
        try:
            async with self._together():
                owner = self.engine.target_of_board(item.id.partition(".")[0])
                if owner is not None:
                    await self._head(owner.id, title_of(owner))
                # A note said in passing goes up whole, every line with its one token.
                whole = item.id in self.current.whole
                drawn = await self._draw(item, whole=whole, token=source_token)
        except Exception as error:  # noqa: BLE001 - a failed heading is retryable too
            log.warning("board heading not drawn session=%s: %s", self.session_id, error)
            drawn = False
        if not drawn:
            # Reveal markers become committed writing only after the board accepted
            # them. Failed transport or checkpoint work must not hide an unwritten piece.
            self.engine.revealed.difference_update(added)
            if hasattr(self.engine, "_turn_reveals"):
                self.engine._turn_reveals = max(0, self.engine._turn_reveals - 1)
            if item.id.startswith(ADHOC_ID) and getattr(self.engine, "_adhoc_texts", []):
                if self.engine._adhoc_texts[-1] == item.text:
                    self.engine._adhoc_texts.pop()

    async def _ring(self, name: str) -> None:
        """``[[ring: name]]``: the tutor's pen rings a feature inside a chart picture on the
        board, as it says why that feature matters. The name is one the card listed for a
        chart up now (``ChartLayout.feature``); the latest drawn picture that has a feature
        of that name is ringed (``ContinuousBoard.ring``). A name no chart on the board has,
        or a chart that is not up, draws nothing and is logged."""
        name = " ".join(name.split())
        board = self.state.document
        charts = {
            item.asset_id: item.chart for item in self.blueprint.media
            if item.kind == "image" and item.asset_id and item.chart is not None
        }
        up = [asset_id for asset_id in board.pictures_up() if asset_id in charts]
        placed, reason = False, "no chart picture is on the board"
        for asset_id in up:
            chart = charts[asset_id]
            feature = chart.feature(name)
            if feature is None:
                reason = "no chart on the board has a feature of that name"
                continue
            placed = await board.ring(
                asset_id, feature.box, (chart.width, chart.height), name=feature.name
            )
            reason = None if placed else "the picture is not up"
            break
        if placed:
            self._board_tally["marks"] += 1
        else:
            log.info("board ring not placed name=%s reason=%s session=%s",
                     name, reason, self.session_id)
        self._brain("pen", tool=RING_MARK, phrase=name, placed=placed, reason=reason)

    def _intent_header(self) -> str:
        """The INTENT line as the engine reads it back: the intent, and the part a goto named."""
        target = f" {self._intent_target}" if self._intent_target else ""
        return f"{INTENT_PREFIX} {self._intent}{target}\n"

    def _part(self) -> str:
        target = self.engine.target
        return title_of(target) if target is not None else ""

    def remember_file(self, asset_id: str, *, kind: str, asked: str, about: str) -> None:
        """The learner shared a file: it stays with the tutor for the rest of the lesson."""
        self.memory.share(asset_id, kind=kind, asked=asked, about=about, during=self._part())
        self._persist()

    def describe_file(self, asset_id: str, about: str) -> None:
        self.memory.describe(asset_id, about)
        self._persist()

    def _learner_turn_starts(self) -> None:
        self.turns.mint()
        self._cancel_presence()
        self._after_figure = None
        if self._figure is not None:
            self._drop_figure("their turn came first")

    def _before_learner_turn(self) -> tuple[str, str, Beat | None]:
        """What a learner's turn reads before the engine moves: the part the lesson is in,
        the question on the floor, and a turn still being spoken when their words land (if
        they take a move it agreed to, its end belongs to it, not to the turn that answers
        them)."""
        engine = self.engine
        asked = engine.listening_question if engine.floor_open else ""
        speaking = self.current if (
            self.current is not None and self.current is not self._settled_beat
            and self.current.card
        ) else None
        return self._part(), asked, speaking

    def user_turn(
        self, text: str, *, spoken: bool = True, attempt: str = "", item: int | None = None
    ) -> str | None:
        """The card for the generation that answers the learner's turn. ``spoken`` is False
        for a tap that stands for words ("I'm confused"): no learner turn is in the
        conversation for it. ``attempt`` names the engine call a finished task attempt
        goes to (``on_performance``, ``on_item_answer``); a typed line while the task
        waits for one is that attempt. ``None`` when the engine had no turn for it (a
        stale item callback): nothing is generated or spoken, and nothing moves.

        The learner's turn starts before their words are read: work queued for an earlier
        turn is stale from then, and a failure while their turn is read belongs to their
        turn, not the one before. A finished attempt is a turn only once the engine takes
        it; until then nothing is minted, so an old item callback leaves the work queued for
        the turn on the floor, and the quiet timer on it, as they were."""
        engine = self.engine
        # Words said to the open question before anything of the tutor's that answered
        # them was heard are read with that answer (``LessonEngine._on_learner``,
        # ``answer.OpenAnswer``): one exchange with it, not a second one.
        joins_answer = bool(getattr(engine, "answer_continues", False))
        taken: Beat | None = None
        if attempt:
            reads = self._before_learner_turn()
            try:
                taken = self._engine_call(attempt, text, item=item)
            except Exception:
                self._learner_turn_starts()  # the failure is their turn's
                raise
            if taken is None:
                return None
            self._learner_turn_starts()
        else:
            self._learner_turn_starts()
            if self.listening.typed(text) == ENDED_TYPED:
                # The task's response came from the chat input, as the beat asked.
                self._brain("typed_taken", chars=len(text), elapsed=self.listening.elapsed())
                self._stop_listening()
                attempt = "on_performance"
            reads = self._before_learner_turn()
        during, asked, speaking = reads
        if speaking is not None and self._audible.strip():
            # Their words landed while that turn was still being spoken: what they heard
            # of it is where the turn that answers them carries its move on from.
            spoken_over = getattr(engine, "spoken_over", None)
            if callable(spoken_over):
                spoken_over(speaking, self._audible)
        self._repaired = False
        self.expression_repairs_remaining = None
        self.expression_failed = False
        self.expression_failed_beat = None
        previous = self._answering
        if previous is not None and joins_answer:
            # The answer nothing of the tutor's has answered yet (its feedback spoken over
            # or never begun), and their words now: one exchange, closed by the turn that
            # answers both.
            said, was_asked, was_spoken = previous
            self._answering = (f"{said} {text}".strip(), was_asked, was_spoken)
        else:
            if previous is not None:
                # The turn that was answering them never finished: their words are kept.
                said, was_asked, was_spoken = previous
                self.memory.exchange(
                    during=during, asked=was_asked, said=said, verdict=None, reply="",
                    spoken=was_spoken, target=engine.target.id if engine.target else "",
                    intent=engine.pending_intent,
                )
            self._answering = (text, asked, spoken)
        self._brain(
            "learner_turn",
            spoken=spoken,
            chars=len(text),
            paused=bool(getattr(self.state, "paused", False)),
            attempt=attempt or None,
            item=item,
        )
        if taken is not None:
            beat = taken
        elif attempt:
            beat = self._engine_call(attempt, text, item=item)
            if beat is None:
                self._answering = None
                return None
        else:
            beat = self.engine.on_learner(text)
        if getattr(engine, "moved_unspoken", None) is beat and beat is not None:
            # A move made when the request was read, its agreement spoken over by these
            # words: the destination's heading, board and media go up as its card is
            # generated, and the agreement's end, when it comes, closes that turn only.
            engine.moved_unspoken = None
            self._cut = speaking
            self._prepared = beat
            self.queue(self._stage_moved(beat), what="stage_moved")
        # The voice and the session follow the language the lesson is now in.
        self.state.speak_in(engine.locale)
        self.current = beat
        self._verdict = None
        self._intent = None
        # A new turn: what it shows is put up by ``prepare_turn``; an earlier picture
        # never holds it.
        self._media_wanted = ()
        record_beat(self._trace, beat, self.blueprint)
        self._voice(beat)  # the default now; the turn's own headers refine it before speech
        return beat.card

    async def _stage_moved(self, beat: Beat) -> None:
        """The destination of a move whose agreement was spoken over: what ``begin`` puts
        up before a turn (the heading, the code-owned board, the media), while the session
        generates its card for the learner's turn. A move to the lesson's start clears the
        board first (``_reset_board``)."""
        try:
            self._stop_listening()
            if beat.fresh_board or self._board_owed:
                await self._reset_board(beat)
            await self._follow_cursor()
            await self._complete_lists()
            if beat.target_id and beat.heading:
                await self._head(beat.target_id, beat.heading)
            elif beat.heading:
                await self.state.document.heading(beat.heading)
            for item in beat.auto_reveal:
                await self._draw(item)
            await self._show_media()
        except Exception as error:  # noqa: BLE001 - the board never stops the lesson
            log.warning("moved beat not staged session=%s: %s", self.session_id, error)
        self._brain(
            "begin", kind=beat.kind, target=beat.target_id, moved_unspoken=True,
            heading=beat.heading or None,
            auto_reveal=[item.id for item in beat.auto_reveal] or None,
            task=beat.task.id if beat.task is not None else None,
        )

    def turn_heard(self, owner: Beat | None, text: str, *, interrupted: bool) -> None:
        """The voice finished ``owner``'s turn (its transcript arrived), heard to its end or
        spoken over after ``text`` was heard. Heard to its end, an accepted attempt whose
        feedback this was counts now, before any later words of theirs are read
        (``LessonEngine.count_accepted``). Heard to its end, or heard in part when it held
        no verdict (``LessonEngine.heard_in_part``), it answered what they had said: their
        next words are a new turn. The rest of the turn's end comes in order on the turn
        lane (``tutor_final``)."""
        if (
            owner is None or not text.strip()
            or (self.expression_failed and self.expression_failed_beat is owner)
        ):
            return
        if not interrupted and owner.decision is not None and owner.attempt_recorded:
            self.engine.count_accepted(owner)
        answer = getattr(self.engine, "answer", None)
        if owner is self.current and answer is not None and (
            not interrupted or (owner.decision is None and not owner.script)
        ):
            # Whatever they say next is a new answer to what is open, even when their words
            # are read before the turn's end comes on the lane.
            answer.close()

    async def tutor_final(
        self, text: str, *, interrupted: bool, owner: Beat | None = None,
    ) -> None:
        """A tutor turn finished playing. ``owner`` is the turn current when its transcript
        arrived; the end is handled after the board's ink, and the learner may have spoken
        over that turn and started another meanwhile (live, 26 Oct 2026: a turn cut at 48
        characters closed the 40-second turn after it, and the lesson stayed on a question
        the learner had already heard answered). Their words already took that floor: the
        late end moves nothing, and the turn it would have landed on keeps its own end."""
        beat = self.current
        if beat is None:
            return
        if owner is not None and owner is not beat and owner is not self._cut:
            self._brain(
                "final_superseded", kind=owner.kind, target=owner.target_id,
                chars=len(text), interrupted=interrupted, current=beat.kind,
            )
            return
        cut, self._cut = self._cut, None
        if cut is not None and cut is not beat and interrupted:
            # The end of the agreement the learner spoke over, arriving after their words
            # took its move: it closes that turn, and nothing else moves.
            self.engine.after_tutor(cut, text, interrupted=True)
            self._settled_beat = cut
            self._persist()
            return
        self._settled_beat = beat
        if beat.kind == FIGURE_BEAT:
            await self._figure_said(
                beat, interrupted=interrupted or bool(getattr(self, "expression_failed", False))
            )
            return
        if self.expression_failed:
            self.heard(text)
        interrupted = interrupted or bool(getattr(self, "expression_failed", False))
        headers = (
            self._intent_header() if beat.listens and self._intent else ""
        ) + (f"{VERDICT_PREFIX} {self._verdict}\n" if beat.grades and self._verdict else "")
        raw = headers + text
        # The spoken text has its markers stripped; the measure needs them, so it reads the
        # model's own text for the turn, which still carries [[id]] where each note went up.
        # What follows around the engine's settling is bookkeeping (the log, the lists, the
        # memory, the cursor, the media offered): a failure in it is logged and the turn's
        # end goes on, so it never costs the learner the turn they heard. Only the engine's
        # settling and the next beat's start can fail the turn's end.
        self._quietly("notes_spoken", self._log_notes_spoken, beat, self._turn_text or text)
        if not interrupted:
            await self._quietly_await("lists", self._complete_lists())
            # Heard to its end, the turn taught its chunks: what of their board it never
            # wrote, and no question line took up before it, goes up now.
            await self._quietly_await("owed", self._put_owed_board(why="turn end"))
            turn = self._turn
            if turn is None or not turn.steering:
                self._quietly("examples", self._log_examples_unsaid, beat)
        during = self._part()
        about = beat.target_id or ""
        # The guard cut this turn's question: it handed over nothing (``stream``), so the
        # engine opens no check on it, and the ask repair below puts it.
        handover_cut, self._handover_cut = self._handover_cut is beat, None
        # The transcript has the marks stripped; the turn's own text keeps them, so the
        # question it handed over on is read where its line was ([[ask]], a case's token).
        said = headers + self._turn_text if self._turn_text.strip() else ""
        _result, next_beat = self.engine.after_tutor(
            beat, raw, interrupted=interrupted, asked=not handover_cut, said=said,
        )
        then = beat.then
        if not interrupted and beat.cases and then is not None and (
            handover_cut
            or (self.engine.floor_open and self.engine.pending_check == then.check_id)
        ):
            # The floor opened on a check whose case the turn offered and never led to, with
            # no question line it went up above: it goes up now, before they answer. A turn
            # whose question the guard cut puts its case up all the same, the sentence with
            # its token cut or not: the ask repair asks on a case in view.
            await self._quietly_await("cases", self._put_owed_cases(why="turn end"))
        # Feedback on a verdict they spoke over leaves the answer open: its exchange stays
        # open too, for what they say next (read with the answer) and the turn that answers
        # both. A turn with no verdict heard in part closed it (``heard_in_part``).
        still_open = interrupted and bool(getattr(self.engine, "answer_continues", False))
        if self._answering is not None and not still_open:
            said, asked, spoken = self._answering
            self._answering = None
            reply = voiced(text)
            self._quietly(
                "memory", self.memory.exchange,
                during=during,
                asked=asked,
                said=said,
                verdict=_result.verdict,
                reply=reply,
                spoken=spoken,
                target=about,
                intent=self.engine.pending_intent,
            )
            side = str(getattr(self.engine, "side_question", "") or "")
            if side and not interrupted:
                # A question of their own this turn answered first: heard, it is a closed
                # exchange, its answer beside it, never one still open to come back to.
                self._quietly(
                    "memory", self.memory.exchange,
                    during=during, asked="", said=side, verdict=None, reply=reply,
                    spoken=False, target=about, intent="question",
                )
        if not interrupted and getattr(self.engine, "side_question", ""):
            self.engine.side_question = ""
        if not interrupted:
            # The board comes to rest where the turn wrote last (TCY: "when the tutor
            # writes a new question, the board does not always scroll to the location of
            # that question"). Code draws nothing here: not the learner's question either.
            await self._quietly_await("cursor", self._follow_cursor())
        # No question is written at the turn's end: the question goes up as it is asked,
        # by the model's [[ask]] or the sentence code marks while streaming (14 Oct 2026:
        # the step's PLANNED question was written under a turn that asked another).
        # A turn that answered the learner may have carried the lesson on to its next step.
        await self._quietly_await("media", self._show_media())
        self._persist()
        if interrupted:
            # Spoken over an agreement to a move made when their request was read, the move
            # stands: their words, already on the way, take it there (``move_held``).
            held = getattr(self.engine, "move_held", False)
            if not held and next_beat is None and beat.listen_mode in TASK_LISTEN_MODES:
                # They started the task over the tutor's last words: what follows is the
                # attempt, so the task's listening is armed now.
                self._arm_listening(beat.listen_mode, beat.task, beat.task_item, beat.task_phase)
            return  # the learner has the floor; their turn decides what comes next
        await self._carry_on(beat, next_beat, handover_cut=handover_cut)

    async def _carry_on(self, beat: Beat, next_beat: Beat | None, *, handover_cut: bool) -> None:
        """What follows a tutor turn heard to its end: the recap when only its time is
        left, the ask repair for a question the turn did not hand over, and a figure the
        turn asked for, drawn in a turn of its own before anything else (``_figure_said``
        goes on from there); then ``_go_on``."""
        if (
            next_beat is None and self._wrap_due and self.engine.floor_open
            and beat.listen_mode not in TASK_LISTEN_MODES
        ):
            # Only the recap's time is left and the turn left the floor open: the recap
            # comes now, rather than a question the session has no time to hear out.
            next_beat = self.engine.wrap_up()
        asked_figure = self._figure is not None and self._figure[0] is beat
        if next_beat is None and handover_cut and not self._wrap_due:
            next_beat = self._ask_repair(beat, why="figure" if asked_figure else "fidelity_cut")
        elif not handover_cut:
            self._repaired = False
        if self._figure is not None:
            turn = self.turns.current
            figure = await self._figure_turn(beat)
            if self.turns.current != turn:
                # The learner spoke while the figure was being written: their turn decides
                # what comes next, and the figure is not drawn.
                self._brain("figure_dropped", reason="their turn came first")
                return
            if figure is not None:
                self._after_figure = (beat, next_beat)
                self.settled_turns += 1
                await self.begin(figure)
                return
        await self._go_on(beat, next_beat)

    async def _go_on(self, beat: Beat, next_beat: Beat | None) -> None:
        """The lesson after a turn ``beat`` (or the figure turn after it) settled: the next
        beat, a task's listening, the closing, the end, or the floor handed to the
        learner."""
        self.settled_turns += 1
        if next_beat is not None:
            await self.begin(next_beat)
        elif self._arm_listening(beat.listen_mode, beat.task, beat.task_item, beat.task_phase):
            pass  # the task's own listening replaces the presence check
        elif self.engine.closing_open:
            # The recap asked what they will practise: the floor is theirs, and their answer
            # is met in a line before the goodbye; a quiet room hears the goodbye anyway.
            self._arm_closing()
        elif self.engine.finished:
            # The recap (or a last answer after it) has been heard: the lesson ends, once.
            self._complete()
        else:
            # The floor is the learner's. A question they have not answered is never asked
            # again unprompted and never answered for them: their next words are read
            # against that same question, and after a quiet period the tutor says once that
            # it is listening (``_arm_presence``). Only the room's own idle timeout ends a
            # silent session.
            self._arm_presence()

    # -- a figure drawn on request (``lesson.figure``) ------------------------------------

    def _figure_from(self, sentence: str) -> None:
        """A released sentence that carries ``[[figure: ...]]``: the figure's private call
        starts now, while the sentence is spoken, so it is written by the turn's end. Once
        a turn; never in a task (its stimulus and question hold the board) or in the
        figure's own turn."""
        what = figure_wanted(sentence)
        beat = self.current
        if not what or beat is None:
            return
        if self._figure is not None and self._figure[0] is beat:
            if self._figure[1] != what:
                self._brain("figure_withheld", what=what, reason="one figure a turn")
            return
        if beat.task is not None or beat.kind == FIGURE_BEAT:
            reason = "a task is on" if beat.task is not None else "a figure is being drawn"
            self._brain("figure_withheld", what=what, reason=reason)
            return
        reader = self._figure_reader
        if reader is None:
            self._brain("figure_withheld", what=what, reason="no model to write it")
            return
        self._drop_figure("another turn asked for one")
        self._figures += 1
        item_id = f"{FIGURE_ID}{self._figures}"
        asked = self._answering[0] if self._answering is not None else ""
        work = asyncio.ensure_future(self._author_figure(item_id, what, asked, reader))
        self._figure = (beat, what, work)
        self._brain("figure_wanted", id=item_id, what=what)

    async def _author_figure(
        self, item_id: str, what: str, asked: str, reader: Callable[[str], Awaitable[str]],
    ) -> BoardItem | None:
        """The figure ``what`` names, written by the lesson's model and checked as a plan's
        figure is: a second try with what the board could not draw of the first, both
        within ``canvas.diagram.liveAuthorSeconds``. None when no figure the board can
        draw came in time."""
        started = time.monotonic()
        problems: list[str] = []
        topic = str(getattr(self.blueprint, "title", "") or "")
        for attempt in (1, 2):
            left = FIGURE_AUTHOR_S - (time.monotonic() - started)
            if left <= 0:
                problems = problems or ["no time was left"]
                break
            card = author_card(what, topic=topic, asked=asked, problems=problems)
            try:
                raw = await asyncio.wait_for(reader(card), timeout=left)
            except TimeoutError:
                problems = ["it was not written in time"]
                break
            except Exception as error:  # noqa: BLE001 - a figure never stops the lesson
                log.warning("figure not written session=%s: %s", self.session_id, error)
                problems = [f"the call failed ({type(error).__name__})"]
                break
            item, problems = read_figure(raw, item_id)
            if item is not None and not problems:
                self._brain(
                    "figure_written", id=item_id, tries=attempt, parts=item.pieces(),
                    seconds=round(time.monotonic() - started, 2),
                )
                return item
        self._brain(
            "figure_lost", id=item_id, seconds=round(time.monotonic() - started, 2),
            problems=problems[:3] or None,
        )
        return None

    def _figure_asked(self) -> bool:
        """Whether the turn being spoken asked for a figure."""
        return self._figure is not None and self._figure[0] is self.current

    def _drop_figure(self, reason: str) -> None:
        """A figure still being written for a turn the lesson has moved past: its call is
        cancelled and nothing is drawn."""
        figure, self._figure = self._figure, None
        if figure is None:
            return
        _beat, what, work = figure
        if not work.done():
            work.cancel()
        self._brain("figure_dropped", what=what, reason=reason)

    async def _figure_turn(self, beat: Beat) -> Beat | None:
        """The turn that draws the figure ``beat`` asked for, once it is written: its card
        names each part to draw (``figure_card``), or, when none came, says the same thing
        in words (``figure_lost_card``). None when no figure was asked for by ``beat``."""
        figure = self._figure
        if figure is None:
            return None
        if figure[0] is not beat:
            self._drop_figure("another turn asked for it")
            return None
        asking, what, work = figure
        try:
            item = await work
        except asyncio.CancelledError:
            if self._figure is figure:
                raise  # the turn's own work was cancelled, not the figure
            return None  # dropped while it was being written
        except Exception as error:  # noqa: BLE001 - a figure never stops the lesson
            log.warning("figure not written session=%s: %s", self.session_id, error)
            item = None
        self._figure = None
        # The question the asking turn put before the figure, still open: the figure turn
        # hands it back in a few words, rather than leave it unheard or ask it in full again.
        engine = self.engine
        open_question = engine.listening_question if engine.floor_open else ""
        if item is None:
            return Beat(
                FIGURE_BEAT, figure_lost_card(what, back_to=open_question), asking.target_id,
                allows_praise=False,
            )
        return Beat(
            FIGURE_BEAT, figure_card(item, what=what, back_to=open_question), asking.target_id,
            board=(item,), allows_praise=False,
        )

    async def _figure_said(self, beat: Beat, *, interrupted: bool) -> None:
        """A figure turn finished playing: what of the figure it never reached goes up, and
        the lesson goes on as it would have after the turn that asked for it. Spoken over,
        the learner has the floor."""
        asked, next_beat = self._after_figure or (beat, None)
        self._after_figure = None
        if not interrupted:
            await self._quietly_await("lists", self._complete_lists())
            await self._quietly_await("cursor", self._follow_cursor())
        self._persist()
        self._brain(
            "figure_said", ids=[item.id for item in beat.board] or None,
            interrupted=interrupted,
        )
        if interrupted:
            return  # the learner has the floor; their turn decides what comes next
        await self._go_on(asked, next_beat)

    def _ask_repair(self, beat: Beat, *, why: str = "fidelity_cut") -> Beat | None:
        """The ask repair after ``beat``, whose hand-over question the guard cut (or which
        asked for a figure, ``why`` "figure", and so asked nothing), heard to its end with
        nothing asked: the question is asked again on its own (the ASK card,
        ``LessonEngine.resume_question``; a live check's card restates its check rule). One
        repair a hand-over: a repair whose own question is cut too opens the floor on its
        check all the same (``LessonEngine.open_unasked``), its case already up, so the
        learner's next words are read against it and a quiet floor hears the listening line."""
        if self._repaired:
            self._repaired = False
            opened = self.engine.open_unasked()
            self._brain(
                "ask_repair", why=why, beat=beat.kind,
                held="the repair's own question was cut", floor_open=opened,
                check=self.engine.pending_check if opened else None,
            )
            return None
        repair = self.engine.resume_question()
        if repair is None:
            return None
        self._repaired = True
        self._brain("ask_repair", why=why, beat=beat.kind, repair=repair.kind)
        return repair

    def _complete(self) -> None:
        """The lesson is over: the session says the goodbye and closes the room, once."""
        if self._completed or self._on_complete is None:
            return
        self._completed = True
        tally = self._board_tally
        log.info(
            "lesson complete session=%s turns=%d board_writes=%d own_notes=%d "
            "questions_written=%d marks=%d note_said=%s writes_per_turn=%s",
            self.session_id,
            tally["turns"],
            tally["writes"],
            tally["own"],
            tally["questions"],
            tally["marks"],
            round(tally["said"] / tally["notes"], 2) if tally["notes"] else None,
            round(tally["writes"] / tally["turns"], 2) if tally["turns"] else None,
        )
        self._schedule(self._on_complete())

    async def end_owed(self, failed: Beat | None = None) -> bool:
        """A turn nobody heard while the lesson is ending (a stop was read, or the wrap-up
        was owed or given): what is owed comes now, the wrap-up or the goodbye, instead of
        asking the learner to say it again (``LessonEngine.owed_ending``). False when the
        lesson is not ending."""
        beat = self.engine.owed_ending(failed)
        if beat is None:
            return False
        self._persist()
        await self.begin(beat)
        return True

    def _beat_question(self) -> str:
        """The lesson question this turn ends on, when it is one the board writes: the
        pending one for a re-ask, else the next step's; "" for a check-in."""
        beat = self.current
        if beat is None:
            return ""
        return self.engine.asked_question(beat, reasks=self._reasks)

    def _question_is_knowledge(self) -> bool:
        """Whether the question this turn ends on has a right answer. A personal question or
        a check-in is only spoken (TCY: "should not be written on the board")."""
        return bool(self._beat_question())

    async def _draw_asked(self, token: str) -> None:
        """``[[ask]]`` became audible: the question goes up as it is asked, once per lesson
        question, as its line (``board_speech.board_question``): the board line the model
        wrote in ``[[ask: ...]]`` when it is the question's own words, else the asking's
        question sentences, else the asking as the tutor says it; the voice asks it whole,
        and the check opens on the whole asking. Asking it again, or a hint that ends on the
        piece still missing, writes nothing new: the pen points at the line already up (TCY:
        "the same question written two or three times"). A check-in is never written. A
        question on a case in words that went up before other ink (a note of the tutor's own
        written under it, a check asked again) points back at its case as it goes up, so the
        case is in view as it is asked (live, 5 Nov 2026: options A and B were scrolled out of
        sight by the question about them)."""
        if self._asked_this_turn:
            return
        self._asked_this_turn = True
        question = self._beat_question()
        if not question:
            return
        line = self.engine.question_line(question)
        if line:
            phrase = " ".join(line.split()[1 : 1 + POINT_WORDS])
            placed = bool(phrase) and await self.state.document.mark(HIGHLIGHT_TOOL, phrase)
            self._brain(
                "question_not_written", question=question, reason="already written",
                pointed=placed, short_ask=self._short_ask or None,
            )
            return
        cases = self.engine.case_words(self.current, reasks=self._reasks)
        points = self.engine.case_points(self.current, reasks=self._reasks)
        form = ask_form(token)
        board = board_question(
            board_asking(self._turn_text, cases, points) or self._asked_as_spoken, form,
        )
        if board.refused:
            self._brain("ask_form_refused", form=form, reason=board.refused, line=board.text)
        text = board.text or question
        # What the turn taught and never wrote goes up first, then a case the turn never
        # led to, right above its question.
        await self._put_owed_board(why="question")
        await self._put_owed_cases(why="question")
        case = self._case_behind()
        item = self.engine.question_note(question, text)
        case_top = self._case_top() if item is not None else None
        self._brain(
            "question_written" if item is not None else "question_not_written",
            question=question,
            text=text,
            source=board.source if board.text else None,
            short_ask=self._short_ask or None,
            reason=None if item is not None else "already written",
            case_behind=bool(case) or None,
            case_top=round(case_top) if case_top is not None else None,
        )
        if item is None:
            return
        async with self._together():
            # The question goes up under the heading of the part it asks on: in a turn that
            # leads on, the next part's, not the one the lesson is leaving.
            then = self._asked_move()
            target = then.target if then is not None else self.engine.target
            if target is not None:
                await self._head(target.id, title_of(target))
            drawn = await self._draw(item, token=token, case_top=case_top)
        point_at = getattr(self.state.document, "point_at", None)
        if case and drawn and callable(point_at):
            # After the question's own ink, so the camera's glance at the case is not taken
            # straight back by the question line as new content.
            await point_at(HIGHLIGHT_TOOL, case, POINT_WORDS)

    def _asked_move(self) -> Any:
        """The move whose question this turn asks (``beat.then``), when it asks a new one;
        None when it asks the open one again."""
        beat = self.current
        then = beat.then if beat is not None else None
        return then if then is not None and then.asks and not self._reasks else None

    def _asked_case(self) -> Any:
        """The case the question this turn asks works on: its move's, or the open check's
        when the turn asks it again. None for a check on the learner's own words."""
        then = self._asked_move()
        if then is not None:
            return then.case
        case_of = getattr(self.engine, "case_of", None)
        return case_of(self.engine.pending_check) if callable(case_of) else None

    def _case_behind(self) -> str:
        """The case in words the question this turn asks works on, when it is on the board
        and ink went up after it: the reader following the newest ink has left it behind.
        "" otherwise (a case right above its question, a picture, a check on their words)."""
        case = self._asked_case()
        text = str(getattr(case, "text", "") or "").strip()
        if not text or getattr(case, "kind", "") == "picture" or getattr(case, "media", ()):
            return ""
        written_after = getattr(self.state.document, "written_after", None)
        return text if callable(written_after) and written_after(text) else ""

    def _case_top(self) -> float | None:
        """Where the case the question this turn asks works on begins on the board (its
        first line, or its picture), when it is up: the question line carries it, and the
        browser's camera keeps the case and the question in view together while the
        learner answers. None for a check on their own words or a case not on the board."""
        case = self._asked_case()
        top_of = getattr(self.state.document, "top_of", None)
        if case is None or not callable(top_of):
            return None
        if getattr(case, "kind", "") == "picture" or getattr(case, "media", ()):
            known = self.blueprint.media_by_id()
            assets = [known[m].asset_id for m in getattr(case, "media", ()) if m in known]
            return next(
                (top for asset in assets if asset and (top := top_of(asset_id=asset)) is not None),
                None,
            )
        text = str(getattr(case, "text", "") or "").strip()
        return top_of(text=text) if text else None

    def _together(self) -> Any:
        """The board batches a heading with the note that follows it, when it can."""
        together = getattr(self.state.document, "together", None)
        return together() if callable(together) else contextlib.nullcontext()

    async def expression_exhausted(self) -> None:
        """No permitted attempt at the current turn produced speech. The failure is
        cleared and the turn is settled as unheard when no playout settled it already:
        the learner has the floor, and an accepted action stays owed for a resume."""
        beat = self.expression_failed_beat
        self.expression_failed = False
        self.expression_failed_beat = None
        self.expression_repairs_remaining = None
        if beat is not None and beat is self.current and self._settled_beat is not beat:
            await self.tutor_final("", interrupted=True)

    async def say_again(self) -> None:
        """The last turn was never heard (the voice provider failed): say its point and put
        its question again, or teach the current step again."""
        engine = self.engine
        if getattr(engine, "_accepted_response", None) is not None:
            beat = engine.resume_beat()
            if beat is not None:
                heard = self._heard_text.strip()
                if heard:
                    beat = replace(beat, card=resume_card(beat.card, heard))
                await self.begin(beat)
            return
        if self.expression_failed and self.current is not None:
            beat = self.current
            heard = self._heard_text.strip()
            if heard:
                beat = replace(beat, card=resume_card(beat.card, heard))
            await self.begin(beat)
            return
        if engine.floor_open and engine.pending_question:
            target = engine.target
            await self.begin(
                Beat(
                    "ask",
                    lost_turn_card(engine.pending_question),
                    target.id if target else None,
                    waits=True,
                )
            )
            return
        beat = engine.resume_beat()
        if beat is not None:
            await self.begin(beat)

    def _log_notes_spoken(self, beat: Beat, text: str) -> None:
        """Say it, then explain it: how much of each revealed note the voice said right after
        its marker. The measure eval/tutor_lab gates on, so a live transcript reads against
        the gate."""
        tally = self._board_tally
        tally["turns"] += 1
        for item in beat.board:
            if f"[[{item.id}]]" not in text or item.id in beat.whole:
                # A note said in passing goes up whole and is summed up, never said line by
                # line: nothing of it is owed the voice.
                continue
            report = note_report(item, text)
            tally["notes"] += 1
            tally["said"] += float(report["share"])
            log.info(
                "board note spoken id=%s share=%s as_written=%s owed=%r said=%r session=%s",
                item.id,
                report["share"],
                report["asWritten"],
                report["owed"],
                report["following"],
                self.session_id,
            )
        # The board so far, one line a turn, so a session can be read like a lab run: how
        # much went up, how much of it the tutor wrote itself, and how much of what it
        # wrote it actually said.
        log.info(
            "board tally turn=%d beat=%s writes=%d own=%d questions=%d marks=%d note_said=%s "
            "session=%s",
            tally["turns"],
            beat.kind,
            tally["writes"],
            tally["own"],
            tally["questions"],
            tally["marks"],
            round(tally["said"] / tally["notes"], 2) if tally["notes"] else None,
            self.session_id,
        )

    # -- checkpoints ---------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        return {
            "engine": self.engine.snapshot(),
            "headed": sorted(self._headed),
            "imagesDrawn": sorted(self._images_drawn),
            "boardEpoch": self._board_epoch,
            "completed": self._completed,
            "started": self.started,
            "openingSelection": self.opening_selection.snapshot(),
            "memory": self.memory.snapshot(),
            "listening": self.listening.snapshot(),
            "played": sorted(self._played),
        }

    def restore(self, saved: dict[str, Any]) -> None:
        from tutor_agent.lesson.opening import SelectedOpening

        self.engine.restore(saved["engine"])
        if isinstance(saved.get("openingSelection"), dict):
            self.opening_selection = SelectedOpening.restore(saved["openingSelection"])
            self.opener = self.opening_selection.question
        self._headed = set(saved.get("headed", []))
        self._images_drawn = set(saved.get("imagesDrawn", []))
        # The board saved with this checkpoint is for this many restarts; one older than
        # the engine's (the learner asked to start again and the clear never landed) is
        # cleared before the lesson goes on (``_reset_board``).
        self._board_epoch = int(
            saved.get("boardEpoch", getattr(self.engine, "board_epoch", 0))
        )
        # A checkpoint from before the engine kept the board's questions.
        self.engine.questions_written |= set(saved.get("questionsDrawn", []))
        self._completed = bool(saved.get("completed", False))
        # Earlier snapshots did not distinguish startup from teaching. Preserve
        # their recovery behavior; new snapshots retain an unheard opening question.
        self.started = bool(saved.get("started", True))
        self.memory.restore(saved.get("memory", {}))
        # The engine's snapshot carries the task's phase; the listening is re-armed when
        # its beat is spoken again, with the clock and the words so far carried over.
        self.listening.restore(saved.get("listening"))
        self._played = set(saved.get("played", []))
        self._answering = None
        self.current = None

    async def resume_from_checkpoint(self) -> None:
        """Carry on where the lesson left off: welcome the learner back and put the pending
        question again, or teach the current step again, or finish."""
        engine = self.engine
        self.started = True
        beat = engine.resume_beat()
        if beat is not None:
            await self.begin(beat)
            return
        if engine.finished:
            if not self._completed and self._on_complete is not None:
                self._completed = True
                self._schedule(self._on_complete())
            return
        target = engine.target
        await self.begin(
            Beat(
                "ask",
                welcome_back_card(engine.pending_question),
                target.id if target else None,
                waits=True,
            )
        )

    def _persist(self) -> None:
        """Ask for the lesson to be saved, when the session keeps checkpoints: a turn's
        boundary, written at once. Never waits: the session's one writer saves the newest
        state (``checkpoint.CheckpointWriter``)."""
        request = (
            getattr(self.state, "save_at_turn", None) or getattr(self.state, "request_save", None)
        )
        if callable(request):
            request()

    # -- presence ------------------------------------------------------------------

    def acknowledge_presence(self, intent: str | None) -> None:
        """While a question is open the learner greeted the tutor or checked it is there
        (the model's reading: INTENT presence), or gave a fragment of an answer (INTENT
        more): a short scripted line back, nothing graded, the question still open and not
        asked again. Their words stay with the answer the open question is collecting
        (``LessonEngine.answer``), so a fragment joins their next words. A remark (INTENT
        chat) never comes here: the speaking model replies to it."""
        engine = self.engine
        # Nothing more of this turn is spoken: the line below is the answer to it.
        self._settled_beat = self.current
        # Presence is no exchange: their words are not kept in the lesson's memory as one
        # the model would go on answering.
        self._answering = None
        question = engine.pending_question
        if intent == "more":
            kind = PRESENCE_MORE
        elif question and engine.question_line(question):
            kind = PRESENCE_BOARD
        else:
            kind = PRESENCE
        self._brain("presence", what=kind, intent=intent, question=question or None)
        # The line answers the learner: a failure before it is said is recovered aloud.
        self.queue(
            self._say_presence(support_message(kind, engine.locale)), what="presence",
            speaks=True, answered=True,
        )

    async def _say_presence(self, line: str) -> None:
        if self._say_scripted is None:
            return

        def done(cut: bool = False) -> None:
            if not cut:
                self._arm_presence()

        try:
            await self._say_scripted(line, done=done)
        except Exception as error:  # noqa: BLE001 - presence never stops the lesson
            log.warning("presence line not said session=%s: %s", self.session_id, error)

    def _presence_due(self) -> bool:
        """Whether the floor is the learner's, quiet, on an open question: one they heard, or
        a check whose question the guard cut (``LessonEngine.open_unasked``)."""
        engine, state = self.engine, self.state
        speaking = getattr(state, "tutor_speaking", None)
        return (
            self.started
            and engine.floor_open
            and (bool(engine.pending_question) or engine.open_check is not None)
            and engine.stage not in ("recap", "done")
            and not self.listening.armed
            and (self.current is None or self._settled_beat is self.current)
            and not self._learner_voice
            and not getattr(state, "paused", False)
            and not getattr(state, "away", False)
            and not getattr(state, "ending", False)
            and not getattr(state, "media_playing", None)
            and not (callable(speaking) and speaking())
        )

    def _arm_presence(self) -> None:
        """The floor is the learner's on an open question: once it has been quiet for
        ``presenceQuietSeconds`` the tutor says that it is listening, once for this turn."""
        self._cancel_presence()
        turn = self.turns.current
        if self._presence_said == turn or not self._presence_due():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._presence_timer = loop.create_task(self._presence_wait(turn))

    def _arm_closing(self) -> None:
        """The recap asked what they will practise: once the room has been quiet for
        ``presenceQuietSeconds`` the lesson ends with its goodbye, so a learner who says
        nothing is never left in a silent room. Their words, when they come first, cancel
        it (``_cancel_presence``) and are met before the goodbye."""
        self._cancel_presence()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._complete()
            return
        self._presence_timer = loop.create_task(self._closing_wait(self.turns.current))

    async def _closing_wait(self, turn: int) -> None:
        await asyncio.sleep(PRESENCE_QUIET_S)
        if self._presence_timer is asyncio.current_task():
            self._presence_timer = None
        if self.turns.stale(turn) or not self.engine.closing_open:
            return
        if self._learner_voice:
            # They are speaking: their turn decides; the wait starts again behind it.
            self._arm_closing()
            return
        self._brain("closing_quiet", quiet_s=PRESENCE_QUIET_S)
        self._complete()

    def _cancel_presence(self) -> None:
        timer, self._presence_timer = self._presence_timer, None
        if timer is None or timer.done():
            return
        try:
            running = asyncio.current_task()
        except RuntimeError:
            running = None
        if timer is not running:
            timer.cancel()

    async def _presence_wait(self, turn: int) -> None:
        await asyncio.sleep(PRESENCE_QUIET_S)
        if self._presence_timer is asyncio.current_task():
            self._presence_timer = None
        if self.turns.stale(turn) or self._presence_said == turn or not self._presence_due():
            return
        self._presence_said = turn
        self._brain(
            "presence", what=PRESENCE_LISTENING, quiet_s=PRESENCE_QUIET_S,
            question=self.engine.pending_question or None,
        )
        if self._say_scripted is None:
            return
        try:
            # Said now, from this timer: never queued behind lesson work on any lane.
            await self._say_scripted(support_message(PRESENCE_LISTENING, self.engine.locale))
        except Exception as error:  # noqa: BLE001 - presence never stops the lesson
            log.warning("listening line not said session=%s: %s", self.session_id, error)

    def learner_took_floor(self) -> None:
        """A typed line, a raised hand or a drawing arrived: the learner has the floor now,
        before their turn is read. Work queued for the turn before it is stale."""
        self.turns.mint()
        self._cancel_presence()

    # -- a failed turn (``session_lanes.GenerationBoundary``) ------------------------

    def turn_failed(self, beat: Beat | None) -> None:
        """The generation of ``beat`` failed: what the voice delivered of it is what was
        heard, and its transcript, when one comes, settles it as unheard. A beat already
        settled (a learner turn whose card failed) is left as it is."""
        if beat is None or beat is self._settled_beat:
            return
        self.expression_failed = True
        self.expression_failed_beat = beat

    def floor_back(self) -> None:
        """After a failed turn the floor is the learner's, the question on it still open."""
        if self.engine.pending_question and self.engine.stage not in ("recap", "done"):
            if not self.listening.armed:
                self.engine.floor_open = True
        self._arm_presence()

    def pause(self) -> None:
        """The pause button: a task's clock stops with everything else."""
        self._cancel_presence()
        if not self.listening.armed:
            return
        self._cancel_timer()
        self.listening.pause()
        self._brain("listen_paused", mode=self.listening.mode, elapsed=self.listening.elapsed())

    def audible(self, text: str) -> None:
        """The words of the tutor's turn the learner has heard so far, as the captions
        release them in time with the voice (``TutorCaptionOutput``'s ``heard``): a turn
        they speak over is carried on from there (``LessonEngine.spoken_over``)."""
        self._audible = text

    def heard(self, text: str) -> None:
        """What the voice had delivered of the turn when the pause cut it: the resume
        carries on from there, not from the end of what the model had generated (live,
        18 Oct 2026: a 1421-character turn, half heard, resumed on its question)."""
        self._heard_text = text
        self._brain("heard_before_pause", chars=len(text.strip()), of=len(self._turn_text.strip()))

    @property
    def generated_text(self) -> str:
        """The current turn's text as the model generated it, markers included: what the
        turn journal keeps beside what was heard (truth lane)."""
        return self._turn_text

    def _heard_so_far(self) -> str:
        """The turn's text as the learner heard it: what the voice delivered before the
        pause when the session reported it, else everything generated."""
        return self._heard_text.strip() or self._turn_text.strip()

    async def resume(self) -> None:
        """After a pause: carry on from where the turn stopped, re-ask a pending question,
        or say the beat again when nothing of it had been heard. A task's listening goes
        on in the same phase, its clock where it stopped."""
        if not self.started:
            return  # startup owns replaying an interrupted greeting and opening its question
        current = self.current
        if self.listening.armed:
            self.listening.resume()
            self._arm_timer()
            self._brain(
                "resume",
                beat=current.kind if current is not None else "none",
                branch="task listening",
                mode=self.listening.mode,
                elapsed=self.listening.elapsed(),
            )
            return
        self._brain(
            "resume",
            beat=current.kind if current is not None else "none",
            waits=current.waits if current is not None else None,
            floor_open=self.engine.floor_open,
            heard_chars=len(self._heard_so_far()),
            generated_chars=len(self._turn_text.strip()),
            branch=(
                "start" if current is None
                else "question again" if current.waits and self.engine.floor_open
                else "carry on mid-turn" if self._heard_so_far()
                else "beat again"
            ),
        )
        await self._resume()

    async def _resume(self) -> None:
        if self.expression_failed:
            # A manual resume shares the protocol repair budget and uses the same
            # heard-only recovery path as the automatic after-playout continuation.
            await self.say_again()
        elif self.current is None:
            await self.start()
        elif self.current.waits and self.engine.floor_open:
            # A question was waiting: it is put again, and no silence retry or attempt is
            # spent on the pause.
            await self.begin(self.engine.resume_question() or self.current)
        elif self._heard_so_far():
            await self.begin(
                replace(self.current, card=resume_card(self.current.card, self._heard_so_far()))
            )
        else:
            await self.begin(self.current)

    # -- the model's text stream -------------------------------------------------

    async def stream(
        self, chunks: AsyncIterator[Any], *, labelled: bool = False, lenient: bool = False,
        evidence: Callable[[], Any] | None = None,
        figure: Callable[[str], Awaitable[str]] | None = None,
    ) -> AsyncIterator[Any]:
        """The model output for the current beat, as the learner may hear it, a sentence at a
        time, with the question marked for the board when the model forgot to mark it.
        ``lenient`` reads the expression channels for the last permitted attempt: what may
        not be spoken is dropped instead of failing the turn. ``evidence`` starts the
        evidence reader once the turn's INTENT line has been read (``read_evidence``).
        ``figure`` is the private call that writes a figure the turn asks for: started as
        the sentence with its ``[[figure: ...]]`` mark is released (``_figure_from``).

        Each sentence is held until it ends, and before it is spoken the fidelity guard
        reads it against the document (``lesson/fidelity.py``): a sentence it cuts is never
        spoken, captioned or drawn, and never written again. A turn whose hand-over it cut,
        or a sentence before its hand-over (the case the question was about), asked nothing,
        and the ask repair follows it (``tutor_final``); a turn it cut whole has no permitted
        speech (``ExpressionProtocolError``), the path a turn with
        nothing speakable takes (ADR-047)."""
        self._turn = None
        self._guard = self._turn_guard()
        self._handover_cut = None
        self._figure_reader = figure
        self._figure_holds_handover = False
        pending = ""
        last: Any = None
        # Once the sentence that points to the case a turn hands over on is said, the rest
        # is its hand-over (``turns.handover_marked``): held to the turn's end, so the mark
        # for the board goes where the question begins.
        pointed = False
        said = 0
        # The rows of a list the tutor is writing go up as it says their words; a note said
        # in passing goes up whole with its token, so none of its rows is written apart.
        listed = {
            item.id: item for item in self.current.board if item.id not in self.current.whole
        } if self.current else {}
        self._rows = RowWriter(listed.get)
        async for chunk in self._spoken(
            chunks, labelled=labelled, lenient=lenient, evidence=evidence,
        ):
            text = _content(chunk)
            if text is None:
                yield chunk
                continue
            last = chunk
            pending += text
            out = ""
            # A sentence is released once its gap has arrived; a question waits for the
            # next complete sentence, as it may be the hand-over, and once the guard has cut
            # a sentence of a turn that hands over, every sentence waits for the next word,
            # so the hand-over it ends on is known (``turns.release``).
            self._guard.reasks = self._reasks
            # A turn that hands over a check written live holds its last sentence to the
            # end: asked as an instruction, it is the check, marked for the board as heard.
            hold = self._guard.holds_last or hands_over_live(self.current, reasks=self._reasks)
            while not pointed and (found := release(pending, hold_last=hold)) is not None:
                sentence, pending = found
                pointed = self._points_to_case(sentence)
                if withheld := self._withheld_reason(sentence):
                    self._withheld_speech(sentence, withheld)
                    continue  # never spoken, never captioned
                if self._fidelity_cut(sentence, asks=is_asking(sentence)):
                    continue  # never spoken, captioned or drawn
                # A row token the sentence ends on may get its words from the next
                # sentence: it is carried forward and judged there, or at the turn's end.
                sentence, carried = trailing_row_tokens(sentence)
                if carried:
                    lead = pending[: len(pending) - len(pending.lstrip())] or " "
                    pending = f"{lead}{carried} {pending.lstrip()}"
                sentence = self._rows_by_words(self._rows_said(self._rings_said(sentence)))
                if not sentence.strip():
                    continue
                self._pause_before(sentence, first=said == 0)
                said += 1
                self._figure_from(sentence)
                out += sentence
            if out:
                yield _with_content(chunk, out)
        if last is not None:
            # The last words, which no gap ended (a one-sentence turn, the question), go
            # through the same rules; a row token the turn ends on draws nothing. A
            # hand-over held after its case's pointer is judged a sentence at a time, and
            # marked for the board where it begins.
            pieces = sentences_of(pending) if pointed else [pending]
            kept = ""
            for n, piece in enumerate(pieces):
                if piece.strip() and (withheld := self._withheld_reason(piece)):
                    self._withheld_speech(piece, withheld)
                    continue
                if piece.strip() and self._fidelity_cut(
                    piece, asks=is_asking(piece), last=n == len(pieces) - 1,
                ):
                    continue
                kept += piece
            pending = self._rows_by_words(self._rows_said(self._rings_said(kept)))
            # A figure asked for in the last words is read before the hand-over is. A turn
            # that asks for one and ends on no question hands over nothing: its last line
            # (what to watch for in the figure) is never taken for the question, which is
            # put after the figure. One that did end on its question has asked it.
            self._figure_from(pending)
            spoken = [piece for piece in sentences_of(pending) if piece.strip()]
            if not self._figure_asked() or (spoken and is_asking(spoken[-1])):
                pending = self._mark_handover(pending)
            else:
                self._figure_holds_handover = True
            for piece in sentences_of(pending) if pointed else [pending]:
                if piece.strip():
                    self._pause_before(piece, first=said == 0)
                    said += 1
                    yield _with_content(last, piece)
        self._guard_checked()
        beat = self.current
        self._guard.reasks = self._reasks
        if self._guard.handover_cut and beat is not None:
            # The turn's question was cut: it handed over nothing.
            self._handover_cut = beat
            self._brain("handover_cut", beat=beat.kind, target=beat.target_id)
        elif (
            self._figure_holds_handover and beat is not None and (beat.waits or self._reasks)
            and self._beat_question()
        ):
            # A turn that asks for a figure asks nothing else: its question is put after
            # the figure, by the ask repair, so no line of it is taken for the question.
            self._handover_cut = beat
            self._brain("handover_held", beat=beat.kind, reason="a figure comes first")
        if labelled and self._guard.cuts and not said:
            from tutor_agent.expression import ExpressionProtocolError

            raise ExpressionProtocolError("expression contained no permitted speech")

    def _turn_guard(self) -> TurnGuard:
        """The guard over this generation's sentences (``turns.turn_guard``): the engine's
        inputs for the beat being spoken (``LessonEngine.fidelity_inputs``, with the
        document's own text). Inputs that cannot be read leave a guard that reads nothing:
        the guard never stops a turn."""
        guard, error = turn_guard(self.engine, self.current)
        if error is not None:
            log.warning("fidelity inputs not read session=%s: %s", self.session_id, error)
        return guard

    def _fidelity_cut(self, sentence: str, *, asks: bool, last: bool = False) -> bool:
        """Whether the guard cuts ``sentence`` (``TurnGuard.judge``, the lab's own loop too);
        what it finds is logged, ``fidelity_cut`` or ``fidelity_flag``. A quote is read in a
        check (the hand-over of a waiting turn) or a hint (every sentence of a help move), and
        nowhere else; a hand-over after a cut sentence is cut with it (``fidelity.SETUP``).
        ``last``: the turn's last words."""
        self._guard.reasks = self._reasks
        ruling = self._guard.judge(sentence, asks=asks, last=last)
        if ruling.error:
            log.warning("fidelity guard failed session=%s: %s", self.session_id, ruling.error)
        self._log_ruling(ruling)
        return ruling.cut

    def _log_ruling(self, ruling: Ruling) -> None:
        """``fidelity_cut`` or ``fidelity_flag`` for what the guard found in a sentence."""
        found = ruling.finding
        if found is None:
            return
        self._brain(
            "fidelity_cut" if found.cut else "fidelity_flag", kind=found.kind,
            check=ruling.check or None, **found.fields(),
            sentence=" ".join(_MARKERS.sub(" ", ruling.sentence).split()),
        )

    def _guard_checked(self) -> None:
        """One line a turn for what the guard read: how many sentences, how many it cut, and
        its slowest and total time in milliseconds (REDESIGN 3.9: under a millisecond a
        sentence)."""
        timing = self._guard.timing
        if timing:
            self._brain(
                "fidelity_checked", sentences=len(timing), cut=len(self._guard.cuts) or None,
                ms_max=round(max(timing), 3), ms_total=round(sum(timing), 3),
            )

    def _withheld_speech(self, sentence: str, reason: str) -> None:
        """The brain line for a sentence the task's guard kept from the voice: why, and the
        words dropped, for the worker's log only."""
        self._brain(
            "withheld", where="speech", reason=reason, chars=len(sentence),
            text=" ".join(_MARKERS.sub(" ", sentence).split()),
        )

    async def _put_owed_board(self, *, why: str) -> None:
        """The board items of the chunks this turn taught that its words wrote none of go up
        now, whole, each under its part's heading (``LessonEngine.owed_board``, logged
        ``board_owed``): right before the case the turn leads to (``why="case"``), else right
        before the question it hands over (``why="question"``), so the case stays right above
        its question, else at the turn's end when no question line goes up (``why="turn
        end"``). The board holds what was taught before the floor is the learner's. A turn
        the learner spoke over taught nothing yet: its chunk's next card lists them."""
        beat = self.current
        if beat is None or not beat.board:
            return
        turn = self._turn
        if turn is not None and turn.steering:
            return  # a turn that agrees to a move writes nothing
        if _FOLLOWUP_MARK.search(self._turn_text) and not self.engine.followup_refused(beat):
            # A personal question asked in place of the move (the opening's case (a)): the
            # move was not taught, so nothing of it is owed.
            return
        for item in self.engine.owed_board(beat):
            added = self.engine.write_whole(item, beat, why=why)
            try:
                async with self._together():
                    owner = self.engine.target_of_board(item.id)
                    if owner is not None:
                        await self._head(owner.id, title_of(owner))
                    drawn = await self._draw(item, token=item.id)
            except Exception as error:  # noqa: BLE001 - a note never stops the lesson
                log.warning("owed board item %s not drawn session=%s: %s", item.id,
                            self.session_id, error)
                drawn = False
            if not drawn:
                self.engine.revealed.difference_update(added)

    def _log_examples_unsaid(self, beat: Beat) -> None:
        """The examples a turn heard to its end offered and never pointed to: not drawn."""
        for example in self.engine.examples_unsaid(beat):
            self._brain("example_unsaid", example=example, beat=beat.kind,
                        target=beat.target_id)

    async def _put_owed_cases(self, *, why: str) -> None:
        """The cases this turn offered that its words never led to go up now, each under
        its part's heading: right before the question on them (``why="question"``), or at
        the turn's end when no question line went up (``why="turn end"``: a check put as
        an instruction, a hand-over cut), so the floor never opens on a case that is not on
        the board. Live, 5 Nov 2026 (session 99897a8e): a check put as an instruction drew
        no question line, and its case, up at the turn's start, was out of sight."""
        beat = self.current
        if beat is None or not beat.cases:
            return
        turn = self._turn
        if turn is not None and turn.steering:
            return  # a turn that agrees to a move writes nothing
        for case in beat.cases:
            if case.id in self.engine.revealed:
                continue
            item = self.engine.reveal(beat, case.id)
            if item is None:
                continue
            self._brain("case_owed", case=case.id, why=why, beat=beat.kind,
                        target=beat.target_id)
            try:
                async with self._together():
                    owner = self.engine.target_of_board(item.id)
                    if owner is not None:
                        await self._head(owner.id, title_of(owner))
                    drawn = await self._draw(item, token=item.id)
            except Exception as error:  # noqa: BLE001 - a case never stops the lesson
                log.warning("owed case %s not drawn session=%s: %s", item.id, self.session_id,
                            error)
                drawn = False
            if not drawn:
                self.engine.revealed.discard(item.id)

    def _points_to_case(self, sentence: str) -> bool:
        """Whether ``sentence`` points to a case the turn hands over on, by the case's token
        (``LessonEngine.case_points``): the turn's hand-over is what follows it."""
        beat = self.current
        if beat is None or not (beat.waits or self._reasks) or not self._beat_question():
            return False
        return points_to_case(sentence, self.engine.case_points(beat, reasks=self._reasks))

    def _mark_handover(self, text: str) -> str:
        """The turn's last words with ``[[ask]]`` before the hand-over question when the
        model wrote no ask mark: a turn that waits for an answer and ends on a question
        sentence has that sentence drawn as spoken, in the model's words (TCY: every
        question the tutor asks is on the board; live, 18 Oct 2026: no mark, no line). A
        live check handed over as an instruction, in a turn that asks no question, has its
        last sentence drawn (``turns.handover_marked``)."""
        beat = self.current
        if beat is None or not (beat.waits or self._reasks) or not self._beat_question():
            return text
        marked, asked = handover_marked(
            text, before=self._turn_text, personal=not self.engine.followup_refused(beat),
            instruction=hands_over_live(beat, reasks=self._reasks),
            cases=self.engine.case_words(beat, reasks=self._reasks),
            points=self.engine.case_points(beat, reasks=self._reasks),
        )
        if asked:
            self._asked_as_spoken = asked
            self._brain("ask_marked", text=asked, source="as spoken")
        return marked

    def _rows_by_words(self, text: str) -> str:
        """``text`` with a row token in front of each sentence that says the words of a
        row of the list being written (``board_speech.RowWriter``); each is logged with
        its sentence, so the ledger shows the row the way a model-written token would."""
        before = len(self._rows.said)
        text = "".join(self._rows.feed(sentence) for sentence in sentences_of(text))
        for token, sentence in self._rows.said[before:]:
            self._brain("row_said", token=token, text=sentence)
        return text

    def _rings_said(self, text: str) -> str:
        """``text`` without each ring whose sentence, after the mark, does not say the
        feature it names (``chart_rings.rings_unsaid``): a ring on a bar the sentence is not
        about is worse than none. The ring mark is silent, so nothing said changes. Each is
        logged ``ring_unsaid``."""
        kept = ""
        for sentence in sentences_of(text):
            sentence, dropped = rings_unsaid(sentence, self._chart_feature)
            for name, reason in dropped:
                self._brain("ring_unsaid", name=name, reason=reason)
            kept += sentence
        return kept

    def _chart_feature(self, name: str) -> Any:
        """The plan's chart feature of that name, on whichever chart has it; None when none
        does."""
        for item in self.blueprint.media:
            feature = item.chart.feature(name) if item.chart is not None else None
            if feature is not None:
                return feature
        return None

    def _rows_said(self, text: str) -> str:
        """``text`` without the row tokens that have no sentence of their own: the row
        is not drawn and is logged, so the step's next card lists it as still to write.
        A row token the model's own sentence follows is left for the board as it is."""
        text, bare = rows_unsaid(text)
        for token, reason in bare:
            self._brain("row_unsaid", token=token, reason=reason)
        return text

    # -- a task's listening (ADR-048) -----------------------------------------------

    def _withholds(self, text: str, *, whole: bool = False) -> bool:
        """Whether ``text`` would give away what the task on the floor still hides."""
        return bool(self._withheld_reason(text, whole=whole))

    def _withheld_reason(self, text: str, *, whole: bool = False) -> str:
        """Why ``text`` may not be said or drawn now, "" when it may: it gives away what
        the task on the floor still hides ("before the reveal"), or the answer the next
        beat puts up whole, which is not drawn yet ("not on the board yet": a closing
        feedback with ``answer_follows``)."""
        beat = self.current
        if beat is None or beat.task is None:
            return ""
        answered = getattr(self.engine, "task_answered_items", None)
        if callable(answered):
            items = answered(beat.task, beat.task_item)
            # The attempt is still open on a clarification, a hint or an elicitation:
            # only an advance or a correction closes it and permits the reveal.
            clarifying = (
                beat.decision is not None and beat.decision.action not in ("advance", "correct")
            )
            secrets = task_hidden_secrets(
                beat.task, phase=beat.task_phase, answered_items=items, clarifying=clarifying,
            )
            if reveals(text, secrets, whole=whole):
                return "before the reveal"
            if beat.answer_follows and reveals(text, task_hidden_secrets(
                beat.task, phase=beat.task_phase, answered_items=items, clarifying=clarifying,
                shown=False,
            ), whole=whole):
                return "not on the board yet"
            return ""
        before_reveal = beat.task_phase in _UNREVEALED_PHASES or beat.task.reveal == "never"
        if before_reveal and reveals(text, task_secrets(beat.task), whole=whole):
            return "before the reveal"
        return ""

    def _engine_call(self, name: str, text: str, *, item: int | None = None) -> Any:
        """A task entry point of the engine, by name; ``on_learner`` stands in until the
        engine has it, so a lesson is taught either way."""
        method = getattr(self.engine, name, None)
        if callable(method):
            return method(text, item=item) if item is not None else method(text)
        self._brain("adapter_missing", name=name, fallback="on_learner")
        return self.engine.on_learner(text)

    def _stop_listening(self) -> None:
        self._cancel_timer()
        self._listen_after_media = None
        self._listening_for_media = False
        if self.listening.armed:
            self.listening.disarm()

    def _cancel_timer(self) -> None:
        if self._listen_timer is not None and not self._listen_timer.done():
            self._listen_timer.cancel()
        self._listen_timer = None

    def _arm_timer(self) -> None:
        """Sleep until the listener could next have something to say, then ask it."""
        self._cancel_timer()
        wait = self.listening.wait_seconds()
        if wait is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._listen_timer = loop.create_task(self._listen_wait(wait))

    async def _listen_wait(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))
        self._listen_timer = None
        # Ending the listening hands the attempt on for its answer: a failure there would
        # leave the learner waiting in silence.
        self._schedule(self.speaking(self._listen_tick(), what="listen", answered=True))

    async def _listen_tick(self) -> None:
        if not self.listening.armed or self.state.paused:
            return
        reason = self.listening.due()
        if reason is None:
            self._arm_timer()
            return
        await self._end_listening(reason)

    def _stimulus_recording(self, task: Task | None, item: int) -> str:
        """The asset id of the stimulus recording the learner has not played yet, or ""."""
        if task is None:
            return ""
        known = self.blueprint.media_by_id()
        ids = list(task.stimulus.media)
        if 0 <= item < len(task.items):
            ids.extend(task.items[item].media)
        for media_id in ids:
            media = known.get(media_id)
            if media is not None and media.kind == "audio" and media.asset_id not in self._played:
                return media.asset_id
        return ""

    def _arm_listening(self, mode: str, task: Task | None, item: int, phase: str) -> bool:
        """Listen as the beat asks, now, or once the stimulus recording has been heard.
        True when the task owns the floor from here; False for the lesson's own turns."""
        if mode not in TASK_LISTEN_MODES:
            return False
        waits_for = self._stimulus_recording(task, item)
        if waits_for:
            self._listen_after_media = (mode, task, item, phase)
            self._brain(
                "listen_waits_media", mode=mode, task=task.id if task else None, asset=waits_for,
            )
            return True
        respond, prepare = task_window(task, mode)
        self.listening.arm(mode, respond_seconds=respond, prepare_seconds=prepare, item=item)
        self._brain(
            "listen_armed",
            mode=mode,
            task=task.id if task is not None else None,
            kind=task.kind if task is not None else None,
            phase=phase or None,
            item=item,
            respond=respond or None,
            prepare=prepare or None,
            window=self.listening.window_seconds() or None,
            carried=self.listening.elapsed() or None,
        )
        if mode == LISTEN_PREPARE:
            self._brain("prepare_started", seconds=self.listening.window_seconds())
        self._arm_timer()
        return True

    def heard_voice(self, text: str) -> bool:
        """A learner voice segment landed. True when the task's listening took it (the
        session generates nothing for it); False when it is a lesson turn as usual."""
        if not self.listening.armed:
            return False
        mode = self.listening.mode
        outcome = self.listening.heard(text)
        self._brain(
            "listen_heard",
            mode=mode,
            chars=len(text),
            segments=self.listening.segments,
            outcome=outcome,
            elapsed=self.listening.elapsed(),
        )
        if outcome == VOICE_IGNORED:
            return True
        if outcome is not None:
            self._schedule(
                self.speaking(self._end_listening(outcome), what="attempt", answered=True)
            )
            return True
        if self.listening.collects:
            self._arm_timer()
            return True
        return False

    @property
    def answering(self) -> bool:
        """The learner may be answering an open question of the tutor's: the lesson has
        started, the engine's floor holds the question (``LessonEngine.answering``), and no
        task is listening by its own rules. The session holds a pause in their words
        longer then (``turn_taking.endpointing_delays``)."""
        return (
            self.started and not self.listening.armed
            and bool(getattr(self.engine, "answering", False))
        )

    def learner_speaking(self) -> None:
        self._learner_voice = True
        self._cancel_presence()
        if self.listening.armed:
            self.listening.speaking()
            self._arm_timer()

    def learner_quiet(self) -> None:
        self._learner_voice = False
        if self.listening.armed:
            self.listening.quiet()
            self._arm_timer()
        else:
            # Their voice stopped and no turn came of it (a cough, a word the recogniser
            # dropped): the quiet period starts again.
            self._arm_presence()

    async def _end_listening(self, reason: str) -> None:
        """The task's listening is over for ``reason``: the engine is told what came of it."""
        if not self.listening.armed:
            return
        mode, item = self.listening.mode, self.listening.item
        elapsed = self.listening.elapsed()
        delivery = self.listening.delivery(reason)  # a monologue's timing, else None
        text = self.listening.disarm()
        self._cancel_timer()
        beat = self.current
        task = beat.task if beat is not None else None
        phase = beat.task_phase if beat is not None else ""
        if mode == LISTEN_PREPARE:
            self._brain("prepare_ended", why=reason, elapsed=elapsed)
            method = getattr(self.engine, "prepare_window_ended", None)
            next_beat = method(reason=reason) if callable(method) else None
            if next_beat is None and not callable(method):
                self._brain("adapter_missing", name="prepare_window_ended", fallback="perform now")
            if isinstance(next_beat, Beat):
                await self.begin(next_beat)
                return
            # The performance is listened for on this beat, as the task answers.
            self._arm_listening(perform_mode(task), task, item, "perform")
            if reason == ENDED_SPEECH and text:
                if self.listening.collects:
                    self.listening.carry_voice()  # timed from when they began
                    self.listening.heard(text)  # the words that ended the window open it
                    self._arm_timer()
                else:
                    await self._finish_attempt(text, "on_performance")  # a short answer
            return
        if mode == LISTEN_MONOLOGUE:
            self._brain(
                "monologue_ended",
                why=reason,
                words=len(text.split()),
                elapsed=elapsed,
                phase=phase,
                spoke=delivery.spoke if delivery is not None else None,
                start=delivery.start if delivery is not None else None,
                pause=delivery.pause if delivery is not None else None,
            )
            await self._finish_attempt(text, "on_performance", delivery=delivery)
            return
        if mode == LISTEN_ITEMS:
            self._brain("item_taken", item=item, chars=len(text), why=reason)
            await self._finish_attempt(text, "on_item_answer", item=item)
            return
        if mode == LISTEN_TYPED:
            self._brain("typed_ended", why=reason, chars=len(text), elapsed=elapsed)
            await self._finish_attempt(text, "on_performance")

    async def _finish_attempt(
        self, text: str, call: str, *, item: int | None = None, delivery: Delivery | None = None,
    ) -> None:
        """Hand the attempt to the engine and speak the beat that answers it. The words
        were kept out of the conversation while they were gathered, so they ride the
        generation as its user input. Paused, nothing is said; the resume says the beat.
        ``delivery``: the attempt's measured timing, carried by its grade beat to the
        feedback card (``Beat.delivery``). A card that cannot be built, or a reply that cannot
        be started, goes to the turn's boundary in the learner's turn, as a spoken turn's
        does."""
        try:
            card = self.user_turn(text, attempt=call, item=item)
        except Exception as error:
            if not self._generation_failed(
                "card", error, self.turns.current, None, answered=True,
            ):
                raise
            return
        if card is None:
            return  # a stale callback: the engine had no turn for it
        turn = self.turns.current
        try:
            beat = self.current
            if (
                delivery is not None and beat is not None and beat.task is not None
                and beat.task_phase == "grade" and beat.grades
            ):
                self.current = replace(beat, delivery=delivery)
            if text:
                await self._start_reply(card, user_input=text)
            else:
                await self._start_reply(card)
        except Exception as error:
            if not self._generation_failed("reply", error, turn, self.current, answered=True):
                raise

    def media_started(self, asset_id: str) -> None:
        """The learner pressed play: a task's clock stops while the recording plays."""
        self._cancel_presence()
        beat = self.current
        in_task = beat is not None and beat.task is not None
        self._brain(
            "task_media" if in_task else "media_play",
            asset=asset_id,
            state="playing",
            task=beat.task.id if in_task else None,
            listening=self.listening.mode or None,
        )
        if self.listening.armed and not self.listening.paused:
            self._cancel_timer()
            self.listening.pause()
            self._listening_for_media = True

    async def media_ended(self, asset_id: str) -> None:
        """The recording ended: the beat it held back is spoken, the listening it gates
        begins, or the clock it stopped runs on."""
        self._played.add(asset_id)
        beat = self.current
        in_task = beat is not None and beat.task is not None
        self._brain(
            "task_media" if in_task else "media_play",
            asset=asset_id,
            state="ended",
            task=beat.task.id if in_task else None,
            deferred=self._deferred.kind if self._deferred is not None else None,
            arms=self._listen_after_media[0] if self._listen_after_media else None,
        )
        if self._listening_for_media and self.listening.armed:
            self._listening_for_media = False
            self.listening.resume()
            self._arm_timer()
        deferred, self._deferred = self._deferred, None
        if deferred is not None:
            await self.begin(deferred)
            return
        pending, self._listen_after_media = self._listen_after_media, None
        if pending is not None and not self.state.paused:
            self._arm_listening(*pending)

    def _pause_before(self, sentence: str, *, first: bool) -> None:
        """Ask the voice for a beat of silence before ``sentence`` when it is the question
        the turn hands over on, or the first point of a part the turn has just moved into
        (TCY: "more natural pauses between sections"), or the words after an example of
        the tutor's own, which goes up once the words before it are heard: those words
        wait ``canvas.showLeadMs`` for it. A turn's first sentence already follows a
        silence, so it is never given another."""
        if first or not sentence.strip():
            return
        beat = self.current
        owes = bool(_ASK_MARKER.search(sentence))
        for token in _BOARD_MARKER.findall(sentence):
            owner = self.engine.target_of_board(token.strip())
            if owner is None or beat is None or owner.id == beat.target_id:
                continue
            if owner.id not in self._paused_for:
                self._paused_for.add(owner.id)
                owes = True
        if _opens_with_example(sentence):
            PAUSES.before(sentence, ms=SHOW_LEAD_MS)
        elif owes:
            PAUSES.before(sentence)

    async def _spoken(
        self, chunks: AsyncIterator[Any], *, labelled: bool = False, lenient: bool = False,
        evidence: Callable[[], Any] | None = None,
    ) -> AsyncIterator[Any]:
        """The model output once its headers are read and praise is gated. Nothing is cut
        by its shape: a re-ask, a hint, a remark or a feeling end where the model ends them,
        the card having asked for the question last, and no sentence is dropped for its
        length, its name or its likeness to one said before (user decision, 14 Oct 2026:
        "these cuts we should remove"). The one cut left is a request to move, agreed in one
        sentence before code moves the lesson."""
        # Every generation starts clean: a flag left from the turn before hid every later
        # question from the board.
        self._turn_text = ""
        self._heard_text = ""
        self._audible = ""
        self._asked_this_turn = False
        self._asked_as_spoken = ""
        self._reasks = False
        self._short_ask = False
        # What this generation decided is kept here, not on the lesson: another turn that
        # starts while this one is still streaming must not change it mid-sentence.
        turn = _Stream()
        turn.evidence = evidence
        self._turn = turn
        spoken = ""
        async for chunk in self._graded(
            _normalised(chunks), turn, labelled=labelled, lenient=lenient,
        ):
            text = _content(chunk)
            if text is None:
                yield chunk
                continue
            if turn.agree_only:
                # One sentence of agreement; the move is the next beat, by code.
                whole = agreement_only(spoken + text)
                say = whole[len(spoken) :]
                spoken += say
                self._turn_text += say
                if say:
                    yield _with_content(chunk, say)
                if len(whole) < len(spoken + text) or whole.rstrip().endswith(
                    (".", "!", "?"),
                ):
                    return
                continue
            self._turn_text += text
            yield chunk

    async def _graded(
        self, chunks: AsyncIterator[Any], turn: _Stream | None = None, *,
        labelled: bool = False, lenient: bool = False,
    ) -> AsyncIterator[Any]:
        turn = turn if turn is not None else _Stream()

        beat = self.current
        # A header block the model writes again further on, past the opening one, is never
        # speech, and its values are logged and change nothing (``LateHeaders``).
        late = LateHeaders(self._late_header)
        last: Any = None
        # A turn that listens opens with an INTENT line even when it proposes no tone (the
        # ask-for-more beat): its headers are read here too, never spoken (13 Oct 2026: a
        # live session said "INTENT: answer" aloud).
        if beat is None or not labelled and not (
            beat.grades or beat.listens or beat.kind in TONE_BEATS
        ):
            async for chunk in chunks:
                text = _content(chunk)
                if text is None:
                    yield chunk
                    continue
                last = chunk
                if kept := late.feed(text):
                    yield _with_content(chunk, kept)
            if last is not None and (tail := late.flush()):
                yield _with_content(last, tail)
            return
        hold = int(TONES["headerHoldChars"])
        head = ""
        # An ACK answers a question with no right answer: nothing in it may say "correct".
        praise_allowed = beat.allows_praise and not beat.grades and beat.kind != "ack"
        decided = False
        pending = ""
        gate = None
        async for chunk in chunks:
            text = _content(chunk)
            if text is None:
                yield chunk
                continue
            last = chunk
            if not decided:
                head += text
                if _headers_open(head, hold=hold):
                    continue
                decided = True
                text, praise_allowed, overruled = self._read_headers(beat, head, turn)
                if overruled:
                    return
                self._evidence_due(turn)
                await self._prepare_unless_steering(beat, turn)
            text = late.feed(text)
            if labelled:
                from tutor_agent.expression import ExpressionGate

                if gate is None:
                    gate = ExpressionGate(praise_allowed=praise_allowed, lenient=lenient)
                kept = gate.feed(text)
                if kept:
                    # A closed span is a complete sentence. Preserve a separator so
                    # the ordinary sentence streamer need not await the next span.
                    # Unlabelled words may go on mid-word in the next chunk, so nothing
                    # goes after them (live, 3 Nov 2026: "As ha", "multif aceted").
                    gap = "" if kept[-1:].isspace() or gate.mid_words else " "
                    yield _with_content(chunk, kept + gap)
                continue
            if praise_allowed:
                yield _with_content(chunk, text)
                continue
            pending += text
            # Praise is judged a sentence at a time: a sentence that is nothing but praise
            # is dropped whole, and a sentence that says anything else is kept whole.
            while (cut := _sentence_end(pending)) >= 0:
                end = cut + 1
                while end < len(pending) and pending[end].isspace():
                    end += 1
                if end == cut + 1:
                    break  # the sentence's gap has not streamed yet: wait for it
                sentence, pending = pending[: cut + 1], pending[end:]
                kept = self._filtered(sentence, praise_allowed)
                if kept.strip():
                    yield _with_content(chunk, kept + " ")
        if not decided and head and last is not None:
            # The stream ended inside the held headers: read what there is.
            pending, praise_allowed, overruled = self._read_headers(beat, head, turn)
            if overruled:
                return
            self._evidence_due(turn)
            await self._prepare_unless_steering(beat, turn)
            pending = late.feed(pending)
            if labelled:
                from tutor_agent.expression import ExpressionGate

                gate = ExpressionGate(praise_allowed=praise_allowed, lenient=lenient)
                kept = gate.feed(pending)
                pending = ""
                if kept:
                    yield _with_content(last, kept if kept[-1:].isspace() else kept + " ")
        # What the late-header reader still held: a value or a name the stream ended in.
        rest = late.flush() if last is not None else ""
        if labelled:
            from tutor_agent.expression import ExpressionProtocolError

            if gate is None:
                raise ExpressionProtocolError("expression generation was empty")
            if rest and (kept := gate.feed(rest)):
                yield _with_content(last, kept)
            # A lenient gate releases an unfinished speech span here; a strict one raises.
            tail = gate.flush()
            if tail.strip() and last is not None:
                yield _with_content(last, tail)
            if not gate.has_content:
                raise ExpressionProtocolError("expression contained no permitted speech")
            return
        pending += rest
        if pending.strip() and last is not None:
            kept = self._filtered(pending, praise_allowed)
            if kept.strip():
                yield _with_content(last, kept)

    # -- the evidence reader (REDESIGN 3.5) ---------------------------------------------

    def _evidence_due(self, turn: _Stream) -> None:
        """The turn's INTENT line has been read and it goes on to be spoken: the evidence
        reader the generation was given starts now, once. It never stops the turn."""
        start, turn.evidence = turn.evidence, None
        if start is None:
            return
        try:
            start()
        except Exception as error:  # noqa: BLE001 - the reader never stops a turn
            log.warning("evidence reader not started session=%s: %s", self.session_id, error)

    def reads_evidence(self, beat: Beat | None) -> bool:
        """Whether the turn answering ``beat`` gets the evidence reader: a content turn of
        the learner's in a lesson stage (a reply, an aside, an answer to an ungraded
        question, a request to see the material). Not a turn the private assessment or the
        opening's private reading already read (their credits come with them), not a task,
        and not presence, a request to hear the words again or to move the lesson, whose
        intent the model has already read."""
        if beat is None or not beat.listens or beat.assessment is not None:
            return False
        if beat.task is not None or self.engine.stage == "task":
            return False
        intent = self._intent
        if intent in (*PRESENCE_INTENTS, "again"):
            return False
        return intent not in STEERING_INTENTS or intent == "show_source"

    def read_evidence(self, turn: int, read: Callable[[str], Awaitable[str]]) -> bool:
        """Start the evidence reader for learner turn ``turn``: its private request
        (``response.evidence_request``: the open criteria and the learner's words; None when
        nothing is open or the lesson is in a task) is read by ``read``, a metered private
        call, beside the turn's expression and off every lane (``TurnOrdered``). Its credits
        are applied on the turn lane in turn order (``_credit``). False when nothing starts."""
        if self.evidence.started(turn) or not self.reads_evidence(self.current):
            # Once a turn: asking again would have the engine note newer words for it.
            return False
        try:
            request = lesson_response.evidence_request(self.engine, turn)
        except Exception as error:  # noqa: BLE001 - the reader never stops a turn
            log.warning("evidence request not built session=%s: %s", self.session_id, error)
            return False
        if not request:
            return False
        started = self.evidence.start(turn, self._read(turn, request, read))
        if started:
            beat = self.current
            self._brain(
                "evidence_started", turn_id=turn, beat=beat.kind if beat else None,
                intent=self._intent,
            )
        return started

    async def _read(self, turn: int, request: str, read: Callable[[str], Awaitable[str]]) -> str:
        started = time.monotonic()
        raw = await read(request)
        self._brain(
            "llm", phase="evidence", turn_id=turn, chars=len(raw),
            seconds=round(time.monotonic() - started, 2),
        )
        return raw

    async def _credit(self, turn: int, raw: str) -> None:
        """The evidence reader's reading of learner turn ``turn``, on the turn lane after
        every earlier turn's: its credits (``response.accept_credits``, which keeps only
        quotes of the learner's own words) applied with ``engine.credit``, which changes
        nothing a credit already did. A turn the session has moved past still counts."""
        credits = tuple(lesson_response.accept_credits(self.engine, raw, turn))
        if credits:
            self.engine.credit(credits, turn)
            self._persist()
        self._brain(
            "evidence", turn_id=turn, current=self.turns.current, credits=len(credits),
            criteria=[str(getattr(c, "criterion_id", "")) for c in credits] or None,
            kinds=sorted({str(getattr(c, "kind", "")) for c in credits}) or None,
        )

    async def close_evidence(self) -> None:
        """The session is ending: readings still under way are cancelled."""
        await self.evidence.close()

    async def _prepare_unless_steering(self, beat: Beat, turn: _Stream | None) -> None:
        """Once the header lines are read: what the turn goes on to teach goes up before
        it is spoken (``prepare_turn``), unless the turn only agrees to a move, which draws
        nothing of the step it was leaving or of where it goes. Only a turn that answers
        the learner needs it: a beat code started had its board and media from ``begin``."""
        if not beat.listens:
            return
        if turn is not None and turn.agree_only:
            if turn.steering and (beat.auto_reveal or beat.media or beat.then is not None):
                self._brain(
                    "board_withheld", beat=beat.kind,
                    items=[item.id for item in beat.auto_reveal] or None,
                    reason="the turn agrees to a move; nothing of the next step is drawn",
                )
            return
        try:
            await self.prepare_turn(beat)
        except Exception as error:  # noqa: BLE001 - the board never stops the turn's speech
            log.warning("turn not prepared session=%s: %s", self.session_id, error)

    def _filtered(self, sentence: str, praise_allowed: bool) -> str:
        """``sentence`` as the voice gets it: dropped when it is nothing but praise on a
        turn that may not praise, and its stray emphasis marks reduced to their words.
        No word inside a sentence is removed."""
        from tutor_agent.praise import strip_praise

        base = sentence if praise_allowed else strip_praise(sentence, name=self.learner_name)
        if base != sentence:
            self._brain("praise_stripped", before=sentence, after=base)
        return without_stray_marks(base)

    def _late_header(self, header: str, value: str) -> None:
        """A header line written past the opening block: never spoken, and its value
        changes nothing; the opening block's stands. Logged for the trace."""
        self._brain("header_late", header=header.rstrip(":"), value=value or None)

    def _read_headers(
        self, beat: Beat, head: str, turn: _Stream | None = None
    ) -> tuple[str, bool, bool]:
        """``(speech so far, praise allowed, overruled)`` once the header lines are complete."""
        verdict: str | None = None
        # The header lines are read in whatever order the model wrote them.
        found, speech = opening_headers(head)
        if beat.listens:
            # What the model read in the learner's words; the engine needs it before it
            # decides the verdict, and acts on it once the turn is spoken.
            self._intent = (
                beat.assessment.intent if beat.assessment is not None else parse_intent(head)[0]
            )
            self._intent_target = (
                beat.assessment.navigation_target if beat.assessment is not None
                else parse_intent_target(head)
            )
            self.engine.note_intent(self._intent)
        if beat.grades:
            said = (
                beat.assessment.verdict if beat.assessment is not None else parse_verdict(head)[0]
            )
            self._verdict = said
            verdict = (
                "question" if beat.decision.verdict == "uncertain" else beat.decision.verdict
            ) if beat.decision is not None else self.engine.decide(said, beat)
            record_verdict(self._trace, said=said, kept=verdict, answer=self.engine.pending_answer)
            if (
                beat.assessment is None
                and said == "correct" and verdict != "correct"
                and self._intent not in (*PRESENCE_INTENTS, "chat")
            ):
                # Presence is code's own turn and a remark's is a word back with the
                # question still open, so a verdict the model wrote on either is noise,
                # not feedback to cancel.
                log.info(
                    "verdict overruled said=correct kept=%s session=%s", verdict, self.session_id
                )
                intent_line = self._intent_header() if self._intent else ""
                _result, probe = self.engine.after_tutor(
                    beat, f"{intent_line}{VERDICT_PREFIX} correct\n"
                )
                self.queue(self.begin(probe), what="probe")
                return "", False, True
        if beat.listens and self._intent == "again":
            # "Say that again": nothing of this generation is spoken or drawn; code says the
            # last words once more (``engine.say_again``), and the floor stays where it was.
            _result, again = self.engine.after_tutor(beat, self._intent_header())
            if again is not None:
                # It answers the learner, as the private assessor's "again" does
                # (``play_script``): a failure before the words go out is recovered aloud.
                self.queue(self.begin(again), what="replay", speaks=True, answered=True)
            return "", False, True
        if (
            beat.assessment is None and beat.listens
            and self._intent in PRESENCE_INTENTS and self.engine.presence_open(beat)
        ):
            # A greeting, a filler, a remark or a fragment while the question is open:
            # nothing of this generation is spoken; a short scripted line answers it and
            # the question stays open (``acknowledge_presence``).
            self.engine.after_tutor(beat, self._intent_header())
            self.acknowledge_presence(self._intent)
            return "", False, True
        proposed = parse_tone(head)[0]
        self._voice(beat, verdict, proposed)
        self._reasks = self.engine.stops_at_question(beat, verdict)
        self._short_ask = short_ask(beat, verdict, self._reasks)
        if turn is not None:
            # One sentence and stop: a request to move, or the result of a quick check on
            # a part they claimed; what comes next is code's beat, never this turn's. A
            # request to move is made here, the moment its INTENT line is read
            # (``LessonEngine.steers``), so words spoken over the agreement land on the new
            # place.
            turn.steering = self.engine.steers(self._intent, self._intent_target)
            turn.agree_only = turn.steering
            self._brain(
                "turn_shape",
                beat=beat.kind,
                intent=self._intent,
                target=self._intent_target or None,
                verdict_said=self._verdict,
                verdict_kept=verdict,
                tone_proposed=proposed,
                tone=self.tone,
                agree_only=turn.agree_only,
            )
        if not found:
            # No header at all: the model's text passes through untouched, unless the
            # stream ended inside the first header's name ("TON"), which is never speech.
            speech = past_markers(head)[0] if header_fragment(head) else head
        else:
            speech = _keep_gap(speech, head)
        from tutor_agent.expression import expression_praise_allowed

        allowed = expression_praise_allowed(beat, verdict)
        return speech, allowed, False


def _ink_marks(item: BoardItem) -> list[dict[str, str]]:
    """The marks an item is written with: only a note the tutor wrote itself carries its
    own. A compiled plan's highlight is never drawn with the item's ink, where it went up
    with no word about it and looked random (TCY #23): the card names it as the item's KEY
    words, and the tutor lights it with ``[[highlight: ...]]`` in the sentence that says
    why it matters (``prompts._key_words``)."""
    return item.marks() if item.id.startswith(ADHOC_ID) else []


def _keep_gap(rest: str, head: str) -> str:
    """Header parsing trims; a chunk boundary after a word must keep its trailing space."""
    return rest + " " if rest and head[-1:].isspace() else rest


def _headers_open(head: str, *, hold: int) -> bool:
    """Whether more text is needed before the turn's opening header block can be read.

    Every header line of the protocol (``HEADER_PREFIXES``) the model writes there is read,
    whether or not the beat asked for it (live, 3 Nov 2026, Claude: a teaching turn opened
    "INTENT: teach", the hold looked only for the TONE line a teaching card asks for and
    ended on the chunk "INTENT: te", and "ach VERDICT: none TONE: cheerful" was spoken).
    The lines may come in any order, with markers or span tags around them. The block
    stays open while the line being streamed could still grow into a header, and after a
    complete one until the next line shows it is none: it ends at the first character
    that cannot begin a header line."""
    text = head
    while True:
        # Markers ([[taught: t4]]) and span tags (<speech>) are content; header lines may
        # follow them, so the block stays open while one is still streaming in.
        text = past_markers(text)[1]
        if syntax_streaming(text):
            return True
        line, newline, rest = text.partition("\n")
        if not newline:
            # Nothing past the block yet, or a partial line: still a header in the making?
            return not line.strip() or any(
                could_be_header(line, p) and len(line) < len(p) + hold for p in HEADER_PREFIXES
            )
        if header_at(line) is None:
            return False
        text = rest


async def _normalised(chunks: AsyncIterator[Any]) -> AsyncIterator[Any]:
    """Board ids with single brackets become [[id]] before the marker scanner sees them, and
    Hindi written in Devanagari becomes Latin letters before the voice or the board does."""
    normaliser, script = TokenNormaliser(), Romaniser()
    last: Any = None
    async for chunk in chunks:
        text = _content(chunk)
        if text is None:
            yield chunk
            continue
        last = chunk
        if released := normaliser.feed(script.feed(text)):
            yield _with_content(chunk, released)
    if last is not None and (tail := normaliser.feed(script.flush()) + normaliser.flush()):
        yield _with_content(last, tail)
    if script.written_out:
        log.info("devanagari in a tutor turn written out in latin runs=%d", script.written_out)


def _content(chunk: Any) -> str | None:
    if isinstance(chunk, str):
        return chunk
    delta = getattr(chunk, "delta", None)
    return getattr(delta, "content", None) if delta is not None else None


def _with_content(chunk: Any, text: str) -> Any:
    if isinstance(chunk, str):
        return text
    delta = chunk.delta.model_copy(update={"content": text})
    return chunk.model_copy(update={"delta": delta})


_ASK_MARKER = re.compile(r"\[\[\s*ask(?:\s*:[^\]]*)?\s*\]\]", re.IGNORECASE)
_BOARD_MARKER = re.compile(r"\[\[([^\]:]+)\]\]")
_EXAMPLE_MARKER = re.compile(r"\[\[\s*" + EXAMPLE_TOKEN + r"\s*:[^\]]*\]\]", re.IGNORECASE)


def _opens_with_example(sentence: str) -> bool:
    """Whether ``sentence`` is the one after an example of the tutor's own: its
    ``[[example: ...]]`` comes before any word of it."""
    found = _EXAMPLE_MARKER.search(sentence)
    return found is not None and not unmarked(sentence[: found.start()]).strip()


def _sentence_end(text: str) -> int:
    for index, char in enumerate(text):
        if char in ".!?" and (index + 1 == len(text) or text[index + 1].isspace()):
            return index
    return -1
