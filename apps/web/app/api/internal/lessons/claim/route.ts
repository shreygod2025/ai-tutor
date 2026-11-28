import { NextResponse } from "next/server";
import { z } from "zod";

import { LIMITS, LessonRefSchema } from "@tutor/contracts";

import { claimLesson, type TeachLesson } from "@/lib/lessons/repository";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure, readJsonBody } from "@/lib/lessons/http";

export const runtime = "nodejs";

const Claim = LessonRefSchema.extend({
  tenantId: z.string().min(1),
  /** Who is asking: one value per worker job, so a lease can be told from a takeover. */
  owner: z.string().min(1).max(LIMITS.upload.maxStorageTokenChars),
}).strict();

function body(lesson: TeachLesson) {
  return {
    lessonId: lesson.lesson_id,
    version: lesson.version,
    title: lesson.title,
    locale: lesson.locale,
    sources: lesson.sources,
    blueprint: lesson.blueprint,
    /** The reading the pages came from (DocumentIR), or null for one read before documents were kept. */
    ir: lesson.ir,
  };
}

/**
 * A worker asks for a lesson. `ready` returns the plan to teach (a session's pinned plan);
 * `claimed` hands this worker the lease to prepare it; `held` means another worker is
 * preparing it.
 */
export async function POST(request: Request) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const input = Claim.safeParse(await readJsonBody(request));
    if (!input.success) throw new ServiceError("malformed_request", 400);
    const { tenantId, lessonId, version, owner } = input.data;
    const claim = await claimLesson(tenantId, lessonId, version, owner);
    if (claim.state === "missing") throw new ServiceError("not_found", 404);
    const payload =
      claim.state === "claimed" || claim.state === "ready"
        ? { state: claim.state, lesson: body(claim.lesson) }
        : claim.state === "failed"
          ? { state: claim.state, error: claim.error }
          : { state: claim.state };
    return NextResponse.json(payload, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    return serviceFailure(error);
  }
}
