import { LessonRefSchema } from "./lessons";
import { z } from "zod";

import {
  durationUnitSchema,
  learningExportStatusSchema,
  learningObservationKindSchema,
  learningObservationSkillSchema,
  learningAssessmentStatusSchema,
  assessmentCorrectnessSchema,
  assessmentRelevanceSchema,
  assessmentCompletenessSchema,
  judgementActionSchema,
  LIMITS,
  llmProviderSchema,
  localeSchema,
  modeSchema,
  rumikVoiceSchema,
} from "./limits";

/* -------------------------------------------------------------------------- */
/* Session preferences                                                         */
/* -------------------------------------------------------------------------- */

/**
 * What the student picked on the home page or in the session header: the model
 * (`enums.llmProvider`) and the speaker (`enums.rumikVoice`). Carried on the initialize
 * body, echoed in the response, and placed on `launch.preferences` so the worker builds
 * its model and speaker from it. An absent speaker is the configured one
 * (`session.providers.speechOut.speaker`). A signed TCY launch carries no preferences;
 * the server defaults apply.
 */
export const SessionPreferencesSchema = z.object({
  llmProvider: llmProviderSchema,
  rumikVoice: rumikVoiceSchema.optional(),
});

export type SessionPreferences = z.infer<typeof SessionPreferencesSchema>;

const AssessmentProvenanceSchema = z.discriminatedUnion("status", [
  z.object({ status: z.literal(LIMITS.enums.learningAssessmentStatus[0]) }),
  z.object({
    status: z.literal(LIMITS.enums.learningAssessmentStatus[1]),
    assessmentId: z.string().min(1),
    correctness: assessmentCorrectnessSchema,
    relevance: assessmentRelevanceSchema,
    completeness: assessmentCompletenessSchema,
    action: judgementActionSchema,
    praiseAllowed: z.boolean(),
    assessedAt: z.string().datetime(),
  }),
]);

export const LearningObservationSchema = z.object({
  observationId: z.string().uuid(),
  sessionId: z.string().uuid(),
  studentId: z.string().min(1),
  skill: learningObservationSkillSchema,
  kind: learningObservationKindSchema,
  summary: z.string().min(1).max(LIMITS.session.learningObservation.summaryMaxChars),
  evidence: z.string().min(1).max(LIMITS.session.learningObservation.evidenceMaxChars),
  evidenceUtteranceIds: z
    .array(z.string().min(1))
    .min(1)
    .max(LIMITS.session.learningObservation.maxEvidenceUtterances),
  assessment: AssessmentProvenanceSchema,
  confidence: z
    .number()
    .min(LIMITS.session.learningObservation.confidenceMin)
    .max(LIMITS.session.learningObservation.confidenceMax),
  recommendedNextAction: z
    .string()
    .min(1)
    .max(LIMITS.session.learningObservation.recommendedNextActionMaxChars),
  lessonPlanId: z.string().min(1),
  stepId: z.string().min(1),
  createdAt: z.string().datetime(),
});

export type LearningObservation = z.infer<typeof LearningObservationSchema>;

export const TcyLearningSummarySchema = z.object({
  summaryId: z.string().uuid(),
  sessionId: z.string().uuid(),
  studentId: z.string().min(1),
  status: learningExportStatusSchema,
  observations: z
    .array(LearningObservationSchema)
    .max(LIMITS.session.learningObservation.maxPerSummary),
  createdAt: z.string().datetime(),
  acknowledgedAt: z.string().datetime().nullable().optional(),
});

export type TcyLearningSummary = z.infer<typeof TcyLearningSummarySchema>;

/** Host JWT claims. Audience: ai-language-tutor. Tenant = org only. BP2 / BP2a. */
export const PlatformJwtClaimsSchema = z.object({
  launchSha256: z.string().regex(/^[a-f0-9]{64}$/).optional(),
  sub: z.string().min(1),
  sid: z.string().min(1),
  org: z.string().min(1),
  role: z.enum(["student", "admin"]),
  mode: z.enum(["teach", "doubt"]),
  lessonPlanId: z.string().min(1).optional(),
  topicId: z.string().min(1).optional(),
  locale: z.enum(["en", "hi", "mixed"]),
  characterProfileId: z.string().min(1).optional(),
  iss: z.string().min(1),
  aud: z.literal("ai-language-tutor"),
  iat: z.number().int().positive(),
  exp: z.number().int().positive(),
  jti: z.string().min(1),
});

