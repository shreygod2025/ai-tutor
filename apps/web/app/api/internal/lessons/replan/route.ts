import { NextResponse } from "next/server";
import { z } from "zod";

import { LIMITS, TopicIdSchema } from "@tutor/contracts";

import { dispatchPrepare } from "@/lib/lessons/dispatchPrepare";
import { ServiceError, serviceFailure, readJsonBody } from "@/lib/lessons/http";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { ensureCurrentPlan } from "@/lib/lessons/replan";
import {
  findLesson,
  outdatedTopics,
  replanReason,
  takeStalledPrepare,
  topicPlan,
} from "@/lib/lessons/repository";
import { getStorage } from "@/lib/storage/storage";

export const runtime = "nodejs";

const PREPARING = LIMITS.enums.lessonStatus[0];
const DEGRADED = LIMITS.enums.replanReason[1];
const NO_STORE = { "Cache-Control": "no-store" };

const Replan = z
  .object({ tenantId: z.string().min(1), topicId: TopicIdSchema, compiler: z.boolean().optional() })
  .strict();
/** `?compiler=`: absent, `true` or `false`. */
const Compiler = z.enum(["true", "false"]).nullable();

/**
 * The pre-warm's view (`scripts/prewarm-lessons.mjs`): every topic whose current plan has a
 * shape the worker no longer teaches (`LIMITS.lesson.blueprintSchemaVersion`), or is
 * degraded (`degraded: true`), with its version's preparation, of one tenant
 * (`?tenantId=`) or of all. With `?compiler=true`, also every topic whose current plan a
 * compiler other than `LIMITS.lesson.compilerVersion` made, and each topic carries its
 * `reason` (`LIMITS.enums.replanReason`) and its plan's `compilerVersion`. A topic drops
 * out of the list once its new plan is current, not degraded and, asked with `compiler`,
 * of the compiler in force. Like the publisher's status poll, a listed topic that is
 * `preparing` with nobody preparing it is dispatched again, so a caller that keeps asking
 * never waits on a lost or rejected prepare job.
 */
export async function GET(request: Request) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const params = new URL(request.url).searchParams;
    const tenantId = params.get("tenantId") || null;
    const compiler = Compiler.safeParse(params.get("compiler"));
    if (!compiler.success) throw new ServiceError("malformed_request", 400);
    const topics = await outdatedTopics(tenantId, { compiler: compiler.data === "true" });
    for (const topic of topics) {
      if (
        topic.status === PREPARING &&
        (await takeStalledPrepare(topic.tenantId, topic.topicId, topic.version))
      ) {
        await dispatchPrepare({ tenantId: topic.tenantId, lessonId: topic.topicId, version: topic.version });
      }
    }
    return NextResponse.json({ topics }, { headers: NO_STORE });
  } catch (error) {
    return serviceFailure(error);
  }
}

/**
 * Plan one topic again whose current plan has a shape the worker no longer teaches, or is
 * degraded, or, with `compiler: true`, was made by a compiler other than the one in force:
 * body `{ tenantId, topicId, compiler? }`. `started` is true when a re-plan was started
 * and a worker asked to prepare it: one paid compile. False when it is already being made,
 * when an earlier-shape or earlier-compiler plan's last failure is too recent or its
 * attempts are spent (`LIMITS.lesson.prepare`), when its re-plan for the compiler in force
 * is already made, or when its plan is one the worker teaches whole (and, asked with
 * `compiler`, of the compiler in force); nothing else is ever planned again here. A
 * degraded plan is planned again on every call that finds it not being made: each
 * pre-warm run that lists it.
 */
export async function POST(request: Request) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const input = Replan.safeParse(await readJsonBody(request));
    if (!input.success) throw new ServiceError("malformed_request", 400);
    const { tenantId, topicId, compiler } = input.data;
    const live = await topicPlan(tenantId, topicId);
    if (!live) throw new ServiceError("not_found", 404);
    const reason = replanReason(live.plan, compiler);
    const started =
      reason !== null &&
      (await ensureCurrentPlan(tenantId, topicId, () => ({ storage: getStorage() }), {
        force: reason === DEGRADED,
      }));
    const lesson = (await findLesson(tenantId, topicId, live.plan.version)) ?? live.lesson;
    return NextResponse.json(
      { tenantId, topicId, version: lesson.version, status: lesson.status, started },
      { headers: NO_STORE },
    );
  } catch (error) {
    return serviceFailure(error);
  }
}
