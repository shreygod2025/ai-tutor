import { z } from "zod";
import limitsJson from "../limits.json";

/**
 * limits.json is the single source of truth for every tunable constant in this repo.
 * Import from here (TS) or `tutor_agent.limits` (Python) — never retype a value.
 *
 * TypeScript widens JSON imports (`300` -> `number`, `["teach"]` -> `string[]`), which
 * loses the literal types `z.literal()` / `z.enum()` need. The `Limits` type below
 * re-narrows only the two places that require it; every other section keeps the shape
 * inferred straight from the JSON. `.agents/hooks/verify-limits.py` fails the build if
 * these tuples drift from limits.json.
 */
type LimitsEnums = {
  readonly materialServiceScope: readonly ["prepare", "review"];
  readonly checkpointOperation: readonly ["claim", "save", "join"];
  readonly pricingStatus: readonly ["priced", "unpriced"];
  readonly mediaKind: readonly ["image", "audio"];
  readonly questionInputType: readonly ["single", "multi", "text"];
  readonly stepKind: readonly ["explain", "example", "ask", "practice"];
  readonly boardIntent: readonly [
    "none",
    "write_key_points",
    "table",
    "flowchart",
    "annotate_upload",
    "bar_chart",
    "line_chart",
  ];
  readonly boardKind: readonly ["bar_chart", "line_chart", "table", "key_points", "flow", "groups", "image", "diagram"];
  readonly drawOp: readonly [
    "freehand",
    "polyline",
    "rect",
    "ellipse",
    "arrow",
    "text",
    "highlight",
    "erase",
    "image",
  ];
  readonly checkpoint: readonly ["enter", "taught", "asked", "judged", "done"];
  readonly judgementAction: readonly ["accept", "hint", "retry", "correct"];
  readonly characterState: readonly ["idle", "listening", "speaking"];
  readonly lessonStatus: readonly ["preparing", "ready", "failed"];
  readonly documentState: readonly ["draft", "approved", "withdrawn"];
  /** Why the pre-warm lists a topic: its current plan's shape, a degraded plan, or (asked for) its compiler. */
  readonly replanReason: readonly ["shape", "degraded", "compiler"];
  readonly documentBlockType: readonly ["heading", "paragraph", "list", "table", "figure", "callout", "label"];
  readonly documentBlockRole: readonly ["teach", "example", "question", "instruction", "answer", "script", "furniture"];
  readonly publicationProblemSeverity: readonly ["blocking", "warning"];
  readonly endReason: readonly ["student", "completed", "timeout", "cost_cap", "error", "no_reply", "voice_unavailable", "disconnected"];
  /** The ends a session may be reopened from before its deadline: the learner rejoins and the lesson carries on. */
  readonly resumableEndReason: readonly ["error", "voice_unavailable", "disconnected"];
  readonly turnState: readonly [
    "listening",
    "thinking",
    "speaking",
    "drawing",
    "interrupted",
    "judging",
    "ended",
  ];
  readonly locale: readonly ["en", "hi", "mixed"];
  readonly mode: readonly ["teach", "doubt"];
  readonly durationUnit: readonly ["minutes", "seconds"];
  readonly learningObservationSkill: readonly [
    "fluency_coherence",
    "lexical_resource",
    "grammatical_range_accuracy",
    "pronunciation",
  ];
  readonly learningObservationKind: readonly ["strength", "weakness", "improvement"];
  readonly learningExportStatus: readonly ["pending", "acknowledged"];
  readonly learningAssessmentStatus: readonly ["unassessed", "assessed"];
  readonly assessmentCorrectness: readonly ["correct", "partial", "incorrect"];
  readonly assessmentRelevance: readonly ["on_topic", "off_topic", "unclear"];
  readonly assessmentCompleteness: readonly ["complete", "partial", "missing"];
  readonly captionSpeaker: readonly ["tutor", "student"];
  readonly llmProvider: readonly ["deepseek", "anthropic"];
  /** Rumik Mulberry speakers, the voices the tutor offers. */
  readonly rumikVoice: readonly ["siya", "emma", "mia", "sophia", "ava", "ira", "aisha", "zoya"];
  readonly boardMark: readonly ["highlight", "circle"];
  /** What a development-only DEV_TRACE entry reports (ADR-041). */
  readonly devTraceCategory: readonly ["extraction", "plan", "turn", "reference", "retrieval", "board", "verdict"];
  /** Whose a journalled turn is, and how it came (session_turns.role and .kind). */
  readonly turnRole: readonly ["learner", "tutor"];
  readonly learnerTurnKind: readonly ["said", "typed", "tapped"];
  readonly tutorTurnKind: readonly ["generated", "scripted"];
  readonly studentActionKind: readonly ["quiz_answer", "confused", "drew", "chat", "pause", "resume", "media_ready", "media_play", "media_pause", "media_ended", "media_error", "presentation_ready", "presentation_error", "leave"];
  /** What a chunk's example is in a v3 plan: a real instance of its idea, never a restatement. Read as limits.json has it; no Zod enum is derived from it. */
  readonly exampleKind: (typeof limitsJson)["enums"]["exampleKind"];
  /** What a v3 plan's check intent has the learner do with the idea; never recall. Read as limits.json has it; no Zod enum is derived from it. */
  readonly checkKind: (typeof limitsJson)["enums"]["checkKind"];
  /** Where a v3 plan asks the document's own question: after the chunk it checks, or at practice or mastery. Read as limits.json has it; no Zod enum is derived from it. */
  readonly documentQuestionStage: (typeof limitsJson)["enums"]["documentQuestionStage"];
};

