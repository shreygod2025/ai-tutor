import { NextResponse } from "next/server";
import { z } from "zod";

import { adminClaims } from "@/lib/auth/adminToken";
import { ServiceError, serviceFailure } from "@/lib/lessons/http";
import { eraseSession } from "@/lib/privacy/erase";

export const runtime = "nodejs";

/** Erase one session's learner data. The administrator's token is used for this once. */
export async function DELETE(request: Request, context: { params: Promise<{ sessionId: string }> }) {
  try {
    const { sessionId } = await context.params;
    if (!z.string().uuid().safeParse(sessionId).success) throw new ServiceError("invalid_request", 400);
    const claims = await adminClaims(request, { once: `erase-session:${sessionId}` });
    const outcome = await eraseSession(claims.org, sessionId);
    if (outcome === "unknown") throw new ServiceError("session_not_found", 404);
    if (outcome === "in_progress") throw new ServiceError("session_in_progress", 409);
    console.info(`[privacy] session erased session=${sessionId} tenant=${claims.org} by=${claims.sub}`);
    return NextResponse.json({ erased: 1 }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    return serviceFailure(error);
  }
}
