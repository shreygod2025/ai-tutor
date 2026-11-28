import { NextResponse } from "next/server";

import { LIMITS, TopicIdSchema } from "@tutor/contracts";

import { dispatchPrepare } from "@/lib/lessons/dispatchPrepare";
import { ensureCurrentPlan } from "@/lib/lessons/replan";
import {
  findDocument,
  latestLesson,
  lessonStatus,
  takeStalledPrepare,
  versionPlanState,
} from "@/lib/lessons/repository";
import { publisherIdentity } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure } from "@/lib/lessons/http";
import { getStorage } from "@/lib/storage/storage";

export const runtime = "nodejs";

type Context = { params: Promise<{ topicId: string }> };

/**
 * Where a published topic stands: whether the newest version can be taught (`preparing`,
 * `ready`, or `failed` with the reason; `lessonStatus`), its document's state and its
 * publication report.
 */
export async function GET(request: Request, context: Context) {
  try {
    const identity = publisherIdentity(request);
    if (!identity) throw new ServiceError("unauthorized", 401);
    const { topicId } = await context.params;
    if (!TopicIdSchema.safeParse(topicId).success) throw new ServiceError("invalid_request", 400);
    let lesson = await latestLesson(identity.tenantId, topicId);
    if (!lesson) throw new ServiceError("not_found", 404);
    // A prepare job that was lost is asked for again, so a publisher who keeps checking
    // never waits on a lesson nobody is preparing.
    if (
      lesson.status === LIMITS.enums.lessonStatus[0] &&
      (await takeStalledPrepare(lesson.tenant_id, lesson.lesson_id, lesson.version))
    ) {
      await dispatchPrepare({
        tenantId: lesson.tenant_id,
        lessonId: lesson.lesson_id,
        version: lesson.version,
      });
    }
    // A plan an older reader or compiler made is made again, in the shadow of the one taught.
    if (await ensureCurrentPlan(identity.tenantId, topicId, () => ({ storage: getStorage() }))) {
      lesson = (await latestLesson(identity.tenantId, topicId)) ?? lesson;
    }
    const document = await findDocument(
      lesson.tenant_id,
      lesson.lesson_id,
      lesson.version,
      lesson.document_id,
    );
    const plans = await versionPlanState(lesson.tenant_id, lesson.lesson_id, lesson.version);
    return NextResponse.json(lessonStatus(lesson, document, plans), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    return serviceFailure(error);
  }
}