/**
 * `Limits.session.slides`: the board's pen speed, the quiz option bounds and the chat
 * length cap.
 */
type SlideLimits = {
  /** Pen-reveal speed of a written board note. */
  readonly inkCharsPerSecond: number;
  readonly minQuizOptions: number;
  readonly maxQuizOptions: number;
  /** STUDENT_ACTION `text` (chat) length cap. */
  readonly maxStudentTextChars: number;
};

/**
 * BP11 Appendix A's viseme timing guidelines.
 *
 * They are VALUES, which is why they are here and in `limits.json` rather than in
 * `apps/web/components/tutor/CharacterStage.tsx`. The component that moves the
 * mouth imports them; it does not know them.
 *
 * Declared explicitly (rather than inferred from the JSON) for the same reason
 * `session` is: it lets `LIMIT_SECTIONS` name "character" before the JSON key
 * exists, which is the edit order a NEW top-level section requires
 * (`docs/contributing/tasks/design.md` 4.3 — bind TS and Python first, add the JSON key last).
 */
type CharacterTimings = {
  /** A viseme held for less than this reads as a twitch, not a mouth shape. */
  readonly minVisemeMs: number;
  /** A viseme held longer than this reads as a frozen face. Clamp, never exceed. */
  readonly maxVisemeMs: number;
  /** Floor of the morph between two viseme shapes. */
  readonly transitionMinMs: number;
  /** Ceiling of that morph. Above it the mouth lags the phoneme it belongs to. */
  readonly transitionMaxMs: number;
  /** Silence this long returns the mouth to rest. */
  readonly returnToRestMs: number;
  /**
   * When the browser cannot measure the voice, the mouth is read from the words as each
   * becomes audible: each letter group's shape is held this long.
   */
  readonly wordVisemeMs: number;
};

type DataChannelLimits = Omit<(typeof limitsJson)["datachannel"], "captionTopic"> & {
  readonly captionTopic: "tutor.caption.v1";
};

/** Sarvam Saaras speech-in tuning and the locale-to-language-code map. */
type SarvamLimits = (typeof limitsJson)["session"]["sarvam"];

/** Hosts a lesson PDF and its linked files may come from, and the worker's fetch bounds. */
type HtmlIngestionLimits = (typeof limitsJson)["session"]["htmlIngestion"];

export type Limits = Omit<
  typeof limitsJson,
  "$comment" | "session" | "enums" | "character" | "datachannel" | "materials" | "lesson"
> & {
  readonly lesson: Omit<(typeof limitsJson)["lesson"], "launchContractVersion"> & {
    readonly launchContractVersion: "tcy.tutor.lesson.v1";
  };
  /** The lesson PDF's bounds, the checkpoint policy and the JSON body cap of the service routes. */
  readonly materials: (typeof limitsJson)["materials"];
  readonly session: {
    readonly bargeInMsTarget: 300;
    readonly launchContractVersion: "tcy.tutor.launch.v1";
    readonly secondsPerMinute: number;
    /** The one bound on a lesson's length, from the learner's first join: a lesson takes the time it needs up to it. */
    readonly safetyStopMinutes: number;
    readonly greetingDelaySeconds: number;
    /** Once a lesson is ending, how long a sentence in progress may finish before the closing line. */
    readonly endGraceSeconds: number;
    /** Pause, resume, a barge-in, Exit and the learner going away and coming back reach the browser within this, whatever the lesson or storage is doing. */
    readonly controlDeadlineMs: number;
    readonly lessonCompleteLeaveMs: number;
    /** Bounds on a lesson's titles and short text fields (the lesson schemas, the session page). */
    readonly guide: (typeof limitsJson)["session"]["guide"];
    readonly tutorJoinTimeoutSeconds: number;
    /** An uploaded lesson's compile status: how often the browser asks, and how long a failure reason may be. */
    readonly lessonStatus: (typeof limitsJson)["session"]["lessonStatus"];
    /** How long the Start lesson card may wait for the tutor's first word before it gives way. */
    readonly startCardMaxSeconds: number;
    readonly tutorRedispatchMaxAttempts: number;
    readonly tutorRedispatchMinIntervalSeconds: number;
    readonly htmlIngestion: HtmlIngestionLimits;
    /** The provider stack, one provider per role: speech in, the model, speech out. */
    readonly providers: (typeof limitsJson)["session"]["providers"];
    readonly sarvam: SarvamLimits;
    readonly learningObservation: (typeof limitsJson)["session"]["learningObservation"];
    readonly llm: (typeof limitsJson)["session"]["llm"];
    readonly slides: SlideLimits;
    readonly blueprint: (typeof limitsJson)["session"]["blueprint"];
    readonly media: (typeof limitsJson)["session"]["media"];
    /** The turn journal's writer: buffer, batch, flush, retry and turn numbering bounds. */
    readonly journal: (typeof limitsJson)["session"]["journal"];
  };
  readonly character: CharacterTimings;
  readonly datachannel: DataChannelLimits;
  readonly enums: LimitsEnums;
};

