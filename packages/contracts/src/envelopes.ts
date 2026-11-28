import { MediaAssetSchema } from "./media";
import { z } from "zod";

import {
  assessmentCompletenessSchema,
  assessmentCorrectnessSchema,
  assessmentRelevanceSchema,
  captionSpeakerSchema,
  devTraceCategorySchema,
  drawOpSchema,
  endReasonSchema,
  judgementActionSchema,
  LIMITS,
  studentActionKindSchema,
  turnStateSchema,
} from "./limits";

export const TOPICS = {
  audioSync: "tutor.audio.sync.v1",
  canvas: "tutor.canvas.v1",
  character: "tutor.character.v1",
  control: "tutor.control.v1",
  caption: LIMITS.datachannel.captionTopic,
} as const;

export const CaptionEnvelopeSchema = z.object({
  kind: z.literal("CAPTION"),
  topic: z.literal(LIMITS.datachannel.captionTopic),
  sessionId: z.string().uuid(),
  utteranceId: z.string().min(1),
  speaker: captionSpeakerSchema,
  text: z.string().min(1),
  final: z.boolean(),
  /**
   * Where `text` begins in the utterance's caption, in Unicode code points: the text the
   * browser holds up to here, then `text`, is the whole caption so far. An interim tutor
   * caption carries only the words added since the last one it was sent. Absent, `text` is
   * the whole caption; a final caption always is.
   */
  offset: z.number().int().nonnegative().optional(),
});

export type CaptionEnvelope = z.infer<typeof CaptionEnvelopeSchema>;

export const WordBoundarySchema = z.object({
  word: z.string(),
  startUs: z.string(),
  endUs: z.string(),
});

export type WordBoundary = z.infer<typeof WordBoundarySchema>;

export const VisemeSchema = z.object({
  phoneme: z.string().optional(),
  visemeId: z.string().optional(),
  startUs: z.string(),
  endUs: z.string(),
});

export type Viseme = z.infer<typeof VisemeSchema>;

export const AudioSyncTagEnvelopeSchema = z.object({
  kind: z.literal("AUDIO_SYNC_TAG"),
  topic: z.literal("tutor.audio.sync.v1"),
  sessionId: z.string().uuid(),
  audioSegmentId: z.string().min(1),
  syncEpochUs: z.string(),
  durationUs: z.string(),
  wordBoundaries: z.array(WordBoundarySchema).optional(),
});

export type AudioSyncTagEnvelope = z.infer<typeof AudioSyncTagEnvelopeSchema>;

/**
 * One canvas command inside a STROKE_BATCH.
 *
 * `op` is the closed discriminant: it is derived from `drawOpSchema`, which is built
 * from `LIMITS.enums.drawOp`, so the nine ops can never be retyped or reordered here.
 * An op outside that set is rejected, never coerced (P-R23).
 *
 * The per-op payload is passthrough here — only `op` is constrained, and the browser's
 * `CanvasPort` checks each op's fields — so unknown keys survive parsing untouched and
 * the adapter sees exactly what the worker published.
 *
 * `revealMs` is the one timing field a command may carry: for a `text` command drawn as
 * its sentence is heard, its share of the words it is written with (from its marker to the
 * sentence's next marker, or to the sentence's end), as the voice measured them, so the pen
 * finishes with those words; for text put up whole before the words
 * about it (a task's model answer, a step's example, the tutor's own example), its share
 * of `LIMITS.canvas.showRevealMs`. Absent, the renderer estimates.
 */
export const StrokeCommandSchema = z
  .object({
    op: drawOpSchema,
    revealMs: z.number().int().nonnegative().optional(),
  })
  .passthrough();

export type StrokeCommand = z.infer<typeof StrokeCommandSchema>;

export const StrokeBatchEnvelopeSchema = z.object({
  kind: z.literal("STROKE_BATCH"),
  topic: z.literal("tutor.canvas.v1"),
  sessionId: z.string().uuid(),
  batchId: z.string().min(1),
  syncEpochUs: z.string(),
  audioSegmentId: z.string().min(1),
  sequence: z.number().int().nonnegative(),
  commands: z.array(StrokeCommandSchema),
});

export type StrokeBatchEnvelope = z.infer<typeof StrokeBatchEnvelopeSchema>;

export const CharacterCueEnvelopeSchema = z.object({
  kind: z.literal("CHARACTER_CUE"),
  topic: z.literal("tutor.character.v1"),
  sessionId: z.string().uuid(),
  audioSegmentId: z.string().min(1),
  syncEpochUs: z.string(),
  state: z.enum(["idle", "listening", "speaking"]),
  visemes: z.array(VisemeSchema).optional(),
});

export type CharacterCueEnvelope = z.infer<typeof CharacterCueEnvelopeSchema>;

export const BargeInEnvelopeSchema = z.object({
  kind: z.literal("BARGE_IN"),
  topic: z.literal("tutor.control.v1"),
  sessionId: z.string().uuid(),
  reason: z.enum(["student_speech", "client_cancel", "server_guardrail"]),
  syncEpochUs: z.string(),
});

