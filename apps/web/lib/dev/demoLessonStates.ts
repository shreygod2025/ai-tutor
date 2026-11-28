/**
 * Where each demo lesson stands on this server: the bench lesson its PDF's bytes are, and
 * that lesson's preparation, if it was ever registered.
 */
import { createHash } from "node:crypto";

import { LIMITS } from "@tutor/contracts";

import {
  readDemoCatalogue,
  readDemoLessonPdf,
  summaryOf,
  type DemoCatalogueOptions,
  type DemoLesson,
  type DemoLessonSummary,
} from "@/lib/dev/demoLessons";
import { UPLOAD_TENANT_ID, uploadedLessonId } from "@/lib/dev/uploadedLesson";
import { findLesson, teachablePlan, type LessonRow } from "@/lib/lessons/repository";

const READY = LIMITS.enums.lessonStatus[1];

export interface DemoLessonState {
  demo: DemoLesson;
  lessonId: string;
  /** The PDF's digest: the bench lesson's version. */
  version: string;
  /** Null when the PDF was never registered on this server. */
  lesson: LessonRow | null;
}

/** One demo lesson's state. Throws when its PDF or the lesson store cannot be read. */
export async function demoLessonState(
  demo: DemoLesson,
  options: DemoCatalogueOptions = {},
): Promise<DemoLessonState> {
  const version = createHash("sha256")
    .update(await readDemoLessonPdf(demo, options))
    .digest("hex");
  const lessonId = uploadedLessonId(version);
  return { demo, lessonId, version, lesson: await findLesson(UPLOAD_TENANT_ID, lessonId, version) };
}

/** A demo lesson as the home page offers it. */
export interface DemoLessonOffer extends DemoLessonSummary {
  /** Prepared, and of a plan the worker teaches, so it starts at once; null when the store cannot say. */
  ready: boolean | null;
}

/** The catalogue for the home page, each lesson with whether it is ready. Never throws for the store. */
export async function offeredDemoLessons(
  options: DemoCatalogueOptions = {},
): Promise<DemoLessonOffer[]> {
  const offers: DemoLessonOffer[] = [];
  for (const demo of await readDemoCatalogue(options)) {
    let ready: boolean | null = null;
    try {
      const { lesson } = await demoLessonState(demo, options);
      ready = lesson !== null && lesson.status === READY && teachablePlan(lesson.blueprint);
    } catch {
      ready = null;
    }
    offers.push({ ...summaryOf(demo), ready });
  }
  return offers;
}
