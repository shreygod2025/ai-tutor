import { NextResponse } from "next/server";
import { z } from "zod";

import { redispatchTutor } from "@/lib/livekit/mintRoomToken";
import { readSessionAccess } from "@/lib/auth/sessionAccess";
import { loadSessionContext } from "@/lib/db/sessionContext";
import { reopenSession } from "@/lib/db/checkpoints";
import { ensureTutorDispatch } from "@/lib/livekit/durableDispatch";

/**
 * POST { sessionId, livekitToken } — ask for the tutor again when none joined.
 *
 * Auth is the caller's LiveKit room token (verified against the API secret, room
 * must match the session's room). No platform JWT: that token lived 120 s and is
 * long gone by the time a student notices they are alone.
 */
const RedispatchRequestSchema = z.object({
  sessionId: z.string().uuid(),
  livekitToken: z.string().min(1),
});

const STATUS: Record<string, number> = {
  ok: 200,
  unknown_session: 404,
  expired: 410,
  too_soon: 429,
  exhausted: 429,
  unauthorized: 401,
};

export async function POST(request: Request) {
  let body: z.infer<typeof RedispatchRequestSchema>;
  try {
    body = RedispatchRequestSchema.parse(await request.json());
  } catch {
    return NextResponse.json({ error: "invalid request" }, { status: 400 });
  }
  const access = await readSessionAccess();
  if (access?.sessionId === body.sessionId) {
    try {
      // A session pinned to a stored lesson is durable: its dispatch is retried from the
      // database, not from this process's memory. One that stopped in a way the learner can
      // come back from is opened again first, as the bootstrap does.
      await reopenSession(body.sessionId, access.tenantId);
      const handoff = await loadSessionContext(body.sessionId,access.tenantId);
      if (handoff?.studentId === access.studentId && handoff.launch.lesson) {
        await ensureTutorDispatch(handoff);
        return NextResponse.json({verdict:"ok"});
      }
    } catch { return NextResponse.json({verdict:"unavailable"},{status:503}); }
  }
  const verdict = await redispatchTutor(body.sessionId, body.livekitToken);
  if (verdict !== "ok") {
    console.warn(`[redispatch] session=${body.sessionId} refused: ${verdict}`);
  } else {
    console.info(`[redispatch] session=${body.sessionId} tutor re-dispatched`);
  }
  return NextResponse.json({ verdict }, { status: STATUS[verdict] ?? 500 });
}
