/**
 * A learner opens a lesson: find the plan they are taught and build the launch that points at it.
 *
 * The topic's current plan is what is taught, and the session is pinned to it. When the
 * reader or the compiler has moved since that plan was made, a re-plan starts in its
 * shadow; this learner does not wait on it. A current plan of a shape the worker no longer
 * teaches is not taught: it is planned again now (a re-plan that failed is tried again at
 * once while attempts remain: a learner is waiting), and this learner is taught the
 * version that re-plan prepares, unpinned, so the session is pinned to the new plan once
 * it is ready; only when its attempts are spent is the launch refused. A topic with no current plan is taught from a version still preparing its first
 * plan (the session prepares it); the launch's `pdfUrl` is read only when no version of
 * the topic is stored at all: the first learner's launch then publishes it. A launch
 * therefore never replaces what is stored.
 */
import { LaunchPayloadSchema, LIMITS, type LaunchPayload, type LessonLaunch } from "@tutor/contracts";

import { LessonPdfError } from "@/lib/lessonPlan/extractPdfLesson";

import {
  fetchLessonPdf,
  LessonRegistrationError,
  registerLesson,
  type RegisterLessonDeps,
} from "./registerLesson";
import { ensureCurrentPlan, refreshInBackground } from "./replan";
import { latestLesson, preparingLesson, teachablePlan, topicPlan, type LessonRow } from "./repository";

export class LessonNotAvailableError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "LessonNotAvailableError";
  }
}

/** The lesson a launch is taught, and the plan its session is pinned to (null: it prepares one). */
export interface OpenedLesson {
  lesson: LessonRow;
  planId: string | null;
}

/** The plan this launch is taught from. Throws `LessonNotAvailableError`. */
export async function openLesson(
  tenantId: string,
  launch: Pick<LessonLaunch, "topicId" | "topicName" | "categoryId" | "categoryName" | "pdfUrl" | "language">,
  /** Asked for only when the lesson has to be read or published: a current plan needs no storage. */
  publishDeps: () => RegisterLessonDeps,
): Promise<OpenedLesson> {
  const live = await topicPlan(tenantId, launch.topicId);
  if (live && teachablePlan(live.plan.blueprint)) {
    refreshInBackground(tenantId, launch.topicId, publishDeps);
    const { plan, lesson } = live;
    return {
      lesson: { ...lesson, version: plan.version, title: plan.title, sources: plan.sources, blueprint: plan.blueprint },
      planId: plan.id,
    };
  }
  // A plan of an older shape: made again now (a no-op when it already is being made, or
  // when its attempts are spent).
  if (live) await ensureCurrentPlan(tenantId, launch.topicId, publishDeps, { now: true });
  const preparing = await preparingLesson(tenantId, launch.topicId);
  if (preparing) return { lesson: preparing, planId: null };
  if (live) throw new LessonNotAvailableError("this lesson could not be prepared");
  if (!launch.pdfUrl || (await latestLesson(tenantId, launch.topicId))) {
    throw new LessonNotAvailableError("this lesson has not been published yet");
  }
  try {
    const deps = publishDeps();
    const bytes = await fetchLessonPdf(launch.pdfUrl, deps);
    const { lesson } = await registerLesson(
      {
        tenantId,
        lessonId: launch.topicId,
        title: launch.topicName,
        categoryId: launch.categoryId,
        categoryName: launch.categoryName ?? "",
        locale: launch.language,
        bytes,
        sourceUrl: launch.pdfUrl,
      },
      deps,
    );
    if (lesson.status !== LIMITS.enums.lessonStatus[0]) {
      throw new LessonNotAvailableError("this lesson could not be prepared");
    }
    return { lesson, planId: null };
  } catch (error) {
    if (error instanceof LessonPdfError || error instanceof LessonRegistrationError) {
      throw new LessonNotAvailableError(error.message);
    }
    throw error;
  }
}

export interface LessonLearner {
  studentId: string;
  displayName?: string;
  durationSeconds: number;
  locale?: (typeof LIMITS.enums.locale)[number];
  /** The launch's own id for the lesson; defaults to the stored `lesson_id`. */
  lessonPlanId?: string;
}

/**
 * The launch for one learner of a stored lesson.
 *
 * It names the lesson the worker loads the prepared blueprint by, the learner, the
 * length and the title; the document's text stays in the lesson row.
 */
/**
 * The title the learner sees: the compiled lesson's (the topic's name, "Describe
 * Image") once the plan is ready, else the document's own heading. The row's `title`
 * is the heading the PDF opens with ("How Describe Image is scored"), kept for the
 * admin list and the fallback.
 */
export function lessonTitle(lesson: Pick<LessonRow, "title" | "blueprint">): string {
  const plan = lesson.blueprint as { title?: unknown } | null;
  const compiled = typeof plan?.title === "string" ? plan.title.trim() : "";
  return compiled || lesson.title;
}

export function lessonLaunch(lesson: LessonRow, learner: LessonLearner): LaunchPayload {
  const lessonPlanId = learner.lessonPlanId ?? lesson.lesson_id;
  return LaunchPayloadSchema.parse({
    contractVersion: LIMITS.session.launchContractVersion,
    mode: LIMITS.enums.mode[0],
    lessonPlanId,
    topicId: lessonPlanId,
    topicTitle: lessonTitle(lesson),
    locale: learner.locale ?? LIMITS.enums.locale[0],
    sessionDuration: { value: learner.durationSeconds, unit: "seconds" },
    student: {
      id: learner.studentId,
      displayName: learner.displayName?.trim() || undefined,
      history: { strengths: [], weaknesses: [], mistakes: [], performanceNotes: [] },
    },
    lesson: { lessonId: lesson.lesson_id, version: lesson.version },
  });
}
