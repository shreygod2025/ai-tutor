import { NextResponse } from "next/server";
import { z } from "zod";
import { LIMITS } from "@tutor/contracts";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure, readJsonBody } from "@/lib/lessons/http";
import { saveLessonStatus } from "@/lib/db/sessionContext";

/** The worker reports an uploaded lesson's compile: `ready` unlocks "Start lesson", `failed` shows why. */
const Report = z
  .object({
    tenantId: z.string().min(1),
    status: z.enum(LIMITS.enums.lessonStatus),
    error: z.string().max(LIMITS.session.lessonStatus.maxErrorChars).optional(),
  })
  .strict();
type Context = { params: Promise<{ sessionId: string }> };

export async function POST(request: Request, context: Context) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const { sessionId } = await context.params;
    const input = Report.safeParse(await readJsonBody(request));
    if (!z.string().uuid().safeParse(sessionId).success || !input.success)
      throw new ServiceError("malformed_request", 400);
    const { tenantId, status, error } = input.data;
    const saved = await saveLessonStatus(sessionId, tenantId, { state: status, ...(error ? { error } : {}) });
    if (!saved) throw new ServiceError("session_not_found", 404);
    return NextResponse.json({ ok: true }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    return serviceFailure(error);
  }
}
