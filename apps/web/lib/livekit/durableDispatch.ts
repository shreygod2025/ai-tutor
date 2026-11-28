import { AgentDispatchClient, RoomServiceClient } from "livekit-server-sdk";
import { ParticipantInfo_Kind } from "@livekit/protocol";
import { LIMITS, type AgentDispatchHandoff } from "@tutor/contracts";
import { serverEnv } from "@/lib/config";
import { query, withTransaction } from "@/lib/db/client";
import { ServiceError } from "@/lib/lessons/http";
import { sessionRoomOptions } from "@/lib/livekit/sessionRoom";

/**
 * A durable dispatch intent, retried from the bootstrap, the redispatch route and the
 * launch itself; no in-memory session authority.
 *
 * Whether a tutor is on its way is read from the room, never from LiveKit's dispatch
 * record. The job state inside a dispatch is a snapshot taken when the job was handed to
 * the worker and is never updated afterwards (LiveKit server v1.12: a job that died
 * still reads "running"), so that record can neither prove a tutor alive nor dead. What
 * can: a participant of kind AGENT in the room is the tutor, and a dispatch created
 * less than `tutorJoinTimeoutSeconds` ago is a tutor still starting (the worker joins
 * the room a second or two after the job is handed to it, before it loads the lesson).
 * Past that window with no tutor in the room, the dispatch is dead: it is deleted and
 * made again, up to `tutorRedispatchMaxAttempts` times.
 *
 * `lessonPreparing`: the session's lesson is still being prepared, so a room made here
 * waits for its learner as long as a preparation can take (`sessionRoomOptions`).
 */
export async function ensureTutorDispatch(
  handoff: AgentDispatchHandoff,
  options: { lessonPreparing?: boolean } = {},
) {
  const claim = await withTransaction(async (db) => {
    await db.query(
      "INSERT INTO session_dispatches(session_id,tenant_id) VALUES($1,$2) ON CONFLICT DO NOTHING",
      [handoff.sessionId, handoff.tenantId],
    );
    const rows = await db.query<{
      lease_generation: number;
      attempts: number;
      last_created_at: Date | null;
    }>(
      `UPDATE session_dispatches SET lease_generation=lease_generation+1,lease_expires_at=clock_timestamp()+($3 * interval '1 second'),updated_at=clock_timestamp()
      WHERE session_id=$1 AND tenant_id=$2 AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) RETURNING lease_generation,attempts,last_created_at`,
      [handoff.sessionId, handoff.tenantId, LIMITS.session.tutorRedispatchMinIntervalSeconds],
    );
    return rows.rows[0] ?? null;
  });
  if (claim === undefined) throw new ServiceError("persistence_unavailable", 503);
  if (claim === null) return;
  const roomName = LIMITS.livekit.roomNameTemplate
    .replace("{tenantId}", handoff.tenantId)
    .replace("{sessionId}", handoff.sessionId);
  const host = serverEnv.livekitUrl.replace(/^ws:/, "http:").replace(/^wss:/, "https:");
  const rooms = new RoomServiceClient(
    host,
    serverEnv.LIVEKIT_API_KEY,
    serverEnv.LIVEKIT_API_SECRET,
  );
  const dispatches = new AgentDispatchClient(
    host,
    serverEnv.LIVEKIT_API_KEY,
    serverEnv.LIVEKIT_API_SECRET,
  );
  try {
    await rooms.createRoom(sessionRoomOptions(roomName, options.lessonPreparing === true));
    const tutorInRoom = (await rooms.listParticipants(roomName)).some(
      (p) => p.kind === ParticipantInfo_Kind.AGENT,
    );
    const sinceDispatchMs = claim.last_created_at
      ? Date.now() - claim.last_created_at.getTime()
      : null;
    const tutorStarting =
      sinceDispatchMs !== null && sinceDispatchMs < LIMITS.session.tutorJoinTimeoutSeconds * 1000;
    if (!tutorInRoom && !tutorStarting) {
      if (claim.attempts >= LIMITS.session.tutorRedispatchMaxAttempts)
        throw new ServiceError("livekit_unavailable", 503);
      const existing = (await dispatches.listDispatch(roomName)).filter(
        (d) => d.agentName === serverEnv.LIVEKIT_AGENT_NAME && !d.state?.deletedAt,
      );
      for (const stale of existing) await dispatches.deleteDispatch(stale.id, roomName);
      const reserved = await query(
        "UPDATE session_dispatches SET attempts=attempts+1,last_created_at=clock_timestamp(),status='pending' WHERE session_id=$1 AND tenant_id=$2 AND lease_generation=$3 AND attempts<$4 RETURNING session_id",
        [
          handoff.sessionId,
          handoff.tenantId,
          claim.lease_generation,
          LIMITS.session.tutorRedispatchMaxAttempts,
        ],
      );
      if (!reserved?.length) throw new ServiceError("livekit_unavailable", 503);
      await dispatches.createDispatch(roomName, serverEnv.LIVEKIT_AGENT_NAME, {
        metadata: JSON.stringify({
          contractVersion: LIMITS.session.blueprint.dispatchVersion,
          sessionId: handoff.sessionId,
          tenantId: handoff.tenantId,
        }),
      });
      if (sinceDispatchMs !== null) {
        // Not the first ask: say why, so a lesson whose tutor had to be called again is
        // readable from the log (the previous one never joined, or left).
        console.warn(
          `[session] tutor dispatched again session=${handoff.sessionId} attempt=${claim.attempts + 1}/${LIMITS.session.tutorRedispatchMaxAttempts} no tutor in room ${Math.round(sinceDispatchMs / 1000)}s after the last dispatch, ${existing.length} stale dispatch(es) deleted`,
        );
      }
    }
    await query(
      "UPDATE session_dispatches SET status='dispatched',updated_at=clock_timestamp() WHERE session_id=$1 AND tenant_id=$2 AND lease_generation=$3",
      [handoff.sessionId, handoff.tenantId, claim.lease_generation],
    );
  } catch (error) {
    await query(
      "UPDATE session_dispatches SET status='retry',updated_at=clock_timestamp() WHERE session_id=$1 AND tenant_id=$2 AND lease_generation=$3",
      [handoff.sessionId, handoff.tenantId, claim.lease_generation],
    );
    if (error instanceof ServiceError) throw error;
    console.error(`[session] tutor dispatch failed session=${handoff.sessionId}: ${String(error)}`);
    throw new ServiceError("livekit_unavailable", 503);
  }
}
