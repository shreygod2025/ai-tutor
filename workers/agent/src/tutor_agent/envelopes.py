"""Pydantic DataChannel envelopes — keep in lockstep with packages/contracts."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

from tutor_agent.limits import DATACHANNEL, ENUMS, SESSION, SLIDES
from tutor_agent.media import MediaAsset

Kind = Literal[
    "AUDIO_SYNC_TAG",
    "STROKE_BATCH",
    "CHARACTER_CUE",
    "BARGE_IN",
    "TURN_STATE",
    "LESSON_CURSOR",
    "JUDGEMENT",
    "CAPTION",
    "SESSION_COST",
    "QUIZ_PROMPT",
    "STUDENT_ACTION",
    "DEV_TRACE",
]

CAPTION_SPEAKERS: tuple[str, ...] = tuple(ENUMS["captionSpeaker"])
TURN_STATES: tuple[str, ...] = tuple(ENUMS["turnState"])
END_REASONS: tuple[str, ...] = tuple(ENUMS["endReason"])
STUDENT_ACTION_KINDS: tuple[str, ...] = tuple(ENUMS["studentActionKind"])


def _member_of(value: str, members: tuple[str, ...], enum_name: str) -> str:
    if value not in members:
        raise ValueError(f"{value!r} is not a member of LIMITS.enums.{enum_name}")
    return value


class Caption(BaseModel):
    kind: Literal["CAPTION"] = "CAPTION"
    topic: str = DATACHANNEL["captionTopic"]
    session_id: str = Field(alias="sessionId")
    utterance_id: str = Field(alias="utteranceId", min_length=1)
    speaker: str
    text: str = Field(min_length=1, max_length=DATACHANNEL["maxEnvelopeBytes"])
    final: StrictBool
    #: Where ``text`` begins in the utterance's caption, in Unicode code points: an interim
    #: tutor caption carries only the words added since the last one it was sent. None,
    #: ``text`` is the whole caption; a final caption always is.
    offset: int | None = Field(default=None, ge=0, strict=True)

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def final_is_whole(self) -> Caption:
        if self.final and self.offset is not None:
            raise ValueError("a final caption carries its whole text")
        return self

    @field_validator("topic")
    @classmethod
    def validate_topic(cls, value: str) -> str:
        if value != DATACHANNEL["captionTopic"]:
            raise ValueError("caption topic does not match LIMITS.datachannel.captionTopic")
        return value

    @field_validator("speaker")
    @classmethod
    def validate_speaker(cls, value: str) -> str:
        if value not in CAPTION_SPEAKERS:
            raise ValueError("caption speaker is not a member of LIMITS.enums.captionSpeaker")
        return value


class EnvelopeBase(BaseModel):
    session_id: str = Field(alias="sessionId")
    sync_epoch_us: str = Field(alias="syncEpochUs")

    # Unknown keys, including JSON ``__proto__``, are discarded at the worker
    # boundary. They are never copied into tool arguments or re-published.
    model_config = {"populate_by_name": True, "extra": "ignore"}


class AudioSyncTag(EnvelopeBase):
    kind: Literal["AUDIO_SYNC_TAG"] = "AUDIO_SYNC_TAG"
    topic: Literal["tutor.audio.sync.v1"] = "tutor.audio.sync.v1"
    audio_segment_id: str = Field(alias="audioSegmentId")
    duration_us: str = Field(alias="durationUs")
    word_boundaries: list[dict[str, Any]] | None = Field(default=None, alias="wordBoundaries")


class StrokeCommand(BaseModel):
    """One canvas command: ``op`` from ``LIMITS.enums.drawOp``; every other key passes
    through untouched. ``revealMs``, when present, is a text's share of the words it is
    drawn with (from its marker to the sentence's next marker, or to the sentence's end),
    as the voice measured them, or its share of ``canvas.showRevealMs`` when it is put up
    whole before the words about it."""

    op: str
    reveal_ms: int | None = Field(default=None, alias="revealMs", ge=0, strict=True)

    model_config = {"populate_by_name": True, "extra": "allow"}

    @field_validator("op")
    @classmethod
    def validate_op(cls, value: str) -> str:
        if value not in ENUMS["drawOp"]:
            raise ValueError("draw op is not a member of LIMITS.enums.drawOp")
        return value


class StrokeBatch(EnvelopeBase):
    kind: Literal["STROKE_BATCH"] = "STROKE_BATCH"
    topic: Literal["tutor.canvas.v1"] = "tutor.canvas.v1"
    batch_id: str = Field(alias="batchId")
    audio_segment_id: str = Field(alias="audioSegmentId")
    sequence: int
    commands: list[dict[str, Any]]

    @field_validator("commands")
    @classmethod
    def validate_commands(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Checked against ``StrokeCommand`` and sent as given: no key is added or dropped.
        for command in value:
            StrokeCommand.model_validate(command)
        return value


class CharacterCue(EnvelopeBase):
    kind: Literal["CHARACTER_CUE"] = "CHARACTER_CUE"
    topic: Literal["tutor.character.v1"] = "tutor.character.v1"
    audio_segment_id: str = Field(alias="audioSegmentId")
    state: Literal["idle", "listening", "speaking"]
    visemes: list[dict[str, Any]] | None = None


class BargeIn(EnvelopeBase):
    kind: Literal["BARGE_IN"] = "BARGE_IN"
    topic: Literal["tutor.control.v1"] = "tutor.control.v1"
    reason: Literal["student_speech", "client_cancel", "server_guardrail"]


class TurnState(EnvelopeBase):
    kind: Literal["TURN_STATE"] = "TURN_STATE"
    topic: Literal["tutor.control.v1"] = "tutor.control.v1"
    #: ``LIMITS.enums.turnState``.
    state: str
    #: With ``ended``: why (``LIMITS.enums.endReason``).
    reason: str | None = None
    #: With ``ended``: whether the learner can rejoin and carry on where the lesson stopped.
    resumable: StrictBool | None = None
    #: With ``listening``: whether the tutor has handed the floor to the learner, a question
    #: of its own open for their answer or a task listening for their attempt; the screen
    #: says it is their turn while it is true.
    learner_turn: StrictBool | None = Field(default=None, alias="learnerTurn")

    @field_validator("state")
    @classmethod
    def validate_state(cls, value: str) -> str:
        return _member_of(value, TURN_STATES, "turnState")

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        return None if value is None else _member_of(value, END_REASONS, "endReason")


class ReadingSource(BaseModel):
    id: str = Field(min_length=1, max_length=SESSION["blueprint"]["maxIdChars"])
    title: str = Field(max_length=SESSION["blueprint"]["maxContextChars"])
    text: str = Field(min_length=1, max_length=SESSION["blueprint"]["maxContextChars"])

    model_config = {"extra": "forbid"}


class ReadingFocus(BaseModel):
    """Offsets count Python/Unicode code points, not UTF-16 code units."""

    model_config = {"populate_by_name": True, "extra": "forbid"}
    id: str = Field(pattern=r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
    source_id: str = Field(
        alias="sourceId", min_length=1, max_length=SESSION["blueprint"]["maxIdChars"]
    )
    start_offset: int = Field(alias="startOffset", ge=0, le=SESSION["blueprint"]["maxContextChars"])
    end_offset: int = Field(alias="endOffset", ge=0, le=SESSION["blueprint"]["maxContextChars"])
    quote: str | None = Field(default=None, max_length=SESSION["blueprint"]["maxContextChars"])


class LessonCursor(EnvelopeBase):
    kind: Literal["LESSON_CURSOR"] = "LESSON_CURSOR"
    topic: Literal["tutor.control.v1"] = "tutor.control.v1"
    unit_id: str = Field(alias="unitId")
    step_id: str = Field(alias="stepId")
    checkpoint: Literal["enter", "taught", "asked", "judged", "done"]
    reading_sources: list[ReadingSource] | None = Field(
        default=None, alias="readingSources", max_length=SESSION["blueprint"]["maxSources"]
    )
    presentation: ReadingFocus | None = None
    #: The recordings of the step the learner is on: each gets a play button.
    media: list[MediaAsset] | None = Field(default=None, max_length=SESSION["media"]["maxAssets"])
    #: The lesson's title and subtitle as its plan states them (the document's own, for an
    #: upload), so the browser's header shows what the planner read, not a heuristic.
    lesson_title: str | None = Field(
        default=None, alias="lessonTitle", min_length=1, max_length=SESSION["guide"]["maxTextChars"]
    )
    lesson_subtitle: str | None = Field(
        default=None,
        alias="lessonSubtitle",
        min_length=1,
        max_length=SESSION["guide"]["maxTextChars"],
    )


class Judgement(EnvelopeBase):
    kind: Literal["JUDGEMENT"] = "JUDGEMENT"
    topic: Literal["tutor.control.v1"] = "tutor.control.v1"
    turn_id: str = Field(alias="turnId")
    step_id: str | None = Field(default=None, alias="stepId")
    correctness: Literal["correct", "partial", "incorrect"]
    relevance: Literal["on_topic", "off_topic", "unclear"]
    completeness: Literal["complete", "partial", "missing"]
    action: Literal["accept", "hint", "retry", "correct"]
    praise_allowed: bool = Field(alias="praiseAllowed")


class SessionCost(EnvelopeBase):
    """Running metered spend for one session (ADR-026).

    Computed in code from provider usage with the ``LIMITS.cost.calculator``
    rates; the browser only renders it. ``capUsd`` is ``LIMITS.cost.maxUsdPerSession``.
    """

    kind: Literal["SESSION_COST"] = "SESSION_COST"
    topic: Literal["tutor.control.v1"] = "tutor.control.v1"
    metered_usd: float = Field(alias="meteredUsd", ge=0)
    metered_inr: float = Field(alias="meteredInr", ge=0)
    cap_usd: float = Field(alias="capUsd", ge=0)
    stt_usd: float = Field(alias="sttUsd", ge=0)
    tts_usd: float = Field(alias="ttsUsd", ge=0)
    llm_usd: float = Field(alias="llmUsd", ge=0)
    stt_seconds: float = Field(alias="sttSeconds", ge=0)
    tts_characters: int = Field(alias="ttsCharacters", ge=0)
    pricing_complete: bool = Field(default=True, alias="pricingComplete")
    llm_input_tokens: int = Field(alias="llmInputTokens", ge=0)
    llm_output_tokens: int = Field(alias="llmOutputTokens", ge=0)


# --------------------------------------------------------------------------
# Quiz prompts and student actions
# --------------------------------------------------------------------------


class _StrictPart(BaseModel):
    """Nested payload: camelCase on the wire, strict shape (mirrors Zod .strict())."""

    model_config = {"populate_by_name": True, "extra": "forbid"}


class QuizOption(_StrictPart):
    """One tappable answer. Correct ids never cross the DataChannel."""

    id: str = Field(min_length=1)
    text: str


class QuizPrompt(EnvelopeBase):
    """Tappable options for the quiz step the cursor just entered. No correct ids."""

    kind: Literal["QUIZ_PROMPT"] = "QUIZ_PROMPT"
    topic: Literal["tutor.control.v1"] = "tutor.control.v1"
    quiz_id: str = Field(alias="quizId", min_length=1)
    slide_id: str | None = Field(default=None, alias="slideId", min_length=1)
    attempt_id: str | None = Field(default=None, alias="attemptId", min_length=1)
    input_type: Literal["single", "multi", "text"] | None = Field(default=None, alias="inputType")
    step_id: str = Field(alias="stepId", min_length=1)
    prompt: str = Field(min_length=1)
    options: list[QuizOption] = Field(max_length=SLIDES["maxQuizOptions"])
    passage: str | None = None
    media: list[MediaAsset] | None = Field(default=None, max_length=SESSION["media"]["maxAssets"])

    @model_validator(mode="after")
    def question_options(self) -> QuizPrompt:
        if self.input_type != "text" and len(self.options) < SLIDES["minQuizOptions"]:
            raise ValueError("choice question needs options")
        return self


class StudentAction(EnvelopeBase):
    """The one browser -> worker envelope.

    The inbound handler ignores every other kind and drops a mismatched
    ``session_id``; ``text`` is learner chat and is bounded like any utterance.
    """

    kind: Literal["STUDENT_ACTION"] = "STUDENT_ACTION"
    topic: Literal["tutor.control.v1"] = "tutor.control.v1"
    #: ``LIMITS.enums.studentActionKind``.
    action: str
    asset_id: str | None = Field(
        default=None,
        alias="assetId",
        pattern=r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$",
    )
    presentation_id: str | None = Field(
        default=None,
        alias="presentationId",
        pattern=r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$",
    )
    quiz_id: str | None = Field(default=None, alias="quizId", min_length=1)
    option_id: str | None = Field(default=None, alias="optionId", min_length=1)
    option_ids: list[str] | None = Field(
        default=None, alias="optionIds", max_length=SLIDES["maxQuizOptions"]
    )
    attempt_id: str | None = Field(default=None, alias="attemptId", min_length=1)
    step_id: str | None = Field(default=None, alias="stepId", min_length=1)
    slide_id: str | None = Field(default=None, alias="slideId", min_length=1)
    text: str | None = Field(default=None, max_length=SLIDES["maxStudentTextChars"])

    @field_validator("action")
    @classmethod
    def validate_action(cls, value: str) -> str:
        return _member_of(value, STUDENT_ACTION_KINDS, "studentActionKind")


DEV_TRACE = DATACHANNEL["devTrace"]
DEV_TRACE_CATEGORIES: tuple[str, ...] = tuple(ENUMS["devTraceCategory"])


class DevTraceRef(BaseModel):
    """One thing an entry points at: a source, paragraph, step, segment or note."""

    model_config = {"extra": "forbid"}
    id: str = Field(min_length=1, max_length=DEV_TRACE["maxRefLabelChars"])
    label: str | None = Field(default=None, max_length=DEV_TRACE["maxRefLabelChars"])
    text: str | None = Field(default=None, max_length=DEV_TRACE["maxRefTextChars"])


class DevTrace(EnvelopeBase):
    """Development-only observation log (ADR-041). Never carries an answer key.

    What the worker extracted from the lesson document and what each tutor turn is
    grounded in. ``tutor_agent.dev_trace`` builds it; it is published only when the worker
    runs with ``TUTOR_DEV_TRACE``.
    """

    kind: Literal["DEV_TRACE"] = "DEV_TRACE"
    topic: Literal["tutor.control.v1"] = "tutor.control.v1"
    sequence: int = Field(ge=0)
    category: str
    title: str = Field(min_length=1, max_length=DEV_TRACE["maxTitleChars"])
    detail: str | None = Field(default=None, max_length=DEV_TRACE["maxDetailChars"])
    refs: list[DevTraceRef] | None = Field(default=None, max_length=DEV_TRACE["maxRefs"])

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str) -> str:
        if value not in DEV_TRACE_CATEGORIES:
            raise ValueError("category is not a member of LIMITS.enums.devTraceCategory")
        return value


ENVELOPE_KINDS = (
    "AUDIO_SYNC_TAG",
    "STROKE_BATCH",
    "CHARACTER_CUE",
    "BARGE_IN",
    "TURN_STATE",
    "LESSON_CURSOR",
    "JUDGEMENT",
    "CAPTION",
    "SESSION_COST",
    "QUIZ_PROMPT",
    "STUDENT_ACTION",
    "DEV_TRACE",
)
