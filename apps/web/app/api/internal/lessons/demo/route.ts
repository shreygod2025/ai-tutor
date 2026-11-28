import { NextResponse } from "next/server";
import { z } from "zod";

import { LIMITS } from "@tutor/contracts";

import { registerBenchLesson } from "@/lib/dev/benchLesson";
import { demoLessonState } from "@/lib/dev/demoLessonStates";
import { findDemoLesson, readDemoCatalogue, readDemoLessonPdf } from "@/lib/dev/demoLessons";
import { UPLOAD_TENANT_ID } from "@/lib/dev/uploadedLesson";
import { LessonPdfError } from "@/lib/lessonPlan/extractPdfLesson";
import { dispatchPrepare } from "@/lib/lessons/dispatchPrepare";
import { ServiceError, serviceFailure, readJsonBody } from "@/lib/lessons/http";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { LessonRegistrationError, LessonStorageError } from "@/lib/lessons/registerLesson";
import { takeStalledPrepare } from "@/lib/lessons/repository";

export const runtime = "nodejs";

const PREPARING = LIMITS.enums.lessonStatus[0];
const NO_STORE = { "Cache-Control": "no-store" };

const Prepare = z.object({ id: z.string().min(1) }).strict();

/**
 * The operator's view of the demo lessons (`scripts/prepare-demo-lessons.mjs`): each lesson
 * of the demo catalogue with its PDF's version and that version's preparation, `status`
 * null for a PDF never registered. Like the publisher's status poll, a lesson that is
 * `preparing` with nobody preparing it is dispatched again, so a caller that keeps asking
 * never waits on a lost or rejected prepare job.
 */
export async function GET(request: Request) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const lessons = [];
    for (const demo of await readDemoCatalogue()) {
      const { lessonId, version, lesson } = await demoLessonState(demo);
      if (
        lesson?.status === PREPARING &&
        (await takeStalledPrepare(UPLOAD_TENANT_ID, lessonId, version))
      ) {
        await dispatchPrepare({ tenantId: UPLOAD_TENANT_ID, lessonId, version });
      }
      lessons.push({
        id: demo.id,
        title: demo.title,
        lessonId,
        version,
        status: lesson?.status ?? null,
        error: lesson?.error ?? null,
      });
    }
    return NextResponse.json({ lessons }, { headers: NO_STORE });
  } catch (error) {
    return serviceFailure(error);
  }
}

/**
 * Prepare one demo lesson ahead: body `{ id }`. Its PDF is registered exactly as the home
 * page's Start registers it (`registerBenchLesson`), and a worker is asked to prepare it
 * when that leaves it preparing: a PDF never prepared, or one whose preparation failed,
 * one paid compile. `started` is true when the lesson is being prepared and a worker was
 * asked for it (a prepare room with a job in it is left to that job); a lesson already
 * ready starts nothing.
 */
export async function POST(request: Request) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const input = Prepare.safeParse(await readJsonBody(request));
    if (!input.success) throw new ServiceError("malformed_request", 400);
    const demo = await findDemoLesson(input.data.id);
    if (!demo) throw new ServiceError("not_found", 404);
    try {
      const { lesson, dispatched } = await registerBenchLesson({
        bytes: await readDemoLessonPdf(demo),
        title: demo.title,
      });
      return NextResponse.json(
        {
          id: demo.id,
          lessonId: lesson.lesson_id,
          version: lesson.version,
          status: lesson.status,
          started: dispatched,
        },
        { headers: NO_STORE },
      );
    } catch (error) {
      if (error instanceof LessonPdfError || error instanceof LessonRegistrationError) {
        return NextResponse.json(
          { code: error.code, message: error.message },
          { status: 422, headers: NO_STORE },
        );
      }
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
