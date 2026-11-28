import { NextResponse } from "next/server";

import { TopicIdSchema } from "@tutor/contracts";

import {
  findDocument,
  latestLesson,
  lessonStatus,
  versionPlanState,
  withdrawTopic,
} from "@/lib/lessons/repository";
import { publisherIdentity } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure } from "@/lib/lessons/http";

export const runtime = "nodejs";

type Context = { params: Promise<{ topicId: string }> };

/**
 * A publisher withdraws a topic: no new learner is taught it, and a launch is refused with
 * `lesson_plan_not_available`. Learners already in it finish on the plan they started.
 * Publishing a PDF for the topic again brings it back. No body.
 */
export async function POST(request: Request, context: Context) {
  try {
    const identity = publisherIdentity(request);
    if (!identity) throw new ServiceError("unauthorized", 401);
    const { topicId } = await context.params;
    if (!TopicIdSchema.safeParse(topicId).success) throw new ServiceError("invalid_request", 400);
    if (!(await withdrawTopic(identity.tenantId, topicId)))
      throw new ServiceError("not_found", 404);
    const lesson = await latestLesson(identity.tenantId, topicId);
    if (!lesson) throw new ServiceError("not_found", 404);
    const document = await findDocument(
      lesson.tenant_id,
      lesson.lesson_id,
      lesson.version,
      lesson.document_id,
    );
    const plans = await versionPlanState(lesson.tenant_id, lesson.lesson_id, lesson.version);
    return NextResponse.json(
      { ...lessonStatus(lesson, document, plans), state: "withdrawn" },
      { headers: { "Cache-Control": "no-store" } },
    );
  } catch (error) {
    return serviceFailure(error);
  }
}