export type BargeInEnvelope = z.infer<typeof BargeInEnvelopeSchema>;

export const TurnStateEnvelopeSchema = z.object({
  kind: z.literal("TURN_STATE"),
  topic: z.literal("tutor.control.v1"),
  sessionId: z.string().uuid(),
  state: turnStateSchema,
  syncEpochUs: z.string(),
  /** With `ended`: why (`LIMITS.enums.endReason`). A voice that failed for good is `voice_unavailable`. */
  reason: endReasonSchema.optional(),
  /**
   * With `ended`: whether the learner can rejoin and carry on where the lesson stopped
   * (the session is reopened before its deadline), or the lesson is over.
   */
  resumable: z.boolean().optional(),
  /**
   * With `listening`: whether the tutor has handed the floor to the learner, a question of
   * its own open for their answer or a task listening for their attempt. The screen says
   * it is their turn while it is true. Any other state ends it.
   */
  learnerTurn: z.boolean().optional(),
});

export type TurnStateEnvelope = z.infer<typeof TurnStateEnvelopeSchema>;

export const ReadingSourceSchema = z.object({
  id: z.string().min(1).max(LIMITS.session.blueprint.maxIdChars),
  title: z.string().max(LIMITS.session.blueprint.maxContextChars),
  text: z.string().min(1).max(LIMITS.session.blueprint.maxContextChars),
}).strict();
export type ReadingSource = z.infer<typeof ReadingSourceSchema>;

/** Offsets count Unicode code points in the complete immutable source text. */
export const ReadingFocusSchema = z.object({
  id: z.string().uuid(),
  sourceId: z.string().min(1).max(LIMITS.session.blueprint.maxIdChars),
  startOffset: z.number().int().nonnegative().max(LIMITS.session.blueprint.maxContextChars),
  endOffset: z.number().int().nonnegative().max(LIMITS.session.blueprint.maxContextChars),
  quote: z.string().max(LIMITS.session.blueprint.maxContextChars).optional(),
}).strict();
export type ReadingFocus = z.infer<typeof ReadingFocusSchema>;

export const LessonCursorEnvelopeSchema = z.object({
  kind: z.literal("LESSON_CURSOR"),
  topic: z.literal("tutor.control.v1"),
  sessionId: z.string().uuid(),
  unitId: z.string().min(1),
  stepId: z.string().min(1),
  checkpoint: z.enum(["enter", "taught", "asked", "judged", "done"]),
  readingSources: z.array(ReadingSourceSchema).max(LIMITS.session.blueprint.maxSources).optional(),
  presentation: ReadingFocusSchema.optional(),
  /** The recordings of the step the learner is on: each gets a play button. */
  media: z.array(MediaAssetSchema).max(LIMITS.session.media.maxAssets).optional(),
  /** The lesson's title and subtitle as its plan states them (the document's own, for an upload). */
  lessonTitle: z.string().min(1).max(LIMITS.session.guide.maxTextChars).optional(),
  lessonSubtitle: z.string().min(1).max(LIMITS.session.guide.maxTextChars).optional(),
  syncEpochUs: z.string(),
});

export type LessonCursorEnvelope = z.infer<typeof LessonCursorEnvelopeSchema>;

export const JudgementEnvelopeSchema = z.object({
  kind: z.literal("JUDGEMENT"),
  topic: z.literal("tutor.control.v1"),
  sessionId: z.string().uuid(),
  turnId: z.string().min(1),
  stepId: z.string().min(1).optional(),
  correctness: assessmentCorrectnessSchema,
  relevance: assessmentRelevanceSchema,
  completeness: assessmentCompletenessSchema,
  action: judgementActionSchema,
  praiseAllowed: z.boolean(),
  syncEpochUs: z.string(),
});

export type JudgementEnvelope = z.infer<typeof JudgementEnvelopeSchema>;

/**
 * Running metered spend for the session (ADR-026). Computed in the worker from
 * provider usage with `LIMITS.cost.calculator`; the browser only renders it.
 */
export const SessionCostEnvelopeSchema = z.object({
  kind: z.literal("SESSION_COST"),
  topic: z.literal("tutor.control.v1"),
  sessionId: z.string().uuid(),
  meteredUsd: z.number().nonnegative(),
  meteredInr: z.number().nonnegative(),
  capUsd: z.number().nonnegative(),
  sttUsd: z.number().nonnegative(),
  ttsUsd: z.number().nonnegative(),
  llmUsd: z.number().nonnegative(),
  sttSeconds: z.number().nonnegative(),
  ttsCharacters: z.number().int().nonnegative(),
  pricingComplete: z.boolean().optional(),
  llmInputTokens: z.number().int().nonnegative(),
  llmOutputTokens: z.number().int().nonnegative(),
  syncEpochUs: z.string(),
});

export type SessionCostEnvelope = z.infer<typeof SessionCostEnvelopeSchema>;

