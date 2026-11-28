"""One LiveKit room taught by ``LessonEngine``.

The launch names the prepared lesson the session is pinned to. The worker loads it by
reference, builds the speech pipeline around LiveKit's ``AgentSession``, and hands the
teaching to ``tutor_agent.lesson.live.LiveLesson``. Everything in here that is not the
lesson is transport: captions, the board, uploads, the checkpoint, cost metering, the
deadline and the session-end record.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from pydantic import ValidationError

from tutor_agent.board_source import InkRun, board_source, board_source_fields
from tutor_agent.config import Settings
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.cost_trace import CostTrace
from tutor_agent.cursor import CHECKPOINT_DONE, LessonCursorState, SessionMemory
from tutor_agent.dev_trace import DevTrace, record_blueprint, record_paragraphs
from tutor_agent.dev_transcript import append_turn, start_board_ledger, stop_board_ledger
from tutor_agent.envelopes import StudentAction
from tutor_agent.ink_markers import INK_VISUAL, MarkerScanner
from tutor_agent.latency import TurnLatency
from tutor_agent.launch import AgentDispatchHandoff
from tutor_agent.lesson.prompts import THINKING_LINE
from tutor_agent.limits import (
    CANVAS,
    COST,
    DATACHANNEL,
    ENUMS,
    LESSON,
    LIVEKIT,
    MATERIALS,
    SESSION,
)
from tutor_agent.plugins.llm_selection import build_llm_chain, provider_models
from tutor_agent.plugins.preferences import (
    apply_preferences,
    resolve_preferences,
    session_voice,
)
from tutor_agent.ports import LessonPlan, LessonStep, LessonUnit
from tutor_agent.publish import (
    BARGE_IN_STUDENT_SPEECH,
    SILENT_SEGMENT_DURATION_US,
    TOPIC_CONTROL,
    EnvelopePublisher,
)
from tutor_agent.session_end import ProviderErrorRun, SessionEnding
from tutor_agent.session_lanes import (
    GenerationBoundary,
    LatestTaskOwner,
    SessionLanes,
    SessionTaskOwner,
    _log_callback_failure,
    timed_control,
)
from tutor_agent.speech_markers import (
    UNHEARD_BEFORE_SENTENCE,
    SpeechMarkerTimeline,
    aligned_word_spacing,
    shows_first,
)
from tutor_agent.spoken_text import caption_chunks, caption_stream, markdown_as_released
from tutor_agent.turn_journal import (  # truth lane: the turn journal
    journal_conversation_item,
    journal_tap,
    session_journal,
)
from tutor_agent.turn_metrics import attach as attach_turn_metrics  # truth lane
from tutor_agent.turn_metrics import detach as detach_turn_metrics  # truth lane
from tutor_agent.tutor_language import support_message
from tutor_agent.usage import (
    merge_rows,
    output_reservation,
    price_llm,
    speech_rows,
    usage_rows,
)
from tutor_agent.voice_pauses import PAUSES

log = logging.getLogger("tutor-agent")

#: Usage updates arrive on every provider call; log one in this many.
USAGE_LOG_EVERY = 10

#: What the turn's text goes through on its way to the voice: markdown taken out of each
#: piece the lesson releases, whole and at once (LiveKit's own filter, over the stream, holds
#: each sentence's end until the next begins, and after a board marker the rest of the
#: turn), emoji dropped, and the caption's plain words, which the voice is given.
TTS_TEXT_TRANSFORMS = (markdown_as_released, "filter_emoji", caption_stream)

#: Where a spoken sentence ends, for the ``board_said`` brain line (English and Devanagari).
_SENTENCE_END = re.compile(r"[.!?।॥](?:\s+|$)")

#: From the worker's audio output to the learner's ear: ink drawn as its sentence is
#: heard is published this long after the sentence starts on the playout clock.
PLAYOUT_LEAD_S = float(SESSION["providers"]["speechOut"]["playoutLeadMs"]) / 1000.0
#: The longest span a marker's text is written over, and the longest it is held.
INK_SPAN_MAX_MS = int(CANVAS["inkSpanMaxMs"])
#: What an example of the tutor's own is written over: it is up before the words about it.
SHOW_REVEAL_MS = int(CANVAS["showRevealMs"])

STUDENT_ACTIONS: tuple[str, ...] = tuple(ENUMS["studentActionKind"])


def _enum_member(name: str, enum: tuple[str, ...], enum_name: str) -> str:
    if name not in enum:
        raise KeyError(f"{name!r} is not a member of LIMITS.enums.{enum_name}")
    return name


ACTION_QUIZ_ANSWER = _enum_member("quiz_answer", STUDENT_ACTIONS, "studentActionKind")
ACTION_CONFUSED = _enum_member("confused", STUDENT_ACTIONS, "studentActionKind")
ACTION_DREW = _enum_member("drew", STUDENT_ACTIONS, "studentActionKind")
ACTION_CHAT = _enum_member("chat", STUDENT_ACTIONS, "studentActionKind")
ACTION_LEAVE = _enum_member("leave", STUDENT_ACTIONS, "studentActionKind")
#: The learner's control actions: they run on the control lane, never behind lesson work.
CONTROL_ACTIONS = frozenset({
    _enum_member("pause", STUDENT_ACTIONS, "studentActionKind"),
    _enum_member("resume", STUDENT_ACTIONS, "studentActionKind"),
    ACTION_LEAVE,
})
#: The learner's actions that are a turn of theirs, answered by a generation: their
#: handling is lesson work that starts the session's next generation (``_speaking``).
LEARNER_TURN_ACTIONS = frozenset({ACTION_CHAT, ACTION_CONFUSED, ACTION_DREW})
#: The record's end reason while the learner is in the room, and while they are not.
END_STUDENT = _enum_member("student", tuple(ENUMS["endReason"]), "endReason")
END_DISCONNECTED = _enum_member("disconnected", tuple(ENUMS["endReason"]), "endReason")

#: A lesson takes the time it needs; this is the one bound on its length, from the learner's
#: first join. The launch's duration is TCY's planned length and ends nothing.
SAFETY_STOP_SECONDS = float(SESSION["safetyStopMinutes"]) * float(SESSION["secondsPerMinute"])

#: The learner's words for the "I'm confused" tap: a turn the lesson answers like any other.
CONFUSED_WORDS = "I'm confused. Can you explain that more simply?"
DREW_INPUT = "[The learner drew on the board. Ask them to explain what they drew; do not guess.]"
#: Keys no envelope carries; a payload that has one is dropped whole, as the browser does.
POLLUTING_KEYS = frozenset({"__proto__", "constructor", "prototype"})
#: The chat item that carries the lesson's memory into a generation.
LESSON_MEMORY_ITEM = "lesson-memory"
#: Rides with the learner's words when they share a document: the document's text is kept
#: in the lesson's memory, not in the conversation.
SHARED_DOCUMENT_NOTE = (
    "[The learner attached a document with this message. Its text is the newest entry under "
    "FILES THE LEARNER SHARED in your session memory.]"
)
#: ``STUDENT_ACTION confused`` carries "raised" / "lowered" for the hand-raise toggle.
HAND_RAISED = "raised"
HAND_LOWERED = "lowered"


def learner_first_name(handoff: AgentDispatchHandoff | None) -> str:
    """The name the tutor says aloud: the first token of the display name, or "".

    A voice lesson never reads a full name, and never says a placeholder such as
    "student" back to the learner; an empty result tells the caller to skip the name.
    """
    if handoff is None:
        return ""
    display_name = (handoff.launch.student.display_name or "").strip()
    first = display_name.split()[0] if display_name else ""
    return "" if first.casefold() in {"", "student", "learner", "user"} else first


def _interrupt_now(session: Any) -> Any:
    """Stop the tutor's voice at once, the greeting and the goodbye included: a pause is a
    pause whatever is being said. Returns LiveKit's future (or None) without waiting."""
    interrupt = getattr(session, "interrupt", None)
    if not callable(interrupt):
        return None
    try:
        return interrupt(force=True)
    except TypeError:
        return interrupt()
    except Exception as error:  # noqa: BLE001 - nothing was being said
        log.debug("interrupt found nothing to stop: %s", error)
        return None


async def _start_reply(session: Any, **kwargs: Any) -> Any:
    """Start a model reply and return its handle WITHOUT waiting for playout.

    ``SpeechHandle`` is awaitable, and awaiting it blocks until the audio has
    finished playing; inside the task owner that would stall every caption and
    turn state queued behind it. Test doubles expose a coroutine; that is awaited
    so the double can run.
    """
    handle = session.generate_reply(**kwargs)
    if inspect.iscoroutine(handle):
        handle = await handle
    return handle


class _GreetingPlayback:
    """Own the scripted opener's retries before any teaching turn exists.

    LiveKit can finish a speech handle after emitting a nonrecoverable TTS error,
    or raise while awaiting it. Both paths retry the greeting itself. Ordinary
    lost-turn regeneration would otherwise begin teaching before the icebreaker.
    """

    def __init__(self) -> None:
        self.active = False
        self.failed = False
        self.pending = True
        self.closed = False
        self._can_speak = asyncio.Event()
        self._can_speak.set()
        self._deferred: list[Callable[[], None]] = []

    def pause(self) -> None:
        self._can_speak.clear()

    def resume(self) -> None:
        self._can_speak.set()

    async def wait_ready(self) -> bool:
        await self._can_speak.wait()
        return not self.closed

    def defer(self, callback: Callable[[], None]) -> None:
        """Keep an early learner action off the ordered queue until the opener is heard."""
        if self.closed:
            return
        if self.pending:
            self._deferred.append(callback)
        else:
            callback()

    def complete(self) -> None:
        self.pending = False
        deferred, self._deferred = self._deferred, []
        for callback in deferred:
            callback()

    def close(self) -> None:
        self.closed = True
        self._deferred.clear()
        self._can_speak.set()

    def voice_failed(self) -> bool:
        if not self.active:
            return False
        self.failed = True
        return True

    async def play(self, session: Any, text: str, handles: list[Any]) -> bool:
        retries = int(SESSION["llm"]["lostTurnMaxRetries"])
        self.active = True
        try:
            while True:
                if not await self.wait_ready():
                    return False
                self.failed = False
                handle = None
                try:
                    handle = session.say(text, allow_interruptions=False)
                    handles.append(handle)
                    if inspect.isawaitable(handle):
                        await handle
                    # LiveKit's SpeechHandle completes without raising its stored
                    # generation error. Successful await alone does not prove playout.
                    error = getattr(handle, "exception", None)
                    if callable(error) and error() is not None:
                        self.failed = True
                except Exception as error:  # noqa: BLE001 - a failed greeting is retried
                    self.failed = True
                    log.warning("greeting playout failed: %s", type(error).__name__)
                if self.closed:
                    return False
                if getattr(handle, "interrupted", False) or not self._can_speak.is_set():
                    # A pause or typed interruption is learner control, not a provider
                    # failure. On resume the whole question is asked before opening it.
                    continue
                if not self.failed:
                    return True
                if not retries:
                    return False
                retries -= 1
                log.warning("retrying the scripted greeting; retries left=%s", retries)
        finally:
            self.active = False


def _loop_time() -> float | None:
    """The running loop's clock, or None outside one."""
    try:
        return asyncio.get_running_loop().time()
    except RuntimeError:
        return None


def _interrupt_speech(session: Any) -> Any:
    """Stop whatever the tutor is saying, the greeting included.

    Returns LiveKit's future, which completes once the cut-off speech is in the chat
    context; ``None`` when there is nothing to stop.
    """
    interrupt = getattr(session, "interrupt", None)
    if not callable(interrupt):
        return None
    try:
        return interrupt(force=True)
    except TypeError:  # a test double without the keyword
        return interrupt()
    except RuntimeError as error:  # the session is not running
        log.info("nothing to interrupt: %s", error)
        return None


def _lesson_context(chat_ctx: Any, memory: Any, window: int) -> Any:
    """The context one lesson generation is sent: instructions, the lesson's memory, the
    recent turns and the turn's card (``tutor_agent.lesson.memory.assemble``)."""
    from livekit.agents.llm import ChatMessage

    from tutor_agent.lesson.memory import assemble

    context = chat_ctx.copy()
    context.items = assemble(
        list(context.items),
        memory=memory,
        window=window,
        role=lambda item: str(getattr(item, "role", "")) if item.type == "message" else "",
        make=lambda text: ChatMessage(id=LESSON_MEMORY_ITEM, role="system", content=[text]),
    )
    return context


def _replace_lesson_card(chat_ctx: Any, card: str) -> Any:
    """Replace the final turn card in a private context, preserving shared conversation.

    Assessment JSON and the private assessment request never enter the SDK's history;
    the speaking generation receives only the policy's accepted rendering card.
    """
    context = chat_ctx.copy()
    last = context.items[-1] if context.items else None
    if (
        last is not None
        and getattr(last, "type", "") == "message"
        and str(getattr(last, "role", "")) in ("system", "developer")
        and getattr(last, "id", "") != LESSON_MEMORY_ITEM
        and len(context.items) > 1
    ):
        context.items[-1] = last.model_copy(update={"content": [card]})
    else:
        context.add_message(role="system", content=card)
    return context


def _seconds(value: float | None) -> float | None:
    """A brain line's seconds: two places, or None (the field left out)."""
    return None if value is None else round(value, 2)


def _number(value: Any) -> float | None:
    """A measured time LiveKit reported, or None for anything that is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if value >= 0 else None


def _request_save(state: Any) -> None:
    """Ask for a checkpoint save at a turn's boundary, at once: never waited on
    (``checkpoint.CheckpointWriter``)."""
    request = getattr(state, "save_at_turn", None) or getattr(state, "request_save", None)
    if callable(request):
        request()


def record_selected_turn(state: Any, beat: Any) -> None:
    """The development trace of the turn the private assessment selected. Diagnostics read
    optional state and never raise: a turn with no assessment (a request for the question
    again) records only that it has none."""
    from tutor_agent.dev_trace import record_decision

    trace = getattr(state, "dev_trace", None)
    if trace is not None:
        record_decision(trace, beat)


async def _assessed_lesson_response(
    live: Any,
    chat_ctx: Any,
    tools: Any,
    *,
    generate: Callable[[Any, Any], Any],
    halted: Callable[[], bool],
    selected: Callable[[Any], None],
) -> Any:
    """Assess privately, freeze the academic action, then stream its expression.

    ``generate`` is the same metered LiveKit model node for each phase. Neither the
    private assessment instructions nor its JSON become spoken or stored conversation.

    The opening's answer (the ``place`` beat) is read the same way (REDESIGN 3.5, logged
    ``phase=reading``): one more serial call, once a lesson, metered like the rest, and
    abandoned the moment the learner speaks again (the beat is no longer current, or
    LiveKit cancels the generation). A turn no private call read starts the evidence
    reader once its INTENT line is read (``LiveLesson.read_evidence``): a metered private
    call through ``generate`` too, off the turn lane, whose credits are applied in turn
    order and never hold the turn.
    """
    from tutor_agent.expression import ExpressionProtocolError
    from tutor_agent.lesson.brain_log import brain
    from tutor_agent.lesson.response import (
        WAIT,
        accept_assessment,
        assessment_request,
        repair_card,
    )

    if halted():
        return
    beat = live.current
    selected_beat = beat
    # The learner's turn this generation answers: what the evidence reader reads.
    turn_id = live.turns.current
    request = assessment_request(live.engine, beat) if beat is not None else None
    if request is not None:
        started = time.monotonic()
        phase = "reading" if beat.kind == PLACE_BEAT else "assessment"
        raw: list[str] = []
        #: Seconds from the request to the assessor's first token (``ttft``).
        first_token: float | None = None
        try:
            async with contextlib.aclosing(
                generate(_private_context(chat_ctx, request), [])
            ) as assessor:
                async for chunk in assessor:
                    if halted() or live.current is not beat:
                        brain(
                            "llm", session=live.session_id, turn=live.engine.turn_no,
                            phase=phase, halted=True,
                            seconds=round(time.monotonic() - started, 2),
                        )
                        return
                    content = _chunk_text(chunk)
                    if content:
                        if first_token is None:
                            first_token = time.monotonic() - started
                        raw.append(content)
        except asyncio.CancelledError:
            # The learner spoke and LiveKit cancelled the generation: the reading is
            # dropped unread, its call closed (and metered) on the way out.
            brain(
                "llm", session=live.session_id, turn=live.engine.turn_no, phase=phase,
                halted=True, cancelled=True, seconds=round(time.monotonic() - started, 2),
            )
            raise
        brain(
            "llm", session=live.session_id, turn=live.engine.turn_no, phase=phase,
            chars=len("".join(raw)), seconds=round(time.monotonic() - started, 2),
            ttft=_seconds(first_token), halted=halted() or live.current is not beat,
        )
        if halted() or live.current is not beat:
            return
        live.current = accept_assessment(live.engine, beat, "".join(raw))
        selected_beat = live.current
        if live.current.kind == WAIT:
            # Presence, not an answer (a greeting, a filler, a fragment) while the question
            # is open: no speaking generation; a short scripted line answers it and the
            # question stays open (``LiveLesson.acknowledge_presence``).
            brain("llm", session=live.session_id, turn=live.engine.turn_no, phase="presence")
            assessed = live.current.assessment
            live.acknowledge_presence(assessed.intent if assessed is not None else None)
            return
        if live.current.script:
            # "Say that again": no speaking generation; code says the tutor's last words
            # once more on the scripted path (``LiveLesson.play_script``).
            brain("llm", session=live.session_id, turn=live.engine.turn_no, phase="replay")
            live.play_script(live.current)
            return
        chat_ctx = _replace_lesson_card(chat_ctx, live.current.card)
        selected(live.current)
        # The accepted attempt is saved alongside the reply, never in front of it: the
        # writer takes it while the reply streams.
        _request_save(live.state)
    if halted() or live.current is not selected_beat:
        return
    # What the selected turn works with (what code shows first, and the pictures and
    # recordings of the step it goes on with) goes up once its INTENT line is read and
    # before it is spoken, unless the turn only agrees to a move (``LiveLesson.stream``).
    brain(
        "llm", session=live.session_id, turn=live.engine.turn_no, phase="expression",
        beat=live.current.kind if live.current is not None else None,
        tools=len(tools) if tools else 0,
    )
    # Closing both generators runs provider accounting when interrupted or when a
    # handover cuts off the speaking stream before the provider has finished.
    class SupersededExpression(Exception):
        """Stop before a stale provider chunk can mutate the new turn's stream state."""

    def superseded() -> bool:
        return halted() or live.current is not selected_beat

    #: The expression call being read: when it was made and its first token's seconds.
    call: dict[str, float] = {}

    async def current_expression() -> Any:
        call.clear()
        call["started"] = time.monotonic()
        async with contextlib.aclosing(generate(chat_ctx, tools)) as renderer:
            async for chunk in renderer:
                if superseded():
                    raise SupersededExpression
                if "ttft" not in call and _chunk_text(chunk):
                    call["ttft"] = time.monotonic() - call["started"]
                yield chunk

    def read_evidence() -> None:
        # The evidence reader (REDESIGN 3.5), started once the INTENT line is read: the
        # same metered model node, on a private context, beside this expression.
        start = getattr(live, "read_evidence", None)
        if request is None and callable(start):
            start(turn_id, lambda card: _private_reading(generate, chat_ctx, card))

    def write_figure(card: str) -> Any:
        # A figure the turn asks for (``[[figure: ...]]``, ``lesson.figure``): written by
        # the same metered model node on a private context while the turn is spoken.
        return _private_reading(generate, chat_ctx, card)

    carried = getattr(live, "expression_repairs_remaining", None)
    repairs = int(LESSON["expressionProtocolRepairs"]) if carried is None else int(carried) - 1
    if repairs < 0:
        live.expression_failed = True
        live.expression_failed_beat = selected_beat
        raise ExpressionProtocolError("expression repair budget exhausted")
    for repair in range(repairs + 1):
        if superseded():
            return
        emitted = False
        if carried is not None or repair:
            live.expression_repairs_remaining = repairs - repair
        live.expression_failed = False
        live.expression_failed_beat = None
        try:
            async with contextlib.aclosing(current_expression()) as renderer:
                # The last permitted attempt is read leniently: what may not be spoken is
                # dropped, so a formatting slip never costs the learner the turn.
                lenient = repair >= repairs
                async with contextlib.aclosing(
                    live.stream(renderer, labelled=True, lenient=lenient,
                                evidence=read_evidence, figure=write_figure)
                ) as speech:
                    async for chunk in speech:
                        if superseded():
                            return
                        content = _chunk_text(chunk)
                        if content and not emitted:
                            # The turn's first sentence goes to the voice now: the call's
                            # first token and this release, in seconds after the call.
                            brain(
                                "first_sentence", session=live.session_id,
                                turn=live.engine.turn_no, ttft=_seconds(call.get("ttft")),
                                seconds=_seconds(
                                    time.monotonic() - call["started"] if call else None
                                ),
                                repair=repair,
                            )
                        emitted = emitted or bool(content)
                        yield chunk
                        if superseded():
                            return
            live.expression_repairs_remaining = None
            return
        except SupersededExpression:
            return
        except ExpressionProtocolError:
            if halted() or live.current is not selected_beat:
                return
            live.expression_failed = True
            live.expression_failed_beat = selected_beat
            live.expression_repairs_remaining = repairs - repair
            brain(
                "expression_protocol_error", session=live.session_id,
                turn=live.engine.turn_no, repair=repair, emitted=emitted,
            )
            if emitted or repair >= repairs:
                # Earlier spans may already be audible: never replay from generated
                # text. The turn's boundary (``GenerationBoundary``) keeps the accepted
                # action owed and expresses it again from what was heard.
                raise
            chat_ctx = _replace_lesson_card(chat_ctx, repair_card(selected_beat.card))