export type PlatformJwtClaims = z.infer<typeof PlatformJwtClaimsSchema>;

/**
 * The launch a session is started with: the one the worker reads from its dispatch
 * metadata (or from the session context, by reference). It names the stored lesson the
 * session is pinned to, the learner, the length and the preferences, and nothing the
 * server works out from those.
 */
export const LaunchPayloadSchema = z.object({
  contractVersion: z.literal(LIMITS.session.launchContractVersion),
  mode: modeSchema,
  lessonPlanId: z.string().min(1).optional(),
  topicId: z.string().min(1).optional(),
  /** The lesson's title, shown in the session header. */
  topicTitle: z.string().max(LIMITS.session.guide.maxTextChars).optional(),
  locale: localeSchema,
  characterProfileId: z.string().min(1).optional(),
  sessionDuration: z.object({ value: z.number().positive(), unit: durationUnitSchema }),
  student: z.object({
    id: z.string().min(1),
    displayName: z.string().min(1).optional(),
    history: z
      .object({
        summary: z.string().optional(),
        strengths: z.array(z.string()).default([]),
        weaknesses: z.array(z.string()).default([]),
        mistakes: z.array(z.string()).default([]),
        performanceNotes: z.array(z.string()).default([]),
      })
      .default({}),
  }),
  /** Provider + voice the student chose; absent means the server defaults. */
  preferences: SessionPreferencesSchema.optional(),
  /** The prepared lesson this session is pinned to; the worker loads it by reference. */
  lesson: LessonRefSchema.optional(),
});

export type LaunchPayload = z.infer<typeof LaunchPayloadSchema>;

export const AgentDispatchHandoffSchema = z.object({
  contractVersion: z.literal(LIMITS.session.launchContractVersion),
  sessionId: z.string().uuid(),
  tenantId: z.string().min(1),
  studentId: z.string().min(1),
  launch: LaunchPayloadSchema,
});
export type AgentDispatchHandoff = z.infer<typeof AgentDispatchHandoffSchema>;

export const ClientCapabilitiesSchema = z.object({
  supportsAudioWorklet: z.boolean(),
  supportsWebWorker: z.boolean(),
  devicePixelRatio: z.number().positive().max(4).default(1),
  userAgent: z.string().max(512).optional(),
  screenWidth: z.number().int().positive().optional(),
  screenHeight: z.number().int().positive().optional(),
});

export type ClientCapabilities = z.infer<typeof ClientCapabilitiesSchema>;

export const InitializeSessionRequestSchema = z.object({
  platformToken: z.string().min(32).max(8192),
  launch: LaunchPayloadSchema,
  clientCapabilities: ClientCapabilitiesSchema.optional(),
  /** Validated with the shared schema, then placed on `launch.preferences`. */
  preferences: SessionPreferencesSchema.optional(),
});

export type InitializeSessionRequest = z.infer<typeof InitializeSessionRequestSchema>;

export const InitializeSessionResponseSchema = z.object({
  sessionId: z.string().uuid(),
  roomName: z.string().min(1),
  livekitUrl: z.string().min(8),
  livekitToken: z.string().min(1),
  identity: z.string().min(1),
  expiresAt: z.number().int().positive(),
  syncEpochOriginUs: z.string(),
  tenantId: z.string().min(1),
  lessonPlanId: z.string().nullable(),
  mode: z.enum(["teach", "doubt"]),
  characterProfileId: z.string().nullable(),
  features: z.object({
    bargeInMsTarget: z.literal(LIMITS.session.bargeInMsTarget),
    canvasTopic: z.literal("tutor.canvas.v1"),
    audioSyncTopic: z.literal("tutor.audio.sync.v1"),
    characterTopic: z.literal("tutor.character.v1"),
    controlTopic: z.literal("tutor.control.v1"),
  }),
  /** The preferences the session was started with (request value or server default). */
  preferences: SessionPreferencesSchema.optional(),
  /** The lesson's title for the session header. */
  lessonTitle: z.string().optional(),
  /** The learner's first name, for the chat panel's speaker label. */
  studentFirstName: z.string().min(1).optional(),
  /** An uploaded document's compile: "Start lesson" waits for `ready`; `failed` carries why. */
  lessonStatus: z
    .object({ state: z.enum(LIMITS.enums.lessonStatus), error: z.string().optional() })
    .optional(),
});

