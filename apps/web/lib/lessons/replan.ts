/**
 * Keep a topic's plan current with the reader and the compiler in force, in the shadow of
 * the plan its learners are taught.
 *
 * A topic's current plan was made by some reader (`lessons.extractor_version`) and some
 * compiler (`lesson_plans.compiler_version`), in some shape (`blueprint.schemaVersion`).
 * When the reader or the compiler has moved, the version is read again from its stored
 * bytes (a reader upgrade) or planned again from its pages (a compiler upgrade) and a
 * worker is asked to prepare it. Learners keep the current plan the whole time;
 * `completeLesson` moves the topic to the new plan only when it is ready. A re-plan that
 * fails leaves the current one, and is tried again within `LIMITS.lesson.prepare`'s
 * `replanAttempts` and `replanRetrySeconds` (`replanLesson`). Nothing here makes a learner
 * wait: a launch starts this without awaiting it.
 *
 * A plan whose shape the worker no longer teaches is the exception: it cannot be taught
 * while its successor is made, so `openLesson` awaits this for such a topic and its
 * learner is taught the version its session (or the prepare job) prepares.
 */
import { LIMITS } from "@tutor/contracts";

import { dispatchPrepare } from "./dispatchPrepare";
import { rereadStoredLesson, type RegisterLessonDeps } from "./registerLesson";
import { replanLesson, teachablePlan, topicPlan, type LessonRow, type ReplanOptions } from "./repository";

/**
 * True when a re-read or a re-plan was started and a worker asked to prepare it.
 * `options.now`: a learner waits on it, so a failed re-plan is tried again at once while
 * attempts remain; `options.force`: plan it again although nothing has moved (the
 * pre-warm, for a degraded plan).
 */
export async function ensureCurrentPlan(
  tenantId: string,
  topicId: string,
  deps: () => RegisterLessonDeps,
  options: ReplanOptions = {},
): Promise<boolean> {
  const live = await topicPlan(tenantId, topicId);
  if (!live) return false;
  const { plan, lesson, document } = live;
  const readerMoved = lesson.extractor_version !== LIMITS.lesson.extractorVersion;
  const compilerMoved = plan.compiler_version !== LIMITS.lesson.compilerVersion;
  const shapeMoved = !teachablePlan(plan.blueprint);
  const replan = compilerMoved || shapeMoved || options.force === true;
  if (!readerMoved && !replan) return false;
  let started: LessonRow | null = null;
  // A reader upgrade reads the stored bytes; a version whose bytes were never kept can
  // only be planned again from the pages it has, and so can one whose bytes cannot be
  // read right now.
  if (readerMoved && document?.pdf_key) {
    try {
      started = await rereadStoredLesson(lesson, document, deps());
    } catch (error) {
      if (!replan) throw error;
      console.warn("[lessons] re-read failed; planning again from the pages", {
        topic: topicId,
        name: (error as { name?: string })?.name ?? "unknown",
      });
    }
  }
  if (!started && replan) started = await replanLesson(tenantId, topicId, plan.version, options);
  if (!started) return false;
  await dispatchPrepare({ tenantId, lessonId: topicId, version: started.version });
  return true;
}

/** Start `ensureCurrentPlan` without waiting on it; a failure is logged, never thrown. */
export function refreshInBackground(
  tenantId: string,
  topicId: string,
  deps: () => RegisterLessonDeps,
): void {
  void ensureCurrentPlan(tenantId, topicId, deps).catch((error: unknown) => {
    console.warn("[lessons] re-plan could not start", {
      topic: topicId,
      name: (error as { name?: string })?.name ?? "unknown",
    });
  });
}