#: The beat that answers the greeting's question: its private reading is the opening's.
PLACE_BEAT = "place"


def _chunk_text(chunk: Any) -> str | None:
    """A model chunk's text: a string, or a chat chunk's delta content."""
    if isinstance(chunk, str):
        return chunk
    return getattr(getattr(chunk, "delta", None), "content", None)


def _private_context(chat_ctx: Any, card: str) -> Any:
    """The context of a private call (the assessment, the opening's reading, the evidence
    reader): the conversation as data and ``card`` as its only system message, with no
    competing rendering instructions. Never spoken, never kept in the conversation."""
    private = chat_ctx.copy()
    private.items = [
        item for item in private.items
        if not (
            getattr(item, "type", "") == "message"
            and str(getattr(item, "role", "")) in ("system", "developer")
        )
    ]
    private.add_message(role="system", content=card)
    return private


async def _private_reading(generate: Callable[[Any, Any], Any], chat_ctx: Any, card: str) -> str:
    """The evidence reader's call: ``card`` on a private copy of ``chat_ctx`` through the
    metered model node ``generate``, read whole. It runs off every lane; a cancellation
    closes the call, which keeps its output reservation (``TutorAgent.llm_node``)."""
    raw: list[str] = []
    async with contextlib.aclosing(generate(_private_context(chat_ctx, card), [])) as reader:
        async for chunk in reader:
            if content := _chunk_text(chunk):
                raw.append(content)
    return "".join(raw)


async def guarded_generation(
    stream: Any,
    *,
    boundary: Any,
    where: str,
    turn: int,
    speech: Callable[[], Any],
) -> Any:
    """``stream`` (one node's output for one turn) as LiveKit consumes it, with the turn's
    one failure boundary around it: an exception inside it ends the turn's output there and
    goes to ``boundary`` with the turn it happened in, logged with its traceback, the turn
    settled and a scripted recovery said. A cancellation or a close passes through."""
    from tutor_agent.expression import ExpressionProtocolError

    try:
        async with contextlib.aclosing(stream) as chunks:
            async for chunk in chunks:
                yield chunk
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except Exception as error:
        handle = None
        with contextlib.suppress(Exception):
            handle = speech()
        boundary.crashed(
            where, error, turn=turn, speech=handle,
            repair=isinstance(error, ExpressionProtocolError),
        )


async def publish_usage(
    state: Any,
    publisher: Any,
    *,
    end: Callable[[str, str], Awaitable[None]],
    tts_provider: str,
    tts_model: str,
) -> None:
    """One usage update, coalesced off every lane (``LatestTaskOwner``): the metered usage
    is part of the checkpoint (a save asked for, never waited on and never queued on a
    lane), then ``SESSION_COST``, then the caps."""
    totals = state.usage_checkpoint.get("totals", session_usage_totals(None))
    rows = state.usage_checkpoint.get("breakdown", [])
    state.request_save()
    if any(row["pricingStatus"] != "priced" for row in rows):
        await end("unpriced", "unpriced provider usage; configure the model rate before continuing")
        return
    await publisher.publish_session_cost(
        stt_seconds=float(totals["stt_seconds"]),
        tts_characters=int(totals["tts_characters"]),
        llm_input_tokens=int(totals["llm_input_tokens"]),
        llm_output_tokens=int(totals["llm_output_tokens"]),
        llm_metered_usd=sum(float(row["meteredUsd"]) for row in rows),
        tts_provider=tts_provider,
        tts_model=tts_model,
    )
    cost = getattr(publisher, "last_session_cost", None)
    if cost is not None and cost.metered_usd >= cost.cap_usd:
        await end("cost_cap", "session cost cap reached")


async def share_with_lesson(
    asset_id: str,
    asked: str,
    *,
    state: Any,
    handoff: Any,
    settings: Any,
    metered: Callable[[dict[str, Any]], None],
) -> list[Any]:
    """A file shared in a lesson stays in the lesson's memory: a document as its text, an
    image as what it shows once it has been looked at. Returns what rides with the
    learner's words in the conversation; ``metered`` takes the description's cost row."""
    from tutor_agent.uploads import UPLOAD_LABEL, image_content, read_upload, upload_text

    upload = await read_upload(asset_id, handoff, settings)
    live = state.live_lesson
    if not upload.is_image:
        live.remember_file(asset_id, kind="document", asked=asked, about=await upload_text(upload))
        return [SHARED_DOCUMENT_NOTE]
    live.remember_file(asset_id, kind="image", asked=asked, about="")

    async def look() -> None:
        from tutor_agent.plugins.media_understanding import MediaUnderstanding

        understanding = MediaUnderstanding(settings)
        try:
            about = await understanding.describe(upload.data, upload.mime)
        except Exception as error:  # noqa: BLE001 - the image is still in the turn
            log.warning("shared image not described session=%s: %s", state.session_id, error)
            return
        live.describe_file(asset_id, about)
        row = understanding.describe_row()
        if row is not None:
            metered(row)

    # Off the turn queue: looking at an image must never hold up a caption or a turn.
    state.watch(look())
    return [UPLOAD_LABEL, image_content(upload)]


def _offered_recordings(state: Any) -> set[str]:
    """The asset ids the learner's screen offers to play: the step's recordings and, in a
    task, the stimulus recording."""
    live = state.live_lesson
    offered = getattr(live, "offered_recordings", None)
    if callable(offered):
        return set(offered())
    return {item.asset_id for item in live.engine.step_media() if item.kind == "audio"}


def release_recording(state: Any, session: Any) -> None:
    """The learner's browser went away: a recording it was playing will never report its
    end, so the microphone it closed is opened again."""
    if state.media_playing is None:
        return
    state.media_playing = None
    set_enabled = getattr(getattr(session, "input", None), "set_audio_enabled", None)
    if callable(set_enabled):
        set_enabled(not state.paused)


def _acknowledge_upload(session: Any, locale: str) -> None:
    """Say the file has been received, so reading it is never heard as silence."""
    say = getattr(session, "say", None)
    if not callable(say):
        return
    try:
        # Not a lesson turn: it stays out of the chat context and the lesson engine.
        say(
            support_message("reading_upload", locale),
            allow_interruptions=True,
            add_to_chat_ctx=False,
        )
    except RuntimeError as error:  # the session is not running
        log.info("upload not acknowledged: %s", error)


def _learner_words(item: Any) -> str:
    """What the learner said or typed. An upload's extracted text rides in the same
    message as attachment data for the model; it is not the learner's words."""
    content = getattr(item, "content", None)
    if (
        str(getattr(item, "id", "")).startswith("typed:")
        and isinstance(content, list)
        and content
        and isinstance(content[0], str)
    ):
        return content[0].strip()
    return (getattr(item, "text_content", None) or "").strip()


class LiveKitLessonLifecycle:
    """The lesson cursor of one session and its ``LESSON_CURSOR`` envelopes.

    ``LiveLesson`` moves it forward as the engine advances through the plan's units,
    one step at a time; a barge-in restores it without rewinding the unit.
    """

    def __init__(self, session_id: str, plan: LessonPlan, publisher: EnvelopePublisher) -> None:
        self._memory = SessionMemory.from_plan(session_id, plan)
        self._publisher = publisher
        #: Asks for a checkpoint save once the cursor moved; never waited on.
        self.on_checkpoint: Callable[[], None] | None = None

    @property
    def current(self) -> LessonCursorState:
        return self._memory.cursor

    @property
    def current_step(self) -> LessonStep | None:
        return self._memory.step()

    @property
    def current_unit(self) -> LessonUnit | None:
        return self._memory.unit()

    async def _publish(self) -> None:
        state = self._memory.cursor
        await self._publisher.publish_lesson_cursor(
            unit_id=state.unit_id, step_id=state.step_id, checkpoint=state.checkpoint
        )
        self._memory.commit()
        if self.on_checkpoint is not None:
            self.on_checkpoint()

    async def announce(self) -> None:
        """Publish the cursor where it stands (``enter`` at the start of a lesson)."""
        await self._publish()

    async def complete_current_step(self) -> bool:
        """Finish the current step and move to the next one; ``False`` at the last."""
        self._memory.advance_to(CHECKPOINT_DONE)
        await self._publish()
        advanced = self._memory.advance_step()
        if advanced:
            await self._publish()
        return advanced

    async def interrupt(self) -> None:
        await self._publisher.publish_barge_in(BARGE_IN_STUDENT_SPEECH)
        await self._publisher.publish_turn_state("interrupted")
        self._memory.restore()

    async def restart(self) -> None:
        """The learner asked for the lesson again from its first step: the cursor goes back
        there and ``LESSON_CURSOR`` says so. The one rewind; a barge-in never rewinds."""
        self._memory.restart()
        await self._publish()


