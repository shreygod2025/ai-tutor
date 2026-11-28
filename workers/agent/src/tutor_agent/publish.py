"""Publish DataChannel envelopes. The three-clock order is the contract here.

AGENTS.md invariant #2 / BP0 section 3 / ``docs/reference/agent-worker.md``:

    TURN_STATE(speaking) -> AUDIO_SYNC_TAG -> CHARACTER_CUE -> STROKE_BATCH

with envelopes 2-4 carrying ONE ``syncEpochUs`` and ONE ``audioSegmentId`` so the
client can correlate audio, ink and mouth. ``tests/test_publish_order.py`` proves
that behaviourally - it inspects what actually went out, not the order of lines
in this file - and it must keep passing unchanged.

The fifth envelope
------------------
``publish_tutor_utterance`` also emits ``LESSON_CURSOR`` after the four, with the
checkpoint the caller reads off the cursor state machine in ``cursor.py``. The default
exists solely so the invariant test can call this method with the four arguments
it has always passed.

Every envelope kind the contract names has its ``publish_*`` method here, so the
Python mirror and ``packages/contracts`` agree. ``JUDGEMENT`` and ``QUIZ_PROMPT`` are
not published by the lesson session: the verdict is decided in code and spoken, and the
lesson asks its questions aloud.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

from tutor_agent.board import MARGIN
from tutor_agent.continuous_board import layout_note
from tutor_agent.cursor import CHECKPOINT_TAUGHT
from tutor_agent.envelopes import (
    AudioSyncTag,
    BargeIn,
    Caption,
    CharacterCue,
    DevTrace,
    Judgement,
    LessonCursor,
    QuizOption,
    QuizPrompt,
    SessionCost,
    StrokeBatch,
    TurnState,
)
from tutor_agent.limits import CANVAS, COST, DATACHANNEL, ENUMS

log = logging.getLogger("tutor-agent.publish")

# ---------------------------------------------------------------------------
# Topics. One constant each, because a typo in a topic string is a message that
# is published successfully and received by nobody.
# ---------------------------------------------------------------------------

TOPIC_CONTROL = "tutor.control.v1"
TOPIC_AUDIO_SYNC = "tutor.audio.sync.v1"
TOPIC_CHARACTER = "tutor.character.v1"
TOPIC_CANVAS = "tutor.canvas.v1"
TOPIC_CAPTION = DATACHANNEL["captionTopic"]

# ---------------------------------------------------------------------------
# Vocabulary owned by limits.json. Resolved by name at import so a rename there
# fails here, loudly, instead of producing an envelope the client rejects.
# ---------------------------------------------------------------------------

#: Unit conversions for the ``LIMITS.cost.calculator`` rates, which are quoted per
#: audio hour, per ten thousand TTS characters, and per million LLM tokens.
SECONDS_PER_HOUR = 3600
CHARACTERS_PER_TTS_UNIT = 10_000
TOKENS_PER_MILLION = 1_000_000

TURN_STATES: tuple[str, ...] = tuple(ENUMS["turnState"])
END_REASONS: tuple[str, ...] = tuple(ENUMS["endReason"])
ERASE_OP = "erase"
if ERASE_OP not in ENUMS["drawOp"]:  # pragma: no cover - guards a rename in limits.json
    raise KeyError("erase is not a member of LIMITS.enums.drawOp")
CHARACTER_STATES: tuple[str, ...] = tuple(ENUMS["characterState"])


def _member(name: str, enum: tuple[str, ...], enum_name: str) -> str:
    if name not in enum:
        raise ValueError(f"{name!r} is not a member of LIMITS.enums.{enum_name} {list(enum)}")
    return name


#: The one turn state this module names itself: the mandated order opens with it.
TURN_SPEAKING = _member("speaking", TURN_STATES, "turnState")
CHARACTER_SPEAKING = _member("speaking", CHARACTER_STATES, "characterState")

#: ``BargeIn.reason`` is not a limits.json enum - it is typed on the envelope in
#: ``packages/contracts`` - so these mirror ``envelopes.BargeIn``.
BARGE_IN_STUDENT_SPEECH = "student_speech"
BARGE_IN_CLIENT_CANCEL = "client_cancel"
BARGE_IN_SERVER_GUARDRAIL = "server_guardrail"

#: Used only when an utterance is published without a rendered TTS segment - a
#: degraded path and the invariant test. Real turns pass the measured duration
#: off ``TtsResult``, which is what the three clocks are scheduled against.
FALLBACK_SEGMENT_DURATION_US = 1_500_000

#: A board is drawn between spoken turns and has no audio of its own. A tag with
#: zero duration tells the browser "nothing to wait for": the segment is audible
#: the moment it is registered, so the ink releases at once and is committed
#: before any barge-in can drop it as queued work.
SILENT_SEGMENT_DURATION_US = 0


class SessionTransportClosed(RuntimeError):
    """The LiveKit room closed while the session was publishing an envelope."""


def now_us() -> str:
    return str(time.time_ns() // 1000)


def new_segment_id() -> str:
    return f"seg-{uuid.uuid4().hex[:10]}"


class EnvelopePublisher:
    """Every envelope the worker sends leaves through here.

    Owns transport and drawing bookkeeping. The lesson cursor and turn phase
    remain with the teaching controller.
    """

    def __init__(self, room: Any, session_id: str) -> None:
        self._room = room
        self.session_id = session_id
        #: Set once the lesson is known; every LESSON_CURSOR carries them.
        self.lesson_title: str | None = None
        self.lesson_subtitle: str | None = None
        #: The recordings of the step the learner is on; every LESSON_CURSOR carries them.
        self.step_media: list[dict[str, Any]] | None = None
        #: Shape ids of the last ``publish_board`` call, so the next call can erase
        #: them. Ids follow the browser's ``computeTutorShapeId``: ``tutor_<batchId>_<index>``.
        self._board_shape_ids: list[str] = []
        self._board_sequence = 0
        # The isolated utterance harness must append notes just like the live
        # ContinuousBoard. Resetting y on each turn overlays all previous ink.
        self._utterance_y = float(MARGIN)
        self._utterance_shapes = 0
        #: The last ``TURN_STATE`` sent, or None when the browser's is not known.
        self._turn_state: str | None = None
        #: Not captioning while the learner has the lesson paused (``captions_paused``).
        self._captions_paused = False
        #: ``(utterance id, its whole caption)`` as last sent while it is spoken: what the
        #: browser holds, so the next interim caption sends only what it adds.
        self._caption_held: tuple[str, str] | None = None

    async def _send(self, topic: str, payload: dict[str, Any]) -> None:
        # Compact: the spaces json.dumps puts after every comma and colon are bytes on the
        # connection the voice shares.
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        kind = payload.get("kind", "?")
        participant = getattr(self._room, "local_participant", None)
        if participant is None:
            log.warning("envelope dropped, no local participant kind=%s topic=%s", kind, topic)
            return
        if len(data) > int(DATACHANNEL["maxEnvelopeBytes"]):
            log.warning(
                "envelope over maxEnvelopeBytes kind=%s bytes=%d limit=%s",
                kind,
                len(data),
                DATACHANNEL["maxEnvelopeBytes"],
            )
        try:
            await participant.publish_data(data, reliable=True, topic=topic)
            log.debug("envelope sent kind=%s topic=%s bytes=%d", kind, topic, len(data))
        except Exception as exc:
            # LiveKit raises PublishDataError after the browser leaves and the
            # job parent closes its engine. Treat that as normal session
            # termination; provider/configuration errors must still surface.
            message = str(exc).lower()
            if "engine is closed" in message or "connection is closed" in message:
                log.info("envelope not sent, transport closed kind=%s", kind)
                raise SessionTransportClosed(str(exc)) from exc
            log.error("envelope publish failed kind=%s topic=%s: %s", kind, topic, exc)
            raise

    # -- control-plane envelopes -------------------------------------------

    async def publish_speech_window(self, duration_us: int) -> str:
        """Announce an actual PCM window before it enters LiveKit's audio sink.

        ``TURN_STATE speaking`` leads the first window of a stretch of speech and is not
        repeated with the windows after it (one every ``session.streamSyncChunkMs``): the
        browser reads only the state, and every ``AUDIO_SYNC_TAG`` already resumes its
        audio. Any other state sent in between (``interrupted`` by a barge-in, ``listening``)
        makes the next window announce ``speaking`` again, as does a learner joining."""
        sync, segment = now_us(), new_segment_id()
        if getattr(self, "_turn_state", None) != TURN_SPEAKING:
            await self.publish_turn_state(TURN_SPEAKING, sync_epoch_us=sync)
        await self._send(
            TOPIC_AUDIO_SYNC,
            AudioSyncTag(sessionId=self.session_id, syncEpochUs=sync,
                         audioSegmentId=segment, durationUs=str(duration_us))
            .model_dump(by_alias=True, exclude_none=True),
        )
        # No ``visemes``: the voice returns no timings, and an absent track is an empty one.
        await self._send(
            TOPIC_CHARACTER,
            CharacterCue(sessionId=self.session_id, syncEpochUs=sync,
                         audioSegmentId=segment, state=CHARACTER_SPEAKING)
            .model_dump(by_alias=True, exclude_none=True),
        )
        return segment

    async def publish_character_rest(self) -> None:
        """An immediate silent cue stops the mouth when real playout stops."""
        sync, segment = now_us(), new_segment_id()
        await self._send(
            TOPIC_AUDIO_SYNC,
            AudioSyncTag(sessionId=self.session_id, syncEpochUs=sync,
                         audioSegmentId=segment, durationUs=str(SILENT_SEGMENT_DURATION_US))
            .model_dump(by_alias=True, exclude_none=True),
        )
        await self._send(
            TOPIC_CHARACTER,
            CharacterCue(sessionId=self.session_id, syncEpochUs=sync,
                         audioSegmentId=segment, state="listening")
            .model_dump(by_alias=True, exclude_none=True),
        )

    async def publish_turn_state(
        self,
        state: str,
        *,
        sync_epoch_us: str | None = None,
        reason: str | None = None,
        resumable: bool | None = None,
        learner_turn: bool | None = None,
    ) -> None:
        """``TURN_STATE``. W1-T08: driven by VAD/STT events, never by a timer.

        ``state`` must be a member of ``LIMITS.enums.turnState``; the check is
        here rather than only in the Pydantic model so the error names the enum
        and the offending value. ``ended`` carries ``reason`` and ``resumable``;
        ``listening`` carries ``learner_turn``, whether the floor is the learner's.
        """
        payload = TurnState(
            sessionId=self.session_id,
            syncEpochUs=sync_epoch_us or now_us(),
            state=_member(state, TURN_STATES, "turnState"),
            reason=_member(reason, END_REASONS, "endReason") if reason else None,
            resumable=resumable,
            learnerTurn=learner_turn,
        ).model_dump(by_alias=True, exclude_none=True)
        # Set as the send is made, so the windows after it read the order the browser sees.
        self._turn_state = state
        try:
            await self._send(TOPIC_CONTROL, payload)
        except BaseException:
            self._turn_state = None
            raise

    def forget_turn_state(self) -> None:
        """A learner's browser joined: it starts from its own turn state, so the next speech
        window announces ``speaking`` to it."""
        self._turn_state = None

    async def publish_barge_in(
        self,
        reason: str = BARGE_IN_STUDENT_SPEECH,
        *,
        sync_epoch_us: str | None = None,
    ) -> None:
        """``BARGE_IN``. W1-T20.

        Order matters and is asserted by ``tests/test_bargein.py``: this goes out
        BEFORE ``TURN_STATE(interrupted)``. The client's invalidation sequence
        (``docs/reference/board.md``) keys off ``BARGE_IN``; a client that saw
        ``interrupted`` first would pause audio while batches for the abandoned
        segment were still being parsed.
        """
        await self._send(
            TOPIC_CONTROL,
            BargeIn(
                sessionId=self.session_id,
                syncEpochUs=sync_epoch_us or now_us(),
                reason=reason,
            ).model_dump(by_alias=True),
        )

    async def publish_lesson_cursor(
        self,
        *,
        unit_id: str,
        step_id: str,
        checkpoint: str,
        sync_epoch_us: str | None = None,
        reading_sources: list[dict[str, str]] | None = None,
        presentation: dict[str, Any] | None = None,
    ) -> None:
        """``LESSON_CURSOR``. Published after each committed step (W1-T09).

        The checkpoint comes from ``cursor.SessionMemory``; this method does not
        decide it and must never default it.
        """
        await self._send(
            TOPIC_CONTROL,
            LessonCursor(
                sessionId=self.session_id,
                syncEpochUs=sync_epoch_us or now_us(),
                unitId=unit_id,
                stepId=step_id,
                checkpoint=checkpoint,
                readingSources=reading_sources,
                presentation=presentation,
                media=(self.step_media or None),
                lessonTitle=(self.lesson_title or None),
                lessonSubtitle=(self.lesson_subtitle or None),
            ).model_dump(by_alias=True, exclude_none=True),
        )

    async def publish_judgement(
        self,
        *,
        turn_id: str,
        step_id: str,
        correctness: str,
        relevance: str,
        completeness: str,
        action: str,
        praise_allowed: bool,
    ) -> None:
        """Publish the code-gated assessment used by the live teaching controller."""
        await self._send(
            TOPIC_CONTROL,
            Judgement(
                sessionId=self.session_id,
                turnId=turn_id,
                stepId=step_id,
                correctness=correctness,
                relevance=relevance,
                completeness=completeness,
                action=action,
                praiseAllowed=praise_allowed,
                syncEpochUs=now_us(),
            ).model_dump(by_alias=True),
        )

    @property
    def captions_paused(self) -> bool:
        """The learner has the lesson paused: nothing is captioned."""
        return bool(getattr(self, "_captions_paused", False))

    @captions_paused.setter
    def captions_paused(self, paused: bool) -> None:
        self._captions_paused = bool(paused)
        # Across a pause the browser's copy of the caption being spoken is not known (it
        # drops captions in flight as its own Pause takes hold): the next caption is whole.
        self._caption_held = None

    async def publish_caption(
        self,
        *,
        utterance_id: str,
        speaker: str,
        text: str,
        final: bool,
    ) -> None:
        """Publish one interim or final transcript update; ``text`` is the whole caption so far.

        An interim caption of the utterance the browser was last sent goes out as the part
        it does not hold yet, from ``offset``: re-sending the whole utterance with every word
        made a long turn's captions grow with the square of its length. The first caption of
        an utterance, and its final one, carry the whole text, so the browser always ends on
        the exact words. Nothing while the learner has the lesson paused: a caption of speech
        they are not hearing is not a pause."""
        if self.captions_paused:
            return
        held = getattr(self, "_caption_held", None)
        offset: int | None = None
        part = text
        if (not final and held is not None and held[0] == utterance_id
                and text.startswith(held[1])):
            offset = len(held[1])
            part = text[offset:]
            if not part:
                return
        if final:
            if held is not None and held[0] == utterance_id:
                self._caption_held = None
        else:
            self._caption_held = (utterance_id, text)
        try:
            await self._send(
                TOPIC_CAPTION,
                Caption(
                    sessionId=self.session_id,
                    utteranceId=utterance_id,
                    speaker=speaker,
                    text=part,
                    final=final,
                    offset=offset,
                ).model_dump(by_alias=True, exclude_none=True),
            )
        except BaseException:
            # Not known to have arrived: the next caption carries its whole text.
            self._caption_held = None
            raise

    async def publish_dev_trace(
        self,
        *,
        sequence: int,
        category: str,
        title: str,
        detail: str | None = None,
        refs: list[dict[str, str]] | None = None,
    ) -> None:
        """``DEV_TRACE`` (ADR-041). Only ``tutor_agent.dev_trace`` calls this, and only
        when the worker runs with ``TUTOR_DEV_TRACE``."""
        await self._send(
            TOPIC_CONTROL,
            DevTrace(
                sessionId=self.session_id,
                syncEpochUs=now_us(),
                sequence=sequence,
                category=category,
                title=title,
                detail=detail,
                refs=refs,
            ).model_dump(by_alias=True, exclude_none=True),
        )

    async def publish_session_cost(
        self,
        *,
        stt_seconds: float,
        tts_characters: int,
        llm_input_tokens: int,
        llm_output_tokens: int,
        llm_metered_usd: float | None = None,
        tts_provider: str | None = None,
        tts_model: str | None = None,
    ) -> None:
        """``SESSION_COST`` (ADR-026): price the usage so far and publish the total.

        Every tariff comes through ``plugins/rates.py``; this remains an estimate. The
        voice defaults to the configured one, and the model figure to the configured
        model's tariff over the raw counts when no metered rows are passed.
        The cap is ``LIMITS.cost.maxUsdPerSession``; nothing here enforces it (W5).
        """
        from tutor_agent.plugins.rates import DEFAULT_TTS_IDENTITY, llm_fallback_usd, stt_row
        from tutor_agent.usage import price_tts

        inr_per_usd = float(COST["calculator"]["defaultInrPerUsd"])
        stt_usd = float(stt_row(stt_seconds)["meteredUsd"])
        if tts_provider is None or tts_model is None:
            tts_provider, tts_model = DEFAULT_TTS_IDENTITY
        tts_price = price_tts(tts_characters, tts_provider, tts_model)
        tts_usd = tts_price["meteredUsd"]
        if tts_usd is None:
            log.warning("session cost unavailable: selected TTS usage has no configured estimate")
            return
        llm_usd = (
            llm_metered_usd
            if llm_metered_usd is not None
            else llm_fallback_usd(llm_input_tokens, llm_output_tokens)
        )
        if llm_usd is None:
            log.warning("session cost unavailable: the configured model has no rate")
            return
        metered_usd = stt_usd + tts_usd + llm_usd
        cost = SessionCost(
            sessionId=self.session_id,
            syncEpochUs=now_us(),
            meteredUsd=metered_usd,
            meteredInr=metered_usd * inr_per_usd,
            capUsd=float(COST["maxUsdPerSession"]),
            sttUsd=stt_usd,
            ttsUsd=tts_usd,
            llmUsd=llm_usd,
            sttSeconds=stt_seconds,
            ttsCharacters=tts_characters,
            pricingComplete=tts_price["pricingStatus"] == "estimated",
            llmInputTokens=llm_input_tokens,
            llmOutputTokens=llm_output_tokens,
        )
        self.last_session_cost = cost
        await self._send(TOPIC_CONTROL, cost.model_dump(by_alias=True))

    async def publish_board(
        self,
        commands: list[dict[str, Any]],
        *,
        replace: bool = True,
    ) -> str:
        """Put a rendered board (see ``board.py``) in front of the student.

        ``AUDIO_SYNC_TAG`` then one or more ``STROKE_BATCH`` on a fresh segment.
        On the real path the tutor's voice is one live track, so the browser
        promotes the segment as soon as its audio element is playing and the
        ink releases whole — which is what `docs/reference/board.md` asks of diagrams.
        With ``replace`` the previous board is erased first (its ids are known:
        the browser derives them from batch id and index).
        """
        sync = now_us()
        segment = new_segment_id()
        await self._send(
            TOPIC_AUDIO_SYNC,
            AudioSyncTag(
                sessionId=self.session_id,
                syncEpochUs=sync,
                audioSegmentId=segment,
                durationUs=str(SILENT_SEGMENT_DURATION_US),
                # exclude_none: the browser's Zod schema marks wordBoundaries optional,
                # and optional means absent — a JSON null fails the parse and the
                # whole tag (and every batch waiting on it) is silently dropped.
            ).model_dump(by_alias=True, exclude_none=True),
        )
        queue: list[dict[str, Any]] = []
        if replace and self._board_shape_ids:
            queue.append({"op": ERASE_OP, "shapeIds": list(self._board_shape_ids)})
        queue.extend(commands)
        new_ids: list[str] = []
        if not queue:
            # Nothing on the board and nothing to draw: the tag alone is harmless.
            return segment
        per_batch = int(CANVAS["maxCommandsPerBatch"])
        for start in range(0, len(queue), per_batch):
            chunk = queue[start : start + per_batch]
            # Hex only: the browser sanitises ids, and a batch id made of [a-z0-9]
            # survives that untouched, so the erase list above stays accurate.
            batch_id = f"board{uuid.uuid4().hex[:10]}"
            await self._send(
                TOPIC_CANVAS,
                StrokeBatch(
                    sessionId=self.session_id,
                    syncEpochUs=sync,
                    audioSegmentId=segment,
                    batchId=batch_id,
                    sequence=self._board_sequence,
                    commands=chunk,
                ).model_dump(by_alias=True),
            )
            self._board_sequence += 1
            new_ids.extend(
                f"tutor_{batch_id}_{index}"
                for index, command in enumerate(chunk)
                if command.get("op") != ERASE_OP
            )
        # Incremental pen/annotation tools append to the active board.  Keep every
        # resulting id so a later clear/restore can erase the complete workspace,
        # not only the most recently published stroke batch.
        self._board_shape_ids = new_ids if replace else [*self._board_shape_ids, *new_ids]
        log.info(
            "board published segment=%s batches=%d shapes=%d erased=%d",
            segment,
            (len(queue) + per_batch - 1) // per_batch,
            len(new_ids),
            len(queue) - len(new_ids),
        )
        return segment

    async def publish_quiz_prompt(
        self,
        *,
        quiz_id: str,
        slide_id: str | None = None,
        step_id: str,
        prompt: str,
        options: list[QuizOption] | list[dict[str, str]],
        passage: str | None = None,
        attempt_id: str | None = None,
        input_type: str | None = None,
        media: list[Any] | None = None,
    ) -> None:
        """``QUIZ_PROMPT`` on the control topic. ``options`` never carry correct ids."""
        await self._send(
            TOPIC_CONTROL,
            QuizPrompt(
                sessionId=self.session_id,
                syncEpochUs=now_us(),
                quizId=quiz_id,
                attemptId=attempt_id,
                inputType=input_type,
                slideId=slide_id,
                stepId=step_id,
                prompt=prompt,
                options=[
                    option if isinstance(option, QuizOption) else QuizOption(**option)
                    for option in options
                ],
                passage=passage,
                media=media,
            ).model_dump(by_alias=True, exclude_none=True),
        )

    # -- the three clocks ---------------------------------------------------

    async def publish_tutor_utterance(
        self,
        *,
        speech: str,
        board_lines: list[str],
        unit_id: str,
        step_id: str,
        checkpoint: str = CHECKPOINT_TAUGHT,
        duration_us: int | None = None,
        word_boundaries: list[dict[str, str]] | None = None,
        visemes: list[dict[str, str]] | None = None,
        sequence: int = 0,
    ) -> str:
        """TURN_STATE.speaking -> AUDIO_SYNC_TAG -> CHARACTER_CUE -> STROKE_BATCH.

        Then ``LESSON_CURSOR`` at ``checkpoint``. Returns the ``audioSegmentId``
        so the caller can correlate playout, and can tell the client which
        segment a later ``BARGE_IN`` invalidated.

        ``duration_us`` and ``word_boundaries`` come from ``TtsPort.render`` -
        measured from the samples that were actually synthesised. That is the
        whole reason ``TtsResult`` exists: the sync tag is published before the
        cue and the strokes, so the timing map cannot arrive incrementally.
        """
        visible_lines = [line for line in board_lines if line.strip()] or [speech]
        commands: list[dict[str, Any]] = []
        next_y = self._utterance_y
        for line in visible_lines:
            rows, height = layout_note(line[: CANVAS["maxTextLength"]], next_y)
            commands.extend(rows)
            next_y += height
        if next_y > CANVAS["maxDocumentHeight"]:
            raise ValueError("board document capacity reached; preserve existing notes")
        if self._utterance_shapes + len(commands) > CANVAS["maxTotalShapes"]:
            raise ValueError("board shape capacity reached; preserve existing notes")
        if len(commands) > CANVAS["maxCommandsPerBatch"]:
            raise ValueError("utterance notes exceed canvas batch capacity")
        # Reserve before yielding. If a send is interrupted after reaching the
        # browser, a retry must never reuse the space occupied by that ink.
        self._utterance_y = next_y
        self._utterance_shapes += len(commands)
        sync = now_us()
        segment = new_segment_id()

        await self.publish_turn_state(TURN_SPEAKING, sync_epoch_us=sync)
        await self._send(
            TOPIC_AUDIO_SYNC,
            AudioSyncTag(
                sessionId=self.session_id,
                syncEpochUs=sync,
                audioSegmentId=segment,
                durationUs=str(
                    duration_us if duration_us is not None else FALLBACK_SEGMENT_DURATION_US
                ),
                wordBoundaries=word_boundaries,
            ).model_dump(by_alias=True, exclude_none=True),
        )
        await self._send(
            TOPIC_CHARACTER,
            CharacterCue(
                sessionId=self.session_id,
                syncEpochUs=sync,
                audioSegmentId=segment,
                state=CHARACTER_SPEAKING,
                visemes=visemes or [],
            ).model_dump(by_alias=True),
        )
        await self._send(
            TOPIC_CANVAS,
            StrokeBatch(
                sessionId=self.session_id,
                syncEpochUs=sync,
                audioSegmentId=segment,
                batchId=f"batch-{uuid.uuid4().hex[:10]}",
                sequence=sequence,
                commands=commands,
            ).model_dump(by_alias=True),
        )
        # Fifth, and outside the shared-stamp group on purpose: the cursor is a
        # lesson fact, not a clock. It carries `sync` only so a client can order
        # it against the segment it followed.
        await self.publish_lesson_cursor(
            unit_id=unit_id,
            step_id=step_id,
            checkpoint=checkpoint,
            sync_epoch_us=sync,
        )
        return segment


__all__ = [
    "BARGE_IN_CLIENT_CANCEL",
    "BARGE_IN_SERVER_GUARDRAIL",
    "BARGE_IN_STUDENT_SPEECH",
    "CHARACTER_STATES",
    "FALLBACK_SEGMENT_DURATION_US",
    "SILENT_SEGMENT_DURATION_US",
    "TOPIC_AUDIO_SYNC",
    "TOPIC_CANVAS",
    "TOPIC_CAPTION",
    "TOPIC_CHARACTER",
    "TOPIC_CONTROL",
    "TURN_SPEAKING",
    "TURN_STATES",
    "EnvelopePublisher",
    "SessionTransportClosed",
    "new_segment_id",
    "now_us",
]