export const LIMITS = limitsJson as unknown as Limits;

/** Top-level sections of limits.json. Mirrored by LIMIT_SECTIONS in limits.py. */
export const LIMIT_SECTIONS = [
  "jwt",
  "livekit",
  "session",
  "materials",
  "billing",
  "database",
  "privacy",
  "character",
  "canvas",
  "datachannel",
  "upload",
  "rateLimit",
  "cost",
  "lesson",
  "slo",
  "enums",
  "paths",
] as const satisfies readonly (keyof Limits)[];

/** Derived Zod enums. Values come from limits.json, so they cannot drift. */
export const stepKindSchema = z.enum(LIMITS.enums.stepKind);
export const boardIntentSchema = z.enum(LIMITS.enums.boardIntent);
export const boardKindSchema = z.enum(LIMITS.enums.boardKind);
export const drawOpSchema = z.enum(LIMITS.enums.drawOp);
export const checkpointSchema = z.enum(LIMITS.enums.checkpoint);
export const judgementActionSchema = z.enum(LIMITS.enums.judgementAction);
export const characterStateSchema = z.enum(LIMITS.enums.characterState);
export const turnStateSchema = z.enum(LIMITS.enums.turnState);
export const localeSchema = z.enum(LIMITS.enums.locale);
export const modeSchema = z.enum(LIMITS.enums.mode);
export const durationUnitSchema = z.enum(LIMITS.enums.durationUnit);
export const learningObservationSkillSchema = z.enum(LIMITS.enums.learningObservationSkill);
export const learningObservationKindSchema = z.enum(LIMITS.enums.learningObservationKind);
export const learningExportStatusSchema = z.enum(LIMITS.enums.learningExportStatus);
export const learningAssessmentStatusSchema = z.enum(LIMITS.enums.learningAssessmentStatus);
export const assessmentCorrectnessSchema = z.enum(LIMITS.enums.assessmentCorrectness);
export const assessmentRelevanceSchema = z.enum(LIMITS.enums.assessmentRelevance);
export const assessmentCompletenessSchema = z.enum(LIMITS.enums.assessmentCompleteness);
export const captionSpeakerSchema = z.enum(LIMITS.enums.captionSpeaker);
export const llmProviderSchema = z.enum(LIMITS.enums.llmProvider);
export const rumikVoiceSchema = z.enum(LIMITS.enums.rumikVoice);
export type RumikVoice = z.infer<typeof rumikVoiceSchema>;
export const studentActionKindSchema = z.enum(LIMITS.enums.studentActionKind);
export const endReasonSchema = z.enum(LIMITS.enums.endReason);
export const turnRoleSchema = z.enum(LIMITS.enums.turnRole);
export const learnerTurnKindSchema = z.enum(LIMITS.enums.learnerTurnKind);
export const tutorTurnKindSchema = z.enum(LIMITS.enums.tutorTurnKind);
export type EndReason = z.infer<typeof endReasonSchema>;
export const devTraceCategorySchema = z.enum(LIMITS.enums.devTraceCategory);
export type DevTraceCategory = z.infer<typeof devTraceCategorySchema>;

export type StepKind = z.infer<typeof stepKindSchema>;
export type BoardIntent = z.infer<typeof boardIntentSchema>;
export type BoardKind = z.infer<typeof boardKindSchema>;
export type DrawOp = z.infer<typeof drawOpSchema>;
export type Checkpoint = z.infer<typeof checkpointSchema>;
export type JudgementAction = z.infer<typeof judgementActionSchema>;
export type CharacterState = z.infer<typeof characterStateSchema>;
export type TurnState = z.infer<typeof turnStateSchema>;
export type Locale = z.infer<typeof localeSchema>;
export type Mode = z.infer<typeof modeSchema>;
export type LearningObservationSkill = z.infer<typeof learningObservationSkillSchema>;
export type LearningObservationKind = z.infer<typeof learningObservationKindSchema>;
export type LearningExportStatus = z.infer<typeof learningExportStatusSchema>;
export type CaptionSpeaker = z.infer<typeof captionSpeakerSchema>;
export type LlmProvider = z.infer<typeof llmProviderSchema>;
export type StudentActionKind = z.infer<typeof studentActionKindSchema>;
