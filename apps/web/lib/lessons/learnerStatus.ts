/**
 * What the learner's start card is told about the pinned lesson's preparation.
 *
 * The worker stores why a prepare failed in words for the publisher: a compile problem
 * names a segment, a step or a question and can quote the document or its key, and an
 * unexpected failure is whatever the exception said. None of that is the learner's to
 * read. The learner gets one sentence of ours for a cause they can understand, and no
 * reason otherwise: the card then says only that the lesson could not be prepared.
 */
import { LIMITS, type LessonStatus } from "@tutor/contracts";

const FAILED = LIMITS.enums.lessonStatus[2];

/**
 * The causes a learner is told, matched on how the worker begins its reason
 * (`workers/agent/src/tutor_agent/lesson/`). Only the sentence on the right reaches
 * the browser; a reason that matches none of these reaches it as no reason at all.
 */
const LEARNER_REASONS: ReadonlyArray<readonly [RegExp, string]> = [
  [/^the document has no readable text/i, "The document has no text the tutor can read."],
  [
    /^(the document's tasks cannot be prepared|the lesson failed \d+ check|no segment of this document could be compiled)/i,
    "Part of the document did not pass the checks every lesson must pass before it is taught.",
  ],
  [
    /^the lesson's \S+ \S+ could not be read from storage/i,
    "A picture or recording the lesson uses could not be loaded.",
  ],
  [/^this lesson is still being prepared/i, "It is still being prepared for another learner."],
  // `OUTDATED_PLAN_ERROR` (repository.ts): a plan of an earlier shape that was not made again.
  [
    /^this lesson's plan was made for an earlier version of the tutor/i,
    "It is being updated for the new version of the tutor.",
  ],
];

const SENTENCES: ReadonlySet<string> = new Set(LEARNER_REASONS.map(([, sentence]) => sentence));

/** The learner's sentence for a stored failure reason, or `undefined` when none is safe. */
export function learnerFailureReason(stored: string | undefined): string | undefined {
  const reason = stored?.trim();
  if (!reason) return undefined;
  return LEARNER_REASONS.find(([pattern]) => pattern.test(reason))?.[1];
}

/**
 * The reason as the start card shows it: one of the sentences above, else nothing. The
 * card applies this to whatever it is handed, so no other text (a validation error, a
 * stack, the worker's own reason) can reach the learner by any path.
 */
export function shownFailureReason(reason: string | undefined): string | undefined {
  return reason !== undefined && SENTENCES.has(reason) ? reason : undefined;
}

/** The stored status as the learner's browser receives it: the state, and a safe reason. */
export function learnerLessonStatus(status: LessonStatus): LessonStatus {
  if (status.state !== FAILED) return { state: status.state };
  const reason = learnerFailureReason(status.error);
  return reason ? { state: status.state, error: reason } : { state: status.state };
}
