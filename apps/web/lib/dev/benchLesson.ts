/**
 * Register a PDF as a bench lesson and ask a worker to prepare it.
 *
 * The one path an uploaded PDF and a demo lesson's PDF both take (ADR-038): the bytes are
 * read, registered under the bench tenant as a lesson named by their digest, and a worker
 * is asked to prepare it whenever registering leaves it preparing (a new PDF, one that
 * failed before, or one the reader in force reads again). The same bytes are always the
 * same lesson, so a PDF prepared once is found ready by everyone after.
 */
import { LIMITS } from "@tutor/contracts";

import { UPLOAD_CATEGORY, UPLOAD_TENANT_ID, uploadedLessonId } from "@/lib/dev/uploadedLesson";
import { extractPdfLesson, type ExtractedLessonPdf } from "@/lib/lessonPlan/extractPdfLesson";
import { dispatchPrepare } from "@/lib/lessons/dispatchPrepare";
import { registerLesson } from "@/lib/lessons/registerLesson";
import type { LessonRow } from "@/lib/lessons/repository";
import { getStorage } from "@/lib/storage/storage";

const PREPARING = LIMITS.enums.lessonStatus[0];

export interface BenchLessonSource {
  bytes: Uint8Array;
  /** The lesson's title, as a catalogue names it; the document's own heading when absent. */
  title?: string;
  /** What a PDF with no heading of its own is called when no title is given: its file's name. */
  untitledName?: string;
  /** How a linked file is fetched: an attached file of the same name, else the link. */
  fetchImpl?: typeof fetch;
}

export interface BenchLesson {
  lesson: LessonRow;
  extracted: ExtractedLessonPdf;
  /** A worker was asked to prepare it now. */
  dispatched: boolean;
}

/**
 * Throws `LessonPdfError` for a PDF that cannot be read, `LessonRegistrationError` for a
 * linked file that cannot be fetched and `LessonStorageError` when storage is down.
 */
export async function registerBenchLesson(source: BenchLessonSource): Promise<BenchLesson> {
  const extracted = await extractPdfLesson(source.bytes);
  const { lesson } = await registerLesson(
    {
      tenantId: UPLOAD_TENANT_ID,
      lessonId: uploadedLessonId(extracted.sha256),
      categoryId: UPLOAD_CATEGORY,
      categoryName: UPLOAD_CATEGORY,
      title: source.title ?? (extracted.title.trim() ? undefined : source.untitledName),
      locale: LIMITS.enums.locale[0],
      bytes: source.bytes,
      extracted,
    },
    { storage: getStorage(), ...(source.fetchImpl ? { fetchImpl: source.fetchImpl } : {}) },
  );
  const dispatched =
    lesson.status === PREPARING &&
    (await dispatchPrepare({
      tenantId: lesson.tenant_id,
      lessonId: lesson.lesson_id,
      version: lesson.version,
    }));
  return { lesson, extracted, dispatched };
}
