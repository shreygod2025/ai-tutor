import { NextResponse } from "next/server";
import { AccessToken, TrackSource } from "livekit-server-sdk";
import { InitializeSessionResponseSchema, LIMITS } from "@tutor/contracts";
import { readSessionAccess } from "@/lib/auth/sessionAccess";
import { loadLessonStatus, loadSessionContext } from "@/lib/db/sessionContext";
import { reopenSession } from "@/lib/db/checkpoints";
import { livekitUrlForClient, serverEnv } from "@/lib/config";
import { ensureTutorDispatch } from "@/lib/livekit/durableDispatch";
import { learnerLessonStatus } from "@/lib/lessons/learnerStatus";

const [PREPARING, READY, FAILED] = LIMITS.enums.lessonStatus;

/** Same-origin bootstrap after the TCY form redirect. No cross-origin sessionStorage coupling. */
export async function GET(_request: Request, context: { params: Promise<{ sessionId: string }> }) {
  const { sessionId } = await context.params;
  const access = await readSessionAccess();
  if (!access || access.sessionId !== sessionId) return NextResponse.json({ code: "unauthorized" }, { status: 401 });
  const remainingSeconds = access.expiresAt - Math.floor(Date.now() / 1000);
  if (remainingSeconds <= 0) return NextResponse.json({ code: "unauthorized" }, { status: 401 });
  try {
    // The learner is back (a reload, Rejoin) at a lesson that stopped in a way they can
    // come back from, before its deadline: it is opened again and goes on where it stopped.
    // The cookie names this learner's own session, so nobody else's is reopened.
    await reopenSession(sessionId, access.tenantId);
    const handoff = await loadSessionContext(sessionId, access.tenantId);
    if (!handoff || handoff.studentId !== access.studentId) return NextResponse.json({ code: "session_not_found" }, { status: 404 });
    const { launch } = handoff;
    // A prepared lesson is loaded (or, for its first learner, prepared) by the worker after
    // dispatch: "Start lesson" waits for its word, and the learner reads only a reason of
    // ours for a failure, never the worker's own text.
    const lessonStatus = launch.lesson
      ? learnerLessonStatus((await loadLessonStatus(sessionId, access.tenantId)) ?? { state: PREPARING })
      : { state: READY };
    // A session pinned to a lesson gets a tutor again when its worker is gone (a redeploy,
    // a crash): the new worker claims the checkpoint and carries on where the lesson left
    // off. A lesson whose preparation failed gets none: its worker closed the room, and
    // nothing teaches around a failed prepare. A room made again while the lesson is still
    // being prepared waits for the learner as long as a preparation can take.
    if (launch.lesson && lessonStatus.state !== FAILED) {
      await ensureTutorDispatch(handoff, { lessonPreparing: lessonStatus.state === PREPARING });
    }
    const roomName = LIMITS.livekit.roomNameTemplate.replace("{tenantId}", access.tenantId).replace("{sessionId}", sessionId);
    const identity = LIMITS.livekit.studentIdentityTemplate.replace("{studentId}", access.studentId);
    const token = new AccessToken(serverEnv.LIVEKIT_API_KEY, serverEnv.LIVEKIT_API_SECRET, { identity, ttl: Math.min(remainingSeconds, LIMITS.livekit.tokenTtlSeconds) });
    token.addGrant({ roomJoin: true, room: roomName, canSubscribe: true, canPublish: true, canPublishSources: [TrackSource.MICROPHONE], canPublishData: true, canUpdateOwnMetadata: false });
    const response = InitializeSessionResponseSchema.parse({
      sessionId, tenantId: access.tenantId, roomName, identity,
      livekitUrl: livekitUrlForClient(), livekitToken: await token.toJwt(),
      expiresAt: access.expiresAt,
      syncEpochOriginUs: String(Date.now() * 1000), lessonPlanId: launch.lessonPlanId ?? null,
      mode: launch.mode, characterProfileId: launch.characterProfileId ?? null,
      features: { bargeInMsTarget: LIMITS.session.bargeInMsTarget, canvasTopic: "tutor.canvas.v1", audioSyncTopic: "tutor.audio.sync.v1", characterTopic: "tutor.character.v1", controlTopic: "tutor.control.v1" },
      preferences: launch.preferences,
      lessonTitle: launch.topicTitle,
      studentFirstName: launch.student.displayName?.split(/\s+/)[0],
      lessonStatus,
    });
    return NextResponse.json(response, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    console.error(`[bootstrap] session=${sessionId} failed:`, error);
    return NextResponse.json({ code: "persistence_unavailable" }, { status: 503 });
  }
}
