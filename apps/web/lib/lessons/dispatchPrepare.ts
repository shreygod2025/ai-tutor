/**
 * Ask a tutor worker to prepare a lesson now, before any learner opens it.
 *
 * Preparing needs provider keys, which only the tutor worker holds, so the job goes to
 * the same workers that teach: a room with no participants and a dispatch that says
 * what to prepare. This is an optimisation, never the only way a lesson gets prepared:
 * a session that finds its lesson still `preparing` prepares it itself, under the same
 * lease, so a dispatch that is lost costs the first learner a wait and nothing more.
 *
 * THE ROOM'S CLOCK. LiveKit counts the tutor job as no one, so the room closes its empty
 * timeout after it was made, with the job in it, whatever the job is doing. The room
 * waits `LIMITS.livekit.prepareRoomEmptyTimeoutSeconds`, as long as a preparation can
 * take. A room left open by an earlier job, with nobody in it, is closed and made again,
 * so each job's time is counted from its own dispatch; a room with a job in it is left to
 * that job, which is preparing this version now.
 */
import { AgentDispatchClient, RoomServiceClient } from "livekit-server-sdk";

import { LIMITS } from "@tutor/contracts";

import { serverEnv } from "@/lib/config";

export interface PrepareJob {
  tenantId: string;
  lessonId: string;
  version: string;
}

/** What the worker reads from the dispatch metadata to tell a prepare job from a lesson. */
export const PREPARE_JOB_KIND = LIMITS.lesson.prepare.jobKind;

function httpUrl(wsUrl: string): string {
  return wsUrl.replace(/^ws/i, "http");
}

/** The room a version is prepared in. */
export function prepareRoomName(version: string): string {
  return LIMITS.livekit.prepareRoomNameTemplate.replace("{version}", version);
}

/**
 * True when the job was handed to LiveKit, or a job is in the version's room already.
 * Never throws: the lesson is queued either way.
 */
export async function dispatchPrepare(job: PrepareJob): Promise<boolean> {
  const roomName = prepareRoomName(job.version);
  const host = httpUrl(serverEnv.livekitUrl);
  try {
    const rooms = new RoomServiceClient(host, serverEnv.LIVEKIT_API_KEY, serverEnv.LIVEKIT_API_SECRET);
    const [open] = await rooms.listRooms([roomName]);
    if (open && open.numParticipants > 0) {
      console.info(`[lessons] prepare already running lesson=${job.lessonId} version=${job.version.slice(0, 12)}`);
      return true;
    }
    if (open) await rooms.deleteRoom(roomName);
    await rooms.createRoom({
      name: roomName,
      emptyTimeout: LIMITS.livekit.prepareRoomEmptyTimeoutSeconds,
      maxParticipants: 1,
    });
    const dispatches = new AgentDispatchClient(
      host,
      serverEnv.LIVEKIT_API_KEY,
      serverEnv.LIVEKIT_API_SECRET,
    );
    await dispatches.createDispatch(roomName, serverEnv.LIVEKIT_AGENT_NAME, {
      metadata: JSON.stringify({ kind: PREPARE_JOB_KIND, ...job }),
    });
    console.info(`[lessons] prepare dispatched lesson=${job.lessonId} version=${job.version.slice(0, 12)}`);
    return true;
  } catch (error) {
    console.warn(`[lessons] prepare dispatch failed lesson=${job.lessonId}: ${String(error)}`);
    return false;
  }
}
