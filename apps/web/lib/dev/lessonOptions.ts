/**
 * The lesson controls the picker sends, defined once for every lane that serves it.
 *
 * WHY THIS MODULE EXISTS. The home page offers one set of controls — who the
 * tutor is talking to, how long the lesson runs, which model and which voice —
 * and then posts them to one of three routes depending on the lesson chosen.
 * Each route parsed them with its own `.strict()` schema, and the schemas drifted:
 * the shared-HTML lane never listed `durationMinutes`, so picking "Diagram
 * Labelling" and pressing Start answered 400 `invalid_request` while the same
 * controls worked on the other two lanes.
 *
 * `.strict()` is the right setting and stays — an unknown field is a mistake, not
 * something to ignore. What was wrong was having three lists of known fields. A
 * control added here reaches every lane at once; one added to a single route
 * still fails to parse on the others, which is the behaviour that caught this.
 *
 * `startLesson` in `lib/dev/startSession.ts` is the only client, and
 * `LessonStartOptions` there is this shape.
 */
import { LIMITS, SessionPreferencesSchema } from "@tutor/contracts";
import { z } from "zod";

/** Lesson length, in minutes, bounded by the session cap the blueprint declares. */
export const MAX_LESSON_MINUTES =
  LIMITS.session.blueprint.maxDurationSeconds / LIMITS.session.secondsPerMinute;

export const LessonOptionsSchema = z
  .object({
    /**
     * Model and speaker: the whole of `SessionPreferences`, listed here so every lane
     * accepts exactly what `startLesson` sends (a field missing here answers 400 to
     * every Start as soon as it has been picked).
     */
    preferences: SessionPreferencesSchema.pick({ llmProvider: true, rumikVoice: true })
      .strict()
      .optional(),
    /** What the tutor calls the learner. Blank means it uses none. */
    learnerName: z.string().trim().max(LIMITS.session.guide.maxTitleChars).optional(),
    /** Requested lesson length. Each lane clamps it to whatever else bounds it. */
    durationMinutes: z.number().int().positive().max(MAX_LESSON_MINUTES).optional(),
  })
  .strict();

export type LessonOptions = z.infer<typeof LessonOptionsSchema>;