/* -------------------------------------------------------------------------- */
/* Quiz prompts and student actions                                            */
/* -------------------------------------------------------------------------- */

const SLIDES = LIMITS.session.slides;

/** One tappable answer. Correct ids never cross the DataChannel. */
export const QuizOptionSchema = z.object({
  id: z.string().min(1),
  text: z.string(),
});

export type QuizOption = z.infer<typeof QuizOptionSchema>;

/** Tappable options for the quiz step the cursor just entered. */
export const QuizPromptEnvelopeSchema = z.object({
  kind: z.literal("QUIZ_PROMPT"),
  topic: z.literal("tutor.control.v1"),
  sessionId: z.string().uuid(),
  syncEpochUs: z.string(),
  quizId: z.string().min(1),
  slideId: z.string().min(1).optional(),
  attemptId: z.string().min(1).optional(),
  inputType: z.enum(LIMITS.enums.questionInputType).optional(),
  stepId: z.string().min(1),
  prompt: z.string().min(1),
  options: z.array(QuizOptionSchema).max(SLIDES.maxQuizOptions),
  passage: z.string().optional(),
  media: z.array(MediaAssetSchema).max(LIMITS.session.media.maxAssets).optional(),
});

export type QuizPromptEnvelope = z.infer<typeof QuizPromptEnvelopeSchema>;

/** The one browser -> worker envelope. */
export const StudentActionEnvelopeSchema = z.object({
  kind: z.literal("STUDENT_ACTION"),
  topic: z.literal("tutor.control.v1"),
  sessionId: z.string().uuid(),
  syncEpochUs: z.string(),
  action: studentActionKindSchema,
  assetId: z.string().uuid().optional(),
  presentationId: z.string().uuid().optional(),
  quizId: z.string().min(1).optional(),
  optionId: z.string().min(1).optional(),
  optionIds: z.array(z.string().min(1)).max(SLIDES.maxQuizOptions).optional(),
  attemptId: z.string().min(1).optional(),
  stepId: z.string().min(1).optional(),
  slideId: z.string().min(1).optional(),
  text: z.string().max(SLIDES.maxStudentTextChars).optional(),
});

export type StudentActionEnvelope = z.infer<typeof StudentActionEnvelopeSchema>;

const DEV_TRACE = LIMITS.datachannel.devTrace;

/** One thing a DEV_TRACE entry points at: a source, paragraph, step, segment or note. */
export const DevTraceRefSchema = z
  .object({
    id: z.string().min(1).max(DEV_TRACE.maxRefLabelChars),
    label: z.string().max(DEV_TRACE.maxRefLabelChars).optional(),
    text: z.string().max(DEV_TRACE.maxRefTextChars).optional(),
  })
  .strict();

export type DevTraceRef = z.infer<typeof DevTraceRefSchema>;

/**
 * Development-only observation log (ADR-041): what the worker extracted from the lesson
 * document and what each tutor turn is grounded in. Published only when the worker runs
 * with `TUTOR_DEV_TRACE`; it never carries an answer key and the browser only renders it.
 */
export const DevTraceEnvelopeSchema = z.object({
  kind: z.literal("DEV_TRACE"),
  topic: z.literal("tutor.control.v1"),
  sessionId: z.string().uuid(),
  syncEpochUs: z.string(),
  sequence: z.number().int().nonnegative(),
  category: devTraceCategorySchema,
  title: z.string().min(1).max(DEV_TRACE.maxTitleChars),
  detail: z.string().max(DEV_TRACE.maxDetailChars).optional(),
  refs: z.array(DevTraceRefSchema).max(DEV_TRACE.maxRefs).optional(),
});

export type DevTraceEnvelope = z.infer<typeof DevTraceEnvelopeSchema>;

export const DataChannelEnvelopeSchema = z.discriminatedUnion("kind", [
  AudioSyncTagEnvelopeSchema,
  StrokeBatchEnvelopeSchema,
  CharacterCueEnvelopeSchema,
  BargeInEnvelopeSchema,
  TurnStateEnvelopeSchema,
  LessonCursorEnvelopeSchema,
  JudgementEnvelopeSchema,
  CaptionEnvelopeSchema,
  SessionCostEnvelopeSchema,
  QuizPromptEnvelopeSchema,
  StudentActionEnvelopeSchema,
  DevTraceEnvelopeSchema,
]).superRefine((value, ctx) => {
  if (value.kind === "QUIZ_PROMPT" && value.inputType !== "text" && value.options.length < SLIDES.minQuizOptions) {
    ctx.addIssue({ code: "custom", path: ["options"], message: "choice question needs options" });
  }
  if (value.kind === "CAPTION" && value.final && value.offset !== undefined) {
    ctx.addIssue({ code: "custom", path: ["offset"], message: "a final caption carries its whole text" });
  }
});

export type DataChannelEnvelope = z.infer<typeof DataChannelEnvelopeSchema>;

export const ENVELOPE_KINDS = [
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
] as const;
