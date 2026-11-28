import { NextResponse } from "next/server";

import { LessonApproveRequestSchema, TopicIdSchema } from "@tutor/contracts";

import { approveDocument, latestLesson, lessonStatus, versionPlanState } from "@/lib/lessons/repository";
import { publisherIdentity, REVIEW_SCOPE } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure, readJsonBody } from "@/lib/lessons/http";

export const runtime = "nodejs";

type Context = { params: Promise<{ topicId: string }> };

/**
 * A reviewer approves a topic's document: `{}` for the newest published version, or
 * `{ version }` for one by its fingerprint. Needs a credential with the `review` scope.
 * Once the approved version's plan is ready, new learners are taught it. A tenant that
 * does not sign off (`LIMITS.lesson.publication.signOffTenants`) has its documents
 * approved when they are published; approving again changes nothing.
 */
export async function POST(request: Request, context: Context) {
  try {
    const identity = publisherIdentity(request, REVIEW_SCOPE);
    if (!identity) throw new ServiceError("unauthorized", 401);
    const { topicId } = await context.params;
    if (!TopicIdSchema.safeParse(topicId).success) throw new ServiceError("invalid_request", 400);
    const parsed = LessonApproveRequestSchema.safeParse(await readJsonBody(request));
    if (!parsed.success) throw new ServiceError("invalid_request", 400);
    const approved = await approveDocument(identity.tenantId, topicId, parsed.data.version);
    if (!approved) throw new ServiceError("not_found", 404);
    const lesson = approved.lesson ?? (await latestLesson(identity.tenantId, topicId));
    if (!lesson) throw new ServiceError("not_found", 404);
    const plans = await versionPlanState(lesson.tenant_id, lesson.lesson_id, lesson.version);
    return NextResponse.json(lessonStatus(lesson, approved.document, plans), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    return serviceFailure(error);
  }
}
