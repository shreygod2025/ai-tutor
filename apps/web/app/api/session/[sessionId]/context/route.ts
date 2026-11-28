import { timingSafeEqual } from "node:crypto";
import { NextResponse } from "next/server";
import { z } from "zod";
import { LIMITS } from "@tutor/contracts";
import { serverEnv } from "@/lib/config";
import { loadLearnerRecord, loadSessionContext } from "@/lib/db/sessionContext";

export async function GET(request: Request, context: { params: Promise<{ sessionId: string }> }) {
  const expected = Buffer.from(serverEnv.WORKER_SHARED_SECRET ?? serverEnv.LIVEKIT_API_SECRET);
  const supplied = Buffer.from(request.headers.get("authorization")?.replace(/^Bearer\s+/i, "") ?? "");
  if (!expected.length || expected.length !== supplied.length || !timingSafeEqual(expected, supplied)) {
    return NextResponse.json({ code: "worker_unauthorized" }, { status: 401 });
  }
  const { sessionId } = await context.params;
  const tenantId = new URL(request.url).searchParams.get("tenantId");
  if (!z.string().uuid().safeParse(sessionId).success || !tenantId) {
    return NextResponse.json({ code: "malformed_request" }, { status: 400 });
  }
  try {
    const handoff = await loadSessionContext(sessionId, tenantId);
    if (!handoff) return NextResponse.json({ code: "session_not_found" }, { status: 404 });
    // The learner record rides with the handoff only while the flag is on.
    const body = LIMITS.lesson.pedagogy.learnerRecord
      ? { ...handoff, learnerRecord: await loadLearnerRecord(handoff) }
      : handoff;
    return NextResponse.json(body, { headers: { "Cache-Control": "no-store" } });
  } catch {
    return NextResponse.json({ code: "persistence_unavailable" }, { status: 503 });
  }
}
