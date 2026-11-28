import { NextResponse } from "next/server";
import { z } from "zod";

import { LIMITS, LessonRefSchema, MediaAssetSchema } from "@tutor/contracts";

import { completeLesson, releaseLease, teachablePlan } from "@/lib/lessons/repository";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure, readBoundedText } from "@/lib/lessons/http";

export const runtime = "nodejs";

const [, READY, FAILED] = LIMITS.enums.lessonStatus;

/** A page as the worker returns it: the text it was given, with each file's `about` filled. */
const Page = z
  .object({
    id: z.string().min(1),
    title: z.string(),
    text: z.string().min(1),
    media: z
      .array(
        MediaAssetSchema.omit({ alt: true })
          .extend({ about: z.string().max(LIMITS.lesson.prepare.maxAboutChars), sha256: z.string() })
          .strict(),
      )
      .max(LIMITS.session.media.maxAssets)
      .optional(),
    /** Pictures publication left out of this page, handed back as they were stored. */
    omitted: z.array(z.object({ id: z.string().min(1), reason: z.string() }).strict()).optional(),
  })
  .strict();

const Complete = LessonRefSchema.extend({
  tenantId: z.string().min(1),
  owner: z.string().min(1).max(LIMITS.upload.maxStorageTokenChars),
  status: z.enum([READY, FAILED]),
  /**
   * The compiled lesson. Its shape is the worker's; it is stored and handed back as is. A
   * ready one is of the shape the worker teaches (`schemaVersion`): a worker of an earlier
   * release, still running beside a newer one, cannot store a plan nobody would teach.
   */
  blueprint: z.record(z.unknown()).optional(),
  sources: z.array(Page).max(LIMITS.session.blueprint.maxSources).optional(),
  error: z.string().max(LIMITS.session.lessonStatus.maxErrorChars).optional(),
})
  .strict()
  .superRefine((value, ctx) => {
    if (value.status === READY && value.blueprint === undefined) {
      ctx.addIssue({ code: "custom", path: ["blueprint"], message: "a ready lesson has a blueprint" });
    }
  });

/**
 * The lease holder's result. 409 when the lease was lost: another worker owns the lesson.
 *
 * A ready plan of another shape (a worker of the earlier release, during a deploy) is
 * refused with 400 and nothing of it is stored, and its lease is let go at once, so the
 * version is not held `preparing` by a worker that will never finish it: the next
 * claimant (a learner's session waiting on it, or the publisher's or the pre-warm's poll
 * after a lease period) takes it straight away. It is 400, not 409: the earlier worker
 * reads a 409 as a lost lease and claims the lesson again, which would compile it again.
 */
export async function POST(request: Request) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    let json: unknown;
    try {
      json = JSON.parse(await readBoundedText(request, LIMITS.upload.maxBytes));
    } catch (error) {
      if (error instanceof ServiceError) throw error;
      throw new ServiceError("malformed_request", 400);
    }
    const input = Complete.safeParse(json);
    if (!input.success) throw new ServiceError("malformed_request", 400);
    const { tenantId, lessonId, version, owner } = input.data;
    if (input.data.status === READY && !teachablePlan(input.data.blueprint)) {
      const released = await releaseLease(tenantId, lessonId, version, owner);
      console.warn(
        `[lessons] refused a plan of another shape lesson=${lessonId} version=${version.slice(0, 12)} released=${released}`,
      );
      throw new ServiceError("malformed_request", 400);
    }
    const saved = await completeLesson(input.data);
    if (!saved) throw new ServiceError("worker_lease_lost", 409);
    return NextResponse.json({ ok: true }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    return serviceFailure(error);
  }
}