export type InitializeSessionResponse = z.infer<typeof InitializeSessionResponseSchema>;
export type LessonStatus = NonNullable<InitializeSessionResponse["lessonStatus"]>;

/* -------------------------------------------------------------------------- */
/* Typed error contract (BP2a section 8) — W2-T04                              */
/* -------------------------------------------------------------------------- */
/*
 * One body shape for every failure the session surface can return:
 * `{ code, message, sessionId? }`, with `message` safe for UI and never a
 * stack trace, an SDK message or a Zod path. The status is derived from the
 * code so a caller cannot ship a 403 labelled `jti_replay`.
 *
 * TypeScript only, on purpose. `.agents/hooks/verify-schemas.py` governs the
 * DataChannel envelope kinds and nothing else; the Python worker never sees an
 * HTTP error body, so a Pydantic twin would be drift surface for no reader.
 * The three-place contract ritual does not apply here.
 *
 * Two codes are additions to BP2a's table rather than rows in it, and both are
 * flagged for the W2-T18 joint checklist:
 *   `malformed_request`   400. BP2a has no 400 row, but a body that fails the
 *                         launch schema is a malformed request, not an
 *                         authorization decision.
 *   `origin_not_allowed`  403. BP2a section 2.2 mandates the exact-origin CORS
 *                         rule; it does not say what an unlisted origin gets.
 */
export const SESSION_ERROR_CODES = [
  "malformed_request",
  "token_invalid",
  "token_expired",
  "token_claims_invalid",
  "jti_replay",
  "origin_not_allowed",
  "role_not_allowed",
  "launch_claims_mismatch",
  "lesson_plan_not_available",
  "duplicate_init_body_mismatch",
  "request_too_large",
  "upload_too_large",
  "rate_limited",
  "auth_not_configured",
  "jwks_unavailable",
  "replay_store_unavailable",
  "livekit_unavailable",
] as const;

export const SessionErrorCodeSchema = z.enum(SESSION_ERROR_CODES);
export type SessionErrorCode = z.infer<typeof SessionErrorCodeSchema>;

/** BP2a section 8. HTTP statuses are not values limits.json owns. */
export const SESSION_ERROR_STATUS: Readonly<Record<SessionErrorCode, number>> = {
  malformed_request: 400,
  token_invalid: 401,
  token_expired: 401,
  token_claims_invalid: 401,
  jti_replay: 401,
  origin_not_allowed: 403,
  role_not_allowed: 403,
  launch_claims_mismatch: 403,
  lesson_plan_not_available: 403,
  duplicate_init_body_mismatch: 409,
  request_too_large: 413,
  upload_too_large: 413,
  rate_limited: 429,
  auth_not_configured: 503,
  jwks_unavailable: 503,
  replay_store_unavailable: 503,
  livekit_unavailable: 503,
};

export const SessionErrorBodySchema = z.object({
  code: SessionErrorCodeSchema,
  /** Safe for UI. No stack traces, no provider messages, no DSN fragments. */
  message: z.string().min(1),
  sessionId: z.string().uuid().optional(),
});

export type SessionErrorBody = z.infer<typeof SessionErrorBodySchema>;

/** Build the one error body shape. Callers wrap it in their framework's response. */
export function sessionErrorBody(
  code: SessionErrorCode,
  message: string,
  sessionId?: string,
): SessionErrorBody {
  return sessionId ? { code, message, sessionId } : { code, message };
}

/** The HTTP status BP2a section 8 assigns to a code. */
export function sessionErrorStatus(code: SessionErrorCode): number {
  return SESSION_ERROR_STATUS[code];
}