class ClassroomState:
    """Everything the event handlers and ``LiveLesson`` read about the session.

    Closures hold the *holder*, never the objects inside it, so nothing has to be
    re-registered.
    """

    def __init__(self, session_id: str, plan: LessonPlan, publisher: EnvelopePublisher) -> None:
        self.session_id = session_id
        self.publisher = publisher
        self.plan = plan
        self.document = ContinuousBoard(publisher)
        #: The lesson recording the learner is playing; the tutor is silent meanwhile.
        self.media_playing: str | None = None
        self.paused = False
        #: The learner's browser left without Exit (a reload, a dropped network): the lesson
        #: is paused and listens to nothing until they are back.
        self.away = False
        #: The learner pressed Exit (``STUDENT_ACTION leave``): their going is the end.
        self.left = False
        #: The lesson is ending (``session_end.SessionEnding``): no new turn starts.
        self.ending = False
        #: Ends the lesson for a cause (``SessionEnding.end``), once the session has one.
        self.end_lesson: Callable[[str, str], Awaitable[None]] | None = None
        self.greeting_playback: _GreetingPlayback | None = None
        self.active_locale = plan.locale
        self.on_language_change: Callable[[str], None] | None = None
        #: Bookkeeping that must outlive the call that started it but must never delay
        #: a turn (an image description, a log line). Deliberately NOT a lane: a lane
        #: serializes, and one slow wait in it would hold up everything queued behind it.
        self._background: set[asyncio.Task[Any]] = set()
        #: The session's one checkpoint writer (``checkpoint.CheckpointWriter``), when the
        #: session keeps checkpoints.
        self.checkpoint_writer: Any = None
        #: Where lesson work goes (the turn lane), once the session runs one: a resume after
        #: a pause is queued there, never run on the control lane.
        self.lesson_lane: Callable[[Any], None] | None = None
        #: The turn's failure boundary (``session_lanes.GenerationBoundary``).
        self.boundary: GenerationBoundary | None = None
        #: Whether the tutor's voice is playing now (the agent's state).
        self.tutor_speaking: Callable[[], bool] = lambda: False
        #: ``(asset id, the learner's words with it)`` to the message content for the upload.
        self.load_upload: Callable[[str, str], Awaitable[list[Any]]] | None = None
        self.usage_checkpoint: dict[str, Any] = {}
        #: How fast each reply came, for the session's end record.
        self.latency = TurnLatency()
        #: The lesson engine inside this session (``tutor_agent.lesson.live.LiveLesson``).
        self.live_lesson: Any = None
        #: truth lane: the session's turn journal (``tutor_agent.turn_journal``), or None.
        self.turn_journal: Any = None
        #: Development-only observation log; inert unless the session enables it.
        self.dev_trace = DevTrace()
        self.lifecycle = LiveKitLessonLifecycle(session_id, plan, publisher)
        self.lifecycle.on_checkpoint = self.request_save
        self.document.on_change = self.request_save

    def speak_in(self, locale: str) -> None:
        """The lesson is now taught in ``locale`` (the engine heard the learner ask for it)."""
        if locale != self.active_locale:
            self.active_locale = locale
            if self.on_language_change is not None:
                self.on_language_change(locale)

    def request_save(self) -> None:
        """A background change (a usage tick, ink, the cursor): the writer saves the newest
        state within ``LIMITS.materials.checkpoint.minIntervalSeconds``. Never waits."""
        if self.checkpoint_writer is not None:
            self.checkpoint_writer.request()

    def save_at_turn(self) -> None:
        """A turn's boundary (an accepted decision, a turn's end, a learner turn, a pause):
        the writer saves the newest state at once. Never waits."""
        if self.checkpoint_writer is not None:
            self.checkpoint_writer.request(prompt=True)

    async def persist(self) -> None:
        """The awaited durability point (the session's end): returns once a write that
        began after this call has finished. Nothing learner-facing awaits it."""
        if self.checkpoint_writer is not None:
            await self.checkpoint_writer.flush()

    def watch(self, coroutine: Any) -> None:
        """Run ``coroutine`` off the turn, keeping a reference so it is not collected."""
        task = asyncio.create_task(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        task.add_done_callback(_log_callback_failure)

    @property
    def current_step_id(self) -> str:
        return self.lifecycle.current.step_id

    @property
    def current_unit_index(self) -> int:
        unit_id = self.lifecycle.current.unit_id
        return next((i for i, unit in enumerate(self.plan.units) if unit.unit_id == unit_id), 0)

    @property
    def units_completed(self) -> int:
        unit = self.lifecycle.current_unit
        completed_current = (
            unit is not None
            and self.current_step_id == unit.steps[-1].step_id
            and self.lifecycle.current.checkpoint == CHECKPOINT_DONE
        )
        return self.current_unit_index + int(completed_current)

    async def draw_inline_visual(self, markup: str) -> None:
        """A visual the tutor put in its speech, drawn as the words are heard."""
        if await self.document.visual(markup):
            from tutor_agent.lesson.brain_log import brain

            brain("draw", session=self.session_id, token=markup, **board_source_fields())



@dataclass
class _HeldInk:
    """A marker's board operation waiting for its sentence: ``onset`` is when the voice
    reaches it on the playout clock (``time.monotonic()``), None when the voice placed no
    sentence. ``cut`` once the voice stopped before that onset: it is never drawn."""

    onset: float | None
    cut: bool = False


def _words_window(timeline: Any, sentence: Any, offset: int) -> float | None:
    """How long the words a marker at ``offset`` writes with take, in seconds: up to where
    its sentence's next ink is due (``SpeechMarkerTimeline.window``). A timeline that
    cannot say gives the rest of the sentence."""
    window = getattr(timeline, "window", None)
    return window(sentence, offset) if callable(window) else sentence.at(offset)[1]


class TutorCaptionOutput:
    """Stream the tutor's transcript to the browser as it is spoken, and ink the board.

    LiveKit hands the agent's aligned transcript to a ``TextOutput`` chain word by
    word, paced against audio playout by its ``TranscriptSynchronizer``. Sitting
    at the end of that chain means every ``capture_text`` arrives when the word
    is actually audible, so the caption grows with the voice rather than landing
    after the utterance ends. ``flush`` marks the utterance final.

    The voice's timed sentences carry the timeline that holds the model's ``[[id]]``
    markers and where each sentence sits in the audio (``speech_markers``). A marker
    fires here when the first word after it is released; its board operation then goes
    on the board's own queue and is drawn when the learner hears that sentence: the
    sentence's start on the playout clock (each released word says how long its audio
    has been playing), or the moment of release when the voice placed no sentence, plus
    ``speechOut.playoutLeadMs``. Its text is written over its words (``revealMs``): what
    is left of the sentence up to the sentence's next marker, or to its end when it is the
    last. A sentence the voice was stopped before draws nothing. An example of
    the tutor's own (``[[example: ...]]``) is the one marker that belongs to the words
    before it: it is drawn ``playoutLeadMs`` after they are heard and written over
    ``canvas.showRevealMs``, and the sentence after it waits ``canvas.showLeadMs``.

    Only the tutor is captioned. The student hears themselves; their transcript
    is a record, not a caption.
    """

    def __init__(
        self,
        publisher: EnvelopePublisher,
        schedule: Callable[[Any], None],
        *,
        write_board: Callable[[str], Any] | None = None,
        draw_board: Callable[[str], Any] | None = None,
        speak_notes: bool = True,
        caption_schedule: Callable[[Any], None] | None = None,
        board_schedule: Callable[[Any], None] | None = None,
        playout_lead_s: float = PLAYOUT_LEAD_S,
        heard: Callable[[str], Any] | None = None,
    ) -> None:
        self._publisher = publisher
        #: Told the utterance's words as they become audible: a turn spoken over is carried
        #: on from there (``LiveLesson.audible``).
        self._heard = heard
        self._write_board = write_board
        self._draw_board = draw_board
        self._speak_notes = speak_notes
        self._schedule = schedule
        self._caption_schedule = caption_schedule or schedule
        #: The board's queue: ink in the order it was heard, never behind lesson work.
        self._board_schedule = board_schedule or schedule
        self._lead_s = playout_lead_s
        #: When this utterance's audio began playing (``time.monotonic()``), read off the
        #: synchronizer's words; and the ink still waiting for its sentence.
        self._playout_start: float | None = None
        self._held: list[_HeldInk] = []
        self._utterance_id: str | None = None
        self._text = ""
        self._scanner = MarkerScanner(speak_notes=speak_notes)
        self._timeline: SpeechMarkerTimeline | None = None
        #: The sentence being spoken and the board tokens heard inside it, so the brain
        #: log can say which sentence each thing on the board was written with.
        self._sentence = ""
        self._tokens_in_sentence: list[tuple[str, str]] = []
        self._marker_index = 0
        #: The markers heard at one point of one sentence, in the order heard, by
        #: (sentence, offset): written one after another over what is left of it.
        self._stacks: dict[tuple[int, int], list[str]] = {}

    def set_timeline(self, timeline: SpeechMarkerTimeline) -> None:
        self._timeline = timeline

    @property
    def utterance_id(self) -> str | None:
        return self._utterance_id

    def _ink(self, marker: Any, offset: int | None = None) -> None:
        token = str(marker.text or marker.block_id or "")
        source_id = f"{self._utterance_id}:{self._marker_index}"
        utterance = self._utterance_id
        self._marker_index += 1
        self._tokens_in_sentence.append((token, source_id))
        heard = time.monotonic()
        run = InkRun(heard)
        timeline = self._timeline
        # An example of the tutor's own is up before the words about it: drawn once the
        # words before it are heard, never held for the sentence after it.
        shown = shows_first(marker)
        sentence = (
            timeline.sentence_of(offset)
            if not shown and timeline is not None and offset is not None
            and hasattr(timeline, "sentence_of")
            else None
        )
        onset = (
            self._playout_start + sentence.at(offset)[0]
            if sentence is not None and offset is not None and self._playout_start is not None
            else None
        )
        # Drawn when the learner hears its sentence. A word can be released ahead of its
        # sentence (across the silence before it), never by long: the hold is bounded.
        release = heard + self._lead_s if onset is None else max(heard, onset + self._lead_s)
        release = min(release, heard + self._lead_s + INK_SPAN_MAX_MS / 1000.0)
        held = _HeldInk(onset)
        self._held.append(held)
        # Markers side by side before one sentence (or one point of it) are written one
        # after another, each over its share of the words they write with, never all
        # at once with the pen on the last (live, 9 Nov 2026, session 7185fde0: five notes
        # of a part said in passing, and a list's seven lines, went up at one instant).
        stack = (
            self._stacks.setdefault((sentence.index, offset), [])
            if sentence is not None and offset is not None else None
        )
        if stack is not None:
            stack.append(source_id)
        self._brain_ink(
            "ink_heard", token=token, source_id=source_id, at_ms=int(time.time() * 1000),
            offset=offset, audible=getattr(timeline, "audible", None),
            sentence=sentence.index if sentence is not None else None,
            hold_ms=round((release - heard) * 1000), shown=shown or None,
        )

        def prepare(callback: Callable[[str], Any], value: str) -> Any:
            # Calling the receipt-aware board handler captures the current beat now;
            # only its asynchronous drawing belongs behind the ordered board queue.
            with board_source(source_id, token, run):
                operation = callback(value)

            async def apply() -> None:
                try:
                    wait = release - time.monotonic()
                    if wait > 0:
                        await asyncio.sleep(wait)
                    # Its words: from its place in the sentence to where the sentence's
                    # next ink is due, or to the sentence's end. Every marker of its stack
                    # was heard before the sentence began: its turn and its share of those
                    # words are known now.
                    span = (
                        _words_window(timeline, sentence, offset)
                        if sentence is not None and offset is not None else None
                    )
                    share = None
                    if stack is not None and len(stack) > 1 and span is not None:
                        share = min(span, INK_SPAN_MAX_MS / 1000.0) / len(stack)
                        later = release + stack.index(source_id) * share
                        if later > time.monotonic():
                            await asyncio.sleep(later - time.monotonic())
                    if held.cut:
                        close = getattr(operation, "close", None)
                        if callable(close):
                            close()
                        self._brain_ink(
                            "ink_unheard", utterance=utterance, token=token,
                            reason=UNHEARD_BEFORE_SENTENCE, offset=offset,
                            sentence=sentence.index if sentence is not None else None,
                        )
                        return
                    run.released_at = time.monotonic()
                    if shown:
                        # Written whole, quickly: the words about it come after it.
                        run.reveal_ms, run.reveal = SHOW_REVEAL_MS, "shown"
                    elif sentence is not None and offset is not None:
                        if share is not None:
                            run.reveal_ms = max(0, round(share * 1000))
                            run.reveal = "measured" if sentence.measured else "estimated"
                        elif span is not None:
                            run.reveal_ms = min(INK_SPAN_MAX_MS, max(0, round(span * 1000)))
                            run.reveal = "measured" if sentence.measured else "estimated"
                    with board_source(source_id, token, run):
                        await operation
                finally:
                    self._ink_ran(token, source_id, run)

            return apply()

        if marker.mode == INK_VISUAL:
            # An inline visual is drawn the moment its sentence is heard (board only).
            if self._draw_board is not None and marker.text:
                self._board_schedule(prepare(self._draw_board, marker.text))
            return
        if self._write_board is not None:
            if marker.text:
                self._board_schedule(prepare(self._write_board, marker.text))
            return
        log.debug("ink marker dropped, no board to write on: %s", marker)

    def _brain_ink(self, event: str, **fields: Any) -> None:
        """One ink-timing brain line for this session (``scripts/ink-sync-measure.py``)."""
        from tutor_agent.lesson.brain_log import brain

        brain(event, session=getattr(self._publisher, "session_id", None), **fields)

    def _ink_ran(self, token: str, source_id: str, run: InkRun) -> None:
        """``ink_run`` once a heard marker's board operation published ink: how long it was
        held for its sentence (``hold_ms``), how long it then queued behind other board work
        before its publish (``queue_ms``), the send, and the checkpoint saves it asked the
        writer for (``saves_queued``; none is ever waited on). ``reveal_ms`` is the span its
        text was written over. Nothing published (a receipt, a refusal, a dropped beat)
        logs nothing. Never raises."""
        try:
            if run.published_at is None:
                return
            released = run.released_at if run.released_at is not None else run.heard_at
            self._brain_ink(
                "ink_run", token=token, source_id=source_id, at_ms=run.published_wall_ms,
                hold_ms=round((released - run.heard_at) * 1000),
                queue_ms=round((run.published_at - released) * 1000),
                send_ms=round(run.send_ms), saves_queued=run.saves_queued,
                reveal_ms=run.reveal_ms,
                reveal=run.reveal or None, shapes=run.shapes, segments=run.segments or None,
                total_ms=round((time.monotonic() - run.heard_at) * 1000),
            )
        except Exception:  # noqa: BLE001 - a log line never breaks the board
            pass

    def _unheard(self, timeline: SpeechMarkerTimeline) -> None:
        """``ink_unheard`` for every marker of this synthesis that never fired. Never raises."""
        try:
            for item in timeline.unheard():
                self._brain_ink(
                    "ink_unheard", utterance=self._utterance_id,
                    token=str(item.marker.text or item.marker.block_id or ""),
                    reason=item.reason, offset=item.offset, audible=timeline.audible,
                    spoken=timeline.spoken,
                )
        except Exception:  # noqa: BLE001 - a log line never breaks a caption
            pass

    def _said(self, visible_now: str, *, final: bool = False) -> None:
        """Log ``board_said`` for every token heard in a sentence once the sentence ends:
        the words the learner heard as the board was written. Never raises."""
        try:
            self._sentence += visible_now
            ends = list(_SENTENCE_END.finditer(self._sentence))
            if ends and not final:
                sentence, rest = self._sentence[: ends[-1].end()], self._sentence[ends[-1].end():]
            elif final:
                sentence, rest = self._sentence, ""
            else:
                return
            if self._tokens_in_sentence:
                from tutor_agent.lesson.brain_log import brain

                said = " ".join(sentence.split())
                session = getattr(self._publisher, "session_id", None)
                for token, source_id in self._tokens_in_sentence:
                    brain(
                        "board_said", session=session, token=token,
                        source_id=source_id, text=said,
                    )
                self._tokens_in_sentence = []
            self._sentence = rest
        except Exception:  # noqa: BLE001 - a log line never breaks a caption
            pass

    async def capture_text(self, text: str) -> None:
        if self._utterance_id is None:
            self._utterance_id = f"tutor-{uuid.uuid4().hex[:10]}"
            self._text = ""
            self._scanner = MarkerScanner(speak_notes=self._speak_notes)
            self._sentence, self._tokens_in_sentence = "", []
            self._marker_index = 0
            self._playout_start, self._held = None, []
            self._stacks = {}
        played = getattr(text, "end_time", None)
        if isinstance(played, int | float) and not isinstance(played, bool):
            # The synchronizer stamps each word with how long this audio has been playing.
            self._playout_start = time.monotonic() - float(played)
        visible_now, markers = self._scanner.feed(str(text))
        reached: list[tuple[Any, int | None]] = [(marker, None) for marker in markers]
        if self._timeline is not None:
            reached.extend(self._timeline.reached(str(text)))
        for marker, offset in reached:
            self._ink(marker, offset)
        self._text += visible_now
        self._said(visible_now)
        if self._heard is not None and visible_now:
            try:
                self._heard(self._text)
            except Exception:  # noqa: BLE001 - what was heard never breaks a caption
                pass
        visible = self._text.strip()
        if not visible or not visible_now.strip():
            return
        # Caption delivery must not wait behind a lesson task, model call or
        # checkpoint write in SessionTaskOwner's serial queue. The caption is the whole
        # utterance so far; the publisher sends the browser only the words it adds.
        self._caption_schedule(
            self._publisher.publish_caption(
                utterance_id=self._utterance_id,
                speaker=ENUMS["captionSpeaker"][0],
                text=visible,
                final=False,
            )
        )

    def flush(self) -> None:
        timeline = self._timeline
        if timeline is not None:
            # A trailing receipt can arrive in a marker-only chunk after the final
            # audible word. Drain only offsets already heard; advance no audio here.
            for marker, offset in timeline.reached(""):
                self._ink(marker, offset)
            self._unheard(timeline)
            if timeline.audible < timeline.spoken:
                # The voice stopped before its last word: ink held for a sentence that
                # had not started playing is never drawn.
                now = time.monotonic()
                for held in self._held:
                    if held.onset is not None and held.onset > now:
                        held.cut = True
        self._held, self._playout_start = [], None
        self._timeline = None
        self._text += self._scanner.flush()
        self._said("", final=True)
        utterance_id, visible = self._utterance_id, self._text.strip()
        self._utterance_id, self._text = None, ""
        if utterance_id is None or not visible:
            return
        self._caption_schedule(
            self._publisher.publish_caption(
                utterance_id=utterance_id,
                speaker=ENUMS["captionSpeaker"][0],
                text=visible,
                final=True,
            )
        )


def make_tutor_caption_output(
    publisher: EnvelopePublisher,
    schedule: Callable[[Any], None],
    *,
    write_board: Callable[[str], Any] | None = None,
    draw_board: Callable[[str], Any] | None = None,
    speak_notes: bool = True,
    caption_schedule: Callable[[Any], None] | None = None,
    board_schedule: Callable[[Any], None] | None = None,
    heard: Callable[[str], Any] | None = None,
) -> Any:
    """Bind ``TutorCaptionOutput`` to LiveKit's ``TextOutput`` ABC.

    The ABC import is deferred like every other livekit import in this module so
    the pure publishing logic stays unit-testable without the runtime.
    """
    from livekit.agents.voice.io import TextOutput

    class _Output(TextOutput):
        def __init__(self) -> None:
            super().__init__(label="TutorCaption", next_in_chain=None)
            self._inner = TutorCaptionOutput(
                publisher,
                schedule,
                write_board=write_board,
                draw_board=draw_board,
                speak_notes=speak_notes,
                caption_schedule=caption_schedule,
                board_schedule=board_schedule,
                heard=heard,
            )

        async def capture_text(self, text: str) -> None:
            await self._inner.capture_text(text)

        def flush(self) -> None:
            self._inner.flush()

        def set_timeline(self, timeline: SpeechMarkerTimeline) -> None:
            self._inner.set_timeline(timeline)

    return _Output()


def session_usage_totals(usage: Any) -> dict[str, float | int]:
    """Collapse LiveKit's per-model usage list into the four billable counters."""
    totals: dict[str, float | int] = {
        "stt_seconds": 0.0,
        "tts_characters": 0,
        "llm_input_tokens": 0,
        "llm_output_tokens": 0,
    }
    for entry in getattr(usage, "model_usage", None) or ():
        kind = getattr(entry, "type", "")
        if kind == "stt_usage":
            totals["stt_seconds"] = float(totals["stt_seconds"]) + float(
                getattr(entry, "audio_duration", 0.0) or 0.0
            )
        elif kind == "tts_usage":
            totals["tts_characters"] = int(totals["tts_characters"]) + int(
                getattr(entry, "characters_count", 0) or 0
            )
        elif kind == "llm_usage":
            totals["llm_input_tokens"] = int(totals["llm_input_tokens"]) + int(
                getattr(entry, "input_tokens", 0) or 0
            )
            totals["llm_output_tokens"] = int(totals["llm_output_tokens"]) + int(
                getattr(entry, "output_tokens", 0) or 0
            )
    return totals


async def publish_conversation_item(
    event: Any,
    *,
    publisher: EnvelopePublisher,
    unit_id: str,
    step_id: str,
    handoff: AgentDispatchHandoff | None = None,
) -> None:
    """Record the finalized transcript item produced by LiveKit.

    The tutor's captions are streamed live by ``TutorCaptionOutput``, not from here.
    The student's finalized words are published as one final caption, so the lesson's
    transcript records both sides.
    """
    item = event.item
    role = getattr(item, "role", None)
    speakers = dict(zip(("assistant", "user"), ENUMS["captionSpeaker"], strict=True))
    speaker = speakers.get(role)
    if speaker is None or getattr(item, "interrupted", False):
        return

    text = (
        _learner_words(item)
        if role == "user"
        else (getattr(item, "text_content", None) or "").strip()
    )
    if not text:
        return

    utterance_id = getattr(item, "id", None) or f"conversation-item-{id(item)}"
    if speaker == ENUMS["captionSpeaker"][1]:
        await publisher.publish_caption(
            utterance_id=f"student-{utterance_id}",
            speaker=speaker,
            text=text,
            final=True,
        )


# ---------------------------------------------------------------------------
# Turn detection
# ---------------------------------------------------------------------------


def build_turn_detection(settings: Settings) -> Any:
    """The ``turn_detection`` for ``AgentSession``.

    ``"auto"`` (the default) is the lesson's own detector
    (``lesson/turn_taking.LessonTurnDetector``): it holds a turn while the recogniser
    still owes the final transcript of speech it heard (``Hearing``, fed by
    ``TutorAgent.stt_node``) and when the last segment closed mid-sentence, and runs no
    model. ``"model"`` is LiveKit's multilingual end-of-utterance transformer, which reads
    only the transcripts that have arrived (``main`` registers its plugin; no other mode
    uses it); ``"stt"`` is silence alone. A missing plugin or model degrades to the
    lesson's detector. In every mode the endpointing delay is the lesson's: longer while an
    answer is open (``endpointing_delays``, applied as the floor changes and as the learner
    starts speaking).
    """
    from tutor_agent.lesson.turn_taking import LessonTurnDetector

    mode = settings.turn_detection_mode
    if mode == "stt":
        return "stt"
    if mode != "model":
        return LessonTurnDetector()
    try:
        from livekit.plugins.turn_detector.multilingual import MultilingualModel
    except ImportError:
        log.warning("turn detector plugin missing; using the lesson's turn detector")
        return LessonTurnDetector()
    try:
        return MultilingualModel()
    except RuntimeError as exc:
        # The image build downloads this model. Still degrade safely if a damaged
        # cache or an incorrectly assembled operator image reaches production.
        log.error("turn detector model unavailable; using the lesson's: %s", exc)
        return LessonTurnDetector()


# ---------------------------------------------------------------------------
# Inbound STUDENT_ACTION
# ---------------------------------------------------------------------------


def parse_student_action(packet: Any, session_id: str) -> StudentAction | None:
    """A ``STUDENT_ACTION`` from a data packet, or ``None`` for anything else.

    Other kinds, other sessions and malformed payloads are ignored: silently
    for the first two, with a log line for the last.
    """
    if getattr(packet, "topic", None) != TOPIC_CONTROL:
        return None
    try:
        data = bytes(packet.data)
    except (TypeError, ValueError, AttributeError):
        return None
    if len(data) > int(DATACHANNEL["maxEnvelopeBytes"]):
        # Dropped, never repaired or partly read.
        log.warning("oversized envelope from the browser dropped bytes=%d", len(data))
        return None
    try:
        payload = json.loads(data.decode("utf-8"))
    except (TypeError, ValueError, AttributeError):
        return None
    if not isinstance(payload, dict) or payload.get("kind") != "STUDENT_ACTION":
        return None
    if POLLUTING_KEYS & payload.keys():
        log.warning("envelope with a prototype key from the browser dropped")
        return None
    if payload.get("sessionId") != session_id:
        log.debug("student action for another session ignored")
        return None
    try:
        return StudentAction.model_validate(payload)
    except ValidationError as error:
        log.warning("student action rejected: %s", error)
        return None


async def set_paused(
    state: Any,
    session: Any,
    publisher: Any,
    paused: bool,
    *,
    resume: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """The lesson stops, or goes on: the pause button, and the learner's browser going away
    and coming back. This is control work: it publishes and stops or starts the voice, and
    waits on no lesson work and no storage. Paused, the voice stops at once, speech-in is
    off, captions stop, the cursor is restored and a task's clock stops. Going on, the
    greeting picks up where it was, or the lesson does (``resume``, else
    ``LiveLesson.resume``), queued as lesson work on the session's turn lane for the turn on
    the floor (``LiveLesson.queue``): when the learner speaks before it comes up, it is
    dropped as stale."""
    state.paused = paused
    audio_input = getattr(session, "input", None)
    set_enabled = getattr(audio_input, "set_audio_enabled", None)
    if callable(set_enabled):
        set_enabled(not state.paused and state.media_playing is None)
    publisher.captions_paused = state.paused
    greeting = getattr(state, "greeting_playback", None)
    if greeting is not None and greeting.pending:
        greeting.pause() if state.paused else greeting.resume()
    if state.paused:
        result = _interrupt_now(session)
        if inspect.isawaitable(result):
            with contextlib.suppress(Exception):
                await result
        await state.lifecycle.interrupt()
        pause_lesson = getattr(state.live_lesson, "pause", None)
        if callable(pause_lesson):
            pause_lesson()  # a task's clock stops with the rest
    elif state.media_playing is None and not (greeting is not None and greeting.pending):
        live = state.live_lesson
        work = (resume or live.resume)()
        queue = getattr(live, "queue", None)
        if callable(queue) and callable(getattr(state, "lesson_lane", None)):
            # Lesson work for the turn on the floor now: dropped unrun when the learner
            # speaks first (their turn has the floor), and the lesson going on starts its
            # next generation, so a failure in it is recovered aloud.
            queue(work, what="resume", speaks=True)
        else:
            await work
    # The checkpoint is for resuming later; the button answers now.
    _request_save(state)


async def welcome_back_turn(live: Any) -> None:
    """The learner's browser came back after it went away (a reload, a dropped network).
    A question they were being waited on is put again in a welcome-back turn; a turn the
    drop cut carries on from what they had heard (``LiveLesson.resume``, whose card says
    they are back); a task's listening goes on where it stopped. The greeting, if it was
    still being said, is the session's to replay."""
    if not getattr(live, "started", False):
        return
    engine = live.engine
    current = live.current
    waiting = (
        (current is None or current.waits)
        and engine.floor_open
        and bool(engine.pending_question)
        and not live.listening.armed
        and not getattr(live, "expression_failed", False)
    )
    if not waiting:
        await live.resume()
        return
    from tutor_agent.lesson.brain_log import brain
    from tutor_agent.lesson.engine import Beat
    from tutor_agent.lesson.prompts import welcome_back_card

    brain(
        "welcome_back", session=live.session_id, turn=engine.turn_no,
        question=engine.pending_question,
    )
    target = engine.target
    await live.begin(
        Beat(
            "ask",
            welcome_back_card(engine.pending_question),
            target.id if target else None,
            waits=True,
        )
    )


async def handle_student_action(
    action: StudentAction,
    *,
    state: ClassroomState,
    session: Any,
    publisher: EnvelopePublisher,
    attended: bool = False,
) -> None:
    """React to one learner tap. Runs inside the task owner, never in the handler.

    ``attended`` means the data handler already stopped the tutor for this action.
    """
    kind = action.action
    from tutor_agent.lesson.brain_log import brain

    brain(
        "student_action", session=getattr(state, "session_id", None), kind=kind,
        asset=getattr(action, "asset_id", None) or None, paused=state.paused,
        media_playing=state.media_playing or None, attended=attended,
    )
    if kind in ("presentation_ready", "presentation_error"):
        return  # the lesson puts nothing on screen that waits for a receipt
    if kind.startswith("media_"):
        # A recording of the step the lesson is on, or a task's stimulus. While it plays
        # the tutor is silent and the mic is closed, so the clip is never heard as the
        # learner. Playback itself answers nothing and moves nothing; a task that listens
        # after its recording is told when it ends (``LiveLesson.media_ended``).
        if not action.asset_id or action.asset_id not in _offered_recordings(state):
            return
        set_enabled = getattr(getattr(session, "input", None), "set_audio_enabled", None)
        if kind == "media_play" and not state.paused:
            state.media_playing = action.asset_id
            if callable(set_enabled):
                set_enabled(False)
            result = _interrupt_speech(session)
            if inspect.isawaitable(result):
                await result
            started = getattr(state.live_lesson, "media_started", None)
            if callable(started):
                started(action.asset_id)
        elif (
            kind in ("media_pause", "media_ended", "media_error")
            and state.media_playing == action.asset_id
        ):
            state.media_playing = None
            if callable(set_enabled):
                set_enabled(not state.paused)
            ended = getattr(state.live_lesson, "media_ended", None)
            if callable(ended) and kind != "media_pause":
                await ended(action.asset_id)
        return
    if kind == ACTION_LEAVE:
        # Exit: the learner is leaving the lesson for good. Nothing is said to them.
        end_lesson = getattr(state, "end_lesson", None)
        if callable(end_lesson):
            await end_lesson("student", "the learner left the lesson")
        return
    if kind in ("pause", "resume"):
        await set_paused(state, session, publisher, kind == "pause")
        return
    if state.paused or state.media_playing is not None or getattr(state, "ending", False):
        return
    if kind == ACTION_QUIZ_ANSWER:
        # The lesson asks its questions aloud and grades what the learner says; it
        # publishes no QUIZ_PROMPT, so there is no attempt for a tap to answer.
        log.debug("quiz answer ignored: the lesson has no tappable question")
        return
    if kind == ACTION_CONFUSED:
        note = (action.text or "").strip().lower()
        if note == HAND_LOWERED:
            return
        # A raised hand cuts the tutor off: the learner has the floor now.
        interrupt = getattr(session, "interrupt", None)
        if callable(interrupt):
            try:
                result = interrupt()
                if inspect.isawaitable(result):
                    await result
            except Exception as error:  # noqa: BLE001 - best effort; the reply still goes out
                log.debug("interrupt before hand-raise reply failed: %s", error)
        if note == HAND_RAISED:
            return  # the learner has the floor; their words start the reply
        card = _typed_turn_card(state, CONFUSED_WORDS, spoken=False)
        journal_tap(state, CONFUSED_WORDS)  # truth lane: a tap is a learner turn
        if card is None:
            return
        await _answer_turn(state, session, instructions=card)
    elif kind == ACTION_DREW:
        await _start_reply(session, user_input=DREW_INPUT)
    elif kind == ACTION_CHAT:
        text = (action.text or "").strip()
        if not text:
            return
        if not attended:
            result = _interrupt_speech(session)
            if inspect.isawaitable(result):
                await result
            if action.asset_id:
                _acknowledge_upload(session, state.active_locale)
        from livekit.agents.llm import ChatMessage

        # Preserve browser message identity through the ordinary conversation
        # event/caption path; text equality cannot distinguish voice from typing.
        attachments: list[Any] = []
        if action.asset_id:
            try:
                if state.load_upload is None:
                    raise ValueError("upload reader is unavailable")
                attachments = await state.load_upload(action.asset_id, text)
            except Exception:
                session.say(
                    "I could not read that upload. "
                    "Please try a screenshot or a short text file."
                )
                return
        message = ChatMessage(
            id=f"typed:{action.sync_epoch_us}", role="user", content=[text, *attachments]
        )
        # The typed line is a learner turn: its card rides the generation, as a spoken
        # turn's does through ``on_user_turn_completed``.
        card = _typed_turn_card(state, text)
        if card is None:
            return
        await _answer_turn(state, session, user_input=message, instructions=card)


async def _answer_turn(state: Any, session: Any, **reply: Any) -> None:
    """Start the generation that answers a typed or tapped turn whose card has just made
    its beat current. When it cannot be started, that beat's speech never began: the turn's
    boundary marks it failed and says the recovery, in the learner's turn."""
    live = getattr(state, "live_lesson", None)
    turn = getattr(getattr(live, "turns", None), "current", None)
    beat = getattr(live, "current", None)
    try:
        await _start_reply(session, **reply)
    except Exception as error:
        boundary = getattr(state, "boundary", None)
        if boundary is None or turn is None:
            raise
        boundary.crashed("reply", error, turn=turn, failed=beat, answered=True)


def floor_is_learners(live: Any) -> bool:
    """Whether the tutor has handed the floor to the learner: a question of its own is open
    for their answer (``LiveLesson.answering``), or a task listens for their attempt (its
    preparation included: their first words begin the attempt). The browser shows it as
    their turn (``TURN_STATE`` ``learnerTurn``)."""
    if live is None:
        return False
    listening = getattr(live, "listening", None)
    return bool(getattr(live, "answering", False) or getattr(listening, "armed", False))


def _speaking(state: Any, work: Any, *, what: str, answered: bool = False) -> Any:
    """``work`` as lesson work that starts the session's next generation
    (``LiveLesson.speaking``): a failure in it is recovered aloud. As it is when the
    session's lesson has no such wrapper."""
    speaking = getattr(getattr(state, "live_lesson", None), "speaking", None)
    return speaking(work, what=what, answered=answered) if callable(speaking) else work


def turn_end_work(
    state: Any, work: Any, *, role: str, text: str, interrupted: bool, scripted: bool,
) -> Any:
    """The handling of a conversation item's end, as it goes on the turn lane. Only the end
    of a tutor turn heard to its end, neither scripted nor cut by the pause, can carry the
    lesson's next beat (``LiveLesson.tutor_final``): that one starts a generation, so a
    failure before the beat starts is recovered aloud. Every other end (the learner's, one
    they spoke over, a scripted line, a turn the pause cut) starts nothing: a failure in it
    is bookkeeping, logged, and never says "one moment" over the learner."""
    carries = (
        role == "assistant" and bool(text) and not interrupted and not scripted
        and not getattr(state, "paused", False)
    )
    return _speaking(state, work, what="turn_end") if carries else work


def _typed_turn_card(state: Any, text: str, *, spoken: bool = True) -> str | None:
    """The card for a learner turn that arrived as an action (a typed line, the "I'm
    confused" tap). A card that cannot be built goes to the turn's boundary, which says the
    recovery and gives the floor back; None then, and nothing is generated. No beat of the
    learner's turn was made current, so none is marked failed."""
    try:
        return state.live_lesson.user_turn(text, spoken=spoken)
    except Exception as error:
        boundary = getattr(state, "boundary", None)
        if boundary is None:
            raise
        boundary.crashed("card", error, answered=True, failed=None)
        return None


def learner_turn_card(state: Any, heard: str) -> str | None:
    """The card a learner's spoken turn rides, or None when the lesson takes no turn for
    it: paused, ending, words over the greeting, words a task's listening took, or a card
    that could not be built (the turn's boundary says the recovery and gives the floor
    back). ``TutorAgent.on_user_turn_completed`` stops the reply on None."""
    from tutor_agent.lesson.brain_log import brain

    session_id = getattr(state, "session_id", None)
    live = state.live_lesson
    if state.paused:
        # Words caught as the pause landed are not an answer: the lesson does not move
        # and nothing is said back.
        brain("heard", session=session_id, text=heard, dropped="paused")
        return None
    if state.ending:
        brain("heard", session=session_id, text=heard, dropped="the lesson is ending")
        return None
    if live is not None and not live.started:
        # Words over the greeting, before its question was asked: the lesson has nothing
        # to answer yet, and a stray phrase must not open it (2026-10-12: "sorry, sorry"
        # one second into the greeting opened the lesson as a feeling).
        log.info("learner spoke before the greeting ended; dropped session=%s", session_id)
        brain("heard", session=session_id, text=heard, dropped="before the greeting ended")
        return None
    try:
        if live.heard_voice(heard):
            # A task is listening (ADR-048): the words join the attempt, end a preparation
            # window, or are the voice a typed task ignores. Nothing is generated for
            # them; the attempt goes to the engine whole when it ends.
            brain(
                "heard", session=session_id, text=heard, dropped=None,
                listening=live.listening.mode or "ended",
            )
            return None
        brain("heard", session=session_id, text=heard, dropped=None)
        return live.user_turn(heard)
    except Exception as error:
        boundary = getattr(state, "boundary", None)
        if boundary is None:
            raise
        # No beat of the learner's turn was made current: the beat on the floor, which
        # may still be playing, is not marked.
        boundary.crashed("card", error, answered=True, failed=None)
        return None


def make_student_action_handler(
    *,
    session_id: str,
    state: ClassroomState,
    session: Any,
    publisher: EnvelopePublisher,
    schedule: Callable[[Any], None],
    control: Callable[[Any], None],
    student_identity: str | None = None,
) -> Callable[[Any], None]:
    """The ``room.on("data_received")`` callback: parse, hand off, return. Pause, resume and
    Exit go to the control lane (``control``), which never waits on lesson work or storage;
    everything else is lesson work on the turn lane (``schedule``)."""

    def on_data_received(packet: Any) -> None:
        if (
            student_identity is not None
            and getattr(getattr(packet, "participant", None), "identity", None) != student_identity
        ):
            return
        action = parse_student_action(packet, session_id)
        if action is None:
            return
        log.info("student action=%s session=%s", action.action, session_id)
        arrived = _loop_time()
        from tutor_agent.lesson.brain_log import brain  # truth lane: pause_ack_ms

        brain("student_action_received", session=session_id, kind=action.action)
        if action.action in ("media_ready", "media_error") and action.asset_id:
            # A picture's receipt is not lesson work: it is taken now, so the turn whose
            # first audio waits for it (``LiveLesson.media_hold``) never waits behind
            # itself in the lesson's queue. A recording's error still goes on to the queue.
            receipt = getattr(getattr(state, "live_lesson", None), "media_ready", None)
            if callable(receipt):
                receipt(action.asset_id, ok=action.action == "media_ready")
            if action.action == "media_ready":
                return
        if action.action == ACTION_LEAVE:
            # Exit: the browser disconnects right after this. Its going is the end of the
            # lesson, not an absence to wait out, and nothing more is said to it.
            state.left = True
            _interrupt_now(session)
        if action.action == "pause":
            # A pause takes effect now, not when the task queue reaches it (TCY: "when someone
            # is pausing it, it's not getting paused"). The queued handler below does the
            # bookkeeping: turn state, cursor, checkpoint.
            state.paused = True
            publisher.captions_paused = True
            greeting = getattr(state, "greeting_playback", None)
            if greeting is not None and greeting.pending:
                greeting.pause()
            _interrupt_now(session)

        if action.action in (ACTION_CHAT, ACTION_CONFUSED, ACTION_DREW) and not state.paused:
            took_floor = getattr(getattr(state, "live_lesson", None), "learner_took_floor", None)
            if callable(took_floor) and (action.text or "").strip().lower() != HAND_LOWERED:
                # The learner has the floor from now: lesson work queued for the turn
                # before (a replay, a beat) is stale when it comes up.
                took_floor()

        def hand_off(*, attended: bool = False) -> None:
            if action.action in CONTROL_ACTIONS:

                async def timed() -> None:
                    await timed_control(
                        handle_student_action(
                            action, state=state, session=session, publisher=publisher,
                            attended=attended,
                        ),
                        session_id=session_id, kind=action.action, arrived=arrived,
                    )

                control(timed())
                return

            def enqueue() -> None:
                work = handle_student_action(
                    action, state=state, session=session, publisher=publisher, attended=attended
                )
                if action.action in LEARNER_TURN_ACTIONS:
                    # A turn of the learner's: if its handling fails before the reply that
                    # answers it starts, they are told, never left in silence.
                    work = _speaking(state, work, what=action.action, answered=True)
                schedule(work)

            greeting = getattr(state, "greeting_playback", None)
            if (
                greeting is not None and greeting.pending
                and action.action in (ACTION_CHAT, ACTION_CONFUSED, ACTION_DREW)
            ):
                greeting.defer(enqueue)
            else:
                enqueue()

        if action.action == ACTION_CHAT and (action.text or "").strip():
            # A typed line or an upload stops the tutor the moment it arrives, not when
            # the queue reaches it. The reply is queued only once the cut-off speech is
            # in the chat context, so the lesson sees the interruption before the words.
            stopped = _interrupt_speech(session)
            if action.asset_id:
                _acknowledge_upload(session, state.active_locale)

            if isinstance(stopped, asyncio.Future) and not stopped.done():
                stopped.add_done_callback(lambda _stopped: hand_off(attended=True))
                return
            if inspect.iscoroutine(stopped):

                async def after_stop() -> None:
                    await stopped
                    hand_off(attended=True)

                schedule(after_stop())
                return
            hand_off(attended=True)
            return
        hand_off()

    return on_data_received


# ---------------------------------------------------------------------------
# The session
# ---------------------------------------------------------------------------


def tutor_room_options() -> Any:
    """The room's ``RoomOptions``: the tutor's voice, no transcription of LiveKit's own, and
    a learner who can leave and come back.

    The voice is published as plain Opus, without RED (``audio/red``). RED sends each
    packet again inside the next, roughly doubling the voice's bytes, to cover packets a
    UDP path loses; on a TCP-only media path nothing is lost, and the extra bytes share the
    one connection with every envelope, so a stall holds back more of both.

    The room publishes no transcription (``text_output=False``). LiveKit's room output
    would send the tutor's words twice more beside the voice (a ``Transcription`` packet
    carrying the whole utterance so far at every word, and an ``lk.transcription`` text
    stream) and the learner's every interim transcript, about 210 KB for one long tutor
    turn; the browser reads none of it. Its captions are this worker's ``CAPTION``
    envelopes, paced by the synchronizer ``synchronize_captions`` puts in front of the
    voice."""
    from livekit import rtc
    from livekit.agents.voice.room_io import AudioOutputOptions, RoomOptions

    return RoomOptions(
        audio_output=AudioOutputOptions(
            track_publish_options=rtc.TrackPublishOptions(
                source=rtc.TrackSource.SOURCE_MICROPHONE, red=False,
            ),
        ),
        text_output=False,
        # A reload or a dropped network is not the end of the lesson: the session stays
        # open, paused, and the learner rejoins where they were (``learner_left``).
        close_on_disconnect=False,
    )


def synchronize_captions(session: Any, caption_output: Any) -> Any:
    """Pace the captions by the voice's playout: LiveKit's ``TranscriptSynchronizer``
    between the session and the room's audio output, with ``caption_output`` the only text
    after it. Each word reaches ``TutorCaptionOutput`` as it becomes audible, which times
    the captions and the board's ink; nothing of the text goes to the room.

    Called once ``AgentSession.start`` has put the room's audio output in place and before
    anything is said (the agent says nothing on entering; the greeting waits for the
    learner). Returns the synchronizer, to be closed when the session closes, or None when
    the session has no audio output to pace by."""
    from livekit.agents.voice.transcription import TranscriptSynchronizer

    output = getattr(session, "output", None)
    audio = getattr(output, "audio", None)
    if output is None or audio is None:
        return None
    synchronizer = TranscriptSynchronizer(
        next_in_chain_audio=audio, next_in_chain_text=caption_output,
    )
    output.audio = synchronizer.audio_output
    output.transcription = synchronizer.text_output
    return synchronizer


async def run_livekit_agent_session(
    ctx: Any,
    *,
    settings: Settings,
    handoff: AgentDispatchHandoff,
) -> None:
    """Teach the lesson the launch is pinned to, in one LiveKit room."""
    from livekit.agents import Agent, AgentSession, APIConnectOptions, APIError, AutoSubscribe
    from livekit.agents.voice.agent_session import SessionConnectOptions

    from tutor_agent.lesson.central import LessonRef, LessonStore, central_lesson
    from tutor_agent.lesson.compiler import CompileError
    from tutor_agent.lesson.live import LiveLesson, learner_known, lesson_plan
    from tutor_agent.lesson.status import report_lesson_status
    from tutor_agent.lesson.turn_taking import (
        endpointing_delays,
        noise_reason,
        stt_context,
    )
    from tutor_agent.plugins.compiler_llm import build_compiler_model
    from tutor_agent.plugins.media_understanding import MediaUnderstanding
    from tutor_agent.plugins.tts_selection import (
        GATING,
        billing_identity,
        configured_voice,
        live_stt,
        live_tts,
        load_vad,
        reports_sentence_timings,
        sync_session_language,
        warm_batch_stt,
    )

    lesson_ref = handoff.launch.lesson
    if lesson_ref is None:
        # The launch names the prepared lesson a session is pinned to; that reference,
        # and nothing else, is what the worker teaches.
        raise ValueError("launch names no lesson; the worker teaches only a prepared lesson")

    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    room = ctx.room
    session_id = room.name.rsplit("__sess_", 1)[-1]
    publisher = EnvelopePublisher(room, session_id)
    session_started_at: float | None = None
    #: The record's end reason should the room close with no ending of the lesson's own:
    #: ``disconnected`` while the learner is not in the room (not joined yet, or their
    #: browser went away), ``student`` while they are. Every ending sets its own.
    session_end_reason = END_DISCONNECTED

    prefs = resolve_preferences(settings, handoff)
    settings = apply_preferences(settings, prefs)
    tts_provider, tts_model = billing_identity(settings)
    llm = build_llm_chain(settings, prefs.provider)
    log.info(
        "session preferences provider=%s voice=%s session=%s",
        prefs.provider,
        session_voice(settings, prefs),
        session_id,
    )

    # The cursor's view of the lesson: the launch's plan id and locale, the lesson's
    # segments as units once the lesson is loaded.
    plan = LessonPlan(
        lesson_plan_id=handoff.lesson_plan_id,
        title=handoff.launch.topic_title or lesson_ref.lesson_id,
        locale=handoff.launch.locale,
        units=(),
    )
    lesson_compile_rows: list[dict[str, Any]] = []
    #: Seconds of lesson recordings this session transcribed while preparing the lesson.
    prepared_stt_seconds = 0.0
    compiler_model = None
    # A lesson is prepared by the preparation model (LIMITS.session.providers.prepare),
    # whatever model this session teaches on: the plan is made once and taught to every
    # learner. A lesson prepared earlier is taught from the stored copy.
    understanding = MediaUnderstanding(settings)
    try:
        # Prepared once and shared: taught from the stored lesson, or prepared here
        # under a lease when this learner is the first to open it.
        built: list[Any] = []

        def compiler() -> Any:
            built.append(build_compiler_model(settings))
            return built[-1]

        central = await central_lesson(
            LessonRef(handoff.tenant_id, lesson_ref.lesson_id, lesson_ref.version),
            store=LessonStore(settings),
            owner=session_id,
            understanding=understanding,
            model_factory=compiler,
        )
        lesson_blueprint, cache_hit = central.blueprint, not central.prepared_here
        # The paragraphs the plan's ids name: read as the compile read them.
        lesson_source = central.source(locale=plan.locale)
        compiler_model = built[-1] if built else None
    except (CompileError, Exception) as error:  # noqa: BLE001 - reported, never taught around
        # A failed prepare is shown to the learner on the start screen and the room closes.
        # The reason is reported to the learner in one line; the log keeps the traceback.
        log.warning("lesson compile failed session=%s: %s", session_id, error, exc_info=True)
        await report_lesson_status(
            settings,
            session_id=session_id,
            tenant_id=handoff.tenant_id,
            status="failed",
            error=str(error) or type(error).__name__,
        )
        ctx.shutdown("lesson compile failed")
        return
    plan = lesson_plan(lesson_blueprint, plan)
    publisher.lesson_title = lesson_blueprint.title or plan.title
    publisher.lesson_subtitle = lesson_blueprint.subtitle or None
    usage = lesson_blueprint.usage
    if not cache_hit and (described := understanding.describe_row()) is not None:
        lesson_compile_rows.append(described)
    if not cache_hit:
        prepared_stt_seconds = float(understanding.usage["transcribedSeconds"])
    if not cache_hit and usage.get("calls") and compiler_model is not None:
        # A compile is part of the first learner's lesson cost; a cache hit costs none.
        lesson_compile_rows.append(
            {
                "provider": compiler_model.provider,
                "model": compiler_model.model,
                "inputTokens": int(usage.get("promptTokens", 0)),
                "cachedInputTokens": int(usage.get("cachedTokens", 0)),
                "outputTokens": int(usage.get("completionTokens", 0)),
            }
        )
    log.info(
        "teaching the compiled lesson session=%s targets=%d cache_hit=%s warnings=%d "
        "paragraphs=%d source_is_plans=%s",
        session_id,
        len(lesson_blueprint.targets),
        cache_hit,
        len(lesson_blueprint.warnings),
        len(lesson_source.paragraphs),
        lesson_source.digest == lesson_blueprint.source_digest,
    )
    # "Start lesson" appears in the browser only now.
    await report_lesson_status(
        settings, session_id=session_id, tenant_id=handoff.tenant_id, status="ready"
    )

    scripted_lines: set[str] = set()
    scripted_handles: list[Any] = []
    #: Tutor turns in a row whose speech failed at the voice provider.
    lost_turns = 0
    voice_gone = False
    greeting_playback = _GreetingPlayback()

    def record_end_reason(reason: str) -> None:
        nonlocal session_end_reason
        session_end_reason = reason

    def remember_scripted(text: str, handle: Any) -> None:
        # A closing line is not a teaching turn (``publish_and_advance``).
        scripted_lines.add(text.strip())
        scripted_handles.append(handle)

    state = ClassroomState(session_id, plan, publisher)
    turn_metrics = attach_turn_metrics(session_id)  # truth lane: a turn_metrics line a turn
    turn_journal = None  # truth lane: set once the checkpoint's lease generation is known
    #: The session clock the brain log's ``t=`` fields count from (the board's own starts
    #: in the same instant), and the dev-only board ledger file beside the transcript.
    clock0 = time.monotonic()
    board_ledger_file = start_board_ledger(getattr(settings, "dev_transcript_dir", ""), session_id)

    def speech_event(what: str, **fields: Any) -> None:
        """One ``speech`` brain line: a voice segment's start, end or stop reason."""
        from tutor_agent.lesson.brain_log import brain

        live = state.live_lesson
        turn = live.engine.turn_no if live is not None else None
        brain(
            "speech", session=session_id, turn=turn, t=round(time.monotonic() - clock0, 1),
            what=what, **fields,
        )

    state.dev_trace = DevTrace(publisher, enabled=getattr(settings, "dev_trace", False))
    if state.dev_trace.enabled:
        log.info("dev trace enabled session=%s", session_id)
        record_paragraphs(state.dev_trace, lesson_source)
        record_blueprint(
            state.dev_trace, lesson_blueprint, lesson_source, cache_hit=cache_hit,
        )
        # A browser that reconnects lost its copy of the log: send it again.
        on_room_event = getattr(room, "on", None)
        if callable(on_room_event):
            on_room_event("participant_connected", lambda *_: state.dev_trace.replay())
    checkpoint_client = None
    #: The lesson's checkpoint from a previous worker, restored once LiveLesson exists.
    lesson_saved: dict[str, Any] | None = None
    previous_opening_id = ""
    finalizing = False
    # The lesson is checkpointed so an interrupted session resumes where it left off;
    # without an internal web origin it simply is not.
    if getattr(settings, "web_internal_url", ""):
        from tutor_agent.checkpoint import (
            LESSON_KIND,
            CheckpointClient,
            CheckpointConflict,
            CheckpointWriter,
            lesson_snapshot,
        )

        checkpoint_client = CheckpointClient(
            base_url=settings.web_internal_url,
            secret=getattr(settings, "worker_shared_secret", "") or settings.livekit_api_secret,
            session_id=session_id,
            tenant_id=handoff.tenant_id,
        )
        saved = await checkpoint_client.claim()
        # truth lane: the turn journal numbers this worker's turns from its lease generation.
        turn_journal = state.turn_journal = session_journal(
            settings, session_id=session_id, tenant_id=handoff.tenant_id,
            lease_generation=int(saved.get("leaseGeneration") or 1),
        )
        previous_opening_id = str(saved.get("lastOpeningId") or "")
        if saved.get("checkpoint") and saved["checkpoint"].get("kind") == LESSON_KIND:
            lesson_saved = saved["checkpoint"]

        def current_snapshot() -> dict[str, Any]:
            return lesson_snapshot(state)

        async def save_lesson(full: bool) -> bool | None:
            """One write of the session's checkpoint writer: the newest snapshot, or only
            the lease. Ownership lost stops this worker; a transient failure is the
            writer's to retry. A snapshot's write is timed for the turn metrics (``save``)."""
            from tutor_agent.lesson.brain_log import brain  # truth lane: save_ms

            started = time.monotonic()  # truth lane
            try:
                saved = await checkpoint_client.write(
                    "save", current_snapshot if full else None
                )
            except CheckpointConflict:
                ctx.shutdown("worker ownership lost")
                raise
            except Exception:
                if full:  # truth lane
                    brain("save", session=session_id, ok=False,
                          ms=round((time.monotonic() - started) * 1000))
                raise
            if full:  # truth lane
                brain("save", session=session_id, ok=True,
                      ms=round((time.monotonic() - started) * 1000))
            if saved.get("sessionEnded") and not finalizing:
                ctx.shutdown("session ended by TCY")
                return False
            return None

        state.checkpoint_writer = CheckpointWriter(save_lesson)

    def end_now(cause: str, detail: str) -> None:
        """The lesson ends for ``cause``: control work, started at once, never queued
        behind lesson work (``SessionEnding.end`` runs once)."""
        state.watch(ending.end(cause, detail))

    #: The session's lanes (``session_lanes``): control, turn, ink, captions and signals.
    #: Lesson work waits for the ink queued before it; the ink never waits for lesson work;
    #: nothing waits for storage. A failure that reaches a lane is bookkeeping, logged with
    #: its traceback; lesson work that starts a generation recovers its own failure aloud.
    lanes = SessionLanes(session_id=session_id)
    board_owner, caption_owner, signal_owner = lanes.ink, lanes.captions, lanes.signals
    control_lane = lanes.control
    # truth lane: lesson work that waited behind earlier work, for queue_ms.
    from tutor_agent.lesson.brain_log import brain as brain_line

    lanes.turn.waited = lambda seconds: brain_line(
        "queue_wait", session=session_id, ms=round(seconds * 1000)
    )
    heartbeat_task = None
    previous_usage = json.loads(json.dumps(state.usage_checkpoint))
    cost_trace = CostTrace.from_env(session_id)
    if cost_trace is not None:
        cost_trace.emit(
            "tts_configuration",
            provider=tts_provider,
            model=tts_model,
            voice=configured_voice(settings, state.active_locale),
        )
    # Close diagnostics only after the session finalizer: JobContext shutdown
    # callbacks run concurrently with the SDK's final provider-metric flush.
    # Startup failures retain a flushed partial trace without a completion footer.
    live_totals = session_usage_totals(None)
    live_rows: list[dict[str, Any]] = []
    #: Model calls made beside the conversation: the compile and image descriptions.
    planner_rows: list[dict[str, Any]] = []

    reserved_usd = float(previous_usage.get("reservedUsd", 0))

    def refresh_usage() -> None:
        rows = merge_rows(previous_usage.get("llmRows", []), live_rows, planner_rows)
        totals = {
            key: previous_usage.get("totals", {}).get(key, 0) + value
            for key, value in live_totals.items()
        }
        totals["llm_input_tokens"] = sum(row["inputTokens"] for row in rows)
        totals["llm_output_tokens"] = sum(row["outputTokens"] for row in rows)
        if not previous_usage:
            # Preparing the lesson is part of the first learner's speech-to-text cost. A
            # resumed session's saved totals already hold it.
            totals["stt_seconds"] = totals.get("stt_seconds", 0) + prepared_stt_seconds
        state.usage_checkpoint = {
            "llmRows": rows,
            "totals": totals,
            "breakdown": [price_llm(row) for row in rows],
            "reservedUsd": reserved_usd,
        }
        known_rows = speech_rows(
            totals, tts_provider=tts_provider, tts_model=tts_model,
        ) + state.usage_checkpoint["breakdown"]
        state.usage_checkpoint["meteredUsd"] = sum(
            float(row["meteredUsd"]) for row in known_rows if row["meteredUsd"] is not None
        )
        state.usage_checkpoint["pricingComplete"] = all(
            row["meteredUsd"] is not None
            and row.get("pricingStatus", "estimated") in ("estimated", "priced")
            for row in known_rows
        )

    refresh_usage()

    if lesson_compile_rows:
        planner_rows.extend(lesson_compile_rows)
        refresh_usage()

    if checkpoint_client is not None:

        async def heartbeat() -> None:
            # The lease is renewed by every write; with nothing written for a third of it, a
            # write that carries no checkpoint renews it. Nothing waits for either.
            interval = MATERIALS["checkpoint"]["leaseSeconds"] / 3
            while True:
                await asyncio.sleep(interval)
                state.checkpoint_writer.renew(quiet_seconds=interval)

        heartbeat_task = asyncio.create_task(heartbeat())
        heartbeat_task.add_done_callback(_log_callback_failure)
    speech_limits = SESSION["sarvam"]
    llm_limits = SESSION["llm"]
    turn_detection = build_turn_detection(settings)
    log.info(
        "turn detection session=%s mode=%s",
        session_id,
        getattr(turn_detection, "model", turn_detection),
    )

    session_tts = live_tts(settings, locale=state.active_locale)
    if hasattr(session_tts, "observer"):
        # What the voice measured (each turn's first byte, every request that had to open a
        # socket first, every socket its keeper made fresh) is a ``speech`` brain line,
        # which the turn metrics read.
        session_tts.observer = speech_event
    session_stt, gated_vad = live_stt(settings, prompt=stt_context(lesson_blueprint))
    gated = gated_vad is not None
    #: What the recogniser still owes of speech it heard (``turn_taking.Hearing``): the
    #: lesson's turn detector holds a turn while words of it are still to come.
    hearing = getattr(turn_detection, "hearing", None)
    if hearing is not None:
        hearing.interim = bool(
            getattr(getattr(session_stt, "capabilities", None), "interim_results", True)
        )
    # The realtime stream needs a local VAD too. Without one LiveKit never learns when
    # the learner starts or stops speaking (it forwards the STT's own speech events
    # only in "stt" turn detection), so two noise words in a partial transcript paused
    # the tutor and nothing ever resumed it: the false-interruption timer is armed by
    # an end of speech that never came.
    session_vad = gated_vad if gated else load_vad()
    if gated:
        # `schedule` is defined further down; this runs during the join wait anyway.
        asyncio.create_task(warm_batch_stt(session_stt)).add_done_callback(_log_callback_failure)
    log.info(
        "stt gating session=%s mode=%s", session_id, getattr(settings, "stt_gating", "stream")
    )
    session = AgentSession(
        conn_options=SessionConnectOptions(
            # A gated batch request that hangs must fail fast; the segment is lost
            # either way, but the learner is not left paused for 10 s.
            stt_conn_options=(
                APIConnectOptions(
                    max_retry=0,
                    timeout=float(GATING["requestTimeoutSeconds"]),
                )
                if gated
                else APIConnectOptions()
            ),
            llm_conn_options=APIConnectOptions(
                max_retry=int(llm_limits["maxRetries"]),
                retry_interval=float(llm_limits["retryIntervalSeconds"]),
                timeout=float(llm_limits["requestTimeoutSeconds"]),
            ),
            max_unrecoverable_errors=int(llm_limits["maxUnrecoverableErrors"]),
        ),
        stt=session_stt,
        vad=session_vad,
        llm=llm,
        tts=session_tts,
        turn_handling={
            "turn_detection": turn_detection,
            "endpointing": {
                "mode": "fixed",
                **endpointing_delays(),
            },
            "interruption": {
                "enabled": True,
                # The local VAD decides; LiveKit's adaptive detector is a cloud model.
                "mode": "vad",
                "min_duration": speech_limits["interruptionMinSeconds"],
                # Backchannels ("mm-hmm", "okay", a cough) must not stop the lesson:
                # the interruption needs this many transcribed words first. Gated STT
                # has no interim transcripts (they arrive after the utterance ends), so
                # there the VAD alone decides and min_duration is the only filter.
                "min_words": (
                    0 if gated else speech_limits["interruptionMinWords"]
                ),
                "resume_false_interruption": True,
                # Gated transcripts arrive only after the utterance ends plus one batch
                # round-trip, so the false-interruption window must outlast both.
                **(
                    {
                        "false_interruption_timeout": float(
                            GATING["falseInterruptionSeconds"]
                        )
                    }
                    if gated
                    else {}
                ),
            },
            # The final learner-turn hook injects the beat card and the finalized
            # transcript, which a speculative generation would not have.
            "preemptive_generation": {"enabled": False},
        },
        # The voice returns each sentence with its measured place in the audio, and the
        # caption is paced by those times. The [[note]] markers are stripped from what
        # the voice receives; the timeline that remembers them rides the timed sentences
        # to the caption sink (``tts_node``, ``transcription_node``).
        use_tts_aligned_transcript=reports_sentence_timings(settings),
        # The voice receives the text as the caption shows it, figures as written; it says
        # them as words itself (``rumik_tts.TTS.voice_text``), so the timed text it returns
        # is the caption's and the markers' letter offsets count the same letters.
        tts_text_transforms=list(TTS_TEXT_TRANSFORMS),
    )

    def lesson_over(reason: str) -> None:
        """The lesson has ended (``SessionEnding``): the job is asked to stop, and the
        session's own end (the lanes drained, the last save, the record, the journal) starts
        now. LiveKit closes the AgentSession, its providers' sockets included, before it runs
        a single shutdown callback, and that close can take as long as a socket takes to
        close (live, 3 Nov 2026: 22 s after the learner left); nothing of the lesson's end
        waits for it."""
        ctx.shutdown(reason)
        state.watch(await_finish())

    #: The one ending of this session: every way the lesson ends goes through it.
    ending = SessionEnding(
        session_id=session_id,
        state=state,
        session=session,
        publisher=publisher,
        shutdown=lesson_over,
        on_reason=record_end_reason,
        speaking=lambda: latest_agent_state == "speaking",
        scripted=remember_scripted,
    )
    state.end_lesson = ending.end
    state.tutor_speaking = lambda: latest_agent_state == "speaking"

    def say_line(line: str) -> None:
        """A scripted line outside the lesson's turns (a model still being tried, a failed
        turn's recovery): no model call, kept out of the chat context, never a tutor turn."""
        scripted_lines.add(line.strip())
        try:
            session.say(line, allow_interruptions=True, add_to_chat_ctx=False)
        except RuntimeError as error:  # the session is not running
            log.info("line not said session=%s: %s", session_id, error)
    #: Unrecoverable provider errors in a row: the lesson ends, saying why, one error
    #: before LiveKit would close the session silently. A quiet recogniser socket (paused,
    #: away, muted, not yet joined) is no error, and a recogniser failure is unrecoverable
    #: only while the learner's words are owed (``realtime_stt.ReopeningSTT``).
    provider_errors = ProviderErrorRun(int(llm_limits["maxUnrecoverableErrors"]))

    def sync_speech_language(locale: str) -> None:
        sync_session_language(session_tts, settings, locale)

    state.on_language_change = sync_speech_language
    if cost_trace is not None:
        cost_trace.attach(session)
    latest_agent_state = "initializing"
    latest_user_state = "listening"
    #: The learner's latest transcript and whether it was final, for the barge-in line.
    latest_transcript: tuple[str, bool] = ("", False)
    #: Voice segments started so far: the ``seg`` field of every ``speech`` line.
    speech_segments = 0

    #: Lesson work on the turn lane, after the ink queued before it.
    schedule = lanes.schedule
    state.lesson_lane = schedule

    async def publish_agent_state(state_name: str) -> None:
        # ``listening`` says whose turn it is as it stands; a turn's end that hands the floor
        # over is told again once it has settled (``publish_floor``).
        await publisher.publish_turn_state(
            state_name,
            learner_turn=(
                floor_is_learners(state.live_lesson) if state_name == "listening" else None
            ),
        )
        if state_name != "speaking":
            await publisher.publish_character_rest()

    async def publish_floor() -> None:
        """The floor may have changed hands as a turn's end settled (a question opened, a
        task armed): while the tutor is listening, the browser is told whose turn it is."""
        if latest_agent_state in ("listening", "idle"):
            await publisher.publish_turn_state(
                "listening", learner_turn=floor_is_learners(state.live_lesson)
            )

    def on_agent_state(event: Any) -> None:
        nonlocal latest_agent_state, lost_turns
        old_state = str(getattr(event, "old_state", "") or "")
        log.info(
            "agent state %s -> %s session=%s",
            old_state or "?",
            event.new_state,
            session_id,
        )
        latest_agent_state = event.new_state
        speech_event("state", state=str(event.new_state))  # truth lane: heard_ms, silent turns
        if event.new_state == "speaking":
            lost_turns = 0
            provider_errors.spoke()
        # A barge-in is LiveKit taking the floor off the tutor while the learner is
        # speaking, never raw VAD. By the time the agent leaves `speaking` the
        # interruption gate (`min_duration`, `interruptionMinWords`) has already
        # passed, so a cough or an "mm-hmm" no longer invalidates the board or
        # tells the browser the lesson was cut off.
        barged_in = (
            old_state == "speaking"
            and event.new_state != "speaking"
            and latest_user_state == "speaking"
        )
        if barged_in:
            if cost_trace is not None:
                cost_trace.emit("interruption", source="agent_state_changed")
            log.info("student spoke over the tutor: barge-in session=%s", session_id)
            # Why the voice stopped: the transcript LiveKit had when it took the floor, or
            # only the learner's voice (VAD) when no words were transcribed yet.
            heard_text, heard_final = latest_transcript
            speech_event(
                "barge_in", heard=heard_text or None, final=heard_final if heard_text else None,
                trigger="transcript" if heard_text else "vad",
                agent_state=str(event.new_state),
            )
            signal_owner.enqueue(publisher.publish_character_rest())
            # `interrupt()` publishes BARGE_IN then TURN_STATE=interrupted, which is
            # the state the browser needs; the mapped state below would only undo it.
            # Control work: it never waits behind lesson work.
            control_lane.enqueue(timed_control(
                state.lifecycle.interrupt(), session_id=session_id, kind="barge_in",
            ))
            return
        mapped = {
            "initializing": "thinking",
            "idle": "listening",
            "listening": "listening",
            "thinking": "thinking",
            "speaking": "speaking",
        }.get(event.new_state)
        if mapped is not None:
            signal_owner.enqueue(publish_agent_state(mapped))

    #: Whether the endpointing in force is the one for an open answer (``endpointing_delays``).
    endpointing_answering = False

    def apply_endpointing(live: Any) -> None:
        """The pause that will end what the learner says is held for ``answerDelaySeconds``
        while a question of the tutor's is open and the floor is theirs, else
        ``minDelaySeconds``. LiveKit reads the delay as that pause starts, so it is set
        whenever the floor changes (the greeting's question opens, a tutor turn's end is
        settled) and again as the learner starts speaking: a short sound the voice detector
        never hears is still a pause in an open answer (live, 6 Nov 2026, c63a6205: the
        learner's voice over the greeting came before its question was open, and the filler
        that began their answer, which the voice detector missed, came under the delay for
        no question open)."""
        nonlocal endpointing_answering
        answering = bool(live is not None and getattr(live, "answering", False))
        if answering == endpointing_answering:
            return
        delays = endpointing_delays(answering=answering)
        try:
            session.update_options(endpointing_opts={"mode": "fixed", **delays})
        except Exception as error:  # noqa: BLE001 - the last delays stand; the lesson goes on
            log.warning("endpointing not updated session=%s: %s", session_id, error)
            return
        endpointing_answering = answering
        from tutor_agent.lesson.brain_log import brain

        brain("endpointing", session=session_id, answering=answering, **delays)

    #: The realtime recogniser is told when the voice detector hears the learner: a failure
    #: of its counts towards ``hearing_down`` only while their words are owed.
    learner_voice = getattr(session_stt, "learner_voice", None)

    def on_user_state(event: Any) -> None:
        nonlocal latest_user_state
        log.debug("user state -> %s (agent %s)", event.new_state, latest_agent_state)
        latest_user_state = event.new_state
        if callable(learner_voice):
            learner_voice(event.new_state == "speaking")
        live = state.live_lesson
        if event.new_state == "speaking":
            # truth lane: their voice while a turn's answer is being made takes that floor
            # (``TurnMetrics``: the turn is superseded, not silent).
            speech_event("learner_speaking")
            apply_endpointing(live)
            if live is not None:
                live.learner_speaking()  # a task's silence count waits for the voice to stop
        elif event.new_state == "listening" and getattr(event, "old_state", None) == "speaking":
            if live is not None:
                live.learner_quiet()

    def on_false_interruption(event: Any) -> None:
        """LiveKit decided the overlap was not an interruption and resumed the tutor.

        The browser has to hear that as clearly as it heard the barge-in, or a
        single backchannel leaves it showing `interrupted` for the rest of the turn.
        ``agent_state_changed`` fires on the same resume; publishing here as well is
        deliberate belt and braces, and a repeated ``speaking`` is idempotent.
        """
        resumed = bool(getattr(event, "resumed", False))
        log.info("false interruption session=%s resumed=%s", session_id, resumed)
        speech_event("false_interruption", resumed=resumed, paused=state.paused)
        if state.paused:
            # LiveKit took the pause for a false alarm and picked the speech back up.
            _interrupt_now(session)
            return
        if resumed:
            # The barge-in dropped every speaking cue the browser had queued for this
            # speech, and its windows may all be out already: a fresh window (after the
            # barge-in's epoch, audible at once) puts the mouth back with the voice.
            speech_event("speaking_reannounced")
            signal_owner.enqueue(publisher.publish_speech_window(SILENT_SEGMENT_DURATION_US))

    last_spoken_error = float("-inf")

    def on_error(event: Any) -> None:
        # A provider hiccup must never be silence. TTS is a different vendor from
        # the LLM, so when the model stalls we can still tell the student what is
        # happening, once per cooldown, without polluting the chat context.
        nonlocal last_spoken_error, lost_turns, voice_gone
        error = getattr(event, "error", None)
        error_type = str(getattr(error, "type", "") or "")
        run_out = provider_errors.failed(error_type, getattr(error, "recoverable", None))
        if run_out is not None and not ending.started:
            # One more and LiveKit closes the session on its own, saying nothing: the
            # lesson ends now instead, with a line that says why (none for a voice that
            # is gone), and the learner can rejoin and carry on.
            log.error(
                "%s unrecoverable %s in a row; ending session=%s",
                provider_errors.counts.get(error_type), error_type, session_id,
            )
            end_now(run_out, f"{error_type} {provider_errors.limit} times in a row")
            return
        voice_failed = (
            error_type == "tts_error"
            and getattr(error, "recoverable", None) is False
            and not state.paused
        )
        if voice_failed and greeting_playback.voice_failed():
            # Startup owns this script and its bounded retry. Regenerating a lesson
            # beat here would teach before the opening question has been heard.
            pass
        elif voice_failed and lost_turns < int(llm_limits["lostTurnMaxRetries"]):
            # The turn was generated but never heard. Say it again, so the learner is not
            # left answering a question they did not hear.
            lost_turns += 1
            log.warning("tutor turn lost to the voice; saying it again session=%s", session_id)
            # For the turn it lost: dropped if the learner has spoken since.
            state.live_lesson.queue(
                state.live_lesson.say_again(), what="voice_lost", speaks=True,
            )
        elif voice_failed and not voice_gone:
            # Said again as often as allowed and still not heard: the voice is gone for
            # good. A lesson nobody can hear is not taught, and not metered, any longer;
            # the browser is told why, so the learner sees it instead of waiting.
            voice_gone = True
            log.error(
                "voice unavailable after %d lost turns; ending session=%s",
                lost_turns,
                session_id,
            )
            end_now("voice_unavailable", "voice provider unavailable")
        if error_type != "llm_error":
            # Speech errors are not spoken over (there is no voice to say them with),
            # but they must never be silent in the log: a TTS websocket that closes
            # mid-utterance is the difference between "the model stalled" and "the
            # vendor truncated the sentence", and only this line tells them apart.
            if error_type:
                log.warning(
                    "%s during session=%s recoverable=%s: %s",
                    error_type,
                    session_id,
                    getattr(error, "recoverable", None),
                    getattr(error, "error", error),
                )
                speech_event(
                    "provider_error", type=error_type,
                    recoverable=getattr(error, "recoverable", None),
                    error=type(getattr(error, "error", error)).__name__,
                    lost_turns=lost_turns,
                )
            return
        log.warning(
            "LLM error during session=%s recoverable=%s: %s",
            session_id,
            getattr(error, "recoverable", None),
            getattr(error, "error", error),
        )
        if getattr(error, "recoverable", None) is not True:
            # The model gave up: the failure reaches the turn's generation, whose boundary
            # settles the turn and says what the learner hears (``GenerationBoundary``).
            return
        # The model is being tried again: never silence meanwhile, once per cooldown.
        now = time.monotonic()
        if now - last_spoken_error < float(llm_limits["spokenErrorCooldownSeconds"]):
            return
        last_spoken_error = now
        say_line(THINKING_LINE)

    usage_updates = 0

    usage_owner = LatestTaskOwner(lambda: publish_usage(
        state, publisher, end=ending.end, tts_provider=tts_provider, tts_model=tts_model,
    ))

    def on_session_usage(event: Any) -> None:
        nonlocal usage_updates, live_totals, live_rows
        usage = getattr(event, "usage", None)
        live_totals = session_usage_totals(usage)
        live_rows = usage_rows(usage)
        refresh_usage()
        usage_updates += 1
        if usage_updates % USAGE_LOG_EVERY == 1:
            log.info("usage session=%s %s", session_id, state.usage_checkpoint["totals"])
        usage_owner.request()

    def on_conversation_item(event: Any) -> None:
        item = event.item
        text = (getattr(item, "text_content", None) or "").strip()
        # The turn this item ends is the one current as it arrives: its handling below waits
        # behind the board's ink, and the learner's words may start another turn meanwhile.
        owner = getattr(getattr(state, "live_lesson", None), "current", None)
        log.info(
            "transcript role=%s chars=%d interrupted=%s step=%s",
            getattr(item, "role", "?"),
            len(text),
            getattr(item, "interrupted", False),
            state.current_step_id,
        )
        append_turn(
            getattr(settings, "dev_transcript_dir", ""),
            session_id,
            str(getattr(item, "role", "")),
            text,
            interrupted=bool(getattr(item, "interrupted", False)),
        )
        if getattr(item, "role", "") == "assistant":
            speech_event(
                "turn_end", chars=len(text), interrupted=bool(getattr(item, "interrupted", False)),
            )
        # truth lane: every learner and tutor turn goes to the turn journal, whole.
        journal_conversation_item(
            turn_journal, state.live_lesson, item, owner=owner,
            scripted=text in scripted_lines or any(
                getattr(chat_item, "id", None) == getattr(item, "id", None)
                for handle in scripted_handles for chat_item in getattr(handle, "chat_items", [])
            ),
            words=_learner_words(item) if getattr(item, "role", "") == "user" else "",
            latency_ms=turn_metrics.current(),
        )
        # The three numbers that decide whether a reply "feels" fast, per turn,
        # so a slow session can be blamed on the right stage from the log alone:
        # end-of-turn decision and transcript delay on the learner's message,
        # LLM first token, TTS first byte and end-to-end on the tutor's.
        report = getattr(item, "metrics", None) or {}
        if isinstance(report, dict) and report:
            state.latency.observe(report)
            keys = (
                ("end_of_turn_delay", "eot"),
                ("transcription_delay", "stt"),
                ("llm_node_ttft", "llm_ttft"),
                ("tts_node_ttfb", "tts_ttfb"),
                ("e2e_latency", "e2e"),
            )
            parts = [f"{label}={float(report[key]):.2f}s" for key, label in keys if key in report]
            if parts:
                log.info(
                    "turn latency role=%s session=%s %s",
                    getattr(item, "role", "?"),
                    session_id,
                    " ".join(parts),
                )

        async def publish_and_advance() -> None:
            item = event.item
            interrupted = bool(getattr(item, "interrupted", False))
            role = getattr(item, "role", "")
            text = (
                _learner_words(item)
                if role == "user"
                else (getattr(item, "text_content", None) or "").strip()
            )
            if role == "user" and text and not interrupted:
                state.save_at_turn()
                # The transcript shows both sides: the learner's final words are captioned
                # as theirs the moment they are final (no interim pacing for the learner).
                caption_owner.enqueue(
                    publisher.publish_caption(
                        utterance_id=f"student-{getattr(item, 'id', '') or uuid.uuid4().hex[:10]}",
                        speaker=ENUMS["captionSpeaker"][1],
                        text=text,
                        final=True,
                    )
                )
            try:
                await publish_conversation_item(
                    event,
                    publisher=publisher,
                    unit_id=state.lifecycle.current.unit_id,
                    step_id=state.current_step_id,
                    handoff=handoff,
                )
            except Exception as error:  # noqa: BLE001 - transcript bookkeeping only
                log.warning("conversation item not recorded: %s", error)
            # Scripted lines (the greeting, the farewell) are not teaching turns.
            scripted = text in scripted_lines or any(
                getattr(chat_item, "id", None) == getattr(item, "id", None)
                for handle in scripted_handles
                for chat_item in getattr(handle, "chat_items", [])
            )
            if role == "assistant" and text and not scripted and not state.paused:
                await state.live_lesson.tutor_final(text, interrupted=interrupted, owner=owner)
                # The turn's end may have opened the floor on a question, or closed it.
                apply_endpointing(state.live_lesson)
                signal_owner.enqueue(publish_floor())
            elif role == "assistant" and text and not scripted and interrupted:
                # Paused mid-turn: this is the text the voice had delivered when the cut
                # landed (the transcript's "cut off" turn), what the learner actually
                # heard. The resume carries on from there.
                state.live_lesson.heard(text)

        if getattr(item, "role", "") == "assistant" and text and not state.paused:
            scripted_now = text in scripted_lines or any(
                getattr(chat_item, "id", None) == getattr(item, "id", None)
                for handle in scripted_handles
                for chat_item in getattr(handle, "chat_items", [])
            )
            live = state.live_lesson
            if not scripted_now and live is not None:
                # Heard to its end: an accepted attempt this turn gave feedback on counts
                # now, before any later words of the learner's are read.
                live.turn_heard(
                    owner, text, interrupted=bool(getattr(item, "interrupted", False)),
                )
        schedule(turn_end_work(
            state, publish_and_advance(), role=str(getattr(item, "role", "")), text=text,
            interrupted=bool(getattr(item, "interrupted", False)),
            scripted=text in scripted_lines or any(
                getattr(chat_item, "id", None) == getattr(item, "id", None)
                for handle in scripted_handles for chat_item in getattr(handle, "chat_items", [])
            ),
        ))

    def on_user_transcribed(event: Any) -> None:
        # Kept so a barge-in can say which words took the floor off the tutor.
        nonlocal latest_transcript
        latest_transcript = (
            " ".join(str(getattr(event, "transcript", "") or "").split()),
            bool(getattr(event, "is_final", False)),
        )
        if latest_transcript[0]:
            provider_errors.heard()  # speech-in is working again

    def on_speech_created(event: Any) -> None:
        handle = getattr(event, "speech_handle", None)
        handle_id = str(getattr(handle, "id", "") or "")
        speech_event(
            "created", handle=handle_id or None, source=str(getattr(event, "source", "") or ""),
            allow_interruptions=getattr(handle, "allow_interruptions", None),
        )
        done_callback = getattr(handle, "add_done_callback", None)
        if not callable(done_callback):
            return

        def on_done(finished: Any) -> None:
            error = None
            exception = getattr(finished, "exception", None)
            if callable(exception):
                with contextlib.suppress(Exception):
                    raised = exception()
                    error = type(raised).__name__ if raised is not None else None
            speech_event(
                "handle_done", handle=handle_id or None,
                interrupted=bool(getattr(finished, "interrupted", False)), error=error,
            )

        with contextlib.suppress(Exception):
            done_callback(on_done)

    session.on("agent_state_changed", on_agent_state)
    session.on("user_state_changed", on_user_state)
    session.on("agent_false_interruption", on_false_interruption)
    session.on("conversation_item_added", on_conversation_item)
    session.on("session_usage_updated", on_session_usage)
    session.on("error", on_error)
    session.on("user_input_transcribed", on_user_transcribed)
    session.on("speech_created", on_speech_created)

    async def finalize_session() -> None:
        nonlocal finalizing
        finalizing = True
        try:
            # The session's end is a durability point: the newest state is written before
            # the record, after every lane has drained.
            await state.persist()
            if getattr(settings, "web_internal_url", ""):
                from tutor_agent.record_writer import post_session_record

                cost = getattr(publisher, "last_session_cost", None)
                breakdown = speech_rows(
                    state.usage_checkpoint.get("totals", {}),
                    tts_provider=tts_provider, tts_model=tts_model,
                )
                breakdown.extend(state.usage_checkpoint.get("breakdown", []))
                payload = {
                    "sessionId": session_id,
                    "tenantId": handoff.tenant_id,
                    "endReason": session_end_reason,
                    "durationSeconds": int(time.monotonic() - session_started_at)
                    if session_started_at
                    else 0,
                    "cursorUnitId": state.lifecycle.current.unit_id,
                    "cursorStepId": state.current_step_id,
                    "cursorCheckpoint": state.lifecycle.current.checkpoint,
                    "unitsCompleted": state.units_completed,
                    "capUsd": cost.cap_usd if cost else None,
                    "capHit": session_end_reason == "cost_cap",
                    "breakdown": breakdown,
                }
                # Keep assessment evidence visible even when the conversation fills the
                # record budget. Assistance and unresolved questions are learner outcomes.
                evidence = state.live_lesson.engine.evidence_summary()
                memory = state.live_lesson.memory.record()
                summary = "\n\n".join(
                    part for part in [
                        f"LEARNING EVIDENCE\n{evidence}" if evidence else "", memory,
                    ] if part
                )[: int(LESSON["memory"]["maxRecordChars"])]
                if summary:
                    payload["summary"] = summary
                latency = state.latency.record()
                if latency:
                    payload["latency"] = latency
                from tutor_agent.lesson.learner_record import record_field

                learner = record_field(state.live_lesson.engine, handoff.lesson_plan_id)
                if learner is not None:
                    payload["learnerRecord"] = learner
                payload["durationSeconds"] = min(
                    payload["durationSeconds"], int(SAFETY_STOP_SECONDS)
                )
                if checkpoint_client is not None:
                    payload["workerId"] = checkpoint_client.worker_id
                    payload["leaseGeneration"] = checkpoint_client.current["leaseGeneration"]
                await post_session_record(
                    SimpleNamespace(as_payload=lambda: payload),
                    base_url=settings.web_internal_url,
                    secret=(
                        getattr(settings, "worker_shared_secret", "") or settings.livekit_api_secret
                    ),
                )
        finally:
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await heartbeat_task
            if state.checkpoint_writer is not None:
                await state.checkpoint_writer.close()
            # truth lane: the journal's last rows (a bounded wait) and the session's metrics.
            if turn_journal is not None:
                await turn_journal.close()
            detach_turn_metrics(turn_metrics)
            if cost_trace is not None:
                cost_trace.emit(
                    "session_finished",
                    unitsCompleted=state.units_completed,
                    endReason=session_end_reason,
                )

    async def finish_outputs() -> None:
        # This task is shared by the close event and JobContext's awaited shutdown
        # callback. Keep checkpoint/network work inside the live executor lifetime.
        try:
            # Evidence readings still under way are cancelled: what finished is already on
            # the turn lane, which runs out below.
            close_evidence = getattr(state.live_lesson, "close_evidence", None)
            if callable(close_evidence):
                with contextlib.suppress(Exception):
                    await close_evidence()
            await usage_owner.close()
        finally:
            await lanes.close(finalize_session)

    finish_task: asyncio.Task[None] | None = None
    close_task: asyncio.Task[None] | None = None

    async def await_finish() -> None:
        nonlocal finish_task
        if finish_task is None:
            finish_task = asyncio.create_task(finish_outputs())
        await asyncio.shield(finish_task)

    async def await_outputs() -> None:
        """JobContext's shutdown callback. It may run before the SDK has flushed
        its last provider metrics, so the diagnostic trace is sealed by the
        session's own close event (``close_outputs_and_trace``), never here; a
        shutdown that follows that close still waits for the file to be sealed."""
        await await_finish()
        if close_task is not None:
            await asyncio.shield(close_task)

    async def close_outputs_and_trace() -> None:
        await await_finish()
        if cost_trace is not None:
            await cost_trace.close()

    if callable(getattr(ctx, "add_shutdown_callback", None)):
        ctx.add_shutdown_callback(await_outputs)

    voice_close: asyncio.Task[None] | None = None
    #: The synchronizer that paces the captions by the voice (``synchronize_captions``),
    #: once the session has started; closed with the session, as LiveKit's room output
    #: closes its own.
    caption_sync: Any = None

    def close_voice() -> None:
        """LiveKit leaves the session's voice open when the session closes. Nothing is said
        after that close, so the voice is closed here: its sockets are released and its
        socket keeper stops (``rumik_tts.TTS.aclose``)."""
        nonlocal voice_close
        close = getattr(session_tts, "aclose", None)
        if voice_close is None and callable(close):
            voice_close = asyncio.create_task(close())
            voice_close.add_done_callback(_log_callback_failure)

    def on_close(event: Any) -> None:
        greeting_playback.close()
        close_voice()
        if caption_sync is not None:
            # The session has let go of its outputs; nothing more is captioned.
            asyncio.create_task(caption_sync.aclose()).add_done_callback(_log_callback_failure)
        log.info(
            "session closing session=%s reason=%s error=%s",
            session_id,
            getattr(event, "reason", None),
            getattr(event, "error", None),
        )
        speech_event(
            "session_close", reason=str(getattr(event, "reason", "") or ""),
            error=type(event.error).__name__ if getattr(event, "error", None) else None,
        )
        stop_board_ledger(board_ledger_file)
        error = getattr(event, "error", None)
        if error is not None:
            # LiveKit closed the session on its own (errors it could not recover from):
            # the learner is told, never left with a tutor gone silent, and can rejoin.
            # Published before the session record is written, which waits for this queue.
            told = ending.closed(type(error).__name__)
            if told is not None:
                signal_owner.enqueue(told)
            ctx.shutdown("the session closed after an error")
        nonlocal close_task
        if close_task is None:
            close_task = asyncio.create_task(close_outputs_and_trace())
            close_task.add_done_callback(_log_callback_failure)

    session.on("close", on_close)

    max_history_items = int(llm_limits["maxChatHistoryItems"])

    async def start_lesson_reply(card: str, *, user_input: str | None = None) -> Any:
        """``user_input`` is a task attempt gathered outside LiveKit's turns (a monologue,
        a typed response): it enters the conversation with the card that answers it."""
        if state.paused or state.ending:
            # Nothing is generated or said while paused (resume starts this beat again),
            # nor once the lesson is ending.
            return None
        if user_input:
            return await _start_reply(session, user_input=user_input, instructions=card)
        return await _start_reply(session, instructions=card)

    async def complete_lesson() -> None:
        """Every segment is taught and the recap has been heard: say goodbye, tell the
        browser the lesson is over, and close the room. A finished lesson never leaves
        the learner in a silent room waiting for the session clock. The ending is control
        work: it starts now and holds no lane."""
        end_now("completed", "lesson completed")

    async def say_scripted(text: str, *, done: Callable[[bool], Any] | None = None) -> None:
        """Words the lesson says as they are (the tutor's last words once more, on "say
        that again"): the greeting's scripted path, so the voice says them with no model
        call and their end is no teaching turn. Never awaited to its playout (that would
        stall a lane); ``done(cut)`` runs when the words are over. A presence line goes the
        same way."""
        if state.paused or state.ending:
            return
        scripted_lines.add(text.strip())
        handle = session.say(text, allow_interruptions=True)
        if inspect.iscoroutine(handle):
            handle = await handle
        scripted_handles.append(handle)
        on_done = getattr(handle, "add_done_callback", None)
        if done is not None and callable(on_done):
            on_done(lambda finished: done(bool(getattr(finished, "interrupted", False))))

    state.live_lesson = LiveLesson(
        lesson_blueprint,
        state=state,
        learner_name=learner_first_name(handoff),
        session_seconds=SAFETY_STOP_SECONDS,
        start_reply=start_lesson_reply,
        schedule=schedule,
        session_id=session_id,
        on_complete=complete_lesson,
        known=learner_known(handoff),
        previous_opening_id=previous_opening_id,
        say_scripted=say_scripted,
        source=lesson_source,
        # The voice's pace follows the tone of the turn it speaks (``paceByTone``).
        set_tone=PAUSES.set_tone,
    )
    #: The one boundary every failed turn lands on: logged, settled, a scripted line, the
    #: floor back to the learner.
    state.boundary = GenerationBoundary(
        session_id=session_id,
        lesson=lambda: state.live_lesson,
        say=say_line,
        watch=state.watch,
        halted=lambda: state.paused or finalizing or ending.started or close_task is not None,
        speech=lambda: session.current_speech,
    )

    def board_context() -> dict[str, Any]:
        """The lesson's position on every board brain line: turn, beat kind, segment."""
        live = state.live_lesson
        beat = getattr(live, "current", None)
        return {
            "turn": live.engine.turn_no,
            "beat": getattr(beat, "kind", None),
            "target": getattr(beat, "target_id", None) or None,
        }

    state.document.context = board_context
    if lesson_saved is not None:
        from tutor_agent.checkpoint import restore_lesson

        try:
            restore_lesson(state, lesson_saved)
            # Metering is initialized before LiveLesson can restore its checkpoint.
            # Adopt those saved counters before a replacement worker's provider calls.
            previous_usage = json.loads(json.dumps(state.usage_checkpoint))
            reserved_usd = float(previous_usage.get("reservedUsd", 0))
            refresh_usage()
            log.info("resuming the lesson from its checkpoint session=%s", session_id)
        except ValueError as error:
            log.warning("lesson checkpoint not restored session=%s: %s", session_id, error)
            lesson_saved = None
    if lesson_saved is None:
        # A fresh lesson starts from what the learner record kept of the last one.
        from tutor_agent.lesson.learner_record import carry_in

        carry_in(state.live_lesson.engine, handoff)
    opening_pending = lesson_saved is None or not state.live_lesson.started
    state.greeting_playback = greeting_playback if opening_pending else None
    if opening_pending and state.paused:
        greeting_playback.pause()
    if hasattr(turn_detection, "bind"):
        # The lesson says how a task is listening, so a monologue's pauses are not its end;
        # each end-of-turn decision is a brain line (``end_of_turn held=``).
        from tutor_agent.lesson.brain_log import brain as _brain

        def report_end_of_turn(**fields: Any) -> None:
            _brain(
                "end_of_turn", session=session_id, turn=state.live_lesson.engine.turn_no,
                answering=endpointing_answering, **fields,
            )

        turn_detection.bind(lambda: state.live_lesson.listening.mode, report=report_end_of_turn)
    caption_output = make_tutor_caption_output(
        publisher,
        schedule,
        # The lesson reveals pre-written notes by id as their words play.
        write_board=state.live_lesson.board_token,
        draw_board=state.draw_inline_visual,
        speak_notes=False,
        caption_schedule=caption_owner.enqueue,
        board_schedule=board_owner.enqueue,
        heard=state.live_lesson.audible,
    )

    class TutorAgent(Agent):  # type: ignore[misc,valid-type]
        async def stt_node(self, audio: Any, model_settings: Any) -> Any:
            from livekit.agents import stt

            transcripts = (
                stt.SpeechEventType.INTERIM_TRANSCRIPT,
                stt.SpeechEventType.PREFLIGHT_TRANSCRIPT,
                stt.SpeechEventType.FINAL_TRANSCRIPT,
            )
            async for event in Agent.default.stt_node(self, audio, model_settings):
                speech = session.current_speech
                kind = getattr(event, "type", None)
                if hearing is not None and kind is not None:
                    # Every event, before any is dropped as noise: a dropped final still
                    # means nothing more of that segment is coming.
                    alternatives = getattr(event, "alternatives", None) or []
                    hearing.observe(
                        str(getattr(kind, "value", kind)),
                        str(getattr(alternatives[0], "text", "") or "") if alternatives else "",
                    )
                if getattr(event, "type", None) in transcripts and event.alternatives:
                    tutor_speaking = (
                        speech is not None and not speech.done() and not speech.interrupted
                    )
                    heard = event.alternatives[0]
                    reason = noise_reason(
                        heard.text,
                        language=str(heard.language or ""),
                        language_confidence=(heard.metadata or {}).get("language_confidence"),
                        tutor_speaking=tutor_speaking,
                    )
                    if reason:
                        # Noise must not take the floor from the tutor: an "hmm", a bare
                        # "okay", a foreign-language guess (a song next door) or a short
                        # poor-confidence guess is dropped while the tutor speaks. Once
                        # the floor is the learner's, every transcript reaches the model.
                        log.info(
                            "dropped reason=%s session=%s words=%d language=%s "
                            "over_tutor=%s agent_state=%s",
                            reason, session_id, len(heard.text.split()), heard.language,
                            tutor_speaking, latest_agent_state,
                        )
                        continue
                yield event

        async def llm_node(self, chat_ctx: Any, tools: Any, model_settings: Any) -> Any:
            # Every exception in the turn's generation (the context, the private assessment,
            # its acceptance and card, the expression, a provider that gave up) lands on the
            # turn's one boundary.
            async for chunk in guarded_generation(
                self._lesson_generation(chat_ctx, tools, model_settings),
                boundary=state.boundary, where="llm_node",
                turn=state.live_lesson.turns.current,
                speech=lambda: session.current_speech,
            ):
                yield chunk

        async def _lesson_generation(
            self, chat_ctx: Any, tools: Any, model_settings: Any,
        ) -> Any:
            nonlocal reserved_usd
            # The one place a lesson generation's context is put together.
            chat_ctx = _lesson_context(chat_ctx, state.live_lesson.memory, max_history_items)
            budget_exhausted = False

            async def tracked(context: Any, selected_tools: Any) -> Any:
                # Assessment and expression are independent billable generations. Each
                # reserves its own output budget and shares the SDK's provider metering.
                nonlocal reserved_usd, budget_exhausted
                reserve = 0.0
                if checkpoint_client is not None:
                    reserve = output_reservation(
                        prefs.provider,
                        provider_models(settings, prefs.provider),
                        tokens=llm_limits["maxOutputTokens"],
                        attempts=(1 + llm_limits["maxRetries"])
                        * (1 + llm_limits["fallbackMaxRetriesPerModel"]),
                    )
                    spent = state.usage_checkpoint.get("meteredUsd", 0.0)
                    if spent + reserved_usd + reserve > COST["maxUsdPerSession"]:
                        budget_exhausted = True
                        end_now("cost_cap", "insufficient output budget for another provider call")
                        return
                    reserved_usd += reserve
                    refresh_usage()
                    state.request_save()
                complete, reported = False, False
                generation_id = (
                    cost_trace.generation_started(context, selected_tools)
                    if cost_trace is not None else None
                )
                try:
                    async with contextlib.aclosing(Agent.default.llm_node(
                        self, context, selected_tools, model_settings
                    )) as provider:
                        async for chunk in provider:
                            reported = reported or getattr(chunk, "usage", None) is not None
                            if cost_trace is not None:
                                cost_trace.chunk(chunk, generation_id)
                            yield chunk
                    complete = True
                finally:
                    if cost_trace is not None:
                        cost_trace.generation_finished(generation_id, complete, reported)
                    # Unreported usage remains conservatively reserved, including a
                    # cancelled call that may already have produced billable tokens.
                    if reserve and complete and reported:
                        reserved_usd = max(0.0, reserved_usd - reserve)
                    if reserve:
                        refresh_usage()
                        state.request_save()

            response = _assessed_lesson_response(
                state.live_lesson, chat_ctx, tools, generate=tracked,
                halted=lambda: budget_exhausted or state.paused,
                selected=lambda beat: record_selected_turn(state, beat),
            )
            async with contextlib.aclosing(response):
                async for chunk in response:
                    yield chunk

        async def on_user_turn_completed(self, turn_ctx: Any, new_message: Any) -> None:
            from livekit.agents import StopResponse

            heard = getattr(new_message, "text_content", "") or ""
            # `llm_node` windows the conversation and adds the lesson's memory; the beat
            # that answers this turn rides the generation as its card.
            card = learner_turn_card(state, heard)
            if card is None:
                raise StopResponse()
            # How long the turn took to end after the learner stopped, and the recogniser's
            # final after that, as LiveKit measured them (seconds): the wait before the
            # voice loop starts.
            measured = getattr(new_message, "metrics", None) or {}
            if isinstance(measured, dict):
                from tutor_agent.lesson.brain_log import brain as _brain

                _brain(
                    "turn_ended", session=session_id, turn=state.live_lesson.engine.turn_no,
                    eot=_seconds(_number(measured.get("end_of_turn_delay"))),
                    stt=_seconds(_number(measured.get("transcription_delay"))),
                )
            turn_ctx.add_message(role="system", content=card)

        async def tts_node(self, text: Any, model_settings: Any) -> Any:
            from livekit import rtc
            from livekit.agents.types import USERDATA_TIMED_TRANSCRIPT

            timeline = SpeechMarkerTimeline()
            frames: list[Any] = []
            buffered_seconds = 0.0
            #: The turn this voice segment speaks for.
            voice_turn = state.live_lesson.turns.current
            # One ``speech`` brain line when the segment starts, one when it stops, with
            # why: the stream ended, the voice was cut, the provider failed, or nothing
            # came back. "It stopped speaking" is diagnosed from these and ``barge_in``.
            nonlocal speech_segments
            speech_segments += 1
            segment = speech_segments
            spoken = {"chars": 0, "first": "", "frames": 0, "audio": 0.0, "started": False}

            async def counted() -> Any:
                async for chunk in timeline.speech(text):
                    spoken["chars"] += len(str(chunk))
                    if not spoken["started"]:
                        spoken["started"] = True
                        spoken["first"] = " ".join(str(chunk).split()[:6])
                        speech_event("started", seg=segment, first=spoken["first"])
                    yield chunk

            def stopped(what: str, **fields: Any) -> None:
                speech_event(
                    what, seg=segment, chars=spoken["chars"], frames=spoken["frames"],
                    audio_s=round(float(spoken["audio"]), 1), **fields,
                )

            async def emit_window() -> Any:
                combined = rtc.combine_audio_frames(frames)
                words = [word for frame in frames
                         for word in frame.userdata.get(USERDATA_TIMED_TRANSCRIPT, [])]
                if words:
                    combined.userdata[USERDATA_TIMED_TRANSCRIPT] = words
                await publisher.publish_speech_window(round(combined.duration * 1_000_000))
                frames.clear()
                return combined

            first_audio = True
            try:
                async for frame in Agent.default.tts_node(self, counted(), model_settings):
                    if first_audio:
                        first_audio = False
                        # A picture the turn shows is on the learner's screen before its
                        # first word: the voice's first sound waits for the browser's
                        # receipt, bounded (``LiveLesson.media_hold``). The model and the
                        # voice have been working all along; only playout is held, so a
                        # picture already up costs nothing.
                        hold = getattr(state.live_lesson, "media_hold", None)
                        if callable(hold):
                            await hold()
                    for word in frame.userdata.get(USERDATA_TIMED_TRANSCRIPT, []):
                        word.tutor_timeline = timeline
                        # Where the voice measured this sentence: what its markers are
                        # timed by.
                        timeline.place(word)
                    frames.append(frame)
                    spoken["frames"] += 1
                    spoken["audio"] += float(frame.duration)
                    buffered_seconds += frame.duration
                    if buffered_seconds * 1000 >= SESSION["streamSyncChunkMs"]:
                        yield await emit_window()
                        buffered_seconds = 0.0
                if frames:
                    yield await emit_window()
            except (asyncio.CancelledError, GeneratorExit):
                # The voice was cut: a barge-in, a pause, a close. No await after this.
                stopped("interrupted")
                raise
            except Exception as error:
                stopped("error", error=type(error).__name__)
                if isinstance(error, APIError):
                    # The voice provider's own failure: LiveKit retries it and the
                    # voice-lost path says the turn again (``on_error``).
                    raise
                # The session's own code around the voice failed: the turn's boundary
                # settles the turn and says the recovery.
                state.boundary.crashed(
                    "tts_node", error, turn=voice_turn, speech=session.current_speech,
                )
            else:
                if spoken["started"] and not spoken["frames"]:
                    stopped("empty")
                elif spoken["started"]:
                    stopped("finished")

        async def transcription_node(self, text: Any, model_settings: Any) -> Any:
            # The voice's timed sentences pass through intact: str() here would discard
            # the times the synchronizer paces the caption by. A turn whose voice returned
            # none (it failed before its first sentence) arrives as the model's text and
            # is captioned with its own marker timeline, released as its words are.
            fallback = SpeechMarkerTimeline()
            active = None
            previous = ""
            async for chunk in caption_chunks(text):
                timeline = getattr(chunk, "tutor_timeline", None)
                if timeline is not None:
                    if timeline is not active:
                        caption_output.set_timeline(timeline)
                        active = timeline
                    chunk = aligned_word_spacing(previous, chunk)
                    previous = str(chunk)
                    yield chunk
                else:
                    if active is None:
                        caption_output.set_timeline(fallback)
                        active = fallback
                    if visible := fallback.feed(str(chunk)):
                        yield visible
            if active is fallback and (tail := fallback.finish()):
                yield tail

    # Code owns progression, grading and the board, so the model needs no tools.
    agent = TutorAgent(instructions=state.live_lesson.instructions(), tools=[])

    def meter_description(row: dict[str, Any]) -> None:
        planner_rows.append(row)
        refresh_usage()

    state.load_upload = lambda asset_id, asked: share_with_lesson(
        asset_id,
        asked,
        state=state,
        handoff=handoff,
        settings=settings,
        metered=meter_description,
    )
    await session.start(
        room=room,
        agent=agent,
        record=False,
        room_options=tutor_room_options(),
    )
    caption_sync = synchronize_captions(session, caption_output)
    # A stopped voice trails off instead of being chopped mid-syllable.
    from livekit import rtc as livekit_rtc

    from tutor_agent.audio_fade import fit_fade, room_audio_source

    voice_source = room_audio_source(session)
    faded = isinstance(voice_source, livekit_rtc.AudioSource) and fit_fade(
        # The fade's frames go out at once, on the signal lane, never behind lesson work.
        voice_source, schedule=signal_owner.enqueue, make_frame=livekit_rtc.AudioFrame
    )
    log.info("voice fade fitted=%s session=%s", faded, session_id)
    student_identity = LIVEKIT["studentIdentityTemplate"].format(studentId=handoff.student_id)

    async def away_pause() -> None:
        if state.away and not state.ending:
            await set_paused(state, session, publisher, True)

    def learner_left(participant: Any = None, *_: Any) -> None:
        """The learner's browser left the room. Exit said so first (``leave``) and ends the
        lesson; anything else (a reload, a dropped network) pauses it until they are back.
        The room closing while they are away records ``disconnected``, which the web app
        lets them rejoin from before the deadline."""
        nonlocal session_end_reason
        if getattr(participant, "identity", student_identity) != student_identity:
            return
        if state.left or state.ending:
            release_recording(state, session)
            return
        state.away = True
        session_end_reason = END_DISCONNECTED
        speech_event("learner_away", paused=state.paused)
        # The voice and speech-in stop now; the bookkeeping follows on the control lane.
        state.paused = True
        release_recording(state, session)  # a recording it was playing: the mic stays shut
        set_enabled = getattr(getattr(session, "input", None), "set_audio_enabled", None)
        if callable(set_enabled):
            set_enabled(False)
        publisher.captions_paused = True
        greeting = getattr(state, "greeting_playback", None)
        if greeting is not None and greeting.pending:
            greeting.pause()
        _interrupt_now(session)
        control_lane.enqueue(timed_control(away_pause(), session_id=session_id, kind="away"))

    async def welcome_back() -> None:
        """Their browser lost the board, the cursor and the clock: all are sent again,
        then the lesson goes on with a welcome-back turn, queued as lesson work."""
        if state.ending:
            return
        if state.document.commands:
            await publisher.publish_board(state.document.commands, replace=True)
        await state.lifecycle.announce()
        usage_owner.request()
        await set_paused(
            state, session, publisher, False,
            resume=lambda: welcome_back_turn(state.live_lesson),
        )

    def learner_back(participant: Any = None, *_: Any) -> None:
        nonlocal session_end_reason
        if getattr(participant, "identity", student_identity) != student_identity:
            return
        # A browser that comes back has lost its play buttons: offer them again. It has its
        # own turn state too: the next speech window says the tutor is speaking.
        publisher.forget_turn_state()
        schedule(state.live_lesson.show_again())
        if not state.away or state.ending:
            return
        state.away = False
        session_end_reason = END_STUDENT
        speech_event("learner_back")
        control_lane.enqueue(timed_control(welcome_back(), session_id=session_id, kind="back"))

    room_on = getattr(room, "on", None)
    if callable(room_on):
        room_on(
            "data_received",
            make_student_action_handler(
                session_id=session_id,
                state=state,
                session=session,
                publisher=publisher,
                schedule=schedule,
                control=control_lane.enqueue,
                student_identity=student_identity,
            ),
        )
        room_on("participant_disconnected", learner_left)
        room_on("participant_connected", learner_back)

    def seconds_to_deadline() -> float:
        """Seconds until the session's safety stop: the checkpoint's deadline, else
        ``session.safetyStopMinutes`` counted from the learner's first join."""
        if checkpoint_client is not None and checkpoint_client.current.get("deadlineAt"):
            deadline = datetime.fromisoformat(
                checkpoint_client.current["deadlineAt"].replace("Z", "+00:00")
            )
            return max(0.0, (deadline - datetime.now(UTC)).total_seconds())
        started = session_started_at if session_started_at is not None else time.monotonic()
        elapsed = time.monotonic() - started
        return max(0.0, SAFETY_STOP_SECONDS - elapsed)

    async def stop_at_safety_stop() -> None:
        # A lesson takes the time it needs. Only at the safety stop does the clock end it:
        # with the recap's time left the lesson goes to its recap (a lesson waiting on the
        # learner at once, otherwise when the turn in flight ends), and the goodbye follows
        # at the stop itself.
        reserve = float(LESSON["pace"]["recapReserveSeconds"])
        remaining = seconds_to_deadline()
        if remaining > reserve:
            await asyncio.sleep(remaining - reserve)
            # The recap is lesson work: it takes its place on the turn lane.
            schedule(_speaking(state, state.live_lesson.time_is_up(), what="time_is_up"))
            remaining = seconds_to_deadline()
        await asyncio.sleep(remaining)
        await ending.end("timeout", "session safety stop reached")

    log.info(
        "accepted TCY handoff version=%s lesson=%s duration_seconds=%s",
        handoff.contract_version,
        lesson_ref.lesson_id,
        handoff.launch.session_duration.seconds,
    )
    log.info("official LiveKit AgentSession started room=%s session=%s", room.name, session_id)

    # The worker is dispatched at session.initialize, before the student has tapped
    # "Start lesson", so an immediate greeting would be spoken into an empty room.
    # Wait for the student's participant (same identity template the web side mints),
    # then give the browser a beat to attach the audio track, and greet.
    await ctx.wait_for_participant(identity=student_identity)
    # Startup is measured from here to the greeting audible (scripts/latency-breakdown.py).
    speech_event("learner_joined")
    session_started_at = time.monotonic()
    if not state.away and not ending.started:
        session_end_reason = END_STUDENT
    state.dev_trace.open()
    if checkpoint_client is not None:
        joined = await checkpoint_client.write("join", current_snapshot())
        first_join = datetime.fromisoformat(joined["firstJoinedAt"].replace("Z", "+00:00"))
        session_started_at -= max(0.0, (datetime.now(UTC) - first_join).total_seconds())
    # The lesson's clock counts to the TCY deadline, not from when this worker built the
    # lesson (a prepare can run minutes before the learner joins).
    state.live_lesson.align_clock(seconds_to_deadline())
    lanes.turn.set_deadline(stop_at_safety_stop())
    # Metering starts now, not at the first provider bill: a zero SESSION_COST lets
    # the browser start its lesson clock at the same instant the cost line appears.
    usage_owner.request()
    await asyncio.sleep(float(SESSION["greetingDelaySeconds"]))
    if checkpoint_client is not None:
        deadline = datetime.fromisoformat(
            checkpoint_client.current["deadlineAt"].replace("Z", "+00:00")
        )
        if deadline <= datetime.now(UTC):
            await ending.end("timeout", "session safety stop passed before the lesson began")
            return
    log.info("student joined room=%s identity=%s; greeting", room.name, student_identity)

    await state.lifecycle.announce()
    greeting = ""
    if lesson_saved is not None:
        # Restore the board first. A started lesson gets its welcome turn below;
        # a checkpoint taken during startup still owes the scripted icebreaker.
        if state.document.commands:
            await publisher.publish_board(state.document.commands, replace=True)
    if opening_pending:
        # The greeting is scripted and goes straight to TTS: no model round trip, so
        # the student hears a voice within a second of joining.
        greeting = state.live_lesson.greeting()
    if greeting:
        log.info("greeting via TTS session=%s chars=%d", session_id, len(greeting))
        scripted_lines.add(greeting.strip())
        # The lesson's title goes up as the greeting starts, so the pen moves at once.
        with contextlib.suppress(Exception):
            await state.live_lesson.write_title()
        if not await greeting_playback.play(session, greeting, scripted_handles):
            if greeting_playback.closed:
                return
            voice_gone = True
            await ending.end("voice_unavailable", "voice provider unavailable during greeting")
            return

    if not opening_pending:
        await state.live_lesson.resume_from_checkpoint()
    else:
        # Playback has completed without interruption. Opening this floor and
        # releasing deferred actions perform no intervening I/O.
        if not await greeting_playback.wait_ready():
            return
        await state.live_lesson.start()
        greeting_playback.complete()
    # The greeting's question (or the restored floor) is open from now: its pauses are held
    # as an answer's, whether or not the voice detector hears the learner start. The browser
    # is told it is the learner's turn.
    apply_endpointing(state.live_lesson)
    signal_owner.enqueue(publish_floor())


__all__ = [
    "CONTROL_ACTIONS",
    "ClassroomState",
    "LatestTaskOwner",
    "LiveKitLessonLifecycle",
    "SessionTaskOwner",
    "TutorCaptionOutput",
    "build_turn_detection",
    "floor_is_learners",
    "guarded_generation",
    "handle_student_action",
    "learner_first_name",
    "learner_turn_card",
    "make_student_action_handler",
    "make_tutor_caption_output",
    "parse_student_action",
    "publish_conversation_item",
    "publish_usage",
    "record_selected_turn",
    "release_recording",
    "run_livekit_agent_session",
    "session_usage_totals",
    "share_with_lesson",
    "turn_end_work",
]
