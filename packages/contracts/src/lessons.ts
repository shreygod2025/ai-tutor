import { z } from "zod";

import { LIMITS } from "./limits";

/**
 * The publisher's contract for a lesson: one PDF per topic, prepared once, taught to every
 * learner. The identifiers are TCY's own: a category (`pte`, `ielts`) and a topic ("Read
 * Aloud") each have a primary key and a name in TCY's database, and a student has a user
 * id. All of them travel as strings. Everything else (the document's version, the stored
 * copies of the files it links, the compiled lesson) is worked out on this side and never
 * sent. Internally the prepared artifact is still called a lesson, keyed by the topic id.
 */
const tcyKey = z
  .string()
  .min(1)
  .max(LIMITS.lesson.prepare.maxTopicIdChars)
  .regex(/^[A-Za-z0-9][A-Za-z0-9._-]*$/, "letters, digits, dot, dash and underscore only");

const name = z.string().trim().min(1).max(LIMITS.session.guide.maxTextChars);

const httpsUrl = z
  .string()
  .url()
  .refine((value) => {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password;
  }, "an https URL with no credentials");

/** TCY's primary key for a topic, as text. Identifies the lesson on its own. */
export const TopicIdSchema = tcyKey;

/** `POST LIMITS.paths.lessonPublish`. Sent once per topic, and again when its PDF changes. */
export const LessonPublishRequestSchema = z
  .object({
    categoryId: tcyKey,
    categoryName: name,
    topicId: tcyKey,
    topicName: name,
    language: z.enum(LIMITS.enums.locale).optional(),
    pdfUrl: httpsUrl,
  })
  .strict();
export type LessonPublishRequest = z.infer<typeof LessonPublishRequestSchema>;

const version = z.string().regex(/^[a-f0-9]{64}$/);

/**
 * What the tutor's reader made of a published PDF: how many parts of each kind it found,
 * which recordings are linked and which play buttons have nothing behind them, the
 * document's tasks once the lesson is prepared, and each problem with its page and the
 * document's own words. A `blocking` problem keeps a part of the lesson from being taught.
 */
export const PublicationReportSchema = z
  .object({
    blocks: z.number().int().nonnegative(),
    headings: z.number().int().nonnegative(),
    tables: z.number().int().nonnegative(),
    lists: z.number().int().nonnegative(),
    pictures: z.number().int().nonnegative(),
    recordings: z
      .object({
        linked: z.number().int().nonnegative(),
        unlinked: z.array(z.object({ page: z.number().int().positive(), label: z.string() }).strict()),
      })
      .strict(),
    tasks: z.array(
      z
        .object({
          id: z.string(),
          kind: z.string(),
          instruction: z.string(),
          items: z.number().int().nonnegative(),
          keyFound: z.boolean(),
          scriptHidden: z.boolean(),
          problems: z.array(z.string()),
        })
        .strict(),
    ),
    problems: z.array(
      z
        .object({
          page: z.number().int().positive(),
          quote: z.string(),
          problem: z.string(),
          severity: z.enum(LIMITS.enums.publicationProblemSeverity),
        })
        .strict(),
    ),
  })
  .strict();
export type PublicationReport = z.infer<typeof PublicationReportSchema>;

/**
 * What a publisher is told about a topic's lesson: the newest published version and how its
 * preparation stands. `error` is present only when it failed. `state` and `report` are the
 * document's: `draft` until a reviewer approves it (for a tenant that signs off),
 * `approved`, or `withdrawn`; absent for a version published before documents were kept.
 */
export const LessonStatusResponseSchema = z
  .object({
    categoryId: z.string(),
    categoryName: z.string(),
    topicId: tcyKey,
    topicName: z.string(),
    /** SHA-256 of the PDF's bytes: the same bytes are always the same version. */
    version,
    status: z.enum(LIMITS.enums.lessonStatus),
    error: z.string().optional(),
    state: z.enum(LIMITS.enums.documentState).optional(),
    report: PublicationReportSchema.optional(),
  })
  .strict();
export type LessonStatusResponse = z.infer<typeof LessonStatusResponseSchema>;

/** `POST LIMITS.paths.lessonPublish?validate=true`: what publishing would report, with nothing stored. */
export const LessonValidationResponseSchema = z
  .object({
    categoryId: z.string(),
    categoryName: z.string(),
    topicId: tcyKey,
    topicName: z.string(),
    version,
    /** The state publishing would give the document. */
    state: z.enum(LIMITS.enums.documentState),
    report: PublicationReportSchema,
  })
  .strict();
export type LessonValidationResponse = z.infer<typeof LessonValidationResponseSchema>;

/** `POST LIMITS.paths.lessonApprove`: approve the newest document, or the version named. */
export const LessonApproveRequestSchema = z.object({ version: version.optional() }).strict();

/**
 * A learner opens a topic: which topic, who, and for how long.
 *
 * `pdfUrl` is only read when this topic has never been published: the first learner's
 * launch then publishes it. A topic that is already stored is taught from the stored copy,
 * so a launch can never replace what other learners are taught. `categoryId` must agree
 * with the category the topic was published under.
 */
export const LessonLaunchSchema = z
  .object({
    contractVersion: z.literal(LIMITS.lesson.launchContractVersion),
    categoryId: tcyKey,
    categoryName: name.optional(),
    topicId: tcyKey,
    topicName: name.optional(),
    pdfUrl: httpsUrl.optional(),
    /** The study planner's own id for this sitting, echoed in records. */
    plannerSessionId: z.string().min(1).max(LIMITS.session.blueprint.maxIdChars).optional(),
    durationMinutes: z
      .number()
      .int()
      .positive()
      .max(LIMITS.session.blueprint.maxDurationSeconds / LIMITS.session.secondsPerMinute),
    language: z.enum(LIMITS.enums.locale).optional(),
    student: z
      .object({
        id: z.string().min(1).max(LIMITS.session.blueprint.maxIdChars),
        name: z.string().trim().min(1).max(LIMITS.session.guide.maxTitleChars).optional(),
      })
      .strict(),
  })
  .strict();
export type LessonLaunch = z.infer<typeof LessonLaunchSchema>;

/** The body of `POST LIMITS.paths.sessionInitialize` for a lesson launch. */
export const LessonLaunchRequestSchema = z
  .object({
    platformToken: z.string().min(1),
    launch: LessonLaunchSchema,
    clientCapabilities: z.unknown().optional(),
  })
  .strict();

/**
 * The lesson a session is pinned to; the worker loads it by this reference. Internal: the
 * `lessonId` is the topic id, and the version the PDF's hash.
 */
export const LessonRefSchema = z
  .object({ lessonId: tcyKey, version: z.string().regex(/^[a-f0-9]{64}$/) })
  .strict();
export type LessonRef = z.infer<typeof LessonRefSchema>;

/**
 * The one JSON encoding of a launch that the signed `launchSha256` claim digests:
 * object keys sorted recursively, arrays in order, no whitespace.
 */
export function canonicalLaunchJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalLaunchJson).join(",")}]`;
  if (value !== null && typeof value === "object") {
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalLaunchJson((value as Record<string, unknown>)[key])}`)
      .join(",")}}`;
  }
  const encoded = JSON.stringify(value);
  if (encoded === undefined) throw new Error("launch must contain JSON values only");
  return encoded;
}
