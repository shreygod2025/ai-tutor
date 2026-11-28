import { NextResponse } from "next/server";

import { LIMITS, LessonPublishRequestSchema } from "@tutor/contracts";

import { LessonPdfError } from "@/lib/lessonPlan/extractPdfLesson";
import { dispatchPrepare } from "@/lib/lessons/dispatchPrepare";
import {
  LessonRegistrationError,
  LessonStorageError,
  fetchLessonPdf,
  registerLesson,
  validateLesson,
} from "@/lib/lessons/registerLesson";
import { ensureCurrentPlan } from "@/lib/lessons/replan";
import { findLesson, lessonStatus, versionPlanState } from "@/lib/lessons/repository";
import { publisherIdentity } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure, readJsonBody } from "@/lib/lessons/http";
import { getStorage } from "@/lib/storage/storage";

export const runtime = "nodejs";

const PREPARING = LIMITS.enums.lessonStatus[0];
const NO_STORE = { "Cache-Control": "no-store" };

/**
 * Publish a topic's lesson: `{ categoryId, categoryName, topicId, topicName, language?, pdfUrl }`.
 *
 * The publisher's credential decides the tenant. The PDF is fetched and read here, its bytes
 * and the files it links are stored, and a tutor worker is asked to prepare it. The answer
 * carries the preparation's status, the document's state and the publication report.
 * Publishing the same bytes again changes nothing and answers with what is stored.
 *
 * `?validate=true` is a dry run: the PDF is fetched and read, and every file it links is
 * fetched, exactly as publishing does, and the report is returned with nothing stored.
 */
export async function POST(request: Request) {
  try {
    const identity = publisherIdentity(request);
    if (!identity) throw new ServiceError("unauthorized", 401);
    const parsed = LessonPublishRequestSchema.safeParse(await readJsonBody(request));
    if (!parsed.success) throw new ServiceError("invalid_request", 400);
    const dryRun = new URL(request.url).searchParams.get("validate") === "true";
    const deps = { storage: getStorage() };
    try {
      const bytes = await fetchLessonPdf(parsed.data.pdfUrl, deps);
      if (dryRun) {
        const validated = await validateLesson({ tenantId: identity.tenantId, bytes }, deps);
        return NextResponse.json(
          {
            categoryId: parsed.data.categoryId,
            categoryName: parsed.data.categoryName,
            topicId: parsed.data.topicId,
            topicName: parsed.data.topicName,
            ...validated,
          },
          { headers: NO_STORE },
        );
      }
      const registered = await registerLesson(
        {
          tenantId: identity.tenantId,
          lessonId: parsed.data.topicId,
          title: parsed.data.topicName,
          categoryId: parsed.data.categoryId,
          categoryName: parsed.data.categoryName,
          locale: parsed.data.language,
          bytes,
          sourceUrl: parsed.data.pdfUrl,
        },
        deps,
      );
      const { document } = registered;
      let { lesson } = registered;
      if (lesson.status === PREPARING) {
        await dispatchPrepare({
          tenantId: lesson.tenant_id,
          lessonId: lesson.lesson_id,
          version: lesson.version,
        });
      } else if (await ensureCurrentPlan(lesson.tenant_id, lesson.lesson_id, () => deps)) {
        // The same bytes again: their plan is brought up to the reader, the compiler and
        // the plan shape in force, and the answer says so.
        lesson = (await findLesson(lesson.tenant_id, lesson.lesson_id, lesson.version)) ?? lesson;
      }
      const plans = await versionPlanState(lesson.tenant_id, lesson.lesson_id, lesson.version);
      return NextResponse.json(lessonStatus(lesson, document, plans), {
        status: lesson.status === PREPARING ? 202 : 200,
        headers: NO_STORE,
      });
    } catch (error) {
      // The publisher chose this document and can act on why it was refused.
      if (error instanceof LessonPdfError || error instanceof LessonRegistrationError) {
        return NextResponse.json(
          { code: error.code, message: error.message },
          { status: 422, headers: NO_STORE },
        );
      }
      // Storage down is our outage, not a fault in the document: said so, as a 503.
      if (error instanceof LessonStorageError) {
        return NextResponse.json(
          { code: error.code, message: error.message },
          { status: 503, headers: NO_STORE },
        );
      }
      throw error;
    }
  } catch (error) {
    return serviceFailure(error);
  }
}
