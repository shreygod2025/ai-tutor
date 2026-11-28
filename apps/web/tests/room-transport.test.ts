/**
 * The learner's microphone is published as plain Opus. RED (`audio/red`) repeats each
 * packet inside the next to cover what a UDP path loses; on production's TCP-only media
 * path nothing is lost and it only doubles the bytes. livekit-client turns RED on unless
 * the room's publish defaults say otherwise, and every `setMicrophoneEnabled` call takes
 * them from the room.
 */
import { describe, expect, it } from "vitest";

import { ROOM_OPTIONS } from "@/lib/ui/SessionShell";

describe("the room the learner joins", () => {
  it("publishes the microphone without RED", () => {
    expect(ROOM_OPTIONS.publishDefaults?.red).toBe(false);
  });

  it("keeps a transport per direction, configured at creation", () => {
    expect(ROOM_OPTIONS).toMatchObject({
      adaptiveStream: true,
      dynacast: true,
      singlePeerConnection: false,
    });
  });
});
