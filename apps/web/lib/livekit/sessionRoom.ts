import type { CreateOptions } from "livekit-server-sdk";
import { LIMITS } from "@tutor/contracts";

/**
 * What a session's room is made with.
 *
 * LiveKit counts the tutor job as no one: a room it waits in alone closes its empty timeout
 * after the room was made, and the job is cancelled. The tutor is dispatched at launch,
 * before the learner taps Start lesson, and Start lesson is offered only once the lesson is
 * ready. While the session's lesson is still being prepared, the job in its room is
 * preparing it or waiting for the worker that is, with nobody else there, so that room
 * waits as long as a preparation can take (`prepareRoomEmptyTimeoutSeconds`). A room made
 * for a prepared lesson waits `emptyTimeoutSeconds` for its learner. Once the learner has
 * joined and left, `departureTimeoutSeconds` applies either way.
 */
export function sessionRoomOptions(name: string, lessonPreparing: boolean): CreateOptions {
  return {
    name,
    emptyTimeout: lessonPreparing
      ? LIMITS.livekit.prepareRoomEmptyTimeoutSeconds
      : LIMITS.livekit.emptyTimeoutSeconds,
    departureTimeout: LIMITS.livekit.departureTimeoutSeconds,
    maxParticipants: LIMITS.livekit.maxParticipants,
  };
}
